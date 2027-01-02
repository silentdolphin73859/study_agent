"""Offline end-to-end checks for the deck index, verified edges and restart safety."""
from contextlib import closing
import hashlib
import json
import sqlite3
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch


def check(root):
    for key in list(os.environ):
        if key.startswith("KB_") or key.endswith(("_API_KEY", "_API_TOKEN")):
            del os.environ[key]
    os.environ["KB_HOME"] = str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    import pymupdf
    from core import (config, db, subjects, starter, study_coach as coach, embed,
                      lecture_groups as groups, lecture_map as lm)
    assert config.ROOT == root.resolve()
    subjects.restore()
    config.ensure_dirs()
    assert starter.install_example()
    file = "课件/graded.pdf"
    path = config.RAW_DIR / file
    path.parent.mkdir(exist_ok=True)
    pair = (3, 21)
    clues = {3: "Adrenaline receptor bronchodilation", 21: "Adrenaline receptor contraindication"}
    def content(p):
        return clues.get(p, "" if p==20 else f"Unique subject item {chr(96+p)} at stage {p}.")
    with pymupdf.open() as doc:
        for n in range(1,25):
            page = doc.new_page(width=300, height=200)
            page.insert_text((30,60), content(n))
        doc.save(path, expand=255)
    def signals(p=3,score=.82,confidence=.94):
        return {p:dict(score=score, confidence=confidence, seconds=190, emphasis=2,
                       transcript="secret-transcript")}
    recording = {**signals(), **signals(4, confidence=.42), **signals(5,score=float("nan")),
                 **signals(25), **signals(7,score=2)}
    def lookup(name):
        return dict(recording) if name==file else {}
    signal_module = SimpleNamespace(page_signals=lookup)
    assert not lm.DeckMap({1:"",2:"课件目录",3:"章节总纲 第一节药物机制与药动学",4:""}).text
    with patch.dict(sys.modules, {"core.class_signals": signal_module}), closing(db.connect()) as conn:
        db.init_db(conn)
        chapter = starter.find_example(conn)["chapter"]
        from core import knowledge_links
        row = conn.execute("SELECT id, doc_id FROM chunks WHERE doc_id=? LIMIT 1",
                           (int(chapter.partition(":")[0]),)).fetchone()
        cid,doc = row["id"],row["doc_id"]
        legacy=dict(doc_id=doc,sources=[dict(chunk_ids=[cid],figure_desc=False)],material_kinds={})
        book=dict(legacy,doc_id=doc+1,evidence_doc_id=doc)
        evidence=knowledge_links._evidence(conn,[book,legacy,dict(book,evidence_doc_id=doc+1)])
        assert evidence[0][0]["source_type"]=="textbook"
        assert evidence[1][0]["source_type"]=="slide"
        assert evidence[2]==[]
        # Do not discard a relevant paragraph because it occurs after a page header.
        raw = "前一段概述。" * 64 + "受体兴奋后，心输出量增加。" + "之后讲解另一内容。" * 30
        score, excerpt = knowledge_links._excerpt_window(
            raw,knowledge_links._tokens("心脏与心输出量"),knowledge_links._tokens("受体兴奋后"))
        assert score > 0 and "心输出量增加" in excerpt and excerpt in raw and len(excerpt)<=220
        assert knowledge_links._excerpt_window("短句。", set(),set()) == (0,"短句。")
        assert knowledge_links._excerpt_window(raw,set(),set())[1] == raw[:220]
        assert knowledge_links._excerpt_window(raw,{"模糊探索"},set())[1] == raw[:220]
        with closing(sqlite3.connect(":memory:")) as isolated:
            isolated.row_factory=sqlite3.Row
            isolated.execute("CREATE TABLE chunks(id INTEGER,doc_id INTEGER,source_ref TEXT,text TEXT)")
            isolated.executemany("INSERT INTO chunks VALUES (?,?,?,?)",
                [(i,99 if i!=4 else 100, "p."+str(i), t)
                 for i,t in enumerate(["其他资料"*40,"表格"*64,raw,raw],1)])
            test=dict(book, name="受体兴奋",summary="心输出量增加",evidence_doc_id=99,
                      sources=[dict(chunk_ids=[1,2,4,3,3],figure_desc=False)])
            excerpts=knowledge_links._evidence(isolated,[test])[0]
            assert [x["chunk_id"] for x in excerpts]==[3,1]
            assert all(x["source_type"]=="textbook" for x in excerpts)
            assert excerpts[0]["partial_excerpt"] and "心输出量增加" in excerpts[0]["excerpt"]
        def make(kind="lecture", files=(file,), status="split"):
            t=coach.Task(conn,dict(chapter=chapter,kind=kind,files=list(files)),integrated=True)
            if kind=="lecture":
                t.sources["f1"]["conversion"]={"status":status}
            return t
        # Exam reads may use a prepared page, a cached source index, or a
        # targeted OCR miss. They must never build the entire source index.
        import zlib
        from core import coach_question_pages as qp
        scan_file="考试资料/scans.pdf"
        scan_path=config.RAW_DIR / scan_file
        scan_path.parent.mkdir(parents=True,exist_ok=True)
        with pymupdf.open() as pdf:
            for _ in range(6):
                pdf.new_page(width=320,height=150)
            pdf.save(scan_path)
        digest=db.sha256_file(scan_path)
        cache=qp.pdf_fidelity._cache()/"coach-page-text-v1"/f"{digest}-{config.OCR_DPI}.json"
        cache.parent.mkdir(parents=True,exist_ok=True)
        cache.write_text(json.dumps({"1":"index", "2":"cached second page", "3":None, "6":"outside"}),"utf-8")
        def prepared(hash_value):
            row=dict(raw="E=mc^2",page=1,type="formula",id="x",source_sha256=hash_value,order=1)
            return zlib.compress(json.dumps(dict(version=qp.pdf_questions.MATERIAL_VERSION,
                                      chapters=[dict(rows=[row])])).encode())
        scanned=[]
        def page_ocr(source,pages,dpi,engine):
            assert source==scan_path and len(pages)==1
            scanned.extend(pages)
            return SimpleNamespace(blocks=[SimpleNamespace(page=i,text=f"ocr{i}") for i in pages if i!=4])
        with patch.object(qp,"_prepared_payload",return_value=prepared(digest)), \
             patch.object(qp,"_review_engine",return_value=object()), \
             patch.object(qp.extract,"ocr_pdf_pages",side_effect=page_ocr):
            exam=make("exam",[scan_file])
            raw=exam.read("f1",1,4)["units"]
            assert [x["origin"] for x in raw]==["数据库保真资料","已有摘题页索引","本机按页识别","需核原图"]
            assert [x["text"] for x in raw[:3]]==["$$E=mc^2$$","cached second page","ocr3"]
            assert scanned==[3,4] and not any(k in exam.pages["f1"] for k in [5,6])
            assert "coach_picture" in raw[3]["text"]
            citation=dict(title="公式成立条件",body="依据实际题目比较近似条件和单位。",refs=[dict(source="f1",start=4)])
            rejected=exam.stage([citation])
            assert rejected["accepted"]==0 and "coach_picture" in rejected["rejected"][0]["reason"]
            exam.picture_checked.add(("f1",4))
            assert exam.stage([citation])["accepted"]==1
            assert make("exam",[scan_file]).read("f1",3)["units"][0]["text"]=="ocr3"
            assert scanned==[3,4]
            with patch.object(qp,"_prepared_payload",return_value=prepared("wrong")):
                assert make("exam",[scan_file]).read("f1",1)["units"][0]["text"]=="index"
            with patch.object(qp.pdf_fidelity,"cached_structure",return_value={"rows":[
                dict(page=1,raw="primary",type="paragraph",source_sha256=digest),
                dict(page=2,raw="stale",type="paragraph",source_sha256="mismatch")]}):
                cached=make("exam",[scan_file]).read("f1",1,2)["units"]
                assert cached[0]["text"]=="primary" and cached[1]["text"]=="cached second page"
        def plan(t):
            return dict(task=t,scope=(chapter,"lecture",(file,)),prompt=t.prompt(native=True))
        current=coach.desk_plan(conn,dict(chapter=chapter,kind="lecture",summary="audit",files=[file]))
        master=current["task"]
        master.sources["f1"]["conversion"]={"status":"split"}
        assert master.deck_ranges
        with patch.object(lm,"DeckMap",side_effect=AssertionError("Planner created duplicate maps")):
            parts=groups.split(current)
        assert len(parts)==3 and len(master.pages["f1"])==24
        assert master.deck_signals["f1"]=={3:[3,.82,.94,190,2]}
        assert all(p["task"].deck_maps is master.deck_maps for p in parts)
        assert "3→21" in parts[0]["prompt"] and "讲授秒数" in parts[0]["prompt"]
        assert "无需逐项读图" in parts[0]["prompt"] and "1–2 张远页" in parts[0]["prompt"]
        assert all("本页原图可见" in p["prompt"] and "适用条件和例外" in p["prompt"] for p in parts)
        assert "讲授秒数" not in parts[1]["prompt"] and "secret-transcript" not in str(parts)
        assert r"\n本课件远页" not in parts[0]["prompt"]
        with patch.object(pymupdf,"open",side_effect=AssertionError("search reread a PDF")):
            hits=parts[0]["task"].find("f1","Adrenaline")["matches"]
            assert [r["unit"] for r in hits]==list(pair)
        assert not parts[0]["task"].opened and not parts[0]["task"].picture_checked
        probe=parts[0]["task"]
        probe.opened.update({("f1",3),("f1",21)})
        probe.picture_checked.add(("f1",3))
        incomplete=probe.stage([dict(title="probe",body="见课件第 21 页",slide=dict(source="f1",start=3),
                                     outline=["Model"],refs=[dict(source="f1",start=21)])])
        assert "核对目标页" in incomplete["rejected"][0]["reason"]
        probe.opened.clear()
        probe.picture_checked.clear()
        for part in parts:
            task = part["task"]
            key,lo,hi=task.span
            for page in range(lo,hi+1):
                ref=dict(source=key,start=page)
                evidence=task.invoke("coach_read",ref,conn)
                images=task.lecture_images(evidence)
                assert len(images)==1 and images[0][0]==page and images[0][1]
                result=task.stage([dict(title=f"Point {page}",body=content(page) or "Image-only comparison.",
                                      slide=ref,outline=["Model"],refs=[ref])])
                assert result["accepted"]==1,result
            task.invoke("coach_finish",{},conn)
            assert not groups.prepare_review(part)
            groups.checkpoint(part)
            part["reviewed"]=True
        # No active task ID, conversion status or unrelated signal can invalidate a valid page group.
        reloaded=groups.split(plan(make(status="reused")))
        assert all(p.get("reviewed") for p in reloaded)
        recording.update(signals(3,score=.97))
        changed=groups.split(plan(make()))
        assert [bool(p.get("reviewed")) for p in changed]==[False,True,True]
        recording.update(signals())
        prompt=groups.collect(current)
        assert "links" in prompt and list(pair) in master.link_options["f1"]
        # A visible, verified two-way link needs no extra summary work. Narrow
        # evidence, old lecture rows and one-way links should still be considered.
        sample=SimpleNamespace(staged=[dict(row) for row in master.staged])
        pages={r["slide"]["start"]:r for r in sample.staged}
        for start,end in (pair,pair[::-1]):
            pages[start]["body"]+=f"（课件第 {end} 页）"
            pages[start]["refs"]=[*pages[start]["refs"],dict(pages[end]["slide"])]
        assert not lm.summary_hint(sample)
        assert sample.link_options["f1"]==[]
        for changes in ({"checked_slide_refs":False},{"body":content(21)},{"refs":pages[21]["refs"][:1]},
                        {"refs":[dict(pages[3]["slide"],version="stale")]},
                        {"refs":[dict(pages[3]["slide"],file="other.pdf")]},
                        {"refs":[dict(pages[3]["slide"],start=1,end=24)]}):
            with patch.dict(pages[21],changes):
                assert "links" in lm.summary_hint(sample)
                assert list(pair) in sample.link_options["f1"]
        approved=[*pair,"机制"]
        bad=[[1,1,"机制"],[3,21,"不能引用"],[21,3,"机制"],[3,19,"对比"],"abc",None]
        assert lm.approved_links(master,"f1",[approved,approved,*bad])==[approved]
        assert not lm.approved_links(master,"f2",[approved])
        for refset in (master.opened,master.picture_checked):
            refset.remove(("f1",21))
            assert not lm.approved_links(master,"f1",[approved])
            refset.add(("f1",21))
        summary=dict(title="summary",body="Key points",section_kind="memory",scope="f1",
                     links=[approved,*bad],refs=[dict(source="f1",start=3)])
        assert master.invoke("coach_stage",dict(items=[summary]),conn)["accepted"]==1
        master.invoke("coach_finish",{},conn)
        with patch.object(embed,"embed_documents_cached",side_effect=lambda texts: np.ones((len(texts),512),dtype="float32")):
            master.commit(conn)
        knowledge_links.clear_cache()
        with patch.object(embed,"embed_documents_cached",side_effect=AssertionError("invalid target started embedding")):
            try:
                knowledge_links.find_links(99999,"missing",db_path=master.db_path,log_dir=config.LOG_DIR)
            except ValueError as exc:
                assert "没有找到" in str(exc),str(exc)
            else:
                raise AssertionError("missing knowledge point accepted")
        saved=next(b["sections"] for b in coach.library(conn,chapter)["outputs"] if b["kind"]=="lecture")
        rows={r["slide"]["start"]:r for r in saved if r.get("slide",{}).get("file")==file}
        assert len(rows)==24 and all(r["checked_slide_refs"] for r in rows.values())
        assert rows[3]["related_pages"]==[dict(page=21,kind="机制")]
        assert rows[21]["related_pages"]==[dict(page=3,kind="机制")]
        assert sum("related_pages" in r for r in saved)==2
        assert all("_approved_links" not in r for r in saved)
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        # The chapter quiz and exam feature use the same optional, independent metadata.
        with patch.object(coach.Task,"_file_pages",side_effect=AssertionError("unnecessary OCR")):
            for kind in ("selftest","exam"):
                for names in ((),(file,)):
                    worker=make(kind,names)
                    text=worker.prompt(native=True)
                    assert "讲授秒数" in text and "Point 3" in text
                    assert "Point 4" not in text and "secret-transcript" not in text
                    assert not worker.opened
                    if kind=="selftest":
                        assert "背景统计" in text and "必要数据" in text
        with patch.object(signal_module,"page_signals",side_effect=RuntimeError("Optional index busy.")):
            assert not make("exam").classroom_hint
        with patch.object(signal_module,"page_signals",return_value=signals(3,confidence=.3)):
            assert not make("selftest").classroom_hint
        # A v1.1.3 checkpoint is read without rewriting it, then removed after publication.
        prior_sources=[(k,v.get("file"),v.get("version"),v.get("conversion")) for k,v in master.sources.items()]
        prior_sig=[2,master.chapter,master.book_stamp,prior_sources,master.prompt(native=True)]
        old=hashlib.sha256(json.dumps(prior_sig,default=str).encode()).hexdigest()
        legacy=master.db_path.parent/".lecture-progress"/old/"f1-9-16.json"
        legacy.parent.mkdir(parents=True,exist_ok=True)
        parts[1]["checkpoint"].replace(legacy)
        resumed=make()
        restored=groups.split(plan(resumed))
        assert all(p.get("reviewed") for p in restored)
        assert legacy.exists() and restored[1]["legacy_checkpoint"]==legacy
        assert restored[1]["checkpoint"]!=legacy
        groups.clear_checkpoints(resumed)
        assert not legacy.exists()
        for part in parts:
            groups.checkpoint(part)
        # Do not attach a relation to a page from another file, revision or a partial export.
        partial={(file,3):{"slide":{"version":"v1"}}}
        incompatible={(file,21):{"slide":{"version":"v2"}},("other",21):{"slide":{"version":"v1"}}}
        for rows in (partial,{**partial,**incompatible}):
            lm.link_rows(rows,{file:{"_approved_links":[approved]}})
            assert all("related_pages" not in item for item in rows.values())
        stamp=path.stat()
        original=path.read_bytes()
        assert b"Adrenaline".hex().encode() in original
        path.write_bytes(original.replace(b"Adrenaline".hex().encode(), b"Irbatanine".hex().encode()))
        os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
        assert coach._version(path)==master.sources["f1"]["version"]
        assert not any(p.get("reviewed") for p in groups.split(plan(make())))
        try:
            master.commit(conn)
            raise AssertionError("Saved against a changed source")
        except ValueError as exc:
            assert "课件内容" in str(exc)
        os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+5_000_000_000))
        assert not make("exam",()).classroom_hint
        try:
            master.find("f1","Adrenaline")
            raise AssertionError("Returned results from a stale map")
        except ValueError:
            pass
    # Repeat with actual numeric storage and the published lecture, no audio or ASR needed.
    from core import class_alignment, class_signals
    path.write_bytes(original)
    os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    record={"policy":class_alignment._POLICY,"duration":98.0,"rows":[{
        "file":file,"start":0.0,"end":96.0,"speech":86.0,"confidence":.94,
        "page":3,"emphasis":1,"text":"transcript-to-filter"}]}
    ident=class_signals.register(class_signals.version(file),"1"*64,record,86.0)
    assert not class_signals.page_signals(file)
    class_signals.change(ident,"enable")
    assert 3 in class_signals.page_signals(file)
    with closing(db.connect()) as conn:
        exam=make("exam",())
        assert "讲授秒数" in exam.classroom_hint
        assert "classroom_use" in exam.prompt(native=True)
        info=exam.invoke("coach_sources",{},conn)
        assert info["classroom_candidates"]==exam.classroom_candidates
        assert len(exam.classroom_candidates)==1 and exam.classroom_candidates[0]["page"]==3
        assert set(exam.classroom_candidates[0])=={"page","deck","hint","title"}
        assert "transcript-to-filter" not in str(info)
        exam.staged=[dict(title="条件与作用辨析")]
        ok=dict(hint=1,section=1)
        for invalid in ([ok,ok],[dict(ok,hint=2)],[dict(ok,section=3)],[dict(ok,hint=True)],"1"):
            try:
                lm.exam_receipt(exam,invalid)
            except ValueError:
                pass
            else:
                raise AssertionError("unverified classroom use was accepted")
        assert "未报告" in lm.exam_receipt(exam,None)
        assert "未据此改变" in lm.exam_receipt(exam,[])
        assert "第3页 → 条件与作用辨析" in lm.exam_receipt(exam,[ok])
        exam.exam_answers=None
        exam.staged=[dict(exam.staged[0],body="同级考点比较适用条件以及作用差别。",refs=[{"start":1}])]
        exam.opened={("book",1)}
        exam.invoke("coach_finish",dict(classroom_use=[ok]),conn)
        assert "第3页" in exam.classroom_receipt
        assert "transcript-to-filter" not in exam.classroom_receipt
        assert "讲授秒数" in make("selftest",()).classroom_hint
        prompts=[p["prompt"] for p in groups.split(plan(make()))]
        assert "讲授秒数" in prompts[0] and all("讲授秒数" not in p for p in prompts[1:])
        assert all("transcript-to-filter" not in p for p in prompts)
        class_signals.change(ident,"disable")
        off=make("exam",())
        assert not off.classroom_hint and not off.classroom_candidates
        assert "classroom_candidates" not in off.invoke("coach_sources",{},conn)
        try:
            lm.exam_receipt(off,[ok])
        except ValueError:
            pass
        else:
            raise AssertionError("no invented classroom decisions")
        class_signals.change(ident,"remove")
    assert not class_signals.overview()
    # Cold local searches must not deadlock on their own MCP session. A real
    # competing task and direct requests from the UI still keep the guard.
    from tools import dashboard
    from core import classroom, study_console
    t={"id":"test","actions":[],"status":"running","calls":4,"_started":10.0,"_updated":34.0}
    thread={"id":"test-clock","turns":[t]}
    with patch.object(study_console.time,"monotonic",return_value=170.2):
        first=study_console.console._snapshot(thread)
        stale=study_console.console._snapshot(thread,since=first['revision'])
        assert stale['unchanged'] and stale['clock']=={"seconds":160,"quiet":136,"calls":4}
        t.update(status="done")
        study_console._changed(t)
    with patch.object(study_console.time,"monotonic",return_value=500.0):
        assert study_console._turn_clock(t)=={"seconds":160,"quiet":0,"calls":4}
    # A dropped exam worker must not start a second paid pass in the same turn.
    import threading
    desk = study_console.Console()
    topic = {"kind":"exam","chapter":chapter,"files":[],"summary":"核对题库考法"}
    req = {"name":"study_plan","arguments":topic}
    def ask():
        return desk.call_tool(thread, turn, req, None, None, None)
    thread = {"subject":subjects.current()}
    for end in ("release", "finish", "save_error", "saved"):
        turn = dict(calls=0, actions=[], activities=[], desk=True, plans={}, workers={}, token="turn",
                    completed_scopes={}, stop=threading.Event(), save_coach=lambda task:"写入测试完成")
        desk.active = thread, turn
        plan = ask()
        key = plan["task_id"]
        pending = turn["plans"][key]["task"]
        assert "book_original" in pending.prompt(native=True) and "next_unread_offset" in pending.prompt(native=True)
        try:
            pending.invoke("coach_picture", {"source":"book","page":1},None)
        except ValueError as exc:
            assert "切块" in str(exc) and "coach_read" in str(exc)
        else:
            raise AssertionError("book chunks were treated as a PDF")
        with patch.object(coach, "desk_plan",side_effect=AssertionError("duplicate exam registration")):
            assert ask()["task_id"] == key and ask()["reused"]
            assert desk.worker("turn", {"action":"split","task_id":key}) == {"groups":[]}
            running=desk.worker("turn", {"action":"begin","task_id":key})
            try:
                ask()
            except ValueError as exc:
                assert "正在运行" in str(exc)
            else:
                raise AssertionError("duplicate worker")
            if end == "release":
                with patch.object(pending, "invoke",side_effect=[
                    dict(total=52,unread=37),dict(total=52,unread=37),dict(total=52,unread=0)]):
                    for count,offset in [(15,0),(15,0),(52,45)]:
                        desk.call_tool(thread,turn,{"name":"coach_list_questions","arguments":{
                            "worker_id":running["worker_id"],"offset":offset}},None,None,None)
                        assert f"已读原题 {count}/52" in turn["activities"][-1]
                assert "待完成" in turn["activities"][-1]
            if end in ("save_error","saved"):
                pending.finished=True
            if end=="save_error":
                def fail_save(task):
                    raise ValueError("example")
                turn["save_coach"]=fail_save
            receipt=desk.worker("turn",{"action":"release" if end=="release" else "finish",
                                         "worker_id":running["worker_id"], "status":"error"})
            assert not turn["workers"]
            if end=="saved":
                assert receipt["status"]=="saved" and ask()["already_completed"]
                assert study_console._exam_outcome(turn,"done","complete","")==("done","complete","")
                continue
            assert receipt["reason"]=="paused" and ask()==receipt and not turn["plans"]
            replay=desk.worker("turn", {"action":"split","task_id":key})
            assert replay["paused"] and replay["message"]==receipt["message"]
            verdict=study_console._exam_outcome(turn,"done","claimed success","")
            assert verdict[:2]==("failed","") and "未保存" in verdict[2]
            assert study_console._exam_outcome(turn,"stopped","","")==("stopped","","")
            turn["completed_scopes"][("other","exam")]={"message":"另一章已保存"}
            verdict=study_console._exam_outcome(turn,"done","claimed success","")
            assert verdict[:2]==("partial","另一章已保存")
    bank_view = dashboard._console_dashboard.invoke("GET", "/api/question-bank", {}, subjects.current())
    assert bank_view["total_questions"] == 12 and bank_view["items"] == []
    assert sum(x["count"] for x in bank_view["chapters_with_counts"]) == 12
    assert all(not ({"payload","body","answer","prompt"} & set(r)) for r in bank_view["chapters_with_counts"])
    assert any(x["lectures"] for x in bank_view["chapters_with_counts"])
    allowed=[]
    def fake_links(*args,**kwargs):
        allowed.append(kwargs["allow_build"])
        return {"ok":True}
    with patch.object(dashboard.study_console.console, "coach_active",return_value=True), \
            patch.object(knowledge_links,"find_links",side_effect=fake_links), \
            patch.object(dashboard.knowledge_links_ai_mod,"settings_info",return_value={}):
        assert dashboard._subject_running()=="自学教练"
        path="/api/knowledge-links?doc_id=2&kp_id=coach-1"
        desk=dashboard._console_dashboard
        desk.invoke("GET", path, {}, subjects.current())
        with patch.object(classroom,"running",return_value=True):
            desk.invoke("GET", path, {}, subjects.current())
        ui=object.__new__(dashboard.Handler)
        ui._json=lambda *args,**kw:None
        ui.path=path+"&_console_links_lookup=1"
        ui._dashboard_get()
        assert allowed == [True,False,False],allowed
        assert not desk.executing_direct and dashboard._subject_running()=="自学教练"
    print("OK: 24 slides, 3 groups, source reads, restart, verified relations, publication, quizzes, metadata and version checks")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp))
