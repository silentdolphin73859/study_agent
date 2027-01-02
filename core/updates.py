"""Local dashboard update notifications. Read only public GitHub metadata."""
import http.client
import json
from pathlib import Path
import re
import subprocess
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "1.1.4"
# git archive substitutes this for source ZIPs and the Windows bundle.
ARCHIVE_SHA = "$Format:%H$"
REPO = "silentdolphin73859/study_agent"
ROOT = Path(__file__).resolve().parents[1]
_lock = threading.Lock()
_last = None
_checked = 0.0


def _revision():
    if re.fullmatch("[0-9a-f]{40}", ARCHIVE_SHA):
        return ARCHIVE_SHA
    if (ROOT / ".git").exists():
        try:
            sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=2,
                stderr=subprocess.DEVNULL, text=True).strip()
            if re.fullmatch("[0-9a-f]{40}", sha):
                return sha
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


class _PublicAPI(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc != "api.github.com":
            raise ValueError("Unexpected redirect for version metadata")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(path):
    request = Request("https://api.github.com/repos/" + REPO + "/" + path,
                      headers={"User-Agent": "StudyAgent/" + VERSION,
                               "Accept": "application/vnd.github+json"})
    with build_opener(_PublicAPI()).open(request, timeout=10) as response:
        return json.loads(response.read(2_000_000))


def _version(tag):
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        raise ValueError("invalid release version")
    return tuple(map(int, tag.lstrip("v").split(".")))


def _probe():
    release = _get("releases/latest")
    tag = release["tag_name"]
    result = {"current": VERSION, "latest": tag, "kind": "current"}
    if _version(tag) > _version(VERSION):
        from .update_download import asset, UpdateError
        try:
            _, size, _ = asset(release, tag)
            details = {"installable": True, "size": size}
        except UpdateError as exc:
            details = {"installable": False, "reason": str(exc)}
        return dict(result, kind="release", id="release:" + tag, **details)
    # Only a public tag is sent for comparison. Never send a local commit ID.
    revision = _revision()
    if revision:
        head = _get("git/ref/heads/main")["object"]["sha"]
        changed = head != revision
    elif _version(tag) == _version(VERSION):
        comparison = _get("compare/" + tag + "...main?per_page=1")
        changed = comparison["status"] == "ahead"
        head = comparison["commits"][-1]["sha"] if changed else ""
        if changed and comparison["total_commits"] > 1:
            head = _get("git/ref/heads/main")["object"]["sha"]
    else:
        return result
    if changed:
        if not re.fullmatch("[0-9a-f]{40}", head):
            raise ValueError("invalid commit")
        return dict(result, kind="source", id="source:" + head, commit=head)
    return result


def check(manual=False):
    global _last, _checked
    with _lock:
        age = time.monotonic() - _checked
        if _last and age < (10 if manual else (300 if _last["kind"] == "offline" else 3600)):
            return _last
        try:
            _last = _probe()
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError):
            _last = {"current": VERSION, "kind": "offline"}
        _checked = time.monotonic()
        return _last
