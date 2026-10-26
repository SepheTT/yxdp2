# 规格：文件计算结果在“资料无发布”的任何收尾路径上都不被清空（2026-10-22，#1110 续）

用户已批准的要求（不变）："答案依据来自用户文件与沙箱执行结果时，正常交付模型答案并保留执行记录作为可追溯依据，知识库未命中不得替换它。通用规则，不得写 PPI/表格专用分支。"

## #1110 合并后本机实测仍失败（main 4bd013bea）
会话 80d62d39-4439-4ded-a50e-d4a0ee41ac4b，run agent_run_0d61fa2410364cf44b4db26bba0a2c843d1b0d3ea1ba21b0，增强核验，"都不用，直接处理"：
1. 沙箱 execute_command 7 次成功（绑定本轮文件），写 /output 报告并 create_rich_artifact；
2. completion_review(uncertain) → evidence_requirement_uncertain → query → stop（无发布）；
3. 父边界模型选 boundary_decision="deliver"、continuation kind="none" → agent_composable_parent_boundary_service.execute → _terminal()：terminal_reason=default_agent_composable_evidence_result_v1、output=""；
4. 用户看到"资料结果：本轮未取得合格原文片段"。
#1110 只覆盖了"模型再次 completion_review 且 completed_qfo=unpublished"这一条路径；父边界 deliver / uncertain（_terminal）等其他终止路径同样会丢弃已预检的候选回答。上一轮（#1108 后）走的是另一条路径（continue→再次 completion_review）。

## 根因与要求（在交付环节统一处理，不再逐条终止路径打补丁）
候选回答在第一次 completion_review 前已由宿主持久化（agent_host_rounds.response_json.composable_completion_preflight 的 candidate_text / candidate_text_hash，宿主写入，可信）。要求：
- 在 agent_default_finalizer_service 的 composable 收尾里统一判断：本 attempt 最终"没有任何合格发布"（guarded_publications 为空），且本轮存在合格 sandbox_execution_results（复用 sandbox_file_calculation_receipts / sandbox_execution_results 的现有判定），且本 attempt 存在宿主持久化的完成预检候选（取最近一次 composable_completion_preflight，校验其 candidate_text 与 candidate_text_hash 一致）——则交付"该候选 + 现有 SANDBOX_FILE_CALCULATION_NOTICE"，artifact_projection 记录 delivery_basis=sandbox_file_calculation、执行回执 id、候选哈希、来源 round、触发它的终止原因（terminal_reason / parent 决策）。
- 无论终止来自哪条路径（completion_review 的 evidence_unavailable、父边界 deliver、父边界 uncertain/容量保留、#1110 的 sandbox_file_calculation_approved），只要满足上面条件都按同一规则交付；#1110 在 completion_review 里加的专用分支若因此冗余，合并到统一规则里（保留其测试语义），不要留两套。
- 父边界 uncertain 带 parent_unfinished_status 时：交付候选+说明，并保留该未完成说明（追加在说明之后），不要吞掉。
- 有合格发布、BINDING_KEY 绑定固定文档：行为不变。
- 不把模型的 evidence_requirement 改写为 not_required；不得写 PPI/表格/处方专用分支。
- Node 侧（manual-drive-adapter 等）如需配合传递，保持 Python/Node 一致；如新增 finalization_kind 需同步 DB CHECK、schema json、TS 联合类型，能复用就复用。

## 测试
- 单元/集成：父边界 deliver（kind none）+ 无发布 + 合格沙箱回执 + 已持久化候选 → 交付候选+说明，projection 含执行回执 id；同场景父边界 uncertain → 交付候选+说明+未完成说明；#1110 原路径仍通过。
- 无合格沙箱回执 / 回执文件不属于本轮 / 无持久化候选 / 候选哈希不符 → 维持原行为（空输出、资料无结果提示）。
- 有合格发布 → 行为不变。
- 回归：test_file_calc_kb_miss、test_agent_composable_qfo_integration、test_agent_composable_completion_loop、test_document_composable_closeout、test_composable_parent_boundary、test_agent_default_finalizer_service、test_chat_file_analysis、integration/test_agent_runtime_phase6_pg（如可跑），agent-runtime tsc 与相关 node 测试。

## 交付
工作区 /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-filecalc2（分支 fix/file-calc-any-terminal，基于 origin/main 4bd013bea）。沙箱可能无法写主仓 git 元数据：能提交就提交，不能就留在工作区并在结果文档说明。不推送、不合并、不部署、不重启本机服务。禁止读取或打印 .env/密钥；禁止选择或调用 MiniMax-M2.7。结果写到 tasks/skill-framework-v2/file-calc-any-terminal-results-2026-10-22.md：改动、测试命令与结果、偏离及原因。
