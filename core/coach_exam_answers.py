"""Prepare and save missing reference answers before the chapter exam analysis."""

import re
import unicodedata

from . import config, db, relay, prompt_settings, question_bank, question_exam_tags as tags

VERSION = "coach-exam-answers-v2"
TAG_VERSION = "coach-exam-tags-v2"
TAG_BATCH = 15


# A stage is not a scratchpad. Only complete study material can replace the
# current chapter. Restrict the patterns to workflow language, not e.g. 受体占位.
_DRAFT = re.compile(
    r"^(?:此处|临时|仅供|以下为|先|第\d+节)?(?:占位(?:草稿|内容|文本|符|测试|已撤销|待补|用)|"
    r"测试占位|替换测试|临时草稿|待汇总|待撰写|待生成|暂未填写|稍后补充|"
    r"待补(?:全|充|写)|空白草稿|见(?:后续|下一条)(?:回复|消息)|placeholder|tbd|todo)"
    r"|^(?:占位|草稿|测试|test|draft)\d*$", re.I)


def verify_section(section):
    refs = section.get("refs") if isinstance(section, dict) else None
    if not isinstance(refs, list) or not refs or not all(isinstance(r,dict) and r for r in refs):
        raise ValueError("请先读取对应页，再提交有真实依据的完整考点。")
    def compact(v):
        if not isinstance(v,str):
            return ""
        return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC",v))
    title, body = compact(section.get("title")), compact(section.get("body"))
    if (not title or len(body)<8 or title == body or _DRAFT.search(title) or _DRAFT.search(body)):
        raise ValueError("仅接收可直接阅读的考点成稿。请用 coach_stage 提交考法、原题依据和辨析要点，"
                         "不要提交占位符、测试或待汇总的草稿。未通过的条目未写入。")


def verify_sections(sections):
    if not sections:
        raise ValueError("请先提交本章的考点成稿，现有聚焦不会被覆盖。")
    for section in sections:
        verify_section(section)


class Preparation:
    def __init__(self, chapter, *, integrated):
        self.chapter = chapter
        self.model = ((config.value_of("CONSOLE_SUBAGENT_MODEL") if integrated else "")
                      or config.value_of("CONSOLE_MODEL"))
        profile = relay.active("console")
        if profile:
            self.model = (profile.worker if integrated else "") or profile.model
        self.revision = prompt_settings.revision("coach_exam_answers", VERSION)
        self.tag_revision = prompt_settings.revision("coach_exam_tags", TAG_VERSION)
        self.offered = {}
        self.attempted = {}
        self.listed = {}
        self.untaggable = {}
        # Row aliases live only for this preparation. A re-sort or a new batch
        # must not give the same alias to a different question.
        self.tag_codes = {}
        self.tag_ids = {}

    def _state(self, conn):
        items = question_bank.exam_items(conn, self.chapter)
        cached = tags.reference_answers(conn, [item["id"] for item in items])
        pending, unavailable, references = [], {}, {}
        for item in items:
            ident = item["id"]
            if tags.has_source_answer(item):
                continue
            if reference := tags.visible_reference(cached.get(ident), item):
                references[ident] = reference
            elif reason := tags._invalid(item):
                unavailable[ident] = reason
            else:
                signature, reason = self.attempted.get(ident, (None, ""))
                if signature == tags._signature(item):
                    unavailable[ident] = reason
                else:
                    pending.append(item)
        return items, pending, unavailable, references

    def batch(self, conn):
        items, pending, unavailable, references = self._state(conn)
        batch = pending[:tags.ANSWER_BATCH]
        self.offered = {item["id"]: tags._signature(item) for item in batch}
        return {"total": len(items), "remaining": len(pending), "ai_reference_count": len(references),
                "unavailable_count": len(unavailable), "items": [tags._material(item) for item in batch]}

    def save(self, conn, replies):
        if not isinstance(replies, list) or not 1 <= len(replies) <= tags.ANSWER_BATCH:
            raise ValueError(f"每批提交 1–{tags.ANSWER_BATCH} 道题的拟答。")
        accepted, rejected, attempted = [], [], {}
        with conn:
            # Lock across checking the current item and writing its reference result.
            conn.execute("BEGIN IMMEDIATE")
            _, pending, unavailable, references = self._state(conn)
            current = {item["id"]: item for item in pending if item["id"] in self.offered}
            changed = False
            for index, reply in enumerate(replies, 1):
                try:
                    ident = reply.get("id") if isinstance(reply, dict) else None
                    if not isinstance(ident, str) or ident not in self.offered:
                        raise ValueError("请使用最近一批待拟答原题的 id。")
                    if ident in accepted:
                        raise ValueError("本批中该题已处理。")
                    if ident in references or ident in unavailable:
                        accepted.append(ident)
                        continue
                    item = current.get(ident)
                    if item is None or tags._signature(item) != self.offered[ident]:
                        raise ValueError("题目已变化，请重新读取待拟答批次。")
                    if reply.get("solvable") is False:
                        reason = reply.get("reason")
                        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200:
                            raise ValueError("无法作答时请给出具体缺失条件，最多 200 字。")
                        attempted[ident] = (self.offered[ident], reason.strip())
                    elif reply.get("solvable") is True:
                        confidence = tags._confidence(reply.get("confidence"))
                        answer = reply.get("answer")
                        if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 700 or not confidence:
                            raise ValueError("拟答应为 1–700 字，置信度应大于 0 且不超过 1。")
                        tags._check_choice_answer(item, answer)
                        changed |= tags.import_reference(conn, ident, item, {
                            "answer": answer, "confidence": confidence, "model": self.model,
                            "prompt_version": self.revision,
                        })
                    else:
                        raise ValueError("请提供布尔类型 solvable 标记。")
                    accepted.append(ident)
                except ValueError as exc:
                    rejected.append({"index": index, "reason": str(exc)})
            if changed:
                db.bump_data_revision(conn)
        self.attempted.update(attempted)
        return {"accepted": len(accepted), "rejected": rejected,
                "remaining": len(self._state(conn)[1])}

    def ready_items(self, conn):
        items, pending, unavailable, references = self._state(conn)
        if pending:
            raise ValueError(f"还有 {len(pending)} 道原题待拟答。请调用 coach_exam_answer_batch，逐批调用 coach_save_exam_answers。")
        return items, unavailable, references

    def _tag_state(self, conn, items):
        rows = tags._all_tags(conn, [item["id"] for item in items])
        pending, existing = {}, {}
        for item in items:
            ident = item["id"]
            row = rows.get(ident)
            if saved := tags.export_tag(row, item, self.chapter):
                existing[ident] = saved["tag"]
            elif not (row and (row["locked"] or row["source"] == "manual")) and not tags._invalid(item):
                if self.untaggable.get(ident, (None, ""))[0] != tags._signature(item):
                    pending[ident] = item
        return pending, existing

    def _unread(self, items):
        # Check the current content rather than assuming a previous set of
        # labels proves this worker has read every question in this run.
        return [i for i, item in enumerate(items)
                if self.listed.get(item["id"]) != tags._signature(item)]

    def list_questions(self, conn, offset):
        items, unavailable, references = self.ready_items(conn)
        pending, existing = self._tag_state(conn, items)
        page = items[offset:offset + TAG_BATCH]
        self.listed.update({item["id"]: tags._signature(item) for item in page})
        for item in page:
            ident = item["id"]
            if ident not in self.tag_codes:
                code = f"@T{len(self.tag_codes)+1}"
                self.tag_codes[ident] = code
                self.tag_ids[code] = ident
        unread = self._unread(items)
        return {"total": len(items), "next": offset + TAG_BATCH if offset + TAG_BATCH < len(items) else None,
                "unread": len(unread), "next_unread_offset": unread[0] if unread else None,
                "tag_labels": sorted(set(existing.values())), "remaining_tags": len(pending),
                "items": [{**{field: item.get(field) for field in (
                    "id", "title", "type", "stem", "number", "options", "answer", "analysis", "coach_refs", "refs",
                    "coach_answer_refs", "answer_refs")},
                    "has_source_answer": tags.has_source_answer(item), "exam_reference_answer": references.get(item["id"]),
                    **({"source_alerts":item["source_alerts"]} if item.get("source_alerts") else {}),
                    "printed_section":item.get("printed_section") or (item.get("coach_answer_check") or {}).get("section"),
                    "exam_answer_unavailable": unavailable.get(item["id"]),
                    "tag_id": self.tag_codes[item["id"]],
                    "exam_tag": existing.get(item["id"]), "needs_exam_tag": item["id"] in pending,
                    "exam_tag_unavailable": self.untaggable.get(item["id"], (None, ""))[1]} for item in page]}

    def save_tags(self, conn, replies):
        if not isinstance(replies, list) or not 1 <= len(replies) <= TAG_BATCH:
            raise ValueError(f"每批提交 1–{TAG_BATCH} 道题的考点标签。")
        accepted, rejected, untaggable, skipped = [], [], {}, 0
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            items, _, _ = self.ready_items(conn)
            pending, existing = self._tag_state(conn, items)
            changed = False
            for index, reply in enumerate(replies, 1):
                try:
                    ident = reply.get("id") if isinstance(reply, dict) else None
                    if isinstance(ident,str) and ident not in self.listed:
                        ident = self.tag_ids.get(ident)
                    if not isinstance(ident, str) or ident not in self.listed:
                        raise ValueError("请使用本任务已读取题目的 tag_id 或原题 id，不可用印刷题号。")
                    if ident in accepted:
                        raise ValueError("本批中该题已处理。")
                    if ident in existing or (ident in self.untaggable and ident not in pending):
                        skipped += 1
                        continue
                    item = pending.get(ident)
                    if item is None or tags._signature(item) != self.listed[ident]:
                        raise ValueError("题目已变化或无法自动标注，请重新读取题库。")
                    if reply.get("tag"):
                        tag = tags.validate(reply["tag"])
                        if tag == tags._chapter_title(item):
                            raise ValueError("考点标签须比章节名更具体。")
                        if not changed:
                            tags._init(conn)
                        changed |= tags._store(conn, item, tag, "done", model=self.model, version=self.tag_revision)
                        conn.execute("DELETE FROM question_exam_tag_diagnostic WHERE question_id=?", (ident,))
                    elif isinstance(reply.get("reason"), str) and 1 <= len(reply["reason"].strip()) <= 200:
                        untaggable[ident] = (self.listed[ident], reply["reason"].strip())
                    else:
                        raise ValueError("请填写考点标签，或在题意不足时给出具体原因。")
                    accepted.append(ident)
                except ValueError as exc:
                    rejected.append({"index": index, "reason": str(exc)})
            if changed:
                db.bump_data_revision(conn)
        self.untaggable.update(untaggable)
        remaining = [k for k in pending if k not in accepted]
        # Return only items actually read in this task. A number can be shared
        # by different sections of a workbook, so never rely on it as a key.
        repair = [{"tag_id": self.tag_codes[k], "number":pending[k].get("number"),
                   "stem_start":str(pending[k].get("stem") or "")[:36]}
                  for k in remaining if k in self.tag_codes and
                  self.listed.get(k)==tags._signature(pending[k])][:TAG_BATCH] if rejected or skipped else []
        return {"accepted": len(accepted), "rejected": rejected, "skipped":skipped,
                "remaining": len(remaining), "pending_read":repair}

    def verify_tag_coverage(self, conn):
        items, _, _ = self.ready_items(conn)
        if not items:
            raise ValueError("本章已没有原题，现有考点聚焦保留。")
        unread = self._unread(items)
        if unread:
            raise ValueError(f"本轮还有 {len(unread)} 道原题未读或已变化。请用 coach_list_questions "
                             f"从 offset={unread[0]} 继续读至 unread=0，沿用已有标签，再核对成稿。")
        pending, _ = self._tag_state(conn, items)
        if pending:
            raise ValueError(f"还有 {len(pending)} 道原题待标注考点，请调用 coach_save_exam_tags 补齐。")
