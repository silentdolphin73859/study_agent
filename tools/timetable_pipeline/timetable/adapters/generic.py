"""声明式通用适配器：不写代码，用学校 JSON 配置适配任意教务系统。

学校配置示例见 ``timetable/schools/example_generic.json``：:

    "generic": {
      "request": {
        "method": "POST",
        "path": "/jwglxt/kbcx/xskbcx_cxXsgrkb.html",
        "data": {"xnm": "{xnm}", "xqm": "{xqm}", "kzlx": "ck"}
      },
      "response": {
        "records": "kbList",
        "fields": {
          "course": "kcmc", "teacher": "xm", "location": "cdmc",
          "weekday": "xqj", "periods": "jcs", "weeks": "zcd"
        },
        "term_start_path": "xsxx.qsrq"
      }
    }

模板变量：``{term}`` ``{year}`` ``{semester}`` ``{semester_cn}``
``{xnm}`` ``{xqm}`` ``{xqh}`` ``{xn}`` ``{xq}``。
"""
from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List, Optional

from ..errors import AuthError, NotImplementedVendor, ParseError
from ..generic import (
    best_records_from_json,
    records_to_meetings,
    render_template,
    resolve_path,
    term_context,
)
from ..normalize import term_start_date
from ..schema import Meeting
from .base import Adapter, AdapterResult, base_url_of


class GenericAdapter(Adapter):
    """由学校 ``generic`` 配置驱动的通用适配器。"""

    name = "generic"
    vendor = "generic"
    description_text = "声明式通用适配器（配置 request/response 字段映射）"

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        school = school or {}
        config = school.get("generic") or {}
        if not config:
            raise NotImplementedVendor(
                "该学校未提供 generic 配置",
                detail=(
                    "可在 timetable/schools/<学校>.json 里加 generic 块（request + response.fields），"
                    "或直接用 `timetable extract --har 课表.har` 自动提取"
                ),
            )
        context = term_context(term)
        base = base_url_of(session, school)
        request_cfg = config.get("request") or {}
        path = str(request_cfg.get("path") or "")
        if not path:
            raise ParseError("generic.request.path 不能为空")
        url = render_template(path, context)
        if not str(url).lower().startswith(("http://", "https://")):
            if not base:
                raise ParseError("generic 配置需要学校 base_url 或会话中带域名")
            url = base.rstrip("/") + "/" + str(url).lstrip("/")
        method = str(request_cfg.get("method") or "GET").upper()
        params = render_template(request_cfg.get("params") or {}, context)
        data = render_template(request_cfg.get("data") or {}, context)
        headers = render_template(request_cfg.get("headers") or {}, context)

        if method == "POST":
            if params:
                url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
            resp = http.post(url, data=data or None, headers=headers or None)
        else:
            resp = http.get(url, params=params or None, headers=headers or None)
        if resp.looks_like_login():
            raise AuthError(
                f"登录态无效或已过期（{url}）",
                detail="请重新登录教务系统后复制新的 cURL/Cookie",
            )
        if resp.status != 200:
            raise ParseError(f"课表接口 HTTP {resp.status}（{url}）")
        payload = resp.json()

        response_cfg = config.get("response") or {}
        records_path = response_cfg.get("records")
        records: Optional[List[Dict[str, Any]]] = None
        info: Dict[str, Any] = {}
        if records_path:
            node = resolve_path(payload, str(records_path))
            if isinstance(node, list):
                records = [r for r in node if isinstance(r, dict)]
                info = {"path": str(records_path), "count": len(records)}
        if not records:
            records, info = best_records_from_json(payload)
        if not records:
            raise ParseError(
                "响应中没有找到课表记录数组",
                detail=(
                    "请在学校配置的 generic.response.records 里写明路径（如 kbList / data.list），"
                    "或改用 HAR 自动提取"
                ),
            )

        fields = response_cfg.get("fields") or {}
        meetings, warnings, stats = records_to_meetings(records, self.default_weeks(school), fields)

        term_start = None
        if config.get("term_start"):
            term_start = term_start_date(config["term_start"])
        elif (school.get("term_starts") or {}).get(term):
            term_start = term_start_date((school.get("term_starts") or {}).get(term))
        elif response_cfg.get("term_start_path"):
            raw = resolve_path(payload, str(response_cfg["term_start_path"]))
            if raw:
                try:
                    term_start = term_start_date(str(raw)[:10])
                except ParseError:
                    term_start = None

        meta = {"url": url, "records": stats.get("records", len(records))}
        meta.update(info)
        return AdapterResult(
            meetings=meetings,
            term_start_date=term_start,
            warnings=warnings,
            meta=meta,
        )
