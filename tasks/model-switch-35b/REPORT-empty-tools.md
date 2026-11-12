# 空工具请求兼容性修复

## 范围与结论

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-toolchoice`。
- 分支：`fix/empty-tools-no-tool-choice`；开始时工作区干净，`HEAD = origin/main = f88b44c2e241283e0d15bfdd29a7f075e03f3cda`。
- 目标：`chat_tools_exact(tools=[])` 的 HTTP JSON 请求体同时省略 `tools`、`tool_choice`；非空工具请求保持原样。
- 已读取本机原始收据 `~/.yxdp2/ops/verify-35b-20261112/REPORT.md` 及 `r2/default-qualification-2.json`。两次 HTTP 400 观察均为 `tools_count=0`、`tool_choice=auto`，供应商错误为 `When using tool_choice, tools must be set`。
- 只改本工作区代码与测试；未连接测试机、部署、改资格脚本/题目/闸门、提交或推送。主仓生产文件未改。

## 请求组装点清单

全目录搜索命令（包含 Python、TypeScript、契约及测试命中）：

    rg -n -i 'tool.?choice' backend/app agent-runtime/src
    rg -n 'tool_choice|toolChoice|chat/completions|chat\.completions\.create|responses\.create' backend/app agent-runtime/src --glob '!**/test/**' --glob '!**/contracts/**'

下表行号为修复后的代码；未改文件仍是原行号。

| 位置 | 核对结果 | 操作 |
| --- | --- | --- |
| `backend/app/llm/client.py:581-591`，`LLMClient.chat_tools_exact` | 原来无条件写入两键，空工具请求触发网关 400。现在两键一起放入 `if tools`。位置仍在 seed 和模型请求选项之前，非空工具的键顺序保持原样。 | **唯一生产修改点** |
| `backend/app/llm/client.py:1060-1080`，`_remote_response`（原 `1071`） | 已在 `if tools` 中写入 `tools` 和 `tool_choice`。有响应 schema 时先追加一个真实输出工具，即使 `allowed_tools=[]`，最终工具仍非空；无工具且无 schema 时两键都不写。 | 不改 |
| `backend/app/llm/chat_stream.py:193-197`，`_build_payload` | `if tools` 同时保护两键及 `parallel_tool_calls`。`:241` 只是传参，`:331` 是观察参数白名单。 | 不改 |
| `backend/app/services/general_task_service.py:4940-4944` | `if tools` 同时保护两键及流式选项。 | 不改 |
| `backend/app/services/tool_loop_budget.py:207-209`，`ToolLoopBudget.payload` | 预算估算用 payload，非实际发送；仍已由 `if tools` 保护。 | 不改 |
| `backend/app/services/document_rag_answerability_runtime.py:239-275`，`_transport_payload` | native JSON schema 分支不带两键；工具分支在同一个字典中创建固定的单个输出工具和定向 `tool_choice`，工具不可能为空。 | 不改 |
| `backend/app/llm/registry_runtime.py:675-685`，`_post_chat_completion_to_target` | 基础 payload 不创建两键，只合并调用方 `extra_payload`。搜索全部现有调用方，只有上一个文档判定工具分支提供 `tool_choice`，且始终配非空工具；其他调用方仅传 top_p/思考选项。 | 不改 |
| `backend/app/services/patient_record_sourceqa_enhanced.py:202-231,286-287` | `_output_tool(role)` 对合法 role 始终返回单个输出工具；非法 role 抛错。传入的定向 `tool_choice` 与该工具配对，最终还经过流式 `_build_payload`。 | 不改 |
| `backend/app/services/agent_model_gateway_service.py:451,521` | 分别为容量预检和流式发送传递内部 `toolChoice`；最终均进入已正确判断的 `_build_payload`，空工具时不写两键。 | 不改 |
| `backend/app/services/agent_model_gateway_service.py:504` | 评估 capture 的应用分派参数记录，非供应商 HTTP payload。原始 HTTP 观察另外记录，不混为一谈。 | 不改 |
| `agent-runtime/src/providers/yxdp-python-gateway.ts:169-187,216-223` | 内部网关 options 仅在调用方提供值时转发 `toolChoice`，不是发给供应商的 `tool_choice`；下游 Python `_build_payload` 根据最终工具列表过滤。 | 不改 |
| `agent-runtime/src/runtime/isolated-review-context.ts:110,125` | 父边界判定固定同时创建单个 `document_source_quote` 工具和 `toolChoice=auto`。 | 不改 |
| `agent-runtime/src/runtime/isolated-review-context.ts:983,1031` | 完成预检固定携带 `[tool]` 和 `toolChoice=auto`。 | 不改 |
| `agent-runtime/src/runtime/isolated-review-context.ts:1264-1282` | JSON 审核分支令 tools 为空，构造的 `reviewOptions` 删除 `toolChoice`、`parallelToolCalls`；其他审核分支工具为 `[tool]`。最终供应商请求还有 Python 判断。 | 不改 |
| `backend/app/contracts/agent-runtime/v1/model-gateway-request.schema.json:81`、`agent-runtime/src/test/` 命中 | 契约枚举及测试输入/断言，不是供应商请求组装点。 | 不改 |

结论：未发现第二个会向供应商发送空工具列表和 `tool_choice` 的现行请求组装点；无需改变内部网关协议、全局传输策略或其他运行时。

## Diff 摘要

- `backend/app/llm/client.py`：将原有两键移入 `if tools`，不改变重试、路由、思考模式或生成参数。
- `backend/tests/unit/test_llm_client_determinism.py:111`：在现有 unittest 文件补一条测试，分空/非空工具两个 subtest；使用真实 httpx 序列化和 MockTransport 捕获最终 HTTP 请求体，空工具检查两键均不存在，非空工具逐字节比较修复前已验证的冻结 JSON（含中文、seed、思考参数和键顺序）。不访问真实供应商。
- 本报告为交还 Claude 的审查依据；没有创建提交。回退只需撤销上述 `client.py` 条件变更及对应新增测试。

## 本机验证

工作区不自带 venv，命令使用主仓已有解释器，但测试包初始化会将本工作区的 backend 放到导入路径首位。

### 修改前复现

原样命令：

    set -o pipefail
    PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -B -m unittest backend.tests.unit.test_llm_client_determinism.TestLLMClientDeterminism.test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes -v 2>&1 | tee /tmp/yxdp2-empty-tools-red.log

结果行（exit 1）：

    test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes (backend.tests.unit.test_llm_client_determinism.TestLLMClientDeterminism.test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes) (has_tools=False) ... FAIL
    Ran 1 test in 0.039s
    FAILED (failures=1)

只有空工具 subtest 失败；非空工具请求体已经与冻结字节一致，证明该冻结样本匹配修改前行为。

### 修复后相关单测

原样命令：

    set -o pipefail
    PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -B -m unittest backend.tests.unit.test_llm_client_determinism backend.tests.unit.test_authoring_analysis_transport backend.tests.unit.test_agent_model_stream -v 2>&1 | tee /tmp/yxdp2-empty-tools-unit.log

结果行（exit 0）：

    test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes (backend.tests.unit.test_llm_client_determinism.TestLLMClientDeterminism.test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes) ... ok
    Ran 40 tests in 0.097s
    OK

### 受影响选测

首次命令：

    set -o pipefail
    scripts/dev/test-affected.sh 2>&1 | tee /tmp/yxdp2-empty-tools-affected.log

结果行：

    选择：后端 1040 个模块，前端 0 条命令；受影响 + 冒烟；原因见 /Users/ryan/.yxdp2/logs/tests/20261112-161403-affected-c68c40/selection.json

新工作区缺少前端 `node_modules/.bin/tsx`，出现 DOM 与集成测试环境错误。发现后中断本轮（exit 130），不计通过。隔离通道出现的 `parent_run_id` 缺失与 `batch_report_service.py:85` 失败，均与既有 `scripts/dev/test_quarantine.json` 一致。

仅在本工作区建立被 git 忽略的现有本机依赖软链接（前端与 Node runtime 各一个），未修改主仓依赖或生产文件。随后重新执行原选测：

    set -o pipefail
    scripts/dev/test-affected.sh 2>&1 | tee /tmp/yxdp2-empty-tools-affected-with-deps.log

结果行（exit 0）：

    选择：后端 1040 个模块，前端 0 条命令；受影响 + 冒烟；原因见 /Users/ryan/.yxdp2/logs/tests/20261112-161617-affected-8435af/selection.json
    后端有效项：{'passed': 14256, 'skipped': 119}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 612.903 秒；PASS；/Users/ryan/.yxdp2/logs/tests/20261112-161617-affected-8435af/summary.json

独立读取 `summary.json`：`successful=true`、`backend_only=false`、`failures=[]`、`problems=[]`、`cleanup_errors=[]`。另外记录 9 个 subtest skip；以上 119 是测试项 skip，不冒充通过。

四项既有隔离测试全部实际执行：

| 测试 | 实际结果 | 与隔离清单比较 |
| --- | --- | --- |
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | error：`SimpleNamespace` 缺 `parent_run_id` | 原有签名一致 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | failed：`services/batch_report_service.py:85` | 原有签名一致 |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | passed | 本轮通过，不擅自移出隔离 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | passed | 本轮通过，不擅自移出隔离 |

没有新增或变型失败；未登记新豁免，未改隔离清单。首次中断留下的 5 个本轮专属测试数据库已逐个确认无连接，再用现有 `drop_owned_database` 清理；没有强制断开连接或删除其他数据库。完整重跑的临时数据库由 runner 正常清理。

### 其他核对与边界

- `git diff --check` 交付前复核通过（exit 0，无输出）。`git diff --exit-code -- scripts/qualify_default_agent_model.py scripts/dev/test-affected.sh scripts/dev/test_quarantine.json scripts/dev/test_policy.json` 通过（exit 0，无输出）。
- 未执行真实网关资格脚本，未重问两题；本轮只证明请求格式和回归行为，不宣称 35B 资格通过。
- 检查类业务运行 0 次，自动结论率无分母，不适用。真实模型调用 0 次；供应商 token/费用 0；执行会话额度未提供，无法精确核算。

verdict: FIX_READY
