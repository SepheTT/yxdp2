```text
Scope Verdict: Round3 只复核两项容量门禁。真实 pending 计数已关闭；完整 profile cleanup/residue 门禁仍开放。

OPEN P0/P1：1（P1）

- agent-runtime/src/test/postgres-test-utils.ts:20 创建 agent_runtime_test_* schema，并仅在 Node finally 中删除。
- scripts/pi_agent_runtime_phase6_validation.py:181 的 residue 查询只覆盖 agent_phase6_capacity_%。
- 触发条件：第二项 Node test 或其 cleanup 达到 120 秒 deadline。
- 因果链：runner 杀死 Node/Docker 命令后，Node finally 不再可靠；runner 只清理 Python gateway，且漏查 agent_runtime_test_*，所以可能错误报告 schema_residue_count=0、cleanup_verified=true，甚至遗留容器或 schema。
- 最小修复：runner 生成并持有所有 exact Node schema 名，通过环境传给测试；timeout 后显式终止并等待 Node/container，再按 exact 名清理和查询。Docker 使用可追踪的 name/cid。
- 精确验证：增加“第二项测试创建 schema 后跨越 deadline”的负向 fixture；要求非零退出、无残留进程/container/schema，并确保 cleanup_verified 仅在实际清理完成后为 true。

Finding 状态：

1. 真实 session/nonterminal operation/pending.entry/writer lease/Python pending job/active host 计数：CLOSED。
2. 单一 120 秒 deadline、精确 TAP、强制 cleanup 与完整 schema residue：OPEN。deadline、TAP 2/2 和完整 elapsed 已修复；timeout cleanup 覆盖仍未完成。

已静态检查当前源码、编译产物和 artifact，并执行只读 PostgreSQL 查询；当前两类 schema residue 均为零。未重跑会写数据库或改变进程的容量测试；未执行的 live/provider、route 激活及 production-compose 属于 Later，不构成本轮 blocker。

VERDICT: CHANGES REQUIRED
```
