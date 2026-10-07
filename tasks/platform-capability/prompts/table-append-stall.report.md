# append_table_rows 重复提交与中断部分交付

结论：READY。代码修复及离线验证完成，两个指定测试库已删除。

## 目标与边界

同一批整理行反复提交或执行中断时，已保存行仍可下载为 Excel，逐行依据核对结论和 steps 可从数据库读回；错误参数能依据工具回执修正。其他模式的连续同名同参 5 次循环检测保持原语义。

工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablestall`，分支 `fix/table-append-stall`，HEAD/base `e6b0395d5871ed139cb87cdde5dea34cc1b9f367`。初始仅有无关未跟踪 `.codex-out/`，未改动。

未调用真实模型，未重启服务，未写业务库，未读取或打印本地 `.env`，未配置禁用模型，未 commit/push。

## 原始证据与因果链

业务库连接后首先执行 `SET default_transaction_read_only=on`，仅查询指定运行及事件：

- run `404c8078-d872-4e98-a8a2-035ff81a98d6`：`status=failed`，`error_text=工具调用陷入循环: append_table_rows 连续重复 5 次`，`output_object_json=NULL`，耗时61089 ms，runtime_mode=deep_agent、execution_protocol=tool_runtime_v1，skill/version与任务给定ID一致。
- `agent_trace_json` 仅含 evidence_floor/result_submission，无 steps。
- `general_run_events` 只有失败事件，其 payload 为 `{"source":"stream_execution_finished"}`，没有逐批参数或拒收回执。

不能从现存记录断定历史首批具体是哪一项错误，也不能断定历史已保存行数。代码和合成复现证实：

1. 原累积器每次强制 `start_row == 已保存行数`；成功保存后重发原批次会被 `start_row_mismatch` 拒收。拒收仅返回错误码及 saved_rows，没有栏目、具体行字段或修正指引。
2. 原循环检测在第 5 次相同调用执行前抛出带 partial_trace 的 DeepAgentError；该异常绕过 #746 的表格收尾，内存累积行没有输出对象和 Excel 交付。
3. 真实记录来自流式路径。`_finish_streamed_execution` 原来只把错误文字交给 `_update_run_failed`，完全未传异常的 partial_trace，随后空结果提交生成新的 trace，造成 steps 丢失。不是数据库自行删除了 trace。
4. basis 不合格本身不会拒收批次：原资格核对将对应行保存为“需人工”。此语义保留，新增具体引用字段反馈。

## 本次修改

- `structured_table_result_service.py`：所有 append 回执包含 saved_rows、next_start_row、expected_columns、中文 notice。错误批次保持原子拒收；issues 指明全表/批内的零基行号、字段、缺少/额外栏目和修正方式。引用反馈细分 source_ref、quote、page_no、document_id、document_name。
- 以原 start_row 及 columns/rows 的规范 JSON 哈希识别已保存批次；键顺序变化也可幂等确认。返回 `ok=true, already_saved=true` 及当前下一批偏移，不追加行、不增加 floor finding、不重新核对依据。相同内容的新起始位置仍代表新批次；原位置内容变化不冒充成功重试。
- `deep_agent_tool_runtime_service.py`：只在表格模型/工具执行及预算收尾阶段捕获中断，复用既有表格资格结论、结果提交、Excel 验证/保存和完成契约。结果交付为 success，但 completion 为 partial（零行为 not_completed），reason 为 tool_call_repeated/execution_interrupted，中文说明“工具调用重复/执行中断，需人工继续整理”，verification_status=needs_manual。合并异常 steps 并记录中断步骤。循环检测逻辑及阈值完全未改。
- `skill_run_service.py`：流式异常终结传递 partial_trace，使用既有独立失败写入事务保存。即使无法部分交付、仍需失败，也保存已有 steps。
- `table_rows_tool.py`：start_row 说明与幂等回执对齐。

证据底线：引用仍须属于本次实际交付的来源，逐字原文及页码/文档身份仍核对；伪造、未交付、后来才读取的依据不会升级已保存行。导出/保存/完成契约失败继续关闭成功路径；主动取消的终态保留。

## 验证

新增 `backend/tests/unit/test_table_append_stall.py`，已登记 `scripts/acceptance/offline_manifest.json` 的“工具循环与收尾输出上限”。覆盖：保存批次重放、重放后又提交下一批、栏目顺序/内容、错误 start_row/栏目/单元格、引用具体字段反馈、后续读取不能追认、循环零行与有行部分交付、provider/DeepAgentError 中断、其他工具在表格模式循环、非表格模式仍第 5 次抛错、真实 worker 和流式写入/读回 output_object_json、agent_trace_json.steps、trace_json.agent_trace.steps、Excel 与宿主提交封印。

旧 replay 拒收用例已更新为幂等确认；#746/#748 的长表、压缩历史、输入预算和伪依据回归保持通过。

- HEAD 原始模块在独立进程内加载，运行当前新增16项测试：`Ran 16 tests in 6.026s; FAILED (failures=5, errors=19)`（含 subTest 错误）；其中流式异常保存测试明确复现 `KeyError: steps`。没有回退或替换工作树文件。
- 第一轮针对性回归：32项（新增当时12项及#746/#748），全部通过；流式路径与原服务测试49项全部通过。
- 最终平台离线验收：463项，失败0、错误0、跳过0，68.452秒；包含最终新增16项。

平台验收实际命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/tablestall_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根全量实际命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/tablestall_full_test \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

- 根目录全量：`Ran 13217 tests in 615.358s; OK (skipped=114)`；失败0、错误0，114项跳过，不将跳过项记为通过。
- 验证结束后通过本机postgres维护库执行 DROP DATABASE tablestall_acc_test / tablestall_full_test；删除时两库活动连接均为0。随后查询 pg_database，两库均不存在。
- `git diff --check` 通过；工作树HEAD保持原base，未暂存、提交或推送。
- 实际日志：`/tmp/tablestall-baseline-final.log`、`/tmp/tablestall-focused.log`、`/tmp/tablestall-stream.log`、`/tmp/tablestall-acceptance.log`、`/tmp/tablestall-full.log`。

结果：原批次重放不新增行、不拒收；错误偏移/栏目可按回执修正后继续完整交付；持续重复和provider/执行异常交付部分Excel并明确需人工；worker与流式运行的结构化结果和steps均已从真实测试库读回。历史运行首批拒收原因仍无法从缺失记录反推。

## Now / Later / Not needed

Now：本报告列出的返回、幂等、部分交付与 trace 保存。

Later：无本次必须的后续工程。历史缺失参数、行和 steps 无法凭空恢复。

Not needed：真实模型重跑、服务重启、业务库修复、其他工具循环规则调整、跨运行续传/新存储协议、部署与 Git 发布。
