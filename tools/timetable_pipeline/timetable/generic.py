"""通用层：让管线不依赖具体学校/厂商。

两条「任意学校」路径：

1. **声明式适配器（generic）**：学校配置文件里用 ``generic`` 块描述
   「请求怎么发、响应里记录在哪、字段怎么映射」，无需写代码；
2. **任意 JSON 自动提取**：对任何课表 JSON（浏览器保存的、HAR 里的、
   别人给的），自动寻找「课程记录数组」并按字段别名归一化。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .errors import AuthError, ParseError
from .normalize import (
    parse_periods,
    parse_weekday,
    parse_weeks,
    parse_term,
    term_start_date,
    to_xn_xq,
    to_xnm_xqm,
    to_xqh,
)
from .schema import Meeting, Weeks

# 字段别名：自动提取时按优先级尝试
ALIASES: Dict[str, List[str]] = {
    "course": ["kcmc", "coursename", "course", "subject", "课程", "课程名称", "title", "name"],
    "teacher": ["jsxm", "xm", "teacher", "instructor", "教师", "老师", "授课教师", "jgxm", "skjs"],
    "location": ["jsmc", "cdmc", "classroom", "room", "location", "教室", "地点", "上课地点", "cd"],
    "weekday": ["xqj", "weekday", "weekdaynum", "day", "星期", "周几", "weekday_name"],
    "periods": ["jcs", "jc", "periods", "period", "节次", "jcstr"],
    "start_period": ["qsjc", "startperiod", "start_period", "beginperiod"],
    "end_period": ["jsjc", "endperiod", "end_period"],
    "weeks": ["zcd", "zcmc", "weeks", "weekstr", "qzzc", "周次"],
    "start_week": ["qszc", "startweek", "start_week"],
    "end_week": ["jszc", "endweek", "end_week"],
    "single_week": ["zc", "week", "weekindex", "weeknum"],
}

_RECORD_CONTAINER_KEYS = (
    "kbList", "kb_list", "kblist", "rows", "list", "items", "records",
    "courses", "courseList", "timetable", "schedule", "data",
)
_TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


# ------------------------------------------------------------------ helpers
def _lookup(record: Dict[str, Any], key: str) -> Any:
    """按 key（支持 a.b 嵌套）取值；找不到时做大小写不敏感匹配。"""
    if not isinstance(record, dict) or not key:
        return None
    if "." in key:
        node: Any = record
        for part in key.split("."):
            if isinstance(node, dict):
                node = node.get(part)
            else:
                return None
        return node
    if key in record:
        return record[key]
    lower = key.lower()
    for k, v in record.items():
        if str(k).lower() == lower:
            return v
    return None


def _first_value(record: Dict[str, Any], spec) -> Any:
    specs = spec if isinstance(spec, (list, tuple)) else [spec]
    for s in specs:
        if not s:
            continue
        value = _lookup(record, str(s))
        if value not in (None, "", [], {}):
            return value
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _score_records(records: List[Dict[str, Any]]) -> Tuple[int, int]:
    """给一个「疑似课表数组」打分：必须有课程字段，星期/节次/周次命中越多越好。"""
    if not records:
        return 0, 0
    sample = [r for r in records[:80] if isinstance(r, dict)]
    if not sample:
        return 0, 0
    course = sum(1 for r in sample if _first_value(r, ALIASES["course"]) is not None)
    if course == 0:
        return 0, 0
    weekday = sum(1 for r in sample if _first_value(r, ALIASES["weekday"]) is not None)
    periods = sum(1 for r in sample if _first_value(r, ALIASES["periods"]) is not None
                  or _first_value(r, ALIASES["start_period"]) is not None)
    weeks = sum(1 for r in sample if _first_value(r, ALIASES["weeks"]) is not None
                or _first_value(r, ALIASES["single_week"]) is not None)
    coverage = sum(1 for x in (weekday, periods, weeks) if x > 0)
    score = course * 2 + min(weekday, course) + min(periods, course) + min(weeks, course)
    return score, coverage


def best_records_from_json(data: Any) -> Tuple[Optional[List[Dict[str, Any]]], Dict[str, Any]]:
    """在任意 JSON 中寻找最像「课表记录数组」的列表。

    返回 ``(records, info)``；找不到时 ``(None, {})``。
    ``info`` 含 ``score`` / ``coverage`` / ``path`` 便于排错。
    """
    candidates: List[Tuple[int, int, str, List[Dict[str, Any]]]] = []
    max_depth = 8

    def walk(node: Any, path: str, depth: int) -> None:
        if depth > max_depth:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else str(key), depth + 1)
        elif isinstance(node, list):
            if node and all(isinstance(x, dict) for x in node):
                score, coverage = _score_records(node)
                if score > 0:
                    candidates.append((score, coverage, path, node))
                    return
            for idx, value in enumerate(node):
                walk(value, f"{path}[{idx}]", depth + 1)

    walk(data, "", 0)
    if not candidates:
        return None, {}
    candidates.sort(key=lambda item: (item[0], item[1], len(item[3])), reverse=True)
    score, coverage, path, records = candidates[0]
    return records, {"score": score, "coverage": coverage, "path": path or "$", "count": len(records)}


def resolve_path(data: Any, path: str) -> Any:
    """解析 ``a.b.c`` / ``a[0].b`` 形式的路径。"""
    if not path:
        return data
    node = data
    for part in str(path).replace("[]", "").split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(node, dict):
            if part not in node:
                return None
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return node


def render_template(value: Any, context: Dict[str, str]) -> Any:
    """把配置里的 ``{year}`` / ``{xqm}`` 等占位符替换成实际值。"""
    if isinstance(value, str):
        return _TEMPLATE.sub(lambda m: str(context.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [render_template(v, context) for v in value]
    if isinstance(value, dict):
        return {k: render_template(v, context) for k, v in value.items()}
    return value


def term_context(term: str) -> Dict[str, str]:
    year, sem = parse_term(term)
    xnm, xqm = to_xnm_xqm(term)
    xn, xq = to_xn_xq(term)
    return {
        "term": term,
        "year": str(year),
        "semester": str(sem),
        "semester_cn": {"1": "秋", "2": "春", "3": "夏"}.get(str(sem), ""),
        "xnm": xnm,
        "xqm": xqm,
        "xh": to_xqh(term),
        "xqh": to_xqh(term),
        "xn": xn,
        "xq": xq,
    }


def records_to_meetings(
    records: List[Dict[str, Any]],
    default_weeks: int = 16,
    fields: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Meeting], List[str], Dict[str, Any]]:
    """把「课表记录数组」归一化成 Meeting 列表。

    ``fields`` 为学校配置里的显式映射；未提供的字段回退到 :data:`ALIASES`。
    """
    explicit = dict(fields or {})

    def spec(name: str):
        value = explicit.get(name)
        if value:
            return value
        return ALIASES[name]

    meetings: List[Meeting] = []
    warnings: List[str] = []
    skipped = 0
    weeks_inferred = 0
    weekday_fallback = 0
    period_fallback = 0

    for record in records:
        if not isinstance(record, dict):
            skipped += 1
            continue
        course = _as_text(_first_value(record, spec("course")))
        if not course:
            skipped += 1
            continue
        teacher = _as_text(_first_value(record, spec("teacher"))) or None
        location = _as_text(_first_value(record, spec("location"))) or None

        weekday = None
        weekday_raw = _first_value(record, spec("weekday"))
        if weekday_raw is not None:
            try:
                weekday = parse_weekday(weekday_raw)
            except ParseError:
                weekday = None
        if weekday is None:
            if len(meetings) == 0:
                warnings.append(f"记录缺少可解析的星期字段（示例：{weekday_raw!r}），已跳过")
            weekday_fallback += 1
            skipped += 1
            continue

        periods = None
        start_raw = _first_value(record, spec("start_period"))
        end_raw = _first_value(record, spec("end_period"))
        if start_raw is not None and end_raw is not None:
            try:
                periods = (parse_periods(start_raw)[0], parse_periods(end_raw)[1])
            except ParseError:
                periods = None
        if periods is None:
            periods_raw = _first_value(record, spec("periods"))
            if periods_raw is not None:
                try:
                    periods = parse_periods(periods_raw)
                except ParseError:
                    periods = None
        if periods is None:
            period_fallback += 1
            skipped += 1
            continue

        weeks: Optional[Weeks] = None
        weeks_raw = _first_value(record, spec("weeks"))
        if weeks_raw is not None:
            try:
                weeks = parse_weeks(weeks_raw, default_weeks)
            except ParseError:
                weeks = None
        if weeks is None:
            single = _first_value(record, spec("single_week"))
            if single is not None:
                try:
                    weeks = Weeks([int(str(single).strip())], raw=str(single))
                except (TypeError, ValueError):
                    weeks = None
        if weeks is None:
            start_week = _first_value(record, spec("start_week"))
            end_week = _first_value(record, spec("end_week"))
            if start_week is not None and end_week is not None:
                try:
                    a, b = int(str(start_week).strip()), int(str(end_week).strip())
                    weeks = Weeks(list(range(min(a, b), max(a, b) + 1)))
                except (TypeError, ValueError):
                    weeks = None
        if weeks is None:
            weeks = Weeks(list(range(1, int(default_weeks) + 1)))
            weeks_inferred += 1

        meetings.append(
            Meeting(
                course=course,
                weekday=weekday,
                start_period=periods[0],
                end_period=periods[1],
                weeks=weeks,
                teacher=teacher,
                location=location,
            )
        )

    if skipped:
        warnings.append(f"共跳过 {skipped} 条无法解析的记录（缺少课程/星期/节次）")
    if weeks_inferred:
        warnings.append(f"{weeks_inferred} 条记录未提供周次，已按 1-{default_weeks} 周处理")
    stats = {
        "records": len(records),
        "meetings": len(meetings),
        "skipped": skipped,
        "weekday_fallback": weekday_fallback,
        "period_fallback": period_fallback,
    }
    return meetings, warnings, stats


def extract_meetings(data: Any, default_weeks: int = 16, fields: Optional[Dict[str, Any]] = None):
    """任意 JSON -> (meetings, warnings, info)。供 CLI import --format raw 使用。"""
    records, info = best_records_from_json(data)
    if not records:
        raise ParseError(
            "这段 JSON 里没有找到课表记录数组",
            detail="请确认保存的是课表数据接口的返回；或改用 HAR 自动提取（timetable extract --har）",
        )
    meetings, warnings, stats = records_to_meetings(records, default_weeks, fields)
    info = dict(info)
    info.update(stats)
    return meetings, warnings, info
