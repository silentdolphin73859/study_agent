"""正方教务系统 新版（/jwglxt/）适配器。

接口（公开资料验证，常见于各高校）::

    POST <base>/jwglxt/kbcx/xskbcx_cxXsgrkb.html
    form: xnm=<学年>  xqm=<3|12|16>  kzlx=ck
    JSON: {"kbList":[{"kcmc","xm","cdmc","xqj","jcs","zcd","xqmc"...}], "xsxx":{...}}

其中 ``zcd`` 形如 ``1-16周`` / ``1-16周(单)`` / ``1-8周,10-16周``，
``xqj`` 为 1..7，``jcs`` 形如 ``1-2``。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from ..errors import AuthError, ParseError
from ..normalize import parse_periods, parse_weeks, parse_weekday, to_xnm_xqm
from ..schema import Meeting, Weeks
from .base import Adapter, AdapterResult, base_url_of


class ZfsoftNewAdapter(Adapter):
    """正方教务系统 新版（jwglxt）适配器。"""

    name = "zfsoft_new"
    vendor = "zfsoft_new"
    description_text = "正方教务新版 /jwglxt/kbcx/xskbcx_cxXsgrkb.html"

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        base = base_url_of(session, school)
        if not base:
            raise ParseError("缺少正方教务域名：请在 cURL 中带上 jwglxt 域名的请求")
        xnm, xqm = to_xnm_xqm(term)
        url = base + "/jwglxt/kbcx/xskbcx_cxXsgrkb.html"
        resp = http.post(
            url,
            data={"xnm": xnm, "xqm": xqm, "kzlx": "ck", "xsdm": ""},
            headers={
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": base + "/jwglxt/xtgl/index_initMenu.html",
            },
        )
        if resp.looks_like_login():
            raise AuthError(
                "正方教务登录态无效或已过期",
                detail="请重新登录教务系统，复制一条课表请求（xskbcx_cxXsgrkb.html）的 cURL",
            )
        if resp.status != 200:
            raise ParseError(f"正方课表接口 HTTP {resp.status}")
        payload = resp.json()
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        if not isinstance(payload, dict):
            raise ParseError("正方课表接口返回结构异常")
        kb_list = payload.get("kbList") or payload.get("kbList".lower()) or []
        warnings: List[str] = []
        meetings: Dict[tuple, Meeting] = {}
        for item in kb_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("kcmc") or "").strip()
            if not name:
                continue
            try:
                weekday = parse_weekday(item.get("xqj"))
            except ParseError:
                warnings.append(f"课程 {name!r} 的星期无法解析: {item.get('xqj')!r}")
                continue
            try:
                periods = parse_periods(item.get("jcs") or item.get("jc") or "")
            except ParseError:
                warnings.append(f"课程 {name!r} 的节次无法解析: {item.get('jcs')!r}")
                continue
            try:
                weeks = parse_weeks(item.get("zcd") or item.get("zcmc") or "", self.default_weeks(school))
            except ParseError as exc:
                warnings.append(f"课程 {name!r} 的周次无法解析: {exc.message}")
                continue
            teacher = str(item.get("xm") or item.get("jsxm") or "").strip() or None
            room = str(item.get("cdmc") or "").strip() or None
            note = str(item.get("xqmc") or "").strip() or None
            key = (name, teacher, room, weekday, periods[0], periods[1], note)
            if key not in meetings:
                meetings[key] = Meeting(
                    course=name,
                    weekday=weekday,
                    start_period=periods[0],
                    end_period=periods[1],
                    weeks=Weeks(list(weeks.weeks), raw=weeks.raw),
                    teacher=teacher,
                    location=room,
                    note=note,
                    extras={k: item[k] for k in ("kcbh", "jxbmc", "xf", "kcxz") if item.get(k)},
                )
            else:
                meetings[key].weeks = meetings[key].weeks.union(weeks)
        term_start = self.resolve_term_start(school, term)
        if term_start is None:
            warnings.append(
                "正方接口不返回学期第 1 周日期，导出 ICS 需要 --term-start YYYY-MM-DD"
                "（或在学校配置里写 term_starts）"
            )
        if not meetings:
            warnings.append("没有解析到课程：请确认学期（xnm/xqm）与登录态")
        return AdapterResult(
            meetings=list(meetings.values()),
            term_start_date=term_start,
            warnings=warnings,
            meta={"xnm": xnm, "xqm": xqm},
        )
