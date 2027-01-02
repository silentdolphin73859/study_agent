"""Read stored lecture sections for the console's existing courseware queries.

Called under the dashboard lock after its subject check. Never infer a document
from a title or a chapter number alone. Other documents use the old handlers.
"""
from contextlib import closing
import json
import re
from urllib.parse import parse_qs

from . import review_selftest, study, study_coach


_OUTLINE = "/api/mindmap"
_TERMS = "/api/terms"
_POINT = "/api/summary-kp"
_FLOW = "/api/review/flow"
_BINDING = "/api/deck-chapter"
ROUTES = {_OUTLINE, _TERMS, _POINT, _FLOW, _BINDING}


def _points(sections):
    return [s for s in sections if s.get("section_kind") not in ("terms", "exam", "memory")
            and str(s.get("body") or "").strip()]


def _source(s):
    return (s.get("slide") or {}).get("file") or s.get("scope") or ""


def _pages(s):
    slide = s.get("slide") or {}
    start, end = slide.get("start"), slide.get("end")
    if type(start) is not int or start < 1:
        return []
    if type(end) is int and end > start:
        # The full range stays available in slide even for unusually large spans.
        return list(range(start, end + 1)) if end - start < 500 else [start, end]
    return [start]


def _term(s):
    title = s.get("title", "")
    bilingual = re.fullmatch(r"(.+?)\s*[（(]([a-zA-Z][^()（）]*)[)）]\s*", title)
    return {"title": title, "term": bilingual[1].strip() if bilingual else title,
            "en": bilingual[2] if bilingual else "", "def": s.get("body", ""),
            "scope": _source(s), "refs": s.get("refs", []), "kp_id": study_coach.point_id(s)}


def _document(row, points, n_terms):
    return {"doc_id": row["document_id"], "title": row["title"], "chapter": row["chapter"],
            "data_source": "study_coach", "kind": "lecture", "in_library": True,
            "n_kps": len(points), "n_terms": n_terms, "terms_state": "ok" if n_terms else "empty",
            "terms_source": "study_coach", "has_outline": bool(points)}


def _list(conn, legacy):
    # Legacy lists also contain empty placeholders for textbooks and exams.
    decks = {row[0] for row in conn.execute("SELECT id FROM documents WHERE role='courseware'")}
    documents = {r["doc_id"]: r for r in legacy.get("documents", [])
                 if r["doc_id"] in decks or r.get("artifact_state") != "none" or r.get("n_terms")}
    found = False
    for row in conn.execute("""SELECT o.document_id,o.title,o.chapter,o.payload FROM study_coach_outputs o
                            JOIN documents d ON d.id=o.document_id WHERE o.kind='lecture'"""):
        try:
            sections = json.loads(row["payload"])
            if not isinstance(sections, list) or not all(isinstance(s, dict) for s in sections):
                continue
        except (TypeError, ValueError):
            continue
        total = sum(s.get("section_kind") == "terms" for s in sections)
        documents[row["document_id"]] = _document(row, _points(sections), total)
        found = True
    if not found:
        return legacy
    return {**legacy, "documents": list(documents.values()), "n": len(documents),
            "data_source": "study_coach_and_artifact"}


def _outline(doc, points, sections):
    roots = []
    groups = {}
    decks = {_source(s) for s in points}
    for s in points:
        parents = list(s.get("outline") or [])
        if parents and parents[-1] == s["title"]:
            parents.pop()
        if len(decks) > 1:
            parents.insert(0, _source(s) or "未指定课件")
        target = roots
        for i, name in enumerate(parents):
            key = tuple(parents[:i+1])
            if key not in groups:
                group = {"name": name, "children": []}
                groups[key] = group
                target.append(group)
            target = groups[key]["children"]
        ident = study_coach.point_id(s)
        target.append({"name": s["title"], "kp_id": ident, "lkp_id": ident, "lkp_ready": True,
                       "pages": _pages(s), "courseware": _source(s), "children": []})
    supplements = [{"name": s["title"], "kp_id": study_coach.point_id(s), "kind": s["section_kind"],
                    "courseware": _source(s)} for s in sections if s.get("section_kind") in ("exam", "memory")]
    return {**doc, "tree": roots, "supplements": supplements,
            "lkp_total": len(points), "has_structure": bool(points),
            "message": "可用 read_point 按 doc_id 与 kp_id 读取精讲正文。" if points
            else "本章已有其他成果，尚无精讲正文。请先指定课件生成精讲。"}


def _point(s):
    return {"kp_id": study_coach.point_id(s), "name": s["title"], "node_path": s.get("outline") or [],
            "pages": _pages(s), "courseware": _source(s), "summary": s.get("body") or ""}


def _detail(doc, sections, kid):
    for s in sections:
        if study_coach.point_id(s) == kid:
            study_coach._reader_source_states([s], {})
            return {**doc, **_point(s), "section_kind": s.get("section_kind") or "lecture",
                    "sources": s.get("refs") or [], "slide": s.get("slide") or {},
                    "note_count": len(study.notes_for(kid, doc_id=doc["doc_id"]))}
    raise ValueError("当前精讲中未找到该知识点，请先用 read_outline 重新取得本讲义的 kp_id。")


def _flow(conn, doc, points, terms):
    # One lecture can contain multiple decks. Scores belong to each whole deck.
    courses = []
    has_attempts = review_selftest._has_attempts(conn)
    for course in review_selftest._courses(conn).values():
        ids = [p["point_id"] for p in course["points"].values() if p["document_id"] == doc["doc_id"]]
        if not ids:
            continue
        latest = None
        if has_attempts:
            latest = conn.execute("""SELECT completed_at,score FROM review_selftest_attempts
                                 WHERE course_id=? AND status='done' AND score IS NOT NULL
                                 ORDER BY completed_at DESC,rowid DESC LIMIT 1""", (course["id"],)).fetchone()
        courses.append({"course_id": course["id"], "title": course["title"], "kp_ids": ids,
                        "exists": bool(latest),
                        "familiarity": latest["score"]/100 if latest else None,
                        "completed_at": latest["completed_at"] if latest else None})
    return {**doc, "ok": True, "doc": {"id": doc["doc_id"], "title": doc["title"]},
            "kps": [{"kp_id": study_coach.point_id(s), "name": s["title"], "pages": _pages(s),
                     "courseware": _source(s)} for s in points],
            "terms": {"n": len(terms), "titles": [term["title"] for term in terms]},
            "notes": {"n_notes": len(study.notes_for(doc_id=doc["doc_id"]))},
            "courses": courses, "selftest": courses[0] if len(courses) == 1 else None,
            "message": "熟悉度按整份课件的最近一次有效自测显示。空值表示暂无有效成绩。可用 read_point 看正文、read_terms 查名词。"
                       if points else "本章还没有精讲正文，请先指定课件生成精讲。"}


def _binding(conn, doc, sections, terms):
    key = doc["chapter"]
    chapter = study_coach.chapters(conn).get(key)
    exam = [s.get("body") or "" for s in sections if s.get("section_kind") == "exam"]
    result = {**doc, "ok": True, "binding": None, "terms": terms, "exam_focus": exam}
    if not chapter or not re.fullmatch(r"\d+:\d+", key):
        result["warning"] = "当前教材目录中找不到讲义的章节。请用 read_textbooks 和 read_chapters 核对原教材。"
    else:
        book, number = map(int, key.split(":"))
        result["binding"] = {"book_id": book, "book_title": chapter["source"], "chapter": number,
                             "chapter_name": re.sub(r"^第\s*\d+\s*章\s*", "", chapter["label"])}
    return result


def chapter_counts(d, inventory):
    """Join the bank's active counts with lecture headers, including empty chapters.

    Use the canonical chapter keys. A title shared by two books or a similarly
    named file must never make a question count twice. No body or answer is read.
    """
    chapters = {entry["key"]: dict(entry, count=0, lectures=[])
                for entry in inventory.get("chapters", [])}
    for row in inventory.get("groups", []):
        key = row["key"]
        chapters.setdefault(key, {"key": key, "label": row["label"], "lectures":[]})["count"] = row["count"]
    with closing(d._conn(readonly=True)) as conn:
        if study_coach.db_has_outputs(conn):
            for row in conn.execute("""SELECT o.document_id,o.chapter,o.title FROM study_coach_outputs o
                    JOIN documents d ON d.id=o.document_id WHERE o.kind='lecture' ORDER BY o.document_id"""):
                key = row["chapter"]
                if not key:
                    continue
                entry = chapters.setdefault(key, {"key":key, "label":row["title"], "count":0, "lectures":[]})
                entry["lectures"].append({"id":row["document_id"], "title":row["title"]})
    return {"total_questions":sum(r["count"] for r in chapters.values()),
            "chapters_with_counts":list(chapters.values()),
            "scope_note":"原题条数按已归属的题库章节统计，空章也列出。未归章单列。lectures 是本章课件精讲清单。此查询不返回题干和答案。"}


def query(d, path, dispatch):
    route, _, query_string = path.partition("?")
    args = parse_qs(query_string)
    doc_id = int(args.get("doc_id", ["0"])[0])
    with closing(d._conn(readonly=True)) as conn:
        if not study_coach.db_has_outputs(conn):
            return None
        if not doc_id:
            if route in (_OUTLINE, _TERMS):
                return _list(conn, dispatch("GET", path, {}))
            return None
        row = conn.execute("""SELECT o.document_id,o.chapter,o.title,o.payload FROM study_coach_outputs o
                              JOIN documents d ON d.id=o.document_id
                              WHERE o.kind='lecture' AND o.document_id=?""", (doc_id,)).fetchone()
        if row is None:
            return None
        sections = json.loads(row["payload"])
        if not isinstance(sections, list) or not all(
                isinstance(s, dict) and isinstance(s.get("title"), str)
                and isinstance(s.get("body"), str)
                and isinstance(s.get("refs") or [], list)
                and isinstance(s.get("slide") or {}, dict)
                and isinstance(s.get("outline") or [], list)
                and all(isinstance(part, str) for part in (s.get("outline") or []))
                and isinstance(_source(s), str)
                and (s.get("section_kind") != "memory" or s.get("scope")) for s in sections):
            raise ValueError("保存的精讲结构不完整，请在知识点页检查该讲义。")
        points = _points(sections)
        glossary = [s for s in sections if s.get("section_kind") == "terms"]
        doc = _document(row, points, len(glossary))
        if route == _OUTLINE:
            return _outline(doc, points, sections)
        if route == _POINT:
            return _detail(doc, sections, args.get("kp_id", [""])[0])
        terms = [_term(s) for s in glossary]
        if route == _TERMS:
            return {**doc, "terms": terms, "message": "" if terms else
                    "本讲义尚无重点名词。可用 read_chapter_glossary 查询整章，或请操作台整理。"}
        if route == _FLOW:
            return _flow(conn, doc, points, terms)
        if route == _BINDING:
            return _binding(conn, doc, sections, terms)
