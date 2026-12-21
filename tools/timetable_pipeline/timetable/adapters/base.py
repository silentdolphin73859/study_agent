"""适配器基类与注册表。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from ..errors import NotImplementedVendor
from ..schema import Meeting


@dataclass
class AdapterResult:
    meetings: List[Meeting] = field(default_factory=list)
    term_start_date: Optional[date] = None
    warnings: List[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class Adapter:
    name: str = "base"
    vendor: str = "unknown"
    experimental: bool = False
    description_text: str = ""

    def description(self) -> str:
        return self.description_text or self.__doc__ or self.name

    def default_weeks(self, school: Optional[dict]) -> int:
        return int((school or {}).get("default_weeks") or 16)

    def resolve_term_start(self, school: Optional[dict], term: str) -> Optional[date]:
        """从学校配置里读取指定学期的第 1 周周一。"""
        from ..normalize import term_start_date

        if not school:
            return None
        starts = school.get("term_starts") or {}
        value = starts.get(term) if isinstance(starts, dict) else None
        if value:
            return term_start_date(value)
        value = school.get("term_start")
        return term_start_date(value) if value else None

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        raise NotImplementedVendor(
            f"适配器 {self.name!r} 尚未实现直接抓取",
            detail="可改用 import --format raw 导入课表 JSON，或 extract --har 从 HAR 自动提取",
        )


def base_url_of(session, school: Optional[dict]) -> str:
    base = ((school or {}).get("base_url") or "").rstrip("/")
    if base:
        return base
    return (getattr(session, "base_url", "") or "").rstrip("/")
