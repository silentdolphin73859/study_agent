"""An opt-in relay profile, separate from every pre-existing API credential."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
import secrets
from urllib.parse import urlsplit

from . import config

PROTOCOLS = {"chat": "/chat/completions", "responses": "/responses", "messages": "/messages"}
DEFAULT_SCOPES = ("console", "chat", "preview")
SCOPES = (*DEFAULT_SCOPES, "knowledge_links")
_SETTING = "CONSOLE_RELAY"
_LABELS = {"chat": "OpenAI Chat Completions", "responses": "OpenAI Responses", "messages": "Anthropic Messages"}


class RelayError(ValueError):
    """Only displayable messages, never raw headers, prompts or upstream bodies."""


def address(value: str, protocol: str = "auto") -> tuple[str, str]:
    """Return a canonical API root, including /v1, and any explicit protocol."""
    error = "请输入有效的 HTTPS 地址。本机服务也可用 http://127.0.0.1:端口。不要附带密钥、查询参数或片段。"
    if not isinstance(value, str) or not value.strip():
        raise RelayError("请填写中转站地址。")
    value = value.strip().rstrip("/")
    if len(value) > 2048 or re.search(r'[\x00-\x20\x7f\\?#@%]', value):
        raise RelayError(error)
    try:
        u = urlsplit(value)
        host, port = u.hostname, u.port
    except ValueError:
        raise RelayError(error) from None
    local = host in {"localhost", "127.0.0.1", "::1"}
    if (not host or not value.isascii() or u.username is not None or not u.netloc
            or u.netloc.endswith(":") or port == 0
            or (u.scheme != "https" and not (u.scheme == "http" and local))
            or (host != "::1" and not re.fullmatch(r"[A-Za-z0-9.-]+", host))
            or not re.fullmatch(r"[/A-Za-z0-9._~:+-]*", u.path)
            or "//" in u.path or any(p in (".", "..") for p in u.path.split("/"))
            or re.search(r"(?i)/(?:sk-|ghp_|github_pat_)[^/]+", u.path)):
        raise RelayError(error)
    if local and port == 1037:
        raise RelayError("这里应填模型服务地址，不能填看板自己的 1037 端口。")
    path = u.path
    explicit = ""
    for name, suffix in {**PROTOCOLS, "models": "/models"}.items():
        if path.endswith(suffix):
            path = path[:-len(suffix)]
            explicit = name if name in PROTOCOLS else ""
            break
    if explicit and protocol not in ("auto", explicit):
        raise RelayError("完整接口地址和所选协议不一致，请切换协议或只填写根地址。")
    if not explicit and not re.search(r"/v\d+(?:\.\d+)?$", path):
        path += "/v1"
    if (protocol == "messages" or explicit == "messages") and not path.endswith("/v1"):
        raise RelayError("Messages 接口需使用 /v1/messages，或只填写服务根地址。")
    return f"{u.scheme}://{u.netloc.lower()}{path}", explicit


def _configured_address(base, protocol):
    # An unversioned full endpoint must not gain a /v1 when it is reloaded.
    if not base or protocol not in PROTOCOLS or re.search(r"/v\d+(?:\.\d+)?$", base):
        return base
    return base + PROTOCOLS[protocol]


def _model(value, *, optional=False):
    if not isinstance(value, str) or len(value) > 240 or re.search(r'[\s\\?#<>"\x00-\x1f\x7f]', value.strip()):
        raise RelayError("请填写中转站提供的模型 ID，不要包含空格或网址。")
    value = value.strip()
    if not optional and not value:
        raise RelayError("请填写或选择模型 ID。")
    if "://" in value or value.startswith(("sk-", "Bearer ")):
        raise RelayError("模型 ID 不能是网址或密钥。")
    return value


def _int(value, lo, hi, label):
    if not re.fullmatch(r"[0-9]{1,9}", str(value)) or not lo <= int(value) <= hi:
        raise RelayError(f"{label}应为 {lo} 到 {hi} 之间的整数。")
    return int(value)


@dataclass(frozen=True)
class Profile:
    base: str
    protocol: str
    model: str
    key: str = field(repr=False)
    worker: str = ""
    images: bool = False
    completion_tokens: bool = False
    effort: str = ""
    context: int = 131072
    limit: int = 0
    scopes: tuple[str, ...] = DEFAULT_SCOPES
    revision: str = ""

    @property
    def url(self):
        return self.base + PROTOCOLS[self.protocol]

    @property
    def console_base(self):
        return self.base.removesuffix("/v1") if self.protocol == "messages" else self.base

    @property
    def output(self):
        # The Messages API requires a positive max_tokens.
        return self.limit or (min(self.context // 2, 16384) if self.protocol == "messages" else 0)

    def public(self):
        address_value = _configured_address(self.base, self.protocol)
        return dict(base=address_value, protocol=self.protocol, model=self.model, worker=self.worker,
                    images=self.images, completion_tokens=self.completion_tokens, effort=self.effort, context=self.context, limit=self.limit,
                    scopes=list(self.scopes), has_key=bool(self.key), revision=self.revision)


def _stored():
    config._ensure_loaded()
    v = config._SETTINGS.get(_SETTING)
    return v if isinstance(v, dict) else {}


def public():
    with config._SETTINGS_LOCK:
        saved = _stored()
        return dict(enabled=saved.get("enabled") is True, **{
            k: saved.get(k, default) for k, default in
            Profile("", "auto", "", "").public().items() if k != "has_key"
        }, has_key=bool(saved.get("key") and saved.get("key_for") == saved.get("base")))


def _profile(data, saved, *, purpose):
    protocol = data.get("protocol", "auto")
    if not isinstance(protocol, str) or protocol not in ("auto", *PROTOCOLS):
        raise RelayError("请选择支持的接口协议。")
    base, explicit = address(data.get("base"), protocol)
    protocol = explicit or protocol
    destination = _configured_address(base, protocol)
    key = data.get("key", "")
    if not isinstance(key, str):
        raise RelayError("请检查密钥。")
    key = key.strip()
    if not key:
        if saved.get("key_for") != destination and saved.get("key"):
            raise RelayError("地址已更换，请为新地址重新输入密钥。旧密钥不会转发。")
        key = saved.get("key", "")
    if not key:
        raise RelayError("请填写中转站自己的 API 密钥。")
    if not re.fullmatch(r"[\x21-\x7e]{1,4096}", key):
        raise RelayError("密钥应只包含密钥本身，请去掉 Bearer 前缀、空格和换行。")
    public_fields = (base, data.get("model"), data.get("worker"))
    if any(isinstance(v, str) and (key == v.strip() or len(key) >= 8 and key in v) for v in public_fields):
        raise RelayError("请勿在地址或模型名中填写密钥。")
    if purpose == "models":
        return Profile(base, protocol, "", key)
    if protocol == "auto" and purpose == "save":
        raise RelayError("请先检测协议，或手动选择中转站支持的协议。")
    scopes = data.get("scopes", list(DEFAULT_SCOPES))
    if not isinstance(scopes, list) or not scopes or any(v not in SCOPES for v in scopes):
        raise RelayError("请至少选择一项使用中转站的功能。")
    effort = data.get("effort", "")
    if effort not in ("", "low", "medium", "high"):
        raise RelayError("推理档位无效。")
    context = _int(data.get("context", 131072), 8192, 4194304, "上下文长度")
    limit = _int(data.get("limit", 0), 0, context - 1024, "最大输出")
    if limit and limit < 256:
        raise RelayError("最大输出请填 0 或至少 256。")
    return Profile(base, protocol, _model(data.get("model", "")), key,
                   worker=_model(data.get("worker", ""), optional=True),
                   images=data.get("images") is True, effort=effort,
                   completion_tokens=data.get("completion_tokens") is True,
                   context=context, limit=limit, scopes=tuple(scopes))


def active(scope):
    if scope not in SCOPES:
        return None
    with config._SETTINGS_LOCK:
        saved = _stored()
        if saved.get("enabled") is not True or scope not in saved.get("scopes", DEFAULT_SCOPES):
            return None
        # Saved keys can be used only with the destination they were saved for.
        if not saved.get("key") or not saved.get("revision") or saved.get("key_for") != saved.get("base"):
            raise RelayError("中转站密钥与地址不匹配，请在设置中重新保存。")
        return replace(_profile(dict(saved, key=""), saved, purpose="save"),
                       revision=saved["revision"])


def for_request(scope, ctx):
    if ctx is not None:
        revision = getattr(ctx, "relay_revision", "")
        if not revision:
            return None
        profile = active(scope)
        if not profile or revision != profile.revision:
            raise RelayError("中转站设置在任务期间已更改，请重新发起本次请求。")
        return profile
    return active(scope)


def apply(action, data):
    if not isinstance(data, dict):
        raise RelayError("无效的中转站设置。")
    with config._SETTINGS_LOCK:
        saved = _stored()
        if data.get("revision", "") != saved.get("revision", ""):
            raise RelayError("中转站配置已更新，请重新打开设置。")
        if action in ("save", "disable", "clear"):
            current = dict(config._SETTINGS)
            if action == "clear":
                current.pop(_SETTING, None)
            elif action == "disable":
                if saved:
                    current[_SETTING] = dict(saved, enabled=False, revision=secrets.token_hex(12))
            else:
                profile = _profile(data, saved, purpose=action)
                values = profile.public()
                current[_SETTING] = dict(values, enabled=True, key=profile.key,
                                         key_for=values["base"], revision=secrets.token_hex(12))
            config._write_settings_file(current)
            config._ensure_loaded(force=True)
            return {"relay": public()}
        if action not in ("models", "test"):
            raise RelayError("未知的中转站操作。")
        profile = _profile(data, saved, purpose=action)
    # Never hold the settings lock across a network request.
    from . import relay_http
    return relay_http.models(profile) if action == "models" else relay_http.probe(profile)
