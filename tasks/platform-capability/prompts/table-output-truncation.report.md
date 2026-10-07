# 表格输出容量与部分交付修复

结论：READY。修复与要求的离线验收完成；两个测试库已删除。

## 目标与边界

冻结目标：`columns/rows`、宿主导出 Excel 的资料整理运行，不再因最终回复截断或 JSON 不合法而整次失败；交付完整表或明确标为需人工的部分表，保留执行 steps，每行仍须本次已交付的 source_ref 与逐字原文。

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableout`；分支 `fix/table-output-truncation`；基线 `310814fd6b34bc13b7274e46d1fe920bb646fd36`。未提交、推送或发布。

## 原始证据与根因

业务库每次连接后先执行 `SET default_transaction_read_only=on`，仅查询以下运行、版本和调用审计字段：

- skill `3e1eb5ac-6b62-486f-903e-2e3448e148f0`，版本 `2b4f9001-abf2-4b96-b9c8-ccb0380b509f`，运行 `6a2670d5-557a-452b-9d56-ad7ad8308f1a`。
- 当前持久化运行：`status=failed`、`duration_ms=161988`、`error_stage=execution`；错误为 `tool runtime failed: Expecting value: line 1 column 1 (char 0)`。
- 末次 `llm_call_audit`：`prompt_tokens=55666`、`completion_tokens=8192`、`elapsed_ms=71348`。未保存响应正文或 finish_reason，不能仅凭这些字段认定具体截断字节位置。
- `agent_trace_json` 仅剩 `evidence_floor/result_submission`；统一 trace 为 `trace_version/run_type/runtime_mode/agent_trace`，缺少执行 steps。
- 版本输出合同为 `kind=json`、`required_keys=[columns,rows]`、`export_formats=[xlsx]`，协议为 `tool_runtime_v1`、适配器为 `deep_agent`；未配置旧的 10 步上限。

代码链：工具循环预算收尾要求模型一次生成完整表 → 8192 输出上限不能保证容纳整本内容 → 收尾失败/截断没有表格部分交付通道 → `submit_result` 将最终字符串直接传给 `qualify_table` 的 `json.loads` → 异常转为执行失败 → 外层异常记录再次提交空输出，也触发表格解析异常，原 partial trace 无法正常保存。

## 选择与实现

选择在现有 Python 工具循环中分批提交行，宿主累积；不采用字符串断点续写。后者依赖模型准确续接未闭合 JSON、引号和行边界，重试容易重复或遗漏；分批提交以完整行对象和已保存行数为边界，能沿用当前预算、执行 trace 与证据校验。

- `append_table_rows` 仅在本次 Python 表格运行拥有宿主累积器时加入工具集，无业务库写入、无新执行轨、无沙箱。每批建议 1–10 行，固定栏目，`start_row` 必须等于已保存行数；拒绝重复提交、栏目变化和非法批次，最多累计 10000 行。
- 每批提交时调用原来的 `qualify_table`，用当时宿主实际交付的引用与原文核验，保存已核对/需人工状态。后续读到的原文不能反向洗白此前未交付的引用。
- 已保存批次在后续模型历史中压缩为行数回执，宿主保存正文与核验结果。最后模型只回复 `{"complete":true}`，不重发整张表；原来一次性提交 `columns/rows` 仍兼容。
- 截断 JSON 只恢复能独立解码且结构合法的完整行，不能修补半个字符串或行。非法行不丢弃其它可解析行。无可恢复行时导出零行表并明确 `not_completed`。
- 最终非法 JSON、输出 length、工具参数协议恢复耗尽、预算收尾截断/异常，表格走部分交付：执行终态为 `success`，证据核验为 `needs_manual`，与病历部分收尾区分执行状态和完成状态的语义一致。其它执行失败和取消状态保持原义。
- `completion` 同时记录完整/部分/未完成、原因、已保存行数、最后已核对依据页和中文说明。未读完资料也强制需人工；阅读范围不等于条目提取穷尽，不把阅读页冒充已整理页。
- Excel 保留逐行依据/核对状态/需人工原因，新增“整理状态”工作表；已有“阅读范围”工作表继续显示未读范围。JSON、warnings 和 trace 同步提供“未完成……已整理到第 N 行……需人工继续整理”。原 `steps` 保留。
- 输出上限没有调大；通用文字/病历收尾规则保持原行为。`ToolLoopBudget.finalize` 仅在表格调用显式请求时将截断正文私下交给表格核验器，不直接发布原始片段。

## 验证

新增测试已登记到 `scripts/acceptance/offline_manifest.json` 的“工具循环与收尾输出上限”。使用原运行的 36 页、工具原文回执、逐行 basis、最终 JSON、宿主 Excel 形态，正文全部为合成内容，模型调用全部替身。

- 36 页、180 行长正文完整交付，汇总 JSON 超过 400000 字符，末次模型回复仅为完成确认；Excel 与宿主行数一致，引用核验、交付范围及结果封印有效。
- 最终非法 JSON、length、非法工具参数保留全部已保存行，明确部分交付和需人工。
- 12 步预算下保存 30 行，下一未读页为第 7 页；收尾正常、截断、提供方异常均保存已有行并导出。
- 旧式一次性 JSON 截断仅恢复完整行；预算收尾截断也能恢复完整行。
- 空回复、非法结构、非法单行、重复提交、栏目变化、伪造编号、未交付原文与后续交付不能洗白旧引用均覆盖；异常记录提交保留原 steps。

| 已执行验证 | 结果 |
| --- | --- |
| 定向回归：新增表格截断、原资料整理/逐行依据、通用预算收尾 | 49 项，0 失败、0 错误；9.778 秒（新增“后续交付不能洗白旧引用”随后纳入下列两轮） |
| 平台离线验收 | 419 项，0 失败、0 错误、0 跳过；59.225 秒；exit 0 |
| 仓库根全量 unittest discover | 13173 项，0 失败、0 错误、114 跳过；608.453 秒；exit 0 |
| 新增表格回归登记 | `test_table_output_truncation` 共 11 项，均在平台验收与根全量中执行 |
| 最终差异检查 | `git diff --check` 通过，HEAD 仍为基线，无提交 |
| 测试库清理 | `DROP DATABASE tableout_acc_test`、`DROP DATABASE tableout_full_test` 均成功；查询 `pg_database`，两者均不存在 |

准确命令（均在仓库根执行）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/tableout_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/tableout_full_test \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

验收日志保留于 `/tmp/tableout-acceptance.log`、`/tmp/tableout-full.log`；定向日志为 `/tmp/tableout-focused.log`。全量的 114 项跳过按仓库默认环境条件执行；本次新增表格测试与平台验收没有跳过。日志中的模拟异常不等于 unittest 失败，以最终测试汇总为准。

## Now / Later / Not needed

Now：本次表格分批累积、部分交付语义、逐行证据和 Excel/trace 回归。

Later：真实模型复跑确认条目提取质量；本次禁止真实模型，因此不宣称原共识提取穷尽，也不改历史失败运行。

Not needed：新服务、新执行轨、全局模型/部署策略变更、单纯放大 8192、数据库迁移、服务重启。

本次未读取或打印 `.env`，未调用真实模型，未写业务库，未重启服务，未使用或配置被禁用模型。测试仅使用 `tableout_acc_test` 与 `tableout_full_test`。

原有无关的未跟踪 `.codex-out/` 保留原样。
