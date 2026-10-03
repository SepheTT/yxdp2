你是资深平台架构师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog`（分支 `docs/platform-capability-catalog`，基于 main 3d685f57a）写**线 1 设计稿：材料获取积木 + "检查一份病历"样板**。本任务**只调查和写文档，不改生产代码**（backend/frontend/agent-runtime/ocr-adapter/scripts 一律不动），只在 `tasks/platform-capability/` 下新增文件。

# 先读

1. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` 的 **N 节（今天确认，最重要）**，以及 C、D、E、F、G、K、M 节
2. `AGENTS.md` 的 `## Decision and Execution Standard (Required)`；`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`
3. 第一刀已交付：`tasks/patient-record-platform/phase3-slice1-plan.md`、`phase3-step*-report.md`、`phase3-report-contract-v03-report.md`、`phase3-authoring-report-format-report.md`、`prompts/phase3-trial-run-issues.report.md`（第 3 节：真实试跑工具调用还原）、`prompts/phase3-tool-output-budget.report.md`、`skill-inpatient-medication-review-draft.md`（v0.3）
4. 证据：两次 27B 试跑——手工备好材料 `~/.yxdp2/prp-phase3-gold/skill-trial-v2c/REVIEW-v2.md`（约 1.8 万 token、30 秒、质量可用）；自由调工具失败 run `ca152fb4-b239-498f-bb36-83f3a1153f9d`（本机主库只读：`llm_call_audit` 49 次调用、prompt_tokens 从 6k 线性涨到 19.1 万、`tool runtime exceeded max_steps (50)`）

# 现场需要查清（每条给 file:line 或只读查询，查不到标 unverified）

- deep_agent/tool_runtime 运行循环的结构：在哪里组装首轮消息、在哪里可以插入"运行前按声明取材料"、步数上限与历史如何累积（`deep_agent_tool_runtime_service.py` 等）。
- workflow V2 的步骤目录与执行器：节点类型如何注册、`document_extract`/`llm` 等节点如何取数据和喂给模型、目录如何投影给创作助手（`general_workflow_v2_registry.py` 等）。
- 第 5 步的运行能力清单（`runtime_capability_catalog_service.py`）与 workflow 步骤目录、临床方法目录（`skill_normalizer/capability_catalog.py`）、外部连接操作目录、产品注册表各自的 owner 与消费者——为"只留一份清单"摸底（只描述现状，不设计合并方案的全部细节，那是后续工作）。
- 病历共享工具（第 1 步 + 用药清单 + 输出预算）的返回形状与预算，哪些可以直接成为"材料积木"。
- 第 2 步"一次就诊不能与上传文件同时输入"的限制在哪（file:line），按决策 N-8 改为"允许带角色的补充资料"需要动哪里。

# 设计稿要回答（写到 `tasks/platform-capability/line1-material-blocks-design.md`，**先写一页大白话摘要给不懂技术的产品负责人看**，再写技术部分）

1. **材料积木是什么**：一块积木 = 一个确定性的取数单元（输入类型、参数、产出、预算、证据回执、何时用/何时不用的大白话说明）。第一批只做病历相关：用药清单、病人基本情况（年龄/性别/体重/过敏）、诊断、手术、关键检验（可按关注范围筛）、按页原文、按主题检索知识库。说明每块的产出形状与预算，以及与现有共享工具的关系（复用而非重写）。
2. **skill 怎么声明材料**：声明格式（例如在 skill 的输入/运行配置里列出需要的积木与参数，参数可引用输入如"关注范围"或用药清单中的药名做知识检索）。由谁写：开发侧包手写；创作中心由助手按样板填写。校验规则：积木必须在清单里、输入类型匹配。
3. **运行时怎么执行**：系统在 27B 第一轮之前按声明取齐材料（确定性、可审计，每块的回执可被引用），组装为精简输入；27B 判断；补充调用（读原文/问答/检索）次数上限（建议值与理由）；对话总长上限（决策里的方案 2）；超限时交出已有结论并在缺口注明（降级不整体失败）。说明与第 3 步报告校验、台账、引用回执如何衔接（台账以材料里的用药清单为准）。
4. **"检查一份病历"样板**：样板 = 输入（一次就诊 + 可选关注范围 + 可选补充资料）+ 默认材料声明 + 判断指令骨架 + 宿主报告契约。用药点评 skill（v0.3）如何改用此样板；病历质控等其他场景如何套用（举 2 个例子说明只需换材料声明与判断要点）。
5. **skill 与 workflow 共用**：材料积木如何同时作为 workflow V2 的步骤类型（或共用同一实现），避免两套；第二刀"批量检查"如何直接套用。说明本期只做到哪一步（建议：积木实现与注册做成共用；workflow 节点投影可后做，但不得另写一套）。
6. **补充资料（决策 N-8）**：带角色的补充资料（病人数据/参考资料）如何声明、上传、作为材料交给 27B、如何引用；仍拒绝"用上传病历替代病历中心"。
7. **验收**：用样例 1/4/5 + 用药点评 skill 的验收方式（事实层门槛沿用第一刀第 5 节；新增：单次运行模型调用次数、总输入 token、耗时的目标值与上限），以及"病历质控"一个小样例证明样板可复用（只做设计验证，不要求本期实现质控 skill）。
8. **改动范围与切片**：按可独立验证的小步列出，标明文件、表/字段变化、测试、是否需要真实模型；明确不做（统一全部能力清单、卡片入口、旧能力迁移——属后续工作）。
9. **需要用户拍板的结构性问题**（只列会改变结构的）。

# 纪律

只读数据库（连接设 `default_transaction_read_only=on`）；不读不打印 `.env`/密钥；不调真实模型；不提交；不碰其他 worktree。能力断言必须有现场证据。

# 最终回复（中文）

大白话摘要 + 切片列表 + 待拍板问题。
