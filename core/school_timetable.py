"""Bridge to the bundled timetable CLI, with an optional local override."""

import json
import os
from pathlib import Path
import subprocess
import sys

from . import config, timetable


def bundled_root():
    return (config.BUNDLE_ROOT / "tools" / "timetable_pipeline").resolve()


def pipeline_root():
    location = os.environ.get("STUDY_TIMETABLE_PIPELINE", "").strip()
    root = Path(location).expanduser().resolve() if location else bundled_root()
    if not all((root / "timetable" / f).is_file() for f in ("__main__.py", "cli.py")):
        if location:
            raise ValueError("外部课表目录无效。请检查数据目录 .env 中的 STUDY_TIMETABLE_PIPELINE，或清空此项使用内置管线。")
        raise ValueError("内置课表程序缺失，请从正式版恢复 tools/timetable_pipeline 目录。")
    return root


def output_root(root):
    # Keep personal exports out of the installation and the distributed source.
    # External checkouts retain their original output convention.
    if root == bundled_root():
        parent = config.ROOT.resolve()
        folder = parent / "timetable" / "out"
    else:
        parent = root
        folder = root / "out"
    resolved = folder.resolve()
    if not resolved.is_relative_to(parent):
        raise ValueError("课表输出目录无效。")
    return resolved


def prepare(payload):
    if not isinstance(payload, dict):
        raise ValueError("请提交教务课表。")
    mode = payload.get("mode")
    content = payload.get("content")
    term = timetable._term(payload.get("term", ""))
    start = timetable._date(payload.get("term_start_date", ""))
    if mode not in ("offline", "live") or not isinstance(content, str) or not content.strip():
        raise ValueError("请上传 HAR、JSON，或粘贴教务课表请求。")
    if len(content.encode("utf-8")) > (64 * 1024 if mode == "live" else 16 * 1024 * 1024):
        raise ValueError("文件太大，请只导出课表页的请求或直接保存接口的 JSON 响应。")
    if mode == "live" and not term:
        raise ValueError("在线读取需要指定学期。")
    root = pipeline_root()
    bridge = config.BUNDLE_ROOT / "tools" / "school_timetable_bridge.py"
    try:
        process = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(bridge)],
            cwd=root, input=json.dumps({"mode": mode, "content": content, "term": term, "term_start_date": start},
                                       ensure_ascii=False), encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=110 if mode == "live" else 30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise ValueError("读取教务课表超时，可以重新读取或改为导入 HAR / JSON。") from None
    except OSError:
        raise ValueError("无法启动本机课表抓取管线。") from None
    try:
        data = json.loads(process.stdout)
    except (TypeError, ValueError):
        data = None
    if process.returncode or not isinstance(data, dict):
        raise ValueError("课表管线没有返回可用结果。")
    if data.get("error"):
        raise ValueError(data["error"])
    try:
        return timetable.stage_import(data)
    except (AttributeError, KeyError, TypeError):
        raise ValueError("课表管线返回了格式不完整的课程安排。") from None
