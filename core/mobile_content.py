"""Subject-scoped, read-only collection of selectable Study Agent content."""
import hashlib
import json
import re
from pathlib import Path

from . import question_bank, question_exam_tags, review_scope, share_content, study, study_coach


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def key(*values):
    return hashlib.sha256(encode(values)).hexdigest()[:24]


def text(value):
    return str(value or "").strip()


def _chapter(title):
    return re.sub(r"\s*·\s*(课件精讲|名词解释|考点聚焦|重点名词|章节自测)$", "", title).strip()


def _refs(section):
    labels = []
    for ref in section.get("refs") or []:
        name = Path(text(ref.get("name"))).name
        start, end = ref.get("start"), ref.get("end")
        if name and start:
            label = f"{name} 第 {start}" + (f"–{end}" if end and end != start else "") + " 页"
            if label not in labels:
                labels.append(label)
    return labels


def _row(kind, identity, title, body, chapter="", source="", **kw):
    return dict(id=kind+"_"+key(identity), kind=kind, title=text(title) or source or "未命名",
                body=text(body), chapter=chapter or "待归章", source=source, **kw)


def _coach(conn, labels):
    if not study_coach.db_has_outputs(conn):
        return
    # Lecture outputs can also include terms and exam sections saved separately.
    seen = set()
    for row in conn.execute("SELECT * FROM study_coach_outputs ORDER BY chapter,kind!='lecture',kind"):
        chapter = labels.setdefault(row["chapter"], _chapter(row["title"]))
        for section in json.loads(row["payload"]):
            kind = section.get("section_kind") or row["kind"]
            kind = {"terms":"term", "exam":"exam_focus"}.get(kind, kind)
            if kind not in ("term", "exam_focus", "memory", "selftest", "lecture"):
                kind = "excerpt"
            slide = section.get("slide") or {}
            page = slide.get("start")
            pid = study_coach.point_id(section)
            title, body = text(section.get("title")), text(section.get("body"))
            file = Path(str(slide.get("file") or "")).name
            identity = (row["chapter"], kind, pid, title if not file else file)
            if identity in seen or not body:
                continue
            seen.add(identity)
            refs = _refs(section)
            if refs:
                body += "\n\n出处 · " + "、".join(refs)
            extra = {}
            if page:
                extra["page"] = page
            if section.get("outline"):
                extra["outline"] = [str(v) for v in section["outline"]]
            if kind == "term":
                en = re.search(r"[（(]([A-Za-z][^（）()]+)[）)]", title)
                if en:
                    extra["english"] = en[1]
            yield _row(kind, identity, title, body, chapter, file or row["title"], extra=extra,
                       point=pid, slide=slide, deck=file, chapter_key=row["chapter"])


def _books(conn, target, labels, seen):
    for obj in conn.execute("SELECT id,title,content_hash,extra FROM documents WHERE role='textbook'"):
        doc = dict(obj)
        root = Path(target["log_dir"]) / "knowledge"
        for path in sorted(share_content.artifact_paths(target["log_dir"], doc["id"])):
            if path.resolve().parent != root.resolve():
                continue
            pattern, n = share_content._chapter_info(path.name[len(str(doc["id"])):])
            if not n:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if share_content.source_invalid(doc, data, path):
                continue
            ck = f"{doc['id']}:{n}"
            name = data.get("chapter_name") or (data.get("meta") or {}).get("chapter_name", "")
            ch = labels.setdefault(ck, f"第 {n} 章 {name}".strip())
            def record(kind, title, body, **kw):
                return _row(kind, (doc["content_hash"], n, title, body), title, body, ch,
                            doc["title"], chapter_key=ck, **kw)
            if "预习总结" in pattern:
                for sub in data.get("subsections") or []:
                    lines = [text(sub.get("why"))]
                    for item in sub.get("core") or []:
                        if isinstance(item, dict):
                            lines.append(f"**{item.get('term','')}**　{item.get('desc','')}")
                    lines.extend("易错 · "+str(x) for x in sub.get("pitfalls") or [])
                    recall = [{"q":text(x.get("q")), "a":text(x.get("a"))}
                              for x in sub.get("self_check") or [] if isinstance(x,dict) and x.get("q")]
                    lines.extend(x["q"]+"\n\n参考答案 · "+x["a"] for x in recall)
                    yield record("preview", sub.get("title"), "\n\n".join(lines), extra={"recall":recall})
                continue
            for point in data.get("points") or []:
                lines = [text(point.get("summary"))] + ["- "+str(x) for x in point.get("key_points") or []]
                for field, label in (("memory_tip","记忆提示"), ("pitfall","易错点")):
                    if point.get(field):
                        lines.append(label+" · "+text(point[field]))
                lines.extend(text(x.get("question"))+"\n\n参考答案 · "+text(x.get("answer"))
                             for x in point.get("questions") or [] if isinstance(x, dict))
                yield record("textbook", point.get("title"), "\n\n".join(lines))
            for term in data.get("terms") or []:
                if not isinstance(term,dict):
                    continue
                name = text(term.get("term"))
                en = text(term.get("en"))
                if (ck, name) not in seen:
                    yield record("term", name+(f"（{en}）" if en else ""), term.get("definition"), extra={"english":en})
            for i, focus in enumerate(data.get("exam_focus") or [], 1):
                if isinstance(focus, str):
                    yield record("exam_focus", f"{ch} · 教材考点 {i}", focus)


def _private(conn, target, points):
    if share_content.has_table(conn,"review_selftest_attempts"):
        for row in conn.execute("SELECT id,questions,marks FROM review_selftest_attempts WHERE status='done' ORDER BY completed_at DESC"):
            marks = {v["question_id"]:v for v in json.loads(row["marks"])}
            for q in json.loads(row["questions"]):
                m = marks.get(q["id"], {})
                if m.get("excluded") or (not m.get("answer") and not q.get("answer")):
                    continue
                src = points.get(q.get("point_id"), {})
                yield _row("selftest", (row["id"],q["id"]), review_scope.display_prompt(q), m.get("answer") or q["answer"], src.get("chapter"),
                           "课件自测", link=src.get("id"), wrong=m.get("correct") is False,
                           deck=src.get("deck",""), chapter_key=src.get("chapter_key"))
    root = Path(target["notes_dir"]).resolve()
    for path in sorted(root.glob("*.md")):
        if path.resolve().parent != root:
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        meta = study.parse_note_meta(raw)
        src = points.get(meta.get("kp_id"), {})
        yield _row("note",path.name,meta.get("title") or path.stem,study.note_body(raw),src.get("chapter"),
                   "个人笔记",link=src.get("id"),deck=src.get("deck",""))


def collect(conn, target, chats=()):
    labels = {}
    rows = list(_coach(conn, labels))
    seen = {(r["chapter_key"], re.split("[（(]", r["title"])[0].strip()) for r in rows if r["kind"]=="term"}
    rows.extend(_books(conn, target, labels, seen))
    if share_content.has_table(conn, "question_bank_items"):
        items = question_bank.exam_items(conn)
        question_exam_tags.decorate(conn, items)
        for item in items:
            tag = item.get("exam_tag",{})
            rows.append(_row("question", item["share_item_id"], item.get("stem") or f"第 {item.get('number','')} 题",
                             "", labels.get(item["chapter"], item.get("chapter_name")), item["title"],
                             chapter_key=item["chapter"], item=item, qtype=question_bank._practice_kind(item),
                             tag=tag.get("tag","") if tag.get("status")=="done" else ""))
    points = {r["point"]:r for r in rows if r.get("point") and r["kind"]=="lecture"}
    rows.extend(_private(conn,target,points))
    for chat in chats:
        if not isinstance(chat,dict) or not isinstance(chat.get("title"),str) or not isinstance(chat.get("body"),str):
            raise ValueError("所选问答格式无效")
        rows.append(_row("excerpt", (chat["title"],chat["body"]), chat["title"],chat["body"],source="问答摘录"))
    return {r["id"]:r for r in rows if r["kind"]=="question" or r["body"]}


def catalog(rows):
    chapters = {}
    for row in rows.values():
        if row.get("deck") and row.get("chapter_key"):
            chapters.setdefault(row["chapter_key"],set()).add(row["deck"])
    fields = ("id","kind","title","chapter","source","deck","qtype","tag","wrong")
    return [{"title":r["title"][:180], **{k:r[k] for k in fields if k in r and k!="title"},
             "decks":[r["deck"]] if r.get("deck") else sorted(chapters.get(r.get("chapter_key"),())),
             "page":r.get("extra",{}).get("page"),"fingerprint":key(r)} for r in rows.values()]
