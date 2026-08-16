你是 Phase 6A closure-only 的独立严格代码审查者。当前仓库已有一轮完整审查，Round 1 的唯一 P1 阻断项固定为下面 5 项。请自行读取当前源码、当前未提交 diff、对应测试与验证制品，独立复查；不要接受 Codex 的摘要作为事实，不要修改任何文件。

冻结边界：只审 Phase 6A；selector 默认 legacy；不得要求提前实现 Phase 6B/6C；不得 commit/push/deploy/canary/Phase6D；不要重开已经确认无误的 Phase 0-5 架构，也不要把 Round 1 的 P2 follow-up 升级成阻断，除非当前改动直接造成新的 Phase 6A 安全、数据一致性或可恢复性回归。

Round 1 待闭合项：

1. `scripts/validate_agent_runtime_offline_delivery.sh` 在 `rg` 缺失时可能把 scan exit 127 当成“无匹配”，并写出假的 scan passed。
2. lifecycle 新请求/重试在 binding 已 revoked 后可能取不到 `expected_runtime_session_id`，跳过 unknown-effect 检查和 Node delete，再物理删除 Chat；若 durable binding/turn facts 存在而 runtime identity 缺失，必须 fail closed。
3. Node 生产 DSN 的 `new URL(value)` 异常可能携带完整 credential-bearing input；启动失败日志只能输出有限 safe code。
4. lifecycle 测试缺 delete、每个 durable resume/crash 边界、unknown-effect 拒绝和 purge 保留语义。
5. Node delete cursor fence 错误应是 frozen HTTP 412，不是 409；Python 收到 412 后必须丢弃缓存 epoch 并重新读取，同时 Node 错误重试必须有 durable 上限而不是无限循环。

请重点读取并交叉验证至少这些文件：

- `agent-runtime/src/config.ts`
- `agent-runtime/src/server.ts`
- `agent-runtime/src/http-error.ts`
- `agent-runtime/src/postgres/session-repo.ts`
- `agent-runtime/src/test/config.test.ts`
- `agent-runtime/src/test/agent-runtime-phase6-foundation.test.ts`
- `backend/app/services/agent_session_lifecycle_service.py`
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`
- `scripts/validate_agent_runtime_offline_delivery.sh`
- `scripts/build.sh`
- `tasks/validation-artifacts/agent-runtime-phase6/*`

已有运行摘要仅供定位，必须自行核验源码/报告，不能原样采信：本机 Node `npm run check` 84/84；锁定 Node 22.19.0 容器 84/84；Phase6 lifecycle 15/15；contract 45/3/4；独立 PostgreSQL role/bootstrap/fresh restore 通过；offline image build/audit/SBOM/scan 通过；缺失 rg 的负向命令 exit 1 且在 Docker build 前停止。

输出要求：

- 对 5 项逐项给出 `CLOSED` 或 `OPEN`，附当前文件:行号、触发条件和因果链。
- 只有与这 5 项直接相关的新 P0/P1 回归才可阻断；P2 只列 follow-up，不能改变 closure verdict。
- 若全部闭合，最后单独输出 `VERDICT: APPROVE`。
- 若任一未闭合，最后单独输出 `VERDICT: CHANGES REQUIRED`，并给出最小修复。
