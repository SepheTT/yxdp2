# 文件计算任意收尾路径：实施结果（2026-10-22）

工作区：`yxdp2-wt-filecalc2`；分支：`fix/file-calc-any-terminal`；基线：`origin/main 4bd013bea`。

目标：本 attempt 没有合格资料发布、有绑定本轮文件的成功沙箱回执、有宿主持久化且哈希一致的最近预检候选时，所有 composable 收尾路径统一交付候选和固定说明，保留父边界未完成说明。

## 改动文件与规格落实

| 文件 | 落实内容 |
| --- | --- |
| `backend/app/services/agent_default_finalizer_service.py:1034` | 旧 `sandbox_file_calculation_approved` 回执也进入统一恢复规则，不再从其 output 或 approval 元数据授权普通候选。统一规则先于普通候选 output 比对，避免 Node trim 破坏已持久化候选的空白；其他普通回答的 not_required 预检校验保持原有语义。 |
| `backend/app/services/agent_default_finalizer_service.py:1096` | 发布校验后统一判断，复用 `sandbox_file_calculation_receipts` / `sandbox_execution_results`；按 run_id + attempt_id 查询最近一次 `composable_completion_preflight`，验证非空 candidate_text 的 SHA-256。最近候选不合法时不回退更早候选，也不采纳 finalization request 的自由文本。 |
| `backend/app/services/agent_default_finalizer_service.py:1151` | 原样交付持久化候选（保留空白）+ `SANDBOX_FILE_CALCULATION_NOTICE` + parent_unfinished_status；projection 记录 delivery_basis、执行 invocation/receipt ID、候选哈希、source_round、terminal_reason、parent_decision、原 evidence_requirement（若终止回执存在）、发布快照哈希。复用 `default_agent_composable_ordinary_v2`。 |
| `backend/app/services/agent_controlled_excerpt_tool_service.py:571` | 删除 #1110 completion_review 专用文件计算交付分支；required/uncertain 保持原判决，收尾交回 finalizer，不重写为 not_required。 |
| `backend/app/services/agent_completion_service.py:197` | 已验证的 sandbox 交付沿用宿主资料收尾的 open-task 豁免。核对固定说明、候选/整段哈希、执行回执引用和权威终止回执；普通回答不因此获得豁免，不伪造任务完成状态。 |
| `agent-runtime/src/runtime/manual-drive-adapter.ts:1087` | 删除旧 sandbox 专用 output 传递；所有新空输出终止路径交给 Python 恢复候选，Node 提交 Python 最终文本。 |
| `backend/tests/unit/test_file_calc_kb_miss.py` | 保留 #1110 交付语义；增加真实 parent attach/execute 的 deliver(kind none)、uncertain、容量保留收尾，旧批准回执，最近候选、跨 attempt/run、哈希错误、无候选、无回执/失败/外轮文件、合格发布、固定文档、完成门禁正负例。工具与 finalizer 的持久化读写边界使用 mock。 |
| `backend/tests/integration/test_agent_runtime_phase6_pg.py:1884` | 新增两个 PG 集成用例：真实存储候选和回执，父边界 deliver/uncertain 的空输出恢复，排除其他 attempt 的更晚候选，最终消息与 completion 校验，任务仍为 pending。已编译，因沙箱限制未实际执行。 |
| `agent-runtime/src/test/file-calc-kb-miss.test.ts` | 三条 Node 测试：evidence_unavailable、parent deliver、parent uncertain 的空工具输出进入 finalizer，恢复文本原样成为最终 assistant，并形成成功终态（Python finalizer/verification 为 mock）。 |

通读链路：预检 API 持久化 → completion_review 的 token/候选校验 → QFO 本地结束 → parent attach/execute/_terminal（含容量限制）→ Node receipt reconcile/finalize/ensureHostFinalAssistant → Python finalizer → verify_completion/open-task 门禁 → Node terminal。未修改 skill、模型路由、基础设施或 UI。

## 测试命令与结果

### 正式后端回归：沙箱阻塞，未执行用例

从本 worktree 的 `backend/` 执行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache-filecalc2 PYTHONPATH=.:.. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_file_calc_kb_miss \
  tests.unit.test_agent_composable_qfo_integration \
  tests.unit.test_agent_composable_completion_loop \
  tests.unit.test_document_composable_closeout \
  tests.unit.test_composable_parent_boundary \
  tests.unit.test_agent_default_finalizer_service \
  tests.unit.test_chat_file_analysis \
  tests.integration.test_agent_runtime_phase6_pg
```

结果：测试包初始化即失败。`tests/support/test_env.py` 启动私有 Redis，`isolated_redis.py:74` 的 `sock.bind(("127.0.0.1", 0))` 抛出 `PermissionError: [Errno 1] Operation not permitted`。尚未进入用例或 PostgreSQL 初始化，不能声明正式后端回归通过。单独运行 `tests.unit.test_file_calc_kb_miss` 同样被阻塞。

### 补充离线验证：38 项通过

从 `backend/`：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache-filecalc2 PYTHONPATH=.:.. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/filecalc2-offline.py
```

临时脚本使用 `runpy.run_path` 直接装载 `test_file_calc_kb_miss.py`（13 项）、`test_agent_default_finalizer_service.py`（18 项）、`test_chat_file_analysis.py`（7 项）中的 TestCase 并由 unittest runner 执行，未运行测试包的 DB/Redis bootstrap。设置 `YXDP2_TEST_MODE=1`（禁止加载 .env）、mock 模型、关闭 registry、合成 JWT_SECRET、临时 STORAGE_ROOT；将 socket connect/connect_ex 替换为直接拒绝函数。38 项均通过。这只证明构造回执与 mock 持久化边界下的行为，不替代正式回归、真实 PG 或实测模型证据。

### Node：tsc 通过；6 个相关文件共 92 项通过

从 `agent-runtime/`：

```bash
./node_modules/.bin/tsc -p tsconfig.json --noEmit
./node_modules/.bin/tsc -p tsconfig.json
node --test dist/test/file-calc-kb-miss.test.js \
  dist/test/enhanced-source-task-settlement.test.js \
  dist/test/deep-retrieval-deadline-closeout.test.js \
  dist/test/terminal-input-budget.test.js
node --test dist/test/isolated-review-context.test.js dist/test/manual-drive-adapter.test.js
```

结果：第一组 12/12；第二组 80/80。最后仅调整测试循环排版后重跑 tsc（noEmit + 编译）与 file-calc-kb-miss，3/3 通过。沿用工作区已有的主仓 node_modules 软链。编译带出的与本次修改无关的 tracked dist 差异和新生成的测试 dist 文件已清除，未提交它们。

### 静态检查

worktree 根目录：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache-filecalc2 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m py_compile \
  backend/app/services/agent_default_finalizer_service.py \
  backend/app/services/agent_controlled_excerpt_tool_service.py \
  backend/app/services/agent_completion_service.py \
  backend/tests/unit/test_file_calc_kb_miss.py \
  backend/tests/integration/test_agent_runtime_phase6_pg.py
git diff --check
```

结果：通过。

## 规格解释、偏离与限制

- 现有 `guarded_publications` 同时装合格发布和 `no_qualified_excerpt` 等状态对象，不能机械要求该数组为空。统一规则判断“没有 status=published 的合格发布”，同时复用现有回执函数的无发布/非固定文档限制；保留 #1110 中“无合格原文状态对象不得替换计算结果”的测试语义。有合格发布或 BINDING_KEY 时原逻辑不变。
- completion service 的窄改动用于闭合交付链路：父边界终止不再给予模型更新 task list 的回合，新 finalization_kind 仍为 ordinary，原 open-task 豁免只认 evidence；若不处理，最终文本虽恢复仍可能被 completion 门禁阻断。仅对已持久化 sandbox 交付核对后适用，未扩大普通回答的豁免。
- 未新增 finalization_kind，DB CHECK、JSON schema、TS 联合类型无需变动。未新增业务专用分支，未改模型 evidence_requirement。
- 未进行真实用户会话重放、模型调用、服务重启或部署。正式后端套件和新增 PG 用例需在本机重跑；本报告不把离线验证称为真实集成通过。
- 优先文档提到的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在此基线不存在；已读当前 AGENTS.md、开发指南及本任务完整规格，按明确规格实施。

## 提交

仅在当前分支提交上述 7 个代码/测试文件、本结果文档和用户提供的任务规格（原样纳入）；不推送、不合并、不部署。

```bash
git commit -m "fix: preserve file calculations across composable closeouts"
```

commit ID 与提交后工作区状态见最终汇报。
