"""华中科技大学 HUB 教学信息服务平台（hubs.hust.edu.cn）适配器。

接口（公开资料 + 开源项目 hust_schedule_ical 验证）::

    GET https://hubs.hust.edu.cn/schedule/getStudentScheduleByXqh?XQH=<学期号>

返回值为「周」对象数组或单个对象::

    [{"MONDAY":[{"KCMC":"课程名","JSMC":"教室","QSJC":"1","JSJC":"2",
                "JSXM":"教师","KCBH":"课程编号","KTBH":"课堂编号","KTMC":"课堂"}...],
      "KS":"2026-09-07", "ZC":1}, ...]

``XQH`` 形如 ``20261``（2026-2027 学年第 1 学期）。

两条使用路径：
1. ``fetch()``：带浏览器会话直接请求接口（需要 cURL/Cookie）；
2. ``parse_payload()``：用户把接口返回的原始 JSON 保存成文件后，走
   ``timetable import --format hub``，**完全不需要 Cookie**。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from ..errors import AuthError, HttpStatusError, ParseError
from ..normalize import parse_periods, parse_weekday, to_xqh
from ..schema import Meeting, Weeks
from .base import Adapter, AdapterResult, base_url_of

_DAY_KEYS = [("MONDAY", 1), ("TUESDAY", 2), ("WEDNESDAY", 3), ("THURSDAY", 4),
             ("FRIDAY", 5), ("SATURDAY", 6), ("SUNDAY", 7)]


def _parse_ks(value) -> Optional[date]:
    if value in (None, ""):
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def looks_like_hust_payload(data) -> bool:
    """判断一个 JSON 是否为 HUB 原始课表（周数组或单周对象）。"""
    first = None
    if isinstance(data, list):
        first = data[0] if data else None
    elif isinstance(data, dict):
        first = data
    if not isinstance(first, dict):
        return False
    day_keys = {key for key, _ in _DAY_KEYS}
    has_day = any(key in first for key in day_keys)
    has_week_meta = any(key in first for key in ("KS", "ZC"))
    return has_day and (has_week_meta or "KCMC" in str(first))


class HustHubAdapter(Adapter):
    """HUST HUB 系统适配器（本科生 hubs.hust.edu.cn）。"""

    name = "hust_hub"
    vendor = "hust_hub"
    description_text = "华中科技大学 HUB（hubs.hust.edu.cn）getStudentScheduleByXqh"

    # ------------------------------------------------------------ 解析
    def parse_payload(self, data, school: Optional[dict] = None) -> AdapterResult:
        """把接口原始 JSON（周数组/单周对象）解析为 AdapterResult。"""
        weeks_raw = data if isinstance(data, list) else [data]
        if not weeks_raw:
            raise ParseError("HUB 课表数据为空")
        meetings: Dict[tuple, Meeting] = {}
        term_start: Optional[date] = None
        warnings: List[str] = []
        week_indexes: List[int] = []

        for fallback_week, week in enumerate(weeks_raw, start=1):
            if not isinstance(week, dict):
                continue
            zc_raw = week.get("ZC", week.get("zc"))
            try:
                zc = int(zc_raw) if zc_raw not in (None, "") else fallback_week
            except (TypeError, ValueError):
                zc = fallback_week
            week_indexes.append(zc)
            ks = _parse_ks(week.get("KS", week.get("ks")))
            if ks:
                monday = ks - timedelta(days=(zc - 1) * 7)
                if term_start is None:
                    term_start = monday
                elif monday != term_start:
                    warnings.append(
                        f"第 {zc} 周推算出的第 1 周周一为 {monday}，与既有 {term_start} 不一致"
                    )
            for day_key, weekday in _DAY_KEYS:
                courses = week.get(day_key) or week.get(day_key.lower()) or []
                if not isinstance(courses, list):
                    continue
                for course in courses:
                    if not isinstance(course, dict):
                        continue
                    name = str(course.get("KCMC") or "").strip()
                    if not name:
                        continue
                    try:
                        start_p = parse_periods(course.get("QSJC") or course.get("qsjc") or "")
                        end_p = parse_periods(course.get("JSJC") or course.get("jsjc") or "")
                        periods = (start_p[0], end_p[1])
                    except ParseError:
                        warnings.append(f"课程 {name!r} 的节次无法解析：{course.get('QSJC')!r}-{course.get('JSJC')!r}")
                        periods = (1, 1)
                    room = str(course.get("JSMC") or "").strip() or None
                    teacher = str(course.get("JSXM") or course.get("SKJS") or "").strip() or None
                    note = str(course.get("KTMC") or "").strip() or None
                    key = (name, teacher, room, weekday, periods[0], periods[1], note)
                    if key not in meetings:
                        extras = {}
                        for ek in ("KCBH", "KTBH", "KTMC", "JSXM", "XF", "KCXZ"):
                            if course.get(ek) not in (None, ""):
                                extras[ek] = course.get(ek)
                        meetings[key] = Meeting(
                            course=name,
                            weekday=weekday,
                            start_period=periods[0],
                            end_period=periods[1],
                            weeks=Weeks([zc]),
                            teacher=teacher,
                            location=room,
                            note=note,
                            extras=extras,
                        )
                    else:
                        meetings[key].weeks = meetings[key].weeks.union(Weeks([zc]))

        if term_start is None:
            warnings.append(
                "数据中缺少 KS（每周起始日期），无法确定学期第 1 周；"
                "导出 ICS 时请加 --term-start YYYY-MM-DD"
            )
        if not week_indexes:
            warnings.append("没有解析到任何周数据")
        elif len(week_indexes) <= 1:
            warnings.append("数据只包含 1 周：请确认 XQH 学期号是否正确（示例 20261）")
        if not meetings:
            warnings.append("没有解析到任何课程：请确认学期号是否正确、以及该学期是否有课")

        return AdapterResult(
            meetings=list(meetings.values()),
            term_start_date=term_start,
            warnings=warnings,
            meta={"weeks": len(set(week_indexes))},
        )

    # ------------------------------------------------------------ 教师补充
    def _norm(self, text: str) -> str:
        import re as _re

        return _re.sub(r"\s+", " ", str(text or "")).strip()

    def enrich_teachers(self, http, base: str, xqh: str, meetings: List[Meeting], warnings: List[str]) -> None:
        """整学期接口（ByXqh）不含教师名；按周接口（Byzc）含 ``JGXM``，逐周补充。

        失败不致命：只追加 warning，保留已拿到的课表。
        """
        weeks = sorted({w for m in meetings if not m.teacher for w in m.weeks.weeks})
        if not weeks:
            return
        idx_kcbh: Dict[tuple, List[Meeting]] = {}
        idx_course: Dict[tuple, List[Meeting]] = {}
        idx_course_room: Dict[tuple, List[Meeting]] = {}
        for m in meetings:
            if m.teacher:
                continue
            kcbh = self._norm(m.extras.get("KCBH") or "")
            course = self._norm(m.course)
            room = self._norm(m.location or "")
            if kcbh:
                idx_kcbh.setdefault((kcbh, m.weekday, m.start_period, m.end_period), []).append(m)
            idx_course.setdefault((course, m.weekday, m.start_period, m.end_period), []).append(m)
            idx_course_room.setdefault((course, room, m.weekday, m.start_period, m.end_period), []).append(m)
        url = base.rstrip("/") + "/schedule/getStudentScheduleByzc"
        referer = base.rstrip("/") + "/basicInformation/scheduleInformation/index"
        enriched = 0
        for week in weeks:
            try:
                resp = http.get(url, params={"XQH": xqh, "ZC": week}, headers={"Referer": referer})
            except Exception as exc:  # 网络/解析异常都降级
                warnings.append(f"教师信息补充失败（byzc 请求异常）：{exc}")
                return
            if resp.looks_like_login() or resp.status != 200:
                warnings.append("教师信息补充失败：byzc 接口登录态失效或返回异常，教师字段为空")
                return
            try:
                records = resp.json()
            except ParseError:
                warnings.append("教师信息补充失败：byzc 返回的不是 JSON")
                return
            if not isinstance(records, list):
                continue
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                teacher = self._norm(rec.get("JGXM") or rec.get("JSXM") or "")
                if not teacher:
                    continue
                try:
                    weekday = parse_weekday(rec.get("XQ"))
                    sp = parse_periods(rec.get("QSJC") or "")
                    ep = parse_periods(rec.get("JSJC") or sp[0])
                    periods = (sp[0], ep[1])
                except ParseError:
                    continue
                course = self._norm(rec.get("KCMC") or "")
                room = self._norm(rec.get("JSMC") or "")
                kcbh = self._norm(rec.get("KCBH") or "")
                candidates: List[Meeting] = []
                if kcbh:
                    candidates += idx_kcbh.get((kcbh, weekday, periods[0], periods[1]), [])
                candidates += idx_course_room.get((course, room, weekday, periods[0], periods[1]), [])
                candidates += idx_course.get((course, weekday, periods[0], periods[1]), [])
                for meeting in candidates:
                    if week in meeting.weeks.weeks and not meeting.teacher:
                        meeting.teacher = teacher
                        enriched += 1

    # ------------------------------------------------------------ 抓取
    def _candidate_bases(self, session, school: Optional[dict]) -> List[str]:
        bases: List[str] = []
        for candidate in (
            base_url_of(session, school),
            getattr(session, "base_url", "") or "",
        ):
            candidate = (candidate or "").rstrip("/")
            if candidate and candidate not in bases:
                bases.append(candidate)
        return bases

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        xqh = to_xqh(term)
        bases = self._candidate_bases(session, school)
        if not bases:
            raise ParseError("缺少 HUB 域名：请在会话 cURL 中带上 hubs.hust.edu.cn 的请求")
        last_error: Optional[Exception] = None
        data = None
        used_base = ""
        for base in bases:
            url = base + "/schedule/getStudentScheduleByXqh"
            try:
                resp = http.get(
                    url,
                    params={"XQH": xqh},
                    headers={"Accept": "application/json,text/plain,*/*"},
                )
            except HttpStatusError as exc:
                last_error = exc
                continue
            if resp.looks_like_login():
                last_error = AuthError(
                    f"HUB 登录态无效或已过期（{base}）",
                    detail="请重新在浏览器登录 hubs.hust.edu.cn，再复制课表请求的 cURL",
                )
                continue
            if resp.status != 200:
                last_error = ParseError(f"HUB 课表接口 HTTP {resp.status}（{base}）")
                continue
            try:
                data = resp.json()
                used_base = base
                break
            except ParseError as exc:
                last_error = exc
                continue
        if data is None:
            if last_error is not None:
                raise last_error
            raise ParseError("HUB 课表接口请求失败")

        result = self.parse_payload(data, school)
        result.meta["xqh"] = xqh
        result.meta["base"] = used_base or (bases[0] if bases else "")
        if (school or {}).get("enrich_teacher", True):
            self.enrich_teachers(http, result.meta["base"], xqh, result.meetings, result.warnings)
        return result
