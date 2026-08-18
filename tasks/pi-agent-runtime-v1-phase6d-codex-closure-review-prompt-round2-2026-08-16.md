```text
你是 Phase 6D 的独立 closure-only reviewer。只读复审当前 worktree：
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan

基线：5f467372b359efe7bcc596ff419f92a0dc92e709
当前分支：codex/pi-agent-runtime-v1-phase6-plan
禁止修改文件、数据库、运行栈、Git index/branch；禁止接受实现者总结，必须从当前 diff、生产 caller、持久化表和测试源码自行取证。

本轮只能复核上一轮两个 P1，不得重开已关闭架构或把明确列为 Later 的 live model/route/部署验证升级为 blocker：

P1-1：Chat 在 Python-qualified Completion 前暴露/持久化 assistant truth。
验收：Completion false/error/missing、伪造 Node succeeded 时 SSE assistant text delta=0 且 chat_messages assistant text delta=0；唯一 qualified Completion 必须通过 business_refs 精确绑定 finalization receipt 与 committed entry 后才投影一次；重复投影仍 exactly one；异常路径只发 terminal tool-result metadata。

P1-2：capacity 使用 shadow table/tautological SQL，未走生产 write/rebuild/cancel 路径。
验收：exact Node 22.19 isolated runner 零 skip、总时限 <=120s；20/20 真实安全 read tool；5/5 Node→Python production acceptance/job/executor/receipt/finalization/qualified Completion；至少一个 effect commit 后响应断开并由 receipt reconcile，effect delta=0；10k 通过 production SessionStorage/projector 写入并通过 production events API 读取，调用 rebuildSessionProjections 后 incremental/rebuild projection hash 一致；活动 owner 下 delete 被拒、cancel 后可删；pool<=10，最终 zero active/pending/session/schema residue。

同时复核为真实容量路径修复的 host/start 多轮幂等：只能按 immutable run/session/attempt/frozen_target 恒等 replay，不能放宽不同 attempt 或 frozen target。

当前实现者声称已执行的证据仅作为定位线索，必须检查对应源码/报告，必要时运行只读或 isolated 验证：
- lifecycle 36/36，default-agent 11/11，chat-adapter 10/10；
- exact Docker Node 22.19 capacity 2/2、0 skip，报告 tasks/validation-artifacts/agent-runtime-phase6/capacity.json；
- Node npm check exit 0；frontend API+DOM 与 tsc 通过；Python contracts/compile/diff-check 通过；offline delivery 通过；
- 扩展 agent-platform regression 161 项中 159 pass、2 fail；两项均为未修改的 baseline stale schema golden，相关 test 与 production 文件 hash 精确等于 HEAD。不得把无因果关系的 baseline failure 归为本轮回归，但可以核实该判断。
- 一个早期失败运行遗留的精确临时 schema 已删除；当前 capacity schema residue=0。

输出格式：
1. 仅列仍开放的 P0/P1，给出 file:line、触发条件、因果链、为何阻断、最小修复、精确验证。
2. 明确说明两个原 finding 各自 CLOSED 或 OPEN。
3. 列出实际检查/执行的证据与明确未执行但不阻断的 Later 项。
4. 最后一行必须是 `VERDICT: APPROVE` 或 `VERDICT: CHANGES REQUIRED`。
```
