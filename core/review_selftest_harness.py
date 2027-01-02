"""Scope a native Harness turn to a single courseware self-test attempt."""

from pathlib import Path
from threading import RLock

from core import prompt_settings, review_selftest, review_scope


_SKILL_FILE = (Path(__file__).resolve().parents[1] / "tools" / "study_console"
               / "review_selftest_skill" / "SKILL.md")
_POINT_PART_SIZE = 8_000
_READ_BATCH_SIZE = 5
_SUBMIT_BATCH_SIZE = 24
_ACTIVE_PHASES = {"generating", "grading"}
_STALE_MESSAGE = "操作台任务已中断，可以重试。"
_QUESTION_FIELDS = {"point_id": {"type": "string"}, "prompt": {"type": "string"},
                    "answer": {"type": "string"},
                    "answer_kind":{"type":"string","enum":list(review_scope.ANSWER_KINDS),
                                   "description":"学生可见的作答层级。仅在题干未明确且有助消歧时填写。"}}
_MARK_FIELDS = {"question_id": {"type": "string"}, "correct": {"type": "boolean"},
                "note": {"type": "string"}}
_SYSTEM_PREFIX = "你是看板操作台的课程复习助手。先调用原生 skill 工具加载 course-review-selftest。"
_SYSTEM_SUFFIX = "只用本会话的 review 工具。\n\n{guidance}"
_GENERATE_PROMPT = _SYSTEM_PREFIX + "为本次课件自测生成填空题。" + _SYSTEM_SUFFIX
_GRADE_PROMPT = _SYSTEM_PREFIX + "批改本次课件自测的已提交答卷。" + _SYSTEM_SUFFIX
_GENERATE_USER = "请为《{title}》生成本轮核心知识点填空自测，只覆盖 review_status 指定的入选点，每点一题。"
_GRADE_USER = "请批改我提交的《{title}》自测填空题，并指出本次不够熟悉的知识点。"


def _review_guidance():
    return _SKILL_FILE.read_text(encoding="utf-8").split("---", 2)[2].strip()


def _tool(name, description, properties=None, required=()):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties or {},
                            "required": list(required), "additionalProperties": False}}


class ReviewTask:
    """The private data and staged results for a single Console.start(coach=…) turn."""

    purpose = "review_selftest"

    def __init__(self, phase, job, db_path):
        self.phase = phase
        self.attempt_id = job["id"]
        self.course = job["course"]
        self.title = self.course["title"]
        self.db_path = Path(db_path)
        self.points = job.get("points", [])
        self.questions = job.get("questions", [])
        self.answers = job.get("answers", {})
        self.weak_points = job.get("weak_points", [])
        self.scope = job.get("scope") or {}
        self.point_map = {point["point_id"]: point for point in self.points}
        self.lock = RLock()
        self.finished = False
        self.result = []
        self.opened = set()
        self.staged = {}
        self.question_frames = []
        self.rejected_once = set()
        self.skipped = set()
        self.generating = phase == "generating"
        self.key_field = "point_id" if self.generating else "question_id"
        self.fields = _QUESTION_FIELDS if self.generating else _MARK_FIELDS
        self.required = [k for k in self.fields if k != "answer_kind"]
        self._guidance = _review_guidance()
        if self.generating:
            self.entities = {point["point_id"]: point["title"] for point in self.points}
            self.rows = list(self._point_rows())
        else:
            self.entities = {item["id"]: item["point_id"] for item in self.questions}
            self.rows = [{**item, "user_answer": self.answers.get(item["id"], "")}
                         for item in self.questions]

    def _point_rows(self):
        priority = {point["point_id"]: i for i, point in enumerate(self.weak_points)}
        for point in sorted(self.points, key=lambda item: priority.get(item["point_id"], len(priority))):
            body = point["body"]
            parts = [body[i:i + _POINT_PART_SIZE] for i in range(0, len(body), _POINT_PART_SIZE)] or [""]
            for index, part in enumerate(parts, 1):
                readable = {k: point[k] for k in ("point_id", "title", "chapter", "document_id", "review_mode",
                                                 "evidence_only", "required_term", "question_focus", "cause_term",
                                                 "slide_start", "slide_end") if k in point}
                yield {**readable, "body": part, "part": index, "parts": len(parts)}

    def prompt(self):
        prompt_id, default = (("review_generate", _GENERATE_PROMPT) if self.generating
                              else ("review_grade", _GRADE_PROMPT))
        return prompt_settings.render(prompt_id, default, guidance=self._guidance)

    def user_prompt(self):
        if self.generating:
            user = prompt_settings.render("review_generate_user", _GENERATE_USER, title=self.title)
            if self.scope:
                user += (f"\n本轮选自 {self.scope['total']} 个精讲条目，实际只出 {len(self.points)} 题。"
                         "覆盖范围以工具返回的 point_id 为准，不补出其他页。")
            return user
        return prompt_settings.render("review_grade_user", _GRADE_USER, title=self.title)

    def tools(self):
        return [
            _tool("review_status", "查看本次课件、任务阶段、薄弱点和待提交条目"),
            _tool("review_read_batch", "读取分段讲义或已提交的答卷，按 next_offset 继续",
                  {"offset": {"type": "integer", "minimum": 0}}),
            _tool("review_stage", "提交一批考题或批改结果",
                  {"items": {"type": "array", "minItems": 1, "maxItems": _SUBMIT_BATCH_SIZE,
                             "items": {"type": "object", "properties": self.fields,
                                       "required": self.required, "additionalProperties": False}}},
                  ("items",)),
            _tool("review_finish", "核对完整覆盖和数据格式，确认本次成果可保存"),
        ]

    def _status(self):
        missing = [(key, title) for key, title in self.entities.items()
                   if key not in self.staged and key not in self.skipped]
        return {"phase": self.phase, "course": self.title, "total": len(self.entities),
                "rows_read": len(self.opened), "source_rows": len(self.rows),
                "remaining": len(missing), "skipped": len(self.skipped),
                "next_items": [{self.key_field: key, "knowledge_point": title} for key, title in missing[:24]],
                **({"weak_points": self.weak_points, "scope": self.scope} if self.generating else {})}

    def _read_batch(self, offset):
        if type(offset) is not int or not 0 <= offset < len(self.rows):
            raise ValueError("请使用 review_read_batch 返回的下一段偏移。")
        # Avoid returning several long lecture excerpts in one MCP frame.
        stop, chars = offset, 0
        for item in self.rows[offset:offset + _READ_BATCH_SIZE]:
            size = len(item.get("body", "")) + len(item.get("prompt", "")) + len(item.get("answer", ""))
            if stop > offset and chars + size > 16_000:
                break
            chars += size
            stop += 1
        self.opened.update(range(offset, stop))
        return {"items": self.rows[offset:stop], "next_offset": stop if stop < len(self.rows) else None}

    def _stage(self, items):
        if not isinstance(items, list) or not 1 <= len(items) <= _SUBMIT_BATCH_SIZE:
            raise ValueError(f"每批提交 1–{_SUBMIT_BATCH_SIZE} 条。")
        batch = {}
        for item in items:
            if not isinstance(item, dict) or not set(self.required) <= item.keys() <= self.fields.keys():
                raise ValueError("提交的字段与本阶段的工具要求不符。")
            key = item[self.key_field]
            if not isinstance(key, str) or key not in self.entities:
                raise ValueError("提交的知识点或题号不属于本次自测。")
            for field, value in item.items():
                schema = self.fields[field]
                if schema["type"] == "boolean":
                    if type(value) is not bool:
                        raise ValueError("correct 必须是布尔值。")
                elif not isinstance(value, str) or len(value) > 8_000:
                    raise ValueError("提交的文本字段无效或过长。")
            if not self.generating and key in batch:
                raise ValueError("一批批改结果中不能重复提交同一题号。")
            batch.setdefault(key, []).append(item)
        rejected = []
        if self.generating and self.scope:
            # Keep valid siblings and allow one rewrite. Repeatedly unsafe items cannot
            # hold an otherwise usable test open or replace an already accepted question.
            prompts = {group[0]["prompt"].strip() for group in self.staged.values()}
            for key, group in list(batch.items()):
                if key in self.skipped or key in self.staged:
                    del batch[key]
                    continue
                try:
                    question = review_selftest.check_generation([self.point_map[key]], group)[0]
                    prompt = question["prompt"]
                    if prompt in prompts:
                        raise ValueError("题干与已通过的题目相同，请换一个考查角度。")
                    frame = review_scope.question_frame(prompt, question["answer"])
                    review_scope.check_against_sheet(frame, self.question_frames)
                    self.question_frames.append(frame)
                    prompts.add(prompt)
                except ValueError as error:
                    if key in self.rejected_once:
                        self.skipped.add(key)
                    else:
                        self.rejected_once.add(key)
                        rejected.append({"point_id": key, "reason": str(error)})
                    del batch[key]
        self.staged.update(batch)
        return {"accepted": sum(len(group) for group in batch.values()), "covered": len(self.staged),
                "remaining": len(self.entities) - len(self.staged) - len(self.skipped),
                "skipped": len(self.skipped), "rejected": rejected}

    def invoke(self, name, args, _conn):
        if name == "review_status" and not args:
            return self._status()
        if name == "review_read_batch" and set(args) <= {"offset"}:
            return self._read_batch(args.get("offset", 0))
        if self.finished:
            raise ValueError("本次自测输出已通过核对。")
        if name == "review_stage" and set(args) == {"items"}:
            return self._stage(args["items"])
        if name == "review_finish" and not args:
            if len(self.opened) != len(self.rows):
                offset = next(i for i in range(len(self.rows)) if i not in self.opened)
                raise ValueError(f"还有资料未读，请从 offset={offset} 继续。")
            entries = [entry for key in self.entities for entry in self.staged.get(key, ())]
            if self.generating:
                usable = [point for point in self.points if point["point_id"] not in self.skipped]
                if not usable:
                    raise ValueError("本轮所有题目均未通过质量检查，请补充有明确依据的精讲后重试。")
                review_selftest.check_generation(usable, entries)
            else:
                review_selftest.check_grading(self.questions, self.answers, entries)
            self.result = entries
            self.finished = True
            return {"ready_to_save": len(entries)}
        raise ValueError("本次自测工具或参数无效。")

    def commit(self, conn):
        if self.generating:
            return review_selftest.complete_generation(conn, self.attempt_id, self.result, skipped=self.skipped)
        return review_selftest.complete_grading(conn, self.attempt_id, self.result)


def active_turn(console, subject, attempt=None):
    """The owning Console turn, or a truthy marker for an unrelated active turn."""
    with console.lock:
        if not console.active:
            return None
        thread, turn = console.active
        task = turn.get("coach")
        if (thread["subject"] == subject and attempt and isinstance(task, ReviewTask)
                and task.attempt_id == attempt["id"] and task.phase == attempt["status"]):
            return thread["id"]
        return True


def state(conn, console, subject, course):
    result = review_selftest.state(conn, course)
    attempt = result.get("attempt")
    if attempt and attempt["status"] in _ACTIVE_PHASES:
        turn = active_turn(console, subject, attempt)
        if not isinstance(turn, str):
            review_selftest.record_failure(conn, attempt["id"], attempt["status"], _STALE_MESSAGE)
            return review_selftest.state(conn, course)
        result["console_thread"] = turn
    return result
