"""Conservative printed-page lookup for unlabeled PDFs using existing chapter OCR."""
from collections import defaultdict
from functools import lru_cache
import os
import re
import sqlite3
import unicodedata

from . import db


_PAGE = re.compile(r"p\.(\d{1,5})(?:[-–—](\d{1,5}))?", re.I)
_NUMBER = re.compile(r"[1-9][0-9]{0,4}")
_TITLE = re.compile(r"(?:第[〇零一二三四五六七八九十百千0-9]+[章节])?[\u3400-\u9fffA-Za-z]{2,45}")


def _plain(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def _markers(text):
    """OCR can join a running heading and its number, or split them onto two lines."""
    lines = [_plain(v) for v in text.splitlines() if v.strip()]
    for i, line in enumerate(lines):
        if _NUMBER.fullmatch(line):
            for j in (i-1, i+1):
                if 0 <= j < len(lines) and _TITLE.fullmatch(lines[j]):
                    yield int(line), lines[j]
        elif 2 < len(line) <= 55:
            for m in (re.match(r"([1-9][0-9]{0,4})(\D.*)$", line),
                      re.match(r"(.+\D)([1-9][0-9]{0,4})$", line)):
                if m:
                    a,b = m.groups()
                    number, title = (a,b) if a.isdigit() else (b,a)
                    if _TITLE.fullmatch(title):
                        yield int(number), title


def page_index(rows, page_count, title):
    """Map only directly observed, unique labels. Never fill gaps in a sequence.

    The source range of an overlapping chunk does not identify its header's
    physical page. Intersect the narrow observations in the same chapter and
    require a unique displacement, repeated titles and three consecutive marks.
    """
    groups = defaultdict(list)
    for heading, ref, text in rows:
        match = _PAGE.fullmatch((ref or "").strip())
        if not match or not heading or not text:
            continue
        lo,hi = int(match[1]), int(match[2] or match[1])
        if not 1 <= lo <= hi <= page_count or hi-lo > 1:
            continue
        for label, name in _markers(text):
            groups[_plain(heading)].append((label,name,lo,hi))

    seen = defaultdict(set)
    mapped = {}
    for group, marks in groups.items():
        names = set(group.split(">")) | {_plain(title)}
        labels = defaultdict(set)
        for label,name,_,_ in marks:
            labels[name].add(label)
            if name in names:
                seen[label].add(group)
        known = {name for name in names if len(labels[name]) >= 2}
        if not known:
            continue
        anchors = set()
        offsets = None
        observed = set()
        for label,name,lo,hi in marks:
            if name in known:
                anchors.add(label)
            elif len(labels[name]) < 3:
                continue
            observed.add(label)
            seen[label].add(group)
            possible = {label-p for p in range(lo,hi+1)}
            offsets = possible if offsets is None else offsets & possible
        if not offsets or len(offsets) != 1:
            continue
        offset, = offsets
        for label in observed:
            window = {label,label+1,label+2}
            if window <= observed and window & anchors:
                for n in window:
                    mapped[n] = (n-offset,group)
    physical = defaultdict(set)
    for label,(page,_) in mapped.items():
        physical[page].add(label)
    return {label:item for label,item in mapped.items()
            if len(seen[label]) == 1 and len(physical[item[0]]) == 1}


def _file_stamp(path):
    """A copied PDF may deliberately have its original mtime restored."""
    stat = path.stat()
    changed = stat.st_ctime_ns
    if os.name == "nt":
        # Windows st_ctime is the creation time on supported Python versions.
        # Ask for ChangeTime so even an in-place edit preserving size and mtime
        # invalidates the memoized digest. Unavailable stamps disable caching.
        import ctypes
        import msvcrt

        basic = (ctypes.c_int64 * 5)()  # FILE_BASIC_INFO, four times + attributes
        with path.open("rb") as stream:
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
            if not ctypes.windll.kernel32.GetFileInformationByHandleEx(
                    handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)) or not basic[3]:
                return None
        changed = basic[3]
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, changed)


@lru_cache(maxsize=24)
def _digest(path, stamp):
    value = db.sha256_file(path)
    if _file_stamp(path) != stamp:
        raise OSError("教材在核对期间发生变化")
    return value


def _matches_original(conn, ident, path):
    """Check the actual bytes. A read-only share import may carry an older mtime."""
    stat = path.stat()
    try:
        source = conn.execute("SELECT size_bytes,mtime,content_hash FROM documents WHERE id=?",
                              (ident,)).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such column: content_hash" not in str(exc):
            raise
        source = conn.execute("SELECT size_bytes,mtime,NULL FROM documents WHERE id=?",
                              (ident,)).fetchone()
    if not source or source[0] != stat.st_size:
        return False
    digest = source[2]
    if not digest:
        # Old indexes without a digest retain their stricter timestamp requirement.
        return source[1] == stat.st_mtime
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        return False
    stamp = _file_stamp(path)
    actual = _digest(path, stamp) if stamp else db.sha256_file(path)
    return actual == digest.lower()


def resolve(conn, info, path, page_count, first, last):
    """Use only this indexed original. A missing or stale index is not a page match."""
    try:
        if not _matches_original(conn, info["id"], path):
            return []
        rows = conn.execute("SELECT heading_path,source_ref,text FROM chunks WHERE doc_id=?",
                            (info["id"],))
        index = page_index(rows,page_count,info["title"])
    except (OSError, sqlite3.Error):
        return []
    wanted = range(first,last+1)
    if any(n not in index for n in wanted) or len({index[n][1] for n in wanted}) != 1:
        return []
    return [{"label":n, "page":index[n][0]} for n in wanted]
