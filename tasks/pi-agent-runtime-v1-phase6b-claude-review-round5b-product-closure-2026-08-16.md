## Scope B 闭合评审结论

**Q1 — 两个 hook 都用真实类型选项注册，无类型逃逸。**
`manual-drive-adapter.ts:198` 定义 `const critical = { failureMode: "propagate" } as const;`，分别传给 `before_request`（`:199-207`）与 `after_response`（`:208-233`）。该选项是库的真实签名：`node_modules/@earendil-works/pi-agent-core/dist/harness/hooks.d.ts:16-19` 的 `on(name, handler, options?: { id?: string; failureMode?: "report" | "propagate" })`，运行时在 `hooks.js:203-204`（before_request）和 `hooks.js:234-235`（after_response）各自 rethrow。适配器全文无 `as any` / `as unknown` / `@ts-expect-error`（唯一的 `as unknown as` 在测试里取私有 harness：`test/manual-drive-adapter.test.ts:271`，非生产类型逃逸）。

**Q2 — 提交次序确认为“先钩子后落库”，负测证据成立。**
因果链：`agent-harness-runtime.js:2678-2727` 的 assistant intent 只写 `op.state` 寄存器（预留 `responseEntryId`，不含任何文本）→ `execution/assistant.js:51-58` 在流结束后、返回前调用 `afterResponse`，其 catch（`:60-63`）只吞 `AbortRequested`，其他异常原样抛出 → `agent-harness-runtime.js:2782-2797` 把它桥到 `hooks.runWithGate("after_response")`；observer（`:2814-2835`）只发事件不落库 → 唯一的消息 append 点是 `:2853` 调用的 `commitAssistantSettlement`（`:2906`），位于钩子之后。因此 `finalizeAssistant` 抛错时，raw candidate 没有任何先行落库位置；`retry` 已在 `manual-drive-adapter.ts:248` 关闭，不存在静默重发。`drivePrepared` 在 `:470 await drive` 处 reject，`:476 finalizeRun` 不执行，终态条目也不会写。
负测 `test/manual-drive-adapter.test.ts:123-172` 走的是真实 `prepare + drivePrepared` 路径（非直调 hook），断言 reject 匹配 `/AgentHarness storage or invariant fault/`、assistant 消息数为 0（`:166`）、raw 文本不出现在任何消息条目（`:167`），且 `verifyCompletion`/`terminalMessage` 被设为“一旦调用即失败”。证据充分。

**Q3 — yxdp.5 一致，validator 行为与声称一致。**
`Dockerfile:4-6,11` 的 COPY 路径（`agent-runtime/package.json|package-lock.json`、`third_party/pi/0.84.1-yxdp.5`、`.offline/npm-cache`、`contracts/agent-runtime/v1`）与 validator 组装的构建上下文（`scripts/validate_agent_runtime_offline_delivery.sh:34-38,48`）逐项对齐；`WORKDIR /workspace/agent-runtime` 下 `package.json:17-19` 的 `file:../third_party/pi/0.84.1-yxdp.5/*-0.84.1-yxdp.5.tgz` 可解析，`package-lock.json:11-13,491-492,508-509,533-534` 全部锁在 `0.84.1-yxdp.5`。
validator 确实：校验 pi manifest 的 sha256+sha512（`:50-62`）→ 禁用供应商扫描（`:64-70`）→ `docker build --network=none`（`:86`）→ 校验镜像用户 `10001:10001`（`:88-89`）、env 白名单精确等值（`:91-96`）、镜像内 4 个契约文件存在（`:98-99`）→ 从镜像内取 SBOM（`:102-103`）、`npm audit --offline`（`:104`）、image inspect/digest（`:109-110`）、缓存清单与交付完整性（`:111-154`）。
产物侧：`agent-runtime-phase6-integrity.json` 记录 Dockerfile / package-lock / pi manifest 三份哈希 + 三个 yxdp.5 tarball 的 sha256/sha512；`agent-runtime-phase6.cdx.json` 有 21 处 `0.84.1-yxdp.5`；`agent-runtime-phase6-image-digest.txt` 为单行本地 inspect 输出，与默认 `IMAGE_TAG` 命名一致。**缓存清单里 0 处 yxdp.5 是正确的**，不是漂移——三个 pi 包是 `file:` tarball 依赖，不进 npm cache。
（本轮为只读评审，未执行 shell，哈希与 digest 只做内部一致性核对，未重算。）

**Q4 — 默认仍为 legacy，本次工作不隐含灰度激活。**
`backend/app/core/config.py:789-790` 默认 `"legacy"`，`:882-884` 只接受 `legacy|pi_v1`；`.env.production.template:303-304`、`docker-compose.prod.yml:131-132` 均为 `legacy` + 空 allowlist；`scripts/lib/agent-runtime-production.sh:24-31` 是第二道门（切 `pi_v1` 必须给非空且非 `*` 的 allowlist）。Phase 6B 触及的是 adapter hook、validator 与验证产物，未改动上述任一默认值。

### P0/P1
无。Scope B 内的四项 finding 全部闭合。

一条非阻断（P2，仅记录不要求改）：`scripts/validate_agent_runtime_offline_delivery.sh:64-70` 的禁用供应商扫描覆盖不到 `.tgz` 内部与镜像内 `node_modules`，而 vendored `pi-ai` 的 dist 里存在大小写不敏感命中（provider 目录 JSON 等），所以 integrity 产物里的 `"forbidden_provider_scan":"passed"` 覆盖面小于字面含义。不构成路由风险：agent-runtime 只注册固定的 `YXDP_GATEWAY_PROVIDER`（`src/providers/yxdp-python-gateway.ts:187,424,505,512`，`baseUrl: "internal://python-model-gateway"`），模型解析在宿主侧受禁令门禁约束。

（读取预算：用了 21 次工具调用，比约定的 20 次多 1 次，多出的一次用于确认 Q4 的后端默认值。未做任何编辑、提交或部署。）

APPROVE
