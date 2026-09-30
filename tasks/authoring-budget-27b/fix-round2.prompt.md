你是资深后端工程师。继续 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authoring`（分支 `fix/authoring-budget-27b`，未提交改动为上一轮成果，见 `tasks/authoring-budget-27b/fix-authoring-budget.report.md` 与 `implementation-report.md`）。用户已批准本轮全部范围。先读上一轮两份报告，在其基础上继续，不要推翻已验证的部分。

# 背景

上一轮已修通：Skill 预算推导（41/41）、可配置墙钟（默认 240s，`GENERAL_AUTHORING_TURN_BUDGET_SECONDS`）、Workflow V2 失败细节可见与 4 处根因。35B/27B 下两条真实需求均能生成草稿。剩余：27B 资格 5/6，失败项是 **V1** `workflow_graph_edit`（连续新增节点 33 次后上游 HTTP 400）。

用户 2026-09-30 决定：**创作助手完全不兼容 Workflow V1**。新建 Workflow 一律 V2（当前 `workflow_v2_enabled()` 为真时已是如此）。

# 本轮要求

1. **创作侧移除 V1**：
   - 创作会话不再创建或修改 `general_workflow_v1` 候选：新建固定 V2；对 V1 已有版本发起"修改"时明确拒绝并给出清楚提示（例如"该流程为旧格式，创作助手不再支持修改，请新建"），不静默转换。
   - 删除只服务于 V1 创作的代码路径、提示词与工具（包括 V1 图编辑循环及其预算常量），不留死代码；**运行层（执行已发布的 V1 流程）不动**，那属于后续清理。
   - 资格测试 `general_authoring_v1` 的 V1 用例改为考 V2：用"修改一个已有 V2 流程"的等价用例替换 `workflow_graph_edit`（保持用例数与名称语义清晰；若改名，同步 `QUALIFICATION_CASES`、治理代码与测试）。说明替换后的用例考察了什么。
   - 如 `workflow_v2_enabled()` 开关只为兼容 V1 创作而存在，说明它还有哪些其他用途，再决定去留；有其他用途则保留。
2. **遗留测试连接**：
   - 本机 `managed_external_connections` 中 `m6_fixture_hospital`（2026-08-08 创建，status=active）是 M6 验收遗留的测试夹具，导致创作助手把它当真实医院接口用。找出创建它的脚本（线索：`scripts/validation/workflow_v2_model_context_redaction_check.py`），让脚本结束时清理（或只在其自己的隔离范围内创建），不改外部连接目录的正常逻辑。
   - 通过现有的管理 API 或服务层函数（不要手写 SQL，除非没有别的入口，届时说明）把本机这条连接停用；记录停用前后状态。不删除。
   - 在报告中写明中间机如何核查是否存在同类遗留（给出只读查询语句即可，不要连接中间机）。
3. **依据来源提示**（最低限度，非阻断）：
   - 现象：27B 生成的"住院用药合理性点评"草稿在提示词和输出契约中承诺"指南依据"，但 `resources` 为空，校验照样通过。
   - 要求：当草稿声明需要引用外部依据（指南/规范/说明书等）而没有绑定任何知识来源时，草稿校验给出**非阻断**提示，界面在现有 validation 位置可见，文案如"草稿要求引用指南依据，但未绑定知识来源；运行时依据将无法核实"。
   - "是否声明需要依据"必须由结构化信号判定（例如让助手通过工具参数显式声明 `evidence_required`，或已有字段），**不要用关键词扫描提示词**。若需要新增字段，保持最小，并说明对已有数据和其他格式的影响。
4. **验证**（允许调用真实模型；测试需求不含患者数据）：
   - `scripts/validate_general_authoring_fixtures.py --model-id qwen3.8-27b` 先干跑到 6/6，再以最终代码 `--record-health` 记录一次（若记录轮失败，如实记录，不重复覆盖，报告原因）；35B 同样跑一次确认无退化。
   - 两条真实需求（见上一轮报告）在 35B 与 27B 上各跑一次，确认仍能生成草稿；用药点评需求应出现第 3 条的依据来源提示，且不再引用 `m6_fixture_hospital`。
   - 相关单测全部通过；另跑**后端全量测试**并与 `main`（`/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 当前 HEAD）对比，只报告本分支新增的失败。全量测试从 `backend/` 目录运行：`.venv/bin/python -m unittest discover -s tests -t .`（先确认导入的是本 worktree 的 `app`）；在 main 目录用同样命令得到基线。仅缺本地运行目录导致的失败（如 `tasks/document-distillation-*-local-only`）单独列出，不算回归。
   - 前端若有改动，跑对应测试与 `npx tsc --noEmit`。

# 非目标

不做阶段 3 内容（一次就诊输入、能力目录、病历问答接入、合并入口、异步进度）；不删除运行层 V1；不改本机 `llm_task_routing`；不重启 :8000/:3000 服务；不连接中间机。

# 纪律

不读取或打印 `.env`/密钥；MiniMax 永久禁用；本机数据库只允许两处写入：`llm_capability_health`（最终记录一次）与 `m6_fixture_hospital` 停用；不提交、不推送（Claude 审核后提交）；另一个会话可能在 `yxdp2-wt-prp-impl` 工作，不要碰那个目录。

# 最终回复（中文）

1. V1 创作移除清单（删了什么、拒绝提示、`workflow_v2_enabled` 去留）；
2. 新资格用例说明，35B/27B 资格逐项结果（调用次数/耗时），是否记录 health；
3. 测试连接：来源脚本、修改、停用前后状态、中间机只读核查语句；
4. 依据来源提示的判定方式与效果；
5. 两条真实需求复测结果；
6. 全量测试与 main 对比（新增失败清单，应为空或逐条说明）；
7. 改动文件与未做事项。
