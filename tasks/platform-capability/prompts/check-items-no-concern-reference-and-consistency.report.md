# 逐项未见问题依据与结论理由一致性收紧

READY

两处通用收紧完成；要求的脚本均退出 0，前端相关测试与 tsc 通过。未提交。

## 冻结目标与现场证据

工作区：`yxdp2-wt-itemguard`；分支：`fix/check-items-no-concern-reference-and-consistency`；基线 HEAD / origin/main：`cbe9fddd429ae211d0c9169f9fc1fcf35d055a18`。开始时仅有用户未跟踪目录 `.codex-out/`，保持不动。

已读 AGENTS.md 的 Decision and Execution Standard、优先开发与架构文档。指定的 `tasks/platform-capability/platform-principles-2026-10-07.md` 在本工作区不存在，使用主仓 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/platform-principles-2026-10-07.md` 原文。只读核对 `yxdp2-wt-ppigeneral/tasks/ppi-review/ppi-general-path.report.md` 的“第 6 轮结果”，第 6 张缺具体药对资料、第 46 张理由与封存代码冲突。

代码因果链：

- `skill_brief.table_check_declaration` 原先固定覆盖 `no_concern_basis_roles=['object_original']`；`check_items_contract.validate_declaration` 也拒绝更严角色。`qualify_item` 已能按该字段判缺口，因此缺口是作者声明及编辑链路无法表达更严要求。
- `TableRowAccumulator._append_items → qualify_item` 原先只核对原文依据与字段完整性，没有精确的代码/理由标签合同。封存按代码投影，不读取理由来改判，因此代码与理由可互相矛盾。

完成条件：默认声明保持不变；逐项开启后缺资料原文降为需人工；病历域依据要求不变；标签一致通过、不一致/缺失降为需人工；明确纠正一次后重新校验可通过；无业务专用逻辑；要求的离线脚本、前端测试与 tsc 全过。

本次是通用平台能力修改，不创建、修改、迁移或接线具体 skill。已读技能创建协议；其中主轨/资产选型及另行确认流程为 N/A，不执行具体技能资产操作。

## 实现

### 逐项依据选择

继续使用现有 `no_concern_basis_roles`，仅允许两种声明：

| 选择 | 保存值 | no_concern 缺口处理 |
|---|---|---|
| 默认 | `['object_original']` | 缺对象原文降为需人工 |
| 判“未发现问题”时也必须引用资料原文 | `['object_original','reference_original']` | 缺任一角色降为需人工；资料缺口为 `reference_original_basis_missing` |

合同校验、`CheckDeclaration`、创建工具 schema、`TableChecksOrganizeOutput`、整理提示与宿主整理结果均贯通该字段。声明生成器仅在字段未提供时采用默认值，不再覆盖用户选择。需求卡沿用 `table_checks` 编辑接口，前端清单逐项增加复选框；保存后重新核对，确认与版本落库保留选择。

病历域仍拒绝 `no_concern_basis_roles`，issue/no_concern 继续要求对象原文和资料原文。不改变角色归属、原文真实交付、权限、对象定位和其他依据底线。

### 精确标签校验及一次纠正

reason 开头必须对应当前 `LABELS` 枚举：

| conclusion_code | 必须使用的开头 |
|---|---|
| issue | `【问题提示】` |
| no_concern | `【未见可疑】` |
| manual_required | `【需人工】` |
| not_checked | `【未检查】` |
| not_applicable | `【不适用】` |
| out_of_scope | `【范围外】` |

只比较理由开头的精确标签，不匹配正文关键词，也不从正文推断或升级结论。缺标签或不匹配记录 `conclusion_reason_inconsistent`，中文原因包含“结论与理由不一致”；实质判断和标签失败的模型 not_checked 降为 manual_required，已有 manual_required 保持需人工。原提议代码保留用于审计。

`append_table_rows` 参数说明、逐项提示、回执与提交收尾说明均传达合同。第一次标签失败先保留需人工结果，回执 `correction_rows` 给出对象、检查项、期望标签、原理由和具体修正要求。仅该项允许一次完整重交，重新执行全部依据检查，保留 `reason_correction.previous_submission`。第二次仍失败或不纠正则保持需人工；其他已保存项及纠正后的再次改写仍按冲突处理。

表格提前结束分支位于通用结束分支之前；在真实出口发现待纠正项时，复用既有仅提交收尾，不开放新工具或增加预算上限。宿主补缺行使用 `【未检查】`，避免把宿主缺项误标为模型标签失败。

## 验证

全部使用合成输入和模拟模型；PG 数据写入显式独立 `_test` 库。未执行真实 PPI 复跑，不能以本次测试证明业务漏判率改善。

已执行：针对性初始失败测试（证明覆盖固定角色与缺失标签问题）、相关回归 169 项通过、最终新增及表格链路 39 项通过；前端清单开关、病历逐项展示、创建助手和表格审核 DOM 测试通过；`tsc --noEmit --incremental false` 通过。

平台离线验收：`scripts/acceptance/run_platform_acceptance.sh` 执行 1350 项，失败 0、错误 0、跳过 0，退出 0；日志 `/tmp/itemguard-acceptance-final.log`。

| 检查 | 实际结果 |
|---|---|
| 新增及表格完整链路 | 39 项，0 失败、0 错误 |
| 相关逐项、病历、纠正、失败隔离回归 | 169 项，0 失败、0 错误 |
| 平台离线验收 | 1350 项，0 失败、0 错误、0 跳过，退出 0 |
| `scripts/test-all.sh` 后端 | 13705 项，0 失败、0 错误、114 跳过，退出 0 |
| 同脚本 HMAC 代理 | 3 passed，退出 0 |
| `TableCheckItems.dom.test.tsx` | 默认关闭、逐项隔离、开启保存、关闭保存通过 |
| `PatientRecordReport.items.dom.test.tsx` | 通过 |
| `npm run test:authoring-gaps` | 通过 |
| `npm run test:table-review` | 两个 DOM 测试通过 |
| `tsc --noEmit --incremental false` | 退出 0 |
| `git diff --check` | 通过 |

完整后端的 114 项跳过属于既有测试条件：旧路径已停用、显式 opt-in 集成开关、沙箱进程元数据不可用、外部真实运行包未随 Git 交付等。跳过不计作通过；本次新增及平台验收无跳过。不会为这些跳过启用真实模型调用。

复现命令：在已创建的独立本机 `_test` 库上设置 `TEST_PG_DSN`，并设置 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`；分别执行 `bash scripts/acceptance/run_platform_acceptance.sh` 与 `bash scripts/test-all.sh`。前端检查使用主仓依赖、工作区源码，未启动页面服务。

日志：`/tmp/itemguard-target-final.log`、`/tmp/itemguard-focused2.log`、`/tmp/itemguard-acceptance-final.log`、`/tmp/itemguard-all-final.log`、`/tmp/itemguard-frontend.log`、`/tmp/itemguard-tsc.log`。最初失败验证及旧模拟输出格式失败已修正，最终表列均为实际执行结果；旧版本全量脚本在源码/fixture 修正后中止，最终完整重跑结果如上。

清理完成：仅删除本次创建的 `itemguard_20261009_test`、`itemguard_focused_20261009_test`、`itemguard_all_20261009_test`，通过 `pg_database` 复核这三个库剩余 0。已逐条验证软链目标后删除本次建立的 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 软链；未删除主仓依赖。用户原有 `.codex-out/` 保持不动。

## 范围

Now：上述两处通用收紧及必要的合同、创建/编辑和提交链路。

Later：使用用户技能声明与真实模型重新评估业务成绩；本次未授权模型调用。

Not needed：业务专用判断、自由文本语义猜测、新服务、新运行时、扩大预算或更改模型/部署政策。

未写业务库 `pharmacy_review`；未重启服务、调用真实模型、SSH、commit 或 push；未选择或调用禁用模型/provider。没有替具体 skill 自动开启更严要求。
