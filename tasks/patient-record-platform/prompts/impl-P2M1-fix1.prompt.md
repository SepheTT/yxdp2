你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`。阶段 2 M1 的代码已由你完成（未提交），Claude 在浏览器验收中发现 4 个问题，证据见 `tasks/patient-record-platform/evidence/m1-browser/walk14-p2m1.mjs` 及截图 `100`–`108-p2m1-*.png`。请修复。**只修这些问题，不扩大范围。**

# 问题

1. **"查看概况"必定返回 500**
   - 位置：`backend/app/services/patient_record_tools.py:40`。
   - 原因：`processing.SUCCESS | {'failed'}` 中 `SUCCESS` 是 tuple，与 set 做 `|` 抛出 TypeError。
   - 单元测试没有发现，是因为测试用假的常量或替身绕过了这里。修复时让测试走真实常量，并补上"真实数据库 + 真实页面状态"的概况测试。
   - 前端：请求失败时只显示一张空的记录卡，没有任何错误提示。失败必须显示明确的文字原因，不能出现空卡片。
2. **"读原文"每次只返回一个文字块**
   - 现象：读第 1 页只返回"济南市儿童医院"（7 个字符），就给出 continuation。按这种方式读一页要来回几十次，M2 的调用预算会被耗尽。
   - 要求：每次在约 8000 字节的上限内，按阅读顺序装入尽量多的完整单元；单个单元超过上限时，才在单元内部切分。
   - 每个单元的出处照常单独登记，保持"本轮返回过的内容"逐单元精确。
   - 测试：一页有多个短单元时，一次调用返回多个单元；长单元能跨次续读，不丢字、不重复。
3. **选择病历列表的显示**（`frontend/src/components/chat/PatientRecordPicker.tsx`，以及绑定后页头 `PatientRecordChat.tsx`）
   - 号码没有字段名，只显示"2 · 1212419"；同一号码和日期重复出现多次，例如"1217263 · 2 · 2026年02月24日 · 2026年02月24日 · 1217263 …"；入院日期同时出现在号码摘要和 encounter_time 里。
   - 要求：
     - 复用已有的 `uniqueIdentifiers`、`FIELD_LABEL`、`encounterLocationValues`（`frontend/src/lib/patient-records.ts`）去重并加标签，格式与病历中心列表一致，例如"济南市儿童医院 · 病案号 1212419 · 第 2 次住院 · 2026年01月29日 入院"；
     - 版本行显示中文的处理状态和易读的时间，不显示原始的状态码或 ISO 时间。
4. **搜索结果重复**
   - 现象：搜"体温"时，第 22 页同一行文字出现了 3 次，是同一单元内的多个命中窗口互相重叠。
   - 要求：同一单元内重叠或相邻的命中窗口合并为一条，合并后的出处覆盖合并后的范围；`total` 的口径说明清楚，建议按合并后的条数计，另附命中次数。
   - 测试：覆盖重叠窗口合并的情况。

# 验证

- 后端：先写测试。只跑改动涉及的测试，结束前跑一遍病历模块（命令同上一轮）。
- 前端：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`，以及 chat 相关的现有测试。
- 如果执行环境不能绑定本机端口，在报告里写明，Claude 会自己跑。

# 纪律

不要 commit、push 或切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。证据放到 `tasks/patient-record-platform/evidence/p2m1-fix1/`。

# 最终回复

用中文逐条说明根因、修改点和测试统计。
