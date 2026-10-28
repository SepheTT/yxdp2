# 批量汇总报告实现交接（2026-10-28）

实现限定在 `feat/batch-report` worktree。任务原计划和 trial 文件保留原样；没有推送、PR、合并、重启应用或变更运行中业务库。所有后端验证使用工作区代码、主仓解释器、隔离测试数据库/Redis/存储；模型与沙箱均为替身。没有读取敏感配置或密钥文件。

## 两个提交与文件清单

提交 1：`05b64d8daafb5448d42e1bcccf28b3dacf125231`，保存报告要求、创建助手起草、确认哈希失效、明细总表拼列。17 个文件：

- `backend/app/api/v1/skill_runs.py`
- `backend/app/schemas/author_shape.py`
- `backend/app/schemas/authoring_assist.py`
- `backend/app/schemas/authoring_form.py`
- `backend/app/schemas/general_authoring.py`
- `backend/app/services/authoring_assist_service.py`
- `backend/app/services/authoring_form_assembler.py`
- `backend/app/services/batch_export_presentation.py`
- `backend/app/services/general_authoring_service.py`
- `backend/app/services/skill_result_view_service.py`
- `backend/tests/unit/test_authoring_form_compile_pg.py`
- `backend/tests/unit/test_batch_report_contract.py`
- `frontend/src/components/skill-run/BatchCheckSummary.tsx`
- `frontend/src/components/skill-run/UserTableReviewSummary.tsx`
- `frontend/src/components/skill-studio/authoring-v3/FormPage.tsx`
- `frontend/src/components/skill-studio/authoring-v3/ShapeConfirm.tsx`
- `frontend/src/lib/api.ts`

提交 2：实现与验证完成，但本会话未能提交（Git 创建共享元数据目录的 index.lock 被沙箱拒绝），对应异步报告、接口、卡片、产物及权限、回归测试与交接记录。25 个文件：

- `backend/app/api/v1/skill_runs.py`
- `backend/app/core/database_pg.py`
- `backend/app/llm/prompts/tasks/batch_report_default.md`
- `backend/app/llm/prompts/tasks/batch_report_system.md`
- `backend/app/services/authoring_assist_service.py`
- `backend/app/services/batch_check_service.py`
- `backend/app/services/batch_export_presentation.py`
- `backend/app/services/batch_report_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/table_review_service.py`
- `backend/app/worker.py`
- `backend/tests/unit/test_batch_report_service.py`
- `backend/tests/unit/test_content_general_install.py`
- `backend/tests/unit/test_content_release_general_export.py`
- `frontend/src/components/skill-run/BatchCheckSummary.dom.test.tsx`
- `frontend/src/components/skill-run/BatchCheckSummary.tsx`
- `frontend/src/components/skill-run/BatchReportCard.dom.test.tsx`
- `frontend/src/components/skill-run/BatchReportCard.tsx`
- `frontend/src/components/skill-run/UserTableReviewSummary.dom.test.tsx`
- `frontend/src/components/skill-run/UserTableReviewSummary.tsx`
- `frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/ShapeConfirm.dom.test.tsx`
- `frontend/src/components/skill-studio/authoring-v3/ShapeConfirm.tsx`
- `frontend/src/lib/api.ts`
- `tasks/batch-report/implementation-2026-10-28.md`

提交 1 已使用 `feat:` 中文说明和指定 Claude-Session trailer。提交 2 的待执行命令见下文。

## 新表 DDL

由 `database_pg.py` 的 metadata 在现有 `init_pg_tables()` / `init_db()` 创建；隔离 PG 测试已实际建表。未向运行中业务库应用 DDL。

```sql
CREATE TABLE batch_reports (
    parent_run_id VARCHAR NOT NULL PRIMARY KEY REFERENCES general_runs(run_id),
    status VARCHAR NOT NULL,
    failure_code VARCHAR,
    reason TEXT,
    trigger VARCHAR NOT NULL,
    row_count INTEGER,
    snapshot_hash VARCHAR,
    docx_path TEXT,
    xlsx_path TEXT,
    model_name VARCHAR,
    duration_ms INTEGER,
    started_at VARCHAR NOT NULL,
    ended_at VARCHAR,
    requested_by VARCHAR NOT NULL,
    CONSTRAINT ck_batch_reports_status
      CHECK (status IN ('pending','running','done','failed','not_supported')),
    CONSTRAINT ck_batch_reports_trigger CHECK (trigger IN ('auto','manual'))
);
```

每父运行一行；重新生成覆盖此行，旧文件留盘。`started_at` 从请求受理计时，供 pending/running 的 30 分钟中断判定；`duration_ms` 记录 worker 生成耗时。去重仅用单条 upsert，自动触发还比较父运行终结时间以拒绝同一次终态的重复通知；继续批量产生更晚终态后允许再次投递。ARQ 使用 `batch-report:{parent_run_id}`，`keep_result=0`，避免已完成 job 的结果缓存阻止重新生成。不加历史表、代次、补投递 cron 或启动时要求快照。

## 接口与接线

- `GET /api/v1/skill-runs/{id}/batch-report`：与该运行结果页相同读权限；返回标准 `ok` envelope。pending/running 超过 30 分钟原地转 failed，`failure_code=interrupted`、`reason=生成中断`。GET 不投递任务。
- `POST /api/v1/skill-runs/{id}/batch-report`：无请求体；运行所有者或管理员、且具有执行角色可生成。生成中直接返回当前状态，不重复投递；未终结批量返回 409，无权限返回 403。返回与 GET 相同结构。
- 响应字段：`parent_run_id/status/reason/failure_code/row_count/snapshot_hash/docx_path/xlsx_path/model_name/duration_ms/can_generate`。运行未结束时卡片可返回 `waiting`；版本无 `author_shape` 返回 200 + `not_supported`，不投递。
- `GET /api/v1/skill-runs/{id}/result-view/export`：现有入口原地升级，工作表“明细”，文件名“明细总表.xlsx”，无平行新导出。
- 两种报告产物均由 `register_export()` 登记在父运行，路径 `exports/batch-{内容摘要}.docx|xlsx`。下载沿用 `GET /api/v1/chat/artifacts/{id}/{path}?download=1`，复查源表格/病历权限；拥有父运行不绕过源权限。
- 表格/病历 Summary 顶部接 `BatchReportCard`，5 秒轮询待生成状态；旧独立导出按钮移入卡片，仅保留一个明细下载入口。旧版本仍可从同一入口下载其现有明细，卡片明确显示不支持汇总报告。
- 明细按运行所有者投影，包含人工改值与不可读病历脱敏。报告要求从批量包装固定的逐对象技能版本取 `output_schema_json.batch_report.requirement`；空白走平台默认要求。人工改结论不自动重算。
- 报告走现有 `_call_llm_with_tools(task_name='generate_report')` 和模型路由门禁；只暴露 `run_python`，复用 `create_sandbox_session()` / `collect_output_artifacts()`，网络关闭、`/input:ro`、30 轮、单次代码执行 180 秒、总预算 900 秒。模型输出上限 8192 tokens，工具返回最多 16000 字符 stdout + 4000 字符 stderr。
- 平台提示保留 `dtype=str` 和生成后重开自查；默认要求允许分号多值拆分，不强算打分类或无可解释问题分类的“问题率”。人工阅读标注要求在 Word 附表中保留，确保不因只登记两种约定产物而丢失归类依据。

## 实际验证

后端综合：**371/371 通过，0 失败（67.953 秒）**；后续聚焦服务：16/16 通过，0 失败。综合覆盖 skill_result_view、user_table_review、batch_check、authoring_form、authoring_assist、content_release、general_task。测试包含真实隔离 PG upsert 竞争、创建/发布/重开、内容导出与真实离线导入（分段合同验证），以及模型/沙箱替身；不等同于生产端到端实测。

从工作区根执行：

```bash
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batch-report/backend \
PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_batch_report_contract \
  backend.tests.unit.test_batch_report_service \
  backend.tests.unit.test_skill_result_view_pg \
  backend.tests.unit.test_user_table_review \
  backend.tests.unit.test_batch_check_pg \
  backend.tests.unit.test_batch_check_export \
  backend.tests.unit.test_batch_check_summary_pg \
  backend.tests.unit.test_batch_check_s3s4_contract \
  backend.tests.unit.test_batch_check_s3s4_pg \
  backend.tests.unit.test_authoring_form_assembler \
  backend.tests.unit.test_authoring_form_service \
  backend.tests.unit.test_authoring_form_pg \
  backend.tests.unit.test_authoring_form_compile_pg \
  backend.tests.unit.test_authoring_assist_service \
  backend.tests.unit.test_authoring_assist_store_pg \
  backend.tests.unit.test_content_release_form_defaults \
  backend.tests.unit.test_content_release_general_export \
  backend.tests.unit.test_content_release_service \
  backend.tests.unit.test_content_release_contract \
  backend.tests.unit.test_content_release_record_wrapper \
  backend.tests.unit.test_content_release_general_pr5 \
  backend.tests.unit.test_content_general_install \
  backend.tests.unit.test_general_task_model_route \
  backend.tests.unit.test_general_task_service_terminal_race -v
```

单独补跑的 MCP/general_task 回归：**22/22 通过，0 失败**。

```bash
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batch-report/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_mcp_general_task -v
```

最终聚焦命令（16/16 通过）：

```bash
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batch-report/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_batch_report_service -v
```

前端 TypeScript：退出码 0，无错误；相关 DOM：**147 通过，0 失败**（含 ShapeConfirm、FormPage、两个 Summary、新卡片）。

```bash
cd frontend
npx tsc --noEmit
node --import tsx --test src/components/skill-studio/authoring-v3/ShapeConfirm.dom.test.tsx src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx src/components/skill-run/UserTableReviewSummary.dom.test.tsx src/components/skill-run/BatchCheckSummary.dom.test.tsx src/components/skill-run/BatchReportCard.dom.test.tsx
```

`git diff --check` 通过。

## 审定口径的差异与解释

- Git 实际父提交为 `22a5d7ce222a43f8d6fd293030fba4c3691eabf1`，其祖先包含任务所述 `44a22bee1`；没有重置或改写已有提交。实现按工作区当前代码核实。

- `run_skill_sync()` 经当前代码核实能执行这两个批量 profile：它分派 `general_workflow_v2` 并将 `workflow_inputs` 交给同一个 V2 runtime，后者会建立表格/病历批量 marker。因此同步终态也调用同一 `ensure_batch_report()`；只处理已识别 marker，不影响用户自建“逐条再汇总”。`_run_task()` 及排队取消收口也已接入。没有把未验证的“同步不会跑批量”当作依据。
- 仓库未安装 Vitest；现行 DOM 测试为 `node:test + tsx`，沿用该体系，没有引入新测试框架。
- 原默认提示对“无法判断有问题选项”要求按字面硬判，与本次明确的“不硬算问题率”冲突，生产提示已按后者统一。另补病历对象属性和 Word 归类附表说明。未改 trial 原文件。
- 新增表的状态集合保留审定的五种状态；不支持版本直接投影 `not_supported`，不投递、也不生成文件。

## Now / Later / Not needed

- Now：两个提交范围的实现与自动化验证已完成；提交 1 已落盘，提交 2 被文件系统权限阻断，尚未落盘。
- Later（Claude 本机验收）：真实 PPI 60 份表格批量自动出 Word/明细，独立重算全部数字；人工改 1 份结论后重新生成并核对计数；可用病历批量同样验收；普通用户浏览器走创建表单、两种结果页、下载、权限撤销及重新生成；实际模型路由、ARQ worker、沙箱镜像与 Word 排版需在本机链路确认。未以单元测试冒充这些结果。
- Not needed：历史代次表、补投递 cron、报告要求启动冻结、画图、看板、检查器改造、用户自建工作流汇总。

代码与隔离自动化：READY。真实批量与浏览器全量验收：NOT READY，待上述实测。

## 提交 2 的权限阻断与本机命令

提交时报错：

```text
fatal: Unable to create '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-batch-report/index.lock': Operation not permitted
```

当前会话不能提权，也没有使用其他路径绕过权限。提交 2 的改动保留在工作区，任务原始 plan/trial 不入提交。在可写共享 Git 元数据的本机终端执行以下命令（仅 stage 本任务清单）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batch-report
git add \
  backend/app/api/v1/skill_runs.py \
  backend/app/core/database_pg.py \
  backend/app/services/authoring_assist_service.py \
  backend/app/services/batch_check_service.py \
  backend/app/services/batch_export_presentation.py \
  backend/app/services/general_task_service.py \
  backend/app/services/table_review_service.py \
  backend/app/worker.py \
  backend/app/llm/prompts/tasks/batch_report_default.md \
  backend/app/llm/prompts/tasks/batch_report_system.md \
  backend/app/services/batch_report_service.py \
  backend/tests/unit/test_batch_report_service.py \
  backend/tests/unit/test_content_general_install.py \
  backend/tests/unit/test_content_release_general_export.py \
  frontend/src/components/skill-run/BatchCheckSummary.dom.test.tsx \
  frontend/src/components/skill-run/BatchCheckSummary.tsx \
  frontend/src/components/skill-run/UserTableReviewSummary.dom.test.tsx \
  frontend/src/components/skill-run/UserTableReviewSummary.tsx \
  frontend/src/components/skill-run/BatchReportCard.dom.test.tsx \
  frontend/src/components/skill-run/BatchReportCard.tsx \
  frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx \
  frontend/src/components/skill-studio/authoring-v3/ShapeConfirm.tsx \
  frontend/src/components/skill-studio/authoring-v3/ShapeConfirm.dom.test.tsx \
  frontend/src/lib/api.ts \
  tasks/batch-report/implementation-2026-10-28.md
git diff --cached --check
git commit -m 'feat: 批量终结后异步生成汇总报告并接入结果页下载' \
  -m '新增单行状态表、原子投递去重和中断恢复接口，复用模型路由与无网络沙箱；登记 Word 和明细快照，下载复查源权限。结果页统一汇总卡片并移除重复导出入口，补齐创建发布往返与批量报告回归验证。' \
  -m 'Claude-Session: https://claude.ai/code/session_01JzGGBWXShNKN2LUuWSmrLH'
```
