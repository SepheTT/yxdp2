请对测试提速四项及本次收尾做一次独立、按已批准范围的审查。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-testinfra`，分支 `chore/test-speedup`，HEAD 仍为 `0c4faa24b`，任务改动未提交。Codex 不提交，由你审查后提交/合并。用户已批准四项及安装夜跑，不要再索取同一授权。禁止调用真实模型、修改业务库、改生产后端、重启服务或操作两机；不要执行旧提示中的 post_merge_restart.sh。

先读实际 git status/diff 和 REPORT，再自己核对代码及原始收据，不把 Codex 总结当证据。最终验收副本是 `/tmp/yxdp2-test-speedup/final-main-9119`：main `9119c40868ff6963b62abb2b21f2036a2e5beadd` + 本任务最终补丁；源补丁和指纹在 `~/.yxdp2/logs/test-speedup-20261110/closure-20261111/source-closure.patch` / `source-closure.json`。

本轮最终收据只认：

- `closure-20261111/group2/result.json`：原失败第 2 组原 319 模块计划与原顺序，完整通过。
- `closure-20261111/parallel-full/summary.json`、`serial-full/summary.json`：两次均须 successful=true、backend_only=false、前端/tsc/dist 205 条全过、cleanup_errors 为空。
- `closure-20261111/parallel-full/comparison.json`：ID、状态、重复次数、类级/子例跳过原因的逐项差异必须为 0。
- `tasks/test-speedup/evidence/results.json`、`parallel-pollution.json`、`code-sha256.json`、`closure-cleanup.json`：最终汇总、定位、执行/交付一致性及清理证据。以 REPORT 的最终状态为准，进行中不得先放行。

此前 `final-9119-fixed/parallel-final` 后端失败且前端中断，整次作废；旧 serial-final 是 backend-only，不能冒充本轮完整串行。三次历史选测 `final-9119-fixed/history-1341/1340/1339` 均为完成的 PASS 收据，本次复用；它们早于本轮三个测试夹具的收尾修改，不冒充重新执行。66b 等中间结果只作诊断或历史权重来源。

本轮必须核对的根因与最小修复：

1. `test_deep_retrieval_reviewer_reserve` 首次调用共享 `test_deep_retrieval_query_step.replay_query()`，全局数据库 fetch_one 被 patch；`read_bound_projection_availability()` 在此期间首次导入安全模块，安全模块将 mock 永久存为自身 fetch_one。provider patch 退出不还原其他模块持有的引用。后续 workflow 文件检查返回 indeterminate/content=''，故 batch 两份摘要正文为空。二分、最小两项失败、模块/函数身份及 resolve 结果都在原日志。
2. 测试辅助函数在 scoped provider patch 前加载真实安全模块依赖，避免捕获 mock。核对“只修污染源、文件读取替身仍为原样”的相关 10 项已通过；这是证明污染源修复的独立证据，不能只看最终大替身变绿。
3. `workflow_v2_graphs.document_reader` 同时替换执行器与安全模块自己的 fetch_one/fetch_all，按相同 SQL 形状答复，且真实安全判断继续运行。没有直接伪造状态、改分组、固定顺序、隔离或跳过。
4. 材料块目录用例还依赖外部 FEATURE_GENERAL_ENGINE=true；本会话默认 false，单跑也得到 general_engine_disabled。该测试改用方法级 settings patch 显式开启其要求的引擎/工具开关，退出还原，保留原断言；生产默认未改。相关 72 项与原序第 2 组证据均保留。

其余审查边界：

- 四项既有隔离成员不变、另库另进程执行；新增原因、附加子例失败、失踪 ID、异常退出、无收据必须阻断。不要使用外置旧 known-failures 豁免。两项单跑通过不代表旧原全量顺序依赖已修；按既有 owner/条件后续移出。
- 最终全量直接使用严格隔离签名，交付/执行清单相同。`verify_quarantine_signatures.py` 用最终清单重判已完成的早期收据，判定变化 0；新增违规写入反例须阻断。原始收据未改写。
- 选测覆盖传递导入、源码读取、跨语言与固定冒烟；共用核心/配置/清单/不可分析输入退回全量。核对 #1341/#1340/#1339 的真实 diff、原因链与实际时间；这不是历史部署或模型调用。
- 分组按固定历史模块耗时，组内 discover 顺序不变。每组独立库、私有 Redis 和目录。真实锁复现指向同库跨 schema 的数据库级迁移锁。清理先等本次库连接归零，再 DROP 一次；不 FORCE、不踢连接。
- 清理旧库先证明归属且无连接。此前 17 库删除收据与本轮逐个确认不存在的证据分开；旧 clone 只删 latest-main/main-9119，保留 final-main-9119 和所有原始日志。
- 日常 safe_merge 默认选测，FULL=1/PERF=1 全量；部署构建前必须精确 main SHA 的完整全量。dry-run/backend-only/旧提交/跳过不能放行，原专项验收/E2E 保留。

必须额外审查 Git diff 之外的本机文件（均有备份，补丁见 ops-safe-merge.patch）：

- `~/.yxdp2/ops/safe_merge.sh`、`README.md`、`test-gate-deployment.md`、`pre-deploy-tests.sh`
- `~/.yxdp2/bin/test_nightly.py`、`test-nightly.sh`
- `~/Library/LaunchAgents/com.yxdp2.test-nightly.plist`

夜跑文件已安装且与源文件一致；只读检查仍未载入（launchctl print 返回 113），没有把安装、dry-run 或 skipped 当成夜跑已通过。本轮仅做只读状态核对，未重试加载；请在你的非沙箱本机终端完成既有授权的加载：

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.yxdp2.test-nightly.plist
launchctl print gui/$(id -u)/com.yxdp2.test-nightly
```

确认 02:30、无 RunAtLoad，并补加载证据。此运维交接与本轮串并行一致性收尾的 verdict 分开报告。

上游 #1344 已将 CLAUDE.md 改为 @AGENTS.md 导入，命令写在 AGENTS.md Commands；不要恢复旧长 CLAUDE.md。正常合最新 main 后，先 `git apply --check tasks/test-speedup/latest-main-docs.patch` 再应用 R27 文档文字补丁；有并发修改则重读处理。该补丁已经用于最终验收副本。

通过后只提交本任务文件。safe_merge 的旧分支兼容段仅保留到本功能合 main，之后移除并核对默认选测/FULL/PERF/失败阻断；不要重启或部署，不提前复制源码绕过 SHA 门禁。

不重开架构、不增加与当前四项目标无因果关系的要求。P0/P1 只保留直接阻断当前目标、安全、数据一致性或发布的问题，P2 另记。结尾明确 APPROVE / CHANGES REQUIRED，给 file:line、因果链、最小修复及 Now/Later/Not needed。
