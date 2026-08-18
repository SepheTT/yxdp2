# Phase 6D greenfield Claude plan review — Round 3 open-only

**OPEN P1-1｜synthetic metadata 的 `skill_version_id` 未冻结具体值**

计划 §4.3 只写“当前 Pi Default Agent policy version constant”，但 `backend/app/services/deep_agent_tool_runtime_service.py:3737` 硬等于 `DEFAULT_AGENT_VERSION_ID` 才开 `capability_decision_state`。取新值即静默丢弃 `chat.py:4780` 冻结的 structured_skill_target（计划明确保留的 Skill handoff），且不 fail closed。最小修订：§4.3 写死 `skill_version_id = DEFAULT_AGENT_VERSION_ID`（版本演进只走 `method_version`），§7.2 加一条 capability_decision + frozen target 断言。

**OPEN P1-2｜Node 侧 system prompt 替换未落到具体改动**

§4.1 指出 `agent-runtime/src/runtime/runtime-profile.ts:68` 的 `default_agent_v1.systemPrompt` 只有一句 transport policy，但 §5 代码改造清单只列 `contracts.ts`，§4.2.4 仅要求“校验 asset”。只校验不替换，进模型的仍是旧一句话，完成条件 5 落空。最小修订：§5.1 增加“`runtime-profile.ts` systemPrompt 改为读取 packaged `default-agent-assets/system-prompt.md`，与 `runtime-constants.json` hash 不符即启动失败”。

VERDICT: NOT READY
