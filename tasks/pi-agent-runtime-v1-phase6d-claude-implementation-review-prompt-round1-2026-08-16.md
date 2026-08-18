```text
你是 Phase 6D 的独立、只读 implementation closure reviewer。不要接受 Codex 的结论，也不要根据计划声称的状态推断实现正确；必须从当前 Git diff、生产调用链、测试代码和已落盘验证证据自行取证。

仓库：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan
基线：5f467372b359efe7bcc596ff419f92a0dc92e709
当前分支：codex/pi-agent-runtime-v1-phase6-plan
规范计划：tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md

审查边界：
- 这是未正式部署系统的绿地切换；普通 Chat 不保留旧 Loop 或兼容 fallback。历史 legacy ordinary session 只读，不能继续发送。
- pinned Skill、single/multi-document、scheduled notification 是独立业务 owner，不属于要删除的 ordinary Chat Loop。
- 本 Phase 不获准选模型、写 qualification/route、启动产品栈、commit/push/deploy；因此真实 ordinary Chat 在未激活前稳定 503 是预期边界，不是 legacy fallback 的理由。
- Python/yxdp2 继续拥有身份、授权、医疗/证据安全、工具执行、Receipt、审计、完成资格和产品消息真相；Pi/Node 拥有 agent loop 与 canonical session state。
- 只评当前完整 diff 相对上述基线是否达到计划的 Phase 6D 完成条件。P0/P1 必须是真正阻断该目标、安全、数据一致性或可验证交付的问题；不要把 Later 或未授权激活动作升级成阻断项。

必须独立检查至少这些因果链：
1. ordinary create/send/model catalog 是否 Pi-only 且 fail closed；not-ready、provision failure、legacy/notify/冲突状态是否在错误写入前拒绝。
2. 旧 in-process ordinary Loop、selector/allowlist/preflight、隐藏 default Skill bootstrap 是否从生产 caller/config 删除；专用会话是否仍有唯一 owner。
3. client_message_id 重试是否只绑定客户端可稳定重放的请求身份，并重用首次冻结的动态 dispatch context；不同 payload 是否 409。
4. synthetic default-agent metadata、prompt/policy/tool specs/asset hash 是否数据库无关并在 Host 冻结；executor 是否在建立 dispatch context 前验证 exact identity；structured Skill target 是否沿 Host capability state 到 run_skill。
5. raw model candidate 是否不可能成为 Chat 产品真相，只有 Host finalization + committed entry + qualified Completion 可投影。
6. canonical contract tree 是否只有一份，Python package、Node image、backend image、offline delivery 和 runtime resolver 是否使用同一资产；default-agent assets 是否可映射为 /skill。
7. frontend catalog failure 是否不伪造 legacy，residual legacy ordinary 是否禁写，而 pinned/document 仍按专用路径可用。
8. capacity gate 是否在 exact Node 22.19.0 下真实覆盖 20 concurrent default-agent runs、5 exact-one governed writes、10k events、bounded pool/RSS/lag 和 cancel/reset/delete cleanup，且 0 skip；runner timeout/blocked 是否写失败 evidence。
9. migration/schema、部署 wiring、MiniMax 永久禁令和无 commit/no activation 边界是否被破坏。
10. 测试是否验证生产 caller 和持久化语义，而非只做源码字符串或 mock tautology；区分 unit、PostgreSQL integration、Docker、offline image 与未执行的 live/provider 验证。

可读取：当前 Git diff、生产代码、测试、计划、tasks/validation-artifacts/agent-runtime-phase6 下证据。可以运行 git/rg/sed/json 解析等只读命令。不要修改任何文件，不要启动/停止服务，不要写数据库，不要选择模型，不要写 route/qualification，不要 commit。

输出要求：
- 先给 Scope Verdict。
- 只列可操作的 P0/P1；每项必须含 文件:行号、触发条件、完整因果链、为什么阻断 Phase 6D、最小修订与应补验证。不要重开已冻结架构，不要把 P2/Later 混入阻断项。
- 明确列出你实际核验的 evidence 类型以及哪些 live/provider/production-compose 验证未执行。
- 若无开放 P0/P1，明确写 `OPEN P0/P1: None`。
- 最后一行必须严格为 `VERDICT: APPROVE` 或 `VERDICT: CHANGES REQUIRED`。
```
