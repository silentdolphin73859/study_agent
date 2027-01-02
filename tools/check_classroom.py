"""Offline tests for class alignment, provenance and opt-in learning signals."""
from __future__ import annotations

from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


@contextmanager
def invalid():
    try:
        yield
    except ValueError:
        return
    raise AssertionError("Expected invalid evidence to be rejected")


def run(home):
    for key in list(os.environ):
        if key.startswith("KB_") or key.endswith(("_API_KEY", "_API_TOKEN")):
            del os.environ[key]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ["KB_HOME"] = str(home)
    from core import (config, class_alignment as ca, class_signals as cs, classroom,
                      subjects, lecture_map, review_scope)
    import pymupdf
    subjects.restore()
    config.ensure_dirs()
    assert config.ROOT.resolve() == home.resolve()
    # An updated program is in a version slot; keep the optional runtime in the
    # original installation. Tests use disposable sparse files, never the network.
    from core import speech_runtime as runtime
    from threading import Event
    import hashlib
    with patch.dict(os.environ, STUDY_AGENT_INSTALL_ROOT=str(home/"app"), STUDY_AGENT_SPEECH_HOME=""):
        target = home/"app"/".runtime"/"speech"
        assert runtime.target() == target and not classroom.location()
        for name, _, size, _ in runtime._FILES:
            if not name.endswith(".whl"):
                (target/"models").mkdir(parents=True, exist_ok=True)
                with (target/"models"/name).open("wb") as f:
                    f.truncate(size)
        assert not classroom.location()
        for module in ("av", "sherpa_onnx"):
            directory = target/"asr-env"/module
            directory.mkdir(parents=True)
            (directory/"__init__.py").touch()
        assert classroom.location() == target
        assert classroom.install("default") == {"ready": True} and not classroom.running()
        with patch.dict(os.environ, STUDY_AGENT_SPEECH_HOME=str(home/"other")):
            assert not classroom.location() and not runtime.supported()
    url = "https://example.invalid/speech"
    def reply(*a, **kw):
        reader = io.BytesIO(b"test")
        reader.geturl = lambda:url
        return reader
    stop = Event()
    with patch.object(runtime,"urlopen",side_effect=reply):
        with invalid():
            runtime._get(home/"component", url, 4, "0"*64, lambda n:None, stop)
        got = []
        runtime._get(home/"component",url,4,hashlib.sha256(b"test").hexdigest(),got.append,stop)
        assert got == [4] and (home/"component").read_bytes() == b"test"
        stop.set()
        try:
            runtime._get(home/"component",url,4,"0"*64,got.append,stop)
        except InterruptedError:
            pass
        else:
            raise AssertionError("Cancelled download continued")
    print("OK shared speech location, explicit override, digest validation and cancellation")
    name="课件/课堂试验.pdf"
    file = config.RAW_DIR/name
    file.parent.mkdir(parents=True,exist_ok=True)
    words = ["capacitance current discharge transient", "resistance temperature conductor heating",
             "induction solenoid direction magnet", "waves reflection frequency amplitude"]
    with pymupdf.open() as pdf:
        for i in range(25):
            pdf.new_page().insert_text((40,70),words[i] if i<len(words) else f"Appendix {i} additional observations")
        pdf.save(file)
    snapshot, pages = classroom.prepare(name)
    assert len(pages)==25 and snapshot["file"]==name
    ix = ca.SlideIndex({name:pages})
    lines = [words[0],words[0]+" 这一点特别重要",words[1],words[2],words[2],words[1],
             "老师临时点名 "+words[1],words[1]+" 不需要记住",words[2]+" 不会考",
             "准备讨论的同学可以下课休息", "没有这一页的文字依据"]
    parts=[dict(start=12*i,end=12*i+11,speech=10,text=line) for i,line in enumerate(lines)]
    track=dict(duration=12*len(parts),segments=parts,complete=True)
    result=ix.align(track)
    assert [r.get("page") for r in result["rows"]]==[1,1,2,3,3,2,None,None,None,None,None],result
    assert result["matched"]==60 and result["rows"][1]["emphasis"]==1
    assert not ix.align(dict(track,segments=[parts[0]]))["count"]
    assert not ca.SlideIndex({"a":pages,"b":pages}).align(track)["count"]
    with invalid():
        ix.align(dict(track,complete=False))
    with invalid():
        ix.align(dict(track,segments=[parts[0],parts[0]]))
    print("OK alignment, negatives, overlap, duplication and minimum support")
    fp="f"*64
    ident=cs.register(snapshot,fp,result,110)
    assert len(cs.overview())==1 and not cs.page_signals(name)
    datafile=config.LOG_DIR/"classroom"/(ident+".json")
    content=datafile.read_text(encoding="utf8")
    assert not any(s in content for s in words)
    fields={'start','end','speech','page','confidence','emphasis'}
    assert all(set(r)==fields and all(type(v) in (float,int) for v in r.values()) for r in json.loads(content)["spans"])
    cs.change(ident,"enable")
    ref=cs.page_signals(name)
    assert len(ref)==3 and ref[1]["emphasis"]==1 and ref[1]["seconds"]==20
    assert cs.register(snapshot,fp,result,110)==ident and cs.page_signals(name)==ref
    assert 1 in lecture_map.signals(name,range(1,26))
    assert not lecture_map.signals(name,[21])
    pt=dict(source_file=name,slide_start=1,slide_end=3)
    scores=cs.scores_for({"points":{"a":pt,"b":dict(pt,source_file="课件/其他.pdf")}})
    assert set(scores)=={"a"} and scores["a"]==max(ref.values(),key=lambda v:v["score"])
    assert review_scope._weight(scores["a"])>0
    assert cs.overview()[0]["enabled"] and cs.overview()[0]["intervals"]==6
    initial=cs.overview()[0]
    assert initial["fingerprint"]==fp and initial["retained"]==60
    assert [len(p["parts"]) for p in sorted(initial["pages"],key=lambda p:p["page"])]==[2,2,2]
    cs.change(ident,"ignore",revision=initial["revision"],slot="1")
    changed=cs.overview()[0]
    assert changed["ignored"]==1 and changed["retained"]==50
    assert cs.page_signals(name)[1]["emphasis"]==0 and cs.page_signals(name)[1]["seconds"]==10
    assert cs.register(snapshot,fp,result,110)==ident and cs.overview()[0]["ignored"]==1
    with invalid():
        cs.change(ident,"ignore",revision=initial["revision"],slot="2")
    with invalid():
        cs.change(ident,"ignore",revision=changed["revision"],slot="10")
    cs.change(ident,"restore",revision=changed["revision"],slot="1")
    assert cs.page_signals(name)==ref
    for slot in range(6):
        cs.change(ident,"ignore",revision=cs.overview()[0]["revision"],slot=str(slot))
    assert not cs.overview()[0]["enabled"] and not cs.page_signals(name)
    with invalid():
        cs.change(ident,"enable")
    for slot in range(6):
        cs.change(ident,"restore",revision=cs.overview()[0]["revision"],slot=slot)
    assert not cs.overview()[0]["enabled"]
    cs.change(ident,"enable")
    assert cs.page_signals(name)==ref
    print("OK individual withdrawal, idempotency, stale card, all excluded, restore, re-enable")
    cs.change(ident,"disable")
    assert not cs.page_signals(name) and not lecture_map.signals(name,pages)
    cs.change(ident,"enable")
    print("OK opt-in, idempotence, numeric projection, weak signals, withdrawal")
    old=file.read_bytes()
    when=file.stat().st_mtime_ns
    file.write_bytes(old[:-1]+bytes([old[-1]^1]))
    os.utime(file,ns=(when,when))
    assert not cs.page_signals(name) and not cs.overview()[0]["valid"]
    with invalid():
        cs.change(ident,"enable")
    with invalid():
        cs.register(snapshot,fp,result,110)
    file.write_bytes(old)
    assert cs.page_signals(name)==ref
    with patch.object(config,"LOG_DIR",home/"different_subject"):
        assert not cs.page_signals(name)
    with invalid():
        cs.register(snapshot,fp,dict(result,policy="stale"),110)
    with invalid():
        cs.register(snapshot,fp,dict(result,rows=[dict(result["rows"][0],speech=float("nan"))]),110)
    with invalid():
        cs.register(snapshot,fp,result,1)
    with invalid():
        cs.change("bad-id","enable")
    cs.change(ident,"remove")
    assert not cs.overview() and file.is_file()
    print("OK same-size and same-time replacement, version, subject, malformed data and removal")
    with patch.object(classroom,"location",return_value=home):
        with invalid():
            classroom.reserve("default",name,"wav",classroom.MAX_BYTES+1)
        ticket=classroom.reserve("default",name,"wav",12)
        with invalid():
            classroom.reserve("default",name,"wav",12)
        with invalid():
            classroom.accept(io.BytesIO(b"tiny"),ticket)
        assert not classroom.running()
        ticket=classroom.reserve("default",name,"wav",12)
        classroom.stop()
        with invalid():
            classroom.accept(io.BytesIO(b"a"*12),ticket)
        assert not classroom.running() and not cs.overview()
    print("OK interrupted transfer, concurrent request, file limit, cancellation")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="lesson-signals-") as folder:
        run(Path(folder))
