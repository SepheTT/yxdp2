# check_items/v1 依据补全与身份隔离修复报告

日期：2026-10-08。
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-itemsbasis`。
分支：`fix/check-items-basis-identity`；HEAD：`571ae03ff54638e1000c892f5358670204b3ea06`，未提交。

## 结论与边界

两处运行时修复已完成；逐药独立调用[方案](../record-per-object-fanout-plan.md)已写，未实施。
历史 s4 的具体致命引用及对应对象缺原始参数，**无法唯一还原**；不以推断编号替代原证据。触发代码路径和精简投影缺失身份的根因已定位并合成复现。
平台验收647项全过；根目录全量13401项，零失败/错误；两测试库已删除。**代码交付READY；完整历史精确定位BLOCKED于证据未留存。**

本次目标：真实交付原文可被正确绑定；单条引用形状/定位/区间错误只影响该项，真正跨病历/版本、权限与内容失效仍终止；保持冻结分母、读交门、提交收尾、唯一证据底线和封存出口。
完成条件：正负合成回归；新增测试登记到平台清单；平台验收全过且零跳过；根目录全量零失败/错误；两测试库删除。原失败行精确参数恢复单列为历史证据缺口。

## s1：依据为空的真实因果链

skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；测试版本：`12386343-7409-4987-8f2a-68ae6bec43d2`。
run：`909247ba-74fa-4f5e-a8c1-4923c26a68c4`。

- `general_runs.output_object_json`：21对象×4项=84；模型提交16、宿主补缺68、核实0；stop_reason=input_cap。16项basis均空，原结论为not_applicable，被宿主降为manual_required。
- `llm_call_audit`：5次调用，总输入174854、输出3247 tokens。这是历史账面统计，本次没有调用模型。
- `agent_trace_json.document_delivery_snapshot`：36个物理窗口；第10页 `10:blocks:0..23`，第28页 `28:blocks:0..11`。第28页窗口只有抬头、表头，未到药品医嘱；第10页是手术记录。
- 对照 `patient_record_returned_sources` 同运行36条receipt和 actual-send范围，16项reason中的药品完整引文均不在实际发送窗口。示例“肠胃散 2 g 外用 qd”及“5%葡萄糖注射液 50 ml ┓ iv drip qd”虽在reason，却不能证明原文已交付。
- 用**当前新匹配器**对持久化窗口作纯匹配重放：16项可恢复依据数=0。此重放验证匹配行为，不运行模型、不重新评价临床结论、不修改历史输出。

因此必须纠正前提：“reason有原文字样”不等于“该原文实际交付”。这16项不能通过宿主伪补依据升级。本次补全机制关闭的是“已读原文仅写在reason而未附basis”的合同缺口；原文未读导致的实际完整性问题留在逐药方案，未改读策略或预算。

## s4：身份错误根因与历史证据限制

run：`69c6916f-45d4-4d82-9535-cc9e8ba11acc`；status=failed，error_stage=source_identity，error_text=check_items_record_identity_invalid。
依据：业务库 `general_runs.agent_trace_json`、`check_items_audit` 与主工作树 `storage/dev-processes/backend.err.log`（02:34:23，原日志行332起）。

真实堆栈：`run_tool_runtime_agent → BoundDocumentInput.dispatch → append_table_rows → TableRowAccumulator._append_items → resolve_item_basis → authorize_source`。
**是在提交逐项依据时触发，不是 read_original 本身拒绝读取。**

旧 `patient_record_slim_tools.py:PUBLIC_SOURCE_FIELDS` 不含 encounter_id/version_id/parse_run_id；其 `read_original` 先注册带完整身份的域receipt，再用这个清单精简模型/交付投影。
`DocumentDelivery.prepared` 用该精简source建立宿主窗口，没有恢复三个字段。旧 `authorize_source` 将 `source.get(k) != context.get(k)` 一律视为跨病历；于是缺字段的 None 与冻结真实ID比较，产生致命错误。
`read_skill_kb_section` 的 `BoundRecordReader` 直接使用完整域receipt，所以同一次运行可以先提交成功再因另一路读取的引用失败。

可定位的原始引用/对象：

| 引用/对象 | 历史事实 |
|---|---|
| `c0355de7-0986-4ae3-8959-94ac8ee456a8`；第59页 `59:tables:0` | read_section实际交付0..469；在第一个已保存项中具有完整身份，因此不是致命缺字段引用 |
| 对象 `46cf700fe050fbfab748b108` / selection | 已保存的溶媒排除项，依据为上述read_section引用；因字面声明缺口仍需人工 |
| 对象 `ef78f77db8b7554a0ac4807c` / selection | 第二个已保存项；其同引用原文claim因 quote_not_actually_sent 被局部拒绝，整份在此并未终止 |
| 接着触发身份错误的引用与对象 | 未保存模型append参数或失败行；audit只有上述2项、rejected_rows=[]、source_identity_failure仅code；不能唯一命名 |

actual-send留存了两批共24个read_original窗口编号，但没有其source身份/正文的完整snapshot，也没有失败行与它们的绑定。代表编号包括 `e3de1c00-b89a-4dea-9bd4-bf997f73a341`、`eb1a9a35-d2d6-48ad-92f6-5709910c8059`；这些是**候选已读回执，不是已证实的致命引用**。
业务库目前该s4运行的 returned_sources 行数=0，无法从域receipt表恢复丢失行；这与事务回滚一致，但本次没有将“回滚”作为已独立证明的事实。

根因结论：旧投影必然缺身份字段，沿原堆栈可直接触发旧比较；正反合成与真实PG/mock入口验证了修复。**历史“到底是哪一个source_ref/object_id”仍BLOCKED于未留存参数**；本次不重跑真实模型来猜出旧参数。

## 改动及为何需要

| 文件/owner | 改动 | 对应验收指标 |
|---|---|---|
| `check_items_contract.py:item_prompt` + `table_rows_tool.py:builder` | 提交提示/schema描述明确要求每项对象原文source_ref+quote；范围排除只需对象原文，临床已评项还须规范 | 减少只写reason、不附依据的提交 |
| `check_items_contract.py:reason_object_claims` + `_append_items` | 缺对象basis时匹配reason中的完整引文；仅同对象冻结页/单元、真实发送区间、包含冻结药名；复用item_quote_supported及共享原文matcher，随后走同一域授权 | 合法已读引用可补全；未读与伪造不补 |
| 同上 | 同名同定位有歧义不推断；显式引文不截成短片段、不模糊修复剂量；无引号只匹配reason中完整实际发送原文；不补规范角色 | 防止借另一药的原文、伪造剂量或范围依据 |
| 同上 | 补出的basis标记derived_from=reason_delivered_quote；原显式坏引用保留citation_rejected，不被补全洗掉 | 可审计且不隐藏错误 |
| `patient_record_slim_tools.py:read_original` | 域精简投影保留三身份字段，分页预算估算中的占位source同步包含这些字段 | 原始读取路径不再因删字段伪报跨病历 |
| `check_items_contract.py:authorize_source` | 明确的真实ID错配仍致命；缺字段/已知单条receipt定位形状错误返回局部拒绝；未知owner错误仍fail closed | 单条局部缺口不终止其他项；真身份/权限失效停止 |
| `sent_ranges`、`authorize_saved_sources` | 坏发送区间不授予依据；最终重验出现局部来源问题仅降受影响已保存项，不重跑matcher；真实权限失效仍终止 | 最终封存不会把局部错误放大为整份失败 |
| `ItemIdentityError`、运行时错误封装 | 身份错配诊断追加source_ref、object_id、check_id、row_index、mismatched_fields；不记录原文或身份值 | 避免重现本次历史致命行不可定位的审计缺口 |

没有放宽跨运行来源、ACL、版本/内容重验、宿主快照hash或原文窗口hash校验。没有为missing原文造事实，也没有把已交代等同于已核对。

## 验证登记

修复前先运行新增核心10项：2失败、4错误，分别证明reason缺补全、schema缺明确说明、局部receipt错误整份抛出、精简身份缺失；负例已经保持拒绝。日志：`/tmp/itemsbasis-before.log`。
新增最终15项核心合成回归 + 6项PG/mock入口回归，共21项；清单登记在 `scripts/acceptance/offline_manifest.json`。
覆盖：范围代码依据补全、临床缺规范不升级、伪剂量/伪原文、仅返回未发送、区间缺口、其他对象/资料角色、同名歧义、显式坏引用不洗白、局部最终重验、三种真实入口的read_original与reason补全、真实身份/权限终止及审计字段。

平台离线验收（已执行）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/itemsbasis_acc_test \
TEST_ISOLATION_REPORT_DIR=/tmp/itemsbasis-acc-isolation \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

结果：**647项，失败0、错误0、跳过0，86.545秒，退出码0**。
日志：`/tmp/itemsbasis-acceptance.log`。

根目录全量（已执行）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/itemsbasis_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/itemsbasis-full-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-itemsbasis/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

结果：**13401项，失败0、错误0、跳过114，627.282秒，退出码0**；非跳过项13287。全量日志：`/tmp/itemsbasis-full.log`。
114项跳过按仓库各测试的环境/可选条件报告，没有将跳过计为实测通过。平台验收无跳过。

隔离日志最终仅记录各自测试库：平台2488次连接均为itemsbasis_acc_test，全量连接均为itemsbasis_full_test；两个nonlocal-attempts.log均为空。
清理：确认两库没有活动连接后，通过postgres维护库分别执行 `DROP DATABASE itemsbasis_acc_test`、`DROP DATABASE itemsbasis_full_test`；随后pg_database查询两名称结果为空。未终止业务连接或清理其他数据库。
`git diff --check`通过，HEAD保持原基线；未暂存、提交或推送。

## 操作边界与未决项

所有业务库连接均先执行 `SET default_transaction_read_only=on`，只读查询运行、回执、skill及绑定库存。离线测试由test_env屏蔽业务库、外部网络、业务Redis/Qdrant和环境文件，分别使用明确*_test库与独立Redis。
未调用真实模型，未重启服务，未写业务库，未读取/打印环境文件，未选用或配置禁用模型，未commit/push。原有 `.codex-out/` 保留。

Now：交付本次代码、回归、报告和逐药方案。Later：按方案另行确认逐药接线与小规模真实验收。Not needed：本次不改读取策略、预算、全局模型策略、UI或新服务。
未决：s4历史致命行精确参数缺失；s1仍有真实原文未读与68项未提交。本次代码不会承诺历史报告自动升级、84项已准确完成或逐药能力已实施。
