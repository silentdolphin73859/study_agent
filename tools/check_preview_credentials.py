"""Offline preflight for preview credentials. No live requests or user settings."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith(("KB_", "CONSOLE_", "PREVIEW_")) or name.endswith("_API_KEY"):
                del os.environ[name]
        os.environ.update(KB_HOME=tmp, PIPELINE_RUNTIME="1")
        from core import config, chat, preview
        from core.pipeline_runtime.context import make_context

        assert config.SETTINGS_FILE.resolve().parent == Path(tmp).resolve()
        config.install_hooks()
        sent = []

        def respond(req, **kw):
            sent.append((req.full_url, req.get_header("Authorization")))
            obj = {"choices": [{"message": {"content": '{"ready":true}'}}]}
            return io.BytesIO(json.dumps(obj).encode())

        def save(**fields):
            assert config.save_settings(fields)["ok"]

        def check(expected, ctx=None, base="https://api.deepseek.com"):
            sent.clear()
            calls = []
            with patch.object(chat.model_http, "open_model", respond):
                result = preview._preview_call(
                    calls, "preview.chapter", "test", "sample", max_tokens=2048,
                    retry=2, log=lambda *_: None, run_context=ctx)
            assert len(calls) == 1, calls
            if expected:
                assert result["ok"] and result["parsed"]["ready"], calls
                assert sent == [(base + "/chat/completions", "Bearer " + expected)]
                assert expected not in json.dumps(calls)
            else:
                assert not sent and not result["ok"] and "操作台参数" in result["error"]
            print("PASS", "request" if expected else "blocked before network")

        ctx = make_context("preview", subject="demo")
        check(None, ctx)
        save(CONSOLE_API_KEY="demo-console-1")
        check("demo-console-1", ctx)
        assert config.qa_api_key(ctx.api_base) == "demo-console-1"
        save(CONSOLE_API_KEY="demo-console-2")
        check("demo-console-2", ctx)
        os.environ["DEEPSEEK_API_KEY"] = "demo-env"
        check("demo-env", ctx)
        save(PREVIEW_API_KEY="demo-override")
        check("demo-override", ctx)
        config.reset_settings(["PREVIEW_API_KEY"])
        del os.environ["DEEPSEEK_API_KEY"]
        save(PREVIEW_BASE_URL="https://api.deepseek.com.invalid")
        external = make_context("preview", subject="demo")
        check(None, external)
        save(PREVIEW_BASE_URL="https://api.deepseek.com/v1/")
        check(None, external)
        check("demo-console-2", make_context("preview", subject="demo"), "https://api.deepseek.com/v1")
        os.environ["PIPELINE_RUNTIME"] = "0"
        check("demo-console-2", None, "https://api.deepseek.com/v1")
        os.environ["PIPELINE_RUNTIME"] = "1"
        save(CONSOLE_BASE_URL="https://example.invalid", CONSOLE_API_KEY="demo-custom")
        check(None, ctx)
        assert not config.qa_api_key(ctx.api_base)
        save(CONSOLE_BASE_URL=config.CONSOLE_OFFICIAL_BASE_URL)
        check(None, ctx)
        save(CONSOLE_API_KEY="demo-next")
        config.reset_settings(["CONSOLE_API_KEY"])
        check(None, ctx)
        print("All preview credential checks passed.")


if __name__ == "__main__":
    main()
