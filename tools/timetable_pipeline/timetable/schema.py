"""课表统一数据模型（schema 1.0）。

适配器只负责把各教务系统的原始响应解析成 ``Meeting`` 列表，
其余（校验、合并、导出）都在本模块的 ``Timetable`` 上完成。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, asdict
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_VERSION = "1.0"

WEEKDAY_CN = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
WEEKDAY_EN = {1: "MO", 2: "TU", 3: "WE", 4: "TH", 5: "FR", 6: "SA", 7: "SU"}
WEEKDAY_LONG_EN = {
    "MONDAY": 1, "TUESDAY": 2, "WEDNESDAY": 3, "THURSDAY": 4,
    "FRIDAY": 5, "SATURDAY": 6, "SUNDAY": 7,
}


def weeks_to_text(weeks: Iterable[int]) -> str:
    """把周次列表压缩成可读文本，如 [1,2,3,5,6] -> '1-3,5-6'。"""
    items = sorted({int(w) for w in weeks})
    if not items:
        return ""
    parts: List[str] = []
    start = prev = items[0]
    for w in items[1:]:
        if w == prev + 1:
            prev = w
            continue
        parts.append(f"{start}-{prev}" if start != prev else str(start))
        start = prev = w
    parts.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(parts)


@dataclass
class Weeks:
    """上课周次。

    ``weeks`` 始终是具体周次的升序唯一列表（便于 ICS/Excel 直接使用）；
    ``raw`` 保留原始文本（如 ``"1-16周(单)"``）用于追溯与展示。
    """

    weeks: List[int] = field(default_factory=list)
    raw: str = ""

    def __post_init__(self) -> None:
        self.weeks = sorted({int(w) for w in (self.weeks or [])})

    def __contains__(self, week: int) -> bool:
        return int(week) in self.weeks

    def __len__(self) -> int:
        return len(self.weeks)

    def __bool__(self) -> bool:
        return bool(self.weeks)

    def is_continuous(self) -> bool:
        if not self.weeks:
            return False
        return self.weeks == list(range(self.weeks[0], self.weeks[-1] + 1))

    def step(self) -> int:
        if len(self.weeks) < 2:
            return 1
        return self.weeks[1] - self.weeks[0]

    def is_arithmetic(self) -> bool:
        if len(self.weeks) < 3:
            return True
        st = self.step()
        return all(self.weeks[i + 1] - self.weeks[i] == st for i in range(len(self.weeks) - 1))

    def describe(self) -> str:
        if self.raw:
            return self.raw
        return weeks_to_text(self.weeks)

    def union(self, other: "Weeks") -> "Weeks":
        merged = sorted(set(self.weeks) | set(other.weeks))
        raw = self.raw
        if other.raw and other.raw != raw:
            raw = f"{raw}+{other.raw}" if raw else other.raw
        return Weeks(merged, raw)

    def to_dict(self) -> Dict[str, Any]:
        return {"weeks": list(self.weeks), "raw": self.raw}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Weeks":
        data = data or {}
        return cls(weeks=list(data.get("weeks") or []), raw=str(data.get("raw") or ""))


@dataclass
class Meeting:
    """一次上课安排（同一课程的一个星期/节次/周次集合）。"""

    course: str
    weekday: int  # 1=周一 .. 7=周日
    start_period: int
    end_period: int
    weeks: Weeks = field(default_factory=Weeks)
    teacher: Optional[str] = None
    location: Optional[str] = None
    note: Optional[str] = None
    extras: Dict[str, Any] = field(default_factory=dict)

    def key(self) -> tuple:
        return (
            self.course.strip(),
            (self.teacher or "").strip(),
            (self.location or "").strip(),
            int(self.weekday),
            int(self.start_period),
            int(self.end_period),
            (self.note or "").strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "course": self.course,
            "teacher": self.teacher,
            "location": self.location,
            "weekday": int(self.weekday),
            "start_period": int(self.start_period),
            "end_period": int(self.end_period),
            "weeks": self.weeks.to_dict(),
            "note": self.note,
        }
        if self.extras:
            data["extras"] = self.extras
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Meeting":
        return cls(
            course=str(data.get("course") or ""),
            weekday=int(data.get("weekday") or 0),
            start_period=int(data.get("start_period") or 0),
            end_period=int(data.get("end_period") or 0),
            weeks=Weeks.from_dict(data.get("weeks") or {}),
            teacher=data.get("teacher"),
            location=data.get("location"),
            note=data.get("note"),
            extras=dict(data.get("extras") or {}),
        )


@dataclass
class Source:
    vendor: str = "unknown"
    adapter: str = ""
    university: str = ""
    system: str = ""
    term: str = ""
    fetched_at: str = ""
    mode: str = "live"  # live | fixture | import
    term_start_date: Optional[str] = None  # 第 1 周周一，YYYY-MM-DD
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Source":
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**kwargs)


@dataclass
class Timetable:
    schema_version: str = SCHEMA_VERSION
    source: Source = field(default_factory=Source)
    meetings: List[Meeting] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source": self.source.to_dict(),
            "meetings": [m.to_dict() for m in self.meetings],
            "warnings": list(self.warnings),
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Timetable":
        if not isinstance(data, dict):
            raise ValueError("timetable JSON 顶层必须是对象")
        return cls(
            schema_version=str(data.get("schema_version") or SCHEMA_VERSION),
            source=Source.from_dict(data.get("source") or {}),
            meetings=[Meeting.from_dict(m) for m in (data.get("meetings") or [])],
            warnings=list(data.get("warnings") or []),
        )

    @classmethod
    def from_json(cls, text: str) -> "Timetable":
        return cls.from_dict(json.loads(text))

    def sort(self) -> None:
        self.meetings.sort(
            key=lambda m: (m.weekday, m.start_period, m.course, m.location or "")
        )

    def merge_same(self) -> None:
        """把 (课程, 教师, 教室, 星期, 节次, 备注) 相同的条目合并周次。"""
        merged: Dict[tuple, Meeting] = {}
        for m in self.meetings:
            k = m.key()
            if k in merged:
                merged[k].weeks = merged[k].weeks.union(m.weeks)
                if m.extras:
                    for ek, ev in m.extras.items():
                        merged[k].extras.setdefault(ek, ev)
            else:
                merged[k] = Meeting(
                    course=m.course,
                    weekday=m.weekday,
                    start_period=m.start_period,
                    end_period=m.end_period,
                    weeks=Weeks(list(m.weeks.weeks), raw=m.weeks.raw),
                    teacher=m.teacher,
                    location=m.location,
                    note=m.note,
                    extras=dict(m.extras),
                )
        self.meetings = list(merged.values())
        self.sort()

    def validate(self) -> List[str]:
        problems: List[str] = []
        for i, m in enumerate(self.meetings):
            tag = f"meeting[{i}] {m.course!r}"
            if not m.course.strip():
                problems.append(f"{tag}: 课程名为空")
            if not 1 <= int(m.weekday) <= 7:
                problems.append(f"{tag}: 星期越界 {m.weekday}")
            if int(m.start_period) < 1 or int(m.end_period) < int(m.start_period):
                problems.append(f"{tag}: 节次非法 {m.start_period}-{m.end_period}")
            if not m.weeks.weeks:
                problems.append(f"{tag}: 周次为空")
        if not self.meetings:
            problems.append("meetings 为空：没有解析到任何课程")
        return problems

    def stats(self) -> Dict[str, Any]:
        weeks = sorted({w for m in self.meetings for w in m.weeks.weeks})
        return {
            "meetings": len(self.meetings),
            "courses": len({m.course for m in self.meetings}),
            "week_min": weeks[0] if weeks else None,
            "week_max": weeks[-1] if weeks else None,
            "term_start_date": self.source.term_start_date,
        }
