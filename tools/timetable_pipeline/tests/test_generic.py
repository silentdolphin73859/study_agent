import json
import unittest
from datetime import date
from pathlib import Path

from timetable.adapters import get_adapter
from timetable.detect import load_schools
from timetable.generic import (
    best_records_from_json,
    extract_meetings,
    render_template,
    resolve_path,
    term_context,
)
from timetable.http import FixtureHttp
from timetable.session import load_session

ROOT = Path(__file__).resolve().parents[1]
SCHOOLS = load_schools(str(ROOT / "timetable" / "schools"))


def load_fixture():
    with open(ROOT / "fixtures" / "generic_schedule.json", encoding="utf-8") as f:
        return json.load(f)


class TestGenericAdapter(unittest.TestCase):
    def test_fetch(self):
        session = load_session(str(ROOT / "fixtures" / "curl_generic.txt"))
        adapter = get_adapter("generic")
        http = FixtureHttp({"student/timetable": str(ROOT / "fixtures" / "generic_schedule.json")})
        result = adapter.fetch(http, session, SCHOOLS["example_generic"], "2026-2027-1")
        self.assertEqual(len(result.meetings), 3)
        self.assertEqual(result.term_start_date, date(2026, 9, 7))
        by_course = {m.course: m for m in result.meetings}
        self.assertEqual(by_course["高等数学"].teacher, "陈老师")
        self.assertEqual(by_course["高等数学"].location, "教学楼301")
        self.assertEqual(by_course["大学英语"].weekday, 3)
        self.assertEqual(by_course["大学英语"].weeks.weeks, [1, 3, 5, 7, 9, 11, 13, 15])

    def test_missing_config(self):
        session = load_session(str(ROOT / "fixtures" / "curl_generic.txt"))
        adapter = get_adapter("generic")
        with self.assertRaises(Exception):
            adapter.fetch(FixtureHttp({}), session, {"id": "x", "adapter": "generic"}, "2026-2027-1")


class TestRawExtraction(unittest.TestCase):
    def test_best_records(self):
        data = load_fixture()
        records, info = best_records_from_json(data)
        self.assertIsNotNone(records)
        self.assertEqual(len(records), 3)
        self.assertEqual(info["path"], "data.list")

    def test_extract_meetings(self):
        meetings, warnings, info = extract_meetings(load_fixture())
        self.assertEqual(len(meetings), 3)
        self.assertEqual(info["records"], 3)
        self.assertEqual(info["skipped"], 0)
        self.assertIsInstance(warnings, list)

    def test_top_level_list(self):
        data = [{"kcmc": "课程A", "xqj": "1", "jcs": "1-2", "zcd": "1-8周", "cdmc": "101"}]
        records, info = best_records_from_json(data)
        self.assertEqual(len(records), 1)
        meetings, _, _ = extract_meetings(data)
        self.assertEqual(meetings[0].course, "课程A")

    def test_nested_non_candidate_lists(self):
        # 外层数组不是课表记录（例如 HUST 的「周」对象），应继续向下找内层课表数组
        data = {"weeks": [{"MONDAY": []}, {"MONDAY": []}],
                "payload": {"rows": [{"kcmc": "课程A", "xqj": "1", "jcs": "1-2", "zcd": "1-8周"}]}}
        records, info = best_records_from_json(data)
        self.assertIsNotNone(records)
        self.assertEqual(len(records), 1)
        self.assertEqual(info["path"], "payload.rows")

    def test_templates_and_paths(self):
        ctx = term_context("2026-2027-1")
        self.assertEqual(render_template("{year}/{semester}/{xqh}", ctx), "2026/1/20261")
        self.assertEqual(resolve_path({"data": {"list": [1, 2]}}, "data.list.1"), 2)
        self.assertIsNone(resolve_path({"a": 1}, "a.b.c"))


if __name__ == "__main__":
    unittest.main()
