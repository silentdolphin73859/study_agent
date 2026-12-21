# timetable-pipeline（JSON 版）

中国高校教务系统**课表通用抓取管线**：任意学校的课表 → 统一 `timetable.json`。

- **只输出 JSON**（schema 1.0）——不再产出 ICS/Excel/CSV/Markdown；
- **不实现登录**：复用浏览器已登录会话（BYOS），不接触账号密码、验证码、2FA；
- **通用架构**：内置适配器 + **HAR 自动提取** + **声明式 generic 配置**，覆盖任意学校；
- **对 AI 友好**：`--json-output` 单行 JSON、固定退出码、`PROMPTS.md` 提供可直接复制给 AI 的提示词。

> 运行时零第三方依赖（Python 3.8+ 标准库）。

---

## 三条路径（任意学校都能落地）

| 路径 | 适用 | 输入 | 命令 |
|---|---|---|---|
| ① 内置适配器 | 华科 HUB / 正方（新/旧）/ 强智 | 浏览器 cURL / Cookie / HAR | `timetable fetch` |
| ② **HAR 自动提取**（最通用） | **任何学校**，无需知道接口 | DevTools 导出的 HAR | `timetable extract` |
| ③ 声明式 generic 配置 | 想长期稳定复用的学校 | 学校 JSON 配置 + 会话 | `timetable fetch --school <id>` |
| ④ 任意 JSON 导入 | 已有课表 JSON（浏览器保存/别人给） | 任意 JSON 文件 | `timetable import --format raw` |

HAR 自动提取是"覆盖所有大学"的关键：工具会扫描 HAR 里所有响应，自动找到最像课表的 JSON 记录数组，并按字段别名（`kcmc`/`courseName`/`课程名称`、`xqj`/`weekday`/`星期`……）归一化。

---

## 快速开始

```bash
cd timetable-pipeline

# 0) 新手引导（含 AI 提示词路径与三条路径说明）
py -3 -m timetable guide

# 1) 离线跑通全部内置路径（HUST / 正方 / 强智 / generic 配置 / HAR）
py -3 -m timetable demo --out out/demo

# 2A) 内置适配器：先看会话与识别结果（不输出 Cookie 值）
py -3 -m timetable inspect --input my_curl.txt
py -3 -m timetable fetch --input my_curl.txt --term 2026-2027-1 --school hust --out out/hust

# 2B) HAR 自动提取（任意学校，推荐新学校先用这条）
py -3 -m timetable extract --har my_timetable.har --term 2026-2027-1 --out out/my

# 2C) 任意 JSON 导入
py -3 -m timetable import --input 课表.json --term 2026-2027-1 --out out/imported
```

每次运行只产出一个文件：`<out>/timetable.json`。

### 获取输入（三选一，都不需要给密码）

1. **cURL（推荐给内置适配器）**：登录教务系统 → 打开课表页 → `F12` → `Network` → 右键任一请求 → *Copy as cURL (bash)* → 存为 `my_curl.txt`
2. **HAR（推荐给任意学校）**：打开课表页 → `F12` → `Network` → `Ctrl+R` 刷新 → 右键 → *Save all as HAR with content* → 存为 `my_timetable.har`
3. **JSON**：在课表接口的响应上右键 → *Save as…* 保存返回内容

会话只在内存中使用，不落盘、不上传。

---

## 输出：timetable.json（schema 1.0）

```json
{
  "schema_version": "1.0",
  "source": {
    "vendor": "hust_hub", "adapter": "hust_hub",
    "university": "华中科技大学", "system": "https://hubs.hust.edu.cn",
    "term": "2026-2027-1", "fetched_at": "2026-12-02T18:54:37",
    "mode": "live", "term_start_date": "2026-08-31", "extra": {}
  },
  "meetings": [
    {
      "course": "高等数学",
      "teacher": "陈老师",
      "location": "教学楼301",
      "weekday": 1,
      "start_period": 5,
      "end_period": 8,
      "weeks": {"weeks": [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16], "raw": "1-16周"},
      "note": null
    }
  ],
  "warnings": []
}
```

- `weekday`：1=周一 … 7=周日
- `weeks.weeks`：**展开后的具体周次**（单双周、多段已处理），`raw` 保留原始写法
- `term_start_date`：第 1 周周一（数据里没有时可为 `null`，可用 `--term-start YYYY-MM-DD` 补）
- `mode`：`live`（实时抓取）/ `fixture`（离线演示）/ `har`（HAR 提取）/ `import`（JSON 导入）

---

## 适配任意一所学校

### 方式 A：HAR（0 配置，马上可用）

```bash
py -3 -m timetable extract --har 课表.har --term 2026-2027-1 --out out/school
```

工具会自动做三件事：

1. 扫描 HAR 里所有响应，自动找到课表 JSON（不依赖接口名）；
2. 若识别到 HUST 的「周列表」结构（`MONDAY/KS/ZC`），直接解析**整学期**课表；
3. 若 HAR 里带有 Cookie，会自动调用按周接口补齐教师名（HUST 专属，失败只记 warning）。

若报 `E_PARSE`：说明 HAR 里没有 JSON 课表（少数学校的课表是 HTML 表格），走方式 B 或 C。

### 方式 B：声明式 generic 配置（长期复用，无需写代码）

在 `timetable/schools/` 新建 `<学校>.json`（示例见 `schools/example_generic.json`）：

```json
{
  "id": "my-university",
  "name": "我的大学",
  "vendor": "generic",
  "adapter": "generic",
  "domains": ["jw.my-university.edu.cn"],
  "base_url": "https://jw.my-university.edu.cn",
  "timezone": "Asia/Shanghai",
  "default_weeks": 16,
  "term_starts": {"2026-2027-1": "2026-09-07"},
  "generic": {
    "request": {
      "method": "POST",
      "path": "/student/timetable",
      "data": {"xnm": "{xnm}", "xqm": "{xqm}"}
    },
    "response": {
      "records": "data.list",
      "term_start_path": "data.termStart",
      "fields": {
        "course": "courseName", "teacher": "teacherName",
        "location": "classroom", "weekday": "weekday",
        "periods": "periods", "weeks": "weeks"
      }
    }
  }
}
```

- 模板变量：`{term}` `{year}` `{semester}` `{semester_cn}` `{xnm}` `{xqm}` `{xqh}` `{xn}` `{xq}`
- `records`：指向记录数组的路径（`data.list`、`kbList` 等）
- `fields`：把统一字段映射到实际字段名；一个字段可给数组（按顺序尝试）
- 不确定字段时：**让 AI 帮你生成**——见 `PROMPTS.md` 的「配置生成提示词」

然后用同一套流程：

```bash
py -3 -m timetable fetch --input my_curl.txt --term 2026-2027-1 --school my-university --out out/my
```

### 方式 C：写一个适配器（约 60 行）

实现 `timetable/adapters/base.py` 的 `Adapter.fetch()`，返回 `AdapterResult(meetings, term_start_date, warnings)`，
再在 `timetable/adapters/__init__.py` 注册、在 `timetable/detect.py` 加 URL 指纹即可。

### 方式 D：任意 JSON 自动提取（第 4 条路径）

```bash
py -3 -m timetable import --input 课表.json --format raw --term 2026-2027-1 --out out/my
```

---

## 内置适配器

| 适配器 | 系统 | 状态 |
|---|---|---|
| `hust_hub` | 华中科技大学 HUB（hubs.hust.edu.cn） | ✅ 真实系统验证（整学期接口 + 按周补充教师） |
| `zfsoft_new` | 正方教务 新版（/jwglxt/） | ✅ 已实现（fixture 验证） |
| `zfsoft_old` | 正方教务 旧版（WebForms） | ⚠️ 实验性（HTML 启发式） |
| `qiangzhi` | 强智科技（/jsxsd/） | ⚠️ 实验性（HTML 启发式） |
| `generic` | 声明式配置驱动的任意系统 | ✅ 已实现 |
| `smartcourse` | 超星/泛雅平台 | 🚧 仅识别；课表建议走 HAR 或教务系统 |
| HAR 提取 | 任意学校 | ✅ 已实现（`timetable extract`） |

---

## 错误码（CLI 退出码）

| 码 | 含义 | 建议动作 |
|---|---|---|
| 0 | 成功 | — |
| 2 | 参数/用法错误（`E_USAGE`） | 修正参数 |
| 3 | 登录态失效（`E_AUTH`） | 重新登录后复制新 cURL |
| 4 | 无法识别系统（`E_DETECT`） | `--school`/`--adapter`，或改用 `extract`/`import` |
| 5 | 解析失败（`E_PARSE`） | 检查 HAR/JSON；改用其他路径 |
| 6 | 已识别但未实现（`E_NOT_IMPLEMENTED`） | 改用 `extract`/`import` 或加适配器 |
| 1 | 网络/其他（`E_HTTP_STATUS`/`E_OTHER`） | 有限重试（≤2 次） |

`--json-output` 时：成功输出单行 JSON，失败输出 `{"ok": false, "code", "message", "detail"}`。

---

## 安全与合规

- **不存储密码、不绕过验证码/2FA**；只复用用户主动提供的已登录会话；
- 会话仅进程内存，不落盘、不上传、不写日志；
- 只请求会话涉及的学校域名；默认 0.3s 请求间隔；
- 仅用于获取**本人**课表，遵守学校规定与《个人信息保护法》，不对外分发他人数据。

## 目录结构

```
timetable-pipeline/
├─ timetable/
│  ├─ cli.py           # 命令入口（inspect/detect/fetch/extract/import/demo/schools/guide）
│  ├─ session.py       # cURL / HAR / Cookie / Netscape 会话解析
│  ├─ http.py          # 标准库 HTTP + 离线 Fixture 回放
│  ├─ detect.py        # 系统识别 + 学校注册表
│  ├─ normalize.py     # 星期/节次/周次/学期归一化
│  ├─ schema.py        # 统一 JSON 模型（schema 1.0）
│  ├─ generic.py       # 声明式通用适配器 + 任意 JSON 提取
│  ├─ harextract.py    # HAR 自动提取
│  ├─ htmlgrid.py      # HTML 表格解析（旧版系统兜底）
│  ├─ adapters/        # 各厂商适配器（hust_hub/zfsoft_*/qiangzhi/generic）
│  └─ schools/         # 学校配置（域名、学期起始、generic 映射）
├─ fixtures/           # 脱敏离线样例（含 demo.har）
├─ tests/              # 48 个 unittest，全离线
├─ PROMPTS.md          # ★ 给 AI 的提示词（新手在 AI 指导下完成）
├─ CONTRACT.md         # ★ 给其他 agent 的 JSON 调用契约
└─ README.md
```

## 测试

```bash
py -3 -m unittest discover -s tests -t . -v
# Ran 48 tests ... OK
```

## 已知限制

- HAR 提取依赖课表数据是 **JSON** 响应；纯 HTML 表格的学校请用 generic/适配器；
- 学期起始日期、周次语义因校而异，JSON 里可能为空（可 `--term-start` 补）；
- `zfsoft_old` / `qiangzhi` 为启发式解析，字段可能偏差，建议抽查；
- 课表若含调课/补课等特殊记录，会按原始数据保留，可按需在 JSON 上二次筛选。
