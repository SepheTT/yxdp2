# 表格逐对象采用子运行 evidence_floor

状态：READY。

## 目标与改动

分支 `fix/table-uses-child-floor`，基线 `69978bb6fc8eea091e7cd1861fc1e4697dbbb8b7`（包含 #718–#724）。目标：同一个子运行的 finding 依据核验只认其持久化 `trace_json.agent_trace.evidence_floor`，表格不再重新匹配引用。

- `backend/app/services/user_table_review.py`：读取子审计前仍验证 `parent_run_id / skill_id / skill_version_id`。存在 floor 时直接保存、逐 finding 映射，保留 `conclusion / reason / basis / require / gap_reasons / review_reasons / rejected_citations`，另存 `floor_verdict`。补充冻结对象的原文字段和行号仅用于展示，不能提升已拒 finding。
- 对象 verdict 沿用已核验的子汇总结论。子 floor 已认可的 `derived_from=item_judgements` 汇总可以是“不合理”，同时其部分子 finding 仍为“需人工”；不能把这些 finding 改回通过，也不能再用表格匹配器推翻已认可汇总。没有已认可汇总且 floor 需要人工时，对象仍需人工。缺结论、输入缺口、子运行失败仍关闭自动结论。
- 有 floor 的路径不调用 `child_basis`、不复验段落回执。保留子交付清单供检查/导出，清单不参与新路径的 finding 资格判断。floor 存在但格式损坏时拒绝结果，不能绕回旧逻辑。#724 的对象级引用提示仍作为 `child_notes` 保留，不参与 finding 判定。
- 历史子运行完全没有 floor 时继续原逻辑。只修正整文件回执与段落回执的类型区别；HMAC 核验未放宽。

本次没有修改 skill 内容、检索、模型策略或子 floor 算法。

## child_receipt_invalid 的实际原因

2026-10-07 从指定本机 `pharmacy_review` 只读读取运行 `640a31cb-2a43-497c-94cb-0bd8e35845ff`。每个连接先执行 `SET default_transaction_read_only=on`；导出脚本另使用 `REPEATABLE READ, READ ONLY` 事务。

库内确认表格 finding 的拒绝计数与用户证据完全一致：`child_receipt_invalid=25`、`child_quote_not_delivered=18`、`child_visible_citation_rejected=7`、`child_source_ref_unknown=2`。

25 次并非 25 个不同回执，也不是 #723 改变封签字段：

| 对象序号（item_index） | 句柄 | finding 中重复次数 |
| --- | --- | ---: |
| 6（5） | `src33-02c997d8f28f` | 1 |
| 18（17） | `src44-ad6414e52d97` | 16 |
| 40（39） | `src45-95d185e703fc` | 8 |

这 3 个句柄都是 `locator_kind=reference_file`，`excerpt / page_no / chunk_id / origin_run_id` 均为 null，带 `receipt_seal_version=hmac-sha256:v1`。对象 18 的同一句柄同时存在于 grounding 与 served，因此 capture 出现两次，之后重复挂到各 finding，累计 16 次。

旧 capture 要求所有引用都有本次 origin 和 excerpt，将合法的整文件定位形态误报为段落回执无效。修改后历史路径仍先验证该整文件句柄的 HMAC 和无段落定位字段，验证通过才跳过，绝不将整文件当交付原文。段落的封签、origin 和摘录检查继续保留；篡改标题/摘录仍被拒。

检查 #723 实现提交 `81bee2308` 的实际变更：修改 retrieval gateway 与 search tool 接线，没有改封签生产/校验实现。本次没有读取运行服务的 HMAC 秘钥，不能宣称独立复验了历史 HMAC；根因证据来自持久化类型/字段与重复计数，封签完整性由测试真实 mint/verify 与篡改反例验证。

## 正式运行离线回放

全 50 对象只读重算（没有执行新子运行）：

| 结果 | 原表格 | 改造后 |
| --- | ---: | ---: |
| 不合理 | 24 | 43 |
| 合理 | 0 | 1 |
| 需人工 | 24 | 4 |
| 执行失败 | 2 | 2 |

19 个对象“需人工 → 不合理”，对象 4（item_index=3）“需人工 → 合理”，4 个维持需人工，2 个原执行失败不重算、不伪造成功。

48 个成功子运行共有 327 条 floor finding，其中 40 条为需人工，全部保留。22 个子运行含部分需人工 finding；其已通过的派生汇总结论保持通过，故不能把 `needs_manual` 的运行数当作对象 verdict 的数量。对象 12 原答复总体写合理，但其 floor 已拒一条判断且没有已核验派生汇总，表格保持需人工。

这里统计完整 50 对象；没有把用户描述的“45 张明确问题”重新作临床标签。该结果证明继承持久化子审计，不证明医学正确率，也不与独立新跑的 50 张输出作等价比较。

合成虚构处方夹具：`backend/tests/support/table_child_floor_replay.json.gz`，含对象 1、3、4、6、18、40 的冻结原文、子审计与原表格结果。剔除了工具预览/聊天历史，保留回放所需数据。测试确认对象 4 恢复合理；每个子 floor 已拒的 finding 保留其 verdict、拒绝引用及需人工原因。另以子 floor 实际核验生成的伪造引用反例，确认补对象原文不能放行伪造引用。

## 重算命令

从仓库根，使用已有主 checkout Python 环境，代码来自本 worktree：

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_table_child_floor.py \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
  --run-id 640a31cb-2a43-497c-94cb-0bd8e35845ff \
  --export /tmp/tablefloor/replay.json.gz \
  --output /tmp/tablefloor/recomputed.json

# 以后无需连接数据库，可只读输入快照离线重算：
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_table_child_floor.py --snapshot /tmp/tablefloor/replay.json.gz

# 入仓库的 6 对象回归夹具：
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_table_child_floor.py \
  --snapshot backend/tests/support/table_child_floor_replay.json.gz
```

脚本显式禁用 .env 加载和真实模型；数据库只读、不读秘钥。离线快照是可信只读导出，不能作为未认证的任意输入来写运行结果。脚本校验父子身份及 skill/version；历史无 floor 的快照只沿用此前已捕获的回执清单，不冒充重新验过 HMAC。实际全量快照/重算输出位于上述 `/tmp/tablefloor/` 文件。

## 测试与执行纪律

- 第一轮定向 78 项：1 项失败，旧测试要求继续保留交付清单。已保留清单供审计展示，不将其重新接入 finding 资格匹配。
- 最终定向 102 项：全通过，6.534s，包含新的 9 项 floor 投影测试与既有 table-call-skill、table-basis、evidence-floor、user-table 回归。
- 最终仓库根全量：`Ran 12989 tests in 544.351s`，`OK (skipped=114)`，0 failures / 0 errors，exit 0。日志 `/tmp/tablefloor/final-full.log`。首轮全量也通过；保留 #724 对象提示后另用新库重跑，最终结论以这轮为准。
- 全 48 个成功对象的离线输出另逐条比较：327 条 finding 的原结论、理由、依据要求、人工原因、拒绝引用完全保留；40 条 floor 已拒 finding 均仍为需人工。
- `git diff --check`：通过；最终隔离日志仅有 `table_child_floor_final_20261007_test` 数据库，非本地连接尝试 0 行。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_child_floor_final_20261007_test \
TEST_ISOLATION_REPORT_DIR=/tmp/tablefloor/final-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablefloor/backend \
PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v \
  > /tmp/tablefloor/final-full.log 2>&1
```

新建独立 `*_test` 库；测试 bootstrap 禁读 .env、启用 mock、使用私有 Redis、拒绝外网与应用 Redis/Qdrant 端口。未调用真实模型、未重启服务、未 commit/push；既存未跟踪 `.codex-out/` 保留未修改。
