你是独立只读 reviewer。不要修改文件、不要运行测试、不要提交。不要扩展搜索范围；仅读取下列文件及其中直接调用的一层定义：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_default_finalizer_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_completion_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/agent_runtime_phase6_host_service.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/services/tool_runtime/evidence_tokens.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/app/api/internal/agent_runtime.py`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/backend/tests/integration/test_agent_runtime_phase6_pg.py`

只评审 Phase 6B finalizer/completion 闭环：generic candidate 是否必须经过 citation/artifact/run_skill grounded-facts 校验；KB-v2 是否只接受唯一 durable eligible terminal EvidenceToken；finalization 失败是否可被事务回滚而留下可继续提交状态；Completion 是否只依赖精确持久化文本、引用、terminal job 和合格 Host terminal，且幂等。

输出不超过 900 字：
1. findings（按 P0/P1/P2，必须含绝对文件路径和行号；没有写 None）；
2. 每项触发条件与因果链；
3. `Verdict: APPROVE` 或 `Verdict: CHANGES REQUIRED`。
拿到足够证据后立即停止，不要继续探索。
