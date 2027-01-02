"""Local classroom import. The child process receives no language model settings."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from . import class_signals as signals, config, multippt, speech_runtime
from .class_alignment import SlideIndex

_lock = threading.RLock()
_status = {}
_proc = None
_cancel = threading.Event()
MAX_BYTES = 256 * 1024 * 1024


def location():
    return speech_runtime.location()


def _install():
    ok = False
    note = "语音组件安装未完成。请检查磁盘空间及 GitHub、Hugging Face 与 PyPI 的网络连接后重试。"
    try:
        speech_runtime.install(_update, _cancel)
        if location():
            ok = True
            note = "已安装本地语音组件，选择课件即可导入录音。"
    except ValueError as exc:
        note = str(exc)
    except Exception:
        if _cancel.is_set():
            note = "已停止安装。"
    finally:
        _update(active=False, ok=ok, note=note)


def install(subject):
    with _lock:
        if running():
            raise ValueError("已有课堂任务正在运行。")
        if location():
            return {"ready": True}
        if not speech_runtime.supported():
            raise ValueError("请在 Windows x64 发行版中安装本机语音组件。")
        _cancel.clear()
        _status.clear()
        _status.update(active=True, subject=subject, installing=True, note="正在准备安装语音组件…")
        try:
            threading.Thread(target=_install, name="install-speech", daemon=True).start()
        except RuntimeError:
            _status.clear()
            raise ValueError("未能开始安装，请稍后重试。") from None
        return {"accepted": True}


def running():
    with _lock:
        return bool(_status.get("active"))


def _update(**attrs):
    with _lock:
        _status.update(attrs)


def state(subject):
    files = []
    root = Path(config.RAW_DIR).resolve()
    for path in sorted((root/"课件").rglob("*")):
        if (path.suffix.lower() in (".ppt",".pptx",".pdf") and path.is_file()
                and not path.is_symlink() and path.resolve().is_relative_to(root)
                and multippt.original_for(path) == path):
            files.append(path.relative_to(root).as_posix())
    with _lock:
        status = _status.copy() if _status.get("subject") == subject else {}
    return dict(ready=bool(location()), can_install=speech_runtime.supported(),
                records=signals.overview(), job=status, files=files)


def prepare(relative):
    from .study_coach import raw_path, prepare_original
    path = raw_path(relative)
    root = Path(config.RAW_DIR).resolve()
    if not path.is_relative_to(root/"课件"):
        raise ValueError("请选择课件库中的原件。")
    if path.suffix.lower() == ".ppt":
        path, _ = prepare_original(relative)
    if path.suffix.lower()==".pdf":
        path, _ = multippt.prepare(multippt.original_for(path))
    snap = signals.version(path.relative_to(root).as_posix())
    if path.suffix.lower()==".pptx":
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE as Kind
        def words(shapes):
            for shape in shapes:
                if shape.shape_type == Kind.GROUP:
                    yield from words(shape.shapes)
                elif shape.has_table:
                    for row in shape.table.rows:
                        yield " ".join(cell.text for cell in row.cells)
                elif shape.has_text_frame:
                    yield shape.text
        pages = {p:" ".join(words(s.shapes)) for p,s in enumerate(Presentation(str(path)).slides,1)}
    else:
        import pymupdf
        with pymupdf.open(path) as doc:
            pages = {p:page.get_text() for p,page in enumerate(doc,1)}
    if sum(len(t.strip())>=8 for t in pages.values())<2:
        raise ValueError("这份课件可读取的文字不足。请换用带文字的原版或 PPTX，扫描图暂不强行配对。")
    return snap, pages


def _worker(folder, home, source, file, log_dir):
    global _proc
    notice = "本地识别未完成，请检查录音格式或本机语音组件。"
    ok = False
    try:
        _update(note="检查课件文字与页码")
        snap, pages = prepare(file)
        script = Path(__file__).resolve().parents[1]/"tools"/"transcribe_class.py"
        # No environment variables used for AI providers enter the child.
        env = {key:os.environ[key] for key in ("SYSTEMROOT","WINDIR","TEMP","TMP","PATH","USERPROFILE","LOCALAPPDATA")
               if key in os.environ}
        env.update(OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="2")
        args=[sys.executable,"-E","-s","-B","-u","-X","utf8",str(script),"--dependencies",str(home/"asr-env"),
              "--models",str(home/"models"),"--out",str(folder),"--threads","3",str(source)]
        with _lock:
            if _cancel.is_set():
                return
            _status.update(note="本地检测发声区间")
            child = subprocess.Popen(args, cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf8", errors="replace", env=env,
                                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            _proc = child
        for line in child.stdout:
            m = re.search(r"识别进度 (\d+) / (\d+)", line)
            if m:
                _update(note="本地转写", done=int(m.group(1)), total=int(m.group(2)))
            if "录音处理失败" in line:
                notice = "无法读取有效语音。请检查是否为静音、文件损坏或时长过长。"
        if child.wait() or _cancel.is_set():
            return
        _update(note="核对课件位置与相邻片段")
        data = json.loads(next(folder.glob("*-full.json")).read_text(encoding="utf8"))
        result = SlideIndex({snap["file"]:pages}).align(data)
        if _cancel.is_set():
            return
        with _lock:
            if _cancel.is_set() or log_dir != Path(config.LOG_DIR).resolve():
                return
            signals.register(snap,data["sha256"],result,data["speech"],log_dir=log_dir)
            ok = True
            notice = ("已匹配，需手动启用后才会影响新任务。" if result["count"]
                      else "未找到足够稳定的讲授片段，未参与加权。")
    except ValueError as exc:
        notice = str(exc)[:140] if str(exc).startswith(("请","多合一","匹配期间","这份课件","原件")) else notice
    except Exception:
        pass
    finally:
        if _proc is not None and _proc.poll() is None:
            _proc.terminate()
            _proc.wait()
        try:
            shutil.rmtree(folder)
        except OSError:
            notice += " 临时文件未能清理，请检查本机临时目录。"
        with _lock:
            _proc = None
            if ok and _status.get("total"):
                _status["done"] = _status["total"]
            _status.update(active=False,ok=ok,note="已停止，本次没有新增权重。" if _cancel.is_set() and not ok else notice)


def reserve(subject, file, ext, length):
    home = location()
    if not home:
        raise ValueError("未安装本地语音组件。")
    if not 0 < length <= MAX_BYTES or ext not in ("m4a","wav","mp3","aac","flac","ogg"):
        raise ValueError("请提供不超过 256 MB 的本地音频。")
    from .study_coach import raw_path
    path = raw_path(file)
    if not path.is_relative_to(Path(config.RAW_DIR).resolve()/"课件") or path.suffix.lower() not in (".pptx",".ppt",".pdf"):
        raise ValueError("请选择一份课件。")
    with _lock:
        if running():
            raise ValueError("已有录音在处理中，请等待完成或先停止。")
        _cancel.clear()
        _status.clear()
        _status.update(active=True,subject=subject,note="接收本地音频",file=file)
        return (home, Path(config.LOG_DIR).resolve(), file, ext, length)


def accept(stream, request):
    home, log_dir, file, ext, remaining = request
    folder = None
    try:
        folder = Path(tempfile.mkdtemp(prefix="study-class-"))
        src = folder/("local."+ext)
        with src.open("xb") as dst:
            while remaining:
                block = stream.read(min(remaining,1024**2))
                if not block or _cancel.is_set():
                    raise ValueError("已停止接收录音。")
                remaining -= len(block)
                dst.write(block)
        threading.Thread(target=_worker,args=(folder,home,src,file,log_dir),daemon=True).start()
        return {"accepted":True}
    except Exception:
        if folder:
            shutil.rmtree(folder,ignore_errors=True)
        _update(active=False,ok=False,note="未完整收到录音，请重新选择。")
        raise


def stop():
    with _lock:
        if _status.get("active"):
            _cancel.set()
            if _proc is not None and _proc.poll() is None:
                _proc.terminate()
