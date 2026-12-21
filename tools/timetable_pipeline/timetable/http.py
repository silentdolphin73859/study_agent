"""极简 HTTP 客户端（仅标准库）。

设计目标：
* 按 URL 动态生成 Cookie 头（支持按域/路径/secure 过滤）
* 小退避重试、限速、gzip 解压、GBK/UTF-8 自动解码
* 可替换为 ``FixtureHttp``（离线回放），便于测试与演示
"""
from __future__ import annotations

import gzip
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Union

from .errors import HttpStatusError, ParseError
from .session import Session

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
)


def _decode_body(raw: bytes, content_type: str) -> str:
    charset = ""
    for part in content_type.split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            charset = part.split("=", 1)[1].strip().strip("'\"")
            break
    candidates = [charset] if charset else []
    candidates += ["utf-8", "gb18030"]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass
class Response:
    status: int
    url: str
    headers: Dict[str, str]
    body: bytes

    @property
    def content_type(self) -> str:
        for k, v in self.headers.items():
            if k.lower() == "content-type":
                return v
        return ""

    @property
    def text(self) -> str:
        return _decode_body(self.body, self.content_type)

    def json(self) -> Any:
        text = self.text.strip()
        if not text:
            raise ParseError("响应为空，无法解析 JSON")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ParseError(f"响应不是合法 JSON（前 200 字符）：{text[:200]!r}") from exc

    def looks_like_login(self) -> bool:
        """登录失效的启发式判断。"""
        if self.status in (401, 403):
            return True
        low_url = self.url.lower()
        for marker in ("login", "passport", "authserver", "/cas/", "sso"):
            if marker in low_url:
                return True
        text = self.text[:4000].lower()
        for marker in ("统一身份认证", "用户登录", "请先登录", "重新登录", "loginform"):
            if marker.lower() in text:
                return True
        return False


class HttpClient:
    def __init__(
        self,
        session: Session,
        timeout: float = 30.0,
        retries: int = 2,
        retry_wait: float = 1.0,
        min_interval: float = 0.0,
        verbose: bool = False,
    ) -> None:
        self.session = session
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.retry_wait = retry_wait
        self.min_interval = min_interval
        self.verbose = verbose
        self._last_request_at = 0.0

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        wait = self.min_interval - (time.time() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)
        self._last_request_at = time.time()

    def request(
        self,
        method: str,
        url: str,
        params: Optional[Mapping[str, Any]] = None,
        data: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Response:
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            url = url + ("&" if "?" in url else "?") + query
        body: Optional[bytes] = None
        headers_out: Dict[str, str] = {}
        headers_out.update(self.session.header_map())
        if data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            headers_out.setdefault(
                "Content-Type", "application/x-www-form-urlencoded; charset=UTF-8"
            )
        elif json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers_out["Content-Type"] = "application/json; charset=UTF-8"
        if headers:
            headers_out.update({k: v for k, v in headers.items()})
        cookie = self.session.cookie_header(url)
        if cookie:
            headers_out["Cookie"] = cookie

        last_error: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            self._throttle()
            request = urllib.request.Request(
                url, data=body, headers=headers_out, method=method.upper()
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                    raw = resp.read()
                    resp_headers = {k: v for k, v in resp.headers.items()}
                    if resp_headers.get("Content-Encoding", "").lower() == "gzip":
                        raw = gzip.decompress(raw)
                    return Response(
                        status=int(resp.status),
                        url=resp.geturl(),
                        headers=resp_headers,
                        body=raw,
                    )
            except urllib.error.HTTPError as exc:
                raw = exc.read() if hasattr(exc, "read") else b""
                resp_headers = {k: v for k, v in (exc.headers or {}).items()}
                if 500 <= int(exc.code) < 600 and attempt < self.retries:
                    last_error = exc
                    time.sleep(self.retry_wait * (attempt + 1))
                    continue
                return Response(
                    status=int(exc.code),
                    url=str(exc.geturl() or url),
                    headers=resp_headers,
                    body=raw,
                )
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
                last_error = exc
                if attempt < self.retries:
                    time.sleep(self.retry_wait * (attempt + 1))
                    continue
                raise HttpStatusError(f"网络请求失败: {exc}") from exc
        raise HttpStatusError(f"网络请求失败: {last_error}")

    def get(
        self,
        url: str,
        params: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Response:
        return self.request("GET", url, params=params, headers=headers)

    def post(
        self,
        url: str,
        data: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Response:
        return self.request("POST", url, data=data, json_body=json_body, headers=headers)


class FixtureHttp:
    """离线回放客户端：把 URL 子串映射到本地响应文件/文本。

    用法（测试/演示）::

        FixtureHttp({"schedule/getStudentScheduleByXqh": "fixtures/hust_weeks.json"})
    """

    mode = "fixture"

    def __init__(self, routes: Mapping[str, Union[str, bytes, Dict[str, Any]]], base_dir: str = "") -> None:
        import os

        self.routes: Dict[str, Any] = {}
        for key, value in routes.items():
            if isinstance(value, dict):
                self.routes[key] = json.dumps(value, ensure_ascii=False).encode("utf-8")
            elif isinstance(value, bytes):
                self.routes[key] = value
            else:
                path = value
                if base_dir and not os.path.isabs(path):
                    path = os.path.join(base_dir, path)
                with open(path, "rb") as f:
                    self.routes[key] = f.read()
        self.requests: list = []

    def _match(self, url: str) -> bytes:
        for key, payload in self.routes.items():
            if key in url or url.endswith(key):
                return payload
        raise ParseError(f"FixtureHttp 没有匹配的响应: {url}")

    def request(self, method: str, url: str, params=None, data=None, json_body=None, headers=None) -> Response:
        self.requests.append({"method": method, "url": url, "data": data})
        body = self._match(url)
        return Response(status=200, url=url, headers={"Content-Type": "application/json; charset=utf-8"}, body=body)

    def get(self, url: str, params=None, headers=None) -> Response:
        return self.request("GET", url, params=params, headers=headers)

    def post(self, url: str, data=None, json_body=None, headers=None) -> Response:
        return self.request("POST", url, data=data, json_body=json_body, headers=headers)
