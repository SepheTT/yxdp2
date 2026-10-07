# #742 整理绑定资料 → Excel：步数、顺序与逐行依据

状态：READY。

## 目标与范围

- Worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgfix`；分支 `fix/organize-steps-basis`；起始 HEAD `2536ad4512292e9b08592dcd32de7b455beb6a82`。
- 完成条件：新生成版本继承宿主预算；36 页合成正文能够顺序读至末页，预算不足则明确标记未读位置；每行以本次已交付编号与原文核验，伪造/未交付依据仍需人工；离线验收、全量测试与前端检查通过。
- 不修改已有业务版本，不写业务库，不调用真实模型，不重启服务，不 commit/push。不读取或打印 `.env`，不选择或配置被禁用模型。
- 起始存在未跟踪 `.codex-out/`，保留原样。

## 现场证据与因果链

业务库每次连接后第一条语句均为 `SET default_transaction_read_only=on`，只执行 SELECT。

Skill `aff0c3e0-47ac-4973-bfcb-e29602fe4cc6`，版本 `14ad757e-bbfe-48d5-a33d-274b544faeea`：`deep_agent/tool_runtime_v1`；持久化策略确有 `max_steps=10`、`timeout_seconds=120`、`allow_code_execution=true`；输出合同为 JSON `columns/rows`，导出 `xlsx`。

运行 `3bb12cbd-0948-4a42-94fa-6a10f0c04d45`：status=success；trace 包含 1 次 search、9 次 read，随后 `tool_loop_finalize reason=max_steps`，`input_tokens_before=26896`。21 行全为需人工，basis 长度全为 0。

1. **预算根因**：`general_authoring_service.py` 的 `_FIXED_DEEP_AGENT_POLICY` 强制覆盖新建/修订版本的策略，10 步来自宿主写死值，与模型需求无关。编辑器另有 300 步/300 秒固定模板；旧 studio 提示中则示例为 10 步/120 秒。`deep_agent_tool_runtime_service.py` 的 `_resolve_tool_runtime_max_steps` 已支持缺省继承 `execution_budget.py` 的 300。宿主 `ToolLoopBudget` 独立限制输入、总时长并预留收尾时间。`timeout_seconds` 不是这个 tool loop 的总时长 owner：工具循环使用宿主预算，沙箱仍使用统一 settings，遗留 runner 使用 `timeout_override`，所以删掉新版本的这个误导性字段，并非取消总时长守卫。
2. **顺序根因**：活动投影 `drp_99cc6672bff5264790aaa572af205266` / parse `prun_1c52774db5e722945a274f0c1f618372` 的第 1 页正文块 `order_index=1`，第 35 页表格也有 `order_index=1`；第二张表又从 2 排。旧 reader 混排独立序号，把第 35 页表格提前。真实第二步 preview 首条为第 1 页标题，随后第 35 页表格，不能视为章节顺序起点正确。79 条来源还包含检索命中的离散后页，最大页码 35 并不证明已经顺序读至第 35 页。
3. **合同根因**：`skill_brief.py` 已生成 basis 示例，但 `_append_generic_kb_marker_prompt` 对表格直接返回；另一个运行提示仍要求正文 `[[source:...]]`，形成混杂指导。`search_skill_kb_tool.py:_attach_source_receipts` 与 reader 实际均提供 source_ref；真实 search/read trace 与交付来源中已有编号，因此缺口是宿主合同没有明确一致地教模型将编号和逐字原文放到每行 basis，而非没有可引用编号。

## 最小实现

- 新建/修订版本的 `_new_deep_agent_policy` 不再写入 max_steps/timeout_seconds；继承原 runner 默认：工具循环 300 步、遗留 code-block 60 步。已发布业务版本与显式旧策略保持原样。
- 编辑器默认同样不存预算值；界面提示留空继承平台默认；两处 preflight 接受省略 max_steps，仍检查显式不合法值。
- 权限不是预算：保留镜像、路径和禁止网络的安全边界。创建助手对 tool runtime 的 text/json 输出关闭 `allow_code_execution`；此类输出已使用宿主工具，Excel 由平台导出。实际需要沙箱的文件/遗留执行及手工编辑器保留既有代码执行能力，未改全局授权机制。
- 移除旧 studio 10/120 的示例值，明确继承宿主。
- reader 按页码、投影 page_order_index、单元内顺序/窗口排序；与 `document_retrieval_projection_service.py` 的原文页序一致。无投影页内序号时保留已有单元序号兼容，身份授权、活动投影复核与仅交付文本 mint receipt 逻辑不变。
- 表格运行统一追加 `TABLE_BASIS_PROMPT`：basis 与 cells 并列，每条提供实际 source_ref 与同一返回项 content 的逐字 quote，可提供页码；裸《文件》第N页不能替代依据。移除表格的正文 marker 格式指令。
- reader 返回宿主 reading_progress；记录当前续读链的开始页、最后交付页、下一页/字符位置、section/document_tail 范围和 complete。表格 output_object、trace、警告及 Excel 的“阅读范围”页显示宿主状态。页内未读完与下一页未读分别提示；complete 仅指本次读取范围，不能冒充全部条目提取穷尽。
- `qualify_table` / `_quote_supported` 不放松；有效原文通过，未知编号、未交付原文、伪页码与缺 basis 保持需人工。
- `scripts/test-all.sh` 尊重外部 PYTHONPYCACHEPREFIX，以满足本任务统一缓存路径，而不影响默认调用。

## 自动补 basis 的取舍

**不采用裸标题/页码自动补全。** 共享 `child_basis` 为兼容文字引用，在裸定位有效时可以选该页整个交付 excerpt；把这一结果直接写回结构化行，会让“同页来源存在”冒充“该行提交了可核验原文”。本次保留它检查单元格伪出处的职责，继续用共享 `_quote_supported` 核对显式 basis。缺 basis 的行仍需人工。这无需增加模型、服务、检索流程或新 matcher。

## 平台复用核查

主轨为现有 `deep_agent/tool_runtime_v1`，不创建新业务 skill 或模板。复用 `skill_brief.py` 的绑定文档候选、`general_authoring_service.py` 的落库 owner、工具 catalog/reader/search 的 HOST_DB read、HostReceiptRegistry、common_result_exit/qualify_table、共享 passage matcher 和 structured_workbook_bytes。事实源包括上述当前代码、真实 skill_version、general_runs 与活动 KB 投影。未调用运行 API，也不推断其当前服务状态。

已读取 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引；这次是用户已明确“直接修”的平台缺陷修复，未再等待重复接线确认，也不通过此任务修改业务资产。

Now：预算继承、排序、表格依据指导和明确未读位置。
Later：真实模型的全书条目穷尽率验证（本任务禁止真实模型，因此不声称已证明临床条目不遗漏）。
Not needed：新服务、扩大预算、业务库迁移、改旧版本、裸页码补 basis 或全平台证据改造。

## 回归与验收

新模块 `backend/tests/unit/test_organize_steps_basis.py` 已登记到 `scripts/acceptance/offline_manifest.json`。

- 合成 36 页：使用真实创建/确认/apply 落库链与 Python native tool loop、真实 PG reader 和 receipt 核验；只 mock 模型传输与检索候选。1 次 search 后 36 次顺序 read，到第 36 页；search/read 都拿到可引用 source_ref；Excel 保持依据状态。
- 旧 10 步显式上限：1 次 search + 9 次 read 后停止，提示“未读完：第9页之后（从第10页续读）”，不覆盖旧配置。
- 输入预算与确定性模拟时间预算：禁止继续工具调用，最终 result/Excel 保存待续读范围。
- 第 35 页表格从独立 order_index=1 开始：页序仍为 1、2、35。
- 真原文 basis 为已核对依据；编造 9999mg、未交付原文/未知编号仍需人工。原有测试另覆盖缺 basis 与单元格伪造页码。
- 红测首轮 9 项（含当时意外导入的旧 fixture 4 项）失败 5 项：预算默认、宿主合同、完整续读/截止提示、排序。后续去除 fixture 重复导入；最终定向模块与旧模块/authoring service 共 35 项通过。
- 前端 run-contract 27 项、skill-builder 38 项（14 + 4 + 20）通过；`tsc --noEmit --incremental false` 通过。
- 平台离线验收：`TEST_PG_DSN=.../orgfix_acc_test PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python PYTHONPYCACHEPREFIX=/tmp/pycache-orgfix bash scripts/acceptance/run_platform_acceptance.sh`：404 项，失败 0、错误 0、跳过 0。

最终全量：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgfix_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
PYTHONPYCACHEPREFIX=/tmp/pycache-orgfix bash scripts/test-all.sh
```

- 后端：13,158 项，598.060 秒，`OK (skipped=114)`；失败 0、错误 0。跳过项不算通过。
- HMAC proxy：3 项全过。整个脚本退出 0。
- 最终平台验收：404 项，52.410 秒，失败 0、错误 0、跳过 0；脚本退出 0。
- 第一轮全量在补齐最终 trace 断言后被停止，未计为通过；最终完整运行复用同一个 `orgfix_full_test`，未换库回避问题。
- 全量前后 tracked patch SHA-1 均为 `2cb786362472a3944389bee097cacb45ac5af236`，代码没有漂移。新测试已在最终全量中执行，6 项均通过；`git diff --check` 通过。
- 原始测试日志保留在 `/tmp/orgfix-full-final.log`、`/tmp/orgfix-acceptance-final.log`、`/tmp/orgfix-final-focused.log`、`/tmp/orgfix-frontend.log`、`/tmp/orgfix-skill-builder.log`、`/tmp/orgfix-tsc.log`。

## 清理与交付

- `orgfix_acc_test`、`orgfix_full_test` 是本次创建的数据库，均已 DROP；没有删除其他既存测试库。
- `/tmp/pycache-orgfix` 已删除；测试临时借用的 frontend/node_modules 链接已移除，原 node_modules 未修改。
- 业务版本保留原 10 步/120 秒策略；本次没有业务库写入或版本迁移。服务未重启，无真实模型调用，无 commit/push。
- 修改均留在当前工作树，供后续 review/commit；原有 `.codex-out/` 保留。

