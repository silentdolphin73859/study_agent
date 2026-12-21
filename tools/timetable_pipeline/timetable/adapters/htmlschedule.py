"""HTML 课表网格的通用启发式解析（正方旧版 / 强智共用）。

结构假设：存在一个「表头行」含 星期一..星期日，行首列是节次标签，
其余 7 列是周一到周日的课程。单元格内的 ``<br>`` 被 htmlgrid 转成换行，
多门课程之间通常用虚线分隔。
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..htmlgrid import find_table, parse_tables
from ..normalize import parse_periods, parse_weeks
from ..schema import Meeting, Weeks

_WEEK_PAT = re.compile(
    r"\d+\s*[-~至到—－]\s*\d+\s*周(?:\s*[（(]\s*[单双]\s*[)）])?"
    r"|\d+\s*周(?:\s*[（(]\s*[单双]\s*[)）])?"
)
_SEPARATOR = re.compile(r"^-{3,}$")
_DAY_NAMES = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
_DAY_NAMES_ALT = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def extract_weeks(text: str) -> Optional[Weeks]:
    """从任意文本里抽取周次表达式（可能多个，取并集）。"""
    matches = _WEEK_PAT.findall(text or "")
    if not matches:
        return None
    total: Optional[Weeks] = None
    for raw in matches:
        try:
            weeks = parse_weeks(raw)
        except Exception:
            continue
        total = weeks if total is None else total.union(weeks)
    return total


def _find_header_row(table: List[List[str]]) -> Optional[Tuple[int, int]]:
    for row_idx, row in enumerate(table):
        for col_idx, cell in enumerate(row):
            flat = cell.replace("\n", "")
            if any(day in flat for day in _DAY_NAMES):
                return row_idx, col_idx
            if any(day in flat for day in _DAY_NAMES_ALT):
                return row_idx, col_idx
    return None


def _split_blocks(cell: str) -> List[List[str]]:
    blocks: List[List[str]] = []
    current: List[str] = []
    for line in (cell or "").split("\n"):
        line = line.strip()
        if _SEPARATOR.match(line):
            if current:
                blocks.append(current)
            current = []
            continue
        if line:
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _looks_like_time(lines: List[str]) -> List[str]:
    return [ln for ln in lines if re.fullmatch(r"\d{1,2}:\d{2}([-~]\d{1,2}:\d{2})?", ln)]


def _parse_block(lines: List[str], default_weeks: int) -> Optional[dict]:
    if not lines:
        return None
    weeks = extract_weeks("\n".join(lines))
    rest: List[str] = []
    for line in lines:
        if _WEEK_PAT.search(line):
            # 去掉周次片段，保留可能同行的其他信息
            leftover = _WEEK_PAT.sub("", line).strip(" ，,、()（）")
            if leftover and not re.fullmatch(r"[（(]?[单双]?[)）]?", leftover):
                rest.append(leftover)
            continue
        rest.append(line)
    if not rest:
        return None
    course = rest[0]
    if not course or _looks_like_time(rest):
        return None
    teacher = rest[1] if len(rest) > 1 else None
    location = None
    for line in rest[2:]:
        if re.search(r"[楼室馆]|机房|中心|校区", line):
            location = line
            break
    if location is None and len(rest) > 2:
        location = rest[2]
    note_lines = [ln for ln in rest[2:] if ln != location]
    return {
        "course": course,
        "teacher": teacher or None,
        "location": location or None,
        "note": " / ".join(note_lines) if note_lines else None,
        "weeks": weeks or Weeks(list(range(1, default_weeks + 1))),
        "weeks_inferred": weeks is None,
    }


def parse_week_grid(html: str, default_weeks: int = 16) -> Tuple[List[Meeting], List[str]]:
    """从 HTML 周课表网格提取 Meeting 列表。返回 (meetings, warnings)。"""
    warnings: List[str] = []
    table = find_table(html, ["星期一"]) or find_table(html, ["周一"])
    if table is None:
        return [], ["未找到含「星期一」的课表表格，可能页面结构不兼容"]
    header = _find_header_row(table)
    if header is None:
        return [], ["未找到课表表头行"]
    header_idx, day_col = header
    # 表头行里第一个「星期X」所在列视为周一列
    day_col = None
    for col_idx, cell in enumerate(table[header_idx]):
        flat = cell.replace("\n", "")
        if "星期一" in flat or "周一" in flat:
            day_col = col_idx
            break
    if day_col is None:
        return [], ["无法定位周一列"]
    period_col = max(0, day_col - 1)

    meetings: List[Meeting] = []
    for row in table[header_idx + 1:]:
        if len(row) <= day_col:
            continue
        label = (row[period_col] if len(row) > period_col else "").strip()
        periods = None
        for line in label.split("\n"):
            try:
                periods = parse_periods(line)
                break
            except Exception:
                continue
        if periods is None:
            continue
        for offset in range(7):
            col = day_col + offset
            if col >= len(row):
                continue
            cell = row[col]
            if not cell:
                continue
            for block in _split_blocks(cell):
                parsed = _parse_block(block, default_weeks)
                if not parsed:
                    continue
                if len(parsed["course"]) > 60:
                    parsed["course"] = parsed["course"][:60]
                meetings.append(
                    Meeting(
                        course=parsed["course"],
                        weekday=offset + 1,
                        start_period=periods[0],
                        end_period=periods[1],
                        weeks=parsed["weeks"],
                        teacher=parsed["teacher"],
                        location=parsed["location"],
                        note=parsed["note"],
                        extras={"parser": "html-grid", "raw": "\n".join(block)},
                    )
                )
                if parsed["weeks_inferred"]:
                    warnings.append(
                        f"课程 {parsed['course']!r} 未在单元格中找到周次，已按全学期 1-{default_weeks} 周处理"
                    )
    if not meetings:
        warnings.append("表格已找到但未解析出课程（页面可能是 JS 渲染或结构不兼容）")
    return meetings, warnings
