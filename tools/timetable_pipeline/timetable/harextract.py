"""从 HAR（浏览器 DevTools 导出的 HTTP 存档）中自动提取课表。

这是「任意学校」最通用的路径：用户只要在课表页面刷新一次并导出 HAR，
不需要知道接口名、也不需要 Cookie；工具会扫描所有响应，
自动找出「最像课表记录数组」的 JSON 并按字段别名归一化。
"""
from __future__ import annotations

import base64
import json
from typing import Any, Dict, List, Optional, Tuple

from .adapters.base import AdapterResult
from .adapters.hust_hub import HustHubAdapter, looks_like_hust_payload
from .errors import ParseError
from .generic import best_records_from_json, records_to_meetings


def load_har(data: Any) -> Dict[str, Any]:
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8", errors="replace")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ParseError(f"HAR 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict) or "log" not in data:
        raise ParseError(
            "不是浏览器导出的 HAR 文件",
            detail="请在 DevTools → Network 面板右键 → Save all as HAR with content",
        )
    return data


def _entries(har: Dict[str, Any]) -> List[Dict[str, Any]]:
    entries = ((har.get("log") or {}).get("entries")) or []
    return [e for e in entries if isinstance(e, dict)]


def _response_json(entry: Dict[str, Any]) -> Optional[Any]:
    response = entry.get("response") or {}
    content = response.get("content") or {}
    text = content.get("text")
    if not text:
        return None
    if str(content.get("encoding") or "").lower() == "base64":
        try:
            text = base64.b64decode(text).decode("utf-8", errors="replace")
        except Exception:
            return None
    stripped = str(text).lstrip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def extract_from_har(har: Any, default_weeks: int = 16) -> AdapterResult:
    """扫描 HAR 的所有 JSON 响应，选出最像课表的那一个并解析。

    优先识别 HUST 的「周列表」结构（整学期），其次用通用记录数组提取。
    """
    data = load_har(har)
    best_hust = None  # (meta, AdapterResult)
    best_generic = None  # (score, records, meta)
    for entry in _entries(data):
        payload = _response_json(entry)
        if payload is None:
            continue
        url = str(((entry.get("request") or {}).get("url")) or "")
        method = str(((entry.get("request") or {}).get("method")) or "GET")
        if looks_like_hust_payload(payload):
            try:
                result = HustHubAdapter().parse_payload(payload)
            except ParseError:
                result = None
            if result is not None and result.meetings:
                if best_hust is None or len(result.meetings) > len(best_hust[1].meetings):
                    best_hust = (
                        {"kind": "hust", "url": url, "method": method,
                         "records": len(result.meetings)},
                        result,
                    )
            continue
        records, info = best_records_from_json(payload)
        if not records:
            continue
        score = int(info.get("score") or 0)
        candidate_meta = dict(info)
        candidate_meta.update({"kind": "generic", "url": url, "method": method})
        if best_generic is None or score > best_generic[0]:
            best_generic = (score, records, candidate_meta)

    if best_hust is not None:
        meta, result = best_hust
        result.meta.update(meta)
        return result
    if best_generic is None:
        raise ParseError(
            "HAR 里没有找到课表数据",
            detail=(
                "请确认：① 导出 HAR 前在课表页面点过「刷新」；② 导出时勾选包含响应内容；"
                "③ 如果课表是 HTML 表格而非 JSON，可改用学校配置（generic）或联系维护者加适配器"
            ),
        )
    score, records, meta = best_generic
    meetings, warnings, stats = records_to_meetings(records, default_weeks)
    meta = dict(meta)
    meta.update(stats)
    return AdapterResult(meetings=meetings, warnings=warnings, meta=meta)
