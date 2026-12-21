import unittest
from datetime import date
from pathlib import Path

from timetable.adapters import adapter_names, get_adapter
from timetable.detect import load_schools
from timetable.http import FixtureHttp
from timetable.session import load_session

ROOT = Path(__file__).resolve().parents[1]
SCHOOLS = load_schools(str(ROOT / "timetable" / "schools"))


def _fixture(*routes):
    return FixtureHttp({key: str(ROOT / "fixtures" / rel) for key, rel in routes})


class TestRegistry(unittest.TestCase):
    def test_adapters_present(self):
        for name in ("hust_hub", "zfsoft_new", "zfsoft_old", "qiangzhi", "generic", "smartcourse"):
            self.assertIn(name, adapter_names())


class TestHustAdapter(unittest.TestCase):
    def test_fetch_fixture(self):
        session = load_session(str(ROOT / "fixtures" / "curl_hust.txt"))
        adapter = get_adapter("hust_hub")
        http = _fixture(
            ("schedule/getStudentScheduleByXqh", "hust_weeks.json"),
            ("getStudentScheduleByzc", "hust_byzc.json"),
        )
        result = adapter.fetch(http, session, SCHOOLS["hust"], "2026-2027-1")
        self.assertEqual(len(result.meetings), 3)
        self.assertEqual(result.term_start_date, date(2026, 9, 7))
        by_course = {m.course: m for m in result.meetings}
        meeting = by_course["高等数学"]
        self.assertEqual(meeting.weekday, 1)
        self.assertEqual((meeting.start_period, meeting.end_period), (1, 2))
        self.assertEqual(meeting.weeks.weeks, [1, 2, 3])
        self.assertEqual(meeting.teacher, "陈老师")
        self.assertEqual(meeting.location, "示例楼201")
        self.assertEqual(result.meta["xqh"], "20261")


class TestZfsoftNewAdapter(unittest.TestCase):
    def test_fetch_fixture(self):
        session = load_session(str(ROOT / "fixtures" / "curl_zfsoft.txt"))
        adapter = get_adapter("zfsoft_new")
        http = _fixture(("xskbcx_cxXsgrkb", "zfsoft_kb.json"))
        result = adapter.fetch(http, session, SCHOOLS["demo_zfsoft"], "2026-2027-1")
        self.assertEqual(len(result.meetings), 2)
        by_course = {m.course: m for m in result.meetings}
        self.assertEqual(by_course["高等数学"].weeks.weeks, list(range(1, 17)))
        self.assertEqual(by_course["大学英语"].weeks.weeks, [1, 3, 5, 7, 9, 11, 13, 15])
        self.assertEqual(by_course["大学英语"].weekday, 5)
        self.assertEqual(result.term_start_date, date(2026, 9, 7))


class TestQiangzhiAdapter(unittest.TestCase):
    def test_fetch_fixture(self):
        session = load_session(str(ROOT / "fixtures" / "curl_qiangzhi.txt"))
        adapter = get_adapter("qiangzhi")
        http = _fixture(("xskb_list.do", "qiangzhi_kb.html"))
        result = adapter.fetch(http, session, SCHOOLS["demo_qiangzhi"], "2026-2027-1")
        self.assertEqual(len(result.meetings), 4)
        by_course = {m.course: m for m in result.meetings}
        self.assertIn("高等数学", by_course)
        self.assertEqual(by_course["论文写作"].weeks.weeks, list(range(1, 9)))
        self.assertEqual(by_course["线性代数"].weeks.weeks, list(range(9, 17)))
        self.assertTrue(any("启发式" in w for w in result.warnings))


if __name__ == "__main__":
    unittest.main()
