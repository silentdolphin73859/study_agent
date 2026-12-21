"""系统识别与学校注册表。

识别优先级：
1. 用户显式 ``--school ID``
2. 会话 URL / 请求 URL 的模式匹配（域名 + 路径指纹）
3. 学校注册表中的 ``domains`` 匹配
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urlparse

from .errors import DetectError

# (vendor, adapter, patterns, 说明)
VENDOR_RULES = [
    ("hust_hub", "hust_hub", [r"hubs?\.hust\.edu\.cn", r"getStudentScheduleByXqh"],
     "华中科技大学 HUB 教学信息服务平台（/schedule/getStudentScheduleByXqh）"),
    ("zfsoft_new", "zfsoft_new", [r"/jwglxt/", r"jwglxt", r"xskbcx_cxXsgrkb", r"xskbcx_cxXsKb"],
     "正方教务系统 新版（/jwglxt/）"),
    ("zfsoft_old", "zfsoft_old", [r"default2\.aspx", r"xskbcx\.aspx", r"/xtgl/"],
     "正方教务系统 旧版（WebForms）"),
    ("qiangzhi", "qiangzhi", [r"/jsxsd/", r"jsxsd", r"xskb_list\.do"],
     "强智教务系统（/jsxsd/）"),
    ("smartcourse", "smartcourse", [r"smartcourse", r"fanya", r"chaoxing"],
     "超星/泛雅课程平台（课表板块数据来自教务系统）"),
]


@dataclass
class Detection:
    vendor: str = "unknown"
    adapter: str = ""
    confidence: float = 0.0
    evidence: Dict[str, object] = field(default_factory=dict)
    description: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "vendor": self.vendor,
            "adapter": self.adapter,
            "confidence": round(self.confidence, 2),
            "description": self.description,
            "evidence": self.evidence,
        }


def _pattern_matches(pattern: str, text: str) -> bool:
    try:
        return re.search(pattern, text, re.IGNORECASE) is not None
    except re.error:
        return pattern.lower() in (text or "").lower()


def detect_vendor(url: str) -> Detection:
    text = str(url or "")
    if not text:
        return Detection(evidence={"url": ""})
    for vendor, adapter, patterns, desc in VENDOR_RULES:
        for pattern in patterns:
            if _pattern_matches(pattern, text):
                return Detection(
                    vendor=vendor,
                    adapter=adapter,
                    confidence=0.9,
                    description=desc,
                    evidence={"url": text, "pattern": pattern},
                )
    return Detection(evidence={"url": text})


def detect_session(session, url_hint: str = "") -> Detection:
    for candidate in (url_hint, getattr(session, "base_url", "") or ""):
        det = detect_vendor(candidate)
        if det.vendor != "unknown":
            return det
    host = ""
    try:
        host = urlparse(getattr(session, "base_url", "") or "").hostname or ""
    except ValueError:
        host = ""
    for vendor, adapter, patterns, desc in VENDOR_RULES:
        for pattern in patterns:
            if _pattern_matches(pattern, host):
                return Detection(
                    vendor=vendor,
                    adapter=adapter,
                    confidence=0.7,
                    description=desc,
                    evidence={"host": host, "pattern": pattern},
                )
    return Detection(evidence={"host": host})


def load_schools(schools_dir: str) -> Dict[str, dict]:
    if not schools_dir or not os.path.isdir(schools_dir):
        return {}
    schools: Dict[str, dict] = {}
    for name in sorted(os.listdir(schools_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(schools_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        for school in data if isinstance(data, list) else [data]:
            if isinstance(school, dict) and school.get("id"):
                schools[school["id"]] = school
    return schools


def resolve_school(
    session,
    schools: Dict[str, dict],
    school_id: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Optional[dict]:
    if school_id:
        if school_id not in schools:
            raise DetectError(
                f"未知学校: {school_id!r}",
                detail="可用学校: " + ", ".join(sorted(schools.keys())),
            )
        return dict(schools[school_id])

    url = base_url or getattr(session, "base_url", "") or ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        host = ""

    for school in schools.values():
        domains: List[str] = list(school.get("domains") or [])
        if school.get("domain"):
            domains.append(school["domain"])
        for domain in domains:
            domain = str(domain).lstrip(".").lower()
            if domain and (host == domain or host.endswith("." + domain)):
                return dict(school)
    return None


def default_schools_dir(package_root: Optional[str] = None) -> str:
    root = package_root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "timetable", "schools")
