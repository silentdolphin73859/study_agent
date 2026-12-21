"""正方教务系统 旧版（WebForms）适配器（实验性）。

旧版页面为 ``xskbcx.aspx``，课表是服务端渲染的 HTML 表格，
因此用通用网格解析器（htmlschedule）做启发式提取。
"""
from __future__ import annotations

from typing import Optional

from ..errors import AuthError, ParseError
from ..normalize import term_start_date
from .base import Adapter, AdapterResult, base_url_of
from .htmlschedule import parse_week_grid


class ZfsoftOldAdapter(Adapter):
    """正方教务旧版（xskbcx.aspx）适配器——实验性，依赖页面结构。"""

    name = "zfsoft_old"
    vendor = "zfsoft_old"
    experimental = True
    description_text = "正方教务旧版 xskbcx.aspx（HTML 表格启发式解析）"

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        base = base_url_of(session, school)
        if not base:
            raise ParseError("缺少正方旧版教务域名")
        path = (school or {}).get("timetable_path") or "/xskbcx.aspx"
        url = base + path
        resp = http.get(
            url,
            headers={"Referer": base + "/xs_main.aspx"},
        )
        if resp.looks_like_login():
            raise AuthError(
                "正方旧版登录态无效或已过期",
                detail="请重新登录教务系统，复制一条课表页请求的 cURL",
            )
        if resp.status != 200:
            raise ParseError(f"课表页 HTTP {resp.status}")
        meetings, warnings = parse_week_grid(resp.text, self.default_weeks(school))
        term_start = self.resolve_term_start(school, term)
        if term_start is None:
            warnings.append(
                "正方旧版不提供学期起始日期，导出 ICS 需要 --term-start YYYY-MM-DD"
            )
        warnings.insert(0, "该适配器为 HTML 启发式解析，字段（教师/教室）可能有偏差，请人工抽查")
        return AdapterResult(
            meetings=meetings,
            term_start_date=term_start,
            warnings=warnings,
            meta={"url": url},
        )
