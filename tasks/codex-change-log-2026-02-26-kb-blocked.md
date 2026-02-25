# Codex 变更记录（2026-02-26）- KB Pre-flight / Blocked 展示修复

## 1. 触发背景

- 用户反馈本次真实病历点评“界面报错”，错误为：
  - `{"node":"retrieve_evidence","message":"KB pre-flight failed (no_bindings): skill_kb_bindings=0 for skills ['892adf9d-2db0-438d-8c5f-4c9d56f31118']"}`
- 对应 run：
  - `dc8ca910-6975-4444-99bf-93059f44e68d`

## 2. 排查结论（数据库实锤）

- 该 run 的 `runtime_options`：
  - `strict_mode=true`
  - `allow_case_only=false`
  - `selected_skill_ids=['892adf9d-2db0-438d-8c5f-4c9d56f31118']`
- 该 skill 的 `skill_kb_bindings` 数量为 `0`
- 全库 `skill_kb_bindings` 总数也为 `0`
- 说明：
  - 这是数据配置问题（skill 未绑定文献）+ 前后端展示策略问题（blocked 时仍展示中间态内容）

## 3. 本次代码修改

### 3.1 后端：创建点评前做 KB 绑定前置校验（Fail Fast）

- 文件：
  - `backend/app/services/review_service.py`
- 关键改动：
  - 新增 `_assert_kb_bindings_ready(...)`
  - 在 3 个入口调用：
    - `create_review(...)`
    - `create_review_with_progress(...)`
    - `create_review_async(...)`
- 行为变化：
  - 当 `strict_mode=true` 且 `allow_case_only=false` 且所选 skill 未绑定 KB 文献时，直接 `ValueError` 返回 400；
  - 不再创建 run 后到 `retrieve_evidence` 才中途 blocked。

### 3.2 后端：blocked run 的详情与医生报告去误导

- 文件：
  - `backend/app/services/review_service.py`
- 关键改动：
  - `_build_doctor_report(detail)`：若 `status=blocked`，直接输出阻断说明和下一步建议；
    - `counts` 全 0
    - `items` 为空
    - 不再拼出“16条待核验/合理”的误导性报告
  - `get_review_detail(...)`：`blocked` 时不加载 `findings`/`evidence_links`，返回空 findings 列表。
- 目的：
  - 避免阻断任务呈现中间态结论，防止误判为最终点评结果。

### 3.3 前端：blocked 与 failed 分开渲染

- 文件：
  - `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
- 关键改动：
  - `failed`：继续使用 `error` Alert（执行异常）
  - `blocked`：改为 `warning` Alert（任务阻断）
  - `blocked` 时隐藏 Findings 列表，显示引导文案（先绑定文献再重跑）
- 目的：
  - 修复“blocked 也显示执行异常”的体验问题。

### 3.4 测试修正/新增

- 文件：
  - `backend/tests/unit/test_blocked_kb_workflow.py`
    - 补 `sys.path`，保证从本地源码导入 `app.*`（避免导到 site-packages 旧版本）
  - `backend/tests/unit/test_review_service_blocked_output.py`（新增）
    - 验证 blocked run 的医生报告 `items=[]`、`counts=0`、并含下一步建议。

## 4. 验证结果

- 单测通过：
  - `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_blocked_kb_workflow -v`
  - `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_review_service_blocked_output -v`
- 前端构建通过：
  - `cd frontend && npm run build`
- 运行时验证（本地函数调用）：
  - 对 run `dc8ca910-6975-4444-99bf-93059f44e68d`，新逻辑下：
    - `status=blocked`
    - `findings_len=0`
    - `doctor_items_len=0`
    - 医生报告 headline 为“任务被阻断，未产出可发布的结构化点评结果。”

## 5. 影响范围

- 影响接口：
  - 创建点评（同步/带进度/异步）
  - 详情查询 `/reviews/{run_id}`
  - 医生版报告导出（通过详情构建报告）
- 兼容性：
  - 对 `success/failed` 流程无行为变更；
  - 对 `blocked` 流程改为“明确阻断输出”，不再返回中间态 findings。

## 6. 仍需人工完成（非代码）

- 必须在业务数据层完成：
  - 给目标 skill 绑定至少 1 篇已索引成功（`index_status=success`）的 KB 文献。
- 当前示例 skill：
  - `892adf9d-2db0-438d-8c5f-4c9d56f31118`（Brain1）

## 7. 备注

- 本次未改动数据库结构。
- 本次改动目标是“阻断前置 + 阻断结果去误导 + UI 语义修正”。
