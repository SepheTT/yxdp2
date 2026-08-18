# 00_READ_FIRST_FOR_CODER_CLAUDE

> **Priority: HIGHEST**
> 开始任何开发前，请先完整阅读本文件；如与其他文档冲突，以本文件与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 为准。

请以 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 为最高优先级规范（冲突时覆盖旧文档）。
目标：实现“Method Distillation + Evidence-constrained Runtime”最小闭环。
管理端走 Document-first：上传 PDF/DOCX/MD → 解析 → 蒸馏 Method → 人工校核 → 编译发布。
运行端走双轨：Thinking(按 method 推理) + Evidence(逐条证据校验/绑定)。
严禁黑盒结论；非 `insufficient_info` finding 无证据必须 `blocked`。
审计必须落库：`method_version`、`method_source_doc_id`、`method_compile_hash`、`retrieval_trace`。
先实现单病种深打样（建议抗菌药或 PPI），再复制到其他 review type。
代码与接口对齐：`LANGGRAPH_NODE_SPEC.md`、`API_MAPPING_SPEC.md`、`UI_PAGE_FIELDS_SPEC.md`、`DB_DDL_DRAFT.sql`。
输出要求：问题点 + 触发条件 + 推理链路 + 证据段落 + 建议动作（可追溯）。
每次提交附变更清单、验证结果、未决风险与下一步计划。

## Operational Shortcuts

- Chart-QC 流程验证不要靠临时 SQL/Python 拼片段；优先使用 `AGENTS.md` 中的 `Chart-QC Flow Validation` 脚本说明，脚本路径为 `scripts/chart_qc_flow_validation.py`。它用于当前 `max_parallel=2` 的 full-flow、cancel、general skill、medication skill 验证包；`max_parallel=3/4` 实验不在该脚本默认验证范围内。

## LLM Governance

- Chat/reasoning provider 配置走 DB model registry；`LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME` 仅保留为首次 bootstrap 和 mock fallback。
- `MODEL_REGISTRY_ENABLED=false|shadow|true` 控制灰度；`true` 后所有 v1 范围内 chat/reasoning 调用必须走 resolver + per-attempt audit。
- 非 mock 环境必须提供 32-byte base64 的 `SETTINGS_ENCRYPTION_KEY`，否则启动期 fail closed。生成命令：
  `python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"`

## Target Agent Architecture (Designing, Not Implemented)

The current production fact remains unchanged: clinical review and the existing
authoring/runtime paths are Python-owned, with LangGraph providing the clinical
workflow execution described above and in the current code.

The approved target, subject to the Phase 0A feasibility gate and all later
phase gates, adds a loopback-only Node Agent Runtime based on a pinned,
controlled Pi fork. Pi/Node may own generic Agent control flow, durable session
and harness mechanics, queues, abort/resume, and event projection. It does not
become the source of medical safety or business truth: Python continues to own
model routing and audit, capability authorization, tool/domain writes,
evidence validation, CompletionReceipt qualification, user/department/resource
bindings, and clinical LangGraph jobs.

Pi JSONL/SQLite storage, Pi Server, and Pi Protocol are not product runtime
truth. The target uses the Harness `Storage/SessionRepo` contract with a yxdp2
PostgreSQL implementation. Phase 0 only freezes contracts, build inputs, and a
disabled health skeleton; it does not connect product routes, migrate data, or
replace any current runtime.
