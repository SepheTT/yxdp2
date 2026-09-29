你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，最新提交 `cb819dd03`。

# 背景（用户 2026-09-27 已确认的决定）

见 `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` §L 最后一条："病案号 + 入院日期也可以作为匹配依据，但需要人工确认"。

样例 3 的首页只有病案号 124010052 和入院时间 2024年01月02日，没有住院次数和住院号。现在重复上传后，在"保存为已有就诊的新版本"下显示："病案号相同，仍需核对是否为同一次住院 · 当前不能追加"。截图 `tasks/patient-record-platform/evidence/m1-browser/84-s3-append-probe.png`。

# 新规则

在同一上传人、医院或来源不矛盾（沿用 fix1 的 `hospital_unconfirmed` 规则）的前提下：

1. **病案号相同 + 住院次数相同**：沿用现有规则（`medical_record_no+admission_count`）。
2. **住院号相同**：沿用现有规则。
3. **新增：病案号相同 + 入院日期相同**（按现有 `normalize` 规则比较），并且住院次数不冲突（任一边缺住院次数，或两边相同）：
   - 可以追加，也可以合并，`matched_by='medical_record_no+admission_date'`；
   - 附加提示 `admission_count_missing`，界面文案："没有住院次数，按入院日期匹配，请核对"；
   - 不预先选中；
   - 提交前必须经过与"医院未确认"同样的应用内确认对话框，并写明这一点。两个提示同时出现时，合并成一个对话框、分别列出。
4. **住院次数或入院日期冲突**：仍然只提示、不可选择。
5. **只有病案号相同，没有入院日期**（或一边缺日期）：仍然不可追加（保持 `medical_record_no_only`）。

两个入口必须一致，与 fix1 的要求相同：追加版本（`identity-matches` 和确认时的校验）、合并（`merge-candidates` 和 `merge` 事务中的重新校验，即 `patient_record_versions.match_identity`）。**不能出现候选里可以选、提交时却被拒绝的情况。**

# 测试（先写测试）

后端：
- 两边都没有住院次数、病案号和入院日期相同：可以追加，带 `admission_count_missing` 提示；
- 一边有住院次数、另一边没有，日期相同：可以追加，带提示；
- 住院次数不同：冲突，不能追加；
- 入院日期不同：冲突；
- 没有日期：仍为 `medical_record_no_only`，不能追加；
- 合并候选与合并事务结果一致；
- 不同上传人的记录仍不出现在候选中。

前端：
- 带该提示的候选可以选择，不预先选中；
- 确认时弹出应用内对话框，文案写明提示内容；
- 两个提示同时出现时合并展示；
- 合并对话框的"需要核对"中写明这一条。

# 必须通过

- 病历后端模块，**不要跑后端全量测试**：

      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

  如果执行环境不允许绑定本机端口导致无法运行，在报告里说明，Claude 会自己跑。
- 前端（先 `cd frontend`）：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`。

# 纪律

不要 commit、push 或切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。证据放到 `tasks/patient-record-platform/evidence/m5-fix4/`。

# 最终回复

用中文写明：修改点、两个入口的一致性，以及测试统计。
