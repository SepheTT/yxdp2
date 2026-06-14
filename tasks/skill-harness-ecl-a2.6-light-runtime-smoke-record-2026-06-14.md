# A2.6-light：真实入口链路 smoke（记录，2026-06-14）

> **这不是完整 A2.6。** 完整 A2.6（v1≡v2 的 result.json 结构等价）依赖真实 LLM，已 **deferred 到 A5**。
> 本记录说明：mock 下能验到哪、验不到什么、为什么、剩下的什么时候补。

## 背景
A2.6 原计划：开关 OFF 时，对同一份合成处方分别跑 v1、v2，比对两边产出的 `result.json` 结构等价（顶层 keys / finding schema / evidence schema / status 枚举 / `validate_result.py` 是否过 / 无 ECL 专属输出污染）。

跑 mock 探路后发现：**mock LLM 跑不出 `result.json`**，所以「v1≡v2 结构比对」在 mock 下做不了。这是 mock 的能力边界，不是 A2.6 代码失败。

## mock 下真实链路走到哪（精确 stage）
- 入口：真实 `run_skill_sync`（未绕服务层）；`EVIDENCE_CONVERGENCE_ENABLED=false`（已断言）。
- 路由：v2 进 `runtime_mode=deep_agent` + `execution_protocol=tool_runtime_v1`，**未降级**，与正常 deep_agent skill 一致。
- 卡点：`run_tool_runtime_agent` 进入 agent 循环第 1 步 → 调 `_call_llm_with_tools`（`general_task_service.py:1660`）→ mock 模式（`:3055-3060`）返回 `{"content":"[mock] ...","tool_calls":None}` → agent 无工具可调 → **当场结束** → bundle 工具链（scan/retrieve/validate/assemble）一个都没跑 → 产不出 `result.json`。
- 结果：`general_runs.status=success`（没报错而已）、`output_object_json=None`、`output_artifacts_json=[]`、零 artifact。

## A2.6-light 已验证（committed 测试 `TestPpiV2RuntimeSmokeFlagOff`）
1. v2 注册 + 发布态正确，经真实 `run_skill_sync` 路由到 **deep_agent + tool_runtime_v1**（未降级）。
2. 开关 OFF 时 **零 ECL 专属输出/事件污染**，三处都断言：①`general_runs.output_object_json` 为 null；②`output_artifacts_json` 无 `convergence`/`evidence_convergence`/`ecl_` 标记的 artifact；③**`general_run_events` 每条事件**（event_type/status/label/detail/payload_json）都不含上述标记（真实 run 确实发了 4 条 lifecycle 事件 started/llm_round_started/completed×2，断言它们全是 ECL-free，非空跑）。run_purpose 用中性值 `phasea_smoke`，使 `ecl_` 标记扫描不会自撞。—— 「开关关掉=现网零行为变化」这条安全主张，在真实入口端到端得证。
3. run 以 `status=success` 收尾（开关 OFF 路径不报错）。

测试**不断言任何业务结果**（不读 result.json 内容、不比对 finding）。隔离方式：UUID code+name、事务回滚（只回滚 DB）、按 run_id 兜底清沙箱目录；缺 tool_runtime/缺 mock/开关 ON 时 `skipTest`。

## Deferred gate → A5
**v1/v2 的 `result.json` 结构等价（含 `validate_result.py` 是否过）移到 A5**：真实 LLM（MiniMax-M2.7）+ 真实处方阶段。届时本来就要真实执行，信号才干净（不掺模型可达性/沙箱耗时/prompt 质量/样例稳定性的噪声）。

复跑完整版的方式（A5 时）：`LLM_MOCK_MODE=false` + 端点可达 + `skill-runtime:latest` 在；对 v1、v2 各跑 `run_skill_sync` → 经 `app.external.adapters._artifact_file_path` 取 `result.json` → 比结构等价 + 两边都过 `scripts/validate_result.py` + records 非空 + 无 ECL 污染。探针原型见会话内 `/tmp/a26_probe.py`（未入库）。

## 副作用诚实交代（非「零副作用」）
事务只回滚 **DB**，不回滚文件系统 / Docker。本轮：agent 第 1 步即止、沙箱未真正 stage → 无遗留目录（已核 `sandbox_staged` 为空）；测试 tearDown 仍按 run_id 兜底清理。`general_runs` 列名为 `status/error_stage/error_text`（无 `error_message`）、`output_object_json`、`output_artifacts_json`。
