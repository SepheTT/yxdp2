# 规格：增强核验/资料问答下，资料库未命中不得吞掉对上传文件的计算结果（2026-10-22）

承接 chat-file-analysis-fix-spec-2026-10-22.md 的缺口 C 第 2 条（#1108 已合并，未真正修好）。用户已批准该要求："答案依据来自用户文件与沙箱执行结果时，正常交付模型答案并保留执行记录作为可追溯依据，知识库未命中不得替换它。通用规则，不得写 PPI/表格专用分支。"

## 本机实测（main 80ff1cb5c，会话 2d963e89-fec9-41e9-aec9-4728e92e4a91，run agent_run_52e07dae7745e8b5aafd4e1cfc3605c30d4d6d42b427253e，回答模式=增强核验）
1. 文件已进 /input，execute_command 4 次成功，回执带 sandbox_input_files（绑定本轮 file_id），统计数字经独立核对正确。
2. 模型写好候选回答（742 字，含统计 + "主要问题与建议"），调 document_source_quote completion_review，evidence_requirement="uncertain"（因含建议类内容）。
3. 宿主返回 evidence_requirement_uncertain → allowed_actions=["query"]；模型查资料库，stop，无发布（no publication）。
4. 父边界 continue(ordinary_text) 已放行（#1108 的修改生效）。
5. 模型再次 completion_review(uncertain) → agent_controlled_excerpt_tool_service._execute_composable_completion_review 中 `completed_qfo is not None` 分支 → status=evidence_unavailable_after_completed_reading，output=""，terminal_reason=default_agent_composable_evidence_unavailable_v1。
6. 用户最终看到"## 资料结果 本轮未取得合格原文片段"，统计结果全部丢失。

根因：#1108 只把 sandbox_execution_results 放进了模型可见的预检上下文和提示词，宿主侧"读完资料无证据就整轮清空候选"的硬规则没有任何文件计算例外；而交付环节 agent_default_finalizer_service（约 :1030-:1070）只认 evidence_requirement=="not_required" 且 output==candidate_text 的候选通过行。

## 要求
在宿主侧（不是靠提示词）实现：当本轮存在 sandbox_execution_results（复用现有函数 agent_controlled_excerpt_tool_service.sandbox_execution_results，只认成功、已提交、exit 0、输入全部是本轮 runtime_file_ids 的 execute_command 回执），且资料检索已完成但没有发布（completed_qfo 为 unpublished / 无发布）时：
- 交付模型的候选回答，并在其后附一段固定说明（宿主写死，不由模型生成），意思是：以上统计由对上传文件运行代码得出，执行记录见"执行过程"；资料库中未找到可引用原文，文中解释和建议未经资料核对，请人工核对。
- 交付环节（finalizer）要能正确接受这种结果：新增一个明确的、可审计的结论类型（例如 completion_preflight 里的 evidence_requirement 保留模型原值，另加 delivery_basis="sandbox_file_calculation" 之类的宿主字段），finalizer 校验：候选哈希一致、输出=候选+固定说明、本轮确有合格 sandbox_execution_results 回执、资料检索确实无发布。不要把模型的 uncertain/required 改写成 not_required。
- 交付记录（finalization receipt / artifact projection）里保留所依据的执行回执 id（invocation_id/receipt_id），满足"每个结论可追溯"。
- 已有发布（资料检索找到了合格原文并发布）的情况本次不改，保持现状；在结果文档里写明这一点作为已知边界。
- BINDING_KEY（用户绑定了固定文档）情况：同样不改，保持现状。
- 新增 terminal_reason 或 finalization_kind 如需入库约束（database_pg.py 约 :3085、:5184 的 CHECK 列表、assistant-finalization-receipt.schema.json、agent-runtime yxdp-python-tool-gateway.ts 的联合类型），一并更新并保持 Node 与 Python 两侧一致；能复用现有 COMPOSABLE_COMPLETION_TERMINAL_REASON 就复用，不能复用要说明原因。
- 不得写 PPI/表格/处方专用分支。

## 测试
- 单元：有合格沙箱回执 + 资料读完无发布 + 模型报 uncertain → 交付候选+固定说明，receipt 带执行回执 id；同样场景报 required 同样成立。
- 单元：无沙箱回执（或回执输入文件不属于本轮）→ 仍是原来的 evidence_unavailable 空输出。
- 单元：有发布 → 行为不变。
- finalizer：接受上述新结果；输出被篡改（不等于候选+说明）、或无合格回执时拒绝。
- 回归：test_agent_composable_qfo_integration、test_agent_composable_completion_loop、test_document_composable_closeout、test_composable_parent_boundary、test_agent_default_finalizer_service、test_chat_file_analysis，以及 agent-runtime 相关 node 测试与 tsc。

## 交付
在工作区 /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-filecalc（分支 fix/file-calc-keep-on-kb-miss，基于 origin/main 80ff1cb5c）提交，不推送、不合并、不部署、不重启本机服务。禁止读取或打印 .env/密钥；禁止选择或调用 MiniMax-M2.7。结果写到 tasks/skill-framework-v2/file-calc-kb-miss-results-2026-10-22.md：改动、测试命令与结果、偏离及原因。
