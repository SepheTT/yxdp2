# F2 实现报告

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batchtools`  
分支：`fix/batch-tool-inputs`

## 实现结果

根因是批量 inspect 未声明被调用能力的模块输入，准备界面没有可显示和预填的数据。运行侧已有 `mapping.tool_inputs` 传递链，不需改判定逻辑。

- 通用表格流程通过已有 `qualified_definition` 校验后，读取 `review_objects` 内 `judge` 节点固定的 `skill_id` / `skill_version_id`；不查询最新版。旧入口、未固定版本、非 check_runner 能力不新增字段。
- `tool_inputs` 从 `check_runner.tools.REGISTRY` 生成，只包含能力合同实际启用的模块，字段格式与 trial-inspect 相同。
- `tool_bindings_default` 优先使用固定版本的 `skill_config.tool_bindings`。配置为空时选同一能力、同一版本、`studio_eval`、`success` 的试做：优先最新 fill，无 fill 才取最新 list。仅保留启用模块的已声明输入，且绑定的逻辑列名必须在当前表头中。配置有值但过滤后为空时，不继续回退。
- 三个入口共用的 `TableReviewPrepare` 消费批量 inspect 返回值，显示原有“平台能力需要的列”，初始化映射并允许编辑。重新 inspect 使用新响应的默认值；必填校验复用原有机制。用户选列随预览、正式运行或流程测试提交。
- trial 分支仍使用原有数据与预填逻辑；未修改试做面板和 check_runner 判定逻辑。新增实现及测试不包含业务词或业务特判。

## 改动文件

1. `backend/app/api/v1/skill_runs.py`：inspect 合并模块声明和默认列。
2. `backend/app/services/table_review_tool_inputs.py`：固定版本定位、REGISTRY 声明、试做默认值查询及表头过滤。
3. `frontend/src/components/skill-run/table-review-types.ts`：增加两个可选 inspect 字段。
4. `frontend/src/components/skill-run/TableReviewPrepare.tsx`：共用准备界面消费声明、预填与既有必填校验。
5. `backend/tests/unit/test_table_review_tool_inputs.py`：7 项单测；包含配置、试做、无默认值、表头过滤、兼容性、固定版本和与 trial-inspect 格式比较。
6. `backend/tests/unit/test_table_review_tool_inputs_pg.py`：1 项真实 PostgreSQL 查询回归，使用事务临时表验证最新成功 fill/list 优先级、失败记录排除、固定版本隔离。
7. `frontend/src/components/skill-run/TableReviewToolInputs.dom.test.tsx`：7 个 DOM 场景，挂载真实运行页和流程测试台，验证预填、必填阻断、旧响应、可编辑映射提交和重新 inspect。
8. `frontend/package.json`：新 DOM 测试加入 `test:table-review`。
9. 本报告。

## 已执行验证

| 验证 | 结果 | 边界 |
| --- | --- | --- |
| 后端隔离单测：新增模块 + `test_check_runner_trial_prepare` | 12/12 通过 | 7 项新增 + 5 项既有；所有数据库读取 mock；显式禁止 socket connect/bind，不加载环境配置 |
| `npm run test:table-review` | 通过，exit 0 | 7 个测试文件；新增文件的 7 个场景全部通过 |
| `npm run test:authoring-forms` | 181/181 通过，exit 0 | 六个文件分别 14、6、8、93、54、6 项，0 失败、0 跳过 |
| `npm run build` | 通过，exit 0 | 编译、类型检查、58 个静态页面及构建追踪完成；禁止环境配置加载 |
| `git diff --check` | 通过 | 无 git 写操作 |

执行命令：

```sh
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/f2-pycache \
  backend/.venv/bin/python -m unittest backend.tests.unit.test_table_review_tool_inputs -v
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/f2-pycache \
  backend/.venv/bin/python -m unittest backend.tests.unit.test_table_review_tool_inputs_pg -v
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/f2-pycache \
  backend/.venv/bin/python /tmp/f2_unit_runner.py
cd frontend
npm_config_script_shell=/tmp/f2-npm-shell npm run test:table-review
npm_config_script_shell=/tmp/f2-npm-shell npm run test:authoring-forms
NODE_OPTIONS='--require=/tmp/f2-no-env.cjs' npm run build
```

测试启动适配均保存在 `/tmp`，未修改项目测试基础设施：

- 标准后端命令在 `tests.support.test_env` 初始化私有 Redis 时，`socket.bind` 返回 `PermissionError: [Errno 1] Operation not permitted`，测试主体未执行。隔离入口显式设置测试模式和 bootstrap 标记，仅执行上述纯单测，并把 socket connect/bind 替换为抛错，证明通过结果不依赖任何服务。
- `tsx` CLI 创建 IPC socket 时被沙箱以 EPERM 拒绝。npm 的临时 script-shell 只把命令位置的 `tsx` 替换为 `node --import tsx`，执行同一份 npm 脚本中的所有测试文件。
- 构建启动钩子将 `@next/env.loadEnvConfig` 替换为返回空文件列表，同时对 `.env`、`.env.*` 和 `secrets` 文件的读取设置失败保护；不改名、不移动、不读取环境文件。
- DOM 测试初稿修正了测试 catalog 构造和等待初始界面/异步上传的方式；最后完整脚本均通过。构建只有既有 SWC/Browserslist 提示，不影响 exit 0。

日志：`/tmp/f2-table-review.log`、`/tmp/f2-authoring-forms.log`、`/tmp/f2-build.log`、`/tmp/f2-backend-pg.log`。

## 未能执行与验收边界

- `test_table_review_tool_inputs_pg.TableToolInputsPGTests.test_latest_successful_fill_then_list_for_exact_version` 已编写并尝试标准启动，但被前述 Redis 初始化限制阻断，未运行，不能声称真实 PostgreSQL 查询通过。
- 标准后端测试基础设施未能初始化；12 项通过仅指独立隔离单测。
- 未调用模型、未进行真实批量运行、未重启服务或改动数据库。未执行 git add/commit/push 或其他 git 写操作。

## 与说明的偏差及交付阻碍

1. 前端采用更小的共用修复：inspect 请求本来就在 `TableReviewPrepare` 内，因此让它统一消费返回值，不在运行页、流程测试台、内容发布校验重复请求或转发 props。三个调用处均获得相同行为；运行页与测试台有 DOM 提交验证，内容发布校验复用同一组件。
2. 请求的报告目标是 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/skill-framework-v2/fixes/impl-F2-report.md`，位于主工作区。当前文件系统仅允许写本工作区和临时目录，且用户同时要求只在本工作区改动。未越界写主工作区；报告暂存本工作区相同相对路径。指定路径交付未完成，因此总体标记 BLOCKED。实现、纯单测、前端回归和构建已完成；真实 PostgreSQL 测试待可用环境执行。

BLOCKED
