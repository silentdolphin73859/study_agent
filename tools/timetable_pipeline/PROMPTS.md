# AI 提示词（新手在 AI 指导下完成课表抓取）

> 用法：把下面的提示词**整段复制给任意 AI**（ChatGPT / Claude / DeepSeek / 本机 agent 均可），
> 并把 `{PIPELINE_DIR}` 替换成管线目录（例如 `C:\StudyAgent\tools\timetable_pipeline`）。
> AI 会按提示词调用本地命令、一步步教你操作。全程**不需要把密码发给 AI**。

占位符：

- `{PIPELINE_DIR}`：管线目录绝对路径
- `{TERM}`：学期，如 `2026-2027-1`
- `{SCHOOL}`：学校 id（`py -3 -m timetable schools` 里能查到）

---

## 提示词 1：总控（首次使用，最推荐先发这个）

```text
你是我的「课表抓取助手」。我本机有一个命令行工具 timetable-pipeline（JSON-only 版），
目录：{PIPELINE_DIR}，Python 命令用 `py -3`。

我的目标：拿到我的大学课表，最终得到 {PIPELINE_DIR}\out\<学校>\timetable.json。

请严格按下面的流程带我完成，每一步只给我「完整可复制的命令」和「应该看到什么」：

第 1 步：先确认工具可用
  运行：cd {PIPELINE_DIR} && py -3 -m timetable --help
  再运行：py -3 -m timetable schools
  告诉我内置支持哪些学校（华科 HUB / 正方 / 强智 / generic）。

第 2 步：问我两个问题：我的学校名称、当前学期（如 2026-2027-1）。

第 3 步：选择路径（按优先级）：
  A. 如果我的学校在内置列表里：
     让我在浏览器登录教务系统并打开课表页，按 F12 → Network → 右键任一请求 →
     Copy as cURL (bash)，粘贴保存为 my_curl.txt；
     然后让我运行：
       py -3 -m timetable inspect --input my_curl.txt
       py -3 -m timetable fetch --input my_curl.txt --term {TERM} --school {SCHOOL} --out out/{SCHOOL}
  B. 如果我的学校不在列表里（或 A 失败）：
     指导我导出 HAR（见提示词 2），然后运行：
       py -3 -m timetable extract --har my_timetable.har --term {TERM} --out out/my
  C. 如果我有现成的课表 JSON：
       py -3 -m timetable import --input 课表.json --term {TERM} --format raw --out out/my

第 4 步：看到输出后，检查 timetable.json：
  用 Python 读出并汇报：课程数、条目数、周次范围、缺失 teacher/location 的比例、warnings。
  如果全部为空或明显不对，按错误码处理：
   E_AUTH → 重新登录并复制新 cURL；
   E_DETECT → 改用 extract（HAR）或 import（JSON）；
   E_PARSE → 检查 HAR/JSON 是否是课表数据；
   E_NOT_IMPLEMENTED → 改用 extract/import；
   E_HTTP_STATUS → 稍后重试（最多 2 次）。

安全要求：
- 不要向我索要密码、验证码；
- 会话/cURL/HAR 用完提醒我删除；
- 只调用本地命令，不要上传我的任何数据；
- 不要编造文件内容，所有结论以命令实际输出为准。
```

---

## 提示词 2：手把手教我导出 HAR（给 AI，用于方式 B）

```text
请一步一步教我，为「timetable-pipeline」导出课表页面的 HAR 文件（用于任意学校自动提取课表）。
我使用 Edge 或 Chrome 浏览器。请按顺序给我清晰指令：

1. 打开学校教务系统，登录，进入「我的课表/课表查询」页面；
2. 在课表页面上按 F12 打开开发者工具，切到「网络 / Network」；
3. 按 Ctrl+R 刷新页面，等课表完整显示（列表里出现很多请求）；
4. 在 Network 面板的请求列表上点右键，选择
   「Save all as HAR with content / 全部另存为 HAR（含内容）」；
5. 把文件保存到 {PIPELINE_DIR}\my_timetable.har（如果不是这个路径，告诉我实际路径）。

保存完成后，请让我运行：
  cd {PIPELINE_DIR}
  py -3 -m timetable extract --har my_timetable.har --term {TERM} --out out/my

并解释可能结果：
- 成功：stdout 是 {"ok": true, ...}，产物是 out/my/timetable.json；
- 如果学校是华中科技大学（HUST）：工具会自动解析「整学期课表」；
  HAR 中含 Cookie 时还会自动补教师（会多出约 19 次请求，若不想联网可忽略教师字段）；
- E_PARSE：说明 HAR 里没有 JSON 课表（可能是 HTML 表格课表），请建议改用学校配置（generic）或联系维护者。
```

---

## 提示词 3：排错（把错误信息贴给 AI）

```text
我在运行 timetable-pipeline 时遇到错误，下面是完整错误输出（JSON 或 stderr）：

<把错误原样粘贴在这里>

请按以下规则帮我排查，并只给出「下一步该执行的命令」：
1. 先看 code / 退出码：
   - E_AUTH：登录态失效 → 让我重新登录教务系统，重新复制 cURL（或重新导出 HAR）；
   - E_DETECT：识别不了系统 → 运行 `py -3 -m timetable schools` 查学校；
     不在列表就改用 `py -3 -m timetable extract --har ...`；
   - E_PARSE：数据格式不对 → 检查 HAR/JSON 是否为课表数据；
     也可改用 `py -3 -m timetable import --input xxx.json --format raw`；
   - E_NOT_IMPLEMENTED：该系统暂不支持 → 改用 extract/import；
   - E_HTTP_STATUS/E_OTHER：网络问题 → 稍后重试，最多 2 次。
2. 修复后让我重跑同一命令，确认 stdout 是 {"ok": true, ...}。
3. 如果仍然失败，请给出「最小可复现信息」清单（命令、错误输出、HAR 是否含 JSON），
   让我把这段信息交给维护者/AI 继续分析。
```

---

## 提示词 4：让 AI 为新学校生成 generic 配置（维护者用）

```text
下面是一所高校课表接口返回的 JSON 样例（可能已脱敏）：

<粘贴 JSON 样例>

请为 timetable-pipeline 生成学校配置文件，保存为：
{PIPELINE_DIR}\timetable\schools\<学校id>.json

要求：
1. 顶层字段：
   id / name / university / vendor="generic" / adapter="generic" /
   domains / base_url / timezone="Asia/Shanghai" / default_weeks / term_starts
2. generic.request：method / path / params 或 data；
   参数用模板变量：{year} {semester} {semester_cn} {xnm} {xqm} {xqh} {xn} {xq} {term}
3. generic.response：
   records = 指向「课程记录数组」的路径（例如 kbList、data.list、rows）
   fields = 把 course/teacher/location/weekday/periods/weeks（或 start_week/end_week/periods 拆法）
            映射到样例里的实际字段名；
            若开始/结束节次分开给，用 start_period / end_period；
            只有单周数字段用 single_week
4. 如果样例里有学期起始日期，写入 response.term_start_path（路径形式）

输出要求：
- 先给配置文件完整内容（可粘贴保存）；
- 再逐条解释每个字段映射的依据；
- 标注你不确定的地方，并给出验证命令：
  py -3 -m timetable fetch --input my_curl.txt --term {TERM} --school <学校id> --out out/test
- 提醒我：若 E_PARSE，先用 `timetable extract --har` 兜底。
```

---

## 提示词 5：结果校验与汇报（给 AI，抓完后用）

```text
请检查 {PIPELINE_DIR}\out\<学校>\timetable.json 是否合理，并给我一份人话报告。
检查项：
1. schema_version 是否为 1.0；
2. source.vendor / adapter / mode / term_start_date 是否合理；
3. meetings 数量、课程门数、weekday 是否都在 1-7；
4. weeks.weeks 是否都在合理范围（如 1-20），是否有空周次；
5. 缺失 teacher/location 的比例（列出前几条缺失记录）；
6. warnings 里有没有需要处理的问题。

最后用表格列出：课程名 | 教师 | 周次 | 星期 | 节次 | 教室，
并指出 3 条最可疑的记录（例如周次跳变、单周补课、同名课程多教师）。
```

---

## 附：常见问题

| 现象 | 处理 |
|---|---|
| `E_DETECT` | 学校不在内置列表 → 用 HAR 路径（提示词 2） |
| `E_AUTH` | 会话过期 → 重新登录复制 cURL 或重新导出 HAR |
| `E_PARSE` | HAR/JSON 里没有课表数组 → 换一条接口响应重导 HAR；或写 generic 配置（提示词 4） |
| 输出周次不对 | 数据本身是"按周"记录，检查 `weeks.raw`；必要时用 `--term-start` 补学期起始 |
| 想长期复用 | 让 AI 按提示词 4 生成 `timetable/schools/<id>.json` |
