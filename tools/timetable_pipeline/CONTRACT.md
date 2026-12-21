# Agent 调用契约（timetable-pipeline，JSON-only）

本文件是给其他 AI agent / 自动化流程的稳定接口说明。
**任何 agent 只需按本契约调用 CLI，不应依赖内部 Python 模块。**

版本：`pipeline 0.2.0`，`timetable.json schema 1.0`。

---

## 1. 工具定位

输入：用户主动提供的**浏览器已登录会话**（cURL / HAR / Cookie），或用户保存的课表 JSON/HAR
输出：**唯一产物** `<out>/timetable.json`（schema 1.0）

不变量（保证）：

1. 不接收账号密码，不做登录、不处理验证码；
2. 会话仅进程内存，**不落盘**；
3. 只访问用户会话涉及的学校域名；
4. 除 `--out` 指定目录外不写文件；
5. 同一输入多次执行结果确定（`fetched_at` 除外）；
6. 失败返回非 0 退出码 + 可解析 JSON（配合 `--json-output`）。

---

## 2. 命令契约

所有命令支持 `--json-output`：stdout 只输出**单行 JSON**。

| 命令 | 必填 | 关键参数 | 产物 |
|---|---|---|---|
| `inspect` | `--input` | `--url`、`--school` | 会话摘要 + 识别结果（不含 Cookie 值） |
| `detect` | `--input` | `--url` | `{ok, detection:{vendor,adapter,confidence}}` |
| `fetch` | `--input`、`--term` | `--school`、`--adapter`、`--base-url`、`--term-start`、`--out` | `out/timetable.json` |
| `extract` | `--har`、`--term` | `--school`、`--term-start`、`--out` | `out/timetable.json` |
| `import` | `--input` | `--format auto/schema/hub/raw`、`--term`、`--school`、`--term-start`、`--out` | `out/timetable.json` |
| `demo` | — | `--out` | `out/<case>/timetable.json`（5 个离线样例） |
| `schools` | — | `--json-output` | 学校配置列表 |
| `guide` | — | — | 新手引导文本（含 PROMPTS.md 路径） |
| `version` | — | — | 版本字符串 |

`--input` 支持文件路径或 `-`（stdin）。`--term` 接受 `2026-2027-1` / `2026-1` / `20261` / `2026秋`。

### 三条抓取路径（agent 选路规则）

1. `timetable schools` 里找到目标学校 → 用 `fetch` + 用户提供 cURL；
2. 找不到学校 / 用户不想抓 cURL → 让用户导出 **HAR**，用 `extract`（最通用）；
3. 用户已有课表 JSON → 用 `import --format raw`（任意 JSON 自动提取）或 `hub`（HUST 原始 JSON）。

---

## 3. 成功 / 失败输出

`fetch/extract/import` 在 `--json-output` 模式下成功输出：

```json
{"ok": true, "source": {...}, "stats": {"meetings": 59, "courses": 16, "week_min": 2, "week_max": 20, "term_start_date": "2026-08-31"}, "warnings": [], "files": {"json": "out/hub/timetable.json"}}
```

失败输出（退出码见下表）：

```json
{"ok": false, "code": "E_AUTH", "message": "登录态无效或已过期", "detail": "请重新登录后复制新的 cURL"}
```

| exit | code | 语义 | agent 应对 |
|---|---|---|---|
| 2 | `E_USAGE` | 参数错误 | 修正参数，不要重试 |
| 3 | `E_AUTH` | 会话失效 | 请用户重新登录并提供新 cURL |
| 4 | `E_DETECT` | 系统未知 | 改用 `extract` / `import --format raw`，或请求学校配置 |
| 5 | `E_PARSE` | 数据解析失败 | 检查输入；改用另一条路径 |
| 6 | `E_NOT_IMPLEMENTED` | 未实现 | 降级到 `extract` / `import` |
| 1 | `E_HTTP_STATUS`/`E_OTHER` | 网络/其他 | 有限次重试（建议 ≤2，指数退避） |

**重试规则**：只有 exit 1 建议重试；3/4/5/6 重试无意义。

---

## 4. 输出 schema（timetable.json v1.0）

```json
{
  "schema_version": "1.0",
  "source": {
    "vendor": "hust_hub", "adapter": "hust_hub",
    "university": "华中科技大学", "system": "https://hubs.hust.edu.cn",
    "term": "2026-2027-1", "fetched_at": "ISO8601", "mode": "live|fixture|har|import",
    "term_start_date": "YYYY-MM-DD|null", "extra": {}
  },
  "meetings": [
    {
      "course": "string",
      "teacher": "string|null",
      "location": "string|null",
      "weekday": 1,
      "start_period": 1,
      "end_period": 2,
      "weeks": {"weeks": [1, 2, 3], "raw": "1-3周"},
      "note": "string|null",
      "extras": {}
    }
  ],
  "warnings": ["string"]
}
```

语义：

- `weekday`：1..7（周一..周日）
- `weeks.weeks`：**已展开**的周次列表（单双周/多段已处理）
- `term_start_date`：第 1 周周一；可能为 `null`（可用 `--term-start` 补）
- `extras` 为各来源附加字段（课程编号等），可能不存在

**兼容策略**：`schema_version` 主版本不变时只做新增字段；agent 应忽略未知字段。

---

## 5. 推荐调用流程（伪代码）

```python
def get_timetable(kind, payload, term, out_dir):
    if kind == "curl":
        r = run(["py", "-3", "-m", "timetable", "inspect",
                 "--input", payload, "--json-output"])
        info = json.loads(r.stdout)
        if not info["ok"]:
            raise SessionError(info)
        school = info["school"]["id"] if info.get("school") else None
        cmd = ["fetch", "--input", payload, "--term", term,
               "--out", out_dir, "--json-output"]
        if school:
            cmd += ["--school", school]
    elif kind == "har":
        cmd = ["extract", "--har", payload, "--term", term,
               "--out", out_dir, "--json-output"]
    else:  # json
        cmd = ["import", "--input", payload, "--format", "raw",
               "--term", term, "--out", out_dir, "--json-output"]
    r = run(["py", "-3", "-m", "timetable"] + cmd)
    data = json.loads(r.stdout)
    if not data.get("ok"):
        if data.get("code") == "E_AUTH":
            raise NeedReLogin()
        raise FetchError(data)
    return json.load(open(os.path.join(out_dir, "timetable.json")))
```

注意：**不要**把 cURL / Cookie 内容打印到日志；会话用完即弃。

---

## 6. 作为 DSH skill 使用（可选）

把本文件作为 skill 的 instructions 主体，skill 中仅声明：

- 触发场景：用户请求「获取/导出我的课表」；
- 输入：用户会话（cURL/HAR）或课表 JSON，及学期；
- 执行：按第 5 节流程调用 CLI；
- 输出：`timetable.json`，向用户汇报 course 数、周次范围、warnings。

其他 agent 不需要了解 Python 内部实现。

---

## 7. 扩展点（维护者）

新增内置适配器只需实现：

```python
class Adapter:
    name: str
    vendor: str
    def fetch(self, http, session, school: dict|None, term: str) -> AdapterResult: ...
```

`AdapterResult` 字段：`meetings: List[Meeting]`、`term_start_date: date|None`、`warnings: List[str]`、`meta: dict`。

新增学校也可以**不写代码**：在 `timetable/schools/<id>.json` 写 `generic` 配置（见 README 方式 B）。

约束：

- 不得在适配器内落盘会话/凭据；
- 遇到登录失效必须抛 `AuthError`（不要静默返回空课表）；
- 解析失败尽量把原始片段写入 `warnings`，方便用户与 AI 排查。
