"""Run with python -m unittest tools.test_mobile_questions from the repo root."""
import io
import json
from pathlib import Path
import unittest
from zipfile import ZipFile

from core.mobile_questions import card, convert


class MobileQuestions(unittest.TestCase):
    def setUp(self):
        self.item = dict(stem="请选择一项", options=["A．甲", "（Ｂ）乙", "C、丙"],
                         type="choice", answer="B。这个选项正确。", chapter_name="第一章",
                         exam_tag={"status": "done", "tag": "分类辨析"})

    def convert(self, **fields):
        return convert({**self.item, **fields}, "示例课", "q1")

    def test_single(self):
        q, warning = self.convert(option_explanations={"B": "原有说明"})
        self.assertFalse(warning)
        self.assertEqual(q["type"], "single_choice")
        self.assertEqual(q["answer"], "乙")
        self.assertEqual(q["options"], ["甲", "乙", "丙"])
        self.assertEqual(set(q["option_explanations"]), set(q["options"]))
        self.assertEqual(q["option_explanations"]["乙"], "原有说明")
        self.assertIn("未提供逐项解析", q["option_explanations"]["甲"])
        self.assertIn(self.item["answer"], q["overall_explanation"])
        self.assertEqual(q["chapter"], "第一章")
        self.assertIn("分类辨析", q["tags"])

    def test_multi(self):
        for answer in ["答案：Ｃ、Ａ", "A C", "AC", "A，C。说明", "答案：A和C"]:
            with self.subTest(answer=answer):
                q, warning = self.convert(answer=answer, coach_workbook={"section_type": "multiple_choice"})
                self.assertFalse(warning)
                self.assertEqual(q["type"], "multiple_choice")
                self.assertEqual(q["answer"], ["甲", "丙"])

    def test_shared_options(self):
        group = {"options": ["alpha", "beta", "gamma"], "keys": ["D", "A", "E"]}
        q, warning = self.convert(options=[], coach_group=group, answer="A")
        self.assertFalse(warning)
        self.assertEqual(q["answer"], "beta")
        q, warning = self.convert(coach_group=group)
        self.assertIsNone(q)
        self.assertTrue(warning)

    def test_judgment(self):
        for raw, answer in [("√", "正确"), ("×", "错误"), ("正确。说明", "正确"), ("错误", "错误")]:
            for options in [[], ["A. 错误", "B. 正确"]]:
                q, warning = self.convert(type="judgment", options=options, answer=raw)
                self.assertFalse(warning)
                self.assertEqual(q["answer"], answer)

    def test_formula(self):
        q, warning = self.convert(options=[], option_pieces={
            "A": [{"type": "text", "text": "甲"}],
            "B": [{"type": "formula_candidate", "latex": r"\frac{a}{b}"}],
        })
        self.assertFalse(warning)
        self.assertEqual(q["answer"], r"$\frac{a}{b}$")

    def test_short_answer(self):
        text = "完整原文。" * 1800
        q, warning = self.convert(type="short", options=[], answer=text,
                                  exam_reference_answer={"answer": "模型拟答"})
        self.assertFalse(warning)
        self.assertEqual(q["content"], text)
        self.assertEqual(q["type"], "knowledge_card")
        self.assertFalse({"options", "answer", "option_explanations"} & q.keys())

    def test_require_explicit_ai_opt_in(self):
        item = dict(self.item, answer="", exam_reference_answer={"answer": "A"})
        self.assertIsNone(convert(item, "课程", "q1")[0])
        q, warning = convert(item, "课程", "q1", allow_ai=True)
        self.assertIn("AI", warning)
        self.assertIn("AI", q["content"])
        self.assertEqual(q["type"], "knowledge_card")

    def test_ungradable_cards(self):
        for fields in [dict(answer="A或B"), dict(answer="D"), dict(answer="A、A"),
                       dict(options=["甲", "甲", "丙"]), dict(options=["甲", "乙", "以上都对"]),
                       dict(section_type="single_choice", answer="AB"), dict(type="multiple")]:
            with self.subTest(fields=fields):
                q, warning = self.convert(**fields)
                self.assertTrue(warning)
                self.assertEqual(q["type"], "knowledge_card")
                self.assertIn("A. 甲", q["stem"])
                self.assertNotIn("answer", q)

    def test_missing_or_unsafe(self):
        for fields in [dict(answer=""), dict(stem=""), dict(visuals=[{}]), dict(coach_figures=[{}]),
                       dict(coach_answer_figures=[{}]), dict(pieces=[{"type": "table_crop"}]),
                       dict(options=["甲", ""]), dict(stem="如图所示"), dict(incomplete=True),
                       dict(stem=r"本地文件 C:\Users\private\file.pdf"), dict(answer="见[原图]")]:
            with self.subTest(fields=fields):
                q, warning = self.convert(**fields)
                self.assertIsNone(q)
                self.assertTrue(warning)
        with self.assertRaises(ValueError):
            card("id", "课程", "无答案", "", [])

    def test_starter(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "starter.zip"
        if not path.exists():
            self.skipTest("示例包未安装")
        with ZipFile(path) as starter, ZipFile(io.BytesIO(starter.read("documents/00001.zip"))) as doc:
            rows = json.loads(doc.read("content.json"))["children"]
        questions = [convert(row["payload"], "数学", row["id"])[0] for row in rows]
        self.assertEqual(len(questions), 12)
        self.assertEqual([x["answer"] for x in questions if x["type"] == "single_choice"],
                         ["9，6，3，0", "33 个"])
        self.assertEqual(sum(x["type"] == "knowledge_card" for x in questions), 10)


if __name__ == "__main__":
    unittest.main()
