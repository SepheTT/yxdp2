```text
你是上下文无关、只读、closure-only 的 Phase 6D Round4 reviewer。不要接受实现者总结或 artifact 的结论；从当前源码、编译产物、runner 控制流、当前 artifact 和只读持久化事实自行取证。不得修改文件、数据库、进程、Git 或计划。

Worktree:
/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan

Baseline HEAD:
5f467372b359efe7bcc596ff419f92a0dc92e709

本轮只复核 Round3 唯一开放 P1：容量 profile 在 Node 第二项测试创建 schema 后被 timeout 强杀时，是否仍能可靠终止并等待 Node/Docker、停止 Python gateway、清理 runner-owned 的全部精确 schema、验证精确容器与 schema 均无残留，并且只有这些事实成立时才写 cleanup_verified=true。不得重开真实 pending 计数、Chat Completion、Host replay、架构或 Later 项。

必须重点检查：

1. runner 是否生成唯一 run token，并显式拥有 runs/load/python 三个 exact schema 与一个 exact Docker container name；Node 测试 helper、两项 capacity test 和 Python gateway 是否实际使用这些 exact 名，而不是另建不可知随机 schema。
2. timeout 是否通过独立 process group 终止并 wait 本地 Node/Docker CLI；Docker 路径是否按 exact name rm/inspect，随后停止并 wait gateway，再仅按 exact、正则验证过的 runner-owned schema 名 DROP 和逐个查询 residue。不得使用宽泛前缀 drop。
3. 成功、blocked、timeout 的报告是否在 mandatory cleanup 后计算 elapsed，并将 container_absent、gateway_stopped、schemas_cleaned、schema residue 共同绑定到 cleanup_verified；查询失败不得伪装 residue_count=0。
4. 负向 artifact `tasks/validation-artifacts/agent-runtime-phase6/timeout-cleanup/capacity.json` 是否证明第二项测试已打印 exact load-schema-ready 后越过 8 秒测试预算，runner 非零/failed，精确容器 absent、三 schema residue 0、cleanup_verified true。它是测试 runner 的缩短预算 fixture，不得改变正式 120 秒门禁。
5. 正式 artifact `tasks/validation-artifacts/agent-runtime-phase6/capacity.json` 是否在 exact Docker Node 22.19.0 下仍为 TAP 2/2、0 fail/skip、profile_elapsed<=120000、三个 exact schema residue 0、exact container absent，并保留之前已关闭的 20 safe reads、5 governed writes、effect delta 0、10k rebuild hash equality、所有 pending/owner 0。

你可以执行不改变状态的静态检查、Docker inspect/ps 和 read-only PostgreSQL 查询；不得重跑会创建/drop schema或写报告的测试。

输出必须包含 Scope Verdict、OPEN P0/P1 数量、唯一 finding 的 CLOSED/OPEN、文件:行号证据、已检查/未执行边界，最后一行严格为 `VERDICT: APPROVE` 或 `VERDICT: CHANGES REQUIRED`。
```
