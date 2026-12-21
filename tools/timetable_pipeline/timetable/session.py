"""会话接入层（Bring Your Own Session）。

支持把浏览器里"已登录"的请求转换成可重放的会话，不再重复实现登录
（验证码 / 滑块 / 2FA / 扫码登录都不碰）：

* ``parse_curl``   —— DevTools "Copy as cURL (bash)" 文本
* ``parse_har``    —— DevTools 导出的 HAR（取第一条带 Cookie 的请求）
* ``parse_cookie`` —— 只给 ``Cookie:`` 请求头字符串
* ``parse_netscape`` —— Netscape cookies.txt

注意：Cookie 是敏感凭证。本模块只在内存中持有；CLI 默认不落盘，
``--save-session`` 需要用户显式开启且会提示风险。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlparse

from .errors import ParseError


@dataclass
class Cookie:
    name: str
    value: str
    domain: Optional[str] = None
    path: str = "/"
    secure: bool = False

    def matches(self, host: str, scheme: str) -> bool:
        if self.secure and scheme != "https":
            return False
        if not self.domain:
            return True
        d = self.domain.lstrip(".").lower()
        host = host.lower()
        return host == d or host.endswith("." + d)


@dataclass
class Session:
    cookies: List[Cookie] = field(default_factory=list)
    headers: Dict[str, str] = field(default_factory=dict)
    base_url: str = ""
    source: str = ""  # curl | har | cookie | netscape

    def host(self) -> str:
        return (urlparse(self.base_url).hostname or "").lower()

    def cookie_header(self, url: str) -> str:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        scheme = (parsed.scheme or "https").lower()
        parts: List[str] = []
        seen = set()
        for c in self.cookies:
            if c.name in seen:
                continue
            if c.matches(host, scheme):
                parts.append(f"{c.name}={c.value}")
                seen.add(c.name)
        return "; ".join(parts)

    def header_map(self) -> Dict[str, str]:
        """默认请求头（不含 Cookie，Cookie 按 URL 动态生成）。"""
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
            ),
            "Accept": "application/json, text/plain, text/html, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        lowered = {k.lower() for k in headers}
        for k, v in self.headers.items():
            if k.lower() in lowered or k.lower() == "cookie":
                continue
            headers[k] = v
        return headers

    def summary(self) -> Dict[str, object]:
        return {
            "source": self.source,
            "base_url": self.base_url,
            "host": self.host(),
            "cookie_count": len(self.cookies),
            "cookie_names": sorted({c.name for c in self.cookies}),
            "cookie_chars": sum(len(c.name) + len(c.value) for c in self.cookies),
            "header_names": sorted(self.headers.keys()),
        }


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _parse_cookie_string(text: str) -> List[Cookie]:
    cookies: List[Cookie] = []
    for part in str(text or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        cookies.append(Cookie(name=name, value=value.strip()))
    return cookies


def _base_url_of(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _ansic_decode(text: str) -> str:
    """解码 bash ``$'...'`` 中的 ANSI-C 转义（\\uXXXX / \\xXX / \\n / \\t / \\' 等）。"""
    pattern = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})|\\(.)")

    def repl(match: re.Match) -> str:
        if match.group(1):
            return chr(int(match.group(1), 16))
        if match.group(2):
            return chr(int(match.group(2), 16))
        ch = match.group(3)
        return {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}.get(ch, ch)

    return pattern.sub(repl, text)


def _quoted_value(match: re.Match) -> str:
    """从 «可选 $ + 单/双引号» 匹配里取出值，并处理 ANSI-C 转义。"""
    ansi = match.group(1) == "$"
    raw = match.group(3) if match.group(3) is not None else match.group(4)
    return _ansic_decode(raw or "") if ansi else (raw or "")


def parse_curl(text: str) -> Session:
    """解析 Copy as cURL (bash) 文本（支持 ``$'...'`` ANSI-C 引号）。"""
    if not text or "curl" not in text:
        raise ParseError("cURL 文本为空或不含 curl 命令")
    # 续行符
    text = re.sub(r"\\\r?\n", " ", text)
    text = text.replace("\r", " ").replace("\n", " ")

    url = ""
    m = re.search(r"--url\s+(\$?)('([^']*)'|\"([^\"]*)\"|(\S+))", text)
    if m:
        if m.group(3) is not None or m.group(4) is not None:
            url = _ansic_decode(m.group(3)) if m.group(1) == "$" and m.group(3) is not None else (m.group(3) or m.group(4) or "")
        else:
            url = m.group(5) or ""
    if not url:
        m = re.search(r"curl\s+(?:[^'\"\s]+\s+)*('([^']*)'|\"([^\"]*)\"|(\S+))", text)
        if m:
            core = m.group(2) or m.group(3) or m.group(4) or ""
            if core.startswith(("http://", "https://")):
                url = core
    if not url:
        raise ParseError("cURL 文本中找不到 URL")

    headers: Dict[str, str] = {}
    for hm in re.finditer(r"(?:-H|--header)\s+(\$?)('([^']*)'|\"([^\"]*)\")", text):
        raw = _quoted_value(hm)
        if not raw or ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        headers[key.strip()] = value.strip()

    user_agent = ""
    um = re.search(r"(?:-A|--user-agent)\s+(\$?)('([^']*)'|\"([^\"]*)\")", text)
    if um:
        user_agent = _quoted_value(um)

    cookies: List[Cookie] = []
    bm = re.search(r"(?:-b|--cookie)\s+(\$?)('([^']*)'|\"([^\"]*)\")", text)
    if bm:
        raw = _quoted_value(bm)
        if raw and os.path.isfile(raw):
            cookies = parse_netscape(raw).cookies
        else:
            cookies = _parse_cookie_string(raw)
    header_cookie = None
    for k, v in list(headers.items()):
        if k.lower() == "cookie":
            header_cookie = v
            del headers[k]
    if header_cookie:
        cookies = _parse_cookie_string(header_cookie) + cookies

    if user_agent:
        headers["User-Agent"] = user_agent
    base = _base_url_of(url)
    return Session(cookies=cookies, headers=headers, base_url=base, source="curl")


def parse_har(data) -> Session:
    """解析 DevTools 导出的 HAR。取第一条带 Cookie 的请求。"""
    if isinstance(data, str):
        data = json.loads(data)
    entries = (((data or {}).get("log") or {}).get("entries") or [])
    if not entries:
        raise ParseError("HAR 中没有 entries")
    chosen = None
    for entry in entries:
        request = entry.get("request") or {}
        cookies = request.get("cookies") or []
        header_cookie = None
        for h in request.get("headers") or []:
            if str(h.get("name", "")).lower() == "cookie":
                header_cookie = h.get("value")
                break
        if cookies or header_cookie:
            chosen = (request, cookies, header_cookie)
            break
    if chosen is None:
        raise ParseError("HAR 中没有任何带 Cookie 的请求（请在登录状态下重新导出）")
    request, cookies, header_cookie = chosen
    parsed_cookies = [
        Cookie(
            name=str(c.get("name") or ""),
            value=str(c.get("value") or ""),
            domain=c.get("domain"),
            path=c.get("path") or "/",
            secure=bool(c.get("secure")),
        )
        for c in cookies
        if c.get("name")
    ]
    if not parsed_cookies and header_cookie:
        parsed_cookies = _parse_cookie_string(header_cookie)
    headers: Dict[str, str] = {}
    for h in request.get("headers") or []:
        name = str(h.get("name") or "")
        if name.lower() == "cookie":
            continue
        headers[name] = str(h.get("value") or "")
    url = str(request.get("url") or "")
    return Session(
        cookies=parsed_cookies,
        headers=headers,
        base_url=_base_url_of(url),
        source="har",
    )


def parse_cookie(text: str, base_url: str = "") -> Session:
    """只给 Cookie 字符串时的入口。"""
    cookies = _parse_cookie_string(text)
    if not cookies:
        raise ParseError("Cookie 字符串为空或格式不正确")
    return Session(cookies=cookies, headers={}, base_url=base_url, source="cookie")


def parse_netscape(path: str) -> Session:
    """解析 Netscape cookies.txt。"""
    if not os.path.isfile(path):
        raise ParseError(f"找不到 Netscape cookie 文件: {path}")
    cookies: List[Cookie] = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip("\n")
            if not line or line.startswith("#") and not line.startswith("#HttpOnly_"):
                continue
            line = line.replace("#HttpOnly_", "", 1)
            fields = line.split("\t")
            if len(fields) < 7:
                continue
            domain, _flag, path_, secure, _expiry, name, value = fields[:7]
            cookies.append(
                Cookie(
                    name=name,
                    value=value,
                    domain=domain.lstrip(".") or None,
                    path=path_ or "/",
                    secure=str(secure).upper() == "TRUE",
                )
            )
    if not cookies:
        raise ParseError(f"Netscape cookie 文件中没有有效条目: {path}")
    return Session(cookies=cookies, headers={}, base_url="", source="netscape")


def load_session(path: str) -> Session:
    """按扩展名/内容自动识别会话文件格式。"""
    if not path:
        raise ParseError("缺少会话文件路径")
    if not os.path.isfile(path):
        raise ParseError(f"找不到会话文件: {path}")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    stripped = text.lstrip()
    if stripped.startswith("{"):
        return parse_har(text)
    if "curl " in text:
        return parse_curl(text)
    if "\t" in text and len([l for l in text.splitlines() if len(l.split("\t")) >= 7]) >= 1:
        return parse_netscape(path)
    return parse_cookie(text)


def redact_session(session: Session) -> Dict[str, object]:
    return session.summary()
