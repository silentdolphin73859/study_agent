"""Offline regression tests for focus-mode fill-in reviews. No network or live library."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ != "__main__":
    raise unittest.SkipTest("Run as a standalone script against disposable data.")
_work = tempfile.TemporaryDirectory(prefix="check-selftest-")
for key in list(os.environ):
    if key.startswith(("KB_", "CONSOLE_")) or key.endswith(("_API_KEY", "_API_TOKEN")):
        del os.environ[key]
os.environ.update(KB_HOME=_work.name, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import config, db, review_scope as scope, review_selftest as st, review_selftest_harness as harness
from core import starter, study_coach, subjects

assert config.ROOT == Path(_work.name).resolve()


def point(i, title="概念辨析", body="现象 A 在固定条件下由机制 B 引起。"):
    return dict(point_id=f"id{i}", document_id=2, chapter="1:2", title=title, body=body,
                source_file="课件/a.pdf", slide_start=i, slide_end=i, topic=f"part{i//6}")


def course(points):
    return dict(id="course", title="操作练习", document_id=2, chapter="1:2", files={"课件/a.pdf"},
                chapters={"1:2"}, point_count=len(points), points={p["point_id"]: p for p in points})


def question(p):
    n = p["slide_start"]
    return {"point_id": p["point_id"], "prompt": f"现象 A{n} 在固定条件下由 ____ 引起。", "answer": "机制 B"}


def read_all(task):
    offset = 0
    while offset is not None:
        offset = task.invoke("review_read_batch", {"offset": offset}, None)["next_offset"]


class FocusTests(unittest.TestCase):
    def test_scope(self):
        cases = [
            ("课件第 1 页｜封面", "教师姓名与日期", ""),
            ("目录页：接下来的五类药", "五类的目录与顺序", ""),
            ("全球市场销售额", "某年的市场销售额", ""),
            ("历年发现史", "一位名人的历史贡献", ""),
            ("临床病例", "张先生，20 岁，服用 40 mg。", ""),
            ("表格", "[图片]", ""),
            ("标题", "![图](example.png)", ""),
            ("空白页", "此页无可用文本。", ""),
            ("病例分析", "给出的浓度差异反映了波动大小。", "method"),
            ("方程与例 10-2", "临界条件决定求解方法。", "method"),
            ("药物发展简史与分代", "各代作用机制存在差异，重点在于区分。", "mixed"),
            ("前置知识：概念", "这个定义是后续推导的基础。", "concept"),
            ("半衰期与速率常数的关系", "消除半衰期乘 k 等于 0.693。", "concept"),
            ("阈值与条件", "上限和下限分别取 20 和 10。", "concept"),
            ("临床剂量上限", "某专业标准对剂量规定为 5 mg。", "concept"),
        ]
        for i, (title, body, mode) in enumerate(cases, 1):
            with self.subTest(title=title):
                self.assertEqual(scope._mode(point(i, title, body))[0], mode)
        self.assertEqual(scope.cited_pages("课件第 3 页；教材第 12 页；PPT第 16–18 页。"), {3, 16, 17, 18})
        self.assertFalse(scope.cited_pages("教材第 123 页，练习册 p.2。"))

    def test_limits(self):
        c = course([point(i) for i in range(1, 42)])
        for n in (8, 12, 20, 0):
            with patch.object(scope, "_signals", return_value={}):
                p, s = scope.select(c, [], {}, limit=n)
            ids = {x["point_id"] for x in p}
            self.assertEqual(len(ids), n or 41)
            self.assertEqual(len(ids), s["selected"])
            self.assertEqual(s["eligible"], 41)
        for bad in (None, -1, 1, True, "8", 8.0, 300):
            with self.assertRaises(ValueError):
                scope.select(c, [], {}, limit=bad)
        with patch.object(scope, "_signals", return_value={}):
            first, _ = scope.select(c, [], {}, limit=8)
            weak = dict(first[0], count=1)
            new, _ = scope.select(c, [weak], {x["point_id"]: 5 for x in first}, limit=8)
            self.assertIn(weak["point_id"], {x["point_id"] for x in new})
            self.assertTrue(len({x["point_id"] for x in first} & {x["point_id"] for x in new}) < 4)

    def test_optional_recordings(self):
        p = [point(i) for i in range(1, 42)] + [point(42, "纯目录", "课件的所有章节顺序")]
        c = course(p)
        with patch.object(scope, "_signals", return_value={}):
            baseline, _ = scope.select(c, [], {}, limit=8)
        baseline_ids = {x["point_id"] for x in baseline}
        other = next(x for x in reversed(p[:-1]) if x["point_id"] not in baseline_ids)
        for value in (None, [], {"score": 1, "confidence": 0.1}, {"score": float("nan"), "confidence": 1},
                      {"score": 0.6, "confidence": "bad"}):
            with patch.object(scope, "_signals", return_value={other["point_id"]: value}):
                selected, summary = scope.select(c, [], {}, limit=8)
                self.assertEqual(selected, baseline)
                self.assertFalse(summary["classroom"])
        evidence = {"score": 1.0, "confidence": 0.95, "seconds": 120, "emphasis": 2}
        with patch.object(scope, "_signals", return_value={other["point_id"]: evidence, "id42": evidence}):
            selected, summary = scope.select(c, [], {}, limit=8)
        self.assertIn(other["point_id"], {x["point_id"] for x in selected})
        self.assertNotIn("id42", {x["point_id"] for x in selected})
        self.assertTrue(summary["classroom"])

    def test_quality(self):
        p = dict(point(3, "样例", "适用条件包含 0.693、140/90、5 mg 和 1.205。"), review_mode="concept")
        for mode, prompt, answer in [
            ("method", "所用药物的剂量是 ____ mg。", "500"),
            ("method", "稳态时测得的峰谷浓度比是 ____。", "$1.205$（允许小数）"),
            ("method", "该病例的体重为 ____。", "70 kg"),
            ("concept", "首次获诺贝尔奖在 ____ 年。", "1939"),
            ("concept", "药品在报告中的市场占有率 ____。", "57%"),
            ("concept", "原始剂量为 ____。", "20"),
            ("concept", "如图所示，第二条曲线代表 ____。", "给药后的浓度"),
            ("concept", "根据下表，第四栏是 ____。", "清除速率"),
            ("concept", "结构图中标注出的药物是 ____。", "药物甲"),
            ("concept", "红圈标注的比例为 ____。", "63.9%"),
            ("concept", "例 8-1 中用了 ____ 方法。", "回归"),
            ("concept", "第 3 页讨论了 ____。", "机制"),
            ("concept", "标准答案是 ____。", "见课件"),
            ("concept", "可利用清除率来获得 ____。", "清除率"),
            ("concept", "该常数的参考数值是 ____。", "277.3"),
            ("concept", "答案 ____。", "匿名"),
        ]:
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                scope.check_item(dict(p, review_mode=mode), prompt, answer)
        for mode, prompt, answer in [
            ("concept", "某氨基酰衍生物的名称中，表示氮原子所连官能团的词是 ____。", "氨基"),
            ("concept", "一级消除时，半衰期乘 k 约为 ____。", "0.693"),
            ("concept", "按课上所用标准，未服药成人的诊断阈值是 ____ mmHg。", "140/90"),
            ("concept", "给定适用条件下，其推荐剂量上限是 ____。", "5 mg"),
            ("concept", "式中随时间减小的量是 ____。", "浓度"),
            ("concept", "所述方法的适用条件是 ____。", "一级消除；机理表述相近也可"),
            ("method", "峰谷比接近 1，说明浓度的波动较 ____。", "小"),
            ("method", "有效给药的判断条件是 ____。", "位于治疗窗内"),
        ]:
            with self.subTest(prompt=prompt):
                scope.check_item(dict(p, review_mode=mode), prompt, answer)

    def test_leading_definition(self):
        for title, lead, answer in [
            ("材料定义与结构图", "本页是示例材料的基本定义与通式（课件第 2 页）："
                                  "示例材料是含有特定金属母核的人工合成材料。", "特定金属母核"),
            ("延迟时间图解", "延迟时间：从触发开关到设备完成响应所需的时间。", "完成响应"),
            ("差值示意图", "这页的结论值得注意：两个受热相同的物体温度的绝对差值恒等于初始温度差。", "初始温度差"),
        ]:
            with self.subTest(title=title):
                raw = point(2, title, lead + "\n|温度|材料|\n|---|---|\n|70|铝|")
                p, _ = scope.prepare(raw)
                self.assertTrue(p["evidence_only"])
                self.assertNotIn("70", p["body"])
                self.assertNotIn("这页", p["body"])
                self.assertNotIn("本页", p["body"])
                self.assertIn(answer, p["body"])
                scope.check_item(p, p["body"].replace(answer, "____"), answer)
                with self.assertRaises(ValueError):
                    scope.check_item(p, "材料的特征温度为____。", "70")
        for body in [
            "读图推断：示例材料是含有特定金属母核的人工合成材料。",
            "|材料类别|示例材料是含有特定金属母核的人工合成材料。|",
            "这页的结论仅在低温成立：温度差值恒等于初始温度差。",
            "本页是结构图的定义：示例材料是含有特定金属母核的人工合成材料。",
        ]:
            with self.subTest(body=body):
                self.assertIsNone(scope.prepare(point(2, "结构图", body))[0])

    def test_diagnostic_criteria(self):
        p = dict(point(1, "阈值与诊断", "≥18 岁成年人在未使用相关药物的情况下，"
                        "按两项指标 120 和 85 的界值诊断。"), review_mode="concept")
        scope.check_item(p, "按所学诊断标准，未用药成人第一项指标不低于 ____。", "120")
        scope.check_item(p, "在____的情况下，成年人的诊断切点是 120 和 85。", "未使用相关药物")
        scope.check_item(p, "按诊断标准，年满 18 岁且未用药的人群两项界值分别是____。", "120/85")
        for stem, answer in [
            ("按所学诊断标准，在____的情况下，第一项指标不低于120。", "未使用相关药物"),
            ("按所学诊断标准，成人第一项指标不低于____。", "120"),
            ("按所学诊断标准，未用药成人第一项指标不低于____。", "12"),
            ("未用药成人诊断时，两项指标的界值分别是____。", "120/80"),
            ("甲的测量读数不低于乙的读数，说明____。", "甲更高"),
        ]:
            with self.subTest(stem=stem), self.assertRaises(ValueError):
                scope.check_item(p, stem, answer)
        # An unrelated anecdote should not impose its conditions on a different definition.
        p["body"] = "患者是≥18岁成年人，在未使用药物的情况下接受测试。另一病种以 50 为诊断阈值。"
        scope.check_item(p, "另一病种的诊断阈值为____。", "50")

    def test_diagram_and_claim_integrity(self):
        table = """| 药物 | 取代基 | 位点 |
|---|---|---|
| 甲药 | H | 5 |
| 乙药 | H | 5 |

**读表推理（推导）**：甲药与乙药相比在 5 位少了一个羟基，影响抗菌活性。"""
        self.assertEqual(scope.prepare(point(1, "结构式表", table)), (None, "visual"))
        text = "大环内酯类阻止核糖体沿 mRNA 移位"
        item, _ = scope.prepare(point(2, "作用机制示意图", table + "\n\n" + text))
        self.assertEqual(item["body"], text)
        self.assertTrue(item["evidence_only"])
        scope.check_item(item, text.replace("核糖体", "____") + "。", "核糖体")
        for prompt, answer in ((text.replace("mRNA", "____"), "mrna"),
                               ("甲药与乙药相比在 5 位少了一个____。", "羟基"),
                               ("药物主要作用的亚基编号是____。", "50"),
                               ("通过____与细菌核糖体结合。", "甲药")):
            with self.assertRaises(ValueError):
                scope.check_item(item, prompt, answer)
        source = [(0, 0, 150, 60, text + "。")]
        self.assertEqual(scope._prefer_original([text.replace("移位", "移苇")], source), [text])
        self.assertFalse(scope._prefer_original([text.replace("阻止", "不阻止")], source))
        with self.assertRaises(ValueError):
            scope.check_item(dict(item, review_mode="concept", evidence_only=False),
                             "发生这种反应主要与____有关，因此预防的关键在于控制输注速度。", "药物快速输注")
        mixed, _ = scope.prepare(point(3, "抗菌谱", "药物对衣原体有抑制作用。\n\n其他推测信息（拓展解释）。"))
        self.assertNotIn("推测", mixed["body"])

    def test_protected_values_and_groups(self):
        group = [(0, 0, 100, 90, "1. 常用四环素类抗生素\n-多西环素\n-米诺环素\n-替加环素")]
        body = "常用四环素类抗生素：多西环素、米诺环素、替加环素。作用机制、药物分类、临床应用、各种常见不良反应。" * 4
        member, _ = scope.prepare(point(1, "复习导航", body), group)
        self.assertEqual(member["required_term"], "四环素类抗生素")
        scope.check_item(member, member["body"].replace(member["required_term"], "____"), member["required_term"])
        with self.assertRaises(ValueError):
            scope.check_item(member, member["body"].replace("多西环素", "____"), "多西环素")
        title = "某药的安全性"
        rows = [(0, 0, 30, 5, title), (2, 10, 15, 17, "某种反应"),
                (20, 8, 70, 27, "• 如果1g药物输注时间不短于60 min，\n• 一般不会发生这种反应")]
        body = "| 某种反应 | 纯度提高后，如果 $1\\,\\mathrm{g}$ 输注时间不短于 $60\\,\\mathrm{min}$，一般不会发生 |"
        item, _ = scope.prepare(point(2, title, body), rows)
        self.assertEqual(item["required_term"], "60")
        scope.check_item(item, item["body"].replace("60", "____"), "60")
        self.assertFalse(scope._threshold_claim(rows, title, body.replace("60", "90")))
        self.assertFalse(scope._threshold_claim(rows, title, body.replace("1\\,", "2\\,")))
        self.assertFalse(scope._threshold_claim(rows, title, body.replace("不短于", "不超过")))
        self.assertFalse(scope._threshold_claim(rows + [(0, 10, 16, 19, "另一反应")], title, body))
        with self.assertRaises(ValueError):
            scope.check_item(item, item["body"].replace("1g", "____g"), "1")

    def test_source_file_validation(self):
        import pymupdf
        with tempfile.TemporaryDirectory(dir=_work.name) as folder, patch.object(config, "RAW_DIR", Path(folder)):
            target = Path(folder) / "single.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page()
                page.insert_text((30, 30), "Original slide")
                doc.save(target)
            stamp = scope._pdf_version(target)
            p = dict(point(1, "结构图", "图中药物抑制细胞壁合成。"), source_file=target.name, source_version=stamp)
            pages = scope._reference_pages(course([p]))
            self.assertIn("Original slide", pages[p["point_id"]][0][4])
            for change in [dict(source_version="different"), dict(source_file="../single.pdf"),
                           dict(source_file=str(target)), dict(slide_end=2), dict(slide_start=3, slide_end=3)]:
                self.assertFalse(scope._reference_pages(course([dict(p, **change)])))
            target.unlink()
            self.assertFalse(scope._reference_pages(course([p])))

    def test_named_subject_and_direction(self):
        kind = {"review_mode":"concept", "question_focus":"classification"}
        with self.assertRaisesRegex(ValueError, "多个类别"):
            scope.check_item(kind, "某类材料有较好的耐磨性，并常用于户外环境，它属于____。", "复合材料")
        scope.check_item(kind, "按材料性质分类，橡胶属于____。", "弹性体")
        flow = {"review_mode":"concept", "body":"溶液受热→蒸发速率↑→剩余液体减少。"}
        with self.assertRaisesRegex(ValueError, "变化方向"):
            scope.check_item(flow, "溶液受热→____→剩余液体减少。", "蒸发速率")
        scope.check_item(flow, "溶液受热→____升高→剩余液体减少。", "蒸发速率")
        scope.check_item(flow, "溶液受热→____→剩余液体减少。", "蒸发速率增大")
        flow.update(body="甲→中间过程→乙")
        scope.check_item(flow, "按工序排列，甲→____→乙。", "中间过程")

    def test_symptom_and_clinical_scope(self):
        item = dict(point(1), review_mode="concept")
        for stem, answer in [
            ("甲引起的干咳与代谢特点有关，而乙通常不会引起____。", "咳嗽"),
            ("某药较常见的症状为____，表现为无痰的咳嗽。", "干咳"),
        ]:
            with self.subTest(stem=stem), self.assertRaisesRegex(ValueError, "同义表述"):
                scope.check_item(item, stem, answer)
        for stem, answer in [
            ("由该药的代谢效应推断，____患者禁用。", "甲类疾病"),
            ("药物具有____性质，故无停药反跳现象。", "部分激动"),
            ("该药作用于另一种____，因此不引起咳嗽。", "受体"),
            ("这种药物可能造成____，故须同时配合另一种处理。", "异常反应"),
            # A later attempt moved the instruction before its reason or replaced
            # the verb with a noun. These still claim an unqualified clinical rule.
            ("对心脏骤停使用某药时，必须配合某项处置，因为该药容易引起____。", "心律异常"),
            ("甲病人群被列为某药的禁忌人群，其依据是____受体的敏感性改变。", "甲型"),
        ]:
            with self.subTest(stem=stem), self.assertRaisesRegex(ValueError, "临床|处置|禁忌"):
                scope.check_item(item, stem, answer)
        for stem, answer in [
            ("甲药导致的干咳可能与____在局部蓄积有关。", "某种递质"),
            ("这类患者的代谢特点是某种受体的____升高。", "敏感性"),
            ("这一用药禁忌依据的生理变化是____。", "耗氧量增加"),
            ("要得到完整的实验记录，必须配合____进行时间测量。", "计时器"),
        ]:
            with self.subTest(stem=stem):
                scope.check_item(item, stem, answer)

    def test_directives_are_filtered_without_losing_independent_mechanisms(self):
        core = "该反应的强弱取决于受体数量及其敏感性。"
        guide = "甲类疾病患者被列为**禁忌人群**。"
        step = "急救措施应当同时配合心脏处理。"
        raw = point(1, "作用原理", "\n".join((guide, core, step)))
        cleaned, reason = scope.prepare(raw)
        self.assertEqual((cleaned["body"], reason), (core, ""))
        self.assertIn(guide, raw["body"])
        only_steps = point(2, "旧版处理流程", guide + "\n" + step)
        self.assertIsNone(scope.prepare(only_steps)[0])
        independent = point(3, "反应条件", "制图时必须配合坐标刻度核对测量单位。")
        self.assertEqual(scope.prepare(independent)[0]["body"], independent["body"])

    def test_sheet_relationship_and_distinct_targets(self):
        anchor = scope.question_frame("阻断酶 AA 可使____降解减慢。", "甲物质")
        duplicate = scope.question_frame("已知酶 AA 参与细胞内反应，抑制该酶会降低____降解速率。", "甲物质")
        with self.assertRaisesRegex(ValueError, "同一对象和关系"):
            scope.check_against_sheet(duplicate, [anchor])
        for stem, answer in [
            ("酶 BB 参与的反应会促进____降解。", "甲物质"),
            ("在酶 AA 参与的反应中先发生____合成。", "甲物质"),
            ("酶 AA 单独参与的另一反应涉及____降解。", "乙物质"),
            ("酶 AA 的活性变化影响甲物质和____的比例。", "乙物质"),
        ]:
            with self.subTest(stem=stem):
                scope.check_against_sheet(scope.question_frame(stem, answer), [anchor])
        # Roman labels, units or repeated direction words alone are not a subject.
        for first, second, answer in [
            ("方案 II 中，____氧化得到甲。", "步骤 II 中，____氧化得到乙。", "中间物"),
            ("液体蒸发后体系的温度____。", "阻力增大时通过的流量____。", "降低"),
            ("甲液的密度测量值是____。", "乙液的密度测量值是____。", "1.1"),
        ]:
            with self.subTest(first=first):
                a, b = [scope.question_frame(t, answer) for t in (first, second)]
                scope.check_against_sheet(b, [a])

    def test_sheet_verbatim_clue_both_directions(self):
        hidden = scope.question_frame(r"在受体 $\beta_2$ 调节下，____作为末端传递信号。", "特定介质")
        visible = scope.question_frame("特定介质作为末端传递信号时，靶细胞的响应取决于____。", "受体密度")
        for current, other in ((hidden, visible), (visible, hidden)):
            with self.assertRaisesRegex(ValueError, "抄出答案"):
                scope.check_against_sheet(current, [other])
        # The topic and a shared term do not by themselves reveal the tested relation.
        scope.check_against_sheet(
            scope.question_frame("特定介质释放后，其生理作用取决于____。", "受体类型"), [hidden])
        tex = scope.question_frame(r"该通路的直接对象是____，其 $\beta_2$ 受体负责信号转换。", "平滑肌细胞")
        plain = scope.question_frame("平滑肌细胞其β₂受体负责信号转换时需要的介质是____。", "配体")
        with self.assertRaisesRegex(ValueError, "抄出答案"):
            scope.check_against_sheet(plain, [tex])

    def test_review_stage_catches_prior_batch_and_allows_local_rewrite(self):
        c = course([point(i) for i in range(1, 6)])
        with closing(sqlite3.connect(":memory:")) as conn, patch.object(st, "_courses", return_value={c["id"]: c}), \
                patch.object(harness, "_READ_BATCH_SIZE", 2):
            conn.row_factory = sqlite3.Row
            job = st.begin_generation(conn, "course", limit=0)
            task = harness.ReviewTask("generating", job, Path(":memory:"))
            rows = [dict(point_id=p["point_id"], prompt=stem, answer=answer)
                    for p, (stem, answer) in zip(job["points"], [
                        ("阻断酶 AA 可使____降解减慢。", "甲物质"),
                        ("选择材料时，应选____作为成品包装材料。", "高密度薄膜"),
                        ("酶 AA 活性下降时，细胞中的____降解速率降低。", "甲物质"),
                        ("高密度薄膜作为成品包装材料时，增强的性能是____。", "防水性"),
                        ("热量传递时，两个物体之间须存在____。", "温度差"),
                    ])]
            first = task.invoke("review_read_batch", {"offset": 0}, conn)
            self.assertEqual(first["next_offset"], 2)
            self.assertEqual(task.invoke("review_stage", {"items": rows[:2]}, conn)["accepted"], 2)
            second = task.invoke("review_read_batch", {"offset": first["next_offset"]}, conn)
            task.invoke("review_read_batch", {"offset": second["next_offset"]}, conn)
            # Keep grading notes out of the deduplication key. A restated rubric
            # must not hide the same answer and relationship in a later batch.
            annotated = dict(rows[2], answer="甲物质；答“物质甲”也可")
            failed = task.invoke("review_stage", {"items": [annotated, *rows[3:]]}, conn)
            self.assertEqual((failed["accepted"], failed["covered"], failed["remaining"]), (1, 3, 2))
            reasons = {row["point_id"]: row["reason"] for row in failed["rejected"]}
            self.assertIn("同一对象和关系", reasons[rows[2]["point_id"]])
            self.assertIn("抄出答案", reasons[rows[3]["point_id"]])
            # An already accepted entry cannot be replaced, and the rejected
            # drafts must not become evidence against the corrected version.
            fixed = dict(rows[2], prompt="酶 AA 的另一条通路中，____合成速率改变。")
            stale = dict(rows[0], prompt="改写已通过的题目会造成____。")
            resubmitted = task.invoke("review_stage", {"items": [stale, fixed, rows[3]]}, conn)
            self.assertEqual((resubmitted["accepted"], resubmitted["remaining"], resubmitted["skipped"]), (1, 0, 1))
            self.assertEqual(task.invoke("review_finish", {}, conn)["ready_to_save"], 4)
            self.assertEqual(task.result, [rows[0], rows[1], fixed, rows[4]])
            task.commit(conn)
            saved = st.state(conn, "course")["attempt"]
            self.assertEqual((saved["scope"]["selected"], saved["scope"]["quality_skipped"]), (4, 1))
            # New attempts have no memory of another attempt's questions.
            fresh = harness.ReviewTask("generating", job, Path(":memory:"))
            read_all(fresh)
            self.assertEqual(fresh.invoke("review_stage", {"items": rows[2:4]}, conn)["accepted"], 2)

    def test_answer_level_and_original(self):
        from core import mobile_content
        c = course([point(1)])
        with closing(sqlite3.connect(":memory:")) as conn, patch.object(st,"_courses",return_value={c["id"]:c}):
            conn.row_factory=sqlite3.Row
            job=st.begin_generation(conn,"course",limit=0)
            gen=harness.ReviewTask("generating",job,Path(":memory:"))
            read_all(gen)
            raw=dict(question(job["points"][0]),answer_kind="作用机制")
            schema=gen.tools()[2]["inputSchema"]["properties"]["items"]["items"]
            self.assertNotIn("answer_kind",schema["required"])
            self.assertIn("作用机制",schema["properties"]["answer_kind"]["enum"])
            self.assertEqual(gen.invoke("review_stage",{"items":[raw]},conn)["accepted"],1)
            gen.invoke("review_finish",{},conn)
            gen.commit(conn)
            public=st.state(conn,"course")["attempt"]["questions"][0]
            self.assertNotIn("answer",public)
            self.assertNotIn("机制 B",public["prompt"])
            self.assertEqual(public["prompt"],"【填作用机制】 "+raw["prompt"])
            grading=st.begin_grading(conn,"course",job["id"],{"q1":"其他"})
            self.assertEqual(grading["questions"][0]["prompt"],raw["prompt"])
            grade=harness.ReviewTask("grading",grading,Path(":memory:"))
            self.assertEqual(grade.rows[0]["answer_kind"],"作用机制")
            st.complete_grading(conn,job["id"],[dict(question_id="q1",correct=False,note="请区分两个机制。")])
            old=st.completed_attempt(conn,"course",job["id"])["questions"][0]
            self.assertEqual(old,public)
            self.assertEqual(st.mistakes(conn)["courses"][0]["questions"][0]["prompt"],public["prompt"])
            self.assertEqual(next(mobile_content._private(conn,{},{}))["title"],public["prompt"])
        raw=dict(point_id="id1",prompt="甲作用于____，乙作用于受体。",answer="酶",answer_kind="靶点类型")
        page=dict(point(1),review_mode="concept",evidence_only=True,body="甲作用于酶，乙作用于受体。")
        page["claim_hashes"]=[scope._claim_hash(page["body"])]
        self.assertEqual(st.check_generation([page],[raw])[0]["prompt"],raw["prompt"])
        self.assertEqual(scope.display_prompt({"prompt":"历史试题"}),"历史试题")
        for bad in ("答案是酶", "请看原图", "【提示】", None):
            with self.assertRaisesRegex(ValueError,"answer_kind"):
                st.check_generation([page],[dict(raw,answer_kind=bad)])
        with self.assertRaisesRegex(ValueError,"答案原词"):
            st.check_generation([page],[dict(raw,answer="类型")])
        with self.assertRaisesRegex(ValueError,"反应的大小"):
            scope.check_item(page,"这不意味着不同器官上反应的____相同。","幅度")

    def test_retry_and_rubric(self):
        c = course([point(1), point(2)])
        with closing(sqlite3.connect(":memory:")) as conn, patch.object(st, "_courses", return_value={c["id"]: c}):
            conn.row_factory = sqlite3.Row
            job = st.begin_generation(conn, "course", limit=0)
            task = harness.ReviewTask("generating", job, Path(":memory:"))
            read_all(task)
            valid, duplicate = [question(p) for p in job["points"]]
            valid["answer"] += "；答“相同机制”也可"
            duplicate["prompt"] = valid["prompt"]
            before = task.invoke("review_stage", {"items": [valid, duplicate]}, conn)
            self.assertEqual((before["accepted"], before["remaining"], before["skipped"]), (1, 1, 0))
            after = task.invoke("review_stage", {"items": [duplicate]}, conn)
            self.assertEqual((after["covered"], after["remaining"], after["skipped"]), (1, 0, 1))
            self.assertEqual(task.invoke("review_finish", {}, conn)["ready_to_save"], 1)
            task.commit(conn)
            ready = st.state(conn, "course")["attempt"]
            self.assertEqual((ready["scope"]["selected"], ready["scope"]["quality_skipped"]), (1, 1))
            grading = st.begin_grading(conn, "course", job["id"], {"q1":"机制 B"})
            self.assertEqual(grading["questions"][0]["rubric"], "答“相同机制”也可")
            st.complete_grading(conn, job["id"], [])
            saved = st.completed_attempt(conn, "course", job["id"])
            self.assertEqual((saved["marks"][0]["answer"], saved["score"]), ("机制 B", 100))
            self.assertEqual(len(json.loads(st._find_attempt(conn, job["id"])["points"])), 1)
            self.assertEqual(st._answer_parts("甲；乙"), ("甲；乙", ""))
            self.assertEqual(st._answer_parts("70S。判定标准：核糖体"), ("70S", "判定标准：核糖体"))
            self.assertEqual(st._answer_parts("5.67 mg"), ("5.67 mg", ""))

    def test_recording_opt_in_and_source_change(self):
        import pymupdf
        from core import class_signals
        with tempfile.TemporaryDirectory(dir=_work.name) as target, \
                patch.object(config, "RAW_DIR", Path(target)/"raw"), patch.object(config, "LOG_DIR", Path(target)/"logs"):
            deck = config.RAW_DIR/"课件"/"a.pdf"
            deck.parent.mkdir(parents=True)
            with pymupdf.open() as pdf:
                for i in range(42):
                    pdf.new_page().insert_text((20, 20), f"Page {i+1}")
                pdf.save(deck)
            c = course([point(i) for i in range(1, 42)] + [point(42, "纯目录", "当前课程所有章节标题")])
            original, _ = scope.select(c, [], {}, limit=8)
            baseline = {p["point_id"] for p in original}
            chosen = next(p for p in reversed(list(c["points"].values())) if p["point_id"] not in baseline|{"id42"})
            file = "课件/a.pdf"
            rows = [dict(file=file, page=page, start=k * 100, end=k * 100 + 95, speech=90,
                         confidence=0.97, emphasis=1) for k, page in enumerate((42, chosen["slide_start"]))]
            ident = class_signals.register(class_signals.version(file), "a"*64,
                                           dict(policy=class_signals._POLICY, duration=200, rows=rows), 180)
            self.assertEqual(scope.select(c, [], {}, limit=8)[0], original)
            class_signals.change(ident, "enable")
            ranked, result = scope.select(c, [], {}, limit=8)
            self.assertTrue(result["classroom"])
            self.assertIn(chosen["point_id"], {x["point_id"] for x in ranked})
            self.assertNotIn("id42", {x["point_id"] for x in ranked})
            deck.write_bytes(b"replacement in disposable test")
            self.assertEqual(scope.select(c, [], {}, limit=8)[0], original)

    def test_inline_examples_and_complete_mechanisms(self):
        origin = point(1, "调节机理", "心输出量和外周血管阻力决定血压。若两者各降 $10\\%$，血压下降 $19\\%$。")
        item = scope.prepare(origin)[0]
        self.assertIn("心输出量", item["body"])
        self.assertNotIn("19", item["body"])
        with self.assertRaises(ValueError):
            scope.check_item(item, "心输出量与外周血管阻力各下降 $10\\%$，则血压约下降____。", "19%")
        problem, _ = scope.prepare(point(2, "分类总览", "数种药物都能舒张阻力血管。"))
        with self.assertRaises(ValueError):
            scope.check_item(problem, "直接舒张阻力血管的一类药物是____。", "钙通道阻滞药")
        scope.check_item(problem, "钙通道阻滞药直接舒张阻力血管，主要降低____。", "外周阻力")
        marked, _ = scope.prepare(point(3, "不良反应", "症状：头晕。\n原因：其发生主要与药物快速输注有关。"))
        with self.assertRaises(ValueError):
            scope.check_item(marked, "潮红主要位于人体____。", "上半部")
        scope.check_item(marked, "这种不良反应主要与____有关。", "药物快速输注")
        relation = "人类不能合成而必须从食物中获取叶酸，因此磺胺类药物不会影响人体细胞的叶酸代谢"
        causal, _ = scope.prepare(point(4, "药理图解", relation))
        self.assertEqual(causal["required_term"], "不能合成")
        with self.assertRaises(ValueError):
            scope.check_item(causal, relation.replace("人体细胞","____"), "人体细胞")
        scope.check_item(causal, relation.replace("不能合成","____"), "不能合成")
        indexed = "本页图中有两种反应。\n缓激肽升高的：(2) 抑制缓激肽降解，升高缓激肽，促进 NO 合成；(3) 减少去甲肾上腺素释放，降低中枢交感活性。"
        mechanism, _ = scope.prepare(point(5, "ACEI 作用机制", indexed))
        self.assertEqual(mechanism["question_focus"], "mechanism")
        self.assertNotIn("(2)", mechanism["body"])
        with self.assertRaises(ValueError):
            scope.check_item(mechanism, "缓激肽升高的：(2) 抑制缓激肽降解，促进____合成。", "NO")
        formula, _ = scope.prepare(point(6, "酶动力学方程", "当底物浓度较低时近似一级动力学，高浓度时趋于零级动力学。\n$$v=V_mC/(K_m+C)$$\n|符号|含义|\n|---|---|"))
        self.assertIn("$$v=",formula["body"])
        self.assertNotIn("符号", formula["body"])

    def test_fill_back_and_visible_level(self):
        pt = dict(review_mode="concept", point_id="first", title="同层级辨析")
        def validate(prompt, answer, **more):
            return st.check_generation([pt],[dict(point_id="first",prompt=prompt,answer=answer,**more)])[0]
        for bad, answer in [
                ("血管以____受体占优势。", "β₂受体"),
                ("配体作用于离子通道____。","通道蛋白"),
                ("因此这些作用不能一概归为____效应。", "单一"),
                ("甲、____、丙中，缺少的一种是（写出该物质名称）。", "乙")]:
            with self.subTest(prompt=bad), self.assertRaises(ValueError):
                validate(bad, answer)
        validate("血管以____受体占优势。","β₂",answer_kind="受体亚型")
        validate("通道转为____状态。", "开放")
        validate("该酶不能合成____。","目标产物")
        validate("从甲和乙中选择，此物质不能归为____。","甲")
        self.assertEqual(validate("甲药作用于____，乙药作用于受体。", "酶")["answer_kind"],"靶点类型")
        self.assertEqual(validate("这里比较与____联用时的作用。","某类药物")["answer_kind"], "药物类别")
        self.assertNotIn("answer_kind",validate("症状出现与____合用有关。", "乙药"))
        self.assertEqual(validate("这里比较与____联用时的作用。","某类药物",answer_kind="亚类")["answer_kind"],"亚类")

    def test_scope_for_rewrite(self):
        pt = dict(review_mode="concept")
        for q, a in [("受体在____，信号经过该处。","下游"),("该类药物____阻断特定受体。","选择性"),
                     ("心输出量与肾素高的____降压反应较好。","青年患者"),
                     ("对血糖的影响与肝糖原及____分泌的变化有关。","胰岛激素")]:
            with self.assertRaises(ValueError):
                scope.check_item(pt,q,a)
        scope.check_item(pt,"与上一个环节的激酶 A 相比，酶 B 位于其____。","下游")
        scope.check_item(pt,"固定温度下，电流与电压成____。","正比")
        scope.check_item(pt,"一组激素的共同名称包括____激素。","胰岛")

    def test_harness_and_history(self):
        c = course([point(i) for i in range(1, 30)] + [point(30, "目录", "课程目录顺序标题")])
        with closing(sqlite3.connect(":memory:")) as conn, patch.object(st, "_courses", return_value={c["id"]: c}), \
                patch.object(scope, "_signals", return_value={}):
            conn.row_factory = sqlite3.Row
            # A v1.1.3 table without review_scope or policy metadata must still load.
            conn.execute(st._TABLE.replace("    review_scope TEXT NOT NULL DEFAULT '{}',\n", ""))
            conn.execute("""INSERT INTO review_selftest_attempts (id,course_id,status,points,
                          created_at,completed_at,score) VALUES('old','course','done','[]',1,2,100)""")
            self.assertEqual(st.completed_attempt(conn, "course", "old")["scope"], {})
            job = st.begin_generation(conn, "course", limit=8)
            with self.assertRaisesRegex(ValueError, "未完成"):
                st.begin_generation(conn, "course", limit=8)
            self.assertEqual(job["scope"]["eligible"], 29)
            self.assertEqual(len(job["points"]), 8)
            self.assertEqual(st.state(conn, "course")["scope"]["selected"], 8)
            task = harness.ReviewTask("generating", job, Path(":memory:"))
            self.assertIn("只出 8 题", task.user_prompt())
            self.assertIn("review_mode", task.prompt())
            self.assertEqual(task.invoke("review_status", {}, conn)["total"], 8)
            with self.assertRaisesRegex(ValueError, "未读"):
                task.invoke("review_finish", {}, conn)
            read_all(task)
            qs = [question(p) for p in job["points"]]
            wrong = dict(qs[-1], prompt="如图所示，横轴表示 ____。")
            stats = task.invoke("review_stage", {"items": qs[:-1] + [wrong]}, conn)
            self.assertEqual((stats["accepted"], stats["remaining"]), (7, 1))
            self.assertEqual(stats["rejected"][0]["point_id"], wrong["point_id"])
            with self.assertRaisesRegex(ValueError, "未覆盖"):
                task.invoke("review_finish", {}, conn)
            task.invoke("review_stage", {"items": [qs[-1]]}, conn)
            self.assertEqual(task.invoke("review_finish", {}, conn)["ready_to_save"], 8)
            task.commit(conn)
            frozen = st.state(conn, "course")
            test = frozen["attempt"]
            self.assertEqual(test["status"], "ready")
            self.assertTrue(all("answer" not in q for q in test["questions"]))
            answers = {q["id"]: "机制 B" for q in test["questions"]}
            first = test["questions"][0]
            answers[first["id"]] = "机制 C"
            st.begin_grading(conn, "course", test["id"], answers)
            st.complete_grading(conn, test["id"], [
                {"question_id": first["id"], "correct": False, "note": "本次混淆了两种不同的机制。"}])
            result = st.completed_attempt(conn, "course", test["id"])
            self.assertEqual((result["score"], result["scope"]["selected"]), (88, 8))
            self.assertEqual(result["weak_points"][0]["point_id"], first["point_id"])
            mistake = st.mistakes(conn)["courses"][0]["questions"][0]
            self.assertEqual(mistake["point"]["point_id"], first["point_id"])
            self.assertEqual(mistake["point"]["document_id"], 2)
            self.assertEqual(mistake["point"]["chapter"], "1:2")
            with self.assertRaises(ValueError):
                st.change_scoring(conn,"elsewhere",test["id"],first["id"],True)
            with self.assertRaises(ValueError):
                st.change_scoring(conn,"course",test["id"],"missing",True)
            with self.assertRaises(ValueError):
                st.change_scoring(conn,"course",test["id"],first["id"],"false")
            removed=st.change_scoring(conn,"course",test["id"],first["id"],True)
            self.assertEqual((removed["score"],removed["weak_points"]),(100,[]))
            self.assertFalse(st.mistakes(conn)["courses"])
            for q in test["questions"]:
                removed=st.change_scoring(conn,"course",test["id"],q["id"],True)
            self.assertIsNone(removed["score"])
            self.assertEqual(removed["answers"],result["answers"])
            self.assertEqual(removed["questions"],result["questions"])
            self.assertEqual(removed["completed_at"],result["completed_at"])
            for q in test["questions"]:
                restored=st.change_scoring(conn,"course",test["id"],q["id"],False)
            self.assertEqual(restored,result)
            self.assertEqual(len(st.mistakes(conn)["courses"][0]["questions"]),1)
            job2 = st.begin_generation(conn, "course")
            self.assertEqual(job2["weak_points"][0]["point_id"], first["point_id"])
            self.assertEqual(len(job2["points"]), 12)
            self.assertIn("old", st.clear_attempts(conn, "course"))
            self.assertFalse(st.state(conn, "course")["history"])

    def test_real_starter(self):
        subjects.restore()
        config.ensure_dirs()
        self.assertTrue(starter.install_example())
        with closing(db.connect()) as conn:
            db.init_db(conn)
            demo = starter.find_example(conn)
            identifier = demo["course"]
            c = st._course(conn, identifier)
            self.assertTrue(all("slide_start" in p for p in c["points"].values()))
            job = st.begin_generation(conn, identifier)
            self.assertEqual(job["scope"]["selected"], 3)
            self.assertEqual(len(st.clear_attempts(conn, identifier)), 1)
            self.assertTrue(starter.find_example(conn))
            from core import review_practice
            page = review_practice.view(conn, identifier, 0)
            index = page["practice_index"]
            self.assertEqual(len(index), 12)
            self.assertEqual(page["practice_scope"], {"chapters": [page["items"][0]["chapter_name"]], "source_only": 0})
            self.assertEqual(page["practice_scope"], review_practice.view(conn, identifier, 0, "blank")["practice_scope"])
            with patch.object(review_practice, "_course_scope", return_value=(set(), {page["items"][0]["doc_id"]})):
                direct = review_practice.view(conn, identifier, 0)
                self.assertEqual(direct["practice_scope"], {"chapters": [], "source_only": direct["filtered_count"]})
                self.assertGreater(direct["filtered_count"], 0)
            self.assertEqual([slot for _,slot in index], list(range(12)))
            filtered = review_practice.view(conn, identifier, 0, "blank")["practice_index"]
            self.assertEqual([k for k,_ in index], [k for k,_ in filtered])
            self.assertEqual([i for _,i in filtered if i>=0], [0,1])
            tag = page["exam_distribution"]["labels"][0]["tag"]
            tags = review_practice.view(conn, identifier, 0, tag=tag)["practice_index"]
            self.assertEqual([k for k,_ in index], [k for k,_ in tags])
            qid = page["items"][0]["id"]
            conn.execute("UPDATE question_bank_items SET payload=json_set(payload,'$.prompt','新的题干') WHERE id=?", (qid,))
            updated = review_practice.view(conn, identifier, 0)["practice_index"]
            self.assertNotEqual(index[0], updated[0])
            self.assertEqual(index[1:], updated[1:])
            conn.execute("DELETE FROM question_bank_items WHERE id=?", (qid,))
            removed = review_practice.view(conn, identifier, 0)["practice_index"]
            self.assertEqual([k for k,_ in index[1:]], [k for k,_ in removed])
            conn.rollback()


try:
    unittest.main(verbosity=2)
finally:
    _work.cleanup()
