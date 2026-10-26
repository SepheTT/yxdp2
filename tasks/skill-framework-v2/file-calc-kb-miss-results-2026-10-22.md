# 上传文件计算在资料库未命中时的交付修复（2026-10-22）

目标：本轮合格沙箱执行回执存在，且资料任务完成但无发布时，保留原候选回答并追加宿主固定说明；模型原 `uncertain` / `required` 判定不变。验证以原故障的 `execute_command → 资料任务无发布 → completion_review → finalizer` 链路为准。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-filecalc`；分支：`fix/file-calc-keep-on-kb-miss`；实现基线：`80ff1cb5c939bab482a81a7ee5326cad060c30da`（开始时 HEAD 与 origin/main 相同）。

## 改动与规格对应

| 规格要求 | 落实位置 |
| --- | --- |
| 宿主判断，复用现有成功、已提交、exit 0、本轮文件回执过滤 | `backend/app/services/agent_controlled_excerpt_tool_service.py:278` 的 `sandbox_file_calculation_receipts` 复用未改动的 `sandbox_execution_results`；`:624` 按当前 run / attempt 读取完整因果顺序回执，包含 execute_command；`:562` 起只在 completed_qfo=unpublished 时交付 |
| 原候选 + 宿主固定说明 | 同文件 `:141` 固定 delivery_basis 与说明；`:571` 起组装输出，不调用模型生成说明 |
| 不把 uncertain / required 改为 not_required | 同文件 completion_preflight 和 `_host_state` 保留原判定，新增 `delivery_basis=sandbox_file_calculation`、`execution_receipts=[{invocation_id, receipt_id}]`；重算宿主状态哈希 |
| finalizer 独立校验候选哈希、候选+说明、合格执行回执和无发布 | `backend/app/services/agent_default_finalizer_service.py:1055` 起重新读取本轮权威回执，核对引用 ID 集合、资料完成状态、模型判定、固定说明、输出和请求一致性、原候选哈希；沿用发布快照哈希检查及已有资料结果校验 |
| 交付记录可追溯 | 同文件 `:1152` 起将 delivery_basis、原候选哈希、模型判定、执行 invocation_id / receipt_id 和发布快照哈希写入 `artifact_projection_json.sandbox_file_calculation`；现有 finalization receipt 的 `tool_receipt_refs` 仍包含全部执行回执 |
| Node / Python 完整链路一致 | `agent-runtime/src/runtime/manual-drive-adapter.ts:1088` 仅对新 delivery_basis 保留终止 output 的全部空白，避免 Node trim 破坏原候选哈希；Python 从精确后缀恢复原候选再校验 |
| 已有发布与固定文档不变 | 新回执投影排除 BINDING_KEY 及本轮任何 published 结果；completion_review 的 published 路径保持原返回；finalizer 沿用固定文档拒绝候选规则 |
| 枚举及入库约束 | 复用 `COMPOSABLE_COMPLETION_TERMINAL_REASON` 和现有 `default_agent_composable_ordinary_v2`；新审计类型为 delivery_basis。已核对 database_pg.py 的两处 CHECK、assistant-finalization-receipt.schema.json、Node gateway 的联合类型及解析器，无新增枚举值，无需迁移或修改这些文件 |
| 通用规则 | 没有 PPI、表格、处方或文件格式专用分支 |

固定说明为：

> 以上统计由对上传文件运行代码得出，执行记录见“执行过程”。资料库中未找到可引用原文，文中解释和建议未经资料核对，请人工核对。

测试新增文件：

- `backend/tests/unit/test_file_calc_kb_miss.py`：7 项测试，含 uncertain / required 正向、无发布结果对象、无效/跨轮回执、未完成资料任务、因果读取绑定、已有发布/固定文档不变、finalizer 篡改/缺回执/有发布拒绝等子场景。
- `agent-runtime/src/test/file-calc-kb-miss.test.ts`：实际内存 Harness 终止工具 → finalizer → 最终 assistant/终止记录，验证含首尾空白的输出及执行引用原样传递。finalizer 和 completion 校验器使用固定替身，不代表真实数据库或模型实测。

规格文件在任务开始时已暂存，本次未修改其内容。

## 验证命令与结果

### 标准后端入口：被沙箱阻止，未执行测试

在 worktree 的 `backend/` 执行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache-filecalc PYTHONPATH=.:.. \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_file_calc_kb_miss \
  backend.tests.unit.test_agent_composable_qfo_integration \
  backend.tests.unit.test_agent_composable_completion_loop \
  backend.tests.unit.test_document_composable_closeout \
  backend.tests.unit.test_composable_parent_boundary \
  backend.tests.unit.test_agent_default_finalizer_service \
  backend.tests.unit.test_chat_file_analysis
```

退出 1。测试包在 `tests/support/test_env.py → isolated_redis.py:74` 调用 `sock.bind(("127.0.0.1", 0))` 时抛出 `PermissionError: [Errno 1] Operation not permitted`。属于沙箱端口权限，尚未进入测试方法；需要用户在本机按上述命令重跑。未启动或重启本机应用服务。

### 无基础设施的后端单元补充验证：103 项通过

同在 `backend/`，仅本次解释器内跳过 Redis / PostgreSQL 引导，并禁止网络连接；未修改仓库测试引导或生产代码：

```bash
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPYCACHEPREFIX=/tmp/pycache-filecalc PYTHONPATH=.:.. \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python - <<'PY'
import builtins
import socket
import unittest
from unittest.mock import patch
builtins._yxdp2_test_bootstrap_done = True
builtins._yxdp2_test_isolated = True
builtins._yxdp2_test_mode = True
modules = ['test_file_calc_kb_miss', 'test_agent_composable_qfo_integration', 'test_agent_composable_completion_loop', 'test_document_composable_closeout', 'test_composable_parent_boundary', 'test_agent_default_finalizer_service', 'test_chat_file_analysis']
with patch.object(socket.socket, 'connect', side_effect=AssertionError('sandbox unit runner forbids network')):
    suite = unittest.defaultTestLoader.loadTestsFromNames(['backend.tests.unit.' + name for name in modules])
    result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(not result.wasSuccessful())
PY
```

退出 0，`Ran 103 tests ... OK`。含规格点名的六个回归模块和新增模块。这证明固定输入下的生产函数行为，不代表标准数据库初始化、真实模型或原线上会话已复测。

### agent-runtime：tsc 与 83 项相关测试通过

在 worktree 的 `agent-runtime/`，先建立用户允许的 node_modules 软链；使用独立编译目录，未覆盖版本控制中的 dist：

```bash
ln -s /Users/ryan/Documents/dev/vscodeprjs/yxdp2/agent-runtime/node_modules node_modules
node_modules/.bin/tsc -p tsconfig.json --noEmit
node_modules/.bin/tsc -p tsconfig.json --outDir .filecalc-test-dist
YXDP2_TEST_MODE=1 node --test \
  .filecalc-test-dist/test/file-calc-kb-miss.test.js \
  .filecalc-test-dist/test/manual-drive-adapter.test.js \
  .filecalc-test-dist/test/enhanced-source-task-settlement.test.js \
  .filecalc-test-dist/test/isolated-review-context.test.js \
  .filecalc-test-dist/test/python-tool-gateway.test.js
```

均退出 0；83 pass，0 fail，0 skip。独立编译目录在验证后清理，node_modules 软链保留作本地依赖，不纳入提交。

`git diff --check` 通过。

## 边界与偏离

- 功能规格无偏离。已有合格资料发布的情况本次保持现状：仍交付既有受控资料结果，不启用文件计算兜底；用户绑定固定文档（BINDING_KEY）同样保持现状。
- 未新增 terminal_reason / finalization_kind，原因是现有 completion preflight 终止和 ordinary finalization 已能承载新结果；新增的宿主 delivery_basis 及执行 ID 提供明确审计区分。
- 验证方式有环境偏离：标准后端入口受沙箱限制，增加了上述无基础设施补充执行，不能替代本机标准入口重跑；未复现真实服务/原会话，未发起模型调用。
- 开始时按优先文档引用查找 `tasks/skill-framework-v2/goal-2026-10-16.md`，本 worktree 中不存在；已阅读当前 AGENTS.md、00_READ_FIRST_FOR_CODER_CLAUDE.md、任务规格全部锚点及实际链路，以本任务已批准规格为准。
- Now：宿主交付与 finalizer 审计校验、Node 原文传递、相应固定回归。Later：本机标准后端命令重跑。Not needed：新增服务、迁移、提示词改写或其他运行时改造。
- 未读取或打印 .env/密钥文件，未选择或调用禁用模型，未推送、合并、部署或重启服务。

## 提交状态

已尝试按授权执行 `git add → git diff --cached --check → git commit`，但首个 git add 即退出 128：

```text
fatal: Unable to create '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-filecalc/index.lock': Operation not permitted
```

Git 元数据实际在主仓目录，超出当前沙箱可写根；本环境不允许申请提权。未绕过权限、未改写主仓 Git 元数据，**未生成提交**。开始时已暂存的规格仍保持原状，其余变更留在 worktree。

用户可在本机 worktree 根目录执行：

```bash
git add -- backend/app/services/agent_controlled_excerpt_tool_service.py \
  backend/app/services/agent_default_finalizer_service.py \
  backend/tests/unit/test_file_calc_kb_miss.py \
  agent-runtime/src/runtime/manual-drive-adapter.ts \
  agent-runtime/src/test/file-calc-kb-miss.test.ts \
  tasks/skill-framework-v2/file-calc-kb-miss-spec-2026-10-22.md \
  tasks/skill-framework-v2/file-calc-kb-miss-results-2026-10-22.md
git diff --cached --check
git commit -m "fix: preserve file calculations after knowledge source miss"
```
