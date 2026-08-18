对 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan/tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md` 做只读 closure review。仓库同目录，基线 `5f467372`。系统未正式上线，本地 legacy 数据不是外部兼容契约；模型/route/运行栈/commit/deploy未授权。

只回答当前仍 OPEN 的 P0/P1；不要输出 CLOSED 项、P2、背景、优点或长篇总结。每个 OPEN 最多 180 字，必须含 `文件:行号` 与最小修订。若没有 OPEN P0/P1，只输出两行：

`OPEN P0/P1: None`
`VERDICT: READY`

若存在，则最后一行为 `VERDICT: NOT READY`。独立读取计划、AGENTS/最高优先级文档和相关代码；不采信旧 review，不修改任何状态。特别判断：计划是否已足够具体，可在不猜测的情况下完成 Pi-only ordinary Chat、旧 loop 删除、synthetic policy/assets、contract packaging、前端错误语义和 isolated capacity。
