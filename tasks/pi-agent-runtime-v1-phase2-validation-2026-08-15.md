# Pi Agent Runtime V1 — Phase 2 Validation

> 日期：2026-08-15
>
> 结论：**PHASE 2 COMPLETE — FRESH-CONTEXT CODEX CLOSURE `APPROVE`**
>
> Claude 状态：首次全新上下文审查提出的两项 P1 已关闭；第二次 closure-only 因 Claude 会话额度耗尽未返回结论，不能记为 Claude 通过。
>
> 停止边界：未开始 Phase 3，未 push、PR、merge、release、deploy、迁移数据库或切换产品入口。

## 1. 交付结果

Phase 2 在 Phase 1 的 durable R1 基础上完成 R2-R7：generation recovery、tool effect sandwich 与 replay、queue/config/write、abort/close/failure drain、deferred redemption，以及对应的 bounded restore。yxdp2 新增 single-main-lane manual-drive adapter，把产品 refs 写入 Pi 的 canonical `op.meta`、`op.state` 与 `fact.custom`，未建立第二份 control journal。

关键闭环：

- host-only、不可投影的 custom write 只推进 leaf，不错误推进 semantic trigger；reopen 后仍恢复同一 generation。
- 缺失 identity 与 deferred handle mismatch 都进入确定性 failure drain。
- R7 mismatch 完成后原子删除 `op.meta`/`op.state`、写入 `lane.lastResult` 并清空 `currentOperationId`。
- adapter 在载入 carrier 前不产生模型 effect；显式 drive 后才运行。
- product profile 固定 single main lane、manual drive、`retry.enabled=false`、`compaction.enabled=false`。
- `.3` 制品保持首次发布字节不变；所有活动依赖切换到新建、不可变的 `.4` 制品。

## 2. 本地提交与分支

### yxdp2

- 分支：`codex/pi-agent-runtime-v1-phase2`
- `ea3ab4de` — `feat: integrate Pi R2-R7 runtime`
- `92ba75b1` — `chore: refresh Pi Phase 2 artifacts`
- `d8293c90` — `chore: publish immutable Pi yxdp.4 artifacts`
- 本文件与计划状态由最终 closure 文档提交记录。

### Pi fork

- 分支：`codex/yxdp2-agent-runtime-v1-phase2`
- `f5b9508e6` — `feat(agent): complete durable R2-R7 runtime`
- `6a8b8d093` — `fix(agent): preserve checkpoint across host-only writes`
- `73d42f7b4` — `test(agent): cover missing identity recovery`
- `03aa2d64a` — `fix(agent): preserve unprojected checkpoint triggers`
- `c68b0a28b` — `fix(agent): publish closure fixes as yxdp.4`

## 3. 验证证据

冻结工具链：Node `22.19.0`、npm `10.9.3`。

| 验证项 | 结果 |
|---|---|
| Pi root `npm run build:offline` | PASS |
| Pi root `npm run check` | PASS |
| R3-R7 focused tests | 20/20 PASS |
| Pi agent full suite | 333 PASS，1 个平台条件 skip |
| Pi AI compatibility suite | 905 PASS，802 个登记 skip；其后仅版本/测试元数据变化 |
| Pi telemetry suite | 15/15 PASS；其后仅版本元数据变化 |
| coding-agent real create-harness suite | 12/12 PASS；其后仅版本元数据变化 |
| yxdp `agent-runtime` Memory/PostgreSQL tests | 52/52 PASS |
| fresh seeded cache + fresh offline `npm ci` + `npm run check` | PASS，117 dependencies |
| exact-lock `npm audit` | 0 vulnerabilities |
| artifact manifest/hash/lock/SBOM/dry-run verifier | PASS |
| `.4` 解包内容对 Pi fork `c68b0a28…` | 972/972 members byte-identical |
| packaged production source maps 对 fork source | exact content-hash match |
| MiniMax model/provider endpoint/env forbidden scan | 0 matches |
| package licenses | 3/3 MIT |
| cumulative JSON Schema/canonical/hash corpus | 24 schema、3 canonical、4 hash PASS |
| Node runtime probes | disabled: health 200/readiness 503；enabled: health 200/readiness 200，phase=`phase2-r2-r7`；probe 后 server source 未变 |

SBOM 记录 117 component rows / 116 unique refs、118 dependency rows / 117 unique refs、0 missing licenses、0 workstation/local file URL；重复项来自 npm 根组件表示，verifier 已按现有契约通过。

## 4. 不可变离线制品

来源：`earendil-works/pi@c68b0a28b929fe73425f2aa771b72f8b0b27bb95`。目录：`third_party/pi/0.84.1-yxdp.4/`。

| 包 | SHA-256 | files | packed / unpacked bytes |
|---|---|---:|---:|
| `@earendil-works/pi-agent-core` | `b4809e8faf399931aec852755aadf8b0d5148eee8cd582f7a0cc61787b7ba2a9` | 222 | 483779 / 2715511 |
| `@earendil-works/pi-ai` | `3654a1f650dc1eb5bc7dec9a70cbc32d2852a7c19f90733efd4764dd831a8e3c` | 724 | 753334 / 4010573 |
| `@earendil-works/pi-telemetry` | `8fff6f1bbb15dc6640e092a8a147dd17b65855503cfd2a093a1a165a5fea6d45` | 26 | 27335 / 157999 |

`.3` 整棵制品树恢复为首次引入提交 `ea3ab4de` 的字节内容，tree id 为 `08e94af76238e7f4f944d732cc71e7164ee1825c`；`.3` agent tarball SHA-256 为 `0820051a25783d79f9ca93862c95a573ef0de2d50f7fbcc0583767ea2270ff1c`。活动 package/lock/shrinkwrap/install-lock 均只解析 `.4`。

## 5. 审查历史

首次全新 Claude Phase 2 审查结果摘要（按原结论记录；非逐字转录）：

```text
P1 — unprojected custom write incorrectly advances the semantic trigger, while restore rejects leaf != trigger. A host-only write between a model request and crash can therefore make a valid checkpoint unrecoverable.

P1 — the R7 deferred-handle mismatch route is not proven by a regression test that verifies the actual distinct handle and terminal register cleanup.

P2 follow-ups — adapter post-acceptance failure window; discarded suspended list; guard reports the wrong error type; overflowRecoveryUsed is a future R9 landmine.

CHANGES REQUIRED
```

两项 P1 分别由 `6a8b8d093`、`73d42f7b4`、`03aa2d64a` 关闭；四项 P2 不阻断 Phase 2，保留为 Later，且不得借此提前进入 Phase 3/R9。

第二次 Claude closure-only 返回：

```text
You've hit your session limit · resets 4:30am (Asia/Shanghai)
```

首次全新 Codex closure-only 找到并关闭两项 P1：`.3` 不可变包身份被复用，以及 R7 测试未明确断言 operation register 清理/current id reset。修复提交为 Pi `c68b0a28b` 与 yxdp2 `d8293c90`。

最终全新上下文 Codex closure-only 结果：

```text
No P0/P1 findings.

- Package immutability closed: current `.3` tree and all four blobs exactly match `ea3ab4de`; `.4` manifest records source `c68b0a28…` and matching hashes ([manifest.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase2/third_party/pi/0.84.1-yxdp.4/manifest.json:4)). All eight public workspaces, internal pins, root lock, shrinkwrap and install-lock resolve to `.4`. Active runtime pins are repository-relative `.4` tarballs ([package.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase2/agent-runtime/package.json:16)).
- Artifact verifier passed all hashes, lock entries, SBOM and dry-run file lists: 222/724/26 files. All 972 tar members match the Pi worktree bytes; the packaged production source-map content hashes exactly to source commit `c68b0a28…`. Forbidden deliverable marker scan returned zero.
- R7 closed: the faux provider creates the original random handle ([faux.ts](/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase2/packages/ai/src/providers/faux.ts:524)); the regression returns a distinct ID and asserts the failure, `lane.lastResult`, register deletion and lane reset ([agent-harness-r3-r7.test.ts](/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase2/packages/agent/test/harness/agent-harness-r3-r7.test.ts:642)). Production converts mismatch to `failure_drain` and `finishRun` atomically deletes `op.meta`/`op.state`, writes `lane.lastResult`, and nulls `currentOperationId` ([agent-harness-runtime.ts](/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase2/packages/agent/src/harness/agent-harness-runtime.ts:3770)).
- The focused Vitest could not start because the read-only sandbox denied Vite temporary-directory writes (`EPERM`); no test assertion failed. Pin, shrinkwrap, install-lock, artifact, and static source/package checks passed.
- Both phase worktrees are clean at the expected heads. Original `HEAD=main=origin/main=324e5f1d…`, divergence remains `0/0`.

APPROVE
```

审查沙箱无法启动 Vitest 的 `EPERM` 已由正常可写环境的 focused 20/20 和 full agent 333 PASS 独立关闭。

## 6. Now / Later / Not started

- **Now — complete:** R2-R7、manual-drive adapter、`.4` 离线制品、供应链验证、P1 closure。
- **Later:** 上述四项 Claude P2；只有在对应阶段的真实失败链或 Gate 要求出现时处理。
- **Not started:** Phase 3 Python Model Gateway/custom provider、业务数据库 migration、产品入口迁移、旧 runtime 删除、远端发布链。

最终判定：**READY TO REQUEST PHASE 3 AUTHORIZATION；PHASE 2 APPROVE。**
