你是本仓库 Phase 6D 开发计划的独立、只读、对抗性 reviewer。不要接受计划、旧 review、Codex 总结或注释中的任何断言；请从当前 Git、代码、测试、Docker/离线交付路径和最高优先级文档自行取证。

仓库：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`
待评审计划：`tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md`
当前实现基线：`5f467372b359efe7bcc596ff419f92a0dc92e709`

已知产品前提只有一项：系统从未正式上线，只有开发者本人使用；本地 legacy session/run 是测试数据，不是外部用户兼容契约。除此以外，不接受任何预设结论。

要求：

1. 完整阅读 `AGENTS.md`、`00_READ_FIRST_FOR_CODER_CLAUDE.md`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 和待评审计划。
2. 自行检查计划点名的实际生产 caller、配置、schema、session create/send dispatch、Pi Node runtime、Python Host Policy、Tool/Receipt/Evidence/finalizer/Completion、隐藏 Default Agent Skill 依赖、contract/Docker build context、offline delivery、专用 pinned/document/notify/Clinical 路径、测试与验证命令。
3. 判断这份计划是否真的能在不保留双 runtime/迁移系统的情况下，把普通 Chat 收敛为唯一 Pi runtime，并安全删除旧 ordinary agent/direct-LLM loop；尤其检查删除边界是否误删共享能力，是否仍有隐性 legacy runtime dependency，是否出现不可执行或虚假的验收命令。
4. 检查正常、异常、脏数据、并发、幂等、crash/restart/reconcile、容量、observability、离线打包、回滚和授权边界。
5. MiniMax-M2.7 与所有 MiniMax endpoint 永久禁止；发现任何冲突必须报告，不得建议或静默替代。
6. 只读：不得修改文件、Git、数据库、配置或运行状态；不得启动/停止服务；不得创建 commit。
7. 按以下固定结构输出：
   - `1. 总体判断`
   - `2. 严重问题（P0）`
   - `3. 重要问题（P1）`
   - `4. 一般问题与优化项（P2）`
   - `5. 缺失内容`
   - `6. 最容易导致反复返工的 3~5 个点`
   - `7. 建议的修订顺序`
8. 每个 P0/P1 必须给出 `文件:行号` 证据、触发条件、因果链、影响和可执行修订；不要把可选增强升级为阻断项。
9. 最后一行只能是 `VERDICT: READY` 或 `VERDICT: NOT READY`。只有计划已足够具体且不存在 P0/P1 才能 READY。
