import os
import tempfile
import unittest
from pathlib import Path

from timetable.errors import ParseError
from timetable.session import (
    Cookie,
    Session,
    load_session,
    parse_cookie,
    parse_curl,
    parse_har,
)

ROOT = Path(__file__).resolve().parents[1]


class TestCurl(unittest.TestCase):
    def test_parse_fixture(self):
        text = (ROOT / "fixtures" / "curl_hust.txt").read_text(encoding="utf-8")
        session = parse_curl(text)
        self.assertEqual(session.base_url, "https://hubs.hust.edu.cn")
        self.assertEqual(session.source, "curl")
        names = {c.name for c in session.cookies}
        self.assertEqual(names, {"JSESSIONID", "route"})
        self.assertIn("Edg/158", session.headers["User-Agent"])
        self.assertNotIn("FAKE_HUST_SESSION_FOR_DEMO", repr(session.summary()))

    def test_cookie_header_filtering(self):
        session = Session(
            cookies=[
                Cookie("a", "1", domain=None),
                Cookie("b", "2", domain="hubs.hust.edu.cn"),
                Cookie("c", "3", domain="other.example.com"),
                Cookie("s", "4", domain="hubs.hust.edu.cn", secure=True),
            ],
            base_url="https://hubs.hust.edu.cn",
        )
        header = session.cookie_header("https://hubs.hust.edu.cn/schedule/x")
        self.assertIn("a=1", header)
        self.assertIn("b=2", header)
        self.assertNotIn("c=3", header)
        self.assertIn("s=4", header)
        insecure = session.cookie_header("http://hubs.hust.edu.cn/schedule/x")
        self.assertNotIn("s=4", insecure)

    def test_invalid(self):
        with self.assertRaises(ParseError):
            parse_curl("no url here")


class TestHarCookieNetscape(unittest.TestCase):
    def test_har(self):
        har = {
            "log": {
                "entries": [
                    {
                        "request": {
                            "url": "https://jw.example.edu.cn/jwglxt/a.html",
                            "headers": [
                                {"name": "User-Agent", "value": "UA-TEST"},
                                {"name": "Cookie", "value": "JSESSIONID=HAR123; route=r1"},
                            ],
                            "cookies": [
                                {"name": "JSESSIONID", "value": "HAR123", "domain": "jw.example.edu.cn"},
                            ],
                        }
                    }
                ]
            }
        }
        session = parse_har(har)
        self.assertEqual(session.base_url, "https://jw.example.edu.cn")
        self.assertEqual(session.cookie_header("https://jw.example.edu.cn/x"), "JSESSIONID=HAR123")
        self.assertEqual(session.headers["User-Agent"], "UA-TEST")

    def test_cookie_string(self):
        session = parse_cookie("JSESSIONID=abc; route=xyz", "https://hubs.hust.edu.cn")
        self.assertEqual(session.cookie_header("https://hubs.hust.edu.cn/a"), "JSESSIONID=abc; route=xyz")

    def test_netscape_and_autodetect(self):
        content = (
            "# Netscape HTTP Cookie File\n"
            ".hust.edu.cn\tTRUE\t/\tTRUE\t0\tJSESSIONID\tabc123\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cookies.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            session = load_session(path)
            self.assertEqual(session.source, "netscape")
            self.assertEqual(session.cookie_header("https://hubs.hust.edu.cn/x"), "JSESSIONID=abc123")
            self.assertEqual(session.cookie_header("http://hubs.hust.edu.cn/x"), "")

    def test_autodetect_curl(self):
        path = str(ROOT / "fixtures" / "curl_zfsoft.txt")
        session = load_session(path)
        self.assertEqual(session.source, "curl")
        self.assertEqual(session.base_url, "https://jw.example.edu.cn")


if __name__ == "__main__":
    unittest.main()
