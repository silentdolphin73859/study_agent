"""Offline single-chapter regression using a synthetic chapter, no model calls."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest.mock import patch


def check(root):
    for key in list(os.environ):
        if key.startswith("KB_") or key.endswith(("_API_KEY", "_API_TOKEN")):
            del os.environ[key]
    os.environ["KB_HOME"] = str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core import config, db, extract, ingest, preview, question_bank, study_coach, textbook, textbook_kp
    from tools import dashboard
    assert config.ROOT == root.resolve()
    config.ensure_dirs()
    title = "第十九章 观察与比较"
    path = config.RAW_DIR / "教材" / "教材选页.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"SYNTHETIC INPUT ONLY")
    prose = "选择观察对象时首先要明确所要比较的特征，在相同的条件下记录变化并保留观察依据。" * 5
    first = "第十九章\n观察与比较回微课\nPPT\n学习目标\n" + prose
    blocks = [extract.Block(text=first, page=1, para=1)] + [
        extract.Block(text=f"第十九章观察与比较\n第 {i} 次比较记录。\n" + prose, page=i, para=1)
        for i in range(2, 17)]
    sample = extract.ExtractResult(blocks=blocks, meta={"title": title, "pages": 16, "page_count": 16})
    wanted = "教材 > 第19章 观察与比较"
    actual = textbook.detect_chapters(blocks, book_title=title)
    assert not actual.fallback and actual.numbers() == [19]
    assert actual.body[0].page_start == 1 and actual.body[0].page_end == 16
    assert textbook.detect_chapters(blocks, book_title=title, allow_excerpt=False).fallback
    assert textbook.detect_chapters(blocks, book_title="第19章 观察与比较").numbers() == [19]
    assert textbook.detect_chapters(blocks, book_title="第十十章 观察与比较").fallback
    # Complete books are still detected and split normally.
    chapters = [extract.Block(text=f"第{n}章 观察方法{n}\n学习目标\n" + prose, page=n)
                for n in range(1, 4)]
    assert textbook.detect_chapters(chapters, book_title="观察教材").numbers() == [1, 2, 3]
    for bad_title, contents in (
            ("观察教材", prose), (title, prose), (title, "目录\n" + first),
            (title, "第十九章 观察与比较\n23\n" + prose),
            (title, first + "\n第二十章 新章\n" + prose),
            (title, "第十九章 另一标题\n学习目标\n" + prose),
            (title, "第十九章 观察与比较\n学习目标"), (title, "第一节 观察\n" + prose),
            (title, "本节参见第十九章 观察与比较\n学习目标\n" + prose)):
        assert textbook.detect_chapters([extract.Block(text=contents, page=1)], book_title=bad_title).fallback
    print("OK: 1- and 3-chapter inputs, 9 negative cases, no unmarked title-based inference")

    # A real OCR layout uses an unnumbered file name, number and title on
    # separate lines, an intervening PPT badge, and a repeated running head.
    opening = "第七章\n作用于肾上腺素受体药\nPPT\n学习目标\n" + prose
    running = "第七章作用于肾上腺素受体药\n71\n" + prose
    for root_name in ("", "自行选页", "作用于肾上腺素受体药选页"):
        assert textbook._single_excerpt(root_name, [opening, prose, running]) == (7, "作用于肾上腺素受体药")
        assert textbook._single_excerpt(root_name, ["第七章", *opening.splitlines()[1:], running]) == (
            7, "作用于肾上腺素受体药")
    for contents in ([opening], [opening.replace("学习目标", "其他说明"), running, running],
                     [opening, "第七章其他标题", running], [opening, running, "第八章\n相邻章"],
                     ["目录", opening, running], [opening.replace("第七章", "第一节"), running],
                     [opening.replace("第七章", "第七七章"), running]):
        assert textbook._single_excerpt("自行选页", contents) is None
    print("OK: split chapter number/title with anonymous roots, 7 additional negative cases")

    def verify(conn, ident):
        before = conn.total_changes
        key = f"{ident}:19"
        stored = list(conn.execute("SELECT id,text,source_ref,heading_path FROM chunks WHERE doc_id=? ORDER BY ord", (ident,)))
        ids = [r["id"] for r in stored]
        opts = study_coach.options(conn)
        assert [c["key"] for c in opts["chapters"]] == [key] and not opts["textbooks_pending"], opts
        assert study_coach.discover(conn, {"q": "观察与比较"})["has_chapters"]
        assert question_bank.view(conn, None, 0)["chapters"] == opts["chapters"]
        mapping = question_bank._catalog(conn, question_bank._sources(conn))[1]
        assert mapping == {k: key for k in ids}
        chunks = study_coach._chapter_rows(conn, key)
        assert [(r["id"], r["source_ref"], r["text"]) for r in chunks] == [
            (r["id"], r["source_ref"], r["text"]) for r in stored]
        assert not study_coach._chapter_rows(conn, f"{ident}:1")
        assert {r["heading_path"] for r in chunks} == {wanted}
        receipt = dashboard._chapters_of_doc(conn, ident)
        assert len(receipt) == 1 and receipt[0]["chapter_no"] == 19 and receipt[0]["chunks"] == len(ids)
        assert (receipt[0]["page_start"], receipt[0]["page_end"]) == (1, 16), receipt
        # Both the cursor that returns tuples and one with sqlite3.Row must work.
        assert preview.agg_block_ids(ident, 19, _conn=conn) == ids
        assert preview.agg_block_ids(ident, 19) == ids
        for query in (19, "第十九章", "第 19 章", "观察与比较"):
            assert preview.locate_chapter(ident, query)["block_ids"] == ids
        assert not preview.locate_chapter(ident, 20)["ok"]
        assert preview.read_chapter_ch(ident, 19)[-1]["n_sources"] == len(ids)
        for flag in ("1", "0"):
            with patch.dict(os.environ, {"TEXTBOOK_KP_FAST_PLAN": flag}):
                plan = textbook_kp._plan(ident, 19)
                assert plan["chapter_name"] == "观察与比较" and plan["n_blocks"] == len(ids)
        assert before == conn.total_changes
        return len(ids)

    with closing(db.connect()) as conn:
        db.init_db(conn)
        # Local extraction fixture and dummy vectors only. Exercise real SQL
        # insertion, chunking, chapter receipt and all consumer read paths.
        with patch.object(ingest.extract, "extract", return_value=sample), \
                patch.object(ingest, "get_embedder", return_value=object()), \
                patch.object(ingest, "embed_documents_cached",
                             side_effect=lambda values, **kw: np.zeros((len(values), config.EMBED_DIM), np.float32)):
            rep = ingest.ingest_file(conn, path, mode=ingest.TEXTBOOK_MODE, with_ocr=False, with_figures=False)
        assert rep["status"] == "added" and rep["textbook"]["chapters"] == 1, rep
        assert not rep["textbook"]["fallback"] and rep["textbook"]["cross_chapter_chunks"] == 0
        ident = rep["doc_id"]
        n = verify(conn, ident)
        assert rep["chunks"] == n
        print(f"OK: new ingestion, 16 pages, {n} chunks, no missing or cross-chapter chunks")
        # Recreate the previous flat-heading representation, then close it and
        # reopen read-only. The reader must not rewrite or re-embed it.
        conn.execute("UPDATE chunks SET heading_path=? WHERE doc_id=?", (title, ident))
        conn.execute("UPDATE documents SET status='partial' WHERE id=?", (ident,))
        db.bump_data_revision(conn)
        conn.commit()
    uri = config.DB_PATH.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        assert verify(conn, ident) == n
        assert {r[0] for r in conn.execute("SELECT heading_path FROM chunks")} == {title}
        assert conn.total_changes == 0
        print("OK: legacy read-only chapter, original IDs, source pages and text preserved")
    with closing(db.connect()) as conn:
        for role, extra in (("courseware", {"chunk_scheme": "textbook-v1"}),
                           ("textbook", {}), ("textbook", {"chunk_scheme": "textbook-v1", "missing_pages": [2]}),
                           ("textbook", {"chunk_scheme": "textbook-v1", "missing_chapters": [20]})):
            conn.execute("UPDATE documents SET role=?,extra=? WHERE id=?", (role, json.dumps(extra), ident))
            assert not dashboard._chapters_of_doc(conn, ident)
        conn.rollback()
        conn.execute("UPDATE chunks SET heading_path='另一标题' WHERE id=(SELECT MAX(id) FROM chunks)")
        assert not dashboard._chapters_of_doc(conn, ident)
        assert not study_coach.options(conn)["chapters"]
        assert study_coach.options(conn)["textbooks_pending"]
        conn.rollback()
        print("OK: courseware, unknown schemes, missing pages/chapters and mixed roots remain excluded")

        # Exercise a second unnumbered PDF with empty metadata and a different
        # chapter number through both new ingestion and legacy flat paths.
        second = path.with_name("自行选页.pdf")
        second.write_bytes(b"ANONYMOUS SYNTHETIC EXCERPT")
        split = extract.ExtractResult(blocks=[
            extract.Block(text=(opening if i==1 else running if i%2 else prose) + f"\n观察数据记录编号 {i}。", page=i, para=1)
            for i in range(1,13)], meta={"title":"", "pages":12, "page_count":12})
        with patch.object(ingest.extract, "extract", return_value=split), \
                patch.object(ingest, "get_embedder", return_value=object()), \
                patch.object(ingest, "embed_documents_cached",
                             side_effect=lambda values, **kw: np.zeros((len(values), config.EMBED_DIM), np.float32)):
            added = ingest.ingest_file(conn, second, mode=ingest.TEXTBOOK_MODE, with_ocr=False, with_figures=False)
        assert added["status"] == "added" and not added["textbook"]["fallback"], added
        assert added["textbook"]["chapters"] == 1 and added["textbook"]["cross_chapter_chunks"] == 0
        ident = added["doc_id"]
        original = list(conn.execute("SELECT id,text,source_ref FROM chunks WHERE doc_id=? ORDER BY ord", (ident,)))
        for legacy in (False, True):
            if legacy:
                conn.execute("UPDATE chunks SET heading_path=? WHERE doc_id=?", (second.stem, ident))
            before = conn.total_changes
            receipt = dashboard._chapters_of_doc(conn, ident)
            assert len(receipt)==1 and receipt[0]["chapter_no"]==7 and receipt[0]["page_end"]==12, receipt
            chapter_rows = study_coach._chapter_rows(conn, f"{ident}:7")
            assert [tuple(row) for row in original] == [(r["id"],r["text"],r["source_ref"]) for r in chapter_rows]
            assert preview.agg_block_ids(ident, 7, _conn=conn) == [r["id"] for r in original]
            assert conn.total_changes == before
        conn.rollback()
        print("OK: unnumbered file, split first heading, 12 pages, new and legacy IDs preserved")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="textbook-excerpt-") as temp:
        check(Path(temp))
