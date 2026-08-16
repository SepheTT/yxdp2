你是独立只读 reviewer。closure-only，不改文件、不跑测试。只复查你上一轮新指出的一项：

> `never` replay 工具的 dispatcher 抛异常时，可能已产生副作用，不得写 `failed/effect_committed=false` 的虚假 receipt；旧 attempt 的 worker 回写也不得污染新 attempt。

只读：
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_default_tool_executor_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/tests/integration/test_agent_runtime_phase6_pg.py`

确认 thrown exception + replay_policy=never 是否落 `suspended_manual`、Host `lifecycle_blocked`、不写 receipt；safe replay 工具是否仍能得到真实 failed receipt；回写前是否重新核对 binding/host attempt。

输出不超过 500 字：`CLOSED` 或 `OPEN`（OPEN 必须带绝对路径、行号和因果链），最后严格写 `Verdict: APPROVE` 或 `Verdict: CHANGES REQUIRED`。足够后立即停止。
