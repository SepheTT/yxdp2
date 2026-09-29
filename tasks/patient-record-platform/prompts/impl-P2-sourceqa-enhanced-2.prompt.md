你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。本任务接续 `tasks/patient-record-platform/prompts/impl-P2-sourceqa-enhanced.prompt.md` 及其报告 `impl-P2-sourceqa-enhanced.report.md`，设计文档见 `evidence/p2-sourceqa-enhanced/DESIGN.md`。工作区中的未提交改动请保留。不要启停服务。

# Claude 已决定（已只读核实主系统库 `pharmacy_review` 和开发库）

1. **thinking：完全沿用主系统当前的实际配置。**
   - 主系统 `system_settings.llm_qwen36_thinking_mode` = `{"mode": "disabled", "task_modes": {"document_distillation_extract": "enabled", "extract_patient_facts": "enabled"}}`。
   - 因此增强链路的生成、审核、修订各步 thinking 一律为 **disabled**（关闭）。
   - 病历链路**明确固定为 disabled**，并在结果中记录"来源：沿用主系统配置（2026-09-28 核实）"。
   - 不要在运行时去读另一个库的设置；开发库的 system_settings 可能与主系统不同，这里直接固定值。
2. **answerability：照搬主系统在"未通过资格"时的实际行为。**
   - 主系统中 qwen3.8-27b 的 answerability 资格记录只有一条：2026-08-25，`passed = false`，原因是单次调用超过 30 秒；profile 为 `thinking_mode = disabled`、`native_json_schema`。
   - 因此主系统中 `resolve_qualified_answerability_profile` 会抛出 `document_rag_answerability_profile_unqualified`。
   - 请核实：主系统增强模式遇到这个异常时实际怎么走（跳过这一步继续生成？降级为普通模式？还是整次失败？），附"文件:行号"。
   - 病历链路**照搬这一行为**。无论如何，**不得使用 deepseek**，也不得使用任何未通过资格的 profile 去冒充"已通过"。
   - 如果主系统的行为是整次失败，就报告出来，暂停实现，由 Claude 决定；不要自己改变语义。
3. 其他设计沿用 DESIGN.md：
   - 使用病历专用的 resolve_target，每一步都精确解析到 qwen3.8-27b，不设回退；
   - 保留原 task_name 作为审计角色；
   - 不修改全局路由；知识库入口不注入这个 resolver；
   - MiniMax 永久禁用。

# 需要完成

- 增强链路接线：检索与候选生成 → 独立语义核验 → 修订 → 重新核验，并保留修订失败时的原因说明。
- 落库字段：正文、逐条引用、核验结论、修订说明、扫描提示、各步使用的模型、thinking 取值及其来源、各步耗时。
- 前端展示核验结论，尽量复用 chat 资料问答增强模式的展示组件。
- **先写测试**，至少覆盖：
  - 核验的四条路径：通过、不通过、修订、修订失败；
  - 所有模型角色都固定为 qwen3.8-27b，且 thinking 为 disabled；
  - answerability 未通过资格时的行为与主系统一致；
  - 知识库路由不受影响；
  - 六步流程的默认开关行为不变；
  - 隔离测试全部通过。
- 测试命令沿用上一份提示词。前端需要跑病历相关测试和 typecheck。
- 更新 `RUN.md`。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取 `~/.yxdp2/prp-phase2-gold/`。
- 证据放到 `evidence/p2-sourceqa-enhanced/`。

# 最终回复

用中文说明：
1. answerability 在主系统中的实际行为，以及病历链路如何照搬（附"文件:行号"）；
2. 接线后的步骤与模型固定方式；
3. 测试统计；
4. Claude 需要执行的运行步骤。
