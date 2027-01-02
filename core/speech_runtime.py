"""Optional, local speech runtime shared by all installed application versions."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

# SenseVoiceSmall by the SenseVoice team, ONNX conversion by csukuangfj.
# See THIRD-PARTY-NOTICES.md for upstream licenses. No model is shipped in the app.
_HF = ("https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
       "resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/")
_PYPI = "https://files.pythonhosted.org/packages/"
_FILES = (
    ("model.int8.onnx", _HF, 239233841, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    ("tokens.txt", _HF, 315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
    ("silero_vad.onnx", "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/", 643854,
     "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
    ("sherpa_onnx-2.0.4-cp313-cp313-win_amd64.whl",
     _PYPI + "2a/75/c07ceae87b318f2dd462fb43914a4311ec2b050897a3708b603a390b724e/", 2837009,
     "b2ebde323122c5fc999fc12c86c928366345821b919055b6b46e5d172fea17c8"),
    ("sherpa_onnx_core-2.0.4-py3-none-win_amd64.whl",
     _PYPI + "17/1c/c257f40d17c228c627961f7d65fbb2aa4397c7393cb6779b99eeb32f9947/", 18346926,
     "c4ae7a06bedc35b52f1278c2dbddd5d33758ae0573a11357bcf87577c8502574"),
    ("av-19.2.0-cp312-abi3-win_amd64.whl",
     _PYPI + "2f/47/2e072f7361ea320ce1946ee49387546d8a185ec88037e43c165dbf3c5227/", 30311914,
     "032ecdf25012d00c3252b7ed57f5f1181df7f9c883c957e8632137abd639f892"),
)
TOTAL = sum(row[2] for row in _FILES)


def target():
    override = os.environ.get("STUDY_AGENT_SPEECH_HOME")
    if override:
        return Path(override).resolve()
    home = Path(os.environ.get("STUDY_AGENT_INSTALL_ROOT") or Path(__file__).resolve().parents[1])
    return home.resolve() / ".runtime" / "speech"


def location():
    root = target()
    try:
        if (all((root / "asr-env" / n / "__init__.py").is_file() for n in ("av", "sherpa_onnx"))
                and all((root / "models" / n).stat().st_size == size
                        for n, _, size, _ in _FILES if not n.endswith(".whl"))):
            return root
    except OSError:
        pass
    return None


def supported():
    import sysconfig
    return (sys.version_info[:2] == (3, 13) and sysconfig.get_platform() == "win-amd64"
            and not os.environ.get("STUDY_AGENT_SPEECH_HOME"))


def _get(path, url, size, digest, progress, cancel):
    for attempt in range(3):
        try:
            sha = hashlib.sha256()
            count = 0
            req = Request(url, headers={"User-Agent": "StudyAgent-Speech/1"})
            with urlopen(req, timeout=60) as response, path.open("wb") as dest:
                if not response.geturl().startswith("https://"):
                    raise ValueError("请通过 HTTPS 获取语音组件。")
                while chunk := response.read(512 * 1024):
                    if cancel.is_set():
                        raise InterruptedError
                    count += len(chunk)
                    if count > size:
                        raise ValueError("语音组件大小异常，未安装。")
                    sha.update(chunk)
                    dest.write(chunk)
                    progress(count)
            if count != size or sha.hexdigest() != digest:
                raise ValueError("语音组件校验失败，未安装。请检查网络后重试。")
            return
        except OSError:
            if cancel.is_set() or attempt == 2:
                raise
            cancel.wait(2 ** attempt)


def install(update, cancel):
    """Download pinned inputs, install wheels offline, test imports, then atomically publish."""
    if not supported():
        raise ValueError("内置安装需要 Windows x64 和 Python 3.13，且未另行指定语音目录。")
    if location():
        return
    final = target()
    parent = final.parent
    parent.mkdir(parents=True, exist_ok=True)
    if final.exists() or final.is_symlink() or parent.resolve() != parent:
        raise ValueError("语音目录已有不完整的安装或路径被重定向。请检查安装目录下的 .runtime/speech。")
    if shutil.disk_usage(parent).free < 850 * 1024 ** 2:
        raise ValueError("请至少留出 850 MB 磁盘空间再安装。")
    with tempfile.TemporaryDirectory(dir=parent, prefix="speech-") as tmp:
        stage = Path(tmp) / "ready"
        models = stage / "models"
        models.mkdir(parents=True)
        wheels = []
        done = 0
        for name, base, size, digest in _FILES:
            if cancel.is_set():
                raise InterruptedError
            path = (Path(tmp) if name.endswith(".whl") else models) / name
            title = "下载语音组件 · " + name.split("-")[0]
            def report(received):
                update(note=title, done=(done + received) // 1000000, total=(TOTAL + 999999) // 1000000)
            report(0)
            _get(path, base + name, size, digest, report, cancel)
            if name.endswith(".whl"):
                wheels.append(str(path))
            done += size
        update(note="安装并检查本机语音组件", done=0, total=0)
        env = {k: v for k, v in os.environ.items() if k.upper() in
               ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "USERPROFILE", "LOCALAPPDATA", "COMSPEC")}
        def run(*args):
            if cancel.is_set():
                raise InterruptedError
            subprocess.run([sys.executable, "-E", "-s", "-B", "-X", "utf8", *args], cwd=tmp, env=env,
                           timeout=180, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deps = stage / "asr-env"
        run("-m", "pip", "--isolated", "install", "--no-index", "--no-user", "--no-compile",
            "--no-deps", "--no-cache-dir", "--target", str(deps), *wheels)
        run("-c", "import sys;sys.path.insert(0,sys.argv[1]);import av,sherpa_onnx,numpy;"
            "assert av.AudioResampler and sherpa_onnx.OfflineRecognizer.from_sense_voice", str(deps))
        if cancel.is_set():
            raise InterruptedError
        stage.rename(final)
