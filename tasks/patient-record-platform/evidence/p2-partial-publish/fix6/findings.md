# fix6：更新两个 HEAD 混合段落测试

## 断言变更

- `test_ref_only_keeps_all_text_and_rechecks_untouched_segment`：仍断言只改第二段引用时，两段文字、第一段内容与新候选绑定保持不变；新审核对未修改的第一段给出 `unsupported`、第二段给出 `supported`。依 2026-09-28 用户决定 B，结束状态改为 `published` / `published_with_notice`，两段原文保留，第一段就近显示「未经核实」标注。
- `test_second_semantic_rejection_does_not_get_binding_correction`：仍断言首次语义拒绝后只有一次修订，第二次审核不会得到新的 `revise` 或 `revision_guidance`。混合段落改为带就近标注发布；对整体 `unsupported` / `conflict` 的同类输入仍不发布，也没有额外纠正轮次。
- 其余 HEAD 测试文件未改。两处修改均有指定日期和决定的注释。

## 离线验证

`all-modules.txt` 与 fix5 逐字相同，含 114 个模块；另运行 `offline_tests.py`。全部用 fix3 离线守卫：阻断 socket、子进程、数据库连接及私有输入读取；模型设为 mock。逐模块日志在 `logs/`，结果在 `results/`、`results.json`，汇总在 `summary.json`。`offline_tests.py` 为 6/6。

| 版本 | run | passed | skipped | failures | errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| fix5 | 1406 | 1323 | 62 | 3 | 35 |
| fix6 | 1406 | 1325 | 62 | 1 | 35 |

逐用例比较：fix5 的两个混合段落失败消失；35 个 error、62 个 skip 的身份完全相同，没有新增失败。剩余唯一失败是 fix4 已有的 `test_agent_runtime_phase6_host_policy.test_host_api_rejects_non_object_state_and_invalid_finalizer_contract`（离线守卫阻断数据库连接后，实际状态码 503，旧断言预期 422）。两目标模块分别 7/7、18/18 通过；`git diff --check` 通过。

没有调用真实模型、连接数据库、启停服务、读取 `.env` 或金标目录；没有 commit 或切换分支。这里证明的是离线契约，不包含真实模型或数据库运行结论。
