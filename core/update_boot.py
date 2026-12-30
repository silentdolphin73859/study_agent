"""Stable launcher for versioned application directories. Uses the installed runtime."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from .update_package import UpdateError
from .update_storage import atomic_json, data_mark, inside, job_id, read_json, restore


RESTART = 73
BOOT_TIMEOUT = 75
ROOT = Path(__file__).resolve().parents[1]


def storage(home):
    return inside(home, home / ".runtime" / "app-updates")


def program(home, slot):
    if not slot:
        return home
    path = inside(home, storage(home) / "versions" / job_id(slot["job"]))
    if not (path / "run.py").is_file():
        raise UpdateError("已安装的程序副本不完整。请检查程序目录，数据目录已保留。")
    return path


def _healthy(proc, port, instance, version):
    deadline = time.monotonic() + BOOT_TIMEOUT
    while proc.poll() is None and time.monotonic() < deadline:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            conn.request("GET", "/api/updates/status")
            resp = conn.getresponse()
            if resp.status == 200:
                info = json.loads(resp.read(8192))
                if (info.get("instance") == instance and info.get("current") == version
                        and info.get("phase") == "validating"):
                    return True
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(0.25)
    return False


def _report(folder, trial, phase, text):
    atomic_json(folder / "last.json", dict(job=trial["job"], phase=phase, message=text,
                latest="v" + trial["version"], progress=100 if phase == "done" else 0))


def _recover(folder, data):
    trial = read_json(folder / "trial.json")
    if not trial:
        return
    if trial.get("data") != data_mark(data):
        raise UpdateError("上次更新未完成，请先从更新时使用的数据目录启动一次。")
    if read_json(folder / "current.json") == trial:
        _report(folder, trial, "done", "更新完成，原数据目录已接入。")
    else:
        restore(data, trial["job"])
        _report(folder, trial, "rolled_back", "新版启动未通过检查。已恢复更新前的数据库和程序。")
    (folder / "trial.json").unlink()


def _child(home, slot, data, port, flags, instance, trial=False):
    app = program(home, slot)
    env = dict(os.environ, STUDY_AGENT_INSTALL_ROOT=str(home), STUDY_AGENT_INSTANCE=instance,
               STUDY_AGENT_TRIAL=slot["job"] if trial else "")
    cmd = [sys.executable, "-E", "-s", "-B", "-X", "utf8", str(app / "run.py"),
           "--serve", "--data-dir", str(data), "--port", str(port), *flags]
    return subprocess.Popen(cmd, env=env, cwd=app)


def _stop_trial(proc):
    # This process was started by us and cannot yet accept any user work.
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _loop(home, folder, data, port, flags):
    _recover(folder, data)
    active = read_json(folder / "current.json")
    instance = uuid4().hex
    proc = _child(home, active, data, port, flags, instance)
    while True:
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            # Ctrl+C goes to the dashboard process in this console too.
            try:
                proc.wait(timeout=8)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                proc.terminate()
            return 0
        if code != RESTART:
            return code
        request = folder / ("request-" + instance + ".json")
        trial = read_json(request)
        if not trial or trial.get("data") != data_mark(data):
            raise UpdateError("未找到本次启动对应的更新事务。请重新启动旧版。")
        job_id(trial["job"])
        flags = ["--no-open", "--no-example"]
        instance = uuid4().hex
        candidate = None
        try:
            atomic_json(folder / "trial.json", trial)
            request.unlink()
            candidate = _child(home, trial, data, port, flags, instance, trial=True)
            if not _healthy(candidate, port, instance, trial["version"]):
                raise UpdateError("新版未能启动。")
            # The new server keeps its admission gate closed until this atomic commit.
            atomic_json(folder / "current.json", trial)
        except (Exception, KeyboardInterrupt) as exc:
            _stop_trial(candidate)
            print(f"[更新] 新版未能启动，恢复原版（{type(exc).__name__}）。", flush=True)
            if (folder / "trial.json").exists():
                _recover(folder, data)
            else:
                _report(folder, trial, "rolled_back", "无法写入更新记录，仍使用原版。")
            instance = uuid4().hex
            proc = _child(home, active, data, port, flags, instance)
        else:
            active, proc = trial, candidate
            _recover(folder, data)


def supervise(data: Path, port: int, flags: list[str]) -> int:
    from filelock import FileLock, Timeout
    try:
        folder = storage(ROOT)
        folder.mkdir(parents=True, exist_ok=True)
        # A second start must never roll back an active trial.
        with FileLock(str(folder / "launcher.lock"), timeout=0), \
                FileLock(str(data / ".study-launcher.lock"), timeout=0):
            return _loop(ROOT, folder, data, port, flags)
    except Timeout:
        print("学习看板正在运行或更新，请勿重复启动。")
    except (OSError, ValueError, KeyError, UpdateError) as exc:
        print(f"无法启动看板。{exc}")
    return 1
