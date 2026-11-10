# 测试提速收尾验收（2026-11-11）

结论：最终四组并行与串行全量都 **PASS**；各有 **16,168 通过、154 跳过、0 新失败**，4 项既有隔离另跑；逐项比较 **差异 0**。后端 35 分 30 秒 → 10 分 25 秒，**3.41 倍**；两次都完整执行前端、tsc、dist 共 205 条门禁，并行整次 14 分 09 秒、串行整次 39 分 23 秒。

本轮按用户指定的“最终串并行均 PASS 且逐项差异 0”判定测试收尾。没有提交；保留 `chore/test-speedup` 的任务改动，交 Claude 审查和提交。未调用模型、写业务库、改生产后端、重启服务或操作两机。测试数据库连接审计均仅指向各 worker 自建的 `*_test` 库。

执行源码固定为 `9119c40868ff6963b62abb2b21f2036a2e5beadd` + 本任务最终补丁，验收副本 `/tmp/yxdp2-test-speedup/final-main-9119`。本工作区 HEAD 仍为 `0c4faa24b`，未切分支。最终两次全量前后校验源码指纹，补丁为 `/Users/ryan/.yxdp2/logs/test-speedup-20261110/closure-20261111/source-closure.patch`；交付的 26 个代码文件及隔离清单与执行副本完全一致，见 `evidence/code-sha256.json`。旧并行 `final-9119-fixed/parallel-final` 后端失败且前端中断，整份作废；旧串行不替代本轮完整串行。

## 并行独有失败：已定位到污染源

`unit.test_general_workflow_v2_runtime.TestTwelveNodeHappyPath.test_every_node_type_executes` 的原始结果是 `['摘要：','摘要：']`，预期正文丢失。

因果链：第 2 组先执行 `test_deep_retrieval_reviewer_reserve.ReviewerReserveShapeTests.test_all_eight_frozen_full_results_and_every_shape_equal` → 共享辅助函数 `test_deep_retrieval_query_step.replay_query()` 在 `ExitStack` 中替换 `app.core.database.fetch_one`，固定返回 `{"stats_json":{"chunk_count":20}}` → `read_bound_projection_availability()` 在这个 patch 内首次导入 `document_table_page_safety_service` → 新模块的 `from ... import fetch_one` 永久绑定到当时的 mock，provider patch 退出不能收回别的模块已保存的引用 → 后续文件安全检查拿到缺少 canonical 身份的假行，返回 `indeterminate, content=''` → 执行器按安全契约返回空窗口，摘要正文为空。

两处测试侧修复：

- `backend/tests/unit/test_deep_retrieval_query_step.py`：共享辅助函数在进入 provider patch 前加载真实安全模块依赖，避免懒加载绑定越过 mock 生命周期；原 `ExitStack` 正常还原 provider。没有固定测试顺序或改生产导入逻辑。
- `backend/tests/support/workflow_v2_graphs.py`：文件读取替身在同一 patch 上下文内，同时给执行器和安全模块的 `fetch_one/fetch_all` 按原 SQL 形状答复。真实安全判断仍执行，不直接伪造 `not_canonical` 或跳过校验。

定位证据：失败模块之前的 149 模块二分，前 75 模块 + 目标测试通过，后 74 模块 + 目标测试仅目标失败；模块/测试边界探针抓到安全模块首次载入后持有 mock。缩到污染源单项 + 目标单项仍稳定失败，并记录模块身份、fetch_one 身份及两份文件的 resolve 结果。**只修污染源、尚未补读取替身时，相关 10 项已全部通过**，证明没有靠增强替身掩盖污染源。原始日志与收据见 `/Users/ryan/.yxdp2/logs/test-speedup-20261110/closure-20261111`，汇总为 `evidence/parallel-pollution.json`。

首次第 2 组又发现一个独立的环境前提缺失：既有材料块目录测试断言 admin 可用，但本会话没有 `FEATURE_GENERAL_ENGINE`，生产默认 false；单跑也返回 `general_engine_disabled`。在该测试内用方法级 patch 显式开启其要求的引擎/工具开关，退出即还原；没有改全局默认、放宽断言或加隔离。相关 72 项通过。

随后第 2 组使用与原失败收据**逐字相同的 319 模块计划和顺序**完成：unittest 实际 3,817 项，worker 收据耗时 507.812 秒，0 失败、缺项 0、多项 0；原空摘要测试和材料块测试均通过。收据：`/Users/ryan/.yxdp2/logs/test-speedup-20261110/closure-20261111/group2/result.json`。首次第 2 组的环境失败诊断保留在 `group2-inherited-feature-failed`，不计通过。

## 最终全量及逐项比较

| 运行 | 集合 | 时间 | 前端 / tsc / dist | 结果 |
|---|---|---|---|---|
| 原始 0c4faa24b 串行基线 | 收集 16,235；实际 16,170 | 2259.440 秒 | 单独复现 | 10 failure records + 3 errors，12 ID |
| 最终并行，4 组 | 收集 16,326；实际 16,261 | 后端 625.287 秒；整次 849.035 秒 | 205 条全部通过，221.185 秒 | PASS；清理成功 |
| 最终串行，1 组 | 同一集合；实际 16,261 | 后端 2129.804 秒；整次 2363.054 秒 | 205 条全部通过，221.651 秒 | PASS；清理成功 |
| #1341 历史选测 | 1,037 模块，14,327 项 | 605.881 秒 | 0 条 | PASS |
| #1340 历史选测 | 1,039 模块，14,330 项 | 685.301 秒 | 29 条 | PASS |
| #1339 历史选测 | 1,037 模块，14,327 项 | 603.164 秒 | 0 条 | PASS |

最终执行顺序严格为：定位与修复 → 第 2 组原序通过 → 完整并行 → 完整串行 → `suite_runner.py compare` → 清理。本轮最终串行没有使用 `--backend-only`。两次前端都是 203 条 npm 叶命令 + tsc + dist，无中断或漏项。四组后端实际分配：316 模块 / 603.255 秒；319 模块 / 598.246 秒；325 模块 / 622.465 秒；323 模块 / 613.849 秒；隔离项第 5 进程另跑。

`compare` 比较 16,306 个唯一测试 ID、16,325 个记录 ID、16,345 次事件；状态、重复次数、类级/子例跳过原因全部一致，差异 0。有效项另有 9 个子例跳过。收集 multiset 与原 discover 一致：16,326 项、1,283 模块、20 个重复 ID，未删测试或增设跳过。

汇总：`evidence/results.json`；原始完整收据：`/Users/ryan/.yxdp2/logs/test-speedup-20261110/closure-20261111/parallel-full/summary.json`、`serial-full/summary.json`；逐项比较：`parallel-full/comparison.json`。数据库、Redis 和目录独立性由各 worker 的 isolation 审计核对。

三次历史选测复用已核实的 `final-9119-fixed/history-1341/1340/1339` 完成收据，均 PASS；这些收据早于本次三个测试夹具的收尾修改，不冒充本次重跑。对应真实 diff 为 #1341 `0c4faa24b^1..0c4faa24b`、#1340 `8fd4033b1^1..8fd4033b1`、#1339 `5c8cad7ce^1..5c8cad7ce`，直接改动测试全部入选；#1340 还实际执行 28 条相关前端叶命令 + tsc。选中约八成后端模块是共用 packet/authoring 调用链的保守传递结果，没有砍消费者。本次最终两次全量覆盖所有收尾改动。

## 既有隔离与基础设施边界

| 精确用例（共同前缀 unit.） | 最终串并行结果 | 已知原因 / 移出要求 |
|---|---|---|
| test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads | error | 夹具缺 parent_run_id；禁改生产范围，交结果 owner 修复 |
| test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results | passed | 旧原全量顺序 12 != 8；仍须原序与单跑均验证后移出 |
| test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary | failed | batch_report_service.py:85 未走完成投影边界；禁改生产范围 |
| test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local | passed | 旧原全量原因码受顺序影响；仍须原序与单跑均验证后移出 |

隔离成员未变，日期、负责条件和精确失败签名在 `scripts/dev/test_quarantine.json`。新增原因、附加子例失败、失踪 ID、异常退出和无收据均阻断。最终隔离签名比早期收据更严格；用最终清单重判 24 个已完成阶段的原始隔离事件，分类变化 0；新增违规写入的反例会被阻断（`evidence/quarantine-signatures.json`）。本次两个最终全量直接使用严格清单，无执行/交付配置差异。

本任务原有修复保留：清理开发 shell 的 opt-in/包路径/前端开关污染；说明书与材料块旧断言按当前契约修正并保留证据断言；detached 快照改只读 branch 查询并有真实 detached 回归；前端管理菜单补齐既有入口并桩掉队列读取；三个脚本修复包/直接 CLI 双入口导入；B1/J2 假响应适配 host-segment/v1 且保留调用次数、报告和持久化检查；文档测试读取实际 @AGENTS 导入。均未修改生产后端。

真实迁移锁复现证明：同库不同 schema 仍竞争数据库级 advisory lock，超时 defer 后表缺失；独立测试库可以同时持锁。运行器每组使用自建库、私有 Redis、临时 storage 和审计目录；不改生产锁或加建表重试。退出后最多等 30 秒会话归零，再 DROP 一次；超时阻断，不 FORCE、不踢连接。延迟释放/持续占用正反例、旧收据拒收、终端异常匹配、独立 dist 编译和跳过原因比较等基础设施验证收据保留。

## 清理清单

此前已删除的 17 个旧库，本轮逐个查询再次确认均不存在（原始证据 `evidence/stale-database-cleanup.json`，回收 1,127,631,223 字节）：

```text
yxdp2_suite_1111005258_9c510155_2_test
yxdp2_suite_1111011522_bb693e35_1_test
yxdp2_suite_1111020128_3cce94bb_1_test
yxdp2_suite_1111020128_3cce94bb_2_test
yxdp2_suite_1111021604_118e92ff_1_test
yxdp2_suite_1111021604_118e92ff_2_test
yxdp2_suite_1111035708_db3645a0_1_test
yxdp2_suite_1111035708_db3645a0_2_test
yxdp2_suite_1111035708_db3645a0_3_test
yxdp2_suite_1111035708_db3645a0_4_test
yxdp2_suite_1111035708_db3645a0_5_test
yxdp2_suite_bootstrap_final_20261111_test
yxdp2_suite_childentry_20261111_test
yxdp2_suite_guard_regressions_20261111_test
yxdp2_suite_guardfinal2_20261111_test
yxdp2_suite_latest_guardfinal_20261111_test
yxdp2_suite_latest_named_20261111_test
```

本轮另确认由上一会话诊断脚本创建、连接数为 0 后删除：

```text
yxdp2_suite_closure_diag_20261111_test
```

本轮运行器与诊断进程各自回收其自建库；最终 `yxdp2_suite_*_test` 遗留 **0**。全程未使用 FORCE 或终止数据库连接。

已删除 `/tmp/yxdp2-test-speedup/latest-main`、`/tmp/yxdp2-test-speedup/main-9119` 两份旧 clone，保留最终 `final-main-9119`。原始日志、补丁和验证收据均保留。清理详情：`evidence/closure-cleanup.json`。

## 命令、夜跑与交接

```sh
scripts/dev/test-affected.sh [基准分支]
scripts/dev/test-full.sh [--workers N]
```

日常默认 origin/main 的受影响测试 + 固定冒烟；共用 core/config/schemas、tests/support、清单、共享前端 API、无法解析或找不到覆盖时退回全量。依赖分析含普通/相对导入、字面量动态导入/patch、源码读取，以及 TS 别名/转导出和 Python→TS/DOM 包装边界；原因写入 selection.json。部署构建前必须对精确 main SHA 跑完整全量，dry-run/backend-only/旧提交/跳过不能代替；专项验收/E2E 保留。

safe_merge 默认选测，FULL=1/PERF=1 全量，失败不走旧 known-failures 豁免；四种路由验证保留。部署前入口为 `~/.yxdp2/ops/pre-deploy-tests.sh <精确main完整SHA>`。外置 ops/bin/plist 文件与备份须随仓库一起审查，见 `CLAUDE_REVIEW.md`。

夜跑文件已安装且与仓库相同；Aqua 每天 02:30，无 RunAtLoad。只读检查确认 LaunchAgent **仍未载入**（launchctl print 返回 113），本轮未尝试改变服务状态，未声称夜跑已执行。Claude 在沙箱外完成既有授权的加载：

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.yxdp2.test-nightly.plist
launchctl print gui/$(id -u)/com.yxdp2.test-nightly
```

加载证据：`evidence/local-installation.json`、`/Users/ryan/.yxdp2/logs/test-speedup-20261110/closure-20261111/nightly-load-state.txt`。正常合并最新 main 后，检查并应用 `latest-main-docs.patch` 的 R27 文字接线；不要恢复旧版长 CLAUDE.md。合入后删除 safe_merge 的旧分支兼容段；不重启、不部署。

Now：Claude 独立审查当前 diff 与本轮原始收据，完成上述本机加载/合并接线后由 Claude 提交。Later：结果 owner 根治并移出四项既有隔离，必要时更新模块耗时权重。Not needed：新服务、pytest-xdist、测试删除、改分组/固定顺序、模型或业务运行时改造、两机操作。

TEST_SPEEDUP_READY
