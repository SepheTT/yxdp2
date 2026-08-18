# Phase 6D greenfield Claude plan review — Round 4 closure

Round 3 P1-2（packaged prompt 全文读取 + hash mismatch startup fail closed）：`CLOSED`。

## OPEN P1-1

版本号身份锚错。Pi 路径 capability decision 由
`agent_runtime_phase6_host_service.py:110` 无条件 `enabled=True`、frozen_target
取 dispatch context（`:433`），executor 只 `capability_state_from_json` 还原；
`deep_agent_tool_runtime_service.py:3737` 的 version-id 相等门只存在于计划要删的旧
in-process loop。故“改成其他 version id 的负例必须 fail closed”在 Pi 上没有对应
触发点，正例归因也错误。

最小修订：把 version metadata 与 audit provenance、Host frozen target/enabled 通路
分开；若仍要求 synthetic identity fail closed，则在 executor 明确新增校验并写入计划。

VERDICT: NOT READY
