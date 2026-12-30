"""Build and validate the small, runtime-free application release asset."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import stat
import zipfile

FORMAT = 1
MAX_DOWNLOAD = 48 * 1024 * 1024
MAX_UNPACKED = 128 * 1024 * 1024
INDEX = "STUDY-UPDATE.json"
REQUIRED = {"run.py", "core/updates.py", "core/update_boot.py", "core/app_upgrade.py",
            "core/update_package.py", "core/update_storage.py", "core/update_download.py",
            "core/frontend/index.html", "core/frontend/manifest.json", "tools/dashboard.py",
            "requirements.txt", "tools/study_console/install.py", "tools/check_dashboard_js.py"}
TOP = {"README.md", "FEATURES.md", "NOTICE.txt", "THIRD-PARTY-NOTICES.md", "LICENSE",
       ".env.example", ".python-version", ".gitignore", ".gitattributes",
       "install.cmd", "start.cmd", "run.py", "requirements.txt"}
RESERVED = {".env", ".runtime", ".git", "subjects", "__pycache__", "node_modules",
            "config.local.json", "prompts.local.json", "runtime"}


class UpdateError(Exception):
    """User-visible update failure. Do not include credentials or request URLs."""


def release_name(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise UpdateError("更新版本格式无效。")
    return f"study_agent-v{version}-update.zip"


def _path(name):
    parts = name.split("/")
    if (name not in TOP and parts[0] not in ("core", "tools", "examples")) or len(name) > 230:
        raise UpdateError("更新包中有非程序文件。")
    for part in parts:
        if (not part or part.endswith((".", " ")) or part.casefold() in RESERVED or
                re.search(r'[\\:*?"<>|\x00-\x1f]', part) or
                re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", part)):
            raise UpdateError("更新包包含不安全的文件路径。")
    return name


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _revision(files, version, commit):
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit) or not REQUIRED.issubset(files):
        raise UpdateError("更新包缺少启动文件或版本信息。")
    code = files["core/updates.py"].decode("utf-8")
    if (f'VERSION = "{version}"' not in code.splitlines()
            or f'ARCHIVE_SHA = "{commit}"' not in code.splitlines()
            or f"学习看板 v{version}".encode() not in files["core/frontend/index.html"]):
        raise UpdateError("更新包的程序版本与发布信息不一致。")


def package(tree, version, commit, output):
    """Create a program-only update from git archive (export-subst included)."""
    release_name(version)
    with zipfile.ZipFile(io.BytesIO(tree)) as source:
        if source.comment.decode() != commit:
            raise UpdateError("源码与待发布提交不一致。")
        files = {_path(n): source.read(n) for n in source.namelist() if not n.endswith("/")}
    _revision(files, version, commit)
    index = dict(format=FORMAT, version=version, commit=commit,
                 hashes={name: _sha(data) for name, data in files.items()})
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as out:
        out.writestr(INDEX, json.dumps(index, sort_keys=True).encode())
        for name, data in files.items():
            out.writestr(name, data)
    if output.stat().st_size > MAX_DOWNLOAD:
        raise UpdateError("更新包超出大小上限。")


def unpack(archive, target, version, installed):
    """The remote archive digest is checked by the downloader before this step."""
    release_name(version)
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if (not 1 < len(entries) <= 5000 or sum(i.file_size for i in entries) > MAX_UNPACKED
                or len({i.filename.casefold() for i in entries}) != len(entries)):
            raise UpdateError("更新包大小异常或包含重名文件。")
        for i in entries:
            if (i.is_dir() or i.flag_bits & 1 or i.orig_filename != i.filename
                    or stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG)):
                raise UpdateError("更新包包含不支持的文件。")
            if i.filename != INDEX:
                _path(i.filename)
        if INDEX not in source.namelist() or source.getinfo(INDEX).file_size > 2_000_000:
            raise UpdateError("缺少更新清单。")
        index = json.loads(source.read(INDEX))
        if (not isinstance(index, dict) or index.get("format") != FORMAT
                or index.get("version") != version or not isinstance(index.get("hashes"), dict)):
            raise UpdateError("当前看板无法应用这个更新包。")
        hashes = index["hashes"]
        if set(hashes) != set(source.namelist()) - {INDEX}:
            raise UpdateError("更新包与文件清单不符。")
        files = {name: source.read(name) for name in hashes}
        if any(_sha(data) != hashes[n] for n, data in files.items()):
            raise UpdateError("更新包内文件校验失败。")
    commit = index.get("commit", "")
    _revision(files, version, commit)
    # The bootstrap and embedded runtimes remain available during a restart.
    # Never install a release against unverified, incompatible dependencies.
    for dep in ("requirements.txt", "tools/study_console/install.py", ".python-version"):
        if dep not in files or (installed / dep).read_bytes().splitlines() != files[dep].splitlines():
            raise UpdateError("新版的运行环境有变更，已保留当前版本。请查看该版的升级说明。")
    target.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        path = target / name
        if not path.resolve().is_relative_to(target.resolve()):
            raise UpdateError("程序路径超出预定位置。")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)
    return commit
