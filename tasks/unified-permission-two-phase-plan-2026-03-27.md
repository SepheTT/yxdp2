# 两阶段统一权限开发计划

> 状态：**已评审 R5（2026-03-28），可收口**
> 创建时间：2026-03-27
> 适用范围：平台统一权限骨架、部门边界、KB 隔离、review 可见性、导出审批

---

## 1. 目标摘要

本计划的目标不是继续做“部门 KB + 审批”的局部补丁，而是建立一套可持续扩展的统一权限骨架，把以下能力纳入同一模型：

- 角色
- 部门
- 平台功能入口
- KB 文档可见性
- review 列表 / 详情 / 导出 / 审批
- chat / agent / MCP 的 KB 调用

本计划采用两阶段推进：

- **Phase 1：统一权限骨架 + 主链路落地**
  - 打通 `用户/角色/部门 -> KB -> review -> 导出审批`
  - 解决当前最核心的权限一致性问题
- **Phase 2：平台全量接入**
  - 把 `files / library / artifact / chat 引用 / MCP 对象 ACL / 其他业务对象` 接到同一模型

本期固定以下关键决策：

- `admin` 是**全局超管**，不受部门限制
- 非 `admin` 默认受**部门边界**约束
- `is_department_head` 不是新角色，只提供**部门内额外审批权**
- `skills` 保持为**全局资产**，不按部门隔离 skill 本体
- `visibility_scope` 不删除，先作为兼容层保留；新的部门语义通过新增字段和统一 policy 落地

---

## 2. 当前问题与改造边界

### 2.1 当前主要问题

- `users.department` 已存在，但没有进入访问控制闭环
- KB 的权限只有 `visibility_scope`，没有“部门级知识”的一等概念
- KB 上传后会直接创建文档并进入解析/索引队列，没有“入库前审批模式”开关
- review 导出没有审批前置，无法支撑“生成”和“正式放行”分离
- review / KB / chat / agent / MCP 的访问规则没有统一收口
- 前端页面显示与后端接口校验不完全一致，容易出现“按钮挡住了，但接口还能直接调用”的问题

### 2.2 本计划覆盖范围

**Phase 1 覆盖：**

- 用户身份中的部门信息与部门主管标记
- departments 主数据
- KB 文档层级与部门隔离
- KB 上传入库审批模式、上传申请队列、审批后入库
- review 的部门归属、列表/详情/导出/审批规则
- chat / agent / MCP / graph workflow 中的 KB 读取一致性
- admin 用户页、部门页、KB 页、KB 上传审批页、review 详情页

**Phase 2 覆盖：**

- files
- library_folders
- chat 引用文件与 artifact 下载
- general runs / MCP 对象 ACL
- 其他持久化业务对象和相关页面

### 2.3 明确不做

- 不引入多级部门树
- 不新增 `dept_admin` 角色
- `skills` 不做部门级归属
- Phase 1 不实现 review `approval_status = rejected`
- Phase 1 不开放非 admin 的 `system` 级 KB 管理

---

## 3. 统一权限模型

### 3.1 用户维度

用户最终由以下字段共同决定权限：

| 字段 | 作用 |
|------|------|
| `role` | 全局能力级别：`admin / member / viewer` |
| `department` | 所属部门，决定非 admin 的默认边界 |
| `is_department_head` | 是否具备本部门审批权 |

### 3.2 角色语义

| 角色 | 权限语义 |
|------|----------|
| `admin` | 全局超管，跨部门查看、配置、审批、导出、管理 |
| `member` | 正常业务用户，可创建 / 重跑 / 使用平台功能，并可按 KB 入库模式提交上传，但默认受部门边界限制 |
| `viewer` | 只读用户，默认受部门边界限制 |

`is_department_head = true` 的用户在保留原有 `member` 语义的基础上，新增：

- 可审批本部门待审批报告
- 在 KB 入库模式为 `department_head_review` 时，可审批本部门待审批 KB 上传申请
- 不获得跨部门读取或管理能力
- 不自动提升为 admin

### 3.3 对象访问语义

统一采用“全局能力 + 对象归属 + 可见性”的组合模型：

- `admin`：所有对象直接放行
- 非 `admin`：
  - owner 自己的对象可访问
  - 同部门对象是否可访问，取决于对象自身可见性规则
  - 跨部门对象默认不可访问
  - 显式全局对象可访问

### 3.4 各对象的权限解释

#### KB 文档

- `kb_tier = system`：所有登录用户可读
- `kb_tier = department`：仅同部门可读
- `kb_tier = personal`：仅 owner 和 admin 可读

#### KB 上传申请

- `system` 目标上传仅 admin 可直接创建，不走提交审批
- non-admin 只能提交 `personal` 或“自己所属部门”的 `department` 目标上传
- 全局设置 `kb_upload_approval_mode` 决定 non-admin 上传是“待 admin 审批 / 待部门负责人审批 / 个人直入 / 全部直入”
- 待审批上传在审批通过前**不能创建 `kb_documents`，不能进入解析/索引队列，也不能被检索**

#### Review

- owner 可读自己的 run
- admin 可读所有 run
- 同部门非 owner 用户仅在 `visibility_scope in ('shared', 'system')` 时可读
- 同部门 `department_head` 可额外读取待审批 run，用于审批动作

#### Skills

- skill 本体仍按现有全局资产模型管理
- 但用户基于 skill 读取到哪些 KB、能否导出哪些结果，受调用者部门边界约束

---

## 4. Phase 1：统一骨架 + 主链路

## 4.1 数据库与迁移

### 新增表

#### `departments`

字段：

- `department_id VARCHAR PRIMARY KEY`
- `name VARCHAR NOT NULL`
- `is_active BOOLEAN DEFAULT true`
- `created_at TIMESTAMPTZ DEFAULT now()`
- `updated_at TIMESTAMPTZ DEFAULT now()`

说明：

- `department_id` 作为系统内部稳定 ID
- `name` 作为显示名
- 首期不做外键级联删除
- 停用时由应用层校验引用关系

### users

新增字段：

- `is_department_head BOOLEAN DEFAULT false`

保留现有：

- `department VARCHAR`

说明：

- `department` 存 `department_id`
- 不引入新角色字段

### review_cases

新增字段：

- `department_id VARCHAR`

说明：

- 创建 review 时写入当前用户部门快照
- 用户后续调部门，不回写历史 case

### review_runs

新增字段：

- `department_id VARCHAR`
- `approval_status VARCHAR DEFAULT 'none'`
- `approved_by VARCHAR`
- `approved_at TIMESTAMPTZ`

`approval_status` 取值：

- `none`
- `pending`
- `approved`

说明：

- `department_id` 与 case 一样，创建时写快照
- 不在 Phase 1 引入独立审批表

### kb_documents

新增字段：

- `kb_tier VARCHAR DEFAULT NULL`
- `department_id VARCHAR`

`kb_tier` 取值：

- `personal`
- `department`
- `system`
- `NULL`（未迁移 / 未设置，走旧 `visibility_scope` 逻辑）

说明：

- 保留现有 `visibility_scope` 与 `owner_user_id`
- 新逻辑优先读 `kb_tier`；`kb_tier IS NULL` 时 fallback 到旧 `visibility_scope` 解释
- 旧字段继续作为兼容层和历史解释层存在

**写入契约（已冻结）：**

- Phase 1 起，所有 KB 新写入路径**必须显式设置 `kb_tier`**
- service 层兜底：`kb_tier` 未传时，按 `visibility_scope` 推导（`system/shared` → `system`，`user` → `personal`）
- DB DEFAULT 为 NULL 而非 `personal`，确保未经 service 层的直接 SQL 不会静默生效错误值

### skills

新增字段：

- `require_approval_before_export BOOLEAN DEFAULT false`

### kb_upload_requests

新增表，用于承载“上传文件已保存，但尚未获准进入知识库”的申请流。

字段：

- `request_id VARCHAR PRIMARY KEY`
- `source_file_id VARCHAR NOT NULL`
- `submitter_user_id VARCHAR NOT NULL`
- `submitter_department_id VARCHAR`
- `requested_kb_tier VARCHAR NOT NULL`
- `requested_department_id VARCHAR`
- `doc_title VARCHAR NOT NULL`
- `doc_type VARCHAR NOT NULL`
- `version_label VARCHAR`
- `effective_date DATE`
- `approval_mode_snapshot VARCHAR NOT NULL`
- `approval_status VARCHAR NOT NULL`
- `approved_by VARCHAR`
- `approved_at TIMESTAMPTZ`
- `rejected_by VARCHAR`
- `rejected_at TIMESTAMPTZ`
- `rejection_reason VARCHAR`
- `created_doc_id VARCHAR`
- `created_at TIMESTAMPTZ DEFAULT now()`
- `updated_at TIMESTAMPTZ DEFAULT now()`

`approval_status` 取值：

- `pending`
- `approved`
- `rejected`

说明：

- 每个上传文件生成独立 `request_id`，逐文件审批
- 只有 `approved` 的申请才会创建 `kb_documents`
- `created_doc_id` 在审批通过后回填，用于追踪“申请 -> 文档”的转换关系

### system_settings

新增设置键：

- `kb_upload_approval_mode`

取值：

- `admin_review`
- `department_head_review`
- `personal_direct`
- `disabled`

默认值：

- `disabled`

模式语义（已冻结）：

- `admin_review`：所有 non-admin 上传先进入待审批队列，由 admin 审批后入库
- `department_head_review`：所有 non-admin 上传先进入待审批队列，由同部门 `department_head` 审批后入库；admin 可兜底审批
- `personal_direct`：non-admin 只能上传到 `personal`，且直接入库；`department/system` 目标不允许
- `disabled`：关闭审批；non-admin 可直接上传到 `personal`，以及“自己所属部门”的 `department`；`system` 目标仍仅 admin 可上传

### 数据回填

#### departments 初始数据（已冻结）

- 从现有 `users.department` 中去重生成 `departments`
- `NULL` / 空字符串不生成部门记录
- **ID 规则：直接把现有 `users.department` 字符串当作初始 `department_id` 和 `name`**，不做二次编码转换、不生成新 ID、不回写 `users` 表
- 后续 admin 通过管理页修改部门 `name` 时，`department_id` 保持不变

#### kb_documents 回填

- `visibility_scope = 'user'` 且 owner 为真实用户：回填 `kb_tier = 'personal'`
- `visibility_scope in ('shared', 'system')`：回填 `kb_tier = 'system'`
- 不自动推断旧数据为 `department`

#### review_cases / review_runs 回填

- 按 owner 当前部门回填 `department_id`
- owner 不存在或无部门时置空

### 回滚原则

- 所有新增列保持幂等 DDL
- 回滚只允许“停用新逻辑，保留新字段”
- 不设计“删列式回滚”

## 4.2 后端权限骨架

### 身份模型（已冻结）

Phase 1 **只扩展现有 `CurrentUser`**（`schemas/auth.py`），不新增 `AccessContext` 类型。

扩展字段：

- `department: Optional[str]`
- `is_department_head: bool`

新增便捷属性：

- `@property is_admin -> bool`：等价于 `self.role == "admin"`

`get_current_user()`（`api/deps.py`）查询用户时一并读取 `department` 和 `is_department_head`。
`GET /auth/me` 返回相同字段，保证前后端权限上下文一致。

> Phase 2 如需更复杂的权限上下文（细粒度权限位、跨部门代理等），再从 `CurrentUser` 提取独立的 `AccessContext`。

### 统一 review access helper（新增，技术形态已冻结）

提供**两个函数**，共享同一套规则（见 4.6）：

1. **`build_review_read_where(user_id, role, department, is_department_head, im_subject: Optional[str] = None) -> (sql_fragment, params)`**
   - 返回 SQL WHERE 子句片段 + 参数，供 `list_reviews()` 直接拼入分页查询
   - 保证 COUNT 和 SELECT 共用同一条件，分页和 total 精确
   - Web/API 调用方传 `None`；MCP 列表调用方传 `identity.im_subject`

2. **`check_review_read_access(conn, run_id, user_id, role, department, is_department_head, im_subject: Optional[str] = None) -> Optional[str]`**
   - 单条布尔判断，返回 `None`（通过）或错误码字符串
   - 供 `get_review_detail`、`export`、`approve`、MCP 入口使用
   - Web/API 调用方传 `None`；MCP 详情类调用方传 `identity.im_subject`

两个函数内部共享同一套规则常量（admin 全放行 / owner / 同部门 shared / department_head pending），不允许各自维护独立逻辑。

**必须复用此 helper 的入口（完整清单）：**

| 入口 | 当前位置 | 复用方式 |
|------|---------|---------|
| `list_reviews()` | `review_service.py:1666` | `build_review_read_where()` 替换旧 `visibility_where()`；MCP 列表继续透传 `identity.im_subject` |
| `get_review_detail()` | `review_service.py:1763` | `check_review_read_access()` 替换旧 owner+scope 检查 |
| `POST .../approve` | 新增 | `check_review_read_access()` + 审批专属校验 |
| `GET .../export` | `reviews.py:189` | `check_review_read_access()` + 完整报告放行 gate |
| `get_review_report_core()` | `mcp/tools.py:261` | `check_review_read_access()` + 与 `/export` 相同的完整报告放行 gate |
| `get_review_status` | `mcp/tools.py` | `check_review_read_access()` |

Phase 1 完成后，`mcp/acl.py` 的 `check_review_access()` 标记废弃。

### legacy `owner_im_subject` 兼容策略（已冻结）

当前 `list_reviews()`（`review_service.py:1676`）和 `mcp/acl.py` 中仍保留 `owner_im_subject` 作为 legacy 所有者匹配路径。

**Phase 1 策略：继续兼容 `owner_im_subject` 作为 legacy owner fallback。**

- `build_review_read_where()` 和 `check_review_read_access()` 在 owner 匹配时，同时检查 `owner_user_id` 和 `owner_im_subject`
- `im_subject` 仅 MCP 调用方传入；Web/API 调用方统一传 `None`
- 不做数据回填，不删除该字段
- Phase 2 评估回填 `owner_user_id` 后是否可废弃此路径

## 4.3 departments API

新增：

- `GET /api/v1/departments`
- `POST /api/v1/departments`
- `PUT /api/v1/departments/{department_id}`

规则：

- `GET`：`viewer+` 可读，只返回 `is_active = true` 的部门
- `POST/PUT`：admin-only
- 停用部门时，如仍被 `users` 或 `kb_documents(kb_tier='department')` 引用，则拒绝停用

## 4.4 KB 权限主链路

### 核心实现原则

- 把 KB 权限判断统一收口在 `library_access_service`
- resolver 内部按 `user_id` 查询用户部门
- 不把 `department` 参数向 `review_service / chat_tools / general_agent_runtime_service / mcp/tools / graph nodes` 层层扩散

### 需要修改的核心函数

- `resolve_readable_doc_ids()`
- `resolve_readable_doc_ids_for_skill()`
- `check_user_can_read_doc()`

统一规则：

- admin：全部可读
- non-admin：
  - `system`：可读
  - `department`：仅 `doc.department_id == user.department`
  - `personal`：仅 `owner_user_id == user_id`

兼容逻辑：

- 当 `kb_tier` 为空时，回退到旧 `visibility_scope` 解释
- 迁移完成后，优先依赖 `kb_tier`

### 调用链自动生效范围

以下链路全部复用该 resolver：

- review workflow 中的 `_accessible_kb_doc_ids`
- graph fallback 中的 `resolve_readable_doc_ids`
- chat `search_knowledge_base`
- general agent 运行时 bound files 解析
- MCP `search_kb`

这意味着：Phase 1 一次改 resolver，就同步覆盖四条 KB 访问路径。

## 4.5 KB 管理接口与页面

### 上传策略

Phase 1 调整为：

- admin 继续保留 `POST /api/v1/kb/documents` 直入知识库能力
- `member` 可通过新提交接口发起 KB 上传，是否待审批由 `kb_upload_approval_mode` 决定
- `viewer` 保持只读，不开放 KB 上传
- non-admin 始终不能创建 `system` 级 KB

### 上传接口变更

`POST /api/v1/kb/documents` 新增入参：

- `kb_tier`
- `department_id`

规则：

- `kb_tier = system`：`department_id = null`
- `kb_tier = department`：必须提供 `department_id`
- `kb_tier = personal`：`department_id = null`
- `kb_tier` 未传：service 层按 `visibility_scope` 推导（admin 上传默认 `system`，用户上传默认 `personal`）——不依赖 DB DEFAULT

新增 non-admin 提交接口：

- `POST /api/v1/kb/submissions`
- `GET /api/v1/kb/submissions`
- `GET /api/v1/kb/submissions/{request_id}`
- `POST /api/v1/kb/submissions/{request_id}/approve`
- `POST /api/v1/kb/submissions/{request_id}/reject`

新增设置接口：

- `GET /api/v1/settings/kb-upload-approval`
- `PATCH /api/v1/settings/kb-upload-approval`

### non-admin 上传模式矩阵（已冻结）

admin：

- 所有模式下都可直传 `system / department / personal`
- admin 自己上传不做自审批

member：

- `admin_review`：可提交 `personal` 或“自己所属部门”的 `department` 上传申请，进入 `pending`
- `department_head_review`：可提交 `personal` 或“自己所属部门”的 `department` 上传申请，进入 `pending`
- `personal_direct`：仅允许上传 `personal`，直接入库；提交 `department/system` 返回 409
- `disabled`：允许直传 `personal`，以及“自己所属部门”的 `department`；`system` 返回 403

unassigned member：

- `admin_review`：仅允许提交 `personal` 上传申请，由 admin 审批
- `department_head_review`：不允许上传，返回 409 `department_required_for_review`
- `personal_direct`：仅允许直传 `personal`
- `disabled`：仅允许直传 `personal`

### 提交流程（已冻结）

`POST /api/v1/kb/submissions` 统一执行以下步骤：

1. 先调用现有 `save_uploaded_files()` 保存原始文件。
2. 根据 `kb_upload_approval_mode` 和目标 `kb_tier` 决定“待审批”还是“直接入库”。
3. 待审批路径：只创建 `kb_upload_requests`，**不创建 `kb_documents`，不调用 `create_kb_document_async()`**。
4. 直接入库路径：直接创建 `kb_documents`，并进入现有 parse/index 队列。

文件层可见性（Phase 1 取舍）：

- 待审批上传的原始文件仍会落到 `files` 表，submitter 在自己的原始文件列表中可见
- 这些文件在审批通过前**不是 KB 文档**，不会出现在 `/kb/documents`，不会进入检索，不视为“已入库知识”
- Phase 1 不额外引入 `files.lifecycle_status = pending_approval` 新状态；前端通过“待审批上传”标签区分 raw file 与已入库 KB

审批通过路径：

- `POST /api/v1/kb/submissions/{request_id}/approve` 读取申请快照，调用现有 KB 文档创建流程生成 `kb_documents`
- 成功后回填 `approval_status='approved'`、`approved_by`、`approved_at`、`created_doc_id`

审批拒绝路径：

- `POST /api/v1/kb/submissions/{request_id}/reject` 写入 `approval_status='rejected'`
- 被拒绝申请不创建 `kb_documents`

### 审批权限（已冻结）

- `admin_review`：仅 admin 可审批/拒绝任何 pending 申请
- `department_head_review`：同部门 `department_head` 可审批/拒绝本部门 pending 申请；admin 可兜底审批
- `personal_direct` / `disabled`：审批接口整体返回 409 `kb_upload_approval_disabled`

### 模式切换语义（已冻结）

- `approval_mode_snapshot` 决定**已有 pending request** 的审批路径
- admin 修改 `kb_upload_approval_mode` 只影响**新提交**的上传
- 已存在的 pending request 继续按提交时的 `approval_mode_snapshot` 审批，不因全局模式切换而卡住
- Phase 1 不做“切模式时批量 auto-approve / auto-reject”任务

### 申请列表可见性（已冻结）

- submitter：只能看到自己的申请
- admin：可看到所有申请
- `department_head_review`：同部门 `department_head` 可看到本部门 pending 申请
- `admin_review`：`department_head` **没有额外列表查看权限**，仅 admin 可见全部 pending

### 提交 / 审批错误码

`POST /api/v1/kb/submissions`：

| 条件 | HTTP 状态 | 错误码 |
|------|----------|--------|
| viewer 提交上传 | 403 | `role_cannot_upload_kb` |
| non-admin 提交 `system` 目标 | 403 | `system_kb_admin_only` |
| non-admin 提交非本部门 `department` 目标 | 403 | `department_mismatch` |
| `department_head_review` 下用户无部门 | 409 | `department_required_for_review` |
| `personal_direct` 下提交 `department/system` | 409 | `approval_mode_restricts_target` |

`POST /api/v1/kb/submissions/{request_id}/approve`：

| 条件 | HTTP 状态 | 错误码 |
|------|----------|--------|
| 申请不存在 | 404 | `kb_request_not_found` |
| 无审批权限 | 403 | `kb_request_access_denied` |
| 不是 department_head | 403 | `not_department_head` |
| 非本部门审批 | 403 | `department_mismatch` |
| 当前模式不需要审批 | 409 | `kb_upload_approval_disabled` |
| 申请不是 pending | 409 | `kb_request_not_pending` |

`POST /api/v1/kb/submissions/{request_id}/reject` 复用与 approve 相同的权限规则与错误码；成功时写 `rejected_*` 字段。

### 列表策略

`GET /api/v1/kb/documents` 在 Phase 1 直接改为 admin-only。

原因：

- 当前该接口会暴露 KB 元数据、状态、绑定情况
- 在 library 全量权限模型未接入前，放开会形成新的跨部门元数据泄露面
- 当前前端实际使用场景就是 admin KB 页面

### 前端页面

admin KB 页新增：

- KB 层级选择
- 部门下拉
- KB 上传审批模式开关（读写 `kb_upload_approval_mode`）
- 待审批上传列表（admin 在 `admin_review` 模式下查看全部）

member KB 上传页新增：

- 上传目标选择（`personal / department`，按当前模式动态裁剪）
- 当前审批模式提示
- 我的上传申请列表 / 状态

department_head KB 审批页新增：

- 在 `department_head_review` 模式下查看本部门 pending 申请
- 审批通过 / 拒绝操作

## 4.6 review / 导出 / 审批

### review 创建（两个入口都必须改）

代码中有两条独立的 review 创建路径，**两者都必须写入 `department_id` 和 `approval_status`**：

| 函数 | 位置 | 场景 |
|------|------|------|
| `create_review()` | `review_service.py:1154`（INSERT 在 line 1204） | 同步创建（MCP / 内部调用） |
| `create_review_with_progress()` | `review_service.py:1280`（INSERT 在 line 1352） | 异步创建 + SSE（前端） |

创建时写入：

- `review_cases.department_id` ← 当前用户部门快照
- `review_runs.department_id` ← 当前用户部门快照
- `review_runs.approval_status` ← 见下方初始化规则

### 审批状态初始化

不通过不存在的 workflow 完成回调写审批状态。
直接在创建 `review_runs` 时初始化：

- 只要所选 skill 中任一 `require_approval_before_export = true`，则 `approval_status = 'pending'`
- 否则 `approval_status = 'none'`

### review 读取规则

所有 review 读取权限判断**统一收口在 `check_review_read_access()` helper**（定义见 4.2），不允许各入口自行实现。

#### 规则定义

- admin：看全部
- owner：可看自己的
- 同部门非 owner：
  - `visibility_scope in ('shared', 'system')` 时可读
  - 否则不可读
- 同部门 `department_head`：
  - 对 `approval_status = 'pending'` 的 run 额外有审批读取权限
- **跨部门非 owner：不可读**（当前代码未检查部门，此为新增约束）

#### 详情

沿用列表同一规则，不允许详情接口绕过列表规则

### 审批接口

新增：

- `POST /api/v1/reviews/{run_id}/approve`

校验条件：

- 当前用户是 `member+`
- `is_department_head = true`
- 当前用户不是该 run owner
- 当前用户与 run 的 `department_id` 相同
- run `status = 'success'`
- `approval_status = 'pending'`

审批结果：

- 写入 `approval_status = 'approved'`
- 写入 `approved_by`
- 写入 `approved_at`

审批错误码：

| 条件 | HTTP 状态 | 错误码 |
|------|----------|--------|
| run 不存在 | 404 | `run_not_found` |
| 无读取权限（跨部门 / 非 owner） | 403 | `access_denied` |
| 不是 department_head | 403 | `not_department_head` |
| 审批者是 run owner | 403 | `cannot_approve_own_run` |
| run status != success | 409 | `run_not_success` |
| approval_status != pending | 409 | `not_pending_approval` |

### 完整报告放行 gate（Web export + MCP `get_review_report` 共用）

`GET /api/v1/reviews/{run_id}/export` 与 MCP `get_review_report` 共享同一套完整报告放行 gate：

- 当前用户必须对该 run 有读取权限
- `approval_status in ('none', 'approved')`
- `status = 'success'`

语义冻结：

- `get_review_detail` 和 MCP `get_review_status` 只做读取权限校验，不走完整报告放行 gate
- MCP `get_review_report` 视为“完整报告释放能力”，不是普通详情接口
- 因此 `approval_status = 'pending'` 时，Web export 与 MCP `get_review_report` 都返回阻断，而不是返回完整报告

完整报告放行错误码（Web export 与 MCP `get_review_report` 共用）：

| 条件 | HTTP 状态 | 错误码 |
|------|----------|--------|
| run 不存在 | 404 | `run_not_found` |
| 无读取权限 | 403 | `access_denied` |
| approval_status = pending | 409 | `pending_approval` |
| status != success | 409 | `run_not_exportable` |

### review 详情接口返回字段

新增：

- `approval_status`
- `approved_by`
- `approved_at`
- `can_export`
- `can_approve`
- `can_retry`
- `can_share`

前端只消费这些显式字段，不自行拼复杂权限。

## 4.7 前端接入

### auth context

前端用户上下文补充：

- `department`
- `is_department_head`

### /users API 接口变更（admin-only）

当前 `CreateUserRequest` / `UpdateUserRequest`（`api/v1/users.py:26`）和 `_user_row_to_dict()`（`api/v1/users.py:52`）均不含 `is_department_head`。Phase 1 需同步变更：

- `GET /api/v1/users` 响应新增 `is_department_head: bool` 字段
- `POST /api/v1/users` 请求新增 `is_department_head: Optional[bool]`（默认 `false`）
- `PATCH /api/v1/users/{id}` 请求新增 `is_department_head: Optional[bool]`
- `_user_row_to_dict()` 新增读取 `is_department_head`

### admin 用户页

新增：

- 部门下拉
- `is_department_head` 开关

### 部门管理页

新增：

- 部门列表
- 新建部门
- 编辑部门
- 启停用部门

### review 详情页

接入：

- `approval_status`
- `can_export`
- `can_approve`

页面行为：

- 不可导出时按钮置灰并显示原因
- 主管可见“确认放行”按钮

### settings 页

新增：

- KB 入库审批模式设置项（`admin_review / department_head_review / personal_direct / disabled`）

---

## 5. Phase 2：平台全量接入

## 5.1 对象范围

把以下对象接入同一部门模型：

- `files`
- `library_folders`
- chat 引用文件
- artifact 下载
- `general_runs`
- MCP 对象 ACL
- 其他持久化业务对象与对应列表 / 详情 / 下载接口

## 5.2 数据库扩展

新增 `department_id` 到：

- `files`
- `library_folders`
- `general_runs`
- 其他确认需要跨页面共享的数据对象

历史回填原则：

- owner 存在且有部门：回填 owner 当前部门
- 系统级对象：`department_id = null`
- 无 owner 且非系统对象：先标记为空，按保守策略仅 admin 可见

## 5.3 统一可见性解释

Phase 2 完成后，对非 admin 统一采用以下解释：

- owner：可读
- 同部门：
  - `visibility_scope in ('shared', 'system')` 时可读
- 全局对象：
  - `department_id IS NULL` 且对象被定义为系统级资产时可读

说明：

- `shared/system` 不再允许“跨部门共享”
- 跨部门可见必须通过显式全局对象实现

## 5.4 页面与接口接入

需要接入统一 policy 的页面和接口包括：

- 文件列表 / 下载 / 删除 / 归档
- library folder 浏览与上传入口
- chat 引用选择器
- artifact 下载页
- general agent 运行记录
- MCP 读写对象工具

## 5.5 `/kb/documents` 放开条件

只有在 Phase 2 完成后，`/api/v1/kb/documents` 才考虑从 admin-only 放开为：

- admin：全部可见
- non-admin：按部门过滤后的 viewer+/member 可见列表

在此之前，不做开放。

---

## 6. 实施顺序

建议按以下顺序推进：

1. 补充 schema 与 migration 设计（含 departments 初始数据回填、kb_documents 回填、review 回填）
2. 完成 `departments` 表、`CurrentUser` 扩展（`department` + `is_department_head`）、`/auth/me` 扩展
3. 完成 review 的 `department_id` 与审批字段接入——**两个创建入口 `create_review()` 和 `create_review_with_progress()` 都必须改**
4. **新增统一 review access helpers（`build_review_read_where()` + `check_review_read_access()`）**，迁移 `list_reviews` / `get_review_detail` / `mcp/acl.py` 全部复用
5. 接入 review 导出 / 审批规则（`approve` 走读取 helper + 审批校验；Web `export` 与 MCP `get_review_report` 复用同一套完整报告放行 gate）
6. 重写 KB resolver，统一 KB 部门可见性
7. 接入 chat / agent / MCP 的 KB 一致性（resolver 内部收口，调用方无需改签名）
8. 接入 KB 上传模式设置、`kb_upload_requests` 提交/审批流、以及“审批通过后再创建 kb_document”的入库 gate
9. 完成 admin 用户页、部门页、KB 页、KB 上传审批页、review 详情页
10. 再进入 Phase 2 的 files / library / artifact / MCP 对象全量接入

---

## 7. 验收标准

### Phase 1 验收

- `/auth/me`、后端权限判断、前端页面上下文返回一致的角色/部门信息
- 迁移后，历史 personal KB 不会被提权为全员可见
- 同一用户在 review workflow、chat、agent、MCP 四条路径下，得到一致的 KB 可读集合
- `admin_review` 模式下，non-admin 上传后只生成 `kb_upload_requests`，审批通过前不会创建 `kb_documents`，也不会被检索
- `department_head_review` 模式下，仅同部门 `department_head` 或 admin 能审批本申请；跨部门负责人不能审批
- `personal_direct` 模式下，member 仅能直传 `personal`；提交 `department/system` 被阻止
- `disabled` 模式下，member 可直传 `personal` 和本部门 `department`；`system` 仍仅 admin 可上传
- 待审批上传的原始文件可以在 submitter 的文件列表中看到，但会标记为“待审批上传”，且不视为已入库 KB
- 非 admin 跨部门不能查看 review 列表、详情、导出结果
- 同部门共享 review 可以被同部门非 owner 读取
- 同部门 `department_head` 可以审批待审批 run，但不能审批自己创建的 run
- 审批前后端都不能导出待审批报告；审批后可以导出
- `/kb/documents` 在 Phase 1 中仅 admin 可访问
- `/kb/submissions` 中 submitter 只能看到自己的申请；admin 可看全部；`department_head_review` 下部门负责人可看本部门待审批申请
- `admin_review` 模式下，`department_head` 不获得额外的 KB 上传审批队列可见范围
- `list_reviews`、`get_review_detail`、`approve`、MCP `get_review_status` 全部复用统一 review access helpers；Web `export` 与 MCP `get_review_report` 在此基础上复用同一套完整报告放行 gate，不存在鉴权分叉
- `create_review()` 和 `create_review_with_progress()` 两个入口写入的 `department_id` / `approval_status` 行为一致
- 全局审批模式切换后，已有 pending `kb_upload_requests` 继续按 `approval_mode_snapshot` 处理，不会卡死

#### legacy MCP 回归验收

- 通过 `owner_im_subject` 匹配的旧 MCP 用户仍能读取自己的 review（legacy 兼容不丢失）
- 旧 MCP 用户不能通过 legacy 路径跨部门读取他人的 review
- MCP `get_review_report` 对 `approval_status = 'pending'` 的 run 返回 `409 / pending_approval`，并与 Web `export` 共享同一套完整报告放行 gate

#### unassigned 用户（`department IS NULL`）验收

- unassigned 用户只能看到自己创建的 review，看不到任何他人的 review（即使 `visibility_scope = 'shared'`）
- unassigned 用户只能检索 `kb_tier = 'system'` 和自己的 `kb_tier = 'personal'` 文档，看不到任何 `kb_tier = 'department'` 文档
- unassigned 用户不能执行审批操作（即使 `is_department_head = true`，department 为空时审批接口应返回 403）
- unassigned 用户在 `admin_review` 下只能提交 `personal` 申请；在 `department_head_review` 下不能提交 KB 上传

### Phase 2 验收

- files / library / artifact / MCP 对象 ACL 全部接入统一 policy
- 非 admin 不能跨部门浏览、引用、下载他部门文件或产物
- 前端页面不再出现“按钮能看见但接口 403”或“按钮被隐藏但接口还能成功”的不一致

---

## 8. 风险与注意事项

### 高风险点

- 如果把 `department` 作为参数向各层硬传，改动面会迅速失控
- 如果尝试删除或替换 `visibility_scope`，会波及多个非本期对象
- 如果在 Phase 1 就开放非 admin KB 管理，会把范围从“权限骨架”变成“产品权限重做”
- 如果不在后端导出接口做强校验，审批功能会失真
- 如果待审批上传仍提前创建 `kb_documents` 或进入索引队列，会形成“被拒绝但已可检索”的数据泄露

### 控制策略

- 权限逻辑只在统一 policy / resolver 中收口
- 前端优先消费后端返回的 `can_*` 显式能力字段
- Phase 1 只落主链路，不顺手扩产品范围

---

## 9. 明确假设

- 部门模型为单层结构，不做树状组织
- `admin` 永远为全局超管
- `skills` 永远为全局资产
- `department_head` 只用于审批，不引入新的平台管理能力
- admin 上传始终直入知识库，不做自审批
- `kb_upload_approval_mode` 是**全局设置**，Phase 1 不支持按部门配置不同审批模式
- pending `kb_upload_requests` 不做自动过期；Phase 1 依赖人工 approve/reject 处理 stale 申请
- 非 admin 无部门时视为 `unassigned`：
  - 只能访问 owner 自己的数据
  - 可以访问显式全局对象
  - 不能参与部门共享和审批

---

## 10. 评审历史记录

> **本节仅供追踪评审过程，不作为实施依据。所有已采纳决策均已回写正文。**

<details>
<summary>评审轮次摘要（点击展开）</summary>

### Round 1：Claude Code 初审（2026-03-27）

发现并已回写正文的问题：
- review 列表/详情缺部门过滤 → 4.2 新增统一 helper + 4.6 规则引用
- 双创建入口 → 4.6 明确点名两个函数
- AccessContext 冗余 → 4.2 冻结为只扩展 CurrentUser
- kb_tier DEFAULT 风险 → 4.1 改为 NULL + service 兜底
- departments 初始化规则 → 4.1 冻结旧字符串当 ID
- unassigned 验收缺失 → 7 补全

已修正的误判：
- ~~"MCP get_review_report 无 RBAC 检查"~~ → 实际有 `check_review_access()`，问题是旧语义

### Round 2：Codex 二次评审（2026-03-27）

确认 Round 1 的关键决策已正确回写正文。新增发现并已回写：
- F1 review 唯一执法点 → 4.2 冻结双函数形态（SQL builder + 单条判断）
- F2 双创建入口需点名 → 4.6（已在 Round 1 回写）
- F3 AccessContext 偏重 → 4.2（已在 Round 1 回写）
- F4 kb_tier 写入契约 → 4.1 + 4.5（已在 Round 1 回写）
- F5 departments 初始化 → 4.1（已在 Round 1 回写）
- F6 unassigned 验收 → 7（已在 Round 1 回写）

### Round 3：Codex 三次评审（2026-03-28）

确认无新 P0。新增发现并已回写：
- helper 技术形态冻结（list SQL vs 单条判断） → 4.2
- /users API 的 is_department_head 契约 → 4.7
- owner_im_subject 兼容策略 → 4.2
- approve/export 错误码语义 → 4.6
- legacy MCP 回归验收 → 7
- Section 10 压缩为历史记录

### Round 4：Claude Code 评审 Codex 修订版（2026-03-28）

Codex 在 R3 后对计划做了重大扩展，主要新增了 KB 上传审批系统。本轮评审聚焦这些新增内容。

**无新 P0。**

#### P1

**R4-1. KB 上传审批是显著的范围扩展，需确认与 Phase 1 "最少改动"目标的平衡**

原计划 2.3 是"Phase 1 不开放非 admin KB 上传管理"，现在改为"Phase 1 不开放非 admin 的 `system` 级 KB 管理"——约束明显放宽。新增内容：`kb_upload_requests` 表（12 字段）、`kb_upload_approval_mode` 设置（4 种模式）、5 个新 API 端点、3 种前端页面。这相当于在权限骨架之上叠了一个完整的审批工作流。

建议：这不是技术问题，是范围决策。如果团队认为 KB 入库审批是 Phase 1 的核心需求，那当前设计是合理的。但需要意识到这把 Phase 1 的实施量**至少增加了 40%**。

**R4-2. 待审批上传的文件在审批前可能通过 library 路径被访问**

提交流程（line 510-515）先调 `save_uploaded_files()` 保存文件到 `files` 表（`lifecycle_status = 'active'`），然后才决定是否创建 `kb_upload_requests`。虽然计划明确"不创建 kb_documents"，但 `files` 表中的记录已经存在且 `lifecycle_status = 'active'`。

当前代码中 `library.py` 的 `/files/upload` 端点（`library.py:140`）上传的文件对 owner 是可见的（`visibility_scope = 'user'`）。如果 submission 走的是同样的 `save_uploaded_files()`，那么：
- member 上传的 pending 文件在 library 文件列表中对该 member 可见
- 文件本身可通过 library 下载接口被访问
- 被 reject 后文件仍然留在磁盘和 `files` 表中

这不是严格的安全问题（owner 看自己的文件是合理的），但可能造成困惑。建议明确：
- submission 保存文件时用什么 `visibility_scope`（建议 `user`，owner 可见自己的原始文件）
- rejected 申请的文件是否需要清理（Phase 1 可以不做，但需标注为已知 debt）

**R4-3. `kb_upload_approval_mode` 是全局设置，不支持按部门差异化**

当前设计为 `system_settings` 全局键。如果药学部需要 `department_head_review` 但 ICU 需要 `disabled`，无法满足。

这在 Phase 1 是可接受的简化（与"单层部门模型"一致），但建议在 Section 9 明确假设中补一句。

**R4-4. `approval_mode_snapshot` 与审批时模式切换的边界**

`kb_upload_requests` 有 `approval_mode_snapshot`（line 263），但审批权限检查（line 527-531）按当前模式判断。如果 submission 时是 `admin_review`，审批前切到 `disabled`，这个 pending request 会怎样？审批接口返回 `409 kb_upload_approval_disabled`——request 就永远卡在 pending。

建议二选一冻结：
- **A)** 审批用 snapshot 模式判断权限——request 的生命周期自洽
- **B)** 模式切换时对所有 pending request 做处理（批量 reject 或批量 auto-approve）

#### P2

**R4-5. 没有 pending request 的过期/清理机制**

长期 pending 的 request 和对应文件会累积。Phase 1 可以不做自动清理，但建议加一条验收："admin 可以手动 reject stale requests"。

**R4-6. `kb_upload_requests` 的列表权限可以再细化一句**

验收（line 855）已写了 submitter/admin/department_head 的可见范围。但在 `admin_review` 模式下，department_head 能否看到本部门 pending submissions？当前描述不明确。建议补："`admin_review` 模式下 department_head 没有额外查看权限，仅 admin 可见全部 pending"。

#### 确认正确

| 新增设计 | 验证 |
|---------|------|
| `kb_upload_requests` 不创建 `kb_documents`，审批通过后才入库 | ✅ 正确——防止"被拒绝但已可检索"的泄露 |
| `save_uploaded_files()` 复用现有流程保存文件 | ✅ 合理——不重写文件存储逻辑 |
| 4 种审批模式语义清晰 | ✅ 模式矩阵（line 487-506）覆盖 admin/member/unassigned × 4 modes |
| "完整报告放行 gate"概念（line 664-676） | ✅ 优秀——干净分离"可见"和"可导出"两层权限 |
| helper 签名增加 `im_subject: Optional[str]`（line 360-368） | ✅ 干净——MCP 传值，Web 传 None |
| 提交/审批错误码完整（line 533-556） | ✅ 前端可稳定消费 |
| unassigned member 在各模式下的行为（line 501-506） | ✅ 覆盖完整 |
| 实施顺序第 8 步单独处理 KB 上传审批（line 833） | ✅ 合理——与权限骨架解耦 |

### Round 5：Claude Code 评审 Codex R4 修订版（2026-03-28）

**无新 P0，无新 P1。R4 提出的 4 条 P1 全部在正文中得到处理。**

#### R4 findings 处理确认

| R4 Finding | Codex 处理 | 验证 |
|-----------|-----------|------|
| R4-1 范围扩展确认 | 范围已确认纳入 Phase 1，实施顺序 step 8 独立切割 | ✅ 可接受——step 8 与权限骨架（step 1-7）解耦，可独立排期 |
| R4-2 待审批文件可通过 library 访问 | 正文补了"文件层可见性"说明（line 517-521）：Phase 1 不引入新 lifecycle_status，前端通过标签区分 | ✅ 合理取舍——owner 看到自己的原始文件不是安全问题，显式标注 debt |
| R4-3 审批模式是全局设置 | Section 9 补了明确假设（line 928） | ✅ 已冻结 |
| R4-4 模式切换与 pending request | 正文补了"模式切换语义"（line 539-544）：已有 pending request 按 snapshot 审批，不因模式切换卡死 | ✅ 关键决策已冻结 |

#### R4 P2 处理确认

| R4 Finding | Codex 处理 |
|-----------|-----------|
| R4-5 pending request 无过期机制 | Section 9 补了假设（line 929）：Phase 1 不做自动过期，依赖人工处理 |
| R4-6 admin_review 下 department_head 列表权限 | 正文补了"申请列表可见性"（line 546-551）+ 验收（line 877） |

#### 本轮新增观察（仅 P2，不阻塞收口）

**R5-1. rejected 申请的原始文件没有清理路径**

rejected 申请不创建 `kb_documents`（line 530-531），但 `save_uploaded_files()` 已将文件写入 `files` 表（`lifecycle_status = 'active'`）。Phase 1 不做清理是合理的（文件对 owner 仍有价值），但建议在 Phase 2 scope 中标注"rejected submission 的文件生命周期管理"。

**R5-2. `kb_upload_requests` 的 `approval_status` 与 `review_runs` 的 `approval_status` 同名但取值不同**

`review_runs.approval_status`：`none / pending / approved`
`kb_upload_requests.approval_status`：`pending / approved / rejected`

两者都叫 `approval_status` 但枚举不同（review 有 `none` 无 `rejected`，KB request 有 `rejected` 无 `none`）。这不是 bug，但实现时容易混淆。建议在代码中用不同的常量名区分（如 `REVIEW_APPROVAL_STATES` vs `KB_REQUEST_STATES`）。

#### 收口判断

计划已经过 5 轮评审，所有 P0 在 R2 前已清零，P1 在本轮全部冻结。正文中的每一个关键决策都有明确的"已冻结"标记，实施顺序和验收标准覆盖完整。

**建议状态改为"可实施"。**

</details>
