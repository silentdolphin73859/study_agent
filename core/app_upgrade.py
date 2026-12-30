"""In-dashboard update orchestration. A new release never overwrites a live program."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from . import updates, update_download
from .update_boot import RESTART, storage
from .update_package import unpack, UpdateError
from .update_storage import atomic_json, data_mark, inside, read_json, snapshot, job_id


def preflight(app, version, commit):
    """Test imports and the actual browser bundle with an empty, disposable data dir."""
    check = (
        "import os,sys; from pathlib import Path; "
        "from core import config,updates; from tools import dashboard; "
        "assert config.ROOT == Path(os.environ['KB_HOME']).resolve(); "
        "assert updates.VERSION == sys.argv[1] and updates._revision() == sys.argv[2]; "
        "assert '学习看板 v'+updates.VERSION in dashboard.INDEX_HTML; "
        "assert callable(dashboard.main)"
    )
    env = {k: v for k, v in os.environ.items() if k.lower() in
           ("path", "systemroot", "windir", "temp", "tmp", "pathext", "comspec", "localappdata",
            "userprofile", "home", "study_agent_install_root")}
    # The running dashboard and the browser are still open. Importing NumPy in
    # a second process with a full OpenBLAS thread pool can exhaust the Windows
    # commit limit even on a machine with plenty of physical memory.
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    with tempfile.TemporaryDirectory(prefix="study-check-") as empty:
        env["KB_HOME"] = empty
        for args in (["-c", check, version, commit], ["tools/check_dashboard_js.py"]):
            try:
                subprocess.run([sys.executable, "-E", "-s", "-B", "-X", "utf8", *args],
                               env=env, cwd=app, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=75, check=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                step = "程序" if args[0] == "-c" else "页面脚本"
                reason = getattr(exc, "returncode", None) or type(exc).__name__
                logging.warning("新版%s自检未通过 (%s)", step, reason)
                raise UpdateError(f"新版{step}自检失败，已保留当前版本。请检查运行环境和可用内存。") from exc


class Installer:
    def __init__(self, server, data, busy, *, demo=False):
        self.server = server
        self.data = Path(data).resolve()
        self.busy = busy
        self.mutex = threading.RLock()
        self.running = self.sealed = self.restart = False
        self.active_requests = 0
        self.instance = os.environ.get("STUDY_AGENT_INSTANCE", "")
        self.trial = os.environ.get("STUDY_AGENT_TRIAL", "")
        self.home = Path(os.environ.get("STUDY_AGENT_INSTALL_ROOT") or updates.ROOT).resolve()
        self.folder = storage(self.home)
        self.available = bool(not demo and self.instance and not (self.home / ".git").exists()
                              and server.server_address[0] == "127.0.0.1")
        self.info = {"phase": "idle"}
        if self.trial:
            self.sealed = True
            self.info = {"phase": "validating", "progress": 98, "job": self.trial,
                         "message": "正在检查新版能否正常启动…"}
        elif self.available:
            self.info = read_json(self.folder / "last.json") or self.info

    def _opened(self):
        if self.trial:
            current = read_json(self.folder / "current.json") or {}
            if current.get("job") == self.trial:
                self.info.update(phase="done", progress=100, latest="v" + updates.VERSION,
                                 message="更新完成，原数据目录已接入。")
                self.sealed = False
                self.trial = ""

    def begin_request(self):
        with self.mutex:
            self._opened()
            if self.sealed:
                return False
            self.active_requests += 1
            return True

    def end_request(self):
        with self.mutex:
            self.active_requests -= 1

    def status(self):
        with self.mutex:
            self._opened()
            return dict(self.info, current=updates.VERSION, instance=self.instance,
                        running=self.running or bool(self.trial), available=self.available)

    def _set(self, phase, message, progress):
        with self.mutex:
            self.info.update(phase=phase, message=message, progress=progress)

    def _idle(self):
        if self.busy():
            raise UpdateError("看板仍有任务正在运行。请等任务结束后再更新。")

    def start(self, request):
        if not self.available:
            raise UpdateError("请使用本机发行版 start.cmd 启动后再更新。")
        if not isinstance(request, dict) or request.get("confirmed") is not True:
            raise UpdateError("请在看板上确认本次更新。")
        offer = updates.check()
        if not (offer.get("kind") == "release" and offer.get("installable")
                and request.get("id") == offer.get("id")):
            raise UpdateError("发布信息已更改，或没有可用的正式版本，请重新检查。")
        self._idle()
        # A legacy .env may point individual stores outside --data-dir. Do not
        # start a migration unless every database is covered by the snapshot.
        from . import subjects
        defaults = subjects.paths_of(subjects.DEFAULT_SLUG)
        if (defaults["DB_PATH"].resolve() != self.data / "index" / "study.db" or
                defaults["LOG_DIR"].resolve() != self.data / "logs"):
            raise UpdateError("检测到单独指定的数据库或日志路径，无法完整备份，已停止更新。")
        with self.mutex:
            self._opened()
            if self.running or self.sealed:
                raise UpdateError("另一个更新正在进行。")
            self.running = True
            self.info = {"job": uuid.uuid4().hex, "latest": offer["latest"],
                         "phase": "checking", "message": "核对正式版信息…", "progress": 1}
            try:
                threading.Thread(target=self._update, name="study-update", daemon=True).start()
            except RuntimeError:
                self.running = False
                raise UpdateError("无法启动更新，请稍后重试。") from None
            return self.status()

    def _seal(self):
        # Limit the final gate to a quiet period. Never kill an existing user task.
        self._idle()
        deadline = time.monotonic() + 4
        while True:
            with self.mutex:
                if not self.active_requests:
                    self.sealed = True
                    break
            if time.monotonic() >= deadline:
                raise UpdateError("仍有请求在处理，请等待完成后重新更新。")
            time.sleep(0.1)
        self._idle()

    def _prepare(self):
        job = job_id(self.info["job"])
        target = self.info["latest"]
        slot = inside(self.home, self.folder / "versions" / job)
        with tempfile.TemporaryDirectory(dir=self.folder, prefix="stage-") as temp:
            archive = Path(temp) / "release.zip"
            self._set("downloading", "正在下载程序更新…", 4)

            def progress(done, total):
                self._set("downloading", f"正在下载程序更新 · {done/1048576:.1f} / {total/1048576:.1f} MB",
                          4 + int(46 * done / total))

            update_download.download(target, archive, progress)
            self._set("verifying", "核对文件清单和运行环境…", 53)
            candidate = Path(temp) / "program"
            commit = unpack(archive, candidate, target[1:], updates.ROOT)
            self._set("testing", "正在隔离环境中检查新版和页面脚本…", 66)
            preflight(candidate, target[1:], commit)
            self._set("waiting", "确认没有正在执行的任务…", 74)
            self._seal()
            self._set("backing_up", "备份各学科数据库和课表…", 80)
            snapshot(self.data, job)
            slot.parent.mkdir(parents=True, exist_ok=True)
            candidate.rename(slot)
        request = {"job": job, "version": target[1:], "commit": commit, "data": data_mark(self.data)}
        atomic_json(self.folder / ("request-" + self.instance + ".json"), request)

    def _update(self):
        try:
            self._prepare()
        except Exception as exc:
            message = str(exc) if isinstance(exc, UpdateError) else "无法安装更新。请检查磁盘空间、目录权限或重试。"
            logging.warning("程序更新未完成 [%s/%s] %s", self.info["phase"], type(exc).__name__, message)
            with self.mutex:
                self.running = self.sealed = False
                self._set("failed", message, 0)
            return
        with self.mutex:
            self.restart = True
            self._set("restarting", "正在重启看板，请保持此页面打开…", 92)
        self.server.shutdown()

    def exit_code(self):
        return RESTART if self.restart else 0
