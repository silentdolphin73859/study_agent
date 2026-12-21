"""归一化工具：星期 / 节次 / 周次 / 学期 / 日期换算。

这些函数是所有适配器共用的"翻译层"，也是整个管线里最值得单测的部分。
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from .errors import ParseError
from .schema import Weeks

_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8,
           "九": 9, "十": 10, "十一": 11, "十二": 12}
_CN_WEEKDAY = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
_EN_WEEKDAY = {
    "monday": 1, "mon": 1, "tuesday": 2, "tue": 2, "tues": 2,
    "wednesday": 3, "wed": 3, "thursday": 4, "thu": 4, "thur": 4, "thurs": 4,
    "friday": 5, "fri": 5, "saturday": 6, "sat": 6, "sunday": 7, "sun": 7,
}


def parse_weekday(value: Union[int, str]) -> int:
    """把各种星期表示归一化为 1(周一)..7(周日)。"""
    if isinstance(value, bool):
        raise ParseError(f"无法解析星期: {value!r}")
    if isinstance(value, int):
        if value == 0:
            return 7
        if 1 <= value <= 7:
            return value
        raise ParseError(f"星期越界: {value!r}")
    text = str(value or "").strip()
    if not text:
        raise ParseError("星期为空")
    if text.isdigit():
        return parse_weekday(int(text))
    low = text.lower()
    if low in _EN_WEEKDAY:
        return _EN_WEEKDAY[low]
    m = re.search(r"(?:星期|周|礼拜)([一二三四五六日天])", text)
    if m:
        return _CN_WEEKDAY[m.group(1)]
    m = re.fullmatch(r"([一二三四五六日天])", text)
    if m:
        return _CN_WEEKDAY[m.group(1)]
    raise ParseError(f"无法解析星期: {value!r}")


def parse_periods(value) -> Tuple[int, int]:
    """节次解析: 1 / '1-2' / '第1-2节' / '1,2' / [1,2] -> (start, end)。"""
    if isinstance(value, (tuple, list)) and len(value) >= 1:
        nums = [int(v) for v in value if str(v).strip() != ""]
        if not nums:
            raise ParseError("节次为空")
        return min(nums), max(nums)
    if isinstance(value, bool):
        raise ParseError(f"无法解析节次: {value!r}")
    if isinstance(value, int):
        return value, value
    text = str(value or "").strip()
    if not text:
        raise ParseError("节次为空")
    text = text.replace("第", "").replace("节", "").replace("课", "")
    text = re.sub(r"[~～至到—－–]", "-", text)
    text = text.replace("，", ",").replace("、", ",").replace(" ", "")
    nums: List[int] = []
    for token in re.split(r"[,;；]", text):
        token = token.strip()
        if not token:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", token)
        if m:
            nums.extend([int(m.group(1)), int(m.group(2))])
            continue
        m = re.fullmatch(r"(\d+)", token)
        if m:
            nums.append(int(m.group(1)))
            continue
        if re.search(r"\d", token):
            found = re.findall(r"\d+", token)
            if found:
                nums.extend(int(x) for x in found)
                continue
        raise ParseError(f"无法解析节次: {value!r} (片段 {token!r})")
    if not nums:
        raise ParseError(f"无法解析节次: {value!r}")
    return min(nums), max(nums)


def parse_weeks(value, default_weeks: int = 16) -> Weeks:
    """周次解析。

    支持: '1-16周' / '1-16周(单)' / '1-8,10-16周' / '1,3,5周' / '全周' / [1,2,3]。
    空值按 default_weeks 视为全周；同时出现单双周视为错误。
    """
    if isinstance(value, Weeks):
        return value
    if value is None:
        return Weeks(list(range(1, int(default_weeks) + 1)), raw="")
    if isinstance(value, bool):
        raise ParseError(f"无法解析周次: {value!r}")
    if isinstance(value, int):
        return Weeks([value], raw=str(value))
    if isinstance(value, (tuple, list, set)):
        nums = sorted({int(v) for v in value})
        return Weeks(nums, raw="")
    text = str(value).strip()
    if not text or text in {"全周", "全部", "每周", "all", "ALL", "ALL_WEEKS"}:
        return Weeks(list(range(1, int(default_weeks) + 1)), raw=text)
    text = text.replace("周", "").replace("，", ",").replace("；", ",")
    text = text.replace(";", ",").replace("、", ",").replace(" ", "")
    text = re.sub(r"[~～至到—－–]", "-", text)
    weeks: set = set()
    odd = even = False
    for token in re.split(r"[,\s]+", text):
        token = token.strip()
        if not token:
            continue
        if "单" in token:
            odd = True
            token = token.replace("单", "")
        if "双" in token:
            even = True
            token = token.replace("双", "")
        token = token.replace("第", "").strip().strip("()（）")
        if not token:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", token)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            weeks.update(range(a, b + 1))
            continue
        m = re.fullmatch(r"(\d+)", token)
        if m:
            weeks.add(int(m.group(1)))
            continue
        cn = _CN_NUM.get(token)
        if cn:
            weeks.add(cn)
            continue
        if re.search(r"\d", token):
            for x in re.findall(r"\d+", token):
                weeks.add(int(x))
            continue
        raise ParseError(f"无法解析周次: {value!r} (片段 {token!r})")
    if odd and even:
        raise ParseError(f"周次同时包含单双周: {value!r}")
    if odd:
        weeks = {w for w in weeks if w % 2 == 1}
    if even:
        weeks = {w for w in weeks if w % 2 == 0}
    if not weeks:
        raise ParseError(f"无法解析周次: {value!r}")
    return Weeks(sorted(weeks), raw=str(value).strip())


def parse_term(term: str) -> Tuple[int, int]:
    """学期解析为 (学年起始年, 学期序号 1/2/3)。

    接受: '2026-2027-1' / '2026-2027-2' / '2026-1' / '20261' / '2026秋'。
    """
    text = str(term or "").strip()
    if not text:
        raise ParseError("缺少学期参数（如 2026-2027-1 或 20261）")
    m = re.fullmatch(r"(\d{4})-(\d{4})-([123])", text)
    if m:
        return int(m.group(1)), int(m.group(3))
    m = re.fullmatch(r"(\d{4})-([123])", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r"(\d{4})([123])", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r"(\d{4})\s*[-_]?((?:第)?[一二三123])\s*学期?", text)
    if m:
        raw = m.group(2).replace("第", "").rstrip("学期")
        sem = _CN_NUM.get(raw, None)
        if sem is None:
            sem = int(raw)
        if 1 <= sem <= 3:
            return int(m.group(1)), sem
    m = re.fullmatch(r"(\d{4})\s*(秋|春|夏)", text)
    if m:
        return int(m.group(1)), {"秋": 1, "春": 2, "夏": 3}[m.group(2)]
    raise ParseError(f"无法解析学期: {term!r}（示例: 2026-2027-1 / 20261）")


def to_xqh(term: str) -> str:
    """HUST Hub 的学期号：2026-2027-1 -> '20261'。"""
    year, sem = parse_term(term)
    return f"{year}{sem}"


def to_xnm_xqm(term: str) -> Tuple[str, str]:
    """正方教务的学年/学期编码：xnm=2026, xqm=3(秋)/12(春)/16(夏)。"""
    year, sem = parse_term(term)
    mapping = {1: "3", 2: "12", 3: "16"}
    return str(year), mapping[sem]


def to_xn_xq(term: str) -> Tuple[str, str]:
    """强智教务的 xn/xq：xn=2026, xq=1/2/3。"""
    year, sem = parse_term(term)
    return str(year), str(sem)


def term_start_date(value: Union[str, date, None]) -> Optional[date]:
    """把 'YYYY-MM-DD' 解析成 date；空值返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            from datetime import datetime

            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"无法解析日期: {value!r}（期望 YYYY-MM-DD）")


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def date_of_week(term_start: date, week: int, weekday: int) -> date:
    """第 week 周、星期 weekday 的日期。term_start 必须是第 1 周周一。"""
    if week < 1:
        raise ParseError(f"周次必须从 1 开始: {week}")
    if not 1 <= weekday <= 7:
        raise ParseError(f"星期越界: {weekday}")
    return term_start + timedelta(days=(int(week) - 1) * 7 + (int(weekday) - 1))


def iso(day: date) -> str:
    return day.isoformat()


def parse_class_time(text: str) -> Tuple[str, str]:
    """'08:00-08:45' / '08:00~08:45' -> ('08:00','08:45')。"""
    m = re.fullmatch(r"\s*(\d{1,2}:\d{2})\s*[-~至到]\s*(\d{1,2}:\d{2})\s*", str(text))
    if not m:
        raise ParseError(f"无法解析上课时间: {text!r}")
    return m.group(1), m.group(2)
