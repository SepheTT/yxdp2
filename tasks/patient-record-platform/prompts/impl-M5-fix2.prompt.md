你是资深前端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，工作区里有未提交的 M5 改动，请保留。

Claude 在浏览器验收"合并"对话框时发现三个显示问题。截图见 `tasks/patient-record-platform/evidence/m1-browser/72-merge-compare.png`、`73-merge-chosen.png`。组件在 `frontend/src/components/patient-records/RecordMergeDialog.tsx`，数据来自 `merge-candidates` 接口。字段含义见 `tasks/patient-record-platform/evidence/m5a/report.md` 和 `evidence/m5-fix1/`。

# 问题

1. **"相似之处"写得不实**
   - 现象：已有记录的医院是"未填写"（候选带 `hospital_unconfirmed` 提示），对话框却写"相似之处：医院、病案号和住院次数相符"。
   - 要求：相似之处只能列出**两边都有值、而且确实相同**的项；一边缺值的项不能算作相符。
   - 带 `hospital_unconfirmed` 提示时，"需要核对"一栏要明确写出"医院未确认：已有记录没有记录医院，请对照原件核对"，不要用笼统的"请核对原件中的就诊信息"代替。
   - 其他提示和冲突也照此处理：逐条说清楚是什么、要核对什么。
2. **同一个值重复显示**
   - 现象：已有记录有两个版本，各自确认过一次身份，所以病案号显示成"1217263、1217263"，住院次数显示成"2、2"，入院日期也重复了一遍。
   - 要求：同一字段的相同值只显示一次；确实不同的值（例如两个住院号）才用顿号并列。
3. **候选标签看不出是哪次就诊**
   - 现象：候选按钮只写"已有记录 · 1217263、1217263"或"济南市儿童医院 · 1217263"。
   - 要求：改成能区分就诊的简短信息，例如"病案号 1217263 · 第 2 次住院 · 2026-02-24 入院 · 2 个版本"。字段缺失就省略；如果有医院或来源，写在最前面。

# 要求

- 只改前端展示。如果确实缺少必要字段（例如版本数），先检查接口里有没有；没有就用已有字段处理，并在报告中说明。**不改后端。**
- 补充或更新 DOM 测试，覆盖三个问题。
- 必须通过（先 `cd frontend`）：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`。
- 不要 commit、push、切换分支；不要启停服务；不要读 `.env`。
- 证据放到 `tasks/patient-record-platform/evidence/m5-fix2/`。

# 最终回复

用中文写明修改点和测试统计。
