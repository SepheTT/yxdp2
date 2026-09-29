你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`，工作区中未提交的改动请保留，不要启停服务。

# Claude 对 fix1 报告中两项规则冲突的决定

凡是**旧规则允许发布的结果**，一律保持原样发布：状态为 `verified`，不附加任何"未经核实"标注，也不强制修订。

这包括 `support_assessment=complete` 而 `answer_support=partial`、`task_completeness=partial` 的情况：这类回答的内容都已核实，只是覆盖不全，属于原有的"部分作答"语义，不能标为"未经核实"。

"部分内容未经核实"（`published_with_notice`）**只**用于旧规则会拒绝、且原因是依据不足的情况：`support_assessment=partial`，或存在未通过核验的段落但没有 conflict 或 unsupported 类的否决。其余拒绝条件保持不变。

# 要求

1. 按上述口径修改 `test_partial_publication` 中的两个测试：
   - `test_three_outcomes_and_all_partial_axes`：旧规则下可以发布的 partial 组合，断言结果为 `verified`，并且与 HEAD 的发布结构完全一致；只有 `support_assessment=partial` 等旧规则会拒绝的组合，断言为 `published_with_notice`。
   - `test_json_partial_revises_once_then_publishes_with_notice`：改用 `support_assessment=partial` 的审核结果来驱动"修订一次、再标注发布"这条路径。
   - 核对实现是否与这个口径一致；如不一致，修改实现。
2. 查明 fix1 报告中提到的"修复前已有的 3 项失败"具体是哪些测试，确认它们在 HEAD（即 `git stash` 之前的基线，或 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt`）中本来就失败。**不要为此执行 git stash**，改为对照基线文件，或对照 HEAD 源码进行分析。
3. 再跑一遍 fix1 要求的全部测试模块，报告测试统计。

# 纪律

不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。证据放到 `evidence/p2-partial-publish/fix2/`。

# 最终回复

用中文说明：两个测试的改法、实现是否需要调整、3 项既有失败的确认结果，以及测试统计。
