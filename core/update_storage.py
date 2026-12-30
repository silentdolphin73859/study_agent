"""Local-only snapshots made while the dashboard admission gate is closed."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
import uuid

from .update_package import UpdateError


def atomic_json(path, value):
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf8") as f:
            json.dump(value, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return None


def job_id(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise UpdateError("更新记录无效。")
    return value


def inside(parent, path):
    if path.resolve() != path.absolute() or not path.resolve().is_relative_to(parent.resolve()):
        raise UpdateError("更新目录中存在重定向，请检查安装位置。")
    return path


def data_mark(data):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(data.resolve())))).hexdigest()


def _copy_database(source, dest):
    busy_since = None

    def status(code, remaining, total):
        nonlocal busy_since
        if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            busy_since = None
        elif busy_since is None:
            busy_since = time.monotonic()
        elif time.monotonic() - busy_since > 6:
            raise UpdateError("数据库正被占用，请等其他操作完成后重试。")

    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=4)) as src:
        with closing(sqlite3.connect(dest, timeout=4)) as dst:
            src.backup(dst, pages=512, progress=status)
            if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise UpdateError("数据库副本校验未通过，已停止更新。")


def _backup_path(data, job):
    return inside(data, data / ".study-updates" / job_id(job))


def _files(data):
    yield "logs/subjects.json"
    yield "index/timetable.sqlite3"
    subjects = data / "subjects"
    folders = [data]
    if subjects.is_dir():
        folders.extend(d for d in subjects.iterdir() if d.is_dir())
    for folder in folders:
        for name in ["index/study.db", "logs/mobile-revisions.sqlite3", "logs/runtime/stage_cache.sqlite"]:
            yield (folder / name).relative_to(data).as_posix()


def snapshot(data, job):
    """Do not copy credentials or user files into the application distribution."""
    dest = _backup_path(data, job)
    files = {name: inside(data, data / name) for name in _files(data) if (data / name).is_file()}
    size = sum(p.stat().st_size + (Path(str(p) + "-wal").stat().st_size
               if Path(str(p) + "-wal").exists() else 0) for p in files.values())
    if shutil.disk_usage(data).free < size + 32 * 1024 ** 2:
        raise UpdateError("数据盘没有足够空间备份数据库，未切换版本。")
    dest.mkdir(parents=True, exist_ok=False)
    for name, source in files.items():
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".json"):
            shutil.copyfile(source, out)
        else:
            _copy_database(source, out)
    atomic_json(dest / "snapshot.json", {"job": job, "files": list(files)})
    return len(files)


def restore(data, job):
    """Restore only a failed trial, before the new server ever accepted user writes."""
    src = _backup_path(data, job)
    record = read_json(src / "snapshot.json")
    if not record or record.get("job") != job:
        raise UpdateError("升级前的数据库副本不可用。请保留数据目录并检查磁盘。")
    allowed = set(_files(data))
    sources = []
    for name in record["files"]:
        if name not in allowed:
            raise UpdateError("升级前的学科目录与当前目录不一致。")
        origin = inside(src, src / name)
        target = inside(data, data / name)
        if not origin.is_file():
            raise UpdateError("升级前的数据库副本不完整。")
        sources.append((origin, target))
    for origin, target in sources:
        target.parent.mkdir(parents=True, exist_ok=True)
        if origin.suffix == ".json":
            if not target.exists() or target.read_bytes() != origin.read_bytes():
                tmp = target.with_name("." + uuid.uuid4().hex + ".tmp")
                shutil.copyfile(origin, tmp)
                os.replace(tmp, target)
        else:
            _copy_database(origin, target)
