# P2 partial 发布 fix2

## 决策与改动

- `test_three_outcomes_and_all_partial_axes`：旧规则允许的完整作答及 `answer_support=partial`、`task_completeness=partial` 组合均断言 `verified`；分别与 fix1 保存的 HEAD builder 和完整 `publication_result` 对比，后者连顶层字段集合也相同。`support_assessment=partial` 才进入 `published_with_notice`；只有任务完成度字段不匹配、没有依据缺口时保持 `withheld`。
- `test_json_partial_revises_once_then_publishes_with_notice`：两个候选段落分别审核为 `supported`、`unknown`，检查 Host 绑定后的 `support_assessment=partial`；修订一次后再次得到 partial，最终标注发布。
- 实现原先以任意 partial 轴触发新分支，能把“字段不匹配但所有段落有依据”的旧拒绝结果放行。现仅在 `support_assessment=partial` 或有未通过核验的段落时考虑标注发布；先执行旧发布判定，故旧可发布结果仍为 `verified`，旧结构无新增字段。整体 `unsupported`、`conflict`、`unknown` 等否决仍为 `withheld`。

## 既有失败核对

| 测试 | fix1 修复前证据 | HEAD / 早期基线核对 |
|---|---|---|
| `test_chat_referenced_files.TestMaterializeSnapshotsBudget.test_storage_key_only_pdf_pending_uses_pdf_placeholder` | `fix1/before/test_chat_referenced_files.log` 已失败，期待 PDF 占位符，实际空字符串 | 早期 `backend-failing-before-M1.txt` 未列此测试；HEAD 中测试和 `chat.py:_materialize_snapshots` 与当前文件逐字相同。该分支安全状态不确定时取空的 `safe.content`，而不是 PDF 占位符，因此 HEAD 源码已包含失败条件。没有声称在 HEAD 上重跑。 |
| `test_chat_skill_tool.TestExecutorSignatureCompat.test_search_kb_accepts_context_none` | `fix1/before/test_chat_skill_tool.log` 已报 `AttributeError` | `backend-failing-before-M1.txt:163` 直接列为 ERROR；HEAD 测试 patch 的 `_get_readable_kb_doc_ids` 在 HEAD `chat_tools.py` 中不存在。 |
| `test_chat_skill_tool.TestExecutorSignatureCompat.test_search_kb_accepts_no_context` | `fix1/before/test_chat_skill_tool.log` 已报相同 `AttributeError` | `backend-failing-before-M1.txt:164` 直接列为 ERROR；同一 HEAD 属性缺失。 |

## 离线验证

沿用 fix1 的 47 个后端模块及 `offline_tests.py`，每个模块在单独的受限进程运行；另跑前端 `PartialPublication.test.tsx`。受限入口阻断网络连接、数据库连接、真实模型、读取 `.env` 和私有金标。未启停服务、切换分支、stash 或提交。

| 范围 | 总数 | 通过 | 失败 | 错误 | 跳过 |
|---|---:|---:|---:|---:|---:|
| 后端 47 模块 + offline_tests | 669 | 643 | 1 | 2 | 23 |

`test_partial_publication` 为 12/12，`test_partial_publication_fix1` 为 3/3，`offline_tests.py` 为 6/6。唯一断言失败和两项错误仍为上表三项；22 项数据库测试及 1 项缺少私有历史样本的测试跳过。前端 `PartialPublication.test.tsx` 通过。`git diff --check` 通过。

本目录 `*.log` 和 `*.json` 为逐模块原始输出及机器可读统计；`run_suite.py` 固定复用 fix1 模块清单并把结果写在此目录。
