你是资深后端工程师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-fix`（分支 `fix/phase3-trial-run-issues`，基于 main 6a9207206，本机 3000 正运行同一代码）**先查根因、再修**第 6 步试跑暴露的问题。用户已授权第 6 步中"发现问题在 main 上小修"。

# 证据（Claude 已核实）

- 6b 报告：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/patient-record-platform/prompts/phase3-step6b-trial-runs.report.md`，以及 `~/.yxdp2/prp-phase3-gold/step6b/FINAL-REPORT.md`。
- 试跑运行 `78d2c404-24fa-4c2d-991d-99c2207d310f`（开发侧包 skill，样例 1，经 `skill-editor/previews` 预览接口，run_purpose=studio_eval）：
  - 02:20:38 开始；`llm_call_audit` 中 task=`patient_record_skill_run`、qwen3.8-27b 共 25 次调用，02:20:41–02:26:55；单次耗时多为 4–8 秒，但有 34 秒、145 秒、42 秒、19 秒、24 秒的长调用；**prompt_tokens/completion_tokens 在审计中为空**（审计没有记录用量）。
  - 关联 `patient_record_qa_runs` 30 个。
  - 02:26:40 收到取消（调用方 6 分钟时限）；此后再无模型调用，但 `general_runs.status` 一直为 `running`，`general_run_events` 每分钟写一条"正在取消/等待这一步安全停下"，**从未收尾**。
  - `/api/v1/skill-runs/{id}` 和 `/events` 对该预览运行返回 404（只能经 skill-editor/previews 查询）。
- 创作中心：27B 生成的候选（encounter 必填、七工具、evidence_required、result_contract=patient_record_report）点"应用草稿"返回 **HTTP 422 `deep_agent_preflight_failed`**。
- 本机主库只读查询可用（连接设 `default_transaction_read_only=on`）。

# 要做

1. **取消不收尾**（bug）：找到预览运行的取消路径为什么停在"正在取消"。修复后：取消在当前步骤结束后必须把运行落到 `cancelled` 终态（含 events/结束时间），不能留 running；对已停在这个状态的运行，说明如何安全收尾（给出办法，不要直接改主库数据——由 Claude 决定）。
2. **审计没记用量**：查清 `patient_record_skill_run` 路径为何 prompt/completion tokens 为空，修复使其记录（复用现有审计字段）。
3. **运行为什么这么长**：基于代码和本次 30 个 QA 运行、25 次调用的顺序，还原这次运行的工具调用序列（哪些工具、各返回多大、是否重复读取同一内容），解释 145 秒那次调用的原因（大概率输入过大：累积的工具返回）。给出**根因与最小改法**的建议，例如：工具返回在对话中的累积上限/压缩、用药清单与读原文返回的体量、病历问答在 skill 内是否被频繁调用。**本项先只分析并给出方案，不改代码**（改动会影响运行行为，需用户拍板）。
4. **Apply 422 `deep_agent_preflight_failed`**：复现（用测试或离线构造同等候选），查清预检在拒绝什么（如：encounter 输入或病历工具在 deep_agent preflight 中未被识别、沙箱/脚本文件检查等），修复使合法的病历类候选可以应用；不得放宽对非法候选的检查。
5. **预览运行的结果查询 404**：评估试跑结果是否应也能通过 `/skill-runs/{id}` 查看（第 4 步的结果页与权限都在那里）。若属于设计上就分开的两条查询路径，只说明，不改。

# 测试

为 1、2、4 补单测/集成测试；从 `backend/` 跑 `-p 'test_patient_record*.py'`、`-p 'test_skill*.py'`、`-p 'test_general_authoring*.py'`、`-p 'test_deep_agent*.py'`（bootstrap 已默认 TEST_PG_DSN）。不调真实模型、不写主库、不重启服务、不提交、不碰其他 worktree。

# 最终回复（中文）

每项：根因（文件:行）、改法或方案、测试结果；第 3 项给出工具调用序列还原和可选方案对比；第 1 项给出卡住运行的收尾办法。
