"""Exercise share scopes in temporary libraries using only the bundled demo.

Run with: python tools/check_share_scope.py
No network, credentials, model or existing study library is used.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile


def target(root):
    return dict(root=root, db_path=root / "index" / "study.db", log_dir=root / "logs",
                raw_dir=root / "raw", notes_dir=root / "notes")


def check(root):
    for key in list(os.environ):
        if key.startswith("KB_") or key.endswith(("_API_KEY", "_API_TOKEN")):
            del os.environ[key]
    os.environ["KB_HOME"] = str(root)
    os.environ["KB_SETTINGS_FILE"] = str(root / "config.local.json")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import config, db, subjects, starter, share, share_collection as collection, share_content

    assert config.ROOT == root.resolve()
    subjects.restore()
    config.ensure_dirs()
    # A pre-existing v1.1.3 package tests read compatibility as well.
    assert starter.install_example()
    source = target(root)
    from core import question_bank
    with closing(db.connect(source["db_path"])) as conn:
        outputs = {r[0] for r in conn.execute("SELECT DISTINCT document_id FROM study_coach_outputs")}
        assert outputs
        bank = question_bank.view(conn,None,0)
        assert not any(r["id"] in outputs for r in bank["sources"])
        assert not any(int(r["key"].split(":")[0]) in outputs for r in bank["chapters"])
        assert sum(r["count"] for r in bank["groups"]) == 12
    catalog = collection.catalog(source["db_path"], source["raw_dir"], source["notes_dir"])
    assert starter.DECK in catalog["raw_files"]

    def records(loc):
        found = {}
        with closing(db.connect(loc["db_path"])) as conn:
            for doc in conn.execute("SELECT * FROM documents"):
                rows, _ = share_content.inventory(conn, dict(doc), loc["log_dir"])
                for item in rows:
                    found.setdefault(item["kind"], (doc["id"], item))
        return found

    original = records(source)

    def choose(kind, full=False):
        ident, item = original[kind]
        return {"doc_id": ident, **({} if full else {"children": [item["id"]]})}

    lecture = choose("coach_lecture_point")
    question = choose("question")
    book = choose("textbook_point")
    full_lecture = choose("coach_lecture_point", True)
    assert {doc["id"] for doc in catalog["documents"] if doc["has_coach_sources"]} == {lecture["doc_id"]}

    def build(name, docs, *, include=True, whole=False, **extra):
        # Simulate clients that send with_original=True even for partial selections.
        result = collection.export_collection(
            **source, subject="demo", whole=whole, selections=dict(documents=docs, **extra),
            with_original=include, with_pages=True,
        )
        with ZipFile(result["zip"]) as outer:
            manifest = json.loads(outer.read(share.MANIFEST))
            files = []
            for entry in manifest["entries"]:
                if entry["kind"] == "raw":
                    files.append(entry["path"])
                if entry["kind"] == "document":
                    with ZipFile(io.BytesIO(outer.read(entry["name"]))) as doc:
                        meta = json.loads(doc.read(share.MANIFEST))
                        if meta.get("original"):
                            files.append(meta["original"]["raw_path"])
                        if docs and all("children" in choice for choice in docs):
                            assert not meta.get("original") and not meta.get("pages")
                            assert meta["source_context_partial"] and not meta["counts"]["embeddings"]
                            assert not doc.read("embeddings.jsonl") and not doc.read("figure_desc.jsonl")
                            for row in map(json.loads, doc.read("chunks.jsonl").splitlines()):
                                assert row["text"] == share._REFERENCE_ONLY and share._reference_hash(row)
                                assert not row.get("heading_path") and not row.get("topic")
        print(f"{name}: {result['bytes']} bytes, {result['n_children']} children, "
              f"{result['n_notes']} notes, originals={files}")
        assert len(files) == len(set(files))
        return result, set(files)

    small, files = build("point + question", [lecture, question])
    assert not files and small["n_children"] == 2
    assert not build("point + textbook", [lecture, book])[1]
    assert not build("point + note", [lecture], notes=catalog["notes"])[1]
    assert not build("single selection via collection", [lecture])[1]
    assert not build("full lecture without originals", [full_lecture], include=False)[1]
    mixed, files = build("full book + point", [choose("textbook_point", True), lecture])
    assert len(files) == 1 and starter.DECK not in files
    explicit, files = build("point + question + explicit deck", [lecture, question],
                            include=False, raw_files=[starter.DECK])
    assert files == {starter.DECK}
    assert explicit["bytes"] >= small["bytes"] + (source["raw_dir"] / starter.DECK).stat().st_size
    complete, files = build("full lecture", [full_lecture])
    assert starter.DECK in files
    whole, files = build("whole subject", [], whole=True)
    assert files == set(catalog["raw_files"])

    # Verify the receiving library still has exact section text and workable
    # question links. Source page images require an explicitly shared original.
    for label, package, has_deck in [("partial", small, False), ("explicit", explicit, True),
                                     ("complete", complete, True)]:
        dest = target(root / label)
        report = collection.import_collection(package["zip"], **dest)
        assert report["status"] == "imported", report
        new = records(dest)
        if label != "complete":
            assert set(new) == {"question", "coach_lecture_point"}
        section = new["coach_lecture_point"][1]["payload"]
        expected = original["coach_lecture_point"][1]["payload"]
        assert section["body"] == expected["body"] and section["refs"]
        assert section["slide"]["file"] == starter.DECK
        assert section["slide"]["start"] == expected["slide"]["start"]
        deck = dest["raw_dir"] / starter.DECK
        assert deck.is_file() == has_deck
        if has_deck:
            assert deck.read_bytes() == (source["raw_dir"] / starter.DECK).read_bytes()
            assert section["slide"]["version"] == collection._file_revision(deck)
        if label == "complete":
            continue
        doc_id, q = new["question"]
        with closing(db.connect(dest["db_path"])) as conn:
            for field in ("answer", "options"):
                assert q["payload"][field] == original["question"][1]["payload"][field]
            for field in ("refs", "answer_refs"):
                assert q["payload"][field]
                for ref in q["payload"][field]:
                    row = conn.execute("SELECT doc_id,source_ref FROM chunks WHERE id=?", (ref["chunk_id"],)).fetchone()
                    assert row and row["doc_id"] == doc_id and row["source_ref"] == ref["ref"]
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    print("OK: legacy demo, scoped exports, explicit sources and read-back checks")

    def package_args(loc):
        return {k: v for k, v in loc.items() if k != "notes_dir"}

    # The first source block contains questions 1–6, the answer block also
    # contains all six answers. Never include answers 2–6 in any member, even
    # when the client omitted minimize_context and checked the original file.
    question_doc = question["doc_id"]
    old = original["question"][1]
    with closing(db.connect(source["db_path"])) as conn:
        all_questions = [json.loads(r[0]) for r in conn.execute(
            "SELECT payload FROM question_bank_items WHERE doc_id=? ORDER BY rowid", (question_doc,))]
        original_chunks = [tuple(row) for row in conn.execute(
            "SELECT c.ord,c.text,c.source_ref,e.vec FROM chunks c JOIN embeddings e ON e.chunk_id=c.id "
            "WHERE doc_id=? ORDER BY c.ord", (question_doc,))]
    assert len(all_questions) == 12 and len(original_chunks) == 4
    assert all_questions[0]["stem"] == old["payload"]["stem"]
    others = [r[key] for r in all_questions[1:6] for key in ("stem", "answer") if len(r[key]) > 4]
    assert all(any(t in row[1] for row in original_chunks) for t in others)
    single = root / "one.zip"
    share.export_doc(question_doc, single, children=question["children"],
                     with_original=True, with_pages=True, **package_args(source))
    with ZipFile(single) as z:
        meta = json.loads(z.read(share.MANIFEST))
        assert not meta["includes"]["original"] and not meta["includes"]["pages"]
        assert not z.read(share.EMBEDDINGS)
        assert not any(t.encode() in z.read(name) for t in others for name in z.namelist())
        selected = json.loads(z.read("content.json"))["children"]
        assert len(selected) == 1 and selected[0]["payload"]["stem"] == old["payload"]["stem"]
        assert selected[0]["payload"]["answer"] == old["payload"]["answer"]
    print("OK: only the selected question and answer are visible across all ZIP entries")

    dest = target(root / "hydrate")
    args = package_args(dest)
    for action in ("merge", "merge", "overwrite", "skip"):
        result = share.import_package(single, conflict_action=action, **args)
        assert result["status"] != "failed"
    with closing(db.connect(dest["db_path"])) as conn:
        anchors = list(conn.execute("SELECT * FROM chunks"))
        assert len(anchors) == 2 and all(share._reference_hash(c) for c in anchors)
        assert not conn.execute("SELECT * FROM embeddings").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM question_bank_items").fetchone()[0] == 1
    selected_refs = records(dest)["question"][1]["payload"]
    forward = root / "forward.zip"
    share.export_doc(records(dest)["question"][0], forward, children=question["children"], **args)
    for file in (single, forward):
        with ZipFile(file) as z:
            assert [share._reference_hash(x) for x in map(json.loads, z.read(share.CHUNKS).splitlines())] == [
                share._reference_hash(c) for c in anchors]
    full_doc = root / "full.zip"
    share.export_doc(question_doc, full_doc, with_original=True, **package_args(source))
    for file, action in ((full_doc, "merge"), (forward, "overwrite"), (single, "merge")):
        result = share.import_package(file, conflict_action=action, **args)
        assert not result["content_report"]["unclassified"], result
        with closing(db.connect(dest["db_path"])) as conn:
            assert conn.execute("SELECT COUNT(*) FROM question_bank_items").fetchone()[0] == 12
            assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == len(original_chunks)
            assert [tuple(r) for r in conn.execute(
                "SELECT c.ord,c.text,c.source_ref,e.vec FROM chunks c JOIN embeddings e ON e.chunk_id=c.id "
                "ORDER BY c.ord")] == original_chunks
            for field in ("refs", "answer_refs"):
                for ref in selected_refs[field]:
                    row = conn.execute("SELECT * FROM chunks WHERE id=?", (ref["chunk_id"],)).fetchone()
                    assert row["source_ref"] == ref["ref"] and not share._reference_hash(row)
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    print("OK: partial re-share, repeats, full hydration, restored original vectors and stable references")

    # A child may arrive before the textbook. A subsequent full import must
    # resolve the original chapter using the receiving library's document ID.
    for manually_moved in (False, True):
        dest = target(root / ("late-book-manual" if manually_moved else "late-book"))
        assert collection.import_collection(small["zip"], **dest)["status"] == "imported"
        with closing(db.connect(dest["db_path"])) as conn:
            q = conn.execute("SELECT id,chapter FROM question_bank_items").fetchone()
            assert not q["chapter"]
            assert conn.execute("SELECT chapter FROM study_coach_outputs").fetchone()[0].startswith("shared-")
            if manually_moved:
                conn.execute("UPDATE question_bank_items SET manual_chapter=1 WHERE id=?", (q["id"],))
                conn.commit()
        for attempt in range(2):
            assert collection.import_collection(whole["zip"], **dest)["status"] == "imported"
            with closing(db.connect(dest["db_path"])) as conn:
                chapter = str(conn.execute("SELECT id FROM documents WHERE role='textbook'").fetchone()[0]) + ":1"
                assert conn.execute("SELECT count(*) FROM question_bank_items WHERE chapter=?", (chapter,)).fetchone()[0] == (
                    11 if manually_moved else 12)
                assert conn.execute("SELECT count(*) FROM question_bank_items").fetchone()[0] == 12
                if manually_moved:
                    assert not conn.execute("SELECT chapter FROM question_bank_items WHERE id=?", (q["id"],)).fetchone()[0]
                lecture_row = conn.execute("SELECT c.chapter,c.payload,d.extra FROM study_coach_outputs c "
                                           "JOIN documents d ON d.id=c.document_id").fetchone()
                assert lecture_row["chapter"] == chapter == json.loads(lecture_row["extra"])["chapter"]
                assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 17
                assert conn.execute("SELECT count(*) FROM embeddings").fetchone()[0] == 17
                assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    print("OK: new chapter IDs resolve after textbook arrives, manual unassignment preserved")

    # Verify both selective and delayed raw-only exports, and do not persist
    # transient reader state in the receiving library or forwarded packages.
    from core import study_coach
    late = target(root / "later-deck")
    assert collection.import_collection(small["zip"], **late)["status"] == "imported"

    def first_slide():
        return records(late)["coach_lecture_point"][1]["payload"]["slide"]

    original_slide = first_slide()
    assert "reader_source" not in original_slide
    versions = {}
    study_coach._reader_source_states([{"slide": original_slide}], versions, late["raw_dir"])
    assert original_slide["reader_source"] == "missing" and len(versions) == 1
    assert "reader_source" not in first_slide()
    deck_package, files = build("just the original", [], include=False, raw_files=[starter.DECK])
    assert files == {starter.DECK}
    with closing(db.connect(late["db_path"])) as conn:
        # An unrelated source board must not modify a waiting reference.
        simulated = {(original_slide["file"], original_slide["version"]): ("other.pdf", "1:1")}
        collection._relink_coach_files(conn, set(), simulated, board_id="f" * 32)
    assert first_slide()["file"] == starter.DECK
    assert collection.import_collection(deck_package["zip"], **late)["status"] == "imported"
    slide = first_slide()
    path = late["raw_dir"] / starter.DECK
    assert slide["version"] == collection._file_revision(path)
    studied = [{"slide": slide, "refs": [dict(slide), dict(slide, version="0:0")]}]
    versions = {}
    study_coach._reader_source_states(studied, versions, late["raw_dir"])
    assert len(versions) == 1 and slide["reader_source"] == "ready"
    assert [ref["reader_source"] for ref in studied[0]["refs"]] == ["ready", "changed"]
    assert study_coach.source_pdf_page(slide["file"], 1, slide["version"], preview=True,
                                       raw_dir=late["raw_dir"], log_dir=late["log_dir"])[:4] == b"RIFF"
    print("OK: missing vs changed, one source lookup, later raw-only reattachment and real preview")

    # Raw coach extraction uses a private FK and page ranges, no visible chunk
    # citations. Exercise it independently of the starter's older refs format.
    from core import question_exam_tags
    pdf = source["raw_dir"] / "考试资料" / "作业与习题" / "原件引用示例.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes((source["raw_dir"] / starter.DECK).read_bytes() + b"\n% example\n")
    filename = pdf.relative_to(source["raw_dir"]).as_posix()
    digest = share.sha256_file(pdf)
    ref = dict(source="f1", kind="pdf", name=pdf.name, file=filename, start=1, end=1,
               version=collection._file_revision(pdf))
    item = dict(type="short", number="1", stem="等差数列的相邻两项有什么关系？", options=[],
                answer="后一项减去前一项为常数。", refs=[], answer_refs=[], coach_extracted=True,
                coach_refs=[ref], coach_answer_refs=[ref], coach_anchor=[1, 10],
                coach_answer_figures=[dict(ref, crop=[.1, .1, .8, .5], figure_kind="image")])
    with closing(db.connect(source["db_path"])) as conn, conn:
        did = conn.execute("INSERT INTO documents(path,abs_path,kind,title,content_hash,status,role,corpus) "
                           "VALUES(?,?,'pdf',?,?,'coach_raw','reference','coach_raw')",
                           ("coach-source/" + filename, str(pdf), pdf.stem, digest)).lastrowid
        cid = conn.execute("INSERT INTO chunks(doc_id,ord,text,source_ref) VALUES(?,0,'','原件引用')",
                           (did,)).lastrowid
        conn.execute("INSERT INTO question_bank_items(id,doc_id,chunk_id,source_hash,chapter,payload) "
                     "VALUES('coach-demo',?,?,?,?,?)",
                     (did, cid, digest, str(book["doc_id"]) + ":1", json.dumps(item)))
        question_exam_tags.edit(conn, {"id": "coach-demo", "tag": "数列递推关系", "locked": True})
        doc = dict(conn.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone())
        exported = share_content.inventory(conn, doc, source["log_dir"])[0][0]
        assert exported["chunk_id"] == cid and exported["exam_tag"]["locked"]
    chosen = {"doc_id": did, "children": [exported["id"]]}
    small, files = build("coach question only", [chosen])
    assert not files and small["n_children"] == 1
    complete, files = build("coach workbook and textbook", [{"doc_id": did}, {"doc_id": book["doc_id"]}])
    assert filename in files
    dest = target(root / "raw-coach")
    taken = dest["raw_dir"] / filename
    taken.parent.mkdir(parents=True, exist_ok=True)
    taken.write_bytes(b"unrelated")
    for package, action, has_original in ((small, "merge", False), (complete, "merge", True),
                                           (complete, "skip", True), (complete, "overwrite", True),
                                           (small, "overwrite", True)):
        result = collection.import_collection(package["zip"], **dest, conflict_action=action)
        assert result["status"] == "imported" and not result["content_report"]["unclassified"]
        with closing(db.connect(dest["db_path"])) as conn:
            rows = question_bank.view(conn, "all-chapters", 0)["items"]
            question, = [r for r in rows if r["stem"] == item["stem"]]
            assert question["answer"] == item["answer"] and not question["refs"]
            assert question["exam_tag"]["tag"] == "数列递推关系" and question["exam_tag"]["locked"]
            assert bool(question["chapter"]) == has_original
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
            if not has_original:
                continue
            row = conn.execute("SELECT * FROM documents WHERE content_hash=?", (digest,)).fetchone()
            path = Path(row["abs_path"])
            assert path != taken and taken.read_bytes() == b"unrelated"
            assert (row["mtime"], row["size_bytes"]) == (path.stat().st_mtime, path.stat().st_size)
            for field in ("coach_refs", "coach_answer_refs", "coach_answer_figures"):
                local = question[field][0]
                assert local["file"] == path.relative_to(dest["raw_dir"]).as_posix()
                assert local["version"] == collection._file_revision(path)
    print("OK: raw coach question, private anchor, delayed book, source collision, locked tag and repeats")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="share-scope-") as temp:
        check(Path(temp))
