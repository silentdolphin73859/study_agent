"""强智科技教务系统（/jsxsd/）适配器（实验性）。

接口（公开资料验证）::

    POST <base>/jsxsd/xskb/xskb_list.do
    form: xn=<学年>  xq=<1|2|3>  kzlx=ck
    响应为 HTML 表格（周课表），多门课程以虚线分隔。
"""
from __future__ import annotations

from typing import Optional

from ..errors import AuthError, ParseError
from ..normalize import to_xn_xq
from .base import Adapter, AdapterResult, base_url_of
from .htmlschedule import parse_week_grid


class QiangzhiAdapter(Adapter):
    """强智教务（jsxsd）适配器——实验性，依赖默认课表模板。"""

    name = "qiangzhi"
    vendor = "qiangzhi"
    experimental = True
    description_text = "强智教务 /jsxsd/xskb/xskb_list.do（HTML 表格）"

    def fetch(self, http, session, school: Optional[dict], term: str) -> AdapterResult:
        base = base_url_of(session, school)
        if not base:
            raise ParseError("缺少强智教务域名")
        xn, xq = to_xn_xq(term)
        url = base + "/jsxsd/xskb/xskb_list.do"
        resp = http.post(
            url,
            data={"xn": xn, "xq": xq, "kzlx": "ck"},
            headers={
                "Referer": base + "/jsxsd/framework/xsMain.jsp",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        if resp.looks_like_login():
            raise AuthError(
                "强智教务登录态无效或已过期",
                detail="请重新登录教务系统，复制一条课表请求（xskb_list.do）的 cURL",
            )
        if resp.status != 200:
            raise ParseError(f"强智课表接口 HTTP {resp.status}")
        meetings, warnings = parse_week_grid(resp.text, self.default_weeks(school))
        term_start = self.resolve_term_start(school, term)
        if term_start is None:
            warnings.append(
                "强智接口不提供学期起始日期，导出 ICS 需要 --term-start YYYY-MM-DD"
            )
        warnings.insert(0, "该适配器为 HTML 启发式解析，字段（教师/教室）可能有偏差，请人工抽查")
        return AdapterResult(
            meetings=meetings,
            term_start_date=term_start,
            warnings=warnings,
            meta={"xn": xn, "xq": xq},
        )
