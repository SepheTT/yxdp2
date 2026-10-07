# 第三次逐段整理：结构缺口、边界与调用预算修复

状态：READY。真实运行证据已只读核查，修复、集中回归、指定平台验收及仓库根全量均通过；两个指定测试库已删除。未部署或重跑真实模型。

## 目标与完成条件

目标：结构缺口限制完整性声明，不拦模型或丢弃已提交行；逐行核验依据及归属，缺口部分明确需人工；修复已证实的补读/结束协议浪费，保持每段四次调用上限；核实全部段的执行及 continue 行为。

完成条件：合成回归通过并登记到平台验收；指定平台离线验收全过；仓库根全量零失败/错误；删除 `orgsec4_acc_test`、`orgsec4_full_test`。

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgsec4`。
- 分支：`fix/document-section-structure-gap`；起始 HEAD：`c7a7a20ed22166867f516a7265c014d8186e87d3`。
- 起始未跟踪 `.codex-out/` 保留。不 commit/push、不重启、不调用真实模型、不读取/打印 `.env`、不使用或配置禁用模型。
- 每次业务库连接第一条 SQL 为 `SET default_transaction_read_only=on`，提交设置后仅 SELECT；测试写入只到两个指定测试库。
- 只修现有文档分段运行路径，不创建/修改 Skill 资产、元数据、接线、模型路由或平台服务。

## 真实运行证据

包装：`ff230cde-08dd-48db-b0c8-e72673b68cff / 40f2a561-1a45-4119-993d-11728a856c96`。
preview：`3c44dbf2-5635-415b-b8b7-96e618791040`，2026-10-07 21:40:56 至 21:44:55 UTC。

父运行 `failed / document_sections_incomplete`。直接查询段账本、冻结原文窗口、子运行精简 trace、实际原文和 `llm_call_audit`，确认：50 段均 attempt=1，均有子运行；success 22 / failed 24 / pending 4；汇总46行。调用88次，prompt_tokens=294,241，completion_tokens=36,185。86次 finish_reason=tool_calls，2次未记录；没有审计支持输出截断的结论。

| 段 completion | 段数 | 行数 | 结论 |
|---|---:|---:|---|
| structure_gap | 15 | 0 | 模型已读并声明无条目，宿主把有缺口的声明标成 failed |
| no_entries_declared | 12 | 0 | 有完整检查范围及无条目声明 |
| complete | 10 | 12 | 原有完整段 |
| model_attempt_cap | 7 | 20 | 已执行四次调用，协议误用耗尽预算 |
| boundary_pending | 6 | 18 | 真实待补与宿主定位/参数错误混在一起 |

### 结构缺口不是模型前拒绝，也没有整段丢弃非空行

段31–45的冻结主范围合计646字，各段14–72字，全部来自第35页的推荐强度/证据等级定义表；全部有 `table_matrix_untrusted`。15段均真正调用模型：13段各1次，31/36各2次，共17次。所有段都保存了 `no_entries_reason` 和检查范围，append回执均接受零行声明。31/36先把 `source_ref` 错填进补读锚点，收到 `section_anchor_not_bound`，再提交空声明。

原文示例：31是“表格行：等级；是否有效；含义”，32是 Class I 治疗有效的定义，42–45是 Category A/B/C、No Evidence 的定义。模型声明这些范围没有具体药名或超说明书用药条目，与实际交付范围相符。**本次15段零行并非行被宿主删掉；修复不承诺凭空增加这些段的药物行数。** 旧收尾把 `structure_gap + 合格空声明` 判成 failed；缺口仅有段级原因，没有具体单元清单。

修复：照常交付可读原文并允许整理；合格声明遇到结构缺口为 `completion=partial`、账本 pending。保存 `section.gap_units`（单元、chunk、页码、原文窗口及原因），在汇总及Excel“逐段完成”中保留。未映射原始单元也列出身份，不伪造内容或页码。已提交行全部保留；只有依据涉及未确认结构单元的行需人工，不把同段其他可核验行一并降级。结构缺口仍禁止父运行声称完整成功。

### 边界：依据通过，却被第二套字面定位误判

段1的两行、段11的一行依据已经通过共享引用核验，但引用含合法省略号，旧收尾 `excerpt.find(quote)` 不能定位，错误标为 boundary_pending。只读取其冻结原文，新的定位函数获得各引用的唯一原始字符范围：段1两行分别为 `(0,17)/(104,253)/(347,497)`、`(0,145)/(257,369)`；段11为 `(0,25)/(287,335)`。该核查是定位验证，不是重跑模型或改历史账本。

修复：按照既有证据规则处理省略号、空白、全/半角标点、上下标及参考文献标记，并映射回原始字符位置。归属只接受唯一的精确规范化位置；剂量变化、模糊改写、重复文本及同一receipt对应不同交付窗口仍需人工。依据与finding随行一起按原文排序。

跨段条目继续归属起始原文所在主范围；原主范围与相邻范围的既有有界修复对象保持不变。只含相邻续段或归属不明确的行保留需人工；确实补读失败/预算耗尽仍保留 boundary_pending。能定位到主范围的其他行保留已核对状态。精确内容及来源范围相同的行继续使用既有去重规则，不按药名猜测合并。

### 四次调用花在哪里

以下段号均为零起始 `item_index`，每段4次调用：

| 段 | prompt_tokens | 第1 → 第2 → 第3 → 第4次 |
|---|---:|---|
| 0 | 38,060 | 保存10行 → 保存至20行 → 空批缺原因拒收 → 同样拒收 |
| 2 | 28,992 | 无效续读编号 → 无效续读编号 → 工具参数JSON不合法 → 补读成功 |
| 4 | 9,642 | 无绑定锚点 → 补读成功 → 无效续读编号 → 补读成功 |
| 7 | 9,926 | 无效续读编号 → 补读成功 → 无效续读编号 → 补读成功 |
| 10 | 9,719 | 无绑定锚点 → 补读成功 → 无效续读编号 → 补读成功 |
| 13 | 9,411 | 无效续读编号 → 补读成功 → 无效续读编号 → 补读成功 |
| 17 | 10,668 | 四次均无效续读编号 |

宿主预交付隐藏了 `source_chunk_id`，模型却需要该字段作为补读锚点；实际trace确认模型填了 `src1-...` 引用编号。主范围已经读完、continuation为空，模型仍反复自造编号。工具的无条目字段沿用整本续读说明，容易诱导空批错误。通用段提示中的旧“无参数读取主范围”也同步去除；最终分段prompt会重建，因此该遗留helper说明不能作为此次实际重复读取的独立因果证明。

段2第3次和段1第2次另有 `tool_call_arguments_invalid_json`，分别为94/95字符的 append 参数，均sse_done_seen=true、finish_reason未知。已有受限协议纠正仍保留，不宽松解析不合法JSON，也不据字符数猜测原参数。段1第3次又因start_row=0被拒，第4次修正至已保存10行后保存至16行。已有精确next_start_row回执及两轮修正回归继续通过。

修复：预交付保留真实 `source_chunk_id` 及每个主窗口的结构缺口；提示/schema明确它与source_ref不同，continuation只复制工具实际返回的非空值；空批结束已有行必须 `complete=true`，无需无条目原因。无效编号/锚点返回准确修法并进入精简trace；参数错误本身不证明原文缺失，不再永久污染段completion。确实缺少边界上下文仍需人工。

已交付主范围的定点补读只重读对应窗口，按既定3单元/每单元2000字策略约束，补读进度不会覆盖“主范围已完整交付”的事实。每段四次模型/HTTP尝试上限不变，不新增第五次收尾调用。模型仍可能不遵循协议；离线回归不证明真实成本或完整率已改善。

### pending 4段都执行了

pending是段0/1/11/16，分别保存20/16/1/1行。均attempt=1且有实际子运行，不是尚未调度。最后一段49也已完成，父运行在全部段执行并汇总后才因不完整而failed。因此不改调度器。新的有结构缺口的合格空声明也按partial/pending保存，沿用既有continue；成功段不重跑，原版本/原文身份及每段最多3次尝试保持不变。

## 验证记录

- 修前新增回归：7项，失败6、错误0；复现空缺口失败、未确认结构行被错误确认、省略号边界误判、隐藏锚点及错误回执缺修法。
- 集中回归最终：37项，失败0、错误0，10.831秒；日志 `/tmp/orgsec4-focused-final.log`。
- 新增 `backend/tests/unit/test_document_section_structure_gap.py`：12项，已登记 `scripts/acceptance/offline_manifest.json`。
- 覆盖：有缺口空声明partial；具体缺口单元及Excel导出；可读行不受无关缺口影响；未确认结构依据行保留需人工；伪引用逐行需人工；省略号/排版原文offset；重复引用及多窗口歧义；剂量与模糊改写负例；实际补读缺口仍partial；可见锚点两轮补读/提交；无效参数修正；不完整/失败段不阻止后续调度，continue跳过成功段。既有跨段修复、第四次响应落地、传输预算、截断、取消、身份漂移及36页V2完整回归继续通过。
- 平台验收：761项，失败0、错误0、跳过0，131.683秒，退出码0；日志 `/tmp/orgsec4-acceptance-final.log`。
- 仓库根全量：13,494项，失败0、错误0，既有跳过114，660.159秒，退出码0；日志 `/tmp/orgsec4-full-final.log`。跳过不计作已执行通过。
- 测试库删除：两套测试进程均退出后，在维护库postgres确认两库活动连接为空，执行 `DROP DATABASE orgsec4_acc_test`、`DROP DATABASE orgsec4_full_test`，随后查询pg_database确认两库均不存在。
- 最终 `git diff --check` 通过；HEAD仍为 `c7a7a20ed22166867f516a7265c014d8186e87d3`，分支未变，index无变更。起始 `.codex-out/` 未改动，未commit/push。

执行命令（仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec4_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec4_full_test \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

## Now / Later / Not needed

- Now：上述已证实的运行语义、依据定位、补读/结束协议及指定离线验证。
- Later：用户授权部署和真实重跑后的条目完整率、人工行及成本对照；未确认表格结构须原文人工核实或另行修复上游解析，不由整理运行猜测。
- Not needed：提高调用上限、新模型/全局策略、新服务/schema、Skill资产或接线变化、业务库修数、重启、commit/push。
