你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。
本任务接续 `tasks/patient-record-platform/prompts/impl-P2-sourceqa-enhanced-2.prompt.md` 及其报告 `impl-P2-sourceqa-enhanced-2.report.md`，设计见 `evidence/p2-sourceqa-enhanced/DESIGN.md`。
工作区中的未提交改动请保留。不要启停服务。

# Claude 已核实主系统的实际配置（2026-09-28，通过主 checkout 的 get_settings 只读取这两项）

- `document_rag_prose_response_mode = legacy`
- `document_rag_answerability_runtime_mode = legacy`

因此，主系统的实际行为是：legacy answerability 不检查资格，直接按路由调用 answerability；主系统的 `document_rag_answerability` 路由指向 qwen3.8-27b；thinking 为 disabled（沿用主系统全局配置）。

病历链路照搬这一行为：
- 使用 legacy answerability，不检查资格；
- 通过病历专用的 resolver，把模型精确固定为 qwen3.8-27b；
- thinking 设为 disabled；
- 在结果中记录 `answerability_runtime_mode = legacy`，并注明来源为"沿用主系统配置（2026-09-28 核实）"；
- 绝不使用 deepseek，也不使用其他模型。

# 现在完成全部接线

完成 enhanced-2 提示词中"需要完成"的全部内容：
- 增强链路的四条路径接线；
- 落库，包括各步使用的模型、thinking 及其来源、各步耗时；
- 前端展示；
- 先写测试（四条路径、模型与 thinking 固定、legacy answerability 固定使用 qwen、知识库路由不受影响、默认开关不变、隔离测试）；
- 前端测试与 typecheck；
- 更新 `RUN.md`。

测试命令与纪律同前两份提示词：不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。MiniMax 永久禁用。

# 最终回复

用中文说明：
1. 完整链路与模型固定方式，附"文件:行号"；
2. 测试统计；
3. Claude 的运行步骤。
