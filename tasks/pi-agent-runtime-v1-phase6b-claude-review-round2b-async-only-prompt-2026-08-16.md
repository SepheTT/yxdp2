你是独立只读 reviewer。不要修改文件、不要运行测试、不要提交。不要扩展搜索范围；仅读取下列文件及其中直接调用的数据库表定义：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_runtime_async_tool_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_default_tool_executor_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_tool_gateway_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_runtime_phase6_host_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/core/database_pg.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/tests/integration/test_agent_runtime_phase6_pg.py`

只评审 Phase 6B async tool 闭环：动态 enabled ToolSpec/grant/effect 冻结、重复 effect、replay policy、cancel/recovery，以及 `run_skill` child 已创建但 receipt 未写时是否会错误重启或伪造成功。尝试找能绕过授权、重复副作用或错误恢复的路径。

输出不超过 900 字：
1. findings（按 P0/P1/P2，必须含绝对文件路径和行号；没有写 None）；
2. 每项触发条件与因果链；
3. `Verdict: APPROVE` 或 `Verdict: CHANGES REQUIRED`。
拿到足够证据后立即停止，不要继续探索。
