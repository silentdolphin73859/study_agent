import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from timetable.cli import main

ROOT = Path(__file__).resolve().parents[1]
DEMO_CASES = ("hust", "zfsoft", "qiangzhi", "generic", "har")


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class TestDemo(unittest.TestCase):
    def test_demo_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "demo")
            buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = main(["demo", "--out", out])
            self.assertEqual(rc, 0, buf.getvalue())
            for case in DEMO_CASES:
                base = os.path.join(out, case)
                files = sorted(os.listdir(base))
                self.assertEqual(files, ["timetable.json"], (case, files))
                data = read_json(os.path.join(base, "timetable.json"))
                self.assertEqual(data["schema_version"], "1.0")
                self.assertGreater(len(data["meetings"]), 0, case)


class TestInspect(unittest.TestCase):
    def test_inspect_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["inspect", "--input", str(ROOT / "fixtures" / "curl_hust.txt"), "--json-output"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["detection"]["vendor"], "hust_hub")
        self.assertEqual(payload["school"]["id"], "hust")

    def test_schools(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["schools", "--json-output"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        for school_id in ("hust", "demo_zfsoft", "demo_qiangzhi", "example_generic"):
            self.assertIn(school_id, payload["schools"])

    def test_guide(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["guide"])
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("PROMPTS.md", text)
        self.assertIn("timetable.json", text)


class TestImport(unittest.TestCase):
    def test_import_hub_raw_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "import", "--input", str(ROOT / "fixtures" / "hust_weeks.json"),
                    "--term", "2026-2027-1", "--school", "hust",
                    "--out", out, "--json-output",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["stats"]["meetings"], 3)
            data = read_json(os.path.join(out, "timetable.json"))
            self.assertEqual(data["source"]["vendor"], "hust_hub")
            self.assertEqual(data["source"]["term_start_date"], "2026-09-07")

    def test_import_arbitrary_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "import", "--input", str(ROOT / "fixtures" / "generic_schedule.json"),
                    "--term", "2026-2027-1", "--school", "example_generic",
                    "--out", out, "--json-output",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["stats"]["meetings"], 3)
            data = read_json(os.path.join(out, "timetable.json"))
            self.assertEqual(data["source"]["vendor"], "generic_json")
            self.assertEqual(data["source"]["term_start_date"], "2026-09-07")

    def test_import_schema_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = os.path.join(tmp, "first")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main([
                    "import", "--input", str(ROOT / "fixtures" / "generic_schedule.json"),
                    "--term", "2026-2027-1", "--school", "example_generic", "--out", first,
                ]), 0)
            second = os.path.join(tmp, "second")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "import", "--input", os.path.join(first, "timetable.json"),
                    "--format", "schema", "--out", second, "--json-output",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["stats"]["meetings"], 3)


class TestExtractHar(unittest.TestCase):
    def test_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "extract", "--har", str(ROOT / "fixtures" / "demo.har"),
                    "--term", "2026-2027-1", "--school", "demo_zfsoft",
                    "--out", out, "--json-output",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["stats"]["meetings"], 2)
            data = read_json(os.path.join(out, "timetable.json"))
            self.assertEqual(data["source"]["adapter"], "har")
            self.assertEqual(data["source"]["term_start_date"], "2026-09-07")


class TestErrors(unittest.TestCase):
    def test_unknown_vendor_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "curl_unknown.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("curl 'https://jw.unknown.example.edu.cn/abc/def' -b 'JSESSIONID=x'\n")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["fetch", "--input", path, "--term", "2026-2027-1", "--out", os.path.join(tmp, "out")])
            self.assertEqual(rc, 4, err.getvalue())
            self.assertIn("E_DETECT", err.getvalue())

    def test_bad_input_exit_code(self):
        err = io.StringIO()
        with redirect_stderr(err):
            rc = main(["fetch", "--input", "no-such-file.txt", "--term", "2026-2027-1"])
        self.assertEqual(rc, 5)
        self.assertIn("E_PARSE", err.getvalue())


if __name__ == "__main__":
    unittest.main()
