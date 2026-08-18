```text
Scope Verdict: CHANGES REQUIRED（Round4 closure-only，仅复核唯一开放 P1）

OPEN P0/P1：1（P0=0，P1=1）

Round3 P1 — OPEN

[P1] Docker inspect 的任意非零退出都被误判为“容器不存在”。

- 证据：scripts/pi_agent_runtime_phase6_validation.py:247 将 inspected.returncode != 0 直接作为 container_absent；同文件:307 随后将其绑定到 cleanup_verified。
- 触发条件：timeout 强杀后，Docker daemon、权限、context 或 API 出错，inspect 非零退出，但并非 No such container。
- 因果链：inspect 未校验错误原因，Docker 状态未知也得到 container_absent=true；gateway/schema 清理成功时 cleanup_verified=true；artifact 可错误声称无容器残留。
- 最小修复：inspect rc=0 判定仍存在；仅在 rc=1 且 stderr 明确表示该 exact name 不存在时判 absent；其他错误一律判 false，并保存 inspect detail。
- 精确验证：注入 daemon/permission/exact no-such/rc0；重跑 8 秒 timeout fixture；重跑正式 Node 22.19 profile。

其余命名子项已闭合：同一 token 的 runs/load/python schema、Node helper 与 Python gateway 接线、独立 process group 强杀和 wait、gateway stop/wait、正则限制的 exact schema DROP、查询失败不伪装 residue 0，以及 cleanup 后计算 elapsed。

VERDICT: CHANGES REQUIRED
```
