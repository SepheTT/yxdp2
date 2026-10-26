# 规格：能力候选卡增加“都不用，直接处理”（2026-10-21）

用户已批准。基线 origin/main（含 #1098）。

## 问题
普通对话里，能力检索交付了任何候选后，capability_decision_state.py 的 native_path_guard_payload / execution_path_guard_payload 一直拦截读文件、沙箱执行等原生工具，直到用户选定一个能力；候选卡没有“都不用”，用户打字“都不用”会开新一轮、重新检索出同样候选、再次被拦，最终“本轮未能完成”。实例：上传点评结果表请求按科室统计，被推荐“PPI 点评”“绑定资料分段整理”，无法直接分析。

## 方案（复用现有“选择卡原子消费”链路）
1. 请求字段：backend/app/schemas/chat.py（:49-58 附近）新增 `capability_selection_decision: Optional[Literal["native"]] = None`；仅在带 `selection_source_turn_id` 且不带 `requested_skill_id/requested_skill_version_id` 时合法，否则 422。
2. chat.py：把新字段加入 request_identity（:4483-4495，幂等）；互斥校验；透传给 accept_turn（:4804-4817）。
3. agent_runtime_chat_adapter.py `_resolve_selection_origin`（:516-651）：新增 decline 分支——前置校验全部照旧（本会话、终态、未被消费、源 turn 之后无新用户消息、恰好一张选择卡），跳过候选匹配；`selection_resolution` 记 `{"decision":"native", ...}`，“已被消费”的判断把 decision 纳入。accept_turn 在 decline 时除恢复 execution_request / content_work_context 外，还要恢复源 turn 的 runtime_file_ids 和 kb_scope（带 selection_source_turn_id 时 chat.py:4548 不继承会话文件），并在 dispatch context 写 `capability_native_opt_out`。
4. agent_runtime_phase6_host_service.py：create_default_host_run_from_binding 把 opt-out 冻结进 frozen_target；default_capability_state 设 `native_path_user_selected=True`；新键加入 CAPABILITY_STATE_KEYS 与序列化；反序列化缺该键时按 False（兼容部署前已在运行的 host 行），其余键仍精确校验。
5. capability_decision_state.py：新字段 `native_path_user_selected: bool = False`。为真时：native_path_guard_payload、execution_path_guard_payload 在 capability_executed 判断之后、discovery 判断之前返回 None；execution_path_resolved 返回 True。
6. tool_runtime/registry.py（:242-260）：标志为真时直接拒绝 list_skills / request_skill_selection / run_skill，返回 code `capability_declined_by_user`，说明“用户选择不使用能力，请直接用原生工具处理原始请求”；不计入编排预算（核对 phase6_host_service.py:355-359）。orchestration_tools.py 的 run_skill 前置门（约 :1641）与 host recovery CTA（约 :848-860）在标志为真时不再生成选择卡。
7. agent_default_finalizer_service.py（:612-629）：标志为真时不输出 selection_unresolved 文案。
8. 系统提示文件受哈希锁定，本次不改。
9. 前端：AssistantTurnCard.tsx（:416-433）与 ChatView.tsx（:3087-3106）候选区加按钮“都不用，直接处理”；capabilitySelection.ts 新增 dispatch，body `{selection_source_turn_id, capability_selection_decision:"native"}`，沿用现有锁与禁用逻辑（chatStatus 非 ready 时禁用）；提示文案改为“点击候选、回复编号，或选择‘都不用，直接处理’”。不做打字识别。
10. agent-runtime（Node）不改。

## 防伪造与作用范围
标志只能来自 HTTP 请求且必须绑定本会话最新、终态、未被消费的唯一选择卡；模型无工具可写 dispatch_context / capability_state；只对这一次 host run 生效，下一轮默认 False。

## 测试（必须）
- test_default_agent_capability_decision_protocol.py：标志为真且已交付非空候选时，native 与 execution 守卫放行，list_skills/request_skill_selection/run_skill 被拒、不生成 recovery CTA；标志为假行为不变；capability_executed 失败时标志不能绕过失败锁。
- phase6 host 策略单测与 integration test_agent_runtime_phase6_pg.py：新键序列化往返、缺键兼容、opt-out 从 dispatch_context 到 capability_state、下一轮默认 False。
- selection origin：decline 需终态最新唯一选择卡；源 turn 后有用户消息→stale；已被某能力消费后 decline→selection_already_resolved；client_message_id 重放去重；同时带 requested_skill_id→422；恢复 execution_request 与 runtime_file_ids；不带 selection_source_turn_id 得不到标志。
- finalizer：opt-out 运行不出 selection_unresolved。
- 前端：ChatView.capabilitySelection.test.ts（body 与锁）、AssistantTurnCard.test.tsx（按钮渲染与禁用）。

## 交付
在给定 worktree 分支提交；不推送、不合并、不部署。禁止读取或打印 .env/密钥；禁止选择或调用 MiniMax-M2.7。汇报改动、测试命令与结果、偏离及原因。
