你是 Phase 6D greenfield 计划的独立、只读 closure reviewer。不要接受 Codex 的 closure 声明；从当前文件和代码重新取证。只复核 Round 1 的具名 P0/P1 及修订是否引入直接阻断开发的新 P0/P1，不重开已确认的绿地架构方向，不把可选增强升级为阻断项。

仓库：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`
计划：`tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md`
Round 1 capture note：`tasks/pi-agent-runtime-v1-phase6d-greenfield-claude-plan-review-round1-capture-note-2026-08-16.md`
基线：`5f467372b359efe7bcc596ff419f92a0dc92e709`

产品前提：系统从未正式上线，只有开发者本人使用；本地 legacy 数据不是外部兼容契约。模型选择、qualification、route 写入、运行栈修改、commit/deploy/release未授权。

closure 项：

1. synthetic metadata 的执行期 identity/必备字段/工具族与 KB scope Gate 是否已冻结，且不会把 marker 误当纯历史字段。
2. 删除 DB bundle materialization 后，`/skill:ro` 与 `spreadsheet_profile.py` 是否有明确 canonical owner、镜像路径和测试。
3. 代码完成但未激活时普通 Chat 必然 503 的产品口径与最小后续激活路径是否明确且不伪造 live success。
4. contract relocation 是否覆盖 Python path、Node local/container resolver、Node Docker、offline validation、fast-deploy rebuild trigger、package data、same-version build/rollback。
5. capacity runner 是否有真实 isolated topology、参数、阈值、cleanup、skip==failure，且没有伪造当前无法证明的 ARQ starvation。
6. frontend 是否覆盖 catalog unavailable、不伪造 legacy、Pi-only/legacy residual/specialized error/read-only semantics。
7. 删除/保留是否逐符号冻结，尤其 `_freeze_default_agent_target`、AI Edit 的 `stream_chat_completion`、shared Tool/Evidence/Artifact/KB 和 execution-budget audit metadata。
8. backend image smoke 是否在 build 后实际 inspect contract assets/hash，而非只证明 Dockerfile能build。
9. Round 1 P2 中会直接导致实施歧义的 rename、provision failure archive、retry dynamic context、wheel package-data、repo-wide static scan 是否已闭合。

要求：

- 完整阅读 `AGENTS.md`、两个最高优先级文档、计划、Round 1 note；自行读取相关代码/脚本。
- 只读，不修改文件/Git/DB/config/runtime，不启动服务。
- 每项输出 `CLOSED` 或 `OPEN`，OPEN 必须给 `文件:行号`、因果链、影响和最小修订。
- 然后列 `New P0/P1`；没有则写 `None`。
- 最后一行只能是 `VERDICT: READY` 或 `VERDICT: NOT READY`。只有所有 closure 项 CLOSED 且 New P0/P1=None 才 READY。
