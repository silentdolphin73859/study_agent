"""Offline checks, synthetic data only. No provider or school account required."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from contextlib import closing
from unittest.mock import patch


def run(folder):
    os.environ["KB_HOME"] = str(folder)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import pymupdf
    from core import teach, textbook_headers as headers
    title = "第三章 运动规律"
    def marker(p, n, section=title):
        return section, f"p.{p}", f"原始文本\n{section}\n{n}\n正文，包含 888 个示例。"
    def lookup(rows):
        return {label:item[0] for label,item in headers.page_index(rows,90,title).items()}
    rows=[marker(p,37+p) for p in range(1,7)]
    assert lookup(rows)=={37+p:p for p in range(1,7)}
    assert not lookup(rows[:2])
    assert not lookup([marker(p,37+2*p) for p in range(1,7)])
    assert not lookup([(title, f"p.{p}",f"试题编号\n{p+2}\n背景数据") for p in range(1,7)])
    assert not lookup([(title,"p.1-6",t) for _,_,t in rows])
    assert not lookup([(title,f"p.{i}-{i+1}",text) for i,(_,_,text) in enumerate(rows,1)])
    assert lookup(rows+rows)==lookup(rows)
    assert not lookup(rows+[marker(29,40)])
    assert 40 not in lookup(rows+[marker(29,40,"第四章 测试")])
    assert 40 not in lookup(rows[:2]+rows[3:])
    # Alternating merged and split OCR headers with overlapping source ranges.
    alternated = [(title,"p.1-2","第三章运动规律\n45"),
                  (title,"p.2-3","46物理学"),
                  (title,"p.3","46物理学"),
                  (title,"p.3-4","第三章运动规律47"),
                  (title,"p.4-5","48\n物理学"),
                  (title,"p.5-6","第三章运动规律49"),
                  (title,"p.6-7","50物理学"),
                  (title,"p.7-8","第三章运动规律\n51至")]
    assert lookup(alternated)=={i:i-43 for i in range(45,51)}
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory=sqlite3.Row
        conn.executescript("""
        CREATE TABLE documents(id INTEGER, title TEXT, path TEXT, abs_path TEXT, kind TEXT,
              role TEXT, corpus TEXT, n_chunks INTEGER, size_bytes INTEGER, mtime REAL);
        CREATE TABLE chunks(doc_id INTEGER, heading_path TEXT, source_ref TEXT, text TEXT);
        """)
        def doc(ident,labels):
            path=folder/f"book-{ident}.pdf"
            with pymupdf.open() as pdf:
                for _ in range(6):
                    pdf.new_page()
                if labels:
                    pdf.set_page_labels(labels)
                pdf.save(path)
            stat=path.stat()
            conn.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (ident,title,path.name,str(path),"pdf","textbook","main",6,stat.st_size,stat.st_mtime))
            conn.executemany("INSERT INTO chunks VALUES(?,?,?,?)",[(ident,*row) for row in rows])
        def read(ident,a,b,kind="printed"):
            try:
                return teach.resolve_citation_pages(conn,ident,a,b,kind)
            except teach.TeachError as e:
                assert e.code==404
                return {}
        doc(1,[])
        assert read(1,39,40)["pages"]==[dict(label=39,page=2),dict(label=40,page=3)]
        assert read(1,39,40)["evidence"]=="page_headers"
        assert not read(1,37,38)
        assert read(1,1,1,"pdf")["pages"]==[dict(label=1,page=1)]
        conn.execute("UPDATE chunks SET heading_path=?,text=replace(text,?,?) WHERE source_ref IN ('p.4','p.5','p.6')",
                     ("第四章 测试",title,"第四章 测试"))
        assert read(1,40,40) and read(1,41,41)
        assert not read(1,40,41)
        conn.execute("UPDATE documents SET size_bytes=0 WHERE id=1")
        assert not read(1,39,39)
        rule=dict(startpage=0,prefix="",style="D",firstpagenum=39)
        doc(2,[rule])
        assert read(2,39,39)["pages"]==[dict(label=39,page=1)]
        doc(3,[rule,dict(rule,startpage=3)])
        assert not read(3,39,39)
        # An older package can store the original timestamp even if extraction
        # creates a byte-identical file with a different last-write time.
        doc(4,[])
        path=folder/"book-4.pdf"
        original=path.read_bytes()
        digest=headers.db.sha256_file(path)
        extracted=path.stat().st_mtime_ns+60_000_000_000
        os.utime(path,ns=(extracted,extracted))
        assert not read(4,39,40)  # no hashes in the legacy schema
        conn.execute("ALTER TABLE documents ADD COLUMN content_hash TEXT")
        assert not read(4,39,40)
        conn.execute("UPDATE documents SET content_hash=? WHERE id=4",(digest,))
        headers._digest.cache_clear()
        with patch.object(headers.db,"sha256_file",wraps=headers.db.sha256_file) as calculate:
            for _ in range(5):
                assert read(4,39,40)["pages"]==[dict(label=39,page=2),dict(label=40,page=3)]
            assert calculate.call_count==1, "avoid rereading an unchanged large PDF on every click"
            # A different stored digest must never accept the cached result.
            conn.execute("UPDATE documents SET content_hash=? WHERE id=4",("a"*64,))
            assert not read(4,39,40)
            conn.execute("UPDATE documents SET content_hash=?,mtime=? WHERE id=4",
                         (digest,path.stat().st_mtime))
            # Change one byte while preserving both size and mtime. Keep the PDF readable.
            altered=original.replace(b"%PDF-1.",b"%PDF-2.",1)
            if altered==original:
                altered=original.replace(b"%PDF-2.",b"%PDF-1.",1)
            assert altered!=original and len(altered)==len(original)
            path.write_bytes(altered)
            os.utime(path,ns=(extracted,extracted))
            assert not read(4,39,40)
            assert calculate.call_count==2
            path.write_bytes(original)
            assert read(4,39,40)["evidence"]=="page_headers"
            assert calculate.call_count==3
        with patch.object(headers,"_file_stamp",return_value=None):
            assert read(4,39,39)["pages"]==[dict(label=39,page=2)]
        with patch.object(headers,"_file_stamp",side_effect=[("a",),("b",)]):
            assert not read(4,39,39)
    print("OK: page headers, imported timestamps, cached digests and changed originals")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp))
