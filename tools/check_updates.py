"""Exercise update comparisons without connecting to GitHub."""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import updates


def main():
    here, new = "a" * 40, "b" * 40
    with patch.object(updates, "VERSION", "1.1.9"), patch.object(updates, "_revision", return_value=here), \
            patch.object(updates, "_get") as get:
        stable = {"tag_name": "v1.1.9"}
        get.side_effect = [{"tag_name": "v1.1.10"}]
        assert updates._probe()["id"] == "release:v1.1.10"
        get.side_effect = [stable, {"object": {"sha": here}}]
        assert updates._probe()["kind"] == "current"
        get.side_effect = [stable, {"object": {"sha": new}}]
        assert updates._probe()["id"] == "source:" + new
        with patch.object(updates, "_revision", return_value=""):
            get.side_effect = [stable, {"status": "identical", "commits": []}]
            assert updates._probe()["kind"] == "current"
        get.side_effect = TimeoutError
        assert updates.check()["kind"] == "offline"
        n = get.call_count
        assert updates.check()["kind"] == "offline" and get.call_count == n
        with patch.object(updates.time, "monotonic", return_value=updates._checked + 15):
            get.side_effect = [{"tag_name": "v1.2.0"}]
            assert updates.check(manual=True)["kind"] == "release"
    print("OK: releases, main, identical, fallback, offline, cache and manual checks")


if __name__ == "__main__":
    main()
