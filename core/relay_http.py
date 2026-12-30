"""Protocol adapters for dashboard text requests and user-initiated relay checks."""
from __future__ import annotations

from dataclasses import replace
import http.client
import json
import time
import urllib.error
import urllib.request

from .pipeline_runtime import model_http
from .relay import PROTOCOLS, RelayError, _LABELS, _model


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class _Status(RelayError):
    def __init__(self, code, *, details=b""):
        self.code = code
        self.tools = b"tool" in details or b"function" in details
        self.needs_completion_limit = b"max_completion_tokens" in details and b"max_tokens" in details
        hint = {
            400: "请求参数不兼容，请核对协议、模型及输出上限。",
            401: "密钥验证失败，请检查中转站密钥和协议。",
            402: "当前账号余额或额度不足。",
            403: "中转站拒绝访问，请检查密钥权限和可用模型。",
            404: "未找到接口或模型，请检查地址、协议和模型 ID。",
            405: "接口不接受此请求方式，请检查协议和地址。",
            413: "请求太长，请缩小输入或选择支持更长上下文的模型。",
            415: "接口不支持此请求格式。",
            422: "中转站未接受请求参数，请核对协议及模型。",
            429: "触发限流或额度不足，请稍后再试。",
        }.get(code, "请检查中转站服务状态。")
        if 300 <= code < 400:
            hint = "中转站返回重定向。为保护密钥，请直接填写最终接口地址。"
        super().__init__(f"中转站 HTTP {code}，{hint}")


def _open(p, payload, timeout):
    url = p.url if payload is not None else p.base + "/models"
    headers = {"Accept": "application/json", "User-Agent": "StudyAgent/1"}
    if p.protocol == "messages":
        headers.update({"x-api-key": p.key, "anthropic-version": "2023-06-01"})
    else:
        headers["Authorization"] = "Bearer " + p.key
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        if payload.get("stream"):
            headers["Accept"] = "text/event-stream"
        body = json.dumps(payload, ensure_ascii=False).encode()
    request = urllib.request.Request(url, data=body, headers=headers)
    handlers = [_NoRedirect()]
    if model_http.route(url) == "direct" or request.host.split(":")[0] in ("localhost", "127.0.0.1") or request.host.startswith("[::1]"):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        return urllib.request.build_opener(*handlers).open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        with exc:
            details = exc.read(8192).lower() if exc.code in (400, 422) else b""
        raise _Status(exc.code, details=details) from None
    except (OSError, http.client.HTTPException):
        raise RelayError("暂时无法连接中转站。请检查网络、地址和 HTTPS 证书。请求未自动重发。") from None


def _read_json(data):
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        raise RelayError("接口没有返回有效 JSON，请确认填写的是 API 地址而非网站首页。") from None


def models(p):
    try:
        with _open(p, None, 12) as response:
            result = _read_json(response.read(4_000_000))
    except (OSError, http.client.HTTPException):
        raise RelayError("读取模型列表中断，也可以手动填写模型 ID。") from None
    records = result.get("data", result.get("models")) if isinstance(result, dict) else result
    ids = set()
    if isinstance(records, list):
        for entry in records:
            try:
                ident = _model(entry.get("id") if isinstance(entry, dict) else entry)
                if p.key not in ident:
                    ids.add(ident)
            except RelayError:
                continue
    if not ids:
        raise RelayError("中转站没有提供可用的模型列表，请手动填写模型 ID。")
    return {"models": sorted(ids)[:3000]}


def _payload(p, messages, stream, *, probe=False, tool=False, cap=0):
    system, history = [], []
    for m in messages:
        role, value = m.get("role"), m.get("content")
        if role in ("system", "developer"):
            system.append(str(value))
        elif role in ("user", "assistant"):
            history.append({"role": role, "content": value})
    body = {"model": p.model, "stream": stream}
    instructions = "\n\n".join(system)
    limit = 256 if probe else cap or p.output
    test_tool = {"name": "check_relay", "description": "Connectivity test only.",
                 "parameters": {"type": "object", "properties": {"value": {"type": "string"}},
                                "required": ["value"]}}
    if p.protocol == "messages":
        body.update(messages=history, max_tokens=limit)
        if instructions:
            body["system"] = instructions
        if tool:
            body["tools"] = [{"name": test_tool["name"], "description": test_tool["description"],
                              "input_schema": test_tool["parameters"]}]
    elif p.protocol == "responses":
        body.update(input=history, store=False)
        if instructions:
            body["instructions"] = instructions
        if limit:
            body["max_output_tokens"] = limit
        if p.effort:
            body["reasoning"] = {"effort": p.effort}
        if tool:
            body["tools"] = [{"type": "function", **test_tool}]
    else:
        body["messages"] = messages
        if limit:
            body["max_completion_tokens" if p.completion_tokens else "max_tokens"] = limit
        if p.effort:
            body["reasoning_effort"] = p.effort
        if tool:
            body["tools"] = [{"type": "function", "function": test_tool}]
    return body


def _events(resp):
    """Accept normal JSON and SSE, including JSON returned despite stream=true."""
    if "text/event-stream" not in resp.headers.get("Content-Type", "").lower():
        yield _read_json(resp.read(32_000_000)), False
        return
    data = []
    for line in resp:
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            chunk = b"\n".join(data)
            data.clear()
            if chunk.strip() == b"[DONE]":
                yield {"_done": True}, True
                return
            yield _read_json(chunk), True
    if data:
        chunk = b"\n".join(data)
        yield ({"_done": True} if chunk.strip() == b"[DONE]" else _read_json(chunk)), True


def _parts(protocol, event, streaming):
    """Extract only public text, usage, finish state and the synthetic test tool."""
    if not isinstance(event, dict):
        raise RelayError("接口响应格式不正确。")
    kind = event.get("type", "")
    obj = event.get("response") or event
    if kind in ("error", "response.failed", "response.incomplete") or obj.get("error") or obj.get("status") in ("failed", "incomplete"):
        raise RelayError("中转站返回错误或输出不完整，请核对模型与上下文限制。")
    usage = obj.get("usage") or {}
    done = event.get("_done", False) or not streaming
    text, tool = "", False
    if protocol == "chat":
        for choice in event.get("choices") or []:
            part = choice.get("delta") or choice.get("message") or {}
            text += part.get("content") or ""
            tool |= any((call.get("function") or {}).get("name") == "check_relay"
                        for call in part.get("tool_calls") or [])
            if choice.get("finish_reason") in ("length", "content_filter"):
                raise RelayError("中转站未返回完整内容，请检查模型输出上限或服务限制。")
            done |= bool(choice.get("finish_reason"))
    elif protocol == "messages":
        if kind == "message_start":
            usage = event["message"].get("usage", {})
        if kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
            text = event["delta"]["text"]
        blocks = [event.get("content_block", {})] if streaming else event.get("content", [])
        for block in blocks:
            if block.get("type") == "text":
                text += block["text"]
            if block.get("type") == "tool_use" and block.get("name") == "check_relay":
                tool = True
        if (event.get("delta") or event).get("stop_reason") == "max_tokens":
            raise RelayError("中转站达到输出上限，结果不完整，请调整最大输出。")
        done |= kind == "message_stop"
    else:
        if kind == "response.output_text.delta":
            text = event["delta"]
        if kind == "response.output_item.added":
            tool = event["item"].get("name") == "check_relay"
        if not streaming or kind == "response.completed":
            for item in obj.get("output", []):
                if item.get("type") == "function_call" and item.get("name") == "check_relay":
                    tool = True
                if not streaming:
                    text += "".join(b["text"] for b in item.get("content", []) if b.get("type") == "output_text")
            done = True
    return text, tool, usage, done


def _run(p, payload, timeout, probe=False):
    done = received = tool = streamed = False
    usage = {}
    try:
        with _open(p, payload, timeout) as response:
            for event, streaming in _events(response):
                streamed |= streaming
                text, called, stats, ended = _parts(p.protocol, event, streaming)
                if text:
                    received |= bool(text.strip())
                    yield "delta", text
                tool |= called
                usage.update(stats)
                done |= ended
        if not done or not (received or probe and tool):
            raise RelayError("接口没有返回完整的有效内容。请确认协议、模型和流式输出支持。")
        i = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)))
        o = int(usage.get("completion_tokens", usage.get("output_tokens", 0)))
        details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        yield "usage", {"prompt_tokens": i, "completion_tokens": o, "total_tokens": i + o,
                        "reasoning_tokens": int(details.get("reasoning_tokens") or usage.get("reasoning_tokens") or 0)}
        if probe:
            yield "probe", {"tools": tool, "streaming": streamed}
        yield "done", None
    except RelayError:
        raise
    except (OSError, http.client.HTTPException):
        raise RelayError("中转站响应中断，可能已产生用量，请检查服务状态。") from None
    except (AttributeError, TypeError, ValueError, KeyError):
        raise RelayError("中转站响应结构与所选协议不匹配。") from None


def stream(p, messages, timeout, cap=0):
    yield from _run(p, _payload(p, messages, True, cap=cap), timeout)


def complete(p, messages, timeout, cap=0):
    start = time.monotonic()
    body, usage = [], {}
    for kind, value in _run(p, _payload(p, messages, False, cap=cap), timeout):
        if kind == "delta":
            body.append(value)
        elif kind == "usage":
            usage = value
    return {"model": p.model, "content": "".join(body), "usage": usage,
            "finish_reason": "stop", "elapsed": time.monotonic() - start}


def probe(profile):
    """No files, history, real tool definitions, or tool execution in this request."""
    choices = [profile.protocol] if profile.protocol != "auto" else list(PROTOCOLS)
    tried = []
    for protocol in choices:
        p = replace(profile, protocol=protocol)
        if protocol == "messages" and not p.base.endswith("/v1"):
            continue
        tried.append(protocol)
        tool = True
        # At most one change of a rejected parameter and one text-only test.
        for _ in range(3):
            prompt = "Call check_relay with value ok. Do not add text." if tool else "Reply only OK."
            request = _payload(p, [{"role": "user", "content": prompt}], True, probe=True, tool=tool)
            try:
                for kind, result in _run(p, request, 25, probe=True):
                    if kind == "probe":
                        return dict(result, protocol=protocol, label=_LABELS[protocol], tried=tried,
                                    completion_tokens=p.completion_tokens)
            except _Status as exc:
                if protocol == "chat" and not p.completion_tokens and exc.needs_completion_limit:
                    p = replace(p, completion_tokens=True)
                    continue
                if tool and exc.tools:
                    tool = False
                    continue
                if len(choices) > 1 and exc.code in (404, 405, 415):
                    break
                raise
    raise RelayError("未找到可用接口。请核对地址和模型，或选择具体协议再测试。")
