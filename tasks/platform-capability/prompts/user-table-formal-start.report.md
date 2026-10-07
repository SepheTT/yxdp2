# 用户表格 skill 正式启动修复

状态：**READY**。最小修复和要求的回归已完成。

## 目标与范围

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablestart`
- 分支：`fix/user-table-formal-start`
- 开始时 HEAD 与本地 `origin/main` 均为 `717fcbd42ee54406893c3415904dc37c85e9a728`（#715，含 #709–#715）。开始时仅有既存未跟踪 `.codex-out/`，保留其内容。
- 完成条件：已发布 `user_table_review/v1` 经 `/api/v1/skill-runs/table-review/start`，把 `file`、`mapping` 送入 v2 `start_input`，完成 `prepare`；固定 PPI 启动回归通过；仓库根全量通过。
- 只修正式启动的输入传递。不改 skill 定义、发布门、模型策略、证据判定、前端或部署。

## 原因与当前证据

本机业务库仅使用原生 psycopg 读取；连接后先执行 `SET default_transaction_read_only=on`，未导入应用配置，未读取 `.env`，未写业务库。

现场复核：

- skill：`e5ee5866-bc02-4cf2-abf2-6ae51548576f`；已发布版本：`a21008c9-3f0d-41fa-88d0-9c0deb7aac8a`，`runtime_mode=workflow`、`is_published=1`、`format=general_workflow_v2`。
- start 字段确为 `file`（类型 `file`、必填、标签“审核表格”）及 `mapping`（类型 `text`、必填）。文件类型接受可读文件 ID 字符串，不要求文件引用对象（`general_workflow_v2_executors.py:_coerce_start_value`）。
- Studio 运行 `b2caef69-060d-4597-adff-b810090702ae` 为 `success`；`inputs_json.options._workflow_inputs` 存在，含 `file` 与 `mapping`。
- 正式运行 `0040977c-8f32-40f7-8246-4d98e465565e` 为 `failed`，`error_stage=execution`，`error_text=workflow_input_invalid: 缺少必填项：审核表格`；`input_files` 存在，但 `options._workflow_inputs` 不存在。

因果链：

1. `skill_runs.py:start_table_review_endpoint` 构造了正确的 `general_input={'file': file_id, 'mapping': json}`，连同文件 ID 和预览 hash 交给 `create_skill_run`。
2. `skill_run_router_service.py:_create_general_skill_run` 原样传递 `general_input`，没有丢字段。
3. `general_task_service.py:_create_general_task_internal` 的 `resource_workflow` 只识别固定 PPI 表格或就诊字段，未识别用户表格。用户表格落入纯文本分支，生成 `file: ...\nmapping: ...`，没有冻结 `_workflow_inputs`。
4. `_run_task` 只从 options 的 `_workflow_inputs` 向 v2 传递结构化输入。v2 `exec_start_input` 的文本回退只接受 JSON 对象或单个 text 字段，无法解析上述多字段展示文本，于是报缺少 `file`。
5. Studio 的 `skill_run_service.py` 对 workflow 已调用 `coerce_workflow_v2_start_inputs` 并保存 `_workflow_inputs`，因此相同展示文本并不意味着两条路径的实际运行输入相同。

## 修复

生产文件只改 `backend/app/services/general_task_service.py` 两处：

- `table_workflow` 同时使用既存 PPI 与用户表格的 `qualified_definition`，复用原有结构化输入转换、冻结与文件限制。
- 后续是否进入就诊批处理冻结，也使用同一 `table_workflow` 判断。

未增加文本猜测解析，未绕过必填项和文件可读性检查。用户表格现在保存 `_workflow_inputs`，正式运行与 Studio 使用同一 v2 输入合同；额外文件仍拒绝，case_id 仍被通用入口拒绝。

前端源代码确认：`UnifiedSkillRunPage.tsx` 对 `user_table_review/v1` 和 PPI 均渲染 `TableReviewPrepare`；该组件在正式运行时调用 `api.ts:startTableReview`，目标正是 `/skill-runs/table-review/start`。Studio 的 `onPrepared` 分支只确认测试输入。前端无需改动；未声称做过浏览器实测。

## 验证

新增 `backend/tests/unit/test_user_table_formal_start.py`，使用真实隔离 PG、合成文件及实际 FastAPI HTTP 入口、发布版本选择、任务创建、后台 `_run_task`、v2 scheduler、start executor、prepare 与对象落库。依赖清单/模型路由、模型响应、子运行执行使用 mock，不调用真实模型。发布版本由测试 fixture 设置，不声称重新验证整个发布流程。

- 修改生产代码前：3 tests，2 failures（用户模型版、用户逐对象 skill 版均复现原始 `workflow_input_invalid`），固定 PPI prepare 回归通过。日志 `.codex-out/user-table-start-before.log`。
- 用户模型版：正式运行 `success`，两个对象完成，mock 模型调用 2 次。
- 用户逐对象 skill 版：正式运行 `success`，两个对象完成，mock 子运行 2 次、父模型 0 次。
- 固定 PPI：正式入口通过 `start_input`，执行真实 prepare 并保存两个处方对象；测试在 prepare 完成后用 `synthetic_stop_after_prepare` 主动停止，未执行后续 PPI 模型审查。
- 拒绝行为：额外文件返回 422 `TABLE_REVIEW_SINGLE_FILE_REQUIRED`；case_id 返回 422 `case_id_not_allowed`；均未提交后台任务。
- 最终定向：87 tests，0 failures / 0 errors，10.343s。覆盖上述 4 项，以及用户表格、逐对象 skill、固定 PPI ledger、skill-run router。日志 `.codex-out/user-table-start-targeted.log`。
- `git diff --check` 通过。

定向命令（仓库根）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/user_table_start_target_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/user-table-start-target-isolation \
YXDP2_TEST_MODE=1 \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablestart/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_user_table_formal_start tests.unit.test_user_table_review \
  tests.unit.test_user_table_call_skill tests.unit.test_table_review_pg \
  tests.unit.test_skill_run_router_service_db -v
```

仓库根全量：**12,929 tests，0 failures / 0 errors，114 skipped，567.951s，进程 exit 0**。日志 `.codex-out/user-table-start-full.log`。4 项新增测试均包含在此次最终代码全量中。启动前查询确认 `user_table_start_full_20261008_test` 不存在；由测试引导创建空库，不复制业务库数据。测试引导忽略仓库 `.env`、关闭真实模型路由、使用临时 storage 与私有 Redis，并限制网络连接。

最终隔离日志复核：定向进程的数据库连接仅为 `user_table_start_target_20261008_test`，全量进程仅为 `user_table_start_full_20261008_test`；两者 rejected-network 日志均为 0 行。报告分别保留于 `/tmp/user-table-start-target-isolation/`、`/tmp/user-table-start-full-isolation/`。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/user_table_start_full_20261008_test \
TEST_ISOLATION_REPORT_DIR=/tmp/user-table-start-full-isolation \
YXDP2_TEST_MODE=1 \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablestart/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

未调用真实模型，未使用或配置 MiniMax，未重启服务，未 commit/push。旧失败运行保持原状；此次交付为代码修复，不包含部署或重新发起业务运行。

最终工作区变更仅为：一个生产文件 `backend/app/services/general_task_service.py`（5 行新增、2 行删除）、一个新增测试文件及本报告；验证日志保存在既存 `.codex-out/` 下。分支和 HEAD 未变，`git diff --check` 通过。无当前目标所需的待办。
