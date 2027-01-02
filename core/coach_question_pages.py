"""Locate question and answer pages locally before sending source text to the coach."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
import json
import re
from threading import Lock

from core import config, db, extract, pdf_fidelity, pdf_questions, question_bank_layout as layout, share_content, textbook
from core.coach_question_audit import normalize
from core import workbook_appendix
from core.pdf_fidelity_format import DISPLAYS, IMAGES, PAGE_METADATA

_PDF_LOCKS = tuple(Lock() for _ in range(16))
_OCR = Lock()
_EXAMPLE = re.compile(r"^(?:例题|示例题|课堂练习|练一练|随堂测验|知识与能力测评|自测练习|例\s*\d+(?:\s*[-－–.]\s*\d+)?|(?:worked )?examples?\b|exercises?\b)", re.I)
_ANSWER_INLINE = re.compile(r"^(?:【|\[)?(?:参考答案|答案|解析|解答|答|解)(?:】|\])?\s*[:：]")
_PROMPT = re.compile(r"^(?:\d+\s*[-.、.)]\s*)?(?:(?:请|试)(?:判断|计算|求|分析|说明|讨论|解释|列举|回答|比较)|"
                     r"(?:explain|calculate|define|compare|describe|discuss)\s)|"
                     r"^例如[，,:：].{0,250}[，,。](?:试用|请)(?=.*(?:比较|计算|求|判断|分析))|\?$", re.I)
_EN_ANSWER = re.compile(r"^(?:(?:model|reference)\s+)?(?:answers?|answer key|solutions?)\s*:?$", re.I)
_SCOPE = re.compile(r"(?:^|:)chapter-(\d+)(?:$|:)")
_GROUP = re.compile(
    r"^(分组练习|配套练习|课后习题|课后练习|练习题?|习题|题目|参考答案(?:与解析)?|习题答案|答案(?:解析)?)"
    r"\s*[:：]?\s*第?\s*(\d{1,3})\s*[-–—－~～至]\s*(\d{1,3})\s*题?$")
_SHEET_TITLE = re.compile(r"^[^/／|｜]{1,40}[/／|｜]\s*(第.+)$")


def _heading(line):
    line = line.strip()
    match = textbook._CHAPTER_LINE.fullmatch(line) if len(line) <= 80 else None
    return (textbook._cn_to_int(match[1]), match[2].strip()) if match else None


@dataclass(frozen=True)
class NumberedPage:
    role: str
    section: str
    first: int
    last: int
    line: int


def _numbered_page(body):
    """A range is evidence of a page role, never of an unprinted chapter or item."""
    header = 0
    for i, line in enumerate(body.splitlines()):
        if not (s := line.strip()):
            continue
        header += 1
        if header > 3:
            break
        if len(s) <= 40 and (match := _GROUP.fullmatch(s)):
            first, last = int(match[2]), int(match[3])
            if 1 <= first <= last:
                role = "answers" if "答案" in match[1] else "questions"
                return NumberedPage(role, match[1], first, last, i)
    return None


@dataclass
class PageIndex:
    text: dict[int, str]
    headings: dict[int, tuple[int, str]]
    regions: tuple
    unreadable: frozenset
    origin: str
    blocks: dict | None = None
    block_offsets: dict | None = None
    digest: str = ""
    answer_chapters: dict | None = None
    numbered_pages: dict[int, NumberedPage] | None = None

    def candidates(self, chapter, title, bounds=()):
        candidates = defaultdict(set)
        narrowed = bool(bounds)
        first, last = bounds or (1, max(self.text, default=0))
        title = layout._plain(title).replace(" ", "")

        def belongs(page, kind):
            heading = self.headings.get(page)
            if kind == "questions" and narrowed and not first <= page <= last:
                return False
            return (not heading or heading[0] == chapter
                    or bool(heading[1] and layout._plain(heading[1]).replace(" ", "") == title))

        for region in self.regions:
            page, kind = region["id"], region["mode"]
            numbered = (self.numbered_pages or {}).get(page)
            # A question mark in an explanation is a weak cue. Keep explicit
            # question sections on mixed pages, but not inferred prose items.
            if numbered and numbered.role == "answers" and kind == "questions" and not region.get("type"):
                continue
            scope = _SCOPE.search(region["scope"])
            if scope and int(scope[1]) != chapter and not belongs(page, kind):
                continue
            if belongs(page, kind) or (kind == "answers" and scope and int(scope[1]) == chapter):
                candidates[page].add(kind)

        for page, body in self.text.items():
            numbered = (self.numbered_pages or {}).get(page)
            if numbered and belongs(page, numbered.role):
                candidates[page].add(numbered.role)
            for line in body.splitlines():
                line = layout._plain(line)
                if (not (numbered and numbered.role == "answers") and belongs(page, "questions")
                        and (_EXAMPLE.match(line) or _PROMPT.search(line))):
                    candidates[page].add("questions")
                if belongs(page, "answers") and (_ANSWER_INLINE.match(line) or _EN_ANSWER.fullmatch(line)):
                    candidates[page].add("answers")
            if page in self.unreadable and belongs(page, "questions"):
                candidates[page].add("unreadable")

        # A chapter number can start halfway through the answer appendix.
        # A physical page can finish one chapter and start a different one.
        # Never inherit a preceding question chapter over this stronger signal.
        for p, numbers in (self.answer_chapters or {}).items():
            if chapter in numbers:
                candidates[p] = {"answers"}
                if p in self.unreadable:
                    candidates[p].add("unreadable")
            else:
                candidates.pop(p,None)

        # The boundary pages allow the model to recover an exercise that starts
        # just before a heading or continues past its last numbered item.
        for page in list(candidates):
            for neighbor in (page - 1, page + 1):
                if neighbor in self.text and neighbor not in candidates:
                    candidates[neighbor].add("unreadable" if neighbor in self.unreadable else "boundary")
        return dict(candidates)


def build(text, anchors=None, unreadable=(), origin="原件文字", blocks=None, block_offsets=None, digest=""):
    anchors = dict(anchors or {})
    headings, rows, numbered_pages = {}, [], {}
    current = None
    for page, body in sorted(text.items()):
        first = next((line for line in body.splitlines() if line.strip()), "")
        # Ignore tables of contents; their printed page numbers are not physical anchors.
        direct = _heading(first) if not re.search(r"[.·…]{2,}|\s\d{1,4}\s*$", first) else None
        current = anchors.get(page) or direct or current
        local = current
        if group := _numbered_page(body):
            numbered_pages[page] = group
            # A running title such as "习题 / 第1章 等差数列" scopes only this
            # sheet. A separate compilation may start on any following page.
            label = _SHEET_TITLE.fullmatch(first.strip())
            if (page not in anchors and label and not re.search(r"[.·…]{2,}|\s\d{1,4}\s*$", label[1])
                    and (wrapped := _heading(label[1])) and wrapped[0] and wrapped[1]):
                local = wrapped
                current = None
        if local:
            headings[page] = local
        heading = f"原件 > 第{local[0]}章 {local[1]}" if local else ""
        signals = "\n".join("参考答案" if _EN_ANSWER.fullmatch(line.strip()) else line for line in body.splitlines())
        rows.append({"id": page, "ref": f"p.{page}", "heading": heading, "text": signals})
    # The legacy exam fallback marks every page as a question if no heading
    # matches. Use the strict classifier here and add specific signals above.
    answer_chapters = defaultdict(set)
    for number, fragments in workbook_appendix.chapter_parts(text).items():
        for page in fragments:
            answer_chapters[page].add(number)
    return PageIndex(text, headings, tuple(layout.regions(rows, "textbook")), frozenset(unreadable), origin,
                     blocks, block_offsets, digest, dict(answer_chapters), numbered_pages)


def spans(candidates):
    windows = []
    for page, kinds in sorted(candidates.items()):
        roles = sorted(kinds)
        if windows and windows[-1]["end"] + 1 == page and windows[-1]["kinds"] == roles:
            windows[-1]["end"] = page
        else:
            windows.append({"start": page, "end": page, "kinds": roles})
    return windows


@lru_cache(maxsize=16)
def _pdf_digest(path, version):
    return db.sha256_file(path)


def pdf_index(path, version, *, db_path=None):
    # lru_cache alone may compute the same value on several threads. Serialize
    # construction for each source without blocking lookups on all other PDFs.
    with _PDF_LOCKS[hash(path) % len(_PDF_LOCKS)]:
        digest = _pdf_digest(path, version)
        payload = _prepared_payload(path, digest, db_path)
        return _pdf_index(path, version, config.OCR_DPI, digest, payload)


def _prepared_payload(path, digest, db_path):
    payload = None
    if db_path is not None:
        with closing(db.connect(db_path)) as conn:
            if share_content.has_table(conn, "pdf_question_material"):
                row = conn.execute("""SELECT m.payload FROM pdf_question_material m
                    JOIN documents d ON d.id=m.doc_id AND d.content_hash=m.source_hash
                    WHERE d.abs_path=? AND m.source_hash=? AND d.status IN ('ok','partial')
                    ORDER BY d.id LIMIT 1""", (str(path), digest)).fetchone()
                if row:
                    payload = row[0]
    return payload


def _read_page_cache(cache):
    try:
        return {int(page): value for page, value in json.loads(cache.read_bytes()).items()
                if isinstance(value, str) and value.strip() and str(page).isdigit() and int(page) > 0}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _prepared_structure(payload, digest):
    if payload is None:
        return None, {}
    try:
        data = pdf_questions.decode_material(payload)
    except ValueError:
        return None, {}
    # The same physical page may contain the end of one chapter and the start
    # of the next. Retain all its blocks in original order.
    rows, chapter_pages = {}, {}
    for group in data["chapters"]:
        if not isinstance(group, dict) or not isinstance(group.get("rows"), list):
            return None, {}
        number, name = group.get("number"), group.get("name", "")
        for row in group["rows"]:
            if (not isinstance(row, dict) or row.get("source_sha256") != digest
                    or not isinstance(row.get("raw"), str) or not isinstance(row.get("id"), str)
                    or not isinstance(row.get("type"), str) or type(row.get("page")) is not int
                    or row["page"] < 1 or type(row.get("order")) is not int):
                return None, {}
            rows[row["id"]] = row
            if type(number) is int and number > 0 and isinstance(name, str):
                chapter_pages.setdefault(row["page"], (number, name))
    if not any(row["raw"].strip() and row["type"] not in PAGE_METADATA for row in rows.values()):
        return None, {}
    return {"rows": sorted(rows.values(), key=lambda row: (row["page"], row["order"], row["id"]))}, chapter_pages


def _block_text(row):
    kind, raw = row["type"], row["raw"].strip()
    if kind in IMAGES:
        captions = "\n".join(str(item.get("content") or "") for item in row.get("captions", []))
        content = captions or "[原图]"
    elif raw and (kind not in PAGE_METADATA | {"index", "ref_text"}
                  or kind == "header" and layout.section(raw)[0] in ("answers", "questions", "section")):
        content = f"$${raw}$$" if kind in DISPLAYS else raw
    else:
        return ""
    return content


@lru_cache(maxsize=1)
def _review_engine():
    # Used only under _OCR, with the same recognition settings as extract.
    from core.pdf_rapid import rapid_reader
    try:
        return rapid_reader()
    except ImportError:
        return None


@lru_cache(maxsize=96)
def _review_scan(path, version, digest, db_path, page, dpi):
    # No new persistent OCR records. Scope by file, subject DB and fingerprint.
    engine = _review_engine()
    if engine is None:
        return ""
    result = extract.ocr_pdf_pages(path, [page], dpi, engine=engine)
    return "\n".join(b.text for b in result.blocks if b.page == page)


def exam_scan_text(path, version, pages, *, db_path):
    """Resolve requested physical pages only. Never launch full-book OCR."""
    wanted = set(pages)
    if not wanted:
        return {}
    with _PDF_LOCKS[hash(path) % len(_PDF_LOCKS)]:
        digest = _pdf_digest(path, version)
        parsed = pdf_fidelity.cached_structure(digest)
        origin = "已有 PDF 保真识别"
        if not parsed:
            parsed, _ = _prepared_structure(_prepared_payload(path, digest, db_path), digest)
            origin = "数据库保真资料"
        found = {}
        if parsed:
            missing = set(parsed.get("missing_pages", ()))
            parts = defaultdict(list)
            for row in parsed["rows"]:
                if not isinstance(row,dict) or type(row.get("page")) is not int or row["page"] not in wanted:
                    continue
                page = row["page"]
                if (row.get("type") == "unread_page" or row.get("source_sha256",digest) != digest
                        or not isinstance(row.get("raw"), str) or not isinstance(row.get("type"),str)):
                    missing.add(page)
                    continue
                if content := _block_text(row):
                    parts[page].append(content)
            for page, texts in parts.items():
                if page not in missing and any(t != "[原图]" for t in texts):
                    found[page] = ("\n".join(texts), origin)
        dpi = config.OCR_DPI
        cache = pdf_fidelity._cache() / "coach-page-text-v1" / f"{digest}-{dpi}.json"
        if wanted.difference(found) and cache.is_file():
            for page, text in _read_page_cache(cache).items():
                if page in wanted:
                    found.setdefault(page, (text, "已有摘题页索引"))
        for page in sorted(wanted.difference(found)):
            with _OCR:
                text = _review_scan(path, version, digest, db_path, page, dpi)
            if text:
                found[page] = (text, "本机按页识别")
            else:
                found[page] = ("[扫描页文字不可用，请用 coach_picture 核对原图]", "需核原图")
        return found


@lru_cache(maxsize=16)
def _pdf_index(path, version, dpi, digest, payload):
    import pymupdf

    parsed = pdf_fidelity.cached_structure(digest)
    prepared = False
    chapter_pages = {}
    if parsed is None:
        parsed, chapter_pages = _prepared_structure(payload, digest)
        prepared = parsed is not None
    with pymupdf.open(path) as doc:
        total = len(doc)
        anchors = {page: heading for _, name, page in doc.get_toc()
                   if 1 <= page <= total and (heading := _heading(name)) and heading[0]}
        if prepared:
            # Prepared material can omit front matter or genuinely unreadable
            # pages. Retain native text where available, and flag scan gaps
            # for original-page review instead of launching whole-book OCR.
            recognized_pages = {row["page"] for row in parsed["rows"]
                                if row["type"] not in PAGE_METADATA | {"unread_page"}
                                and (row["raw"].strip() or row["type"] in IMAGES)}
            native_gaps = {page: doc[page - 1].get_text(sort=True).strip()
                           for page in range(1, total + 1) if page not in recognized_pages}
        elif not parsed:
            text = {i: page.get_text(sort=True).strip() for i, page in enumerate(doc, 1)}
            scan = [i for i, page in enumerate(doc, 1) if len(text[i]) < 20
                    and (page.get_image_info() or page.get_drawings())]
    if parsed:
        parts = defaultdict(list)
        blocks = defaultdict(list)
        offsets = {}
        lengths = defaultdict(int)
        unreadable = set(parsed.get("missing_pages", ()))
        anchors = {**chapter_pages, **anchors}
        for row in parsed["rows"]:
            page, kind, raw = row["page"], row["type"], row["raw"].strip()
            blocks[page].append(row)
            if kind == "unread_page":
                unreadable.add(page)
            if kind == "header" and (heading := _heading(raw)):
                anchors.setdefault(page, heading)
            if kind in {"paragraph_title", "doc_title"} and (heading := _heading(raw)):
                anchors[page] = heading
            content = _block_text(row)
            if not content:
                continue
            offsets[row["id"]] = lengths[page]
            lengths[page] += len(normalize(content))
            parts[page].append(content)
        text = {page: "\n".join(parts[page]) for page in range(1, total + 1)}
        if prepared:
            text.update({page: body for page, body in native_gaps.items() if body and not text[page]})
            unreadable.update(page for page, body in native_gaps.items() if len(body) < 20)
        unreadable.update(page for page, body in text.items() if body == "[原图]")
        origin = "数据库保真资料" if prepared else "已有 PDF 保真识别"
        return build(text, anchors, unreadable, origin, blocks, offsets, digest)

    cache = pdf_fidelity._cache() / "coach-page-text-v1" / f"{digest}-{dpi}.json"
    recognized = _read_page_cache(cache) if scan and cache.is_file() else {}
    missing = [page for page in scan if page not in recognized]
    if missing:
        with _OCR:
            engine = extract._get_ocr()
            if engine is not None:
                for start in range(0, len(missing), 8):
                    result = extract.ocr_pdf_pages(path, missing[start:start + 8], dpi, engine=engine)
                    parts = defaultdict(list)
                    for block in result.blocks:
                        parts[block.page].append(block.text)
                    recognized.update((page, "\n".join(lines)) for page, lines in parts.items())
        if recognized:
            pdf_fidelity._atomic(cache, pdf_fidelity._encode(recognized))
    for page, body in recognized.items():
        if page in text and body:
            text[page] = body
    return build(text, anchors, (page for page in scan if not recognized.get(page)),
                 "本地 OCR 页索引" if scan else "PDF 文字与书签", digest=digest)
