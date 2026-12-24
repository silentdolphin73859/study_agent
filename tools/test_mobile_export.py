"""Offline regression checks for mobile export. No real subject or model required."""
import io
import json
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from core import mobile_content as content, mobile_export as export


class MobileExport(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = dict(log_dir=folder.name, slug="example")

    def make(self, rows, **options):
        parts = []
        result = export.build(rows, self.target, dict(course="代数", format="zip", **options),
                              lambda _, b: parts.append(b))
        return result, parts

    def lecture(self, page):
        return content._row("lecture", page, str(page), "示例内容", "第 1 章", "示例",
                            extra={"page": page}, deck="示例", chapter_key="a")

    def test_reading_only(self):
        for compat in (True, False):
            result, parts = self.make([self.lecture(1)], compat=compat)
            with zipfile.ZipFile(io.BytesIO(parts[0])) as z:
                self.assertEqual("questions.json" in z.namelist(), compat)
                self.assertEqual(len(json.loads(z.read("resources.json"))["question_links"]), int(compat))
            self.assertTrue(result["warnings"])

    def test_identical_revision_then_new_content(self):
        row = self.lecture(3)
        def manifest():
            with zipfile.ZipFile(io.BytesIO(self.make([row])[1][0])) as z:
                return json.loads(z.read("manifest.json"))
        before = manifest()
        self.assertEqual(manifest(), before)
        row["body"] = "新正文"
        after = manifest()
        self.assertEqual(after["pack_id"], before["pack_id"])
        self.assertEqual(after["revision"], before["revision"]+1)

    def test_split_no_dangling_links(self):
        rows = [self.lecture(i) for i in range(24)]
        rows.append(content._row("memory", 30, "章末复习", "要点", chapter_key="a"))
        for r in rows:
            r["body"] *= 125
        with patch.object(export, "ZIP_LIMIT", 76000):
            result, parts = self.make(rows)
        self.assertGreater(len(parts), 1)
        self.assertEqual(result["counts"]["resources"], len(rows))
        for b in parts:
            self.assertLessEqual(len(b), 76000)
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                items = json.loads(z.read("resources.json"))["items"]
                ids = {r["id"] for r in items}
                for r in items:
                    self.assertTrue(set(r["related_ids"]) <= ids)

    def test_chapter_filters_and_order(self):
        rows = [self.lecture(n) for n in (2, 1, 12)]
        other = content._row("term", 31, "术语", "定义", chapter_key="a")
        rows.append(other)
        self.assertEqual(content.catalog({r["id"]: r for r in rows})[-1]["decks"], ["示例"])
        with zipfile.ZipFile(io.BytesIO(self.make(rows)[1][0])) as z:
            items = sorted(json.loads(z.read("resources.json"))["items"], key=lambda x: x["id"])
            self.assertEqual([r.get("page") for r in items], [1, 2, 12, None])

    def test_private_strings_blocked_even_in_fallback(self):
        private = content._row("question", "q", "问题", "", item=dict(stem=r"请打开 D:\notes\abc"))
        secret = content._row("note", 2, "笔记", "sk-"+"1"*32)
        result, parts = self.make([private, secret])
        self.assertEqual([], parts)
        self.assertEqual(len(result["warnings"]), 2)

    def test_zip_unanswered_is_reading_only(self):
        row = content._row("question", 1, "问题", "", item=dict(stem="没有可靠答案"))
        result, parts = self.make([row], compat=False)
        self.assertEqual(result["counts"]["resources"], 1)
        self.assertEqual(result["files"][0]["questions"], 0)
        with zipfile.ZipFile(io.BytesIO(parts[0])) as z:
            self.assertIn("没有可靠答案", z.read("resources.json").decode())
