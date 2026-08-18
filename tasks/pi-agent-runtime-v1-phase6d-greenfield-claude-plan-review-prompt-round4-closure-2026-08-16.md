只读 closure-only 复核 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md` 最新版。独立读当前代码，不修改任何状态。

仅复核 Round 3 的两个 P1：
1. §4.3 是否 exact 冻结 `skill_version_id=DEFAULT_AGENT_VERSION_ID`，并有 capability decision/structured target 正负验收。
2. §5.1 是否明确 `runtime-profile.ts` 实际读取完整 packaged prompt，而不只是 hash 校验；mismatch 是否 startup fail closed。

同时只报告修订直接引入的新 P0/P1，不输出 P2、背景或 CLOSED 细节。若全部关闭且无新 P0/P1，只输出：

`OPEN P0/P1: None`
`VERDICT: READY`

否则每个 OPEN 最多 180 字，含文件:行号和最小修订，最后 `VERDICT: NOT READY`。系统从未上线；模型/route/运行栈/commit/deploy未授权。
