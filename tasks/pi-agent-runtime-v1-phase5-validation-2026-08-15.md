# Pi Agent Runtime V1 Phase 5 validation

日期：2026-08-15
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase5`
分支：`codex/pi-agent-runtime-v1-phase5`
基线/当前 HEAD：`ff6136e3f67927a7c8fb9f2dcd6146dbf49b978d`（未提交）

## 结论边界

本验证只覆盖默认关闭、OpenAPI 隐藏的 `authoring_revision_v1` 纵切。它不证明产品切换、Session retention、生产部署或离线医院交付就绪，也没有授权 commit、push、PR、merge、release 或 deploy。

## 自动化证据

- 锁定 Node `22.19.0` / npm `10.9.3`：79/79 PASS；包含正常 Authoring revision、真实 SIGKILL position 12 Receipt-only 恢复、Python/provider secret presence 负测，以及 Phase 4 crash-prefix 回归。
- Python Phase 3-5 聚焦测试：56/56 PASS。
- 禁用模型与 Registry 路由策略：72/72 PASS。
- 跨语言契约：schema 32、canonical 3、hash 4，全部 PASS；schema 目录与 TypeScript/Python 硬编码清单完全一致。
- `git diff --check`、Python `compileall`、canonical local-stack shell syntax 均 PASS。

closure 复审识别的问题已全部修复并单独验证：public run 要求严格整数且稳定的 `message_timestamp_ms`，同一 payload 两次产生相同 prepare body；下层只创建一个 Grant 并保留首次 expiry。canonical local-stack 的 build/start 使用精确 Node `22.19.0` 与 npm `10.9.3` 离线 bundle，package scripts 不含嵌套 npm/npx，缺少或版本错误的 bundle 均 fail closed。Node 进程由 `env -i` 构造最小环境，配置只接受完整键白名单；Python、provider、model、cloud 等未知键即使为空也稳定拒绝。

最终 fresh-context closure-only 复审对上述最后两项进行独立正反例重现：79 项 Node 检查中的配置测试 8/8、local-stack 定向测试 2/2 通过；28 个空值/非空值禁止键组合全部拒绝；87 个 TypeScript 内存构建产物与当前 `dist` 完全一致；无 bundle 与错误版本 bundle 均退出 1。审查沙箱禁止实际端口绑定（`EPERM`），但精确 Node 已执行 `dist/server.js` 并到达监听调用阶段。最终裁决：`APPROVE`。

## 脱敏真实 PostgreSQL 纵切

验证脚本选择一个已有、具备 department 的非管理员 member，仅记录其 SHA-256 身份摘要。它在唯一临时 schema 中：

1. 创建确定性 loopback managed connection 并调用真实 `check_connection`；唯一 HTTP 路径为 `/`。
2. 创建包含外部 operation binding 的完整 qualified revision 0。
3. 经 `authoring.draft.get` 与 `authoring.draft.revise` 提交 identity-only revision 1。
4. 核验 immutable revision、source invocation、Receipt、Outbox 与 qualified Completion。
5. 证明外部 operation binding 未丢失，但业务路径 `/business/never-called` 从未调用。
6. 证明 draft 未 Apply、未 publish。
7. 删除唯一临时 schema；随后数据库查询确认残留验证 schema 为 0。

结果：revision=2、outbox=1、Completion qualified、source invocation 匹配、connection check revision=1/1、业务 operation 调用次数=0。

## 保留边界

- `AGENT_RUNTIME_ENABLED=false` 与 `AGENT_RUNTIME_EXPERIMENTAL_AUTHORING_ENABLED=false` 均为默认值。
- 三个 experimental API 不进入 OpenAPI，没有前端入口。
- Phase 5 未修改 Pi fork；运行依赖仍固定为 manifest 中的 `c68b0a28b929fe73425f2aa771b72f8b0b27bb95` / `0.84.1-yxdp.4` 制品。
- 未新增 Apply、Publish 或外部业务操作执行能力。
- Session retention 未关闭前，不允许产品开放；生产/离线部署仍属于 Phase 6 前置项。

机器可读证据见 `tasks/pi-agent-runtime-v1-phase5-validation-2026-08-15.json`。
