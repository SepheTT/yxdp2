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
