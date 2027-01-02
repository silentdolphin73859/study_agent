"""Recover boundaries of *whole numbered prose answers* in single-column scans.

The local question index keeps one OCR string per physical page, not boxes.
Match a complete quoted answer there first, then require one unique set of
printed lines with the same shape and a visible number marker. An ordinary
question image, a diagram, or an ambiguous match keeps its submitted box.
No OCR, model call, text correction or disk cache is performed here.
"""
from functools import lru_cache
from pathlib import Path
import re
from statistics import median
import unicodedata

import numpy as np
import pymupdf

from . import crop_guard


_NUMBER = re.compile(r"^([1-9][0-9]{0,2})\.(?![0-9])")
_SECTION = re.compile(r"^(?:[一二三四五六七八九十0-9]+[、.])?(?:问答题|简答题|论述题|解答题)(?:参考答案|答案)?[:：]?$")
_CHAPTER = re.compile(r"^第[〇零一二三四五六七八九十百0-9]+章")
_HEAD = re.compile(r"^(?:\d{1,4})?(?:参考答案|习题答案|答案)(?:\d{1,4})?$")


def _plain(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _lines(text):
    # Keep circled subpoints distinct from ordinary digits in labels such as 5.①.
    return [line for row in text.splitlines()
            if (line := re.sub(r"\s+", "", row).replace("．", "."))]


def _number(text):
    match = _NUMBER.match(text)
    return int(match[1]) if match else None


def _quote(pages, page, number, answer):
    """Accept a complete standalone item only, with a verifiable right boundary."""
    lines = _lines(pages.get(page, ""))
    hits = []
    for start, line in enumerate(lines):
        if _number(line) != number:
            continue
        # An item continued from a previous page can be the very first entry
        # below a running answer heading. Otherwise require a prose section.
        preceding = lines[:start]
        header = (1 <= len(preceding) <= 2 and _HEAD.fullmatch("".join(preceding)))
        if not header:
            heading = next((s for s in reversed(preceding) if
                            _CHAPTER.match(s) or re.match(r"^[一二三四五六七八九十]+[、.]", s)
                            or _SECTION.fullmatch(s)), "")
            if not _SECTION.fullmatch(heading):
                continue
        stop = start + 1
        while stop < len(lines) and not (_number(lines[stop]) or _CHAPTER.match(lines[stop])):
            stop += 1
        if stop == len(lines):
            following = _lines(pages.get(page + 1, ""))
            if following and following[0].isdigit():
                following.pop(0)
            if following and _HEAD.fullmatch(following[0]):
                following.pop(0)
            if following and following[0].isdigit():
                following.pop(0)
            boundary = following[0] if following else ""
        else:
            boundary = lines[stop]
        if not (_number(boundary) == number + 1 or _CHAPTER.match(boundary)):
            continue
        body = lines[start:stop]
        if not 3 <= len(body) <= 75 or _plain(_NUMBER.sub("", "".join(body), count=1)) != _plain(answer):
            continue
        if re.search(r"图示|下图|如图|见图|见表|下表|原图|原表|裁片|识别失败|[|$]", answer):
            continue
        hits.append((body, bool(header), stop == len(lines), bool(_CHAPTER.match(boundary))))
    return hits[0] if len(hits) == 1 else None


def _dotted_prefix(mask, xs):
    """The printed prefix needs a separate, low, small dot after the digits."""
    height = mask.shape[0]
    parts = np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1)
    for i in range(1, min(4, len(parts) - 1)):
        dot = parts[i]
        ys = np.flatnonzero(mask[:, dot].any(axis=1))
        if (0.29 * height <= dot[0] - xs[0] <= 2.15 * height
                and 1 <= len(dot) <= .24 * height and 1 <= len(ys) <= .28 * height
                and ys[0] >= .50 * height and parts[i+1][0] - dot[-1] >= .22 * height):
            return True
    return False


@lru_cache(maxsize=32)
def _rows(path, version, page):
    """Cache only numeric line descriptors, never scanned pixels or private text."""
    with pymupdf.open(path) as document:
        if not 1 <= page <= len(document):
            return ()
        sheet = document[page-1]
        if sheet.rotation or not .45 <= sheet.rect.width / sheet.rect.height <= 1:
            return ()
        zoom = 1800 / sheet.rect.height
        pix = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    ink = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width) < 197
    h, w = ink.shape
    ink[:, :int(.04*w)] = False
    ink[:, int(.96*w):] = False
    ys = np.flatnonzero(ink.sum(axis=1) >= 4)
    if not len(ys):
        return ()
    rows = []
    for run in np.split(ys, np.flatnonzero(np.diff(ys) > 3) + 1):
        top, end = int(run[0]), int(run[-1]) + 1
        mask = ink[top:end]
        xs = np.flatnonzero(mask.any(axis=0))
        if not len(xs):
            continue
        wide_gap = np.diff(xs).max(initial=0) > 1.1 * (end-top)
        rows.append((top, end, int(xs[0]), int(xs[-1])+1, _dotted_prefix(mask, xs), wide_gap))
    return h, w, rows


def _fit(shape, quote, box):
    """Place OCR lines on a single-column image by their widths and paragraph shape."""
    if not shape or not quote:
        return None
    h, w, rows = shape
    body, first, last, chapter_after = quote
    lengths = [sum(1 if ord(ch) > 255 else .55 for ch in line) for line in body]
    candidates = []
    for start in range(1, len(rows)-len(body)+1):
        stop = start + len(body)
        group = rows[start:stop]
        if (first and start != 1 or last != (stop == len(rows))
                or not group[0][4] or any(r[5] for r in group)):
            continue
        if stop < len(rows):
            nxt = rows[stop]
            if not chapter_after and (not nxt[4] or abs(nxt[2]-group[0][2]) > .025*w):
                continue
            if chapter_after and nxt[3]-nxt[2] > .45*w:
                continue
        # A punctuation mark after the first character of an unindented
        # continuation line can look like a dot. Compare the label column too.
        if any(row[4] and abs(row[2]-group[0][2]) < .015*w for row in group[1:]):
            continue
        # Recover a shared character pitch. Reject columns, inserted graphics,
        # missing or split OCR lines, and tightly packed / tilted text.
        widths = [r[3]-r[2] for r in group]
        pitch = median(width / size for width, size in zip(widths, lengths))
        if (not .55*w <= max(widths) or not 10 <= pitch <= 55
                or max(r[2] for r in group)-min(r[2] for r in group) > 3.5*pitch
                or any(not .68*pitch <= r[1]-r[0] <= 1.48*pitch for r in group)
                or any(abs(width/pitch-size) > 1.9 for width,size in zip(widths,lengths))
                or any(not 1.13*pitch <= b[0]-a[0] <= 2.1*pitch for a,b in zip(group,group[1:]))):
            continue
        if (min(r[2] for r in group) < w*box[0] or max(r[3] for r in group) > w*box[2]):
            continue
        top, bottom = group[0][0], group[-1][1]
        prev = rows[start-1][1]
        following = rows[stop][0] if stop < len(rows) else h
        # The display path adds 0.4% vertical padding via crop_guard. Keep
        # the stored box valid on its own and also reserve that extra margin.
        if min(top-prev, following-bottom) < .004*h + 3:
            continue
        candidates.append(((top-1)/h, (bottom+1)/h, prev/h, following/h))
    if len(candidates) != 1:
        return None
    top, bottom, prev, following = candidates[0]
    # A narrowly missed box can stop in the whitespace just before a title.
    if (max(box[1], top) - min(box[3], bottom) > .01
            or max(abs(top-box[1]), abs(bottom-box[3])) > .16):
        return None
    return [box[0], round(top, 7), box[2], round(bottom, 7)], prev, following


def _correct(path, pages, item, figures):
    if (item.get("type") not in {"short", "written"} or not item.get("coach_extracted")
            or not isinstance(figures, list) or len(figures) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,2}", str(item.get("number", "")))):
        return figures
    refs = item.get("coach_answer_refs")
    check = item.get("coach_answer_check") or {}
    answer = item.get("answer")
    if (not isinstance(refs, list) or len(refs) != 1 or not isinstance(answer, str)
            or not 30 <= len(answer) <= 10000 or check.get("mode") not in {"numbered_span", "original_image"}):
        return figures
    ref, fig = refs[0], figures[0]
    page = ref["start"]
    path = Path(path).resolve()
    if (type(page) is not int or page < 1 or path.suffix.lower() != ".pdf"
            or fig.get("figure_kind") != "image" or ref.get("kind") != "pdf"
            or ref.get("end") != page or check.get("start") != page or check.get("end") != page
            or any(not ref.get(k) or ref[k] != fig.get(k)
                   for k in ("start", "end", "source", "file", "kind", "version"))):
        return figures
    box = fig["crop"]
    if (len(box) != 4 or not all(type(x) in (int,float) and 0 <= x <= 1 for x in box)
            or box[2]-box[0] < .65 or box[3]-box[1] < .035):
        return figures
    quote = _quote(pages, page, int(item["number"]), answer)
    if not quote:
        return figures
    st = path.stat()
    if f"{st.st_size}:{st.st_mtime_ns}" != ref["version"]:
        return figures
    placement = _fit(_rows(path, ref["version"], page), quote, box)
    if not placement:
        return figures
    new, before, after = placement
    if box == new:
        return figures
    # Verify that the existing viewer's ink guard and raster rounding won't
    # expand the crop into the next answer or the preceding heading.
    with pymupdf.open(path) as document:
        sheet = document[page-1]
        width, height = sheet.rect.width, sheet.rect.height
        requested = pymupdf.Rect(width*new[0], height*new[1], width*new[2], height*new[3])
        visible = crop_guard.refine(sheet, requested)
        if (not visible.contains(requested) or visible.y0/height < before + 1/1800
                or visible.y1/height > after - 1/1800):
            return figures
    return [dict(fig, crop=new)]


def refine_answer_crops(path, pages, question):
    """Return only the answer figure list, unchanged if any evidence is ambiguous.

    path is the selected source PDF, pages maps 1-based page numbers to cached
    OCR text, question is a completed question payload. Call after verifying
    the original source, answer text and page span. The payload is not mutated.
    """
    figures = question.get("coach_answer_figures", [])
    try:
        return _correct(path, pages, question, figures)
    except (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError, IndexError,
            OverflowError, pymupdf.FileDataError):
        return figures
