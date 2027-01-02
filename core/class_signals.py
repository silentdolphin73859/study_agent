"""Subject-local, opt-in classroom evidence.

Records contain numeric spans only. Neither transcripts, teacher names, audio
nor lecture text enter this store. No network requests are made here.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import uuid

from . import config, multippt
from .class_alignment import aggregate, _POLICY

_lock = threading.RLock()
_SCHEMA = 1


def _sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _folder(log_dir=None):
    root = Path(log_dir or config.LOG_DIR).resolve()
    folder = root / "classroom"
    if folder.is_symlink() or folder.resolve().parent != root:
        raise ValueError("课堂证据目录异常。")
    return folder


def _store(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",",":"), allow_nan=False), encoding="utf8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _source(relative):
    from .study_coach import raw_path
    path = raw_path(relative)
    rel = path.relative_to(Path(config.RAW_DIR).resolve()).as_posix()
    if not rel.startswith("课件/") or path.suffix.lower() not in (".pdf", ".pptx"):
        raise ValueError("请选择课件库内可读取的 PDF 或 PPTX。")
    return rel, path


def version(relative):
    rel, path = _source(relative)
    files = [path]
    if path.suffix.lower() == ".pdf":
        original = multippt.original_for(path)
        if path != original:
            if not original.resolve().is_relative_to(Path(config.RAW_DIR).resolve()) or not multippt.page_map(path):
                raise ValueError("多合一课件的原件或页码对应表不完整。")
            files.extend((original, path.with_suffix(".pages.tsv")))
    # Read all source bytes on version checks. A replaced file can keep its size and mtime.
    return {"file": rel, "digests": [_sha(p) for p in files]}


def _all(log_dir=None):
    for path in sorted(_folder(log_dir).glob("*.json")):
        if path.is_symlink() or not re.fullmatch(r"[0-9a-f]{32}", path.stem):
            continue
        try:
            if path.stat().st_size > 8 * 1024**2:
                continue
            row = json.loads(path.read_text(encoding="utf8"))
            if (isinstance(row, dict) and row.get("schema") == _SCHEMA and row.get("id") == path.stem
                    and isinstance(row.get("version"),dict) and isinstance(row.get("spans"),list)):
                yield path, row
        except (OSError, ValueError):
            continue


def _span(row, duration, first=0.):
    start,end,seconds,conf = (float(row[k]) for k in ("start","end","speech","confidence"))
    page = row["page"]
    if (type(page) is not int or not 1 <= page <= 100000 or not .70 <= conf <= 1
            or not first - .05 <= start < end <= duration+.25 or start < 0
            or not 0 < seconds <= end - start + .05 or not math.isfinite(seconds)):
        raise ValueError("课堂片段的时间轴、置信度或页码异常。")
    return dict(start=start,end=end,speech=seconds,page=page,confidence=conf,
                emphasis=int(row.get("emphasis")==1))


def register(snapshot, recording_sha, result, speech, *, log_dir=None):
    if not re.fullmatch(r"[0-9a-f]{64}", recording_sha) or result.get("policy") != _POLICY:
        raise ValueError("录音指纹或版本无效。")
    if snapshot != version(snapshot["file"]):
        raise ValueError("匹配期间课件发生变化，请重新处理。")
    duration = float(result["duration"])
    if not 0 < duration <= 8*3600 or not 0 <= speech <= duration+.5:
        raise ValueError("课堂时长异常。")
    spans=[]
    for r in result["rows"]:
        if r.get("file") == snapshot["file"]:
            spans.append(_span(r,duration,spans[-1]["end"] if spans else 0))
    if sum(s["speech"] for s in spans) > speech+.5:
        raise ValueError("匹配时长超出发声时长。")
    key = json.dumps([snapshot["file"],recording_sha],ensure_ascii=False).encode()
    ident = hashlib.sha256(key).hexdigest()[:32]
    record = dict(id=ident, schema=_SCHEMA, policy=_POLICY, enabled=False, version=snapshot,
                  recording=recording_sha, duration=duration, speech=round(speech,2), spans=spans)
    with _lock:
        old = next((r for _,r in _all(log_dir) if r["id"] == ident),None)
        # Replaying the same file twice neither doubles its weight nor silently toggles it.
        if not old or any(old.get(k) != v for k,v in record.items() if k not in ("enabled","ignored")):
            _store(_folder(log_dir) / (ident+".json"),record)
    return ident


def _current(row, versions):
    rel = row["version"].get("file")
    if not isinstance(rel,str) or row.get("policy") != _POLICY:
        return False
    try:
        if rel not in versions:
            versions[rel] = version(rel)
        return row["version"] == versions[rel]
    except (ValueError, OSError):
        return False


def _validated(row):
    if not (isinstance(row.get("recording"), str) and re.fullmatch("[a-f0-9]{64}", row["recording"])):
        raise ValueError("课堂证据缺失。")
    ends = 0.
    entries = []
    if not 0 < row["duration"] <= 8*3600 or not 0 <= row["speech"] <= row["duration"]+.5:
        raise ValueError("时间数据异常。")
    for s in row["spans"]:
        v = _span(s, row["duration"], ends)
        ends = v["end"]
        entries.append(dict(v, recording=row["recording"]))
    if sum(s["speech"] for s in entries) > row["speech"]+.5:
        raise ValueError("发声时长异常。")
    return entries


def _mask(row, spans):
    ignored = row.get("ignored", [])
    if (not isinstance(ignored,list) or len(ignored)>len(spans)
            or any(type(i) is not int or not 0 <= i < len(spans) for i in ignored)):
        raise ValueError("课堂记录中的排除范围无效。")
    return set(ignored)


def _revision(row):
    # Reject a click from a stale card after reprocessing or changing a recording.
    return hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                    separators=(",",":")).encode("utf8")).hexdigest()[:20]


def _overview_pages(spans, ignored):
    original = aggregate(spans)
    usable = aggregate(r for i,r in enumerate(spans) if i not in ignored)
    groups = {}
    for i, s in enumerate(spans):
        groups.setdefault(s["page"], []).append({"slot":i, "start":s["start"], "end":s["end"],
                                                  "seconds":s["speech"], "ignored":i in ignored})
    output = []
    for page, raw in original.items():
        active = usable.get(page, dict(score=0., seconds=0., confidence=0., emphasis=0))
        output.append(dict(page=page, **active, original=raw["seconds"], parts=groups[page],
                           starts=[r["start"] for r in groups[page] if not r["ignored"]][:12]))
    return sorted(output, key=lambda p:(-p["score"], p["page"]))


def overview():
    versions, out = {}, []
    with _lock:
        for path, row in _all():
            try:
                spans = _validated(row)
                valid = _current(row, versions)
                ignored = _mask(row, spans)
                pages = _overview_pages(spans, ignored)
                out.append(dict(id=row["id"], file=row["version"]["file"], enabled=valid and row["enabled"] is True,
                                valid=valid, duration=row["duration"], speech=row["speech"], pages=pages,
                                matched=round(sum(r["speech"] for r in spans),2), intervals=len(spans),
                                track=row["recording"][:8], fingerprint=row["recording"], revision=_revision(row),
                                ignored=len(ignored), retained=round(sum(r["speech"] for i,r in enumerate(spans)
                                                                          if i not in ignored),2),
                                updated=path.stat().st_mtime))
            except (OSError, KeyError, ValueError, TypeError, OverflowError):
                out.append(dict(id=path.stem, file="记录损坏", valid=False, enabled=False, pages=[],
                                track="", intervals=0, duration=0, speech=0, matched=0, updated=0))
    return sorted(out,key=lambda r:r["updated"],reverse=True)


def change(ident, action, *, revision=None, slot=None):
    if not isinstance(ident,str) or not re.fullmatch("[a-f0-9]{32}",ident):
        raise ValueError("请选择一条课堂记录。")
    with _lock:
        pair = next(((p,r) for p,r in _all() if p.stem==ident),None)
        if not pair:
            raise ValueError("记录已失效，请刷新。")
        path,row = pair
        if revision is not None and revision!=_revision(row):
            raise ValueError("课堂记录已更新，请刷新后再操作。")
        if action=="remove":
            path.unlink()
            return
        if action in ("ignore", "restore", "enable"):
            if not _current(row,{}):
                raise ValueError("课件已更换，请重新匹配。")
            spans = _validated(row)
            ignored = _mask(row, spans)
            if action!="enable":
                if (not revision or not re.fullmatch(r"[0-9]{1,6}",str(slot))
                        or not 0 <= int(slot) < len(spans)):
                    raise ValueError("请刷新后重新选择课堂片段。")
                if action=="ignore":
                    ignored.add(int(slot))
                else:
                    ignored.discard(int(slot))
                row["ignored"] = sorted(ignored)
                if not aggregate(s for i,s in enumerate(spans) if i not in ignored):
                    row["enabled"] = False
                _store(path,row)
                return
            if not aggregate(s for i,s in enumerate(spans) if i not in ignored):
                raise ValueError("没有可用片段，请核对匹配结果或先恢复被排除的片段。")
        elif action!="disable":
            raise ValueError("未知的课堂操作。")
        row["enabled"] = action=="enable"
        _store(path,row)


def page_signals(relative_file):
    """Always fail closed when an optional source is unavailable or changed."""
    if not relative_file:
        return {}
    versions, rows, seen = {}, [], set()
    with _lock:
        for _,row in _all():
            if row.get("enabled") is not True or row["version"].get("file") != str(relative_file).replace("\\","/"):
                continue
            try:
                if row["recording"] not in seen and _current(row,versions):
                    spans = _validated(row)
                    ignored = _mask(row, spans)
                    rows.extend(s for i,s in enumerate(spans) if i not in ignored)
                    seen.add(row["recording"])
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
    return aggregate(rows)


def scores_for(course):
    result, cached = {}, {}
    for key, point in course["points"].items():
        file = point.get("source_file")
        if not file:
            continue
        if file not in cached:
            cached[file] = page_signals(file)
        start, end = point.get("slide_start"),point.get("slide_end")
        if type(start) is not int:
            continue
        last = end if type(end) is int and end >= start else start
        signals = [v for p,v in cached[file].items() if start <= p <= last]
        if signals:
            # A wide chapter does not gain additional weight for covering many pages.
            result[key] = max(signals,key=lambda v:v["score"])
    return result
