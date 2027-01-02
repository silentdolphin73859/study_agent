"""Exercise preview failures and browser-safe file checks against a disposable demo."""
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(root):
    for key in list(os.environ):
        if key.startswith(("KB_", "CONSOLE_")) or key.endswith(("_API_KEY", "_API_TOKEN")):
            del os.environ[key]
    os.environ["KB_HOME"] = str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import config, db, preview, relay, starter, subjects
    from tools import dashboard
    if config.ROOT != root.resolve():
        raise RuntimeError("Use an isolated KB_HOME")
    subjects.restore()
    config.ensure_dirs()
    if not starter.install_example():
        raise RuntimeError("Missing starter pack")
    config.install_hooks()
    with closing(db.connect()) as conn:
        db.init_db(conn)
        doc = starter.find_example(conn)["book"]
        rel = "课件/teacher's note.txt"
        target = config.RAW_DIR / rel
        if not target.resolve().is_relative_to(root):
            raise RuntimeError("Temporary data only")
        target.write_bytes(b"test")
        args = {"paths": [rel], "dry_run": True}
        check = dashboard.api_delete_raw_batch(conn, args)
        stamp = check["signatures"][rel][1]
        assert isinstance(stamp, str) and int(stamp) == target.stat().st_mtime_ns
        confirm = {"paths": [rel], "confirm": True, "signatures": json.loads(
            json.dumps(check["signatures"]), parse_int=float)}
        t = int(stamp) + 2_000_000_000
        os.utime(target, ns=(t, t))
        assert "error" in dashboard.api_delete_raw_batch(conn, confirm) and target.exists()
        confirm["signatures"] = dashboard.api_delete_raw_batch(conn, args)["signatures"]
        assert dashboard.api_delete_raw_batch(conn, confirm)["deleted"] == 1 and not target.exists()
        print("PASS file timestamp survives browser round trip, changed file rejected")

    path = preview.preview_out_file_per_chapter(doc, 1)
    if not path.resolve().is_relative_to(root):
        raise RuntimeError("Temporary preview only")
    path.unlink(missing_ok=True)
    empty = {"ok": True, "parsed": {"overview": "没有可阅读小节", "subsections": [{"title": "标题"}]}}
    good = {"ok": True, "parsed": {"subsections": [
        {"title": "等差数列", "why": "比较相邻两项的差。", "pages": [1, 2]}]}}
    notes = []
    def build(force=False):
        return preview.build_chapter_preview(doc, 1, force=force, log=notes.append)

    with patch.object(preview, "_preview_call", side_effect=[empty, good, empty, good]) as call:
        result = build()
        assert result["status"] == "failed" and not result["ok"]
        assert not preview.estimate_preview(doc, 1)["skip_would_happen"]
        assert preview.preview_status(doc)[1]["status"] == "failed"
        assert preview.prev_info_preview(doc, 1)["status"] == "failed"
        assert build()["status"] == "done"
        assert build()["status"] == "skipped" and call.call_count == 2
        saved = path.read_bytes()
        assert build(True)["status"] == "failed" and path.read_bytes() == saved
        assert build()["status"] == "skipped" and call.call_count == 3
        stale = json.loads(saved)
        stale["subsections"] = []
        path.write_text(json.dumps(stale), encoding="utf8")
        assert preview.preview_status(doc)[1]["status"] == "failed"
        assert not preview.estimate_preview(doc, 1)["skip_would_happen"]
        assert build()["status"] == "done" and call.call_count == 4
        print("PASS empty output, stale status, retry, caching and last-good copy")
    notes.clear()
    fake = relay.Profile("https://test.invalid", "chat", "fixture", "", revision="fixture")
    with patch.object(relay, "active", return_value=fake), patch.object(preview, "_preview_call", return_value=good):
        result = build(True)
        assert result["ok"] and result["meta"]["uses_relay"]
        assert any("按中转站实际用量" in line for line in notes)
        assert not any("CNY0" in line for line in notes)
        print("PASS relay billing unknown, no misleading zero-cost receipt")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="study-preview-check-") as temp:
        run(Path(temp))
