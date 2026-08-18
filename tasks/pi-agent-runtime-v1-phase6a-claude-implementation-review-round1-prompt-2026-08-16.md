你是独立的严格代码审查者。请在当前仓库自行读取最高优先级文档、Phase 6 READY 计划、Git 基线、当前未提交 diff、生产脚本、契约、测试及验证制品；不要接受下面的测试摘要或计划结论作为事实，不要修改任何文件。

审查范围只限 Phase 6A（生产基础与生命周期），不要要求提前实现 Phase 6B 的完整 Default Agent parity/finalizer，也不要要求 Phase 6C 产品路由/UI。冻结边界：selector 默认 legacy；本轮不得接产品流量；不得 commit/push/deploy/canary/Phase6D。

重点独立验证：

1. expand-first DDL、旧列保存、migration x2、binding/completion/profile identity、host/async/lifecycle tables 和约束；
2. Node additive API、committed message projection、session delete cursor fence/tombstone/purge、live reset、metrics、错误 envelope、exact production env；
3. Python host-policy/async acceptance-status-cancel/reconciler/lifecycle effect-safe skeleton，unknown effect 是否 fail closed；
4. production Dockerfile/compose 的 root context、Node 22.19.0、非 root/read-only、完整 contracts、独立 DB role、loopback-only shared network namespace、backend 替换后 Node recreate；
5. deploy/fast-deploy/backup/restore/health/build 接线，尤其 fresh restore 的 DROP -> CREATE -> role-only -> dump replay -> verify；secret 不得进环境、日志或 manifest；
6. 离线 npm cache、三份 Pi tarball hash、lock、SBOM/audit/scan 证据是否真实且可复现；
7. MiniMax provider/model ban 是否保持；Phase 4/5 是否有回归；
8. 测试是否真正覆盖 6A Gate，是否存在把计划/静态推断冒充运行证据的情况。

当前已有测试摘要（仅供定位，必须自行核验）：Node 本机 `npm run check` 83/83；Node 22.19.0 容器非 crash 套件 69/69（hard-crash 套件在本机全绿，容器内因 host DB/child-process harness 拓扑未作为锁定 Node 证据）；Python focused 26/26；contract corpus 45/3/4；offline image build 通过；独立临时 PostgreSQL 集群 role/bootstrap/fresh restore 脚本通过。

请按严重度列出仅与 Phase 6A Gate 直接相关的 findings，每项必须给出文件:行号、触发条件、因果链和最小修复。P0/P1 只用于阻断安全、数据一致性、可恢复性或 6A Gate 的问题；P2 不阻断时明确标为 follow-up。已闭合的 Phase 0-5 架构不要重开。最后必须单独给出：

VERDICT: APPROVE

或

VERDICT: CHANGES REQUIRED
