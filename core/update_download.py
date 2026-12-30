"""Fetch official program assets only, after explicit confirmation in the local dashboard."""
from __future__ import annotations

import hashlib
import http.client
import re
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import updates
from .update_package import MAX_DOWNLOAD, UpdateError, release_name


def asset(release, target):
    """Resolve from GitHub release metadata, never from user-supplied URLs or hashes."""
    if (release.get("tag_name") != target or not re.fullmatch(r"v\d+\.\d+\.\d+", target)
            or updates._version(target) <= updates._version(updates.VERSION)
            or release.get("draft") or release.get("prerelease")):
        raise UpdateError("正式版信息已更改，请重新检查更新。")
    name = release_name(target[1:])
    url = "https://github.com/" + updates.REPO + "/releases/download/" + target + "/" + name
    files = [x for x in release.get("assets", []) if isinstance(x, dict) and x.get("name") == name]
    if len(files) != 1:
        raise UpdateError("此版本尚未提供看板内更新包，请稍后重新检查。")
    item = files[0]
    digest = item.get("digest") or ""
    size = item.get("size")
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            or item.get("browser_download_url") != url
            or item.get("state") != "uploaded" or type(size) is not int or not 0 < size <= MAX_DOWNLOAD):
        raise UpdateError("更新包来源、大小或校验信息不完整，已停止更新。")
    return url, size, digest[7:]


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                "github-releases.githubusercontent.com"}:
            raise UpdateError("无法确认下载地址，已停止更新。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(target, dest, progress):
    try:
        url, size, expected = asset(updates._get("releases/latest"), target)
        request = Request(url, headers={"User-Agent": "StudyAgent/" + updates.VERSION,
                                       "Accept": "application/octet-stream"})
        digest = hashlib.sha256()
        received = 0
        start = time.monotonic()
        with build_opener(_ReleaseRedirect()).open(request, timeout=30) as source, dest.open("xb") as out:
            while chunk := source.read(128 * 1024):
                received += len(chunk)
                if received > size or time.monotonic() - start > 600:
                    raise UpdateError("下载超出预计大小或时限，请重试。")
                digest.update(chunk)
                out.write(chunk)
                progress(received, size)
        if received != size or digest.hexdigest() != expected:
            raise UpdateError("更新包不完整或 SHA-256 校验失败，已停止安装。")
    except (OSError, ValueError, http.client.HTTPException, KeyError, TypeError) as exc:
        raise UpdateError("下载更新失败。请检查 GitHub 连接和磁盘可用空间，再重试。") from exc
