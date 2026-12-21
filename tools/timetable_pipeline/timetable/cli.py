"""命令行入口（JSON-only）。

所有命令的最终产物只有一个文件：``timetable.json``（schema 1.0）。

子命令：
    inspect  查看会话摘要与系统识别（不输出 Cookie 值）
    detect   单独识别教务系统类型
    fetch    用会话 + 适配器抓取课表（内置厂商适配器 / 声明式 generic）
    extract  从 HAR 自动提取课表（任意学校，无需 Cookie）
    import   导入任意课表 JSON（浏览器保存的接口返回 / HUST 原始 JSON / 本工具 JSON）
    demo     离线跑通全部内置路径
    schools  列出学校配置
    guide    打印新手引导与 AI 提示词位置
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from types import SimpleNamespace
from typing import Dict, List, Optional
from urllib.parse import urlparse

from . import __version__
from .adapters import adapter_names, get_adapter
from .detect import default_schools_dir, detect_session, load_schools, resolve_school
from .errors import DetectError, ParseError, TimetableError, UsageError
from .generic import extract_meetings
from .harextract import extract_from_har
from .http import FixtureHttp, HttpClient
from .normalize import term_start_date, to_xqh
from .schema import Source, Timetable
from .session import load_session, parse_cookie, parse_curl, parse_har

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SCHOOLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schools")
PROMPTS_PATH = os.path.join(REPO_ROOT, "PROMPTS.md")

DEMO_CASES = [
    {
        "name": "hust",
        "kind": "adapter",
        "session": "fixtures/curl_hust.txt",
        "school": "hust",
        "adapter": "hust_hub",
        "term": "2026-2027-1",
        "fixtures": {
            "schedule/getStudentScheduleByXqh": "fixtures/hust_weeks.json",
            "getStudentScheduleByzc": "fixtures/hust_byzc.json",
        },
    },
    {
        "name": "zfsoft",
        "kind": "adapter",
        "session": "fixtures/curl_zfsoft.txt",
        "school": "demo_zfsoft",
        "adapter": "zfsoft_new",
        "term": "2026-2027-1",
        "fixtures": {"xskbcx_cxXsgrkb": "fixtures/zfsoft_kb.json"},
    },
    {
        "name": "qiangzhi",
        "kind": "adapter",
        "session": "fixtures/curl_qiangzhi.txt",
        "school": "demo_qiangzhi",
        "adapter": "qiangzhi",
        "term": "2026-2027-1",
        "fixtures": {"xskb_list.do": "fixtures/qiangzhi_kb.html"},
    },
    {
        "name": "generic",
        "kind": "adapter",
        "session": "fixtures/curl_generic.txt",
        "school": "example_generic",
        "adapter": "generic",
        "term": "2026-2027-1",
        "fixtures": {"student/timetable": "fixtures/generic_schedule.json"},
    },
    {
        "name": "har",
        "kind": "har",
        "har": "fixtures/demo.har",
        "school": "demo_zfsoft",
        "term": "2026-2027-1",
    },
]


# ------------------------------------------------------------------ helpers
def _load_session_input(path: str):
    if path == "-":
        text = sys.stdin.read()
        stripped = text.lstrip()
        if stripped.startswith("{"):
            return parse_har(text)
        if "curl " in text:
            return parse_curl(text)
        return parse_cookie(text)
    return load_session(path)


def _schools(args) -> Dict[str, dict]:
    schools_dir = getattr(args, "schools_dir", None) or DEFAULT_SCHOOLS_DIR
    schools = load_schools(schools_dir)
    if not schools and schools_dir == DEFAULT_SCHOOLS_DIR:
        schools = load_schools(default_schools_dir())
    return schools


def _prepare(args):
    session = _load_session_input(args.input)
    schools = _schools(args)
    school = resolve_school(session, schools, getattr(args, "school", None), getattr(args, "base_url", None))
    detection = detect_session(session, getattr(args, "url", "") or getattr(args, "base_url", "") or "")
    detected_adapter = detection.adapter if detection.vendor != "unknown" else ""
    adapter_name = getattr(args, "adapter", None) or detected_adapter or (school or {}).get("adapter")
    if not adapter_name or adapter_name == "unknown":
        raise DetectError(
            "无法自动识别教务系统",
            detail=(
                "请用 --school <id> 指定学校，或 --adapter 指定适配器；"
                f"可用: {', '.join(adapter_names())}。当前注册学校: "
                + (", ".join(sorted(schools)) or "无")
            ),
        )
    return session, school, get_adapter(adapter_name), detection


def _apply_time_context(timetable: Timetable, school: Optional[dict], args, adapter=None, term: str = "") -> None:
    if getattr(args, "term_start", None):
        timetable.source.term_start_date = term_start_date(args.term_start).isoformat()
    elif not timetable.source.term_start_date and school:
        starts = school.get("term_starts") or {}
        value = starts.get(timetable.source.term or term) if isinstance(starts, dict) else None
        if value:
            timetable.source.term_start_date = term_start_date(value).isoformat()
        elif adapter is not None and hasattr(adapter, "resolve_term_start"):
            fallback = adapter.resolve_term_start(school, timetable.source.term or term)
            if fallback:
                timetable.source.term_start_date = fallback.isoformat()


def _finalize(timetable: Timetable, school: Optional[dict], args, adapter=None) -> Timetable:
    _apply_time_context(timetable, school, args, adapter, timetable.source.term)
    timetable.merge_same()
    problems = timetable.validate()
    if problems:
        timetable.warnings.append("数据校验提示: " + "；".join(problems[:5]))
    return timetable


def _build_timetable(adapter, http, session, school, term, args, mode="live") -> Timetable:
    result = adapter.fetch(http, session, school, term)
    source = Source(
        vendor=adapter.vendor,
        adapter=adapter.name,
        university=(school or {}).get("name") or "",
        system=(school or {}).get("base_url") or getattr(session, "base_url", ""),
        term=str(term),
        fetched_at=datetime.now().isoformat(timespec="seconds"),
        mode=mode,
    )
    timetable = Timetable(source=source, meetings=list(result.meetings), warnings=list(result.warnings))
    if result.term_start_date:
        timetable.source.term_start_date = result.term_start_date.isoformat()
    return _finalize(timetable, school, args, adapter)


def _enrich_hust_from_har(raw: str, result, args) -> None:
    """HUST 的 HAR 里含 Cookie 时，顺带调按周接口补齐教师名（失败只记 warning）。"""
    url = str(result.meta.get("url") or "")
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    if not base:
        result.warnings.append("无法从 HAR 推断 HUB 域名，跳过教师补充")
        return
    try:
        session = parse_har(raw)
    except Exception as exc:  # noqa: BLE001 - 尽力而为
        result.warnings.append(f"HAR 中未找到可用会话，跳过教师补充：{exc}")
        return
    if not session.cookies:
        result.warnings.append("HAR 中没有 Cookie，跳过教师补充（教师字段可能为空）")
        return
    try:
        client = HttpClient(
            session,
            timeout=float(getattr(args, "timeout", 30.0)),
            min_interval=float(getattr(args, "min_interval", 0.3)),
        )
        get_adapter("hust_hub").enrich_teachers(
            client, base, to_xqh(args.term), result.meetings, result.warnings
        )
    except Exception as exc:  # noqa: BLE001 - 网络/结构问题不影响主流程
        result.warnings.append(f"HAR 教师补充失败（可忽略）：{exc}")


def _build_timetable_from_har(path: str, school: Optional[dict], term: str, args) -> Timetable:
    if not os.path.isfile(path):
        raise UsageError(f"找不到 HAR 文件: {path}")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    result = extract_from_har(raw, default_weeks=int((school or {}).get("default_weeks") or 16))
    if result.meta.get("kind") == "hust" and term:
        _enrich_hust_from_har(raw, result, args)
    source = Source(
        vendor="generic_har",
        adapter="har",
        university=(school or {}).get("name") or "",
        system="har",
        term=str(term),
        fetched_at=datetime.now().isoformat(timespec="seconds"),
        mode="har",
    )
    timetable = Timetable(source=source, meetings=list(result.meetings), warnings=list(result.warnings))
    if result.term_start_date:
        timetable.source.term_start_date = result.term_start_date.isoformat()
    return _finalize(timetable, school, args)


def _write_json(timetable: Timetable, outdir: str) -> Dict[str, str]:
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "timetable.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(timetable.to_json())
    return {"json": path}


def _print_result(timetable: Timetable, files: Dict[str, str], json_output: bool) -> None:
    stats = timetable.stats()
    if json_output:
        print(json.dumps({
            "ok": True,
            "source": timetable.source.to_dict(),
            "stats": stats,
            "warnings": timetable.warnings,
            "files": files,
        }, ensure_ascii=False))
        return
    label = timetable.source.university or timetable.source.vendor
    print(f"✔ 课表提取完成：{label} · {timetable.source.term}")
    print(f"  课程条目 {stats['meetings']} 个 / 课程 {stats['courses']} 门 / "
          f"周次 {stats['week_min']}-{stats['week_max']} / 第1周周一 {stats['term_start_date'] or '未知'}")
    for name, path in files.items():
        print(f"  [{name}] {path}")
    for warning in timetable.warnings:
        print(f"  ⚠ {warning}")


# ------------------------------------------------------------------ commands
def _cmd_inspect(args) -> int:
    session = _load_session_input(args.input)
    detection = detect_session(session, getattr(args, "url", "") or "")
    school = resolve_school(session, _schools(args), getattr(args, "school", None))
    payload = {
        "ok": True,
        "session": session.summary(),
        "detection": detection.to_dict(),
        "school": {"id": school.get("id"), "name": school.get("name")} if school else None,
        "supported": adapter_names(),
    }
    if args.json_output:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("会话来源：", payload["session"]["source"])
        print("基础 URL：", payload["session"]["base_url"] or "-")
        print("Cookie 数量：", payload["session"]["cookie_count"], "（仅显示名称，不输出值）")
        print("Cookie 名称：", ", ".join(payload["session"]["cookie_names"]) or "-")
        print("识别结果：", payload["detection"]["vendor"], "->", payload["detection"]["adapter"],
              f"(confidence {payload['detection']['confidence']})")
        print("匹配学校：", (school or {}).get("id") or "-", (school or {}).get("name") or "")
    return 0


def _cmd_detect(args) -> int:
    session = _load_session_input(args.input)
    detection = detect_session(session, getattr(args, "url", "") or "")
    school = resolve_school(session, _schools(args), getattr(args, "school", None))
    payload = {
        "ok": True,
        "detection": detection.to_dict(),
        "school": {"id": school.get("id"), "name": school.get("name")} if school else None,
    }
    print(json.dumps(payload, ensure_ascii=False) if args.json_output else json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_fetch(args) -> int:
    session, school, adapter, detection = _prepare(args)
    client = HttpClient(session, timeout=float(getattr(args, "timeout", 30.0)),
                        min_interval=float(getattr(args, "min_interval", 0.3)))
    timetable = _build_timetable(adapter, client, session, school, args.term, args, mode="live")
    files = _write_json(timetable, args.out)
    _print_result(timetable, files, args.json_output)
    return 0


def _cmd_extract(args) -> int:
    schools = _schools(args)
    school = resolve_school(None, schools, args.school) if getattr(args, "school", None) else None
    timetable = _build_timetable_from_har(args.har, school, args.term, args)
    files = _write_json(timetable, args.out)
    _print_result(timetable, files, args.json_output)
    return 0


def _cmd_import(args) -> int:
    path = args.input
    if not os.path.isfile(path):
        raise UsageError(f"找不到导入文件: {path}")
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    schools = _schools(args)
    school = resolve_school(None, schools, args.school) if getattr(args, "school", None) else None
    term = args.term or ""
    default_weeks = int((school or {}).get("default_weeks") or 16)

    data = None
    fmt = args.format
    if fmt == "auto" or fmt in ("schema", "hub"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ParseError(f"不是合法 JSON：{exc}") from exc
        if fmt == "auto":
            from .adapters.hust_hub import looks_like_hust_payload

            if isinstance(data, dict) and "meetings" in data:
                fmt = "schema"
            elif looks_like_hust_payload(data):
                fmt = "hub"
            else:
                fmt = "raw"

    if fmt == "schema":
        if not (isinstance(data, dict) and "meetings" in data):
            raise ParseError("不是 timetable-pipeline JSON（缺少 meetings 字段）")
        timetable = Timetable.from_dict(data)
        timetable.source.mode = "import"
        timetable.source.term = timetable.source.term or term
    elif fmt == "hub":
        from .adapters.hust_hub import HustHubAdapter

        result = HustHubAdapter().parse_payload(data, school)
        timetable = Timetable(
            source=Source(
                vendor="hust_hub", adapter="hust_hub_raw",
                university=(school or {}).get("name") or "",
                system="", term=term,
                fetched_at=datetime.now().isoformat(timespec="seconds"),
                mode="import",
            ),
            meetings=list(result.meetings),
            warnings=list(result.warnings),
        )
        if result.term_start_date:
            timetable.source.term_start_date = result.term_start_date.isoformat()
    else:  # raw：任意 JSON 自动提取
        meetings, warnings, info = extract_meetings(data, default_weeks)
        timetable = Timetable(
            source=Source(
                vendor="generic_json", adapter="raw",
                university=(school or {}).get("name") or "",
                system="", term=term,
                fetched_at=datetime.now().isoformat(timespec="seconds"),
                mode="import",
            ),
            meetings=list(meetings),
            warnings=list(warnings),
        )
        timetable.source.extra.update({k: v for k, v in info.items() if k in ("score", "path", "records")})
    timetable = _finalize(timetable, school, args)
    files = _write_json(timetable, args.out)
    _print_result(timetable, files, args.json_output)
    return 0


def _cmd_schools(args) -> int:
    schools = _schools(args)
    if args.json_output:
        print(json.dumps({"ok": True, "schools": schools}, ensure_ascii=False))
        return 0
    if not schools:
        print("未找到学校配置")
        return 0
    for sid in sorted(schools):
        s = schools[sid]
        print(f"{sid:16s} {s.get('name', ''):14s} adapter={s.get('adapter', '-')} base={s.get('base_url', '-')}")
    return 0


def _cmd_demo(args) -> int:
    schools = _schools(args)
    failures = 0
    for case in DEMO_CASES:
        try:
            school = schools.get(case["school"])
            if not school:
                raise UsageError(f"demo 缺少学校配置: {case['school']}")
            outdir = os.path.join(args.out, case["name"])
            ns = SimpleNamespace(term_start=None)
            if case["kind"] == "har":
                timetable = _build_timetable_from_har(os.path.join(REPO_ROOT, case["har"]), school, case["term"], ns)
            else:
                session = load_session(os.path.join(REPO_ROOT, case["session"]))
                adapter = get_adapter(case["adapter"])
                fixture = FixtureHttp({key: os.path.join(REPO_ROOT, rel) for key, rel in case["fixtures"].items()})
                timetable = _build_timetable(adapter, fixture, session, school, case["term"], ns, mode="fixture")
            files = _write_json(timetable, outdir)
            print(f"✔ demo[{case['name']}] {len(timetable.meetings)} 条 -> {files['json']}")
        except TimetableError as exc:
            failures += 1
            print(f"✘ demo[{case['name']}] {exc.code}: {exc.message}", file=sys.stderr)
    return 0 if failures == 0 else 1


def _cmd_guide(args) -> int:
    lines = [
        "timetable-pipeline · 新手引导（JSON-only）",
        "",
        "最简单的一条路：拿到你的课表 JSON —— 三种方式任选其一：",
        "  A. 内置适配器（华科 HUB / 正方 / 强智）：timetable inspect → timetable fetch",
        "  B. HAR 自动提取（任何学校）：timetable extract --har 课表.har --term 2026-2027-1 --out out/x",
        "  C. 任意 JSON 导入：timetable import --input 课表.json --term 2026-2027-1 --out out/x",
        "",
        "输出只有一个文件：<out>/timetable.json（schema 1.0）。",
        "",
        f"给 AI 的提示词在：{PROMPTS_PATH}",
        "  - 「总控提示词」：复制给任意 AI，它会一步步指导你完成",
        "  - 「抓 HAR 提示词」：手把手教你导出课表 HAR",
        "  - 「排错提示词」：登录失效/识别失败/解析失败时用",
        "",
        "先跑一遍离线示例：timetable demo --out out/demo",
    ]
    print("\n".join(lines))
    return 0


def _cmd_version(args) -> int:
    print(f"timetable-pipeline {__version__} (JSON-only)")
    return 0


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="timetable",
        description="中国高校教务系统课表通用抓取管线（BYOS，仅输出 JSON）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p, input_required=True):
        p.add_argument("--input", required=input_required,
                       help="会话文件（cURL / HAR / Cookie / Netscape cookies.txt），'-' 表示 stdin")
        p.add_argument("--school", help="学校配置 id（见 schools 子命令）")
        p.add_argument("--schools-dir", help="自定义学校配置目录")
        p.add_argument("--base-url", help="覆盖教务系统根地址")
        p.add_argument("--json-output", action="store_true", help="输出单行 JSON（便于 agent 解析）")

    p_inspect = sub.add_parser("inspect", help="查看会话摘要与识别结果（不输出 Cookie 值）")
    add_common(p_inspect)
    p_inspect.add_argument("--url", help="用于识别系统的 URL 提示")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_detect = sub.add_parser("detect", help="识别教务系统类型")
    add_common(p_detect)
    p_detect.add_argument("--url", help="用于识别系统的 URL 提示")
    p_detect.set_defaults(func=_cmd_detect)

    p_fetch = sub.add_parser("fetch", help="用会话 + 适配器抓取课表（输出 JSON）")
    add_common(p_fetch)
    p_fetch.add_argument("--term", required=True, help="学期，如 2026-2027-1 或 20261")
    p_fetch.add_argument("--adapter", help="强制指定适配器（含 generic）")
    p_fetch.add_argument("--url", help="系统识别提示 URL")
    p_fetch.add_argument("--term-start", help="第 1 周周一，YYYY-MM-DD")
    p_fetch.add_argument("--out", default="out", help="输出目录（默认 out）")
    p_fetch.add_argument("--timeout", type=float, default=30.0)
    p_fetch.add_argument("--min-interval", type=float, default=0.3, help="请求最小间隔秒数")
    p_fetch.set_defaults(func=_cmd_fetch)

    p_extract = sub.add_parser("extract", help="从 HAR 自动提取课表（任意学校，无需 Cookie）")
    p_extract.add_argument("--har", required=True, help="DevTools 导出的 HAR 文件")
    p_extract.add_argument("--term", required=True, help="学期，如 2026-2027-1")
    p_extract.add_argument("--school", help="学校配置 id（用于学期起始/默认周数）")
    p_extract.add_argument("--schools-dir")
    p_extract.add_argument("--term-start", help="第 1 周周一 YYYY-MM-DD")
    p_extract.add_argument("--out", default="out")
    p_extract.add_argument("--json-output", action="store_true")
    p_extract.set_defaults(func=_cmd_extract)

    p_import = sub.add_parser("import", help="导入任意课表 JSON（输出 JSON）")
    p_import.add_argument("--input", required=True)
    p_import.add_argument("--format", choices=["auto", "schema", "hub", "raw"], default="auto",
                          help="auto/schema（本工具 JSON）/hub（HUST 原始）/raw（任意 JSON 自动提取）")
    p_import.add_argument("--term", help="学期（raw/hub 导入时建议填写）")
    p_import.add_argument("--school", help="学校配置 id（用于学期起始/默认周数）")
    p_import.add_argument("--schools-dir")
    p_import.add_argument("--term-start", help="第 1 周周一 YYYY-MM-DD")
    p_import.add_argument("--out", default="out")
    p_import.add_argument("--json-output", action="store_true")
    p_import.set_defaults(func=_cmd_import)

    p_demo = sub.add_parser("demo", help="离线跑通全部内置路径（适配器/声明式配置/HAR）")
    p_demo.add_argument("--out", default=os.path.join("out", "demo"))
    p_demo.add_argument("--schools-dir")
    p_demo.set_defaults(func=_cmd_demo)

    p_guide = sub.add_parser("guide", help="打印新手引导与 AI 提示词位置")
    p_guide.set_defaults(func=_cmd_guide)

    p_schools = sub.add_parser("schools", help="列出内置学校配置")
    p_schools.add_argument("--schools-dir")
    p_schools.add_argument("--json-output", action="store_true")
    p_schools.set_defaults(func=_cmd_schools)

    p_version = sub.add_parser("version", help="版本")
    p_version.set_defaults(func=_cmd_version)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except TimetableError as exc:
        if getattr(args, "json_output", False):
            print(json.dumps(exc.to_dict(), ensure_ascii=False))
        else:
            print(f"错误 [{exc.code}]: {exc.message}", file=sys.stderr)
            if exc.detail:
                print(f"说明: {exc.detail}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
