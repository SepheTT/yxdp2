READY

# Runtime 测试数据库隔离修复

日期：2026-10-08。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-rttestdb`。
分支：`fix/runtime-tests-require-test-db`；HEAD 与本地 `origin/main` 均为
`9aece671ef4d25fe1a5dd2a8d7134965614634fa`。没有 commit/push。

目标与完成条件：runtime 测试只允许显式配置的 `*_test` 数据库；缺失或不合格
DSN 在连接前失败；正常结束及异常路径清理自己的 schema；全量测试、构建与平台
离线验收通过；临时测试库删除。全部完成。

## 原因与修复

- 测试各自使用 `AGENT_RUNTIME_TEST_PG_DSN ?? PG_DSN ?? pharmacy_review`，漏设变量
  就会落入业务库。现在所有 Node 数据库入口统一调用
  `src/test/postgres-test-utils.ts:getPostgresTestDsn()`，只读取专用变量，要求
  PostgreSQL URL 的解码数据库名以 `_test` 结尾；拒绝数据库查询参数覆盖、控制字符
  等绕过，错误提示设置方式且不回显凭据。Python fixture 与验证脚本使用同规则的
  `fixtures/postgres_test_utils.py`。Phase 4 子 worker 也不再接收另一套 DSN 变量。
- `createPostgresTestDatabase()` 原先在迁移成功后才返回清理函数；迁移部分成功再
  抛错时，调用方拿不到清理句柄。现在先明确创建自己拥有的 schema，初始化失败
  也清理；已存在的 schema 明确拒绝，不能复用或删除别人的表。
- 原先 `close → DROP → end` 串行执行，前一步异常会跳过后续释放。现在每一步都
  尝试执行并汇总异常；重复清理共享同一个 Promise。服务测试、崩溃测试和
  controlled-input 测试均接入；崩溃测试先终止并等待自己的 worker，再删除 schema。
- 容量测试原先建好 Node schema 后启动 Python fixture，启动失败发生在 `try/finally`
  之前。现在创建后立即注册 `context.after`。Python 构造期间初始化失败、HTTP
  server 创建失败和关闭失败也都进入清理。父测试为自己启动的 Python 子进程指定
  唯一 schema，确认子进程退出后兜底删除，覆盖启动超时/强杀路径。
- `npm test` / `npm run check` 在测试 runner 启动前执行 DSN 校验；取消
  controlled-input 数据库测试在变量缺失时的静默 skip。README、契约 README、
  Phase 6 验证脚本和拓扑测试脚本同步到专用测试库。仓库已跟踪的 `dist/test`
  产物同步构建，避免直接运行旧产物仍含危险 fallback。

`config.test.ts` 开发配置改用统一解析器。生产 secret 文件单测仍保留
`pharmacy_review` 的惰性字符串：生产解析器明确固定该数据库身份，单测用假 IO
验证该契约，没有创建 Pool 或连接。未改动生产配置与业务运行逻辑。

上述是当前代码确认的泄漏路径。用户事前已删除的业务库 schema 未查询，因此
不把某一异常堆栈认定为此前事故的确切触发原因。

## 已执行验证

环境：Node `22.19.0`、npm `10.9.3`；`agent-runtime/node_modules` 按要求链接至主仓。
工作树缺少 Python venv，另将 `backend/.venv` 链接至主仓已有 venv；未安装依赖。

| 验证 | 实际结果 | 原始日志（本机临时目录） |
| --- | --- | --- |
| 全量 `npm test` | 262/262 通过；失败、取消、跳过均 0 | `npm-test-final.log` |
| `npm run build`，未设测试 DSN | exit 0 | `build.log` |
| 未设专用变量，仅设置危险 PG_DSN 字符串的 `npm test` | exit 1；明确设置提示；runner 未启动 | `missing-dsn-final.log` |
| Python fixture 未设专用变量 | exit 1；明确设置提示 | `python-missing-dsn.log` |
| 新增 Node 回归 | DSN 拒绝/覆盖/泄密检查、迁移失败清理、close 失败清理、既有 schema 保护全部通过 | 包含在全量日志 |
| Python 初始化失败注入 | 在完整建表后抛错，schema 残留 0；4 个 DSN 拒绝用例通过 | `python-failure-cleanup.log` |
| Python 子进程启动失败注入 | 临时 launcher 建 schema/表后输出无效启动行，被父测试强杀；回退正常 fixture 后容量测试 2/2 通过；残留 0 | `fixture-startup-failure.log` |
| Phase 6 验证脚本单测 | 3/3 通过（Docker 操作均为 mock） | `phase6-script-unit.log` |
| `run_platform_acceptance.sh` | 891 项；失败 0、错误 0、跳过 0 | `platform-acceptance.log` |
| runtime 全套及失败注入后的 schema 查询 | 自建 schema 残留 0 | `schema-residue.log` |
| 测试库删除后维护库查询 | 两个测试库剩余数量 0 | `database-deletion.log` |
| `git diff --check`、修改的 Python 文件 AST 解析 | 通过 | 执行输出 |

日志目录：`/tmp/runtime-tests-require-test-db-evidence/`。
后端隔离连接日志只出现 `platform_guard_20261008_9217_test`；
`acceptance-isolation/nonlocal-attempts.log` 为 0 字节。

首轮验收曾因工作树缺少 Python venv 链接导致 5 个测试文件无法加载，容量 fixture
启动失败又触发旧强杀泄漏路径；随后容量诊断出现 PostgreSQL `out of shared memory`。
补齐链接、完成父进程清理修复、清理该轮在测试库自建的两个 schema 后，串行全量
重跑通过。没有调大 PostgreSQL 配置或重启服务。首轮失败日志保留为 `npm-test.log`
与 `capacity-diagnosis.log`，不将其记作通过。

## 运行方式与资源收尾

本次创建、使用并删除的数据库：

- runtime：`runtime_guard_20261008_9217_test`
- 后端离线：`platform_guard_20261008_9217_test`

创建/删除通过显式连接维护库 `postgres`；测试仅连接以上专用库。
runtime 执行时 `PG_DSN` 也显式指向测试库，供其他 Python 纯契约 fixture 的环境隔离；
它不是 runtime DSN 解析的 fallback。未连接 `pharmacy_review`，未调用真实模型、
SSH 或 MiniMax，未重启现有服务。原有 `.codex-out/` 未修改；索引未暂存。

可复用命令（先自行创建对应专用库，完成后删除）：

```bash
export PATH='/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin:'"$PATH"
export AGENT_RUNTIME_TEST_PG_DSN='postgresql://<user>:<password>@127.0.0.1:5432/runtime_guard_20261008_9217_test'
export PG_DSN="$AGENT_RUNTIME_TEST_PG_DSN"
export LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/runtime-tests-require-test-db-pycache
export PHASE6_CAPACITY_PYTHON_EXECUTABLE=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
# 在 agent-runtime 下，用已安装的冻结 npm CLI 执行 npm test / npm run build：
node /Users/ryan/.npm/_npx/707631dc084b9937/node_modules/npm/bin/npm-cli.js test
node /Users/ryan/.npm/_npx/707631dc084b9937/node_modules/npm/bin/npm-cli.js run build

# 回到仓库根目录，串行运行离线验收：
TEST_PG_DSN='postgresql://<user>:<password>@127.0.0.1:5432/platform_guard_20261008_9217_test' \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules \
bash scripts/acceptance/run_platform_acceptance.sh
```

Now：本任务验收条件已完成。Later：无必需剩余工作。Not needed：修改生产数据库、
全局模型/部署策略或基础设施配置。若整个测试父进程被 SIGKILL 或数据库不可用，
语言级 finally/after 无法保证完成清理，仍应使用并删除一次性测试库；不将其描述为
普通失败路径已有的清理保证。
