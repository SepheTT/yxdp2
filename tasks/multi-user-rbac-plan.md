# MedAI OS 多用户体系改造方案（定版 v4）

> 状态：**已定版**
> 创建时间：2026-03-18
> v4 修订：2026-03-18（根据 v3 审核修订 skill_ids 产品契约、shared-safe 三层序列化、MCP 技能列表、KB 权限全链收口、字段命名定名）

---

## 1. 平台定位

| 维度 | 定义 |
|------|------|
| **名称** | MedAI OS |
| **定位** | 医疗智能体创建、管理、应用一体化平台 |
| **目标用户** | 全院工作人员（药师、医生、护士、质控、感控、管理层…） |
| **核心模型** | 用户创建/安装**技能**，用技能对医疗文档进行**智能分析** |

### 1.1 核心术语映射

| 代码内部 | UI 面向用户 | 旧术语（废弃） |
|---------|-----------|--------------|
| `skill` | **技能** | 智能体 |
| `review` / `review_run` | **分析任务** | 点评任务 |
| `review_case` | **案例** | 病例/病历 |
| `finding` | **发现** | 点评发现 |
| `kb_document` | **知识文档** | 文献 |
| `skill_studio` | **技能工作室** | Skill Studio |
| `market` | **技能市场** | Skill 市场 |
| `general_task` | **通用任务** | — |
| 病历/病例文件 | **医疗文档** | 病历文件 |
| 患者ID | **案例标识** | 患者脱敏ID |
| 医生版报告 | **完整报告** | 医生版 |
| 临床指南 | **参考文献 / 知识文档** | 临床指南 |
| Pharmacy Review MVP API | **MedAI OS** | — |

### 1.2 UI 文字替换范围（~80 处）

| 位置 | 数量 | 说明 |
|------|------|------|
| 前端页面标题、表单标签、按钮文字 | ~50 处 | "点评"→"分析"、"病历"→"医疗文档"等 |
| 前端帮助文字、错误消息 | ~15 处 | |
| 后端应用名、API 描述 | ~5 处 | |
| 后端错误消息 | ~10 处 | |

---

## 2. 身份与认证契约（Canonical Principal）

### 2.1 单一真源

`users.user_id`（UUID）是系统内唯一的身份标识。所有链路最终必须解析到一个 `users` 行，产出统一的 `CurrentUser` 对象。

```
┌─────────────────────────────────────────────────────┐
│                   CurrentUser                        │
│  user_id: str      (= users.user_id, canonical)     │
│  role: str         (= users.role: admin/member/viewer) │
│  display_name: str                                   │
│  auth_method: str  (jwt/api_key/mcp/debug)          │
└─────────────────────────────────────────────────────┘
         ▲            ▲            ▲            ▲
         │            │            │            │
    JWT Token    API Key     MCP HMAC      Debug
    (主路径)    (自动化)    (IM 入口)    (本地开发)
```

### 2.2 四条链路映射规则

| 链路 | 输入 | 解析方式 | 产出 |
|------|------|---------|------|
| **JWT** | `Authorization: Bearer <jwt>` | 解码 JWT → `sub` 字段 | `users.user_id` |
| **API Key** | `Authorization: Bearer <token>` | SHA-256(token) → 查 `user_api_tokens.token_hash` | `user_api_tokens.user_id` → `users.user_id` |
| **MCP HMAC** | HMAC meta → `im_platform:im_user_id` | 查 `im_user_bindings.platform_user_id` | → `users.user_id`（外键） |
| **Debug** | `X-User-Id: xxx` + `AUTH_DEBUG_MODE=true` | 查 `users` 表验证存在 | `users.user_id` |

**关键变更**：
- `im_user_bindings.platform_user_id` 改为 `users.user_id` 的外键（当前是裸字符串）
- `AUTH_USER_TOKENS` 静态配置废弃，改为 `user_api_tokens` 表持久化
- `get_current_user()` 统一返回 `CurrentUser` 对象，不再返回裸 `user_id` 字符串

### 2.3 JWT 与 API Key 判定顺序

两者都通过 `Authorization: Bearer <token>` 传入：

```python
def get_current_user(authorization: str = Header(None), ...):
    token = extract_bearer(authorization)
    if not token:
        # fallback to debug mode...

    # 1. 尝试 JWT 解码（成功 = JWT）
    payload = try_decode_jwt(token)
    if payload:
        return load_user(payload["sub"])

    # 2. JWT 解码失败 → 尝试 API Key（hash 查表）
    user_id = lookup_api_key(sha256(token))
    if user_id:
        return load_user(user_id, auth_method="api_key")

    # 3. 都不匹配 → 401
    raise HTTPException(401, "invalid or expired token")
```

### 2.4 角色统一

| 旧命名 | 新命名 | 影响范围 |
|--------|--------|---------|
| `reviewer` | `member` | `im_user_bindings.role`、`tool_gate.py` ROLE_HIERARCHY/ROLE_GATE、MCP identity、`bootstrap.py` 种子数据 |

全局 rename，不做映射。`ROLE_HIERARCHY = {"viewer": 0, "member": 1, "admin": 2}`。

### 2.5 认证传输方案

**决策：Bearer Token in localStorage，不用 httpOnly cookie。**

| 项目 | 设计 |
|------|------|
| Token 存储 | 前端 `localStorage`（现有模式，改造最小） |
| 请求方式 | `Authorization: Bearer <token>`（现有模式） |
| 有效期 | 24h（内部系统可接受） |
| Refresh Token | 不做（简化） |
| 登出 | 前端清 `localStorage`；服务端可选 token blacklist（Redis） |
| CSRF | 不需要（不用 cookie 传 token） |

### 2.6 前端路由守卫

> **不用 Next.js middleware.ts**（服务端/Edge 无法读取 localStorage）。改为客户端 AuthGuard 组件。

```tsx
// client-layout.tsx 中包裹所有需要登录的路由
function AuthGuard({ children }) {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const token = getAuthToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    // 可选：解析 JWT payload 检查过期
    setReady(true);
  }, []);
  if (!ready) return <LoadingSpinner />;
  return children;
}
```

- `/login` 页面不套 AuthGuard
- 角色守卫同样在 AuthGuard 内：从 JWT payload 或 AuthContext 读 role，viewer 访问 admin 页面 → redirect
- 未 ready 前展示 loading spinner（避免闪屏）

### 2.7 前端认证全局收口清单

> 除 `lib/api.ts` 的 `userHeaders()` 外，以下文件有直接拼 header 的调用点，必须统一改造。

| 文件 | 行号 | 当前做法 | 改为 |
|------|------|---------|------|
| `lib/api.ts` | 466-475 | `userHeaders()` 注入 `Authorization` + `X-User-Id` | 删除 `X-User-Id`，只保留 `Authorization` |
| `lib/api.ts` | 432-433, 954 等 ~25 处 | `adminHeaders()` 注入 `X-Admin-Token` | **PR1 保留不动**；PR2 后端迁移到 `require_role("admin")` 后再废弃 |
| `skill-studio/ai-create/page.tsx` | 241-244 | 手动拼 `Authorization` + `X-User-Id`（SSE） | 调用统一 `authHeaders()` |
| `components/skill-editor/TestRunner.tsx` | 133-136 | 手动拼 `Authorization` + `X-User-Id`（SSE） | 调用统一 `authHeaders()` |
| `components/skill-editor/ModelConfigPanel.tsx` | 44-47 | 手动拼 `Authorization` + `X-User-Id` | 调用统一 `authHeaders()` |
| `chat/[sessionId]/page.tsx` | 213-215 | 手动拼 `Authorization` + `X-User-Id`（SSE） | 调用统一 `authHeaders()` |

**`authHeaders()`**：新增的统一函数，只返回 `{ Authorization: Bearer <token> }`。所有 SSE 流式请求和普通请求统一使用。

### 2.8 认证降级链

```python
def get_current_user():
    # 1. JWT Token（主路径）
    # 2. API Key（SHA-256 hash 查 user_api_tokens 表）
    # 3. (未来) SSO Token
    # 4. AUTH_DEBUG_MODE=true → X-User-Id header → 查 users 表验证
    # 5. 都不匹配 → 401
```

---

## 3. 角色体系

### 3.1 角色定义

| 角色 | 代码名 | 中文名 | 定位 | 角色层级 |
|------|--------|--------|------|---------|
| **admin** | `admin` | 管理员 | 平台运维、系统技能管理、用户管理 | 2 |
| **member** | `member` | 成员 | 标准活跃用户——创建技能、运行分析、上传文件、AI 对话 | 1 |
| **viewer** | `viewer` | 访客 | 只读——查看被分享的分析结果、浏览市场、AI 对话（工具受限） | 0 |

### 3.2 完整权限矩阵

#### 技能（Skills）

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 浏览技能列表（名称+描述） | ✅ 全部 | ✅ 自己的 + system + shared | ✅ system + shared |
| 查看技能代码/规则 | ✅ 全部 | ✅ **仅自己创建的** | ❌ |
| 创建技能 | ✅ | ✅ | ❌ |
| 编辑/删除自己的技能 | ✅ | ✅ | ❌ |
| 编辑/删除系统级技能 | ✅ | ❌ | ❌ |
| 分享自己的技能（→shared） | ✅ | ✅ | ❌ |
| 导出技能（SKILL.md） | ✅ 全部 | ✅ **仅自己创建的** | ❌ |
| 使用技能工作室（AI 创建/评估/调试） | ✅ 全部技能 | ✅ 仅自己的技能 | ❌ |

#### 分析任务（原 Reviews）

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 创建分析任务（选择技能 + 上传文档） | ✅ | ✅ | ❌ |
| 批量分析 | ✅ | ✅ | ❌ |
| 查看自己的分析结果 | ✅ | ✅ | — |
| 查看 shared 分析结果（shared-safe 视图，见 §5.8） | ✅ | ✅ | ✅ |
| 查看全部分析结果 | ✅ | ❌ | ❌ |
| 导出报告（shared 时用 shared-safe 模板） | ✅ | ✅ 自己的 + shared | ✅ shared |
| 分享分析结果（→shared） | ✅ | ✅ | ❌ |
| 重试失败的分析 | ✅ | ✅ 仅自己的 | ❌ |

#### 通用任务

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 创建通用任务 | ✅ | ✅ | ❌ |
| 查看自己的任务结果 | ✅ | ✅ | — |
| 查看全部 | ✅ | ❌ | ❌ |

#### AI 对话

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 创建对话 | ✅ | ✅ | ✅ |
| 查看自己的对话 | ✅ | ✅ | ✅ |
| 查看他人对话 | ❌ | ❌ | ❌ |
| 对话中使用 search_kb 工具 | ✅ | ✅ | ✅ |
| 对话中使用 list_skills 工具 | ✅ | ✅ | ✅ |
| 对话中使用 run_skill 工具 | ✅ | ✅ | **❌** |

#### 资料库（文件管理）

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 上传文件 | ✅ | ✅ | ❌ |
| 管理自己的文件/文件夹 | ✅ | ✅ | — |
| 查看 system/shared 文件 | ✅ | ✅ | ✅ |
| 管理系统级文件 | ✅ | ❌ | ❌ |

#### 知识库

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 上传文档到系统知识库 | ✅ | ❌ | ❌ |
| 上传文档到个人知识库 | ✅ | ✅ | ❌ |
| 搜索知识库 | ✅ | ✅ | ✅ |
| reparse/reindex 自己的 KB 文档 | ✅ | ✅ | ❌ |
| reparse/reindex 系统 KB / reindex-all | ✅ | ❌ | ❌ |
| 知识库绑定到自己的技能 | ✅ | ✅ | ❌ |

#### 技能市场

| 功能 | admin | member | viewer |
|------|:---:|:---:|:---:|
| 浏览市场 | ✅ | ✅ | ✅ |
| 安装技能 | ✅ | ✅ | ❌ |
| 发布技能到市场 | ✅ | ✅ | ❌ |
| 市场管理（审核/上下架） | ✅ | ❌ | ❌ |

#### 管理功能 / 个人中心

（与 v2 相同，略）

---

## 4. 菜单结构

（与 v2 §4 相同，略）

---

## 5. 数据模型设计

### 5.1 新增表：users

```sql
CREATE TABLE users (
    user_id       VARCHAR PRIMARY KEY,
    username      VARCHAR NOT NULL UNIQUE,
    display_name  VARCHAR,
    email         VARCHAR UNIQUE,
    password_hash VARCHAR NOT NULL,           -- bcrypt
    role          VARCHAR NOT NULL DEFAULT 'member',  -- admin / member / viewer
    department    VARCHAR,                    -- 预留科室
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    VARCHAR NOT NULL,
    updated_at    VARCHAR NOT NULL
);
```

### 5.2 新增表：user_api_tokens

```sql
CREATE TABLE user_api_tokens (
    token_id     VARCHAR PRIMARY KEY,
    user_id      VARCHAR NOT NULL REFERENCES users(user_id),
    token_prefix VARCHAR(8) NOT NULL,         -- 前 8 字符掩码
    token_hash   VARCHAR NOT NULL,            -- SHA-256
    name         VARCHAR DEFAULT 'default',
    last_used_at VARCHAR,
    created_at   VARCHAR NOT NULL,
    revoked_at   VARCHAR                      -- 非空=已撤销
);
CREATE INDEX idx_api_tokens_hash ON user_api_tokens(token_hash) WHERE revoked_at IS NULL;
CREATE INDEX idx_api_tokens_user ON user_api_tokens(user_id);
```

### 5.3 现有表改造

| 表 | 新增列 | 说明 |
|----|--------|------|
| `review_runs` | `owner_user_id VARCHAR` | 分析任务归属 |
| `review_runs` | `visibility_scope VARCHAR DEFAULT 'user'` | 可见性 |
| `review_runs` | `skill_ids_json TEXT` | 新增，与 `review_types_json` **并存**（双栈过渡，待 graph 完全脱钩后再评估移除旧列） |
| `review_cases` | `owner_user_id VARCHAR` | 案例归属 |
| `skills` | `owner_user_id VARCHAR DEFAULT 'system'` | 技能归属 |
| `skills` | `visibility_scope VARCHAR DEFAULT 'system'` | 可见性 |
| `kb_documents` | 已有 `owner_user_id` + `visibility_scope` | 去掉硬编码 `"system"` |
| `general_runs` | 已有 `user_id` | service 层补防守 |
| `im_user_bindings` | `platform_user_id` 改为 `users.user_id` 外键 | 身份统一 |
| `im_user_bindings` | `role` 值域 `reviewer` → `member` | 角色统一 |

### 5.4 统一可见性 Policy（visibility_policy.py）

> **所有数据访问路径**必须通过统一 policy 函数，不允许各模块自己拼 SQL。

```python
# backend/app/services/visibility_policy.py（新增）

def visibility_where(
    *,
    user_id: str,
    role: str,
    table_alias: str = "",
) -> tuple[str, list]:
    """统一可见性 SQL 片段。

    admin  → 全部
    member → owner=me OR scope IN ('shared', 'system')
    viewer → scope IN ('shared', 'system')
    """
    prefix = f"{table_alias}." if table_alias else ""
    if role == "admin":
        return "TRUE", []
    if role == "viewer":
        return f"{prefix}visibility_scope IN ('shared', 'system')", []
    return (
        f"({prefix}owner_user_id = %s OR {prefix}visibility_scope IN ('shared', 'system'))",
        [user_id],
    )
```

**全量消费方切换清单**：

| 文件 | 当前做法 | 改为 |
|------|---------|------|
| `services/library_file_service.py` | 自定义 `_visibility_where()` | 调用统一 `visibility_where()` |
| `services/library_access_service.py` | 自定义可见性逻辑 | 调用统一 |
| `api/v1/chat.py:134` `_fetch_referenced_rows()` | 硬编码 `default`/`legacy_default` | 调用统一 |
| `services/general_task_service.py:319` `_resolve_runtime_files()` | 硬编码 `default`/`legacy_default` | 调用统一 |
| `services/review_service.py` list/get | 无过滤 | 调用统一 |
| `services/kb_service.py` list | 无过滤 | 调用统一 |

### 5.5 统一技能访问 Policy（skill_access_policy.py）

> owner 判断、代码隐藏、导出权限统一在 policy 层。

**owner 判断**：统一用 `owner_user_id`（新增列），不再读 `updated_by`。admin 判断用 `current_user.role == "admin"`，不硬编码字符串 `"admin"`。

**代码字段隐藏完整清单**（非 owner 且非 admin 时隐藏）：

| 隐藏字段 | 所在表 | 说明 |
|---------|--------|------|
| `compiled_dsl_json` | `skill_versions` | 编译后的 DSL 规则 |
| `rule_templates_json` | `skill_versions` | 规则模板 |
| `risk_mapping_rules_json` | `skill_versions` | 风险映射规则 |
| `logic_notes` | `skill_versions` | 逻辑说明 |
| `contraindication_notes` | `skill_versions` | 禁忌说明 |
| `input_schema_json` | `skill_versions` | 输入 schema |
| `output_schema_json` | `skill_versions` | 输出 schema |
| `agent_policy_json` | `skill_versions` | Agent 策略配置 |
| `skill_md_path` + 对应文件内容 | `skill_versions` | SKILL.md |
| `validation_messages_json` | `skill_versions` | 验证详情 |
| `bundle_root_path` | `skill_versions` | 包路径 |

**受影响端点**：
- `GET /skills/{id}` → 调用 `serialize_skill_detail()`
- `GET /skills/{id}/versions` → 版本列表中隐藏代码字段
- `GET /skills/{id}/export` → 调用 `check_skill_export()`，非 owner 且非 admin → 403
- `PATCH /skills/{id}` → 调用 `check_skill_edit()`
- `DELETE /skills/{id}` → 调用 `check_skill_edit()`

### 5.6 数据隔离完整清单

| 表 | 隔离方式 | 当前状态 |
|----|---------|---------|
| `review_runs` | `owner_user_id` + `visibility_scope` + `visibility_where()` | ❌ 需新增列 |
| `review_cases` | `owner_user_id` | ❌ 需新增列 |
| `findings` | 通过 JOIN `review_runs` 级联 | ✅ 不需加列 |
| `evidence_links` | 通过 JOIN `review_runs` 级联 | ✅ 不需加列 |
| `audit_runs` | 通过 JOIN `review_runs` 级联 | ✅ 不需加列 |
| `skills` | `owner_user_id` + `visibility_scope` + `skill_access_policy` | ❌ 需新增列 |
| `skill_versions` | 通过 `skills` 外键继承 + `serialize_skill_detail()` 字段过滤 | ✅ 不需加列 |
| `kb_documents` | `owner_user_id` + `visibility_scope` + `visibility_where()` | 🟡 有列，需改逻辑 |
| `general_runs` | `user_id`（已有）+ service 层 owner 检查 | 🟡 需补防守 |
| `chat_sessions` | `user_id`（已有） | ✅ 已隔离 |
| `chat_messages` | 通过 `chat_sessions.user_id` 级联 | ✅ 已隔离 |
| `files` | `owner_user_id` + `visibility_scope` | ✅ 已隔离（需切换到统一 policy） |
| `library_folders` | `owner_user_id` + `visibility_scope` | ✅ 已隔离（需切换到统一 policy） |
| `skill_installs` | `user_id`（已有） | ✅ 已隔离 |
| `skill_eval_*` (4 张表) | 本次不做隔离（admin 功能） | ⏳ 后续 |
| `data_table_query_log` | 本次不做隔离 | ⏳ 后续 |

### 5.7 运行时 KB 权限（全链统一收口）

> 当前 `pre_retrieve_kb` 和 `retrieve_evidence` **各自独立调用** `resolve_readable_doc_ids()`。改造后统一为：graph 启动前预过滤一次，全链复用。

**当前状态**：
- `pre_retrieve_kb.py:100` → `resolve_readable_doc_ids(conn, user_id=user_id)`
- `retrieve_evidence.py:532` → `resolve_readable_doc_ids(conn, user_id=user_id)`
- 两次调用独立执行，理论上结果一致但存在重复计算和不一致风险

**改造后**：

```python
# review_service.py → create_review_with_progress()

# graph 启动前：预过滤一次，写入 runtime_options
accessible_kb_ids = resolve_readable_doc_ids(
    conn, user_id=user_id, is_admin=(role == "admin")
)

state = {
    ...
    "runtime_options": {
        ...
        "_accessible_kb_doc_ids": accessible_kb_ids,
    }
}
```

**两个节点统一改为读预过滤结果**：

| 节点 | 当前做法 | 改为 |
|------|---------|------|
| `pre_retrieve_kb.py:99-100` | 自行调用 `resolve_readable_doc_ids()` | 从 `runtime_options._accessible_kb_doc_ids` 读取 |
| `retrieve_evidence.py:531-532` | 自行调用 `resolve_readable_doc_ids()` | 从 `runtime_options._accessible_kb_doc_ids` 读取 |

这样前置 reasoning 和最终证据绑定使用完全相同的 KB 范围。

**Graph 结构（节点/边/条件路由）零改动**。两个节点内部从"自行查询"改为"读预过滤参数"，逻辑等价。

### 5.8 Shared-Safe 三层统一序列化

> Shared-safe 不是简单 `pop()` 字段，而是**列表、详情、导出**三层统一的数据转换。

#### 5.8.1 字段命名定名

> API 字段名保持 `patient_id_masked` 不变，仅 UI 文案显示为"案例标识"。shared-safe 裁剪代码使用真实字段名。

| 概念 | API/TS 字段名（不改） | UI 显示文案（改） |
|------|---------------------|-----------------|
| 病例名称 | `case_name` | 案例名称 |
| 患者脱敏ID | `patient_id_masked` | 案例标识 |
| 点评类型 | `review_types` | 分析类型 |
| 医生版报告 | `doctor_report` | 完整报告 |

#### 5.8.2 列表层 shared-safe（list_reviews）

当前 `list_reviews()` 直接返回 `case_name` 和 `patient_id_masked`，shared 用户在列表页就能看到病例信息。

```python
def to_shared_safe_list_item(item: dict) -> dict:
    """列表项 shared-safe 转换"""
    item["case_name"] = f"共享分析 #{item['run_id'][:6]}"
    item.pop("patient_id_masked", None)
    return item
```

在 `list_reviews()` 返回结果时，对 `visibility_scope != 'user'` 且 `owner_user_id != current_user` 的条目调用此转换。

#### 5.8.3 详情层 shared-safe（get_review_detail）

> `to_shared_safe_detail()` 必须覆盖当前详情接口返回的**所有可能携带病例信息的字段**。

```python
def to_shared_safe_detail(detail: dict) -> dict:
    """详情 shared-safe 转换——完整覆盖所有病例信息字段"""

    # ── 0. 顶层标记（前端和导出分支都依赖此标记） ──
    detail["is_shared_safe"] = True

    # ── 1. 病例元数据 ──
    detail["case_name"] = f"共享分析 #{detail['run_id'][:6]}"
    detail.pop("patient_id_masked", None)
    detail.pop("parsed_text", None)
    detail.pop("patient_facts", None)
    detail.pop("clinical_decision_facts", None)

    # ── 2. 原始 JSON 字段（可能内含病例文本）──
    detail.pop("aggregated_findings_json", None)
    detail.pop("missing_facts_raw_json", None)

    # ── 3. findings 中的病例关联字段 ──
    for finding in detail.get("findings", []):
        # 3a. 过滤 source_scope="case" 的证据
        kb_only_evidence = [
            e for e in finding.get("evidence", [])
            if e.get("source_scope") != "case"
        ]
        finding["evidence"] = kb_only_evidence

        # 3b. citation_summary 和 conclusion_text 从 kb-only 证据重新生成
        finding["citation_summary"] = _rebuild_citation_summary(kb_only_evidence)
        finding["conclusion_text"] = _rebuild_conclusion_text(finding, kb_only_evidence)

        # 3c. trigger_conditions 和 reasoning_path 可能包含病例具体内容
        #     （如"患者张某，68岁"、"当前用药方案：..."）——对 shared 用户不返回
        finding.pop("trigger_conditions", None)
        finding.pop("trigger_conditions_json", None)
        finding.pop("reasoning_path", None)

    # ── 4. doctor_report：对 shared 用户不返回 items 明细 ──
    #   reason / plain_reason 均从 reasoning_path 解析而来，必然携带病例文本。
    #   逐字段清洗不可靠——直接不返回 items 明细，只保留 headline + counts 摘要。
    dr = detail.get("doctor_report") or {}
    dr.pop("items", None)
    dr.pop("markdown", None)
    dr["_shared_safe"] = True

    # ── 5. 原始文件不可下载 ──
    detail.pop("case_files", None)

    # ── 6. 引用统计清零病历部分 ──
    detail["case_record_citation_count"] = 0
    detail["citation_mix_ratio"] = 1.0

    return detail


def _rebuild_citation_summary(kb_only_evidence: list[dict]) -> list[str]:
    """从 kb-only evidence 重新生成 citation_summary（最多 4 条）"""
    # 复用 _format_evidence_ref() 的逻辑，只传入 kb evidence
    return [_format_evidence_ref(e) for e in kb_only_evidence[:4]]


def _rebuild_conclusion_text(finding: dict, kb_only_evidence: list[dict]) -> str:
    """从过滤后的 finding + kb evidence 重新生成 conclusion_text"""
    # 复用 _build_conclusion_text() 的逻辑，传入重建的 citation_summary
    summary = _rebuild_citation_summary(kb_only_evidence)
    return _build_conclusion_text_from(finding, summary)
```

> **关键设计决策**：
> - `citation_summary` 和 `conclusion_text` **从 kb-only evidence 重新生成**，不做字符串过滤。
> - **两个标记的职责**：`detail["is_shared_safe"]` = 顶层标记，前端渲染分支和导出分支据此切换；`doctor_report["_shared_safe"]` = doctor_report 子结构标记，导出 doctor_markdown 时据此选择摘要模板。两个标记都在 `to_shared_safe_detail()` 中设置。

#### 5.8.4 导出层 shared-safe

当前 `report_service.py` 的 `export_report()` 不接受 `current_user`，无法生成 shared-safe 报告。

**改造**：

```python
# report_service.py
def export_report(conn, run_id: str, fmt: str, *, current_user: CurrentUser) -> tuple[str, str]:
    detail = get_review_detail(conn, run_id, current_user=current_user)
    # get_review_detail 内部已根据 owner/shared 做了 to_shared_safe_detail()
    # 此时 detail 已是 shared-safe 版本（如果非 owner 非 admin）

    if fmt == "doctor_markdown":
        if detail.get("doctor_report", {}).get("_shared_safe"):
            # 重新生成不含病历引文的 markdown
            return _build_shared_safe_doctor_markdown(detail), "text/markdown"
        return detail["doctor_report"]["markdown"], "text/markdown"
    ...
```

**实施项**：`report_service.py` 签名加 `current_user`，导出端点传入。

#### 5.8.5 完整字段矩阵

| 字段 | owner | shared 他人看 | admin |
|------|:---:|:---:|:---:|
| `run_id` | ✅ | ✅ | ✅ |
| `case_name` | ✅ 原始 | **替换为 `共享分析 #xxxxxx`** | ✅ |
| `patient_id_masked` | ✅ | **❌ 隐藏** | ✅ |
| `status` / `final_outcome` | ✅ | ✅ | ✅ |
| `created_at` / `duration_ms` | ✅ | ✅ | ✅ |
| `operator` | ✅ | ✅ 显示名 | ✅ |
| `findings` | ✅ | ✅ | ✅ |
| `findings[].evidence (source_scope=case)` | ✅ | **❌ 过滤掉** | ✅ |
| `findings[].evidence (source_scope=kb)` | ✅ | ✅ | ✅ |
| `findings[].trigger_conditions` | ✅ | **❌ 删除** | ✅ |
| `findings[].reasoning_path` | ✅ | **❌ 删除** | ✅ |
| `findings[].citation_summary` | ✅ | **从 kb-only evidence 重新生成** | ✅ |
| `findings[].conclusion_text` | ✅ | **从 kb-only evidence 重新生成** | ✅ |
| `aggregated_findings_json` | ✅ | **❌ 删除** | ✅ |
| `missing_facts_raw_json` | ✅ | **❌ 删除** | ✅ |
| `doctor_report.items`（整个列表） | ✅ | **❌ 不返回**（含 reason/plain_reason/case_condition/regimen/case_evidence 均来自 reasoning_path） | ✅ |
| `doctor_report.headline` + `counts` | ✅ | ✅ 保留摘要 | ✅ |
| `doctor_report.markdown` | ✅ | **❌ 不返回** | ✅ |
| `case_record_citation_count` | ✅ | **归零** | ✅ |
| 原始上传文件 | ✅ 可下载 | **❌ 不可下载** | ✅ |
| `parsed_text` | ✅ | **❌ 隐藏** | ✅ |
| `patient_facts` | ✅ | **❌ 隐藏** | ✅ |

#### 5.8.6 前端与类型契约配合改造

> shared-safe 后端裁剪会导致 API 响应 shape 变化，前端必须配套改造，不能只靠字段缺失容错。

**后端 schema 改造**（`schemas/reviews.py`）：

`ReviewDetailResponse` / `DoctorReport` / `FindingItem` 等 schema 中，所有 shared-safe 会删除的字段必须标为 `Optional`。新增 `is_shared_safe: bool` 标记字段，前端据此切换渲染模式。

**前端类型改造**（`lib/api.ts`）：

```typescript
// FindingItem 中以下字段改为可选
trigger_conditions?: object;
reasoning_path?: string;
citation_summary?: string[];
conclusion_text?: string;

// DoctorReport 中 items 和 markdown 改为可选
interface DoctorReport {
  headline: string;
  counts: { issue: number; needs_plan: number; ok: number; insufficient: number };
  items?: DoctorReportItem[];   // shared-safe 时不返回
  markdown?: string;            // shared-safe 时不返回
  _shared_safe?: boolean;
}

// ReviewDetail 新增标记
is_shared_safe?: boolean;
```

**前端详情页改造**（`reviews/[runId]/page.tsx`）：

| 区块 | 当前渲染 | shared-safe 时 |
|------|---------|---------------|
| 触发条件卡片 | 渲染 `trigger_conditions` | **隐藏整个卡片**（字段不存在） |
| 推理链路 | 渲染 `reasoning_path` | **隐藏整个区块** |
| 医生版报告明细 | 遍历 `doctor_report.items` | **显示摘要视图**（headline + counts，无明细列表） |
| 病历证据标签页 | 渲染 `source_scope=case` 的证据 | **隐藏标签页**（无 case 证据） |
| 病例元数据栏 | 显示 `case_name` + `patient_id_masked` | case_name 已替换、patient_id_masked 不显示 |

**前端列表页**（`reviews/page.tsx`）：

列表 API 已返回 shared-safe 数据（case_name 替换、patient_id_masked 删除），前端对 `patient_id_masked` 为空时不显示该列即可。

**纳入 PR4 实施项。**

#### 5.8.7 导出路径完整覆盖

> `report_service.export_report()` 有两条导出路径，shared-safe 时**两条都必须基于已清洗的 detail**。

当前真实实现（格式名为 `"markdown"` 和 `"doctor_markdown"`）：
- `fmt="doctor_markdown"` → 调用 `export_doctor_markdown(conn, run_id)` → 内部重新取详情
- `fmt="markdown"` (默认) → 调用 `export_review_markdown(conn, run_id)` → 内部重新取详情并渲染 reasoning_path / trigger_conditions

**改造后**：两条路径都必须接收 `current_user`，从已清洗的 detail 生成，不再独立重取。格式名保持现有 `"markdown"` / `"doctor_markdown"`，不引入新名称。

```python
# report_service.py
def export_report(conn, run_id: str, fmt: str, *, current_user: CurrentUser) -> tuple[str, str]:
    # 统一获取 detail（内部已根据 owner/shared 做了 to_shared_safe_detail）
    detail = get_review_detail(conn, run_id, current_user=current_user)

    if fmt == "doctor_markdown":
        if detail.get("doctor_report", {}).get("_shared_safe"):
            # shared：只输出 headline + counts 摘要
            return _build_shared_safe_doctor_markdown(detail), "text/markdown"
        return detail["doctor_report"]["markdown"], "text/markdown"

    # fmt="markdown"（默认，即当前已有的普通报告导出格式名）
    if detail.get("is_shared_safe"):
        # shared：从已清洗的 detail 生成，不含 trigger_conditions/reasoning_path/case 证据
        return _build_shared_safe_review_markdown(detail), "text/markdown"
    return _build_full_review_markdown(detail), "text/markdown"
```

**关键约束**：`export_doctor_markdown()` 和 `export_review_markdown()` 不再直接接收 `run_id` 独立查数据库。所有导出都基于 `get_review_detail()` 返回的（可能已清洗的）detail 对象。

**纳入 PR4 实施项。**

### 5.9 KB 上传权限拆分

| 端点 | 角色 | 行为 |
|------|------|------|
| `POST /kb/documents`（现有改造） | admin | 上传到系统级 KB |
| `POST /kb/my-documents`（新增） | member+ | 上传到个人 KB（`visibility_scope='user'`, `owner=当前用户`） |

**个人 KB 规则**：
- member 可以上传、删除自己的 KB 文档
- member 可以 reparse/reindex 自己的 KB 文档（`kb_service.py` 函数签名加 `current_user`，检查 `owner_user_id`）
- member 不能操作系统/他人的 KB 文档
- `reindex-all` 仍然 admin only

### 5.10 Viewer Chat 工具门控

```python
TOOL_ROLE_GATE = {
    "search_knowledge_base": "viewer",   # viewer 可用
    "list_review_skills": "viewer",      # viewer 可用
    "run_skill": "member",               # viewer 不可用
}

# tool_context 新增 role
tool_context = {"user_id": user_id, "role": current_user.role, ...}

# 执行前检查
def execute_tool(tool_name, args, context):
    min_role = TOOL_ROLE_GATE.get(tool_name, "admin")
    if ROLE_HIERARCHY[context["role"]] < ROLE_HIERARCHY[min_role]:
        return {"error": "权限不足，当前角色无法使用此工具"}
    ...
```

---

## 6. ReviewType 废弃方案（双栈过渡）

### 6.1 skill_ids 产品契约

> 定义"哪些技能可以进入分析流程"，以及选择约束。

**规则**：
1. **只有分析型技能**可进入分析流程：`execution_profile = 'medical_strict'` 且 `applicable_review_type != 'general_task'`
2. **每个 `applicable_review_type` 最多选一个技能**：因为 graph 内部 bundle 按 review_type 做 key，同类型多个技能只会保留一个
3. **必须有 published version**：保留现有 `_assert_selected_skills()` 的校验逻辑
4. **用户必须有访问权限**：通过 `visibility_where()` 校验

前端技能选择器和 MCP 工具都必须遵守这些约束。

### 6.2 过渡架构

```
外部 API (前端/MCP) ──── skill_ids ────→ API 层
                                          │
                         ┌────────────────┤
                         │                │
                  桥接: skills.            写入 runtime_options.
                  applicable_review_type   selected_skill_ids
                         │                │
                         ▼                ▼
内部 Graph ──── review_types ────→ 不变    selected_skill_ids → 优先选技能
```

### 6.3 桥接与验证函数

```python
def validate_and_prepare_graph_input(
    conn, skill_ids: list[str], *, current_user: CurrentUser
) -> dict:
    """API 层：验证 skill_ids 并生成 graph 输入。

    验证规则：
    1. 所有技能必须存在且用户有访问权限
    2. 只允许分析型技能（execution_profile='medical_strict', applicable_review_type!='general_task'）
    3. 每个 applicable_review_type 最多一个技能
    4. 每个技能必须有 published version
    """
    # 1. 查技能 + 权限过滤
    vis_sql, vis_params = visibility_where(
        user_id=current_user.user_id, role=current_user.role)
    rows = fetch_all(conn,
        f"""SELECT skill_id, applicable_review_type, execution_profile
            FROM skills
            WHERE skill_id = ANY(%s) AND ({vis_sql})""",
        (skill_ids, *vis_params))

    found_ids = {r["skill_id"] for r in rows}
    denied = set(skill_ids) - found_ids
    if denied:
        raise HTTPException(403, f"no access to skills: {denied}")

    # 2. 只允许分析型技能
    for r in rows:
        if r["execution_profile"] != "medical_strict":
            raise HTTPException(400, f"skill {r['skill_id']} is not an analysis skill")
        if r["applicable_review_type"] == "general_task":
            raise HTTPException(400, f"skill {r['skill_id']} is a general task skill, not for analysis")

    # 3. 每个 review_type 最多一个
    review_types = [r["applicable_review_type"] for r in rows]
    if len(review_types) != len(set(review_types)):
        raise HTTPException(400, "cannot select multiple skills with the same analysis type")

    # 4. 每个技能必须有 published version（复用现有校验逻辑）
    _assert_published_versions(conn, skill_ids)

    return {
        "review_types": review_types,
        "runtime_options": {
            "selected_skill_ids": skill_ids,
        }
    }
```

> **注意**：桥接使用 `skills.applicable_review_type`（现有列），不是 `skill_versions.meta_json`（不存在）。`selected_skill_ids` 写入 `runtime_options` 后，`load_skill_version` 节点已有的 `_find_selected_published_skill()` 会优先使用用户选中的技能。

### 6.4 MCP 路径统一

#### 6.4.1 MCP create_review 改收 skill_ids

```python
# mcp/tools.py create_review 工具
# 当前：接受 review_types
# 改为：接受 skill_ids，调用 validate_and_prepare_graph_input() 桥接
```

#### 6.4.2 MCP 需要新增"列出分析技能"能力

当前 `list_available_skills`（`mcp/tools.py:510`）是给 `run_general_task` 用的通用技能列表，且 `SOURCE_SKILL_MATRIX["review-assistant"]` 不允许调用它。

**改造方案**：新增 `list_analysis_skills` MCP 工具。

```python
# mcp/tools.py 新增工具
def list_analysis_skills(args: dict, *, context: dict) -> str:
    """列出当前用户可用的分析型技能"""
    # 只返回 execution_profile='medical_strict' 且 applicable_review_type!='general_task' 的技能
    # 按 visibility_where() 过滤
    ...

# tool_gate.py 更新
GLOBAL_WHITELIST = {..., "list_analysis_skills"}
ROLE_GATE["list_analysis_skills"] = "viewer"  # viewer 也能列出（但不能运行）
SOURCE_SKILL_MATRIX["review-assistant"] = {
    "create_review", "get_review_status", "get_review_report",
    "list_reviews", "list_analysis_skills",  # 新增
}
```

MCP 用户选技能流程：`list_analysis_skills` → 选择 skill_ids → `create_review(skill_ids=[...])`

#### 6.4.3 MCP 对象级 ACL 统一

MCP ACL 从 `owner_im_subject` 切换到 `owner_user_id` + `visibility_scope`：

```python
# mcp/acl.py check_review_access()
def check_review_access(conn, *, run_id: str, identity: McpIdentity) -> Optional[str]:
    run = fetch_one(conn,
        "SELECT owner_user_id, visibility_scope FROM review_runs WHERE run_id = %s",
        (run_id,))
    if not run:
        return "NOT_FOUND"
    if identity.role == "admin":
        return None
    if run["owner_user_id"] == identity.platform_user_id:
        return None
    if run["visibility_scope"] in ("shared", "system"):
        return None
    return "OWNER_MISMATCH"
```

`owner_im_subject` 列保留但降级为审计字段。Web 和 MCP 统一走 `owner_user_id` + `visibility_scope`。

### 6.5 改造层次

| 层 | 改造 | Graph 内部影响 |
|----|------|--------------|
| **Schema** | `CreateAnalysisRequest.review_types` → `skill_ids` | 无 |
| **BatchSchema** | `BatchReviewRequest.review_types` → `skill_ids` | 无 |
| **API** | 接收 `skill_ids`，调用 `validate_and_prepare_graph_input()` | 无 |
| **review_service** | `create_review_with_progress()` 接受 `skill_ids`，桥接 | 无 |
| **MCP tools** | `create_review` 改收 `skill_ids`；新增 `list_analysis_skills` | 无 |
| **MCP ACL** | `check_review_access()` → `owner_user_id` + `visibility_scope` | 无 |
| **MCP tool_gate** | GLOBAL_WHITELIST + SOURCE_SKILL_MATRIX 加 `list_analysis_skills` | 无 |
| **GraphState** | `review_types` 保留，值由桥接填充 | **零改动** |
| **load_skill_version** | 继续循环 `state.review_types`，优先用 `selected_skill_ids` | **零改动** |
| **retrieve_evidence** | 继续按 `finding.review_type` 查 domain_profile | **零改动** |
| **generate_report** | 继续用 `review_types[0]` 做兜底 | **零改动** |
| **domain_profile** | registry 按 review_type 做 key | **零改动** |
| **前端** | 类型选择器 → 技能选择器（只展示分析型技能） | — |

### 6.6 数据库

```sql
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS skill_ids_json TEXT;
```

新任务两列都写：`skill_ids_json`（用户选的）+ `review_types_json`（桥接生成的）。

### 6.7 分析技能查询接口

> 当前 `GET /skills` 只支持 `category`/`status`/`keyword` 参数，不支持按 `execution_profile` 或 `applicable_review_type` 过滤。需要新增查询参数。

**后端改造**（`api/v1/skills.py` + `services/skill_service.py`）：

```
GET /skills?analysis_only=true
```

| 参数 | 类型 | 说明 |
|------|------|------|
| `analysis_only` | bool | 为 true 时只返回 `execution_profile='medical_strict'` 且 `applicable_review_type != 'general_task'` 的技能 |

service 层 `list_skills()` 增加对应 WHERE 条件。

**前端改造**（`lib/api.ts`）：

```typescript
// 新增函数，复用现有 SkillItem 类型（lib/api.ts 中已有定义）
export async function listAnalysisSkills(): Promise<SkillItem[]> {
  return requestJson<SkillItem[]>("/skills?analysis_only=true");
}
```

**纳入 PR5 实施项。**

### 6.8 前端技能选择器

```
技能选择器（新建分析页面）：
  ├── 数据源：listAnalysisSkills()（GET /skills?analysis_only=true）
  ├── 按 visibility_where() 过滤（后端自动处理）
  ├── 约束：每个 applicable_review_type 最多选一个（UI 层提示，后端桥接也校验）
  └── 展示：技能名称 + 描述 + 来源标签（系统/个人/共享/已安装）
```

---

## 7. 个人中心设计

（与 v2 §7 相同）

### 7.1 页面结构

```
/settings（个人中心）
├── 个人信息（显示名/用户名/邮箱/科室/角色）
├── 安全设置（修改密码 + API Token 管理）
├── 偏好设置（主题/语言预留）
└── 数据与隐私（数据概览/导出）
```

### 7.2 后端 API

| 端点 | 方法 | 说明 | 角色 |
|------|------|------|------|
| `POST /auth/login` | POST | 用户名+密码 → JWT | 公开 |
| `POST /auth/logout` | POST | 可选 token blacklist | 任意已登录 |
| `GET /auth/me` | GET | 当前用户信息 | 任意已登录 |
| `PATCH /auth/me` | PATCH | 修改显示名、邮箱 | 任意已登录 |
| `POST /auth/change-password` | POST | 修改密码 | 任意已登录 |
| `GET /auth/api-tokens` | GET | Token 列表（掩码） | member+ |
| `POST /auth/api-tokens` | POST | 创建 Token → 一次性明文 | member+ |
| `DELETE /auth/api-tokens/{id}` | DELETE | 撤销 Token | member+ |
| `GET /auth/me/stats` | GET | 我的数据统计 | 任意已登录 |
| `POST /auth/me/export` | POST | 导出我的数据 | 任意已登录 |

### 7.3 用户管理 API（Admin）

| 端点 | 方法 | 说明 |
|------|------|------|
| `GET /api/v1/users` | GET | 用户列表 |
| `POST /api/v1/users` | POST | 创建用户 |
| `PATCH /api/v1/users/{id}` | PATCH | 修改角色/状态 |
| `POST /api/v1/users/{id}/reset-password` | POST | 重置密码 |

---

## 8. 不变式（红线）

1. `AUTH_DEBUG_MODE` 保留用于本地开发
2. 医疗核心链路（证据门控、blocked/insufficient、审计快照）不受 RBAC 改造影响
3. **Graph 结构（节点/边/条件路由）零改动**；个别节点读取 `runtime_options` 中新增的预过滤参数
4. 私有 KB 不因技能分享而间接泄露
5. MCP HMAC 链路保持独立认证路径，但 `platform_user_id` 必须关联到 `users.user_id`，ACL 统一到 `owner_user_id` + `visibility_scope`
6. API Token 明文只在创建时一次性展示，服务端永不存储明文
7. Web 侧和 MCP 侧共享同一套对象访问语义（`owner_user_id` + `visibility_scope`），不维护两套 ACL

---

## 9. 实施分 Phase

### Phase 0+1: 用户基座 + 认证

**目标**：users 表 + user_api_tokens 表 + JWT 登录 + 前端登录页 + 身份契约落地

| 改造项 | 文件 | 说明 |
|--------|------|------|
| users 表 | `database_pg.py` | 新增表（含 department 预留） |
| user_api_tokens 表 | `database_pg.py` | 新增表（替代 AUTH_USER_TOKENS） |
| CurrentUser 模型 | `schemas/auth.py`（新增） | dataclass: user_id, role, display_name, auth_method |
| Auth API | `api/v1/auth.py`（新增） | login / logout / me / change-password / api-tokens |
| 认证依赖 | `api/deps.py` | `get_current_user()` 返回 `CurrentUser`，四链路降级 |
| JWT 配置 | `core/config.py` | `JWT_SECRET`、`JWT_EXPIRE_HOURS` |
| 前端登录页 | `app/login/page.tsx`（新增） | 登录表单 |
| 前端路由守卫 | `client-layout.tsx` | **AuthGuard 客户端组件**（不用 middleware.ts） |
| Auth Context | `lib/auth-context.tsx`（新增） | React Context（user_id, role, display_name） |
| API 管道 | `lib/api.ts` | 删除 `X-User-Id`，JWT 存 localStorage |
| 前端 header 收口 | `ai-create/page.tsx`、`TestRunner.tsx`、`ModelConfigPanel.tsx`、`chat/[sessionId]/page.tsx` | 手动拼 header → 统一 `authHeaders()` |
| adminHeaders **保留兼容** | `lib/api.ts` | PR1 **不废弃** `adminHeaders()`；JWT 和 X-Admin-Token 双栈共存，避免中间态断裂 |
| MCP 身份关联 | `im_user_bindings` | `platform_user_id` → `users.user_id` 外键 |
| MCP 角色统一 | `im_user_bindings` + `tool_gate.py` | `reviewer` → `member` |
| Bootstrap 种子 | `services/bootstrap.py` | 种子数据 `'reviewer'` → `'member'` |

### Phase 2: 权限框架 + 平台重塑

**目标**：RBAC 权限检查 + MedAI OS 品牌 + UI 术语替换

| 改造项 | 文件 | 说明 |
|--------|------|------|
| 角色检查 | `api/deps.py` | `require_role("member")` 工厂函数 |
| 端点权限迁移 | `api/v1/*.py` 全部 | 逐端点从 `require_admin` + `X-Admin-Token` 迁移到 `Depends(require_role(...))` |
| 废弃 adminHeaders | `lib/api.ts` ~25 处 | 后端端点权限迁移完成后，前端删除 `adminHeaders()` 和所有 `X-Admin-Token` 注入 |
| 后端清理 | `api/deps.py` | 删除 `require_admin()` 函数和 `X-Admin-Token` header 依赖 |
| KB 端点限制 | `api/v1/kb.py` | reindex/reparse 系统级 → `require_role("admin")` |
| viewer chat gate | `api/v1/chat.py` + `llm/chat_tools.py` | `TOOL_ROLE_GATE` + `tool_context` 传 role |
| 菜单过滤 | `sidebar-data.ts` | `buildSidebarData(role)` 按角色过滤 + 分隔线样式 |
| 角色路由守卫 | `client-layout.tsx` AuthGuard 内 | viewer 访问 admin 页面 → redirect |
| 应用名 | `config.py` + `layout.tsx` + `app-sidebar.tsx` | → MedAI OS |
| UI 术语 | 前端 ~50 处 | "点评"→"分析"、"病历"→"医疗文档" 等 |

### Phase 3: 数据隔离 + ReviewType 双栈过渡

**目标**：全表用户隔离 + 统一 policy + 分析创建流程改为技能驱动 + MCP 收口

| 改造项 | 文件 | 说明 |
|--------|------|------|
| visibility_policy.py | `services/visibility_policy.py`（新增） | 统一可见性 SQL |
| skill_access_policy.py | `services/skill_access_policy.py`（新增） | 统一技能序列化/权限（含完整字段隐藏清单） |
| review_runs 加列 | `database_pg.py` | `owner_user_id` + `visibility_scope` + `skill_ids_json` |
| review_cases 加列 | `database_pg.py` | `owner_user_id` |
| skills 加列 | `database_pg.py` | `owner_user_id` + `visibility_scope` |
| list_reviews 过滤 | `services/review_service.py` | 调用 `visibility_where()` |
| get_review_detail | `services/review_service.py` | owner 检查 + `to_shared_safe_detail()` 转换（§5.8） |
| list_kb_documents 过滤 | `services/kb_service.py` | 调用 `visibility_where()` |
| KB member 上传 | `api/v1/kb.py` | 新增 `POST /kb/my-documents` |
| KB reparse/reindex owner | `services/kb_service.py` + `api/v1/kb.py` | 函数签名加 `current_user`，检查 `owner_user_id` |
| general_runs 防守 | `services/general_task_service.py` | service 层 owner 检查 |
| 文件访问统一 | `api/v1/chat.py` + `services/general_task_service.py` | 切换到 `visibility_where()` |
| KB 运行时预过滤 | `services/review_service.py` | `resolve_readable_doc_ids()` 一次，写入 `runtime_options._accessible_kb_doc_ids` |
| pre_retrieve_kb 改读预过滤 | `graph/nodes/pre_retrieve_kb.py` | 删除自行调用 `resolve_readable_doc_ids()`，改读 `_accessible_kb_doc_ids` |
| retrieve_evidence 改读预过滤 | `graph/nodes/retrieve_evidence.py` | 删除自行调用 `resolve_readable_doc_ids()`，改读 `_accessible_kb_doc_ids` |
| 技能端点 policy | `api/v1/skills.py` | 调用 `skill_access_policy`（所有端点） |
| ReviewType 双栈桥接 | `services/review_service.py` | `validate_and_prepare_graph_input()` 含四重验证（权限+类型+唯一+published） |
| Schema 改造 | `schemas/reviews.py` + `schemas/batch.py` | **仅** `CreateReviewRequest` / `BatchReviewRequest` 的入参从 `review_types` 改为 `skill_ids`；响应模型（ReviewListItem / ReviewDetailResponse 等）保持 `review_types` 字段不动 |
| 创建分析改造 | `services/review_service.py` | `create_review_with_progress()` 接受 skill_ids |
| MCP create_review | `mcp/tools.py` | 改收 `skill_ids`，调同一桥接 |
| MCP list_analysis_skills | `mcp/tools.py` + `tool_gate.py` | 新增工具 + WHITELIST + SOURCE_SKILL_MATRIX |
| MCP ACL 统一 | `mcp/acl.py` | `owner_im_subject` → `owner_user_id` + `visibility_scope` |
| MCP list/get 统一 | `mcp/tools.py` | list_reviews/get_report 走 `visibility_where()` |
| shared-safe 列表 | `services/review_service.py` | `list_reviews()` 对 shared 条目调用 `to_shared_safe_list_item()`（归属 PR4） |
| shared-safe 详情 | `services/review_service.py` | `get_review_detail()` 非 owner 非 admin 调用 `to_shared_safe_detail()`（归属 PR4） |
| shared-safe 导出（两条路径） | `services/report_service.py` | 签名加 `current_user`；`markdown` + `doctor_markdown` 两条路径都基于已清洗 detail 生成（归属 PR4） |
| 后端 schema Optional | `schemas/reviews.py` | FindingItem/DoctorReport 中 shared 删除的字段标为 Optional + `is_shared_safe` 标记 |
| 前端类型适配 | `lib/api.ts` | FindingItem/DoctorReport TS 类型同步改 Optional |
| 前端详情页 shared 视图 | `reviews/[runId]/page.tsx` | 触发条件/推理链路隐藏、医生版改摘要视图、病历证据 tab 隐藏 |
| 前端创建页 | `reviews/new/page.tsx` | 类型选择器 → 技能选择器 |
| 前端类型 | `lib/api.ts` | `ReviewType` 废弃 |
| 越权测试 | `tests/` | 用户 A 访问用户 B 的 review/skill/kb；shared-safe 视图不泄露病例数据 |

### Phase 4: 管理面板 + 个人中心

**目标**：用户管理 UI + 个人中心 + 分享 + 我的技能

| 改造项 | 文件 | 说明 |
|--------|------|------|
| 用户列表页 | `app/(admin)/users/page.tsx`（新增） | 搜索/筛选/分页 |
| 创建/编辑用户 | 对话框组件 | 用户名、密码、角色、显示名 |
| 个人中心页 | `app/settings/page.tsx`（新增） | 个人信息/安全/偏好/数据 |
| API Token 管理 UI | `app/settings/page.tsx` 内 | 列表(掩码) + 创建(一次性明文) + 撤销 |
| 分析分享按钮 | `reviews/[runId]/page.tsx` | owner 可设 visibility → shared |
| 技能分享按钮 | `my-skills/page.tsx` | owner 可设 visibility → shared |
| 我的技能页 | `app/my-skills/page.tsx`（新增） | 4 tab: 我创建的/已安装/系统/共享 |
| 用户管理 API | `api/v1/users.py`（新增） | CRUD + 重置密码 |

---

## 10. PR 拆分建议

```
PR1: 用户基座 + 认证（Phase 0+1）
  ├─ users + user_api_tokens 表
  ├─ JWT + 登录页 + AuthGuard（客户端）
  ├─ get_current_user() 四链路 + CurrentUser
  ├─ 前端 header 收口（X-User-Id 删除、4 个 SSE 文件统一 authHeaders；adminHeaders 保留，PR2 再废弃）
  ├─ MCP reviewer→member + im_user_bindings 外键
  └─ bootstrap 种子 reviewer→member

PR2: 权限框架（Phase 2 前半）
  ├─ require_role() + 端点权限（替代现有 require_admin + X-Admin-Token）
  ├─ 后端完成迁移后，前端废弃 adminHeaders()（~25 处）
  ├─ 菜单过滤 + 角色路由守卫
  └─ viewer chat TOOL_ROLE_GATE

PR3: 平台重塑（Phase 2 后半）
  └─ MedAI OS 品牌 + UI 术语替换 ~80 处

PR4: 数据隔离 + 统一 Policy（Phase 3 前半）
  ├─ visibility_policy.py + skill_access_policy.py（含完整字段隐藏清单）
  ├─ review/skills/kb 加 owner + visibility
  ├─ 所有消费方切换到统一 policy（含 chat 附件、general_task 文件、library）
  ├─ shared-safe 三层序列化（列表 + 详情 + 双路径导出）
  ├─ 后端 schema Optional + 前端 TS 类型适配 + 详情页 shared 视图
  ├─ KB member 上传 + reparse/reindex owner 检查
  ├─ KB 运行时预过滤（_accessible_kb_doc_ids）
  └─ 越权测试

PR5: ReviewType 双栈过渡 + MCP 收口（Phase 3 后半）
  ├─ validate_and_prepare_graph_input() 桥接（四重验证 + skills.applicable_review_type + selected_skill_ids）
  ├─ API/Batch schema 切 skill_ids
  ├─ MCP create_review 改收 skill_ids
  ├─ MCP 新增 list_analysis_skills 工具 + tool_gate 更新
  ├─ MCP ACL 统一到 owner_user_id + visibility_scope
  ├─ 后端 GET /skills?analysis_only=true 查询参数 + 前端 listAnalysisSkills()
  ├─ 技能选择器前端（只展示分析型技能，每类型最多一个）
  ├─ shared-safe 工作统一在 PR4（不在 PR5）
  └─ Graph 结构零改动

PR6: 管理面板 + 个人中心（Phase 4）
  ├─ 用户管理 UI + API
  ├─ 个人中心 + API Token UI
  └─ 我的技能页 + 分享 UI
```

- PR1 是基座，所有后续 PR 依赖它
- PR2 / PR3 可并行
- PR4 / PR5 可并行（PR5 依赖 PR4 的 skills 加列）
- PR6 依赖 PR2 + PR4

---

## 11. 关键文件索引

| 文件 | 改造作用 |
|------|---------|
| `backend/app/api/deps.py` | 认证核心（get_current_user, require_role, CurrentUser） |
| `backend/app/core/config.py` | JWT 配置、应用名 |
| `backend/app/core/database_pg.py` | users + user_api_tokens + 现有表加列 |
| `backend/app/services/visibility_policy.py`（新增） | 统一可见性 SQL |
| `backend/app/services/skill_access_policy.py`（新增） | 统一技能序列化/权限 |
| `backend/app/services/bootstrap.py` | 种子数据 reviewer→member |
| `backend/app/api/v1/auth.py`（新增） | 登录/认证/Token API |
| `backend/app/api/v1/users.py`（新增） | 用户管理 API |
| `backend/app/api/v1/reviews.py` | 权限 + 过滤 |
| `backend/app/api/v1/skills.py` | skill_access_policy 所有端点 |
| `backend/app/api/v1/kb.py` | admin only + member 上传 + reparse/reindex owner |
| `backend/app/api/v1/chat.py` | tool_context 传 role + 文件访问统一 |
| `backend/app/llm/chat_tools.py` | TOOL_ROLE_GATE |
| `backend/app/services/review_service.py` | 过滤 + shared-safe + 桥接 + KB 预过滤 |
| `backend/app/services/kb_service.py` | 过滤 + reparse/reindex owner 检查 |
| `backend/app/services/general_task_service.py` | owner 检查 + 文件访问统一 |
| `backend/app/services/library_file_service.py` | 切换到统一 visibility_where() |
| `backend/app/services/library_access_service.py` | 切换到统一 visibility_where() |
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 改读 _accessible_kb_doc_ids |
| `backend/app/graph/nodes/retrieve_evidence.py` | 改读 _accessible_kb_doc_ids（统一 KB 权限全链） |
| `backend/app/services/report_service.py` | 签名加 current_user，`markdown` + `doctor_markdown` 两条路径都基于已清洗 detail |
| `backend/app/schemas/reviews.py` | FindingItem/DoctorReport shared 字段改 Optional + is_shared_safe |
| `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` | shared 视图：隐藏触发条件/推理链路/case 证据，医生版改摘要 |
| `backend/app/schemas/reviews.py` | 仅 `CreateReviewRequest` 入参从 `review_types` 改为 `skill_ids`；响应模型保持 `review_types` 不动 |
| `backend/app/schemas/batch.py` | review_types → skill_ids |
| `backend/app/mcp/tools.py` | create_review 改收 skill_ids + list/get 走 visibility |
| `backend/app/mcp/acl.py` | 统一到 owner_user_id + visibility_scope |
| `backend/app/mcp/tool_gate.py` | ROLE_HIERARCHY reviewer→member |
| `backend/app/mcp/identity.py` | platform_user_id 外键 |
| `frontend/src/lib/api.ts` | 删 X-User-Id, 废弃 adminHeaders, JWT localStorage |
| `frontend/src/lib/auth-context.tsx`（新增） | Auth Context |
| `frontend/src/app/client-layout.tsx` | AuthGuard 客户端路由守卫 |
| `frontend/src/components/layout/sidebar-data.ts` | 菜单重组 |
| `frontend/src/app/login/page.tsx`（新增） | 登录页 |
| `frontend/src/app/settings/page.tsx`（新增） | 个人中心 |
| `frontend/src/app/(admin)/users/page.tsx`（新增） | 用户管理 |
| `frontend/src/app/my-skills/page.tsx`（新增） | 我的技能（4 tab） |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | header 收口 → authHeaders() |
| `frontend/src/components/skill-editor/TestRunner.tsx` | header 收口 → authHeaders() |
| `frontend/src/components/skill-editor/ModelConfigPanel.tsx` | header 收口 → authHeaders() |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | header 收口 → authHeaders() |

---

## 12. 未来扩展（不在本次范围）

| 项目 | 说明 | 前置条件 |
|------|------|---------|
| 科室模型 | `departments` 表 + 科室管理员 + 科室级隔离 | Phase 4 完成 |
| 功能组配置 | admin 按科室/角色配置功能可见性 | 科室模型完成 |
| SSO/LDAP 接入 | 对接医院统一认证 | Phase 1 已预留接口 |
| skill_eval 表隔离 | 评估模块用户隔离 | Phase 3 完成 |
| 药学知识包化 | 药物常量/提示词移入技能包 | 双栈过渡完成 |
| token blacklist | Redis 存储已登出 JWT | 有需求时 |
