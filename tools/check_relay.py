"""Offline regression for relay isolation, probes, streaming QA and chapter preview.

Runs only against a disposable loopback HTTP server and temporary dashboard.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
from threading import Thread
from unittest.mock import patch


def sample(protocol, tool, stream):
    text = '{"ready":true}'
    if protocol == "messages":
        content = {"type": "tool_use", "name": "check_relay", "input": {"value": "ok"}} if tool else {
            "type": "text", "text": text}
        if not stream:
            return {"content": [content]}
        return [{"type": "content_block_start", "content_block": content}, {"type": "message_stop"}]
    if protocol == "responses":
        item = {"type": "function_call", "name": "check_relay"} if tool else {
            "type": "message", "content": [{"type": "output_text", "text": text}]}
        if not stream:
            return {"output": [item], "status": "completed"}
        data = ({"type": "response.output_item.added", "item": item} if tool else
                {"type": "response.output_text.delta", "delta": text})
        return [data, {"type": "response.completed", "response": {"output": [item]}}]
    delta = {"tool_calls": [{"function": {"name": "check_relay"}}]} if tool else {"content": text}
    result = {"choices": [{"delta" if stream else "message": delta, "finish_reason": "stop"}]}
    return [result] if stream else result


class Station(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, code, data, sse=False):
        self.send_response(code)
        if code == 307:
            self.send_header("Location", "/never-follow")
        self.send_header("Content-type", "text/event-stream" if sse else "application/json")
        self.end_headers()
        if sse:
            for item in data:
                self.wfile.write(b"data: " + json.dumps(item).encode() + b"\n\n")
        else:
            self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        self.send_json(200, {"data": [{"id": "test-model"}, {"id": "test-model"}, {"id": "relay-test-secret"}]})

    def do_POST(self):
        state = self.server
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get("Authorization") or self.headers.get("x-api-key")
        state.records.append((self.path, auth, request))
        if state.status:
            return self.send_json(state.status, {"error": auth})
        if self.path != state.path:
            return self.send_json(404, {})
        if getattr(state, "modern", False) and "max_tokens" in request:
            return self.send_json(400, {"message": "use max_completion_tokens in place of max_tokens"})
        if getattr(state, "partial", False):
            return self.send_json(200, [{"choices": [{"delta": {"content": "incomplete"}}]}], True)
        if state.text_only and "tools" in request:
            return self.send_json(400, {"message": "unsupported tools"})
        sse = request["stream"] and not state.text_only
        return self.send_json(200, sample(state.protocol, "tools" in request, sse), sse)


def exercise(station):
    from core import chat, config, preview, relay, study_console
    from core.pipeline_runtime.context import make_context

    config.install_hooks()
    assert config.save_settings({"CONSOLE_API_KEY": "private-official-secret"})["ok"]
    base = f"http://127.0.0.1:{station.server_port}"
    data = {"base": base, "key": "relay-test-secret", "protocol": "auto", "model": "test-model"}
    station.status = 0
    station.text_only = False

    def rejected(call, text):
        try:
            call()
        except relay.RelayError as exc:
            assert text in str(exc), exc
            assert "secret" not in str(exc)
        else:
            raise AssertionError("Operation should have been blocked")

    rejected(lambda: relay.apply("models", dict(data, key="")), "密钥")
    rejected(lambda: relay.apply("save", data), "协议")
    for invalid in ("http://example.org", "https://user:pass@example.org", "https://example.org?api_key=x",
                    "https://example.org/../", "http://127.0.0.1:1037"):
        rejected(lambda: relay.address(invalid), "地址" if "1037" not in invalid else "1037")
    for proto, suffix in relay.PROTOCOLS.items():
        station.protocol = proto
        station.records = []
        station.path = "/v1" + suffix
        assert relay.apply("models", data) == {"models": ["test-model"]}
        test = relay.apply("test", data)
        assert test["protocol"] == proto and test["tools"] and test["streaming"]
        assert not relay.public()["enabled"]
        assert all("check_relay" in str(r[2]) and "secret" not in str(r[2]) for r in station.records)
        profile = dict(data, base=base + station.path, worker="test-worker", images=True)
        saved = relay.apply("save", profile)["relay"]
        assert saved["protocol"] == proto and saved["base"] == base + "/v1"
        assert saved["has_key"] and "secret" not in json.dumps(saved)
        assert config.save_settings({"CONSOLE_MAX_SUBAGENTS": "3"})["ok"]
        assert config.credential_ready()["ok"] and study_console.runtime_key() == data["key"]
        opts = study_console._runtime_options(desk=True, coach=None)
        assert opts["workerModel"] == "test-worker" and opts["relay"]["images"]
        assert opts["model"] == data["model"] and "secret" not in json.dumps(opts)
        ctx = make_context("preview", subject="demo")
        assert ctx.model == "test-model" and "secret" not in repr(ctx)
        ctx_chat = make_context("chat", subject="demo")
        msgs = [{"role": "user", "content": "sample"}]
        with patch.object(chat.model_http, "open_model", side_effect=AssertionError("direct request")):
            events = list(chat.stream_chat(msgs, run_context=ctx_chat))
            assert events[0] == ("delta", '{"ready":true}') and events[-1][0] == "done"
            for snapshot in (ctx, None):
                calls = []
                result = preview._preview_call(calls, "preview.chapter", "test", "sample", max_tokens=1024,
                                               retry=2, log=lambda *_: None, run_context=snapshot)
                assert result["ok"] and result["parsed"]["ready"] and len(calls) == 1, result
                assert calls[0]["cost_unknown"] and "secret" not in json.dumps(calls)
        for path, auth, payload in station.records[-3:]:
            assert path == station.path
            assert auth == ("relay-test-secret" if proto == "messages" else "Bearer relay-test-secret")
            assert payload["model"] == "test-model"
            assert ("max_tokens" in payload) == (proto == "messages")
        n = len(station.records)
        retained = dict(saved, key="")
        rejected(lambda: relay.apply("test", dict(retained, base=base+"/another")), "地址已更换")
        rejected(lambda: relay.apply("save", profile), "已更新")
        assert n == len(station.records)
        from core import knowledge_links_ai as ai
        assert not relay.active("knowledge_links")
        retained=relay.apply("save",dict(retained,scopes=[*relay.DEFAULT_SCOPES,"knowledge_links"]))["relay"]
        link_ctx=make_context("knowledge_links",subject="demo")
        info=ai.settings_info(link_ctx)
        assert info["relay"] and info["model"]=="test-model" and "secret" not in str(info)
        sample=dict(name="A",version="1",kp_id="k1",doc_id=1,
                    evidence=[dict(excerpt="课本里可供本地核对的基本原理。"*3,source_type="textbook")])
        target=dict(sample,doc_id=2,name="B",kp_id="k2")
        pair=dict(source=sample,direct=[target])
        choice=dict(confirmed=True,target_doc_id=2,target_kp_id="k2",source_version="1",target_version="1",
                    settings_signature=info["signature"])
        with patch.object(chat,"chat_once",side_effect=AssertionError("direct link request")):
            assert ai._input_material(sample)[0]["kind"]=="教材文字"
            assert not ai.analyze(pair,choice,run_context=link_ctx)["related"]
        assert len(station.records)==n+1
        saved = relay.apply("save", dict(retained, scopes=["preview"]))["relay"]
        rejected(lambda:ai.analyze(pair,choice,run_context=link_ctx),"已更改")
        assert not relay.active("knowledge_links")
        assert not relay.active("chat") and study_console.runtime_key() == "private-official-secret"
        rejected(lambda: relay.for_request("preview", ctx), "已更改")
        disabled = relay.apply("disable", saved)["relay"]
        assert not relay.active("preview") and disabled["has_key"]
        assert config.qa_api_key("https://api.deepseek.com") == "private-official-secret"
        assert not relay.apply("clear", disabled)["relay"]["has_key"]
        assert "relay-test-secret" not in config.SETTINGS_FILE.read_text(encoding="utf8")
        print("PASS", proto, "detection, credentials, streaming, preview, routing, switch and erase")

    for code in (401, 402, 403, 429, 500, 307):
        station.status = code
        n = len(station.records)
        rejected(lambda: relay.apply("test", data), str(code))
        assert len(station.records) == n + 1
    station.status, station.protocol, station.path = 0, "chat", "/v1/chat/completions"
    station.modern = True
    test = relay.apply("test", data)
    assert test["completion_tokens"] and station.records[-1][2]["max_completion_tokens"] == 256
    state = relay.apply("save", dict(data, protocol="chat", completion_tokens=True, limit=1024))["relay"]
    assert study_console._runtime_options(desk=True, coach=None)["relay"]["completionTokens"]
    assert list(chat.stream_chat(msgs, run_context=make_context("chat", subject="demo")))[0][0] == "delta"
    assert station.records[-1][2]["max_completion_tokens"] == 1024
    relay.apply("clear", state)
    station.partial = True
    station.modern = False
    rejected(lambda: relay.apply("test", data), "完整")
    station.partial = False
    station.text_only = True
    check = relay.apply("test", data)
    assert not check["tools"] and not check["streaming"]
    custom = relay.apply("save", dict(data, base=base+"/proxy/chat/completions"))["relay"]
    assert relay.active("chat").url == base+"/proxy/chat/completions"
    relay.apply("clear", custom)
    print("PASS output limits, incomplete stream detection, text-only station, full URL, no redirect or blind retry on auth/quota/network errors")


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1", 0), Station) as server:
        for key in tuple(os.environ):
            if key.startswith(("KB_", "CONSOLE_", "PREVIEW_")) or key.endswith("_API_KEY"):
                os.environ.pop(key, None)
        os.environ.update(KB_HOME=home, PIPELINE_RUNTIME="1")
        from core import config
        assert config.SETTINGS_FILE.parent.resolve() == Path(home).resolve()
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            exercise(server)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
