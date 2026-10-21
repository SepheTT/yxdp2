# 普通对话上传文件分析修复交付记录

分支：`fix/chat-file-analysis`。开发开始时 `HEAD` 与本地 `origin/main` 相同；只有用户提供的规格文件未跟踪。已通读规格全部锚点，未读取 `.env` 或密钥文件，未调用真实模型、推送、合并、部署或改动运行服务。

## 规格落实与改动文件

| 规格 | 落实位置与原因 |
| --- | --- |
| A：当前轮与 native 续接轮文件进入 `/input` | `backend/app/services/agent_default_tool_executor_service.py:_stage_runtime_inputs/_dispatch` 从冻结的 `runtime_file_ids` 解析输入，复用技能的 `_resolve_runtime_files`（可见性、存储解析及其限制）和 `_stage_file_list`（原文件名、同名去重、路径保护）。使用该 run 的 workspace，沙箱沿用既有 `/input:ro` / `--bindmount_ro` 挂载。未引入第二套权限、文件解析或大小策略。 |
| A：模型知道文件位置 | `backend/app/services/agent_runtime_chat_adapter.py:_default_agent_chat_prepare_body` 告知 `/input`、只读和 `list_files`；executor 的工具上下文和工具回执附带 `sandbox_input_files` 文件 ID/实际路径清单。 |
| A：幂等、不可读警告 | executor 使用 workspace 外于 `/input` 的清单与文件锁防止同 run 重复/并发拷贝。解析/暂存失败返回明确 warning，阻止该次工具在不完整文件集上执行。`backend/app/services/general_agent_runtime_service.py:_stage_file_list` 为缺失文件补 `_stage_error`，保留技能原有行为，由普通对话调用方检查。 |
| B：重试 native 决定与上下文 | `frontend/src/components/chat/ChatView.tsx:handleRetry/experimental_prepareRequestBody` 发送原用户消息标识 `retry_source_message_id` 和新请求 ID；`backend/app/schemas/chat.py` 接收字段；`backend/app/api/v1/chat.py` 纳入幂等身份，避免重新继承附件/选默认能力；`agent_runtime_chat_adapter.py:accept_turn` 校验同会话、原文相同、源轮终态，从持久化上下文恢复原请求、文件、kb_scope、answer_mode、selection_source_turn_id 与 native 标志。兼容实时 UI 的 client message ID 和历史消息的持久化 ID。 |
| B：为什么选服务端恢复 | 前端只指定重试哪条消息，不复制 native 决定或冻结资料。刷新后仍可恢复，而且不重新消费已经使用的选择卡。新请求 ID 允许真正重新执行，网络重放仍复用同一接受记录。普通重试同步沿用源轮资料，避免重试被环境中的新附件/默认能力改变。 |
| C1：模型参考使用原请求 | `backend/app/services/chat_model_reference_service.py:reference_sources` 优先取持久化 `execution_request`，为空时才取用户消息。 |
| C2：执行依据进入核验与父任务续接 | `backend/app/services/agent_controlled_excerpt_tool_service.py:sandbox_execution_results/composable_completion_preflight_context` 只投影本轮文件绑定、成功且已提交的执行回执；`backend/app/services/agent_composable_parent_boundary_service.py:attach/execute` 将记录纳入签名边界，允许文件计算在资料任务结束后继续生成普通正文；`agent-runtime/src/runtime/isolated-review-context.ts` 的父任务和收尾核验提示允许有执行依据的文件计算，明确知识检索未命中不否定该结果。仍需正常语义核验与引用审计，执行成功或存在附件本身不能批准答案。 |
| C2：保留追溯 | 复用现有 invocation / receipt 持久化与 finalizer 的 `tool_receipt_refs`；核验上下文保留执行 ID、回执 ID、文件路径、命令和输出。没有增加新的追溯协议或修改 finalizer 的发布门禁。 |

测试文件：

- 新增 `backend/tests/unit/test_chat_file_analysis.py`：当前/恢复附件、原文件名、幂等、不可读/磁盘缺失警告、native 重试恢复、无效源拒绝、原请求与文件路径提示、执行回执进入核验、资料未命中仍保留已批准计算答案、失败/未绑定执行不成为依据。
- `backend/tests/unit/test_agent_default_policy.py`：原有 executor 隔离测试补暂存 mock。
- `backend/tests/unit/test_chat_model_reference_pg.py`：临时表补冻结上下文字段，增加 native 续接模型参考原请求测试。
- `backend/tests/unit/test_composable_parent_boundary.py`：v1/v2 父边界均覆盖文件计算在资料未命中后续接，保留原有闭合资料目标不可重开的测试。
- `frontend/src/components/chat/ChatView.first-send.dom.test.tsx`：真实 ChatView 点击重试，验证源消息标识、请求 ID 更新、续接文本保留。
- `agent-runtime/src/test/isolated-review-context.test.ts`：实际隔离核验投影保留执行回执与文件计算规则。

## 验证命令与结果

后端工作目录为本 worktree 的 `backend`。标准命令：

```sh
PYTHONPYCACHEPREFIX=/tmp/pycache-chatfile PYTHONPATH=.:.. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_chat_file_analysis -v
```

结果：测试发现阶段即被沙箱拦住，测试引导创建隔离 Redis 时 `socket.bind(('127.0.0.1', 0))` 报 `PermissionError: [Errno 1] Operation not permitted`，尚未执行测试。未改测试基础设施来绕过标准流程。

补充 mock 单元测试使用下面命令，仅跳过基础设施引导，显式启用测试模式以禁止读取 `.env`。此命令不能替代标准基础设施/真实运行验收：

```sh
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/pycache-chatfile PYTHONPATH=.:.. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c 'import builtins, tempfile, os; builtins._yxdp2_test_bootstrap_done=True; builtins._yxdp2_test_isolated=True; os.environ["STORAGE_ROOT"]=tempfile.mkdtemp(prefix="chatfile-unit-"); import unittest; unittest.main(module=None, argv=["unittest", "backend.tests.unit.test_chat_file_analysis", "backend.tests.unit.test_agent_runtime_phase6_chat_adapter", "backend.tests.unit.test_agent_runtime_phase6_host_policy", "backend.tests.unit.test_agent_default_policy", "backend.tests.unit.test_default_agent_capability_decision", "backend.tests.unit.test_agent_default_finalizer_service", "backend.tests.unit.test_chat_model_reference", "backend.tests.unit.test_agent_composable_qfo_integration", "backend.tests.unit.test_composable_parent_boundary", "backend.tests.unit.test_deep_agent_runtime.TestStagedDirManagement", "backend.tests.unit.test_chat.TestChatRuntimeFiles", "-v"])'
```

结果：141 项，139 通过，1 error、1 failure。两项未通过均需 PostgreSQL，而沙箱拒绝本地 TCP：

- `test_agent_runtime_phase6_chat_adapter...test_projection_error_streams_terminal_metadata_without_assistant_text`：`PoolTimeout`，连接 `127.0.0.1:5432` 被拒绝。
- `test_agent_runtime_phase6_host_policy...test_host_api_rejects_non_object_state_and_invalid_finalizer_contract`：因连接不可用得到 503，测试期望 422。

不改动这两项既有测试。新增非 PG 测试均通过。日志：`/tmp/chatfile-backend-final.log`。

前端工作目录为本 worktree 的 `frontend`，复用主 checkout 已安装的 node_modules（worktree 内的忽略软链接）：

```sh
npx tsc --noEmit
npm run test:chat-pi-runtime
npx tsx src/components/chat/ChatView.first-send.dom.test.tsx
npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
```

`tsc` 通过。三个测试命令被 `tsx` 的 IPC server `listen EPERM` 拦住，改用同一 loader 无 CLI IPC 的入口执行以下七个测试文件，均通过：

```sh
node --import tsx src/components/chat/first-turn.test.ts
node --import tsx src/components/chat/PiChatExecutionRail.skipped.dom.test.tsx
node --import tsx src/lib/chat-pi-runtime.test.ts
node --import tsx src/components/chat/ChatView.pi-runtime.dom.test.tsx
node --import tsx src/components/chat/ChatView.skill-menu.dom.test.tsx
node --import tsx src/components/chat/ChatView.first-send.dom.test.tsx
node --import tsx src/components/chat/ChatView.capabilitySelection.test.ts
```

Node 运行时工作目录为本 worktree 的 `agent-runtime`：

```sh
npx tsc --noEmit
npx tsc --outDir .chatfile-test-dist --incremental false
node --test .chatfile-test-dist/test/isolated-review-context.test.js
```

类型检查、编译通过，63 项测试全部通过。仅本次生成的 `.chatfile-test-dist` 已移除，未改既有 dist。`git diff --check` 通过。

## 偏离与待本机验收

规格 C2 要求的“修 A 后先真实模型实测，再决定是否修收尾”未完成。原因：当前沙箱拒绝本地服务端口且禁止读取模型配置/密钥，不能执行原会话、真实模型和真实沙箱的端到端复现。没有把 mock 判定或宿主文件拷贝测试宣称为真实模型实测。

补充的修复前测试实际复现了核验上下文缺少 `sandbox_execution_results`（KeyError）；代码也明确表明旧核验只允许用户消息中的计算，而父任务闭合后不能沿相同请求生成文件答案。因此对 C2 做了上述最小上下文与提示修复。它仍需要本机真实验收，不能据此声称原 60 张处方 xlsx 已成功完成统计。

本机请按标准命令重跑上述后端模块，并加跑 `backend.tests.integration.test_agent_runtime_phase6_pg`，以及 `YXDP2_MODEL_REFERENCE_PG_TEST=1` 下的 `backend.tests.unit.test_chat_model_reference_pg`。然后在资料问答/增强核验模式分别上传合成数据文件、native 续接、失败重试，核对 `/input` 文件、原请求/范围、执行回执和最终统计答案。真实验收前状态：**NOT READY**。

另外，仓库优先指南引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在此基线不存在；未据此补造文档或扩展范围。用户提供的未跟踪规格文件保留原样，不纳入实现提交。
