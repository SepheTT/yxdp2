# Phase 1 + Phase 2 全面评审基线

## 目的

这份文档用于在长会话上下文压缩后，作为后续“Phase 1 + Phase 2 代码全面评审”的固定基线。

后续全面评审应以：

- 当前代码仓库实际状态
- 本文档
- [tasks/unified-permission-two-phase-plan-2026-03-27.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/unified-permission-two-phase-plan-2026-03-27.md)

作为主要依据，而不是依赖完整会话历史。

## 当前目标

对已完成的 `Phase 1 + Phase 2` 代码做一次收口型全面评审，重点检查：

1. 权限语义是否一致
2. 迁移与回填是否安全
3. 是否仍有旧 ACL / 旧 helper / 旧 owner-only 旁路
4. 前后端契约是否闭合
5. 测试覆盖是否存在关键缺口

## 已完成范围

### Phase 1

- `departments` 表与部门管理接口
- `users.is_department_head`
- `review_cases.department_id`
- `review_runs.department_id / approval_status / approved_by / approved_at`
- `skills.require_approval_before_export`
- review 统一读取 helper：`review_access_policy`
- review 导出审批与完整报告 gate
- MCP review 访问统一到 review helper
- `kb_documents.kb_tier / department_id`
- `kb_upload_requests`
- `kb_upload_approval_mode`
- KB 上传四模式审批流
- KB 解析/检索部门隔离
- 前端 Phase 1 页面与路由接入

### Phase 2

- `files.department_id`
- `library_folders.department_id`
- `general_runs.department_id`
- `general_runs.visibility_scope`
- Phase 2 统一对象权限 helper：`object_access_policy`
- files / folders / general runs / artifact / chat 引用 / MCP general task 读取接入统一 helper
- 前端最小接线与错误反馈

## 已冻结的核心语义

### 角色与部门

- `admin`：全局超管，不受部门限制
- `member` / `viewer`：默认受部门边界约束
- `is_department_head`：部门内额外权限，不是新角色

### KB

- `kb_tier = system | department | personal`
- `system`：全局可读
- `department`：同部门可读
- `personal`：仅 owner / admin 可读
- `kb_tier IS NULL`：回退旧 `visibility_scope`

### KB 上传审批

- 全局设置 `kb_upload_approval_mode`
- 四模式：
  - `admin_review`
  - `department_head_review`
  - `personal_direct`
  - `disabled`
- 待审批上传：
  - 原始文件先进入 `files`
  - 不是 `kb_documents`
  - 不进入索引 / 检索
- `approval_mode_snapshot` 决定已有 pending request 的审批路径

### Review

- review 访问通过 `review_access_policy`
- Web export 与 MCP `get_review_report` 共享完整报告放行 gate
- `approval_status = pending` 时不可导出完整报告

### Phase 2 对象可见性

针对 `files` / `library_folders` / `general_runs`：

- `admin`：全可见
- owner：可见
- 同部门：`visibility_scope in ('shared', 'system')` 时可见
- 全局对象：`department_id IS NULL` 且对象是显式系统拥有对象时可见
- `owner IS NULL` 不是系统对象，不可自动视为 global

## 关键实现点

### Phase 1 helper / policy

- `backend/app/services/review_access_policy.py`
- `backend/app/services/library_access_service.py`

### Phase 2 helper / policy

- `backend/app/services/object_access_policy.py`

### 关键后端入口

- review:
  - `backend/app/api/v1/reviews.py`
  - `backend/app/services/review_service.py`
  - `backend/app/mcp/tools.py`
- KB:
  - `backend/app/api/v1/kb.py`
  - `backend/app/api/v1/kb_submissions.py`
  - `backend/app/services/kb_service.py`
  - `backend/app/services/library_access_service.py`
- departments:
  - `backend/app/api/v1/departments.py`
- files / folders / general tasks / chat / artifacts:
  - `backend/app/services/library_file_service.py`
  - `backend/app/services/library_folder_service.py`
  - `backend/app/services/file_binding_service.py`
  - `backend/app/services/general_task_service.py`
  - `backend/app/api/v1/general_tasks.py`
  - `backend/app/api/v1/chat.py`
  - `backend/app/mcp/tools.py`

### 关键前端入口

- admin:
  - `frontend/src/app/(admin)/users/page.tsx`
  - `frontend/src/app/(admin)/departments/page.tsx`
  - `frontend/src/app/(admin)/kb/page.tsx`
  - `frontend/src/app/(admin)/kb-submissions/page.tsx`
  - `frontend/src/app/(admin)/admin-settings/page.tsx`
- review:
  - `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
- chat / artifacts:
  - `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`
  - `frontend/src/components/chat/ArtifactPanel.tsx`
  - `frontend/src/components/chat/ReferencedFilePicker.tsx`
- library:
  - `frontend/src/components/library/FileTable.tsx`
  - `frontend/src/components/library/FolderTree.tsx`
- general tasks:
  - `frontend/src/app/(reviewer)/general-tasks/page.tsx`
- auth / routing:
  - `frontend/src/lib/auth-context.tsx`
  - `frontend/src/components/layout/sidebar-data.ts`

## 已确认修复过的历史问题

以下问题已经在前几轮实现/评审中明确修掉，后续全面评审不需要再按“未修复问题”处理，但仍可检查是否有回归：

1. `/kb/documents` 已收紧为 admin-only
2. `departments` 停用校验已覆盖 `users + kb_documents(kb_tier='department')`
3. `review` 统一 helper 已覆盖 API + MCP + export gate
4. `create_review()` 与 `create_review_with_progress()` 双入口都已接入新字段
5. `/kb-submissions` 已从纯 admin 路由调整为 `member+`
6. `/departments` 与 `/admin-settings` 已恢复 admin-only 前端路由保护
7. 部门页已支持 `include_inactive`，可重新启用已停用部门
8. `general_runs` 已补 `visibility_scope`
9. `owner IS NULL` 不再自动当作系统级 global
10. MCP `get_general_task_status` 已接入 `check_object_read_access`

## 全面评审建议重点

### 1. 权限一致性

检查同一对象在以下链路中结果是否一致：

- Web API
- MCP
- artifact 下载
- chat 引用
- 前端页面展示

重点对象：

- review_runs
- kb_documents
- files
- library_folders
- general_runs

### 2. 迁移与回填

重点检查：

- `kb_tier` backfill 是否提权
- `department_id` backfill 是否把非系统对象误当 global
- `general_runs.visibility_scope` 新列是否影响旧逻辑
- `unassigned` 用户相关旧数据是否被放宽

### 3. 旧逻辑残留

重点搜：

- 旧的 owner-only 判断
- 旧的 `visibility_where_for_files`
- 旧的 review / MCP ACL 旁路
- 未接入 `object_access_policy` / `review_access_policy` 的同类入口

### 4. 前后端契约

重点核对：

- 新字段是否都被前端正确消费
- 403 / 404 / 409 是否被合理展示
- 空列表 / 无权限 / 无 artifact 等场景是否有稳定反馈

### 5. 测试缺口

重点看是否缺以下场景：

- `admin / same-dept / cross-dept / unassigned`
- Web 与 MCP 一致性
- artifact 下载权限
- chat 引用文件跨部门过滤
- pending KB 上传不入库、不检索

## 当前已知非阻断备注

- `backend/app/api/v1/chat.py` 仍保留对 `visibility_where_for_files` 的未使用 import
- 前几轮评审主要是静态代码复核，不等于完整联调
- 测试结果一直是“与 main 基线一致”，但不代表所有新权限组合都有专项覆盖

## 下一步建议

1. 以本文档为基线开始正式全面评审
2. 评审输出以“发现列表”为主，按严重程度排序
3. 优先抓权限分叉、迁移提权、旧 ACL 旁路、测试空洞
4. 评审完成后再决定是否需要补修与追加冒烟测试
