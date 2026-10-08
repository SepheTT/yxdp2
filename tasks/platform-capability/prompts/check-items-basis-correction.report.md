# 逐项依据缺口与引用拒绝一次纠正

READY

通用一次纠正扩展已完成，全部要求的脚本退出 0。未提交。

## 冻结目标与因果链

工作区 `yxdp2-wt-basisfix`；分支 `fix/check-items-basis-correction`；起始 HEAD / origin/main 均为 `3ea89ef5053669f9e95fe873c146c4652222e847`。起始仅有用户未跟踪目录 `.codex-out/`，保持不动。

已读 AGENTS.md Decision and Execution Standard、优先开发与架构文档。平台原则文件在当前工作区不存在，读取主仓 `tasks/platform-capability/platform-principles-2026-10-07.md` 原文：平台提供通用工具与底线，不替业务预判。当前任务修改通用运行时提交机制，不创建、修改或接线具体 skill。

只读核对指定 `yxdp2-wt-ppigeneral/tasks/ppi-review/ppi-general-path.report.md` 第 8/9 轮：第 8 轮有资料原文缺失强制降级；第 9 轮仍有该缺口及引用拼接、非连续原文、错误项号/顺序引发 `quote_not_actually_sent`。这些是纠正机制的触发证据，不证明重交必能取得依据，也不授权改动专业判断。

代码因果链：`_append_items → resolve_item_basis / literal_gaps / object_basis_present → qualify_item` 已拒绝不合格依据并保存需人工；但 #795 的 pending 集合只由 `conclusion_reason_inconsistent` 建立，因此依据失败项即使完整重交也被当作冲突。结束分支已有 pending → 既有仅提交收尾接线，无需新工具或更高预算。

完成条件：所有 `check_items/v1` 表格与病历域共享一次纠正；首次失败保留需人工，回执明确缺口与动作；同项只能完整重交一次且重新执行全部依据检查；仍失败/不纠正保持未核对状态；其他已保存项不可改写；回执和 trace 按 gap 可计数；要求的离线与前端检查通过。

## gap 范围与取舍

逐一核对 `qualify_item` 的直接及现有调用方传入 gap：

| gap | 本次处理 | 原因 |
|---|---|---|
| `reference_original_basis_missing` | 新增一次纠正 | 要求的资料原文未齐，可补读后重交 |
| `object_original_basis_missing` | 新增一次纠正 | 要求的本对象原文未齐，可补读后重交 |
| `citation_rejected` | 新增一次纠正 | 引用未通过现有核验；回执逐条保留拒绝代码、claim、role、index 并说明原因 |
| `object_original_not_for_object` | 新增一次纠正 | 虽有对象原文引用，但没有定位到本对象；须换成本对象原文 |
| `literal_claim_unverified` | 新增一次纠正 | 原提交的数值、时间、日期或药名字面未核实；回执给出原有 `unverified_mentions`，原字面核验器不变 |
| `conclusion_reason_inconsistent` | 沿用 #795 | 与依据纠正共用同项一次机会，不能先改标签再额外改依据 |
| `reason_missing` | 不单独提供 | 字段完整性问题；若同时缺标签可按原标签纠正机会处理 |
| `recommendation_missing` | 不单独提供 | 建议字段问题，非引用/依据核验失败 |
| `manual_required` | 不单独提供 | 模型主动需人工，不自动推动实质判断 |
| `not_checked` | 不单独提供 | 尚未检查，不是已提交判断的引用失败 |
| `result_conflict` | 不提供 | 保持已保存项冲突保护，不借纠正改写已封存项 |
| `invalid_item_submission` | 不提供 | 不合格行沿用现有 rejected_rows/格式纠正，不扩展已保存项资格 |
| `budget_exhausted` | 不提供 | 宿主结束时补齐未检查项，不开新预算 |
| `cancelled` | 不提供 | 不因纠正恢复取消运行 |
| `object_original_not_delivered` | 不提供 | 宿主结束时补齐的未检查项，无模型原提交供重交 |
| `result_not_submitted` | 不提供 | 宿主补缺，不把没有提交解释为依据提交失败 |
| `input_gap` | 不提供 | 冻结输入存在结构缺口，不能靠重交模型判断修复 |

`parent_basis_role_missing` 是父流程投影层额外要求，不是本次 `qualify_item` 的提交 gap，不新增组合层纠正。来源运行、身份、权限等 `ItemIdentityError` 继续立即终止，未转为可纠正 gap。引用核验器现有局部拒绝仍归入 `citation_rejected`，保留其原始具体代码，不更改拒绝规则。

## 实现与统计合同

`CORRECTABLE_ITEM_GAPS` 只控制重交资格。`qualify_item`、角色选择、原文连续片段/实际交付核验、权限及对象定位算法均未修改。

首次保存为需人工后，`correction_rows` 包含对象/检查项 ID、`gap_codes`、逐 gap 中文原因与拒绝引用细节、原理由、期望标签、修正动作。`quote_not_actually_sent` 明确说明“引用不是本次实际交付原文中的连续片段；不可拼接或改变项号顺序”。模型可以补读并引用对应原文后完整重交，或改判需人工说明缺口；进入仅提交收尾后禁止补读，只能引用此前实际交付原文。

纠正从 `resolve_item_basis` 开始走完整原路径，包含宿主来源再授权、病历原有字面核验、对象定位、角色检查与标签检查。仅该项消费一次机会；新增 gap 不再产生第二次资格。完整重交保留 `submission_correction.previous_submission`、`attempts=1`、原提供 gap 与已消失 gap；含标签纠正时兼容保留 `reason_correction`。完全相同的幂等重放不消耗次数；不重交直接结束仍保留首次需人工。

普通结束分支沿用 #795 接线，停止原因改为通用 `item_submission_correction`；仅提交收尾仍最多两轮。没有改动输入、输出、累计输入、尝试次数或时间预算上限，没有增加工具。

回执及封存 `completion.correction_counts[gap]` 包含：

- `offered`：首次保存时该对象×检查项出现此可纠正 gap 的次数；重复回执/重放不重复计数。
- `attempts`：该项实际接受一次不同的完整重交的次数；格式拒绝和幂等重放不计尝试。
- `successes`：重交通过原核验后该 gap 消失的次数。只表示该 gap 被清除，不表示其他 gap 消失、专业正确或最终已核对；主动改判需人工也可能清除原依据要求，仍保持需人工。

trace `check_item_correction` 逐对象/检查项/gap 记录 `event=offered/attempted`，尝试事件含 `success`、重交结论和剩余 gap，可重建上述三个计数。封存之后来源撤权仍按原再授权逻辑降级；统计描述重交当时的核验结果。

## 验证

全部使用合成输入、模拟模型与独立 `_test` 数据库；未执行真实 PPI 或其他业务复跑。初始失败验证确认依据缺口没有纠正回执、重交按冲突处理；最终针对性回归覆盖两域缺对象/资料原文、拒绝引用→完整重交成功、再失败、幂等重放、不纠正、禁止第二次、禁止改写其他项、标签与依据共用次数、主动需人工、对象错位、病历字面 gap、具体拒绝原因与身份失败。

表格 PG 完整运行覆盖正常结束转仅提交收尾及预算收尾；病历 PG 完整运行覆盖原结束分支。均调用实际宿主工具/封存路径，模型调用被模拟；验证回执统计、trace 事件、原提交保留与保存后读取。两域预算单测验证仍只有 `append_table_rows`、仍两轮、预算上限不变。

新增单测已登记 `offline_manifest.json` 默认组“逐项依据缺口与引用拒绝一次纠正”。

| 检查 | 实际结果 |
|---|---|
| 新增 8 项单测及两个域、标签回归 | 83 项，0 失败、0 错误、0 跳过 |
| 平台离线验收 | 1451 项，0 失败、0 错误、0 跳过，退出 0 |
| `scripts/test-all.sh` 后端 | 13787 项，0 失败、0 错误、114 条件跳过，退出 0 |
| 同脚本 HMAC 代理 | 3 passed，退出 0 |
| 前端 `test:table-review`、`test:patient-records`、`test:execution-view` | 全部退出 0 |
| 前端 `tsc --noEmit --incremental false` | 退出 0 |
| `git diff --check` | 通过 |

全量后端的 114 项跳过按日志逐条计数：既有停用路径、显式 opt-in 集成开关、私有/历史真实输入包不在仓库、沙箱 OS 进程元数据不可用、可选 Node 投影编译等。跳过不计作通过；本次新增与平台离线验收均零跳过。没有为消除这些既有跳过启用真实模型、运行服务或拓展任务。

针对性日志 `/tmp/basisfix-target-final.log`；初始失败日志 `/tmp/basisfix-initial.log`。平台/全量日志 `/tmp/basisfix-acceptance.log`、`/tmp/basisfix-all.log`；数据库隔离审计 `/tmp/basisfix-{acceptance,all}-isolation/database-connections.log`。

复现：显式设置 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<本次独立库名>_test`，设置 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`；分别执行 `scripts/acceptance/run_platform_acceptance.sh` 与 `scripts/test-all.sh`。前端使用工作区源码与主仓依赖，不启动服务。

## 清理与范围

清理完成：仅删除本次创建的 `basisfix_focused_20261009_test`、`basisfix_acceptance_20261009_test`、`basisfix_all_20261009_test`，通过 `pg_database` 核对三库剩余 0。平台验收/全量数据库连接隔离日志分别只出现对应独立库名。逐条核对目标后删除 `backend/.venv`、`agent-runtime/node_modules`、`frontend/node_modules` 临时软链，未删除主仓依赖。

Now：通用逐项提交纠正、统计与必要回归。Later：在另行授权的真实业务运行中评估人工比例/模型执行改善。Not needed：业务专用判断、关键词猜测、新工具、新服务、新运行时、模型或预算政策更改。

未写业务库 `pharmacy_review`；未重启服务、调用真实模型、SSH、commit 或 push；未选择/配置/调用禁用模型或 provider。用户 `.codex-out/` 保持不动。
