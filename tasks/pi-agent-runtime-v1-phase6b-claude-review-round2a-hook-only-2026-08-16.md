# Claude Phase 6B Review Round 2A — Pi Hook Boundary

## Finding

**产品实际安装包不支持 `failureMode: "propagate"`，critical hook 抛错被静默吞掉。**

- `agent-runtime/package.json:17` 与 `package-lock.json:491-493` 锁定 `@earendil-works/pi-agent-core@0.84.1-yxdp.4`。
- 实际安装包 `agent-runtime/node_modules/@earendil-works/pi-agent-core/dist/harness/hooks.js:19-22,199-201,227-229` 没有 `failureMode`，`before_request`/`after_response` 异常仅 report 后继续。
- fork 源码 `packages/agent/src/harness/hooks.ts:44,253,285` 已实现 propagate，但尚未进入产品安装包。
- `agent-runtime/src/runtime/manual-drive-adapter.ts:198-209,235` 的 cast 只绕过类型检查，yxdp.4 会忽略未知键。

## Causal chain

finalizer 抛错后，安装包吞掉异常，Pi 继续提交未经 finalizer 改写的模型候选文本；后续 `finalizeRun` 的 receipt 缺失校验只能事后失败。`before_request` 门禁异常同样会被吞掉，且没有后置补救。

修复必须推进包含 propagate 语义的 fork 包并更新 lockfile，或改用不依赖 hook propagate 的提交前硬阻断路径。

**Verdict: CHANGES REQUIRED**
