import sys,os,tempfile,json,zipfile,io
from pathlib import Path
from collections import Counter
from contextlib import closing
def run(out):
    with tempfile.TemporaryDirectory() as tmp:
        for k in list(os.environ):
            if k.startswith("KB_"):del os.environ[k]
        os.environ["KB_HOME"]=tmp
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from core import subjects,config,starter,db,mobile_content as mc,mobile_export as me
        subjects.restore()
        config.ensure_dirs()
        assert config.ROOT.resolve()==Path(tmp).resolve()
        assert starter.install_example()
        target=dict(db_path=config.DB_PATH,raw_dir=config.RAW_DIR,log_dir=config.LOG_DIR,notes_dir=config.NOTES_DIR,slug=subjects.current())
        with closing(db.connect()) as c:
            rows=mc.collect(c,target)
        selected=list(rows.values())
        print(Counter(r["kind"] for r in selected))
        assert len(mc.catalog(rows))==32
        for mode in ["json","zip"]:
            data=[]
            opts=dict(course="数学示例课",format=mode,images=True)
            info=me.build(selected,target,opts,lambda i,b:data.append(b))
            print(mode, info["counts"])
            assert len(data)==1
            if mode=="json":
                assert len(json.loads(data[0])["questions"]) == 32
            else:
                with zipfile.ZipFile(io.BytesIO(data[0])) as z:
                    assert len(json.loads(z.read("resources.json"))["items"]) == 20
                    assert len(json.loads(z.read("questions.json"))["questions"]) == 17
                    assert len([n for n in z.namelist() if n.endswith(".png")]) == 3
            if out:
                out.mkdir(exist_ok=True,parents=True)
                (out/("StudyAgent-Math."+mode)).write_bytes(data[0])
if __name__=="__main__":
    run(Path(sys.argv[1]) if len(sys.argv)>1 else None)
