"""Offline smoke test for the packaged CLI, review workflow and overview import."""
import os
from pathlib import Path
import sys
import tempfile
import threading


def check(home):
    os.environ.pop("STUDY_TIMETABLE_PIPELINE", None)
    os.environ["KB_HOME"] = str(home)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import config, school_timetable, timetable, timetable_cli

    assert config.ROOT == home
    root = school_timetable.pipeline_root()
    assert root == config.BUNDLE_ROOT / "tools" / "timetable_pipeline"
    thread = {}
    turn = {"stop": threading.Event(), "prompt": "", "actions": []}

    def call(name, **args):
        result = timetable_cli.invoke("timetable_cli_" + name, args, thread, turn)
        assert result["ok"], result
        return result

    info = call("info")
    assert info["bundled"] and "hust" in info["schools"]
    print("Built-in CLI ready", sorted(info["schools"]))
    fixtures = root / "fixtures"
    curl = fixtures / "curl_hust.txt"
    turn["prompt"] = str(curl)
    inspection = call("inspect", input=str(curl))
    assert inspection["detection"]["adapter"] == "hust_hub", inspection
    assert "FAKE_HUST_SESSION" not in str(inspection)
    outputs = set()
    for command, filename in [("extract", "demo.har"), ("import", "generic_schedule.json")]:
        src = fixtures / filename
        turn["prompt"] = str(src)
        data = call("run", command=command, input=str(src), term="2026-2027-1", term_start="2026-09-07")
        target = Path(data["output_file"])
        assert target.is_relative_to(home / "timetable" / "out") and target.is_file()
        assert target not in outputs
        outputs.add(target)
        artifact = data["artifact_id"]
        try:
            call("stage", artifact_id=artifact)
        except ValueError as exc:
            assert "核对" in str(exc)
        else:
            raise AssertionError("Unreviewed artifact was accepted")
        review = call("review", artifact_id=artifact)
        assert review["meetings"] > 0
        staged = call("stage", artifact_id=artifact)
        result = timetable.commit_import(staged["import_id"])
        assert result["ok"] and result["added"] + result["skipped"] == review["meetings"]
        print(command, review["meetings"], result["message"])
    before = timetable.lessons()["lessons"]
    again = school_timetable.prepare(dict(mode="offline", content=src.read_text(encoding="utf-8"),
                                         term="2026-2027-1", term_start_date="2026-09-07"))
    assert timetable.commit_import(again["id"])["added"] == 0
    assert before and before == timetable.lessons()["lessons"]
    print("Overview, offline bridge and duplicate check passed.")
    from core.console_dashboard import DashboardConsole
    handler=DashboardConsole({"timetable":timetable})
    def add(title,day):
        return timetable.change(dict(weekday=day,title=title,start_period=1,end_period=2),"save")["lesson"]
    row=add("课堂训练",1)
    def allow(text):
        try:
            handler._authorize_deletion("delete_lesson",row,{"prompt":text})
        except ValueError:
            return False
        return True
    assert allow("请把课程表里的课堂训练删掉。")
    assert allow("删除课程 课堂训练")
    assert allow("删除周一的课堂训练")
    for text in ("只看课表，不要删除任何课程","上周上哪门课","删除课程 分析化学","删除周三的课堂训练",
                 "删除课程 课堂训练拓展","删除课程 课堂训练的笔记","是否删除这门课程？","删除课程 课堂训练，先别动"):
        assert not allow(text),text
    add("课堂训练",2)
    assert not allow("删除课程 课堂训练")
    by_id=f"删除课程编号 {row['id']}"
    assert allow(by_id)
    timetable.change(dict(id=row["id"],revision=row["revision"],weekday=3),"save")
    assert not allow(by_id)
    print("OK console delete scope, homonyms, negations, exact IDs and stale versions")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp).resolve())
