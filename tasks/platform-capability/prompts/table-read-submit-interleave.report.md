# 全书表格整理：读取与提交交替

状态：READY。修复、平台验收、仓库全量与测试库清理已完成。

## 冻结目标与边界

修复 Python 表格工具循环先读完整本、原文累积到输入上限、最终零行的问题。完成条件：合成 36 页多次续读，交替读写能逐页保存行；输入预算耗尽时保存已有行，completion 与 reading_progress 正确；平台验收全过，仓库根全量零失败/错误，删除两个测试库。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableinterleave`，分支 `fix/table-read-submit-interleave`，HEAD/基线 `1a00b24716dd09df94bed7f14134a7e49a8b53eb`。不修改具体 skill，不调用真实模型，不重启服务，不写业务库，不 commit/push，不读取或打印 `.env`。原有未跟踪 `.codex-out/` 保留。

## 原始证据与因果链

本机业务库每次连接先执行 `SET default_transaction_read_only=on`，仅查询指定运行与版本。实查：

- skill `3e1eb5ac-6b62-486f-903e-2e3448e148f0`，版本 `2b4f9001-abf2-4b96-b9c8-ccb0380b509f`。
- 运行 `9244d4eb-8d08-43f3-a637-1fd56720cf07`：success，101518 ms；`read_skill_kb_section=25`，`append_table_rows=0`。
- `tool_loop_finalize.reason=input_cap`；input_tokens_before=61100，input_tokens_after=59608，compressed_results=10。
- `completion.status=not_completed`，reason=input_cap，row_count=0；reading_progress.last_delivered_page_no=26，next_page_no=26，next_offset=0，complete=false。
- 该版本表格合同 `kind=json`、required_keys=columns/rows、export_formats=xlsx，agent_policy 没有 max_steps。

#746 已提供分批保存、提交参数压缩和部分交付，但宿主提示没有把“每节提交再续读”写成明确执行顺序。读到的章节原文持续留在模型历史，连续读取没有提醒，所以到输入预算后只能收尾，零行被正确地标为未完成。

合成回归还确认第二个同链问题：宿主在执行工具前，按含新生成工具参数的历史检查下一轮输入预算。长行提交参数可能越过 input_cap，尚未保存便被拒绝；这些参数本可在保存后立即缩成 #746 的行数回执。

生产修改前执行新增 7 项回归：2 失败、4 错误、1 通过。失败分别为 12000 输入上限下交替读写只能 10 行、等待提醒的读取模型仍是 0 行；4 错误来自尚不存在的新历史钩子接口。测试夹具的连接绑定与空 assistant.content 问题已先修正，不计作产品根因。

## 最小实现与依据边界

- 宿主表格提示、append_table_rows 工具说明明确“读一节→立即用 append_table_rows 提交这一节整理出的行→再读下一节”；超过一批先提交完，说明已提交行由平台保存，末尾仅确认完成。
- 复用 `ToolLoopBudget.input_observer/message_compactor` 与 #735/#741 `RecordSkillInput` 的实际请求观察、已交付历史压缩路径。只对实际进入模型请求且已通过提交时 basis 核验的 source_ref 压缩。历史保留 source_ref、页码、原文字数、哈希、原有章节/游标/交付范围；移除全文，不生成摘要。
- 当前最近一次读到的原文保留到模型开始下一次读取，支持同一节多批提交；强制收尾仅能压缩同样已交付且已提交的依据。未提交、伪造引用、错误原文以及混合结果中未提交的引用保留原文，不因压缩获得证据资格。
- 完整 HostReceiptRegistry、EvidenceTokenLedger、已保存逐行 basis 与逐字原文不修改。每行仍由原 qualify_table/quote matcher 核验；后续交付不能洗白早期未交付引用。
- 连续成功读取 2 次仍未提交，或当前输入预算达到 65% 时，在下一轮加入一次可更新的宿主提醒。保存成功后清除；失败提交不清除；没有相关条目可以继续读，不能为凑行数编造。提醒等待完整工具调用/结果配对后才插入。
- 仅表格 append_table_rows 已生成参数的本地保存动作可越过 input_cap；该动作不调用模型，仍走原行结构、范围、引用、列一致性与重复提交校验。时间、步数、其它工具和下一次模型输入预算照常限制。保存后沿用 #746 参数压缩，再准入下一轮模型请求。

## 已执行验证

新增 `test_table_read_submit_interleave` 已登记平台离线清单。

- 同预算基线对照：将冻结 HEAD 的三个生产模块通过 `git show HEAD:<path>` 仅加载到独立测试进程（不改 checkout/分支/文件），相同 40000 上限下旧版交替读写仅 115 行（最后依据页=23、已读页=24），等待提交提醒的模型 0 行（已读页=33），均 input_cap 未完成；修复版两者均 180 行完整交付。
- 36 页、180 行，逐页读写；输入上限收紧到 40000，最终完整交付且依据页随 1→36 推进，生成 Excel 与完成封印有效。
- 替身模型先连续读，响应 Host 提醒后批量保存，36 页仍交付 180 行。
- 前 2 页保存 10 行、随后停止提交继续读到 input_cap：保留 10 行，completion=partial/input_cap，最后依据页=2，reading_progress 明确仍未读完，needs_manual，Excel 保留已保存行。
- 单测覆盖实际发送前不能压缩、未提交与错误依据不压缩、当前节多批提交原文保留、混合结果逐引用压缩、提醒去重/失败保存/成功清除/65% 压力提醒。
- 原 #746 截断、非法 JSON、协议恢复、预算收尾、伪造及未交付依据测试继续通过；病历已交付历史压缩回归通过。

| 检查 | 结果 |
| --- | --- |
| 首轮定向：新增 7 项 + 原表格截断 + 病历引用压缩 | 30 项，0 失败、0 错误，9.465 秒 |
| 冻结 HEAD 同预算对照（2 个离线替身场景） | 交替读写 115→180 行，等待提醒 0→180 行；两者预算同为 40000 |
| 平台离线验收（包括随后增加的 2 项边界回归） | 440 项，0 失败、0 错误、0 跳过，63.142 秒，exit 0 |
| 仓库根全量 | 13194 项，0 失败、0 错误、114 跳过，635.301 秒，exit 0 |
| 新增回归登记与执行 | 9 项，在平台验收和根全量均执行，0 跳过 |
| 测试库清理 | DROP interleave_acc_test、interleave_full_test 成功；pg_database 查询两者均不存在 |
| 最终差异检查 | git diff --check 通过；HEAD 仍为基线，无暂存/提交 |

命令（仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/interleave_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/interleave_full_test \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

日志：`/tmp/interleave-baseline.log`、`/tmp/interleave-before.log`、`/tmp/interleave-focused.log`、`/tmp/interleave-acceptance.log`、`/tmp/interleave-full.log`、`/tmp/interleave-db-cleanup.log`。

全量 114 项为既有环境条件跳过；本次新增 9 项和平台验收没有跳过。模拟业务异常日志不等于 unittest 失败。

## Now / Later / Not needed

Now：本次提示、提交后原文历史压缩、连续读取提醒、本地保存准入、既有证据与部分交付回归。

Later：真实模型复跑确认行为改善与原资料条目提取质量。本次明令禁止真实模型，离线替身不能证明真实模型一定遵从提醒或全书提取穷尽；持续忽略提交的模型仍可能零行，不能靠宿主编造行来保证行数。

Not needed：改具体 skill、扩大输入预算、新服务、新模型/部署策略、迁移数据库、重启或发布。
