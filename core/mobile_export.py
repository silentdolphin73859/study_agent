"""Offline V3 and MobilePack V1 writer. Files are prepared from a fixed selection."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import zipfile
from datetime import date
from contextlib import closing
from collections import Counter, defaultdict

from . import mobile_questions as mq, study_coach, pdf_fidelity
from .mobile_content import encode, key, text

MIB = 1024 * 1024
ZIP_LIMIT, RAW_LIMIT, ENTRY_LIMIT = 16*MIB, 32*MIB, 8*MIB
LABEL = dict(term="重点名词", exam_focus="考点聚焦", memory="章末速记", lecture="课件精讲",
             preview="教材预习", textbook="教材精讲", note="笔记", excerpt="资料摘录", selftest="自测")
SHA = lambda b: hashlib.sha256(b).hexdigest()


def _image(ref, target):
    from PIL import Image
    if "digest" in ref:
        digest = ref["digest"]
        path = pdf_fidelity._asset_file(digest)
        if path.stat().st_size > pdf_fidelity.MAX_ASSET_BYTES:
            raise ValueError("原图过大")
        raw = path.read_bytes()
        if SHA(raw) != digest:
            raise ValueError("图片校验失败")
    else:
        raw = study_coach.source_pdf_page(ref["file"], int(ref["start"]), ref["version"],
                                          ref.get("crop"), raw_dir=target["raw_dir"], log_dir=target["log_dir"])
    with Image.open(BytesIO(raw)) as im:
        im.thumbnail((1440, 1600))
        out = BytesIO()
        im.convert("RGB").save(out, "PNG")
        return out.getvalue()


def _visuals(item):
    group = item.get("coach_group") or {}
    for title, seq in [("题干", item.get("pieces")), ("题图", item.get("visuals")),
                       *[("选项 "+k, v) for k,v in (item.get("option_pieces") or {}).items()],
                       ("答案", item.get("answer_pieces")), ("答案图", item.get("answer_visuals"))]:
        for part in seq or ():
            if part.get("asset") or part.get("type","").endswith("_crop"):
                yield title, {"digest": (part.get("asset") or {}).get("sha256","")}
    for title, refs in [("共用选项",group.get("figures")), ("题图",item.get("coach_figures")),
                        ("答案图",item.get("coach_answer_figures"))]:
        for ref in refs or ():
            yield title, ref


def _revision(directory, pack_id, digest):
    # Persist only opaque identifiers, never exported questions or notes.
    with closing(sqlite3.connect(Path(directory)/"mobile-revisions.sqlite3", timeout=15)) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS versions (id TEXT PRIMARY KEY, digest TEXT, rev INTEGER)")
        c.execute("""INSERT INTO versions VALUES (?,?,1) ON CONFLICT(id) DO UPDATE SET
                     rev=rev+(digest<>excluded.digest),digest=excluded.digest""",(pack_id,digest))
        return c.execute("SELECT rev FROM versions WHERE id=?", (pack_id,)).fetchone()[0]


def _archive(files, pack_id, revision):
    manifest = dict(format="study-agent-mobile", format_version=1, pack_id=pack_id, revision=revision,
                    files=[dict(path=p, bytes=len(b), sha256=SHA(b)) for p,b in files.items()])
    buf = BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        z.writestr("manifest.json",encode(manifest))
        for p,b in files.items():
            z.writestr(p,b)
    return buf.getvalue()


def _question_body(item, answer):
    opts = item.get("options") or (item.get("coach_group") or {}).get("options") or []
    pieces = [text(item.get("stem")), mq._pieces(item.get("pieces"))]
    pieces.extend(str(o) for o in opts)
    for k,v in (item.get("option_pieces") or {}).items():
        if mq._pieces(v):
            pieces.append(f"{k}. {mq._pieces(v)}")
    if answer:
        pieces.append("原文答案 · "+answer)
    return "\n\n".join(dict.fromkeys(p for p in pieces if p)) or "参见随附原图。"


def _match(rows):
    """Link to selected lecture nodes only when supported by page, title or explicit IDs."""
    topics = defaultdict(list)
    focuses = defaultdict(list)
    for r in rows:
        if r["kind"]=="exam_focus" and r.get("chapter_key"):
            focuses[r["chapter_key"]].append(r)
        if r["kind"] == "lecture":
            topics[r.get("chapter_key")].append(r)
    for r in rows:
        r["related"] = [r["link"]] if r.get("link") else []
        if r["kind"]=="exam_focus" and r.get("chapter_key"):
            focuses[r["chapter_key"]].append(r)
        if r["kind"] == "lecture":
            continue
        if r.get("tag"):
            r["related"].extend(f["id"] for f in focuses.get(r.get("chapter_key"),[])
                                if r["tag"] in f["title"] or r["tag"] in f["body"])
        title = re.split("[（(]",r["title"])[0]
        for node in topics.get(r.get("chapter_key"),[]):
            if r.get("deck") and r["deck"] != node.get("deck"):
                continue
            if (r["kind"]=="memory" or (r.get("tag") and r["tag"] in node["title"])
                    or (r["kind"]=="term" and len(title)>1 and title in node["body"])
                    or (len(node["title"])>2 and node["title"] in r["title"]+r["body"])):
                r["related"].append(node["id"])


def _unsafe(value):
    if isinstance(value,dict):
        return any(_unsafe(x) for x in value.values())
    if isinstance(value,(list,tuple)):
        return any(_unsafe(x) for x in value)
    return isinstance(value,str) and (mq._PATH.search(value) or re.search(
        r"(?i)\b(?:sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{20,}|bearer\s+\S{16,})",value))


def _resource_id(course, r):
    # Android currently sorts each chapter by resource id. Preserve the slide order.
    page = int(r.get("extra",{}).get("page") or 0)
    deck = key(r.get("deck",""))[:10] if r["kind"]=="lecture" else "z"
    return f"r_{deck}_{page:06d}_"+key(course,r["id"])


def _items(rows, target, settings, warnings, progress):
    course = settings["course"]
    zip_mode = settings["format"]=="zip"
    used = set()
    _match(rows)
    resources = {r["id"]:_resource_id(course,r) for r in rows}
    for pos,r in enumerate(rows,1):
        progress(pos, r["title"][:50])
        rid,kind,ch = r["id"],r["kind"],r["chapter"]
        qid = "q_"+key(course,rid)
        res_id = resources[rid]
        source = r["source"]
        def warn(msg):
            warnings.append(f"{ch} · {r['title'][:50]} — {msg}")
        item = r.get("item")
        link = dict(chapter=ch, origin="original" if item else "derived", answer_source="none",
                    original_type=r.get("qtype",kind), source_label=source)
        q, refs = None, []
        body = r["body"]
        notice = ""
        if item:
            q, reason = mq.convert(item,course,qid,allow_ai=settings.get("ai") is True)
            parts = [text(item.get("answer")), mq._pieces(item.get("answer_pieces"))]
            answer = "\n\n".join(dict.fromkeys(p for p in parts if p))
            if q:
                q["chapter"]=ch
                link["answer_source"]="source" if answer else "ai_reference"
                if answer:
                    link["original_answer"]=answer
                notice = reason
            elif not zip_mode:
                warn("未导出 · "+reason)
                continue
            else:
                notice = "仅阅读 · "+reason
                body = _question_body(item,answer)
                if not answer and settings.get("ai") and (item.get("exam_reference_answer") or {}).get("answer"):
                    body += "\n\n【AI 参考答案】"+item["exam_reference_answer"]["answer"]
                refs = list(_visuals(item))
                kind = "excerpt"
        else:
            if kind=="selftest":
                body = r["title"]+"\n\n参考答案 · "+r["body"]
            if kind in ("term","selftest") or not zip_mode or settings.get("cards"):
                q = mq.card(qid,course,r["title"],r["body"],[LABEL[kind]],ch)
            if r.get("slide") and settings.get("images") and zip_mode:
                slide = r["slide"]
                start = int(slide.get("start") or 1)
                end = int(slide.get("end") or start)
                refs = [(f"课件第 {p} 页",dict(slide,start=p)) for p in range(start,end+1)]
        if _unsafe([ch, source, r["title"], body, q, link, r.get("extra")]):
            warnings.append(f"第 {pos} 项含本机路径或疑似密钥，已跳过。")
            continue
        if notice:
            warn(notice)
        if q:
            stem = q["stem"]
            if stem in used:
                suffix = f"（{ch} · {source} · {qid[-6:]}）"
                q["stem"] = stem+suffix
                warn("同题干已加出处以区分")
            used.add(q["stem"])
            link["question_id"]=qid
        entries,assets = [],{}
        if zip_mode and body:
            extra = dict(r.get("extra",{}))
            if kind=="selftest":
                extra["answer_md"]=r["body"]
            main = dict(id=res_id,kind=kind,course=course,chapter=ch,title=r["title"],body_md=body,
                        source_label=source, related_ids=[resources[x] for x in r["related"] if x in resources],**extra)
            entries.append(main)
            distinct = set()
            for name,ref in refs:
                try:
                    data = _image(ref,target)
                except (OSError,RuntimeError,KeyError,TypeError,ValueError,IndexError,ImportError):
                    warn(name+"无法读取，已保留文字和提示")
                    main["body_md"] += f"\n\n[{name}未能导出，请核对电脑端原件]"
                    continue
                path = "assets/slide-"+str(int(SHA(data)[:15],16)+1)+".png"
                if path in distinct:
                    continue
                distinct.add(path)
                assets[path] = data
                if "asset" not in main:
                    main["asset"]=path
                    if item:
                        main["source_label"]+=f" · {name}"
                else:
                    child = dict(id=res_id+"_"+key(path),kind="excerpt",course=course,chapter=ch,
                                 title=r["title"]+" · "+name,body_md=name,asset=path,source_label=source,
                                 related_ids=[res_id])
                    entries.append(child)
                    main["related_ids"].append(child["id"])
        if q:
            link["resource_ids"] = [res_id] if entries else [resources[x] for x in r["related"] if x in resources]
        yield (rid,q,link,entries,assets)


def build(rows, target, settings, save, progress=lambda *args: None):
    """Write each validated part separately so large subjects never require one giant blob."""
    course = settings["course"].strip()
    mode = settings["format"]
    warnings, counts, reports = [], Counter(), []
    if mode not in ("json","zip") or not course or len(course)>120 or _unsafe(course):
        raise ValueError("请核对手机课名与导出格式")
    settings = {**settings, "course":course}
    if not rows:
        raise ValueError("请选择至少一项学习内容")
    rows = sorted(rows,key=lambda r:(r["chapter"],r.get("deck","")))
    serial = 0

    def part(group):
        nonlocal serial
        files, items, questions, links = {}, [], [], []
        for rid,q,link,entries,assets in group:
            if q:
                questions.append(q)
                links.append(dict(link))
            items.extend(dict(x) for x in entries)
            files.update(assets)
        pack_id = "sa_"+key(target["slug"],course,sorted(row[0] for row in group))
        ids = {x["id"] for x in items}
        for x in items:
            x["related_ids"]=list(dict.fromkeys(k for k in x["related_ids"] if k in ids))
        for link in links:
            link["resource_ids"]=list(dict.fromkeys(k for k in link["resource_ids"] if k in ids))
        fallback = not questions and items and settings.get("compat",True)
        if fallback:
            x=items[0]
            q=mq.card("c_"+key(course,x["id"]),course,"阅读回顾 · "+x["title"],x["body_md"],["阅读回顾"],x["chapter"])
            questions.append(q)
            links.append(dict(question_id=q["id"],chapter=x["chapter"],resource_ids=[x["id"]],
                              origin="derived",answer_source="none",original_type=x["kind"],source_label=x["source_label"]))
        name = course+" · "+(group[0][2]["chapter"] if group[0][2]["chapter"]==group[-1][2]["chapter"] else "综合复习")
        meta = dict(pack_id=pack_id,pack_name=name,author="Study Agent",created_at=date.today().isoformat())
        wire = encode(dict(schema_version=3,pack=meta,questions=questions))
        if mode=="json":
            data = wire if len(wire)<=ZIP_LIMIT else None
        else:
            if questions:
                files["questions.json"]=wire
            files["resources.json"]=encode(dict(items=items,question_links=links))
            data = None
            if (max(map(len,files.values()))<=ENTRY_LIMIT and
                    sum(map(len,files.values()))+len(files)*256+512<=RAW_LIMIT):
                probe = _archive(files,pack_id,1000000)
                if len(probe)<=ZIP_LIMIT-64:
                    digest = key([(path,SHA(b)) for path,b in files.items()])
                    rev = _revision(target["log_dir"],pack_id,digest)
                    data = _archive(files,pack_id,rev)
        if data is None:
            if len(group)<2:
                raise ValueError(f"单条内容超过手机限制，请关闭原页图或单独处理「{group[0][2]['source_label']}」。")
            mid=len(group)//2
            part(group[:mid])
            part(group[mid:])
            return
        serial+=1
        counts.update(q["type"] for q in questions)
        counts["resources"]+=len(items)
        counts["images"]+=sum(k.startswith("assets/") for k in files)
        if fallback:
            warnings.append(f"第 {serial} 包为阅读内容，已附一张「{questions[0]['stem'][:50]}」兼容当前手机端。")
        elif not questions:
            warnings.append(f"第 {serial} 包仅供阅读，旧版手机首次导入可能失败，请更新客户端或开启兼容卡。")
        reports.append(dict(index=serial,bytes=len(data),questions=len(questions),resources=len(items),
                            title=name,pack_id=pack_id))
        save(serial,data)

    group, size = [], 0
    for entry in _items(rows,target,settings,warnings,progress):
        amount = sum(map(len,entry[4].values())) + len(encode(entry[:4]))
        if group and size+amount>ZIP_LIMIT-65536:
            part(group)
            group,size=[],0
        group.append(entry)
        size+=amount
    if group:
        part(group)
    if len(reports)>1:
        warnings.append("已自动分包。各包可独立导入，仅保留同包内的跳转关联。")
    return dict(files=reports, counts=dict(counts), warnings=warnings, selected=len(rows),
                format=mode,course=course)
