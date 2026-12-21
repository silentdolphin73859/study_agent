import json
import unittest
from pathlib import Path

from timetable.errors import ParseError
from timetable.harextract import extract_from_har, load_har

ROOT = Path(__file__).resolve().parents[1]


def _har_text() -> str:
    return (ROOT / "fixtures" / "demo.har").read_text(encoding="utf-8")


class TestHarExtract(unittest.TestCase):
    def test_extract(self):
        result = extract_from_har(_har_text())
        self.assertEqual(len(result.meetings), 2)
        by_course = {m.course: m for m in result.meetings}
        self.assertEqual(by_course["高等数学"].weekday, 3)
        self.assertEqual(by_course["高等数学"].teacher, "陈老师")
        self.assertEqual(by_course["大学英语"].weeks.weeks, [1, 3, 5, 7, 9, 11, 13, 15])
        self.assertIn("url", result.meta)
        self.assertGreater(result.meta.get("score", 0), 0)

    def test_hust_har(self):
        # HUST 的接口返回是「周列表」，HAR 提取应自动识别并解析整学期
        weeks = json.loads((ROOT / "fixtures" / "hust_weeks.json").read_text(encoding="utf-8"))
        har = {
            "log": {
                "entries": [
                    {
                        "request": {
                            "method": "GET",
                            "url": "https://hubs.hust.edu.cn/schedule/getStudentScheduleByXqh?XQH=20261",
                            "headers": [],
                            "cookies": [],
                        },
                        "response": {
                            "status": 200,
                            "content": {
                                "mimeType": "application/json",
                                "text": json.dumps(weeks, ensure_ascii=False),
                            },
                        },
                    }
                ]
            }
        }
        result = extract_from_har(har)
        self.assertEqual(len(result.meetings), 3)
        self.assertEqual(result.meta.get("kind"), "hust")
        self.assertEqual(result.term_start_date.isoformat(), "2026-09-07")
        self.assertEqual({m.course for m in result.meetings},
                         {"高等数学", "大学英语", "线性代数"})

    def test_invalid_har(self):
        with self.assertRaises(ParseError):
            load_har('{"foo": 1}')
        with self.assertRaises(ParseError):
            extract_from_har('{"log": {"entries": []}}')

    def test_har_with_no_json(self):
        har = {
            "log": {
                "entries": [
                    {
                        "request": {"method": "GET", "url": "https://x/y"},
                        "response": {"status": 200, "content": {"text": "<html>no json</html>"}},
                    }
                ]
            }
        }
        with self.assertRaises(ParseError):
            extract_from_har(har)


if __name__ == "__main__":
    unittest.main()
