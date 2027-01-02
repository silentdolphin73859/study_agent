"""Check chapter recovery, printed numbering and explicit compact submission."""
from contextlib import contextmanager
from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace


def check(folder):
    for k in list(os.environ):
        if k.startswith("KB_") or k.endswith(("_API_KEY","_API_TOKEN")):
            del os.environ[k]
    os.environ["KB_HOME"]=str(folder)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from core import workbook_appendix as w, question_bank as bank

    texts = {
      1: "第六章\n电路\n一、最佳选择题\n1.测量电流时下列哪项正确（\nA.串联\nB.并联",
      2: "第六章电路\n25\nC.断开\nD.短接\n2.单位为何（\nA.伏特\nB.安培\nC.瓦特\nD.焦耳\n二、配伍选择题\n(1~2题共用备选答案)\nA.电流\nB.电压\nC.电阻\nD.功率\n1.电压表可测量的物理量（",
      3: "26\n第六章电路\n2.电流表可测量的物理量（\n三、多项选择题\n1.可直接表示功率的字母（\nA.甲\nB.乙\nC.丙\nD.丁\n四、问答题\n1.试描述电压表的接法。\n2.简要回答这一接法的原因。\n（作者）",
      4: "第七章\n电学应用",
      9: "参考答案 120\n第五章\n一、最佳选择题\n1.D 2.D\n第六章\n一、最佳选择题\n1.A2.B\n二、配伍选择题\n1.B 2.A",
      10:"121参考答案\n三、多项选择题\n1.AC\n四、问答题\n1.电压表应并联在\n要测量的两端。",
      11:"参考答案3\n122\n并确认量程。\n2.电压表电阻大。\n第七章\n一、最佳选择题\n1.D",
    }
    pages=[1,2,3]
    def candidates(raw=None,unreadable=()):
        index=SimpleNamespace(text=raw if raw is not None else texts,unreadable=set(unreadable))
        matches = w.pairs(index,6,pages)
        return matches, w.verified_items(index,6,pages,matches)
    pairs, originals=candidates()
    assert len(pairs)==len(originals)==7,(pairs,originals)
    assert [r['answer'] for r in pairs.values()]==["A","B","B","A","AC","电压表应并联在\n要测量的两端。\n并确认量程。","电压表电阻大。"]
    rows=list(originals.items())
    assert (rows[0][1]["start"],rows[0][1]["end"])==(1,2)
    assert (rows[3][1]["start"],rows[3][1]["end"])==(2,3)
    assert rows[3][1]["options"]==rows[2][1]["options"]
    assert (pairs[rows[5][0]]["start"],pairs[rows[5][0]]["end"])==(10,11)
    for anchor,row in rows:
        assert w.evidence(dict(row,coach_anchor=anchor),pairs)
        assert not w.evidence(dict(row,coach_anchor=anchor,number="9"),pairs)
        assert not w.evidence(dict(row,coach_anchor=anchor,stem="不同的题干"),pairs)
    print("OK printed chapter and section, shared options, cross-page question and prose answer")

    assert not candidates(unreadable=[11])[0]
    assert not candidates(unreadable=[2])[1]
    def variant(p,old,new):
        assert old in texts[p]
        return candidates({**texts,p:texts[p].replace(old,new)})
    assert rows[0][0] not in variant(9,'1.A2.B','1.A3.B')[0]
    assert rows[0][0] not in variant(9,'1.A2.B','1.A1.B')[0]
    assert rows[0][0] not in variant(9,'1.A2.B','1.A 2.B 备注')[0]
    assert not variant(9,"第六章","第八章")[0]
    assert rows[0][0] not in variant(2,'C.断开','D.断开')[1]
    assert rows[4][0] not in variant(3,'可直接表示','如图所示可直接表示')[1]
    assert rows[3][0] not in variant(2,'1~2题','1~3题')[1]
    assert rows[6][0] not in variant(4,'第七章','第十一章')[1]
    assert rows[5][0] not in variant(11,'第七章','第十一章')[0]
    assert rows[6][0] not in variant(3,'这一接法','如下表这一接法')[1]
    assert rows[6][0] not in variant(3,'这一接法','这一\n接法')[1]
    print("OK gaps, duplicate numbers, sections, bad answer row, uncertain boundary, missing figure, multiline stem")

    for i in (0,2,4):
        key,r=rows[i]
        kind=bank._practice_kind(dict(r,coach_answer_check=pairs[key]))
        assert kind==("multiple" if i==4 else "single"),kind
    items=[dict(id=i,doc_id=d,chapter="a",coach_anchor=a) for i,(d,a) in enumerate(
        [(1,[3,10]),(2,[7,8]),(1,None),(1,[1,45]),(1,[1,23]),(1,["?",9])])]
    bank._printed_order(items)
    assert [r["id"] for r in items]==[4,1,2,3,0,5]
    print("OK order, shared and multiple choice, old unanchored questions unchanged")

    from core import question_exam_tags as tags, coach_exam_answers as coach
    import sqlite3
    from unittest.mock import patch
    from contextlib import closing

    def must_fail(fn, *args):
        try:
            fn(*args)
        except ValueError:
            return
        raise AssertionError("unverified reply was accepted")
    old = w.printed_choices(texts)
    for i in (0,2,4):
        key, raw = rows[i]
        q = dict(raw, coach_anchor=list(key), id="a")
        original = w.printed_choice(q, old)
        assert original==pairs[key]["section"],(i,original,pairs[key]["section"])
        assert not w.printed_choice(dict(q, number=30),old)
        assert not w.printed_choice(dict(q, stem="其他题的题干"),old)
        assert not w.printed_choice(dict(q, coach_anchor=[key[0],key[1]+4]),old)
        q.update(printed_section=original)
        assert tags._material(q)["choice_mode"]==("multiple" if i==4 else "single")
        if i==4:
            tags._check_choice_answer(q,"答案：ＡＣ\n依据")
            must_fail(tags._check_choice_answer,q,"答案：A")
            must_fail(tags._check_choice_answer,q,"答案：A、A")
            must_fail(tags._check_choice_answer,q,"答案：AE")
            bad=dict(answer="答案：A",input_hash=tags._signature(q))
            assert tags.visible_reference(bad,q) is None
        else:
            tags._check_choice_answer(q,"答案：B")
            must_fail(tags._check_choice_answer,q,"答案：AB")
    assert not w.cached_choices("missing")
    assert w.symbol_warnings(dict(type="choice",options=["A.阻断β受体","B.阻断β受体"]))
    assert not w.symbol_warnings(dict(type="choice",options=["A.阻断β₁受体","B.阻断β₂受体"]))
    a = dict(type="short",coach_extracted=True,number="4",chapter="3:4",doc_id=7,
             coach_answer_refs=[dict(start=9,end=10,file="author.pdf",version="29:155")])
    tail = "第五题需要独立核实完整的原件范围和原句。" * 3
    b = dict(a, number="5", answer=tail, coach_answer_refs=[dict(a["coach_answer_refs"][0], start=10)])
    previous = "这一段文字属于第四题的首段和末段，请在第五题之前停止。" + "\n5. " + tail
    pasted = dict(a,answer=previous)
    w.warn_pasted_answer([b,pasted])
    w.warn_pasted_answer([pasted,b])
    assert pasted["answer"]==previous and pasted["answer_overlap"] and len(pasted["source_alerts"])==1
    assert "answer_overlap" not in b
    for other in [dict(b,doc_id=5),dict(b,number="2"),dict(b,chapter="3:5"),dict(b,answer=tail+"尾"),
                  dict(b,coach_answer_refs=[dict(b["coach_answer_refs"][0],version="changed")])]:
        original = dict(a,answer=previous)
        w.warn_pasted_answer([other,original])
        assert "answer_overlap" not in original
    original = dict(a,answer=previous.replace("5.", "15."))
    w.warn_pasted_answer([original,b])
    assert "answer_overlap" not in original
    assert w.symbol_warnings(dict(stem="Na*含量",coach_anchor=[1,2]))
    assert not w.symbol_warnings(dict(stem="Na⁺含量",coach_anchor=[1,2]))
    assert tags.validate("α₁受体阻断")=="α1受体阻断"
    assert tags.validate("β受体降压机制")=="β受体降压机制"
    for bad in ["αβγδ", "其他", "题目1正确吗", "调控甲乙?", "第1题血压变化"]:
        must_fail(tags.validate,bad)
    print("OK heading cache, old anchors, complete answer keys, OCR suspicion, Greek terms")

    from core import coach_answer_span as boundaries, study_coach

    # Printed answer 4 ends on p.9. Page 10 begins with a running folio
    # followed by 5.①; normalising the circled marker before parsing makes
    # this look like a decimal 5.1 and can silently annex the entire answer.
    fourth = "等量增加，最终达到稳定。"
    fifth = "①第一项保持原状。②另一项发生变化。"
    src = {8: "第六章\n四、问答题\n" + "\n".join(f"{i}.请说明条件{i}的意义？" for i in range(1, 6)),
           9: "参考答案\n307\n第六章\n四、问答题\n1.甲。\n2.乙。\n3.丙。\n4." + fourth,
           10: "308参考答案\n5." + fifth + "\n第七章\n一、选择题\n1.A"}
    for header in ("308参考答案", "参考答案 308", "参 考 答 案\n308", "308\n参考答案", "参考答案3\n317"):
        for number in ("5.", "５．", "5、"):
            source = {**src, 10: src[10].replace("308参考答案",header).replace("5.",number)}
            matches = w.pairs(SimpleNamespace(text=source,unreadable=set()),6,[8])
            prose = {row["number"]: row for row in matches.values()}
            assert list(prose)==[1,2,3,4,5],(header,number,prose)
            for n,p,body in [(4,9,fourth),(5,10,fifth)]:
                assert (prose[n]["start"],prose[n]["end"],prose[n]["answer"])==(p,p,body)
                got = boundaries.numbered_span(source,str(n),p,p,section="四、问答题")
                assert got and (got.start,got.end,got.text)==(p,p,body),(header,number,got)
    print("OK OCR 5.① after running folio, correct section numbering, no neighbouring answer merged")

    def work(pages):
        obj = study_coach.Task.__new__(study_coach.Task)
        obj.pages = {"f":pages}
        obj.question_indexes = {}
        obj.opened = obj.picture_checked = {("f",p) for p in pages}
        obj.integrated = False
        obj.workbook = None
        obj.sources = {"f":dict(file="test.pdf",name="test",kind="pdf",version=(1,2))}
        return obj
    def submit(obj,n,answer,first,last,images=False):
        crops = [dict(figure_kind="image",start=p) for p in range(first,last+1)] if images else []
        return obj._verify_answer_complete("f",str(n),dict(start=first,end=last),None,
                                           answer,f"{n}."+answer,crops)
    def reject(call,fragment):
        try:
            call()
        except ValueError as error:
            assert fragment in str(error),str(error)
        else:
            raise AssertionError("invalid answer accepted")
    fixture = work(src)
    assert submit(fixture,4,fourth,9,9)==dict(mode="numbered_span",start=9,end=9)
    assert submit(fixture,5,fifth,10,10)==dict(mode="numbered_span",start=10,end=10)
    reject(lambda: submit(fixture,4,fourth+"\n5."+fifth,9,10,True),"下一题")
    # Preserve actual multi-page answers and all literal numbers, subitems and
    # formulae. A clean quote can omit the decorative header, never the body.
    first = "第一行内容。\n(1)结果为"
    extra = "5.12，公式 C=C₀。\n(2)第二项保持原文。"
    cross = {11:"四、问答题\n5.说明这种方法的意义？",13:"316参考答案\n四、问答题\n5."+first,
             14:"参考答案3\n317\n"+extra+"\n6.请核对这一项的答案。"}
    continued = work(cross)
    reject(lambda: submit(continued,5,first,13,13,True),"续至第 14 页")
    full = first+"\n"+extra
    proof = continued._original(dict(source="f",start=11,number="5",type="short",stem="说明这种方法的意义？",
                                     answer=full,answer_quote="5."+full,answer_start=13,answer_end=14))
    assert proof["coach_answer_check"]==dict(mode="numbered_span",start=13,end=14)
    assert proof["answer"]==full
    reject(lambda:submit(continued,5,first,13,14),"缺少原书")
    assert boundaries.numbered_span(cross,"5",13,13,unreadable={14}) is None
    assert boundaries.numbered_span({13:cross[13],15:cross[14]},"5",13,13) is None
    assert boundaries.without_answer_margins("308参考答案\n①\n1.2\n正文")=="①\n1.2\n正文"
    assert boundaries.without_answer_margins("4.开头\n308参考答案\n内容")=="4.开头\n308参考答案\n内容"
    print("OK image fallback rejects pasted next item, actual cross-page answer, decimal and formula retained")

    pool=[dict(id=f"source-{n}",chapter="1:6",stem="核对电路和电流方向", type="choice",answer="A",
               options=["A.需要","B.不需要"],number=str(n+1)) for n in range(4)]
    def visible(conn, chapter=None, ident=None):
        return [q for q in pool if (ident is None or q["id"]==ident) and (not chapter or q["chapter"]==chapter)]
    with closing(sqlite3.connect(":memory:")) as c, patch.object(bank,"exam_items",side_effect=visible):
        c.row_factory=sqlite3.Row
        c.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT)")
        c.execute("CREATE TABLE question_bank_items(id TEXT PRIMARY KEY)")
        c.executemany("INSERT INTO question_bank_items VALUES (?)",[(q['id'],) for q in pool])
        c.commit()
        pr=coach.Preparation("1:6",integrated=True)
        p=pr.list_questions(c,0)["items"]
        assert p[0]["tag_id"]=="@T1"
        tags.edit(c,dict(id=p[0]["id"],tag="电流方向判断",locked=True))
        result=pr.save_tags(c,[dict(id="@T1",tag="不能被覆盖"),dict(id="@T2",tag="电路连接辨析"),
                               dict(id="@T3",tag="其他"),dict(id="1",tag="错误编号测试")])
        assert len(result["rejected"])==2 and result["accepted"]==result["skipped"]==1
        assert result["remaining"]==2 and result["pending_read"][0]["tag_id"]=="@T3"
        assert pr.list_questions(c,0)["items"][0]["exam_tag"]=="电流方向判断"
        pool.reverse()
        assert pr.list_questions(c,0)["items"][0]["tag_id"]=="@T4"
        result=pr.save_tags(c,[dict(id="@T3",tag="交流电路辨析"),dict(id="@T4",reason="题干缺少原图")])
        assert not result["remaining"]
        assert pr.list_questions(c,0)["items"][0]["exam_tag_unavailable"]=="题干缺少原图"
        pr.verify_tag_coverage(c)
        # A rerun with cached tags still has to inspect all original questions.
        repeat=coach.Preparation("1:6",integrated=True)
        with patch.object(coach, "TAG_BATCH", 2):
            part=repeat.list_questions(c,0)
            assert (part["unread"],part["next_unread_offset"])==(2,2)
            reject(lambda:repeat.verify_tag_coverage(c),"offset=2")
            pool.reverse()
            assert repeat.list_questions(c,0)["unread"]==0
            pool[2]["stem"]+="（订正）"
            reject(lambda:repeat.verify_tag_coverage(c),"offset=2")
            assert repeat.list_questions(c,2)["next_unread_offset"] is None
            pool.clear()
            reject(lambda:repeat.verify_tag_coverage(c),"没有原题")
    print("OK short IDs, locked edits, reorder, rejected replies, changes and read coverage")

    t=study_coach.Task.__new__(study_coach.Task)
    t.kind="exam"
    t.finished=False
    t.integrated=True
    t.staged=[]
    t.opened={"book"}
    t.exam_answers=None
    t.require_question_coverage=False
    t.question_coverage=None
    t._ref=lambda key,start,end:dict(source=key,start=start,end=end)
    base=dict(title="受体占位与激动效应",body="受体占位相同，效应仍取决于内在活性。",
              refs=[dict(source="book",start=2)])
    for text in ("待汇总。","占位已撤销，以下为正式考点聚焦。","占位。","替换测试"):
        bad=dict(base,title="占位草稿",body=text)
        result=t.stage([bad,dict(base,body=text)])
        assert result["accepted"]==0 and len(result["rejected"])==2 and not t.staged
        t.staged=[bad]
        reject(lambda:t.invoke("coach_finish",{},None),"成稿")
        reject(lambda:t._save_document(None),"成稿")
        assert not t.finished
        t.staged=[]
    must_fail(coach.verify_sections,[])
    must_fail(coach.verify_section,dict(base,refs=[{}]))
    must_fail(coach.verify_section,dict(base,body=base["title"]))
    must_fail(coach.verify_section,dict(base,body="**待补充**，后续消息会提交成稿。"))
    assert t.stage([base])["accepted"]==1
    reject(lambda:t.commit(None),"未完成")
    assert t.invoke("coach_finish",{},None)=={"ready_to_save":1} and t.finished
    print("OK no placeholder or incomplete exam draft can replace saved material")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="original-workbook-") as folder:
        check(folder)
