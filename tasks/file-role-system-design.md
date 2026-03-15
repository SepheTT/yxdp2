# 设计方案 v3：三类文件上传 + 角色持久化

> v3 经 R1-R12 共 12 轮评审修订，累计修复 8 个 P1 + 19 个 P2 + 4 个 P3 + 2 个开放问题。

---

## 核心架构认知：三条独立执行链路

**这是 v1 最大的设计缺陷——把三种角色当成同一张表上的标签，但实际上它们走完全不同的管道：**

| 角色 | 存储位置 | 运行时消费方式 | 关键函数 |
|------|----------|---------------|----------|
| **reference** | `skill_kb_bindings` (`binding_role=NULL/"reference"`) → `kb_documents` | `search_skill_kb` 语义检索 + deep agent `/input:ro` 文件挂载 | `list_bound_doc_ids_for_skills()`, `resolve_bound_files()` |
| **data_source** | `skill_data_tables` + 动态 `sdt_*` PG 表 | `query_data_table` SQL 查询工具 | `import_csv_as_table()`, `query_data_table()` |
| **sample** | `skill_kb_bindings` (`binding_role="sample"`) | **不参与检索/挂载**，仅通过 prompt 上下文注入（Phase D）告知 LLM 格式参考 | `_build_file_role_context()` |

**因此，`binding_role` 不能统一放在 `skill_kb_bindings` 上解决 data_source 的问题。data_source 文件必须走 `import_*_as_table()` → `skill_data_tables` 管道。**

---

## 问题总结（修订版）

| 层 | 现状 | 问题 |
|---|------|------|
| AI 对话创建 | 单一 📎 按钮，所有文件丢进 `attachedFiles[]` | 用户无法预先指定文件用途 |
| `confirm_requirements` | LLM 自动分类 `reference/data_source/sample` | 角色只在创建瞬间使用，不存 DB |
| 手动编辑 (Runtime Tab) | `FileBindingsPanel` 只能创建 KB 绑定 | 无法添加 data_source（需要 import pipeline），无角色选择 |
| 运行时 | KB 查询/deep agent 文件挂载不按角色过滤 | sample 文件如果放入 `skill_kb_bindings` 会被当作知识库依据检索 |
| 运行时 | data_source 和 reference 已是独立管道 | 运行时本身已区分，但展示层没有统一视图 |

---

## Phase A: 数据层——角色感知存储

### A1. `skill_kb_bindings` 增加 `binding_role` 列

**仅用于区分 reference 和 sample**。data_source 不放在这张表。

**文件**: `backend/app/core/database_pg.py`

```python
Column("binding_role", String, nullable=True),
# 合法值: NULL (旧数据，等同 "reference"), "reference", "sample"
# 注意：不含 "data_source"——data_source 存在 skill_data_tables
```

迁移（`init_pg_tables()` migration 区域）：
```sql
ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS binding_role VARCHAR;
-- 旧数据不做回填：NULL = reference（见 A4 语义定义）
```

**枚举校验**（后端 service 层）：
```python
_VALID_KB_BINDING_ROLES = {None, "reference", "sample"}
# create_file_binding() 入口校验，拒绝其他值
```

### A2. `create_file_binding()` 接受 `binding_role`

**文件**: `backend/app/services/file_binding_service.py`

```python
def create_file_binding(
    conn, *, skill_id, file_id, user_id,
    is_admin=False, binding_scope="specific_skill",
    enabled=True, priority=0,
    binding_role=None,  # ← 新增，仅 "reference" | "sample" | None
) -> dict:
    if binding_role not in (None, "reference", "sample"):
        raise ValueError(f"invalid binding_role: {binding_role}")
    # ... INSERT 增加 binding_role 列
```

#### `_resolve_file_doc()` 按角色放宽校验（R11 新增）

**问题**：当前 `_resolve_file_doc()` (line 50-54) 硬性要求 `doc_id IS NOT NULL` + `is_searchable = true`，
但 sample 的设计语义是"不参与检索、不影响 readiness"（见 C4），只做 prompt 上下文注入。
如果不改这个校验，sample binding 仍被卡在 KB 索引完成之后，违背设计意图。

**修复**：`create_file_binding()` 在调 `_resolve_file_doc()` 时传入 `binding_role`，
后者按角色分支校验：

```python
def _resolve_file_doc(
    conn, *, file_id, user_id, is_admin=False,
    binding_role=None,  # ← 新增
) -> dict:
    # ... 已有的 visibility 查询 ...
    if not row:
        raise ValueError("FILE_NOT_FOUND")

    if binding_role == "sample":
        # sample 不走 KB 检索 → 不要求 doc_id / is_searchable
        # 但仍需 file 为 active（已在 SQL WHERE 中保证）
        pass
    else:
        # reference (None / "reference") → 保留原有校验
        if not row.get("doc_id"):
            raise ValueError("FILE_NOT_READY_FOR_BINDING")
        if not row.get("is_searchable"):
            raise ValueError("FILE_NOT_READY_FOR_BINDING")

    return dict(row)
```

`create_file_binding()` 调用处改为：
```python
file_doc = _resolve_file_doc(
    conn, file_id=file_id, user_id=user_id,
    is_admin=is_admin, binding_role=binding_role,
)
```

> **注意**：sample binding 的 `doc_id` 可能为 NULL（文件未经 KB 索引），
> 此时 `bind_existing_doc()` 无法接受 NULL doc_id。
> 解决方案：sample 直接写 `skill_kb_bindings` 表，`doc_id` 设为 NULL，
> `source_file_id` 存 `file_id`——或者更简洁地，
> sample 跳过 `bind_existing_doc()`，直接 INSERT `skill_kb_bindings`：
>
> ```python
> if binding_role == "sample":
>     # sample 不经过 bind_existing_doc()，直接写 binding 表
>     binding_id = str(uuid.uuid4())
>     execute(conn, """
>         INSERT INTO skill_kb_bindings
>             (binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role)
>         VALUES (%s, %s, %s, %s, %s, %s, %s)
>     """, (binding_id, skill_id, file_doc.get("doc_id"), binding_scope, enabled, priority, "sample"))
>     return {"binding_id": binding_id, "skill_id": skill_id, ...}
> ```
>
> 如果 `doc_id` 为 NULL（文件未索引），上面的 INSERT 中 `doc_id` 传 `None` 即可——
> 但需确认 `skill_kb_bindings.doc_id` 允许 NULL。
> **Phase A 的表迁移中需确保 `doc_id` 列改为 `nullable=True`（当前是 NOT NULL）**，
> 或者要求 sample 文件必须先经过 KB 索引（但这与"不参与检索"矛盾）。
>
> **推荐方案**：保持 `doc_id NOT NULL`，要求 sample 文件也经过基础索引流程
> （文件上传时已自动触发 `kb_documents` 创建），只是运行时查询通过 ROLE_REF_FILTER 排除。
> `_resolve_file_doc()` 对 sample 放宽的是 `is_searchable` 检查（不要求索引完成），
> 但仍要求 `doc_id` 存在（文件已注册到 `kb_documents`）。

**最终简化方案**：
```python
if binding_role == "sample":
    if not row.get("doc_id"):
        raise ValueError("FILE_NOT_READY_FOR_BINDING")
    # sample 不要求 is_searchable — 不参与检索
else:
    if not row.get("doc_id"):
        raise ValueError("FILE_NOT_READY_FOR_BINDING")
    if not row.get("is_searchable"):
        raise ValueError("FILE_NOT_READY_FOR_BINDING")
```

### A3. API 扩展

**文件**: `backend/app/api/v1/library.py`

```python
class FileBindingCreateBody(BaseModel):
    file_id: str
    binding_scope: str = "specific_skill"
    enabled: bool = True
    priority: int = 0
    binding_role: str | None = None  # "reference" | "sample" | None

    @field_validator("binding_role")
    def validate_role(cls, v):
        if v is not None and v not in ("reference", "sample"):
            raise ValueError("binding_role must be 'reference', 'sample', or null")
        return v
```

查询返回包含 `binding_role` 字段。

### A4. 旧数据语义定义（回答开放问题 1）

**明确规则：`binding_role IS NULL` 等同 `"reference"`。**

所有运行时查询使用条件：
```sql
WHERE (binding_role IS NULL OR binding_role = 'reference')
```

**不做回填**——旧数据保持 NULL，查询层兼容。

### A5. `_execute_create_skill()` 写入角色

**文件**: `backend/app/api/v1/skill_studio.py` ~line 1070

```python
# reference 文件
create_file_binding(conn, skill_id=skill_id, file_id=fid,
                    user_id=user_id, binding_role="reference")

# sample 文件（当前跳过 → 改为创建 binding）
create_file_binding(conn, skill_id=skill_id, file_id=fid,
                    user_id=user_id, binding_role="sample")

# data_source 文件：走 import_csv_as_table / import_excel_as_table（不变）
```

### A6. 新增数据表导入 API 端点

**解决 P1-1：后期添加 data_source 文件需要走 import pipeline，不能用 create_file_binding。**

**文件**: `backend/app/api/v1/library.py`（或新建 `data_table.py`）

```
POST /library/skills/{skill_id}/data-tables/import
Body: { file_id: str }
```

逻辑：
1. 校验 file_id 存在、格式为 CSV/TSV/XLSX
2. 调用 `import_csv_as_table()` 或 `import_excel_as_table()`
3. 返回 `{ tables: list[dict] }`——**始终返回数组**，因为 XLSX 可能产生多张表（每 sheet 一张）

响应模型（修复 R6-P2-1）：
```python
class DataTableImportResult(BaseModel):
    tables: list[dict]  # 每项: {table_id, pg_table_name, original_name, sheet_name?, row_count, column_names}

# CSV → tables 长度 1
# XLSX → tables 长度 ≥ 1（每个非空 sheet 一条）
```

```python
@router.post("/library/skills/{skill_id}/data-tables/import")
async def import_data_table(
    skill_id: str,
    body: DataTableImportBody,
    user_id: str = Depends(get_user_id),
):
    # 1. 权限检查（owner/admin）
    # 2. 解析文件路径和格式
    # 3. 调用 import service
    # 4. 返回 imported table 信息
```

同时需要：
```
GET /library/skills/{skill_id}/data-tables         # 列出已导入数据表
DELETE /library/skills/{skill_id}/data-tables/{table_id}  # 删除单张数据表
```

#### A6.1 单表删除 service（修复 R4-P2）

**问题**：当前只有 `delete_skill_data_tables(conn, skill_id)` 整 skill 级删除，
无法按 `table_id` 删单张表。且审计日志 `data_table_query_log.table_ids` 是 JSON 数组，
删表后会留下引用已删 `table_id` 的审计记录。

**新增**: `backend/app/services/data_table_service.py`

```python
def delete_single_data_table(conn: Any, skill_id: str, table_id: str) -> bool:
    """删除单张数据表。DROP 失败时中止，不删除元数据，避免 orphan table。
    审计日志保留（不可变审计），已删表不影响历史查询记录。
    """
    row = fetch_one(
        conn,
        "SELECT pg_table_name FROM skill_data_tables WHERE table_id = %s AND skill_id = %s",
        (table_id, skill_id),
    )
    if not row:
        return False

    pg_table_name = row["pg_table_name"]

    # 1. DROP 动态 PG 表——失败则中止，保持元数据一致
    try:
        conn.execute(f"DROP TABLE IF EXISTS {_quote_ident(pg_table_name)}")
    except Exception:
        logger.error("Failed to drop table %s, aborting metadata deletion", pg_table_name, exc_info=True)
        raise  # ← 中止：不删元数据，调用方可 rollback 或返回错误

    # 2. 物理表已删，安全删除 skill_data_tables 元数据
    conn.execute(
        "DELETE FROM skill_data_tables WHERE table_id = %s AND skill_id = %s",
        (table_id, skill_id),
    )

    # 3. 审计日志策略：保留不删
    #    data_table_query_log.table_ids 是 JSON array，历史记录属于不可变审计。
    #    运行时 query_data_table() 的安全校验基于 skill_data_tables 的实时查询，
    #    已删表不会出现在 allowed set 中，所以不会被后续 SQL 引用。

    return True
```

**审计日志设计决策（修复 R6-P2-2：统一审计语义）：**
- `data_table_query_log` 是不可变审计记录，**任何路径都不删除**
- `query_data_table()` 的安全校验（line 286）基于 `list_skill_data_tables()` 实时查询，
  已删表从 `skill_data_tables` 移除后自动从 allowed set 消失，不影响运行时安全
- 历史日志中引用已删 `table_id` 不会导致功能问题——审计追溯可以看到"曾经存在的表"

**现有 `delete_skill_data_tables()` 需同步修改：**

**文件**: `backend/app/services/data_table_service.py` line 383

当前代码：
```python
conn.execute("DELETE FROM data_table_query_log WHERE skill_id = %s", (skill_id,))
```

修改为：**删除该行**。整 skill 删除时也保留审计日志，与单表删除语义一致。

`delete_skill()` 的级联清理顺序（`skill_service.py:691`）不受影响——
`data_table_query_log` 对 `skill_id` 没有 FK 约束（是普通 VARCHAR 字段），
删除 `skills` 行不会因为 `data_table_query_log` 残留而报 FK 错误。

---

## Phase B: 统一文件视图 API

**解决 P1-2：运行时和前端需要一个跨表聚合视图。**

### B1. 新端点：`GET /skills/{skill_id}/files/unified`

聚合三个来源，返回统一格式：

```python
@router.get("/skills/{skill_id}/files/unified")
async def list_skill_files_unified(skill_id: str, ...):
    # 1. reference + sample: 复用 list_file_bindings() —— 它已处理 legacy 绑定
    # 2. data_source: FROM skill_data_tables JOIN files
    #    WHERE skill_id = %s AND enabled = TRUE
    # 3. 合并返回
```

返回格式（修复 R2-P2-1 + R4-P1：Excel 多 sheet + legacy 绑定）：

**设计决策：以 source 为粒度，不以文件为粒度。**
一个 XLSX 可能拆成多张 PG 表（每个 sheet 一张），每张表是独立的 source 条目。
这样前端可以按 sheet 展示、按 sheet 删除。

**Legacy 绑定处理（R4 新增）：**
当前 `list_file_bindings()` (file_binding_service.py:76) 使用 `LEFT JOIN files f`
并明确保留 `source_file_id IS NULL` 的 admin-only 旧绑定。
统一视图必须兼容这些记录：`file_id` 和 `original_name` 允许 null。

```typescript
type UnifiedSkillFile = {
  // 来源标识（主键）
  source_type: "kb_binding" | "data_table";
  source_id: string;  // binding_id 或 table_id

  // 文件信息（legacy 绑定可能为 null）
  file_id: string | null;
  original_name: string | null;  // legacy: fallback 到 doc_title
  display_name: string;          // 优先 original_name → doc_title → doc_id[:8]
  role: "reference" | "data_source" | "sample";

  // KB binding 专有
  binding_scope?: string;
  doc_title?: string;           // KB 文档标题（legacy 绑定主要靠这个）
  is_legacy?: boolean;          // source_file_id IS NULL

  // Data table 专有
  pg_table_name?: string;
  sheet_name?: string;     // Excel sheet 名（CSV 为 null）
  row_count?: number;
  column_names?: string[];

  created_at: string;
};
```

**KB binding → UnifiedSkillFile 的映射逻辑：**
```python
# 复用 list_file_bindings() 的返回结果
for binding in bindings:
    role = binding.get("binding_role") or "reference"  # NULL → reference
    is_legacy = binding.get("file_id") is None
    unified.append({
        "source_type": "kb_binding",
        "source_id": binding["binding_id"],
        "file_id": binding.get("file_id"),              # 可能 None
        "original_name": binding.get("file_name"),       # 可能 None
        "display_name": (
            binding.get("file_name")
            or binding.get("doc_title")
            or binding["doc_id"][:8]
        ),
        "role": role,
        "binding_scope": binding.get("binding_scope"),
        "doc_title": binding.get("doc_title"),
        "is_legacy": is_legacy,
        "created_at": binding["created_at"],
    })
```

**Excel 多 sheet 示例：**
```json
[
  { "source_type": "data_table", "source_id": "t1", "file_id": "f1",
    "original_name": "patients.xlsx", "display_name": "patients.xlsx",
    "role": "data_source",
    "pg_table_name": "sdt_sk1__f_abc__s_sheet1", "sheet_name": "门诊数据", "row_count": 150 },
  { "source_type": "data_table", "source_id": "t2", "file_id": "f1",
    "original_name": "patients.xlsx", "display_name": "patients.xlsx",
    "role": "data_source",
    "pg_table_name": "sdt_sk1__f_abc__s_sheet2", "sheet_name": "住院数据", "row_count": 80 }
]
```

**Legacy 绑定示例：**
```json
{ "source_type": "kb_binding", "source_id": "b1", "file_id": null,
  "original_name": null, "display_name": "用药指南 2024",
  "role": "reference", "doc_title": "用药指南 2024", "is_legacy": true }
```

前端分组展示时，按 `file_id` 聚合可折叠显示同源 sheets（`file_id=null` 的 legacy 条目不聚合），
按 `source_id` 操作单独删除。

### B2. 前端类型

**文件**: `frontend/src/lib/api.ts`

```typescript
export type UnifiedSkillFile = {
  source_type: "kb_binding" | "data_table";
  source_id: string;
  file_id: string | null;         // legacy 绑定为 null
  original_name: string | null;   // legacy 绑定为 null
  display_name: string;           // 始终非空：original_name → doc_title → doc_id[:8]
  role: "reference" | "data_source" | "sample";
  // KB binding
  binding_scope?: string;
  doc_title?: string;
  is_legacy?: boolean;
  // Data table
  pg_table_name?: string;
  sheet_name?: string | null;
  row_count?: number;
  column_names?: string[];
  created_at: string;
};

export async function fetchSkillFilesUnified(skillId: string): Promise<UnifiedSkillFile[]> { ... }
export async function deleteDataTable(skillId: string, tableId: string): Promise<void> { ... }
```

---

## Phase C: 运行时角色过滤（修复 R1-P1-2, R2-P2-2）

**每条消费 `skill_kb_bindings` 的链路都需要角色感知过滤。**

统一过滤条件（下文简称 `ROLE_REF_FILTER`）：
```sql
AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
```

### C1. KB 检索链路——排除 sample

**文件**: `backend/app/services/kb_service.py` `list_bound_doc_ids_for_skills()` ~line 640

```sql
SELECT skb.doc_id ... FROM skill_kb_bindings skb JOIN kb_documents d ...
WHERE ({where_sql}){lifecycle_clause}
  AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')  -- ← 新增
```

### C2. Deep Agent 文件挂载——排除 sample

**文件**: `backend/app/services/library_access_service.py` `resolve_readable_doc_ids_for_skill()` ~line 85

```sql
SELECT doc_id FROM skill_kb_bindings
WHERE skill_id = %s AND enabled = TRUE
  AND (binding_role IS NULL OR binding_role = 'reference')  -- ← 新增
```

### C3. KB Readiness Pre-flight——排除 sample（R2 新增）

**文件**: `backend/app/services/kb_service.py` `check_kb_readiness()` ~line 705

当前三个 SQL 查询（Check 1/2/3）都直接查 `skill_kb_bindings` 无角色过滤。
如果只有 sample 绑定，会误报 "KB ready"，导致检索图 `retrieve_evidence.py:511` 进入检索但找不到有效文档。

**修改：三个 SQL 都加 `ROLE_REF_FILTER`：**

```python
# Check 1: enabled reference bindings exist?
f"SELECT COUNT(1) AS cnt FROM skill_kb_bindings "
f"WHERE skill_id IN ({placeholders}) AND enabled IS TRUE "
f"AND (binding_role IS NULL OR binding_role = 'reference')"

# Check 2: enabled bound docs indexed?
f"... FROM skill_kb_bindings skb JOIN kb_documents d ... "
f"AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')"

# Check 3: retrieval_chunks have kb data?
f"... FROM retrieval_chunks rc JOIN skill_kb_bindings skb ... "
f"AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')"
```

### C4. sample 的运行时定位（回答开放问题 2）

**明确规则：sample 文件不参与 default 检索，不挂载到 deep agent，不影响 KB readiness 判断。**

sample 的唯一运行时用途是 **prompt 上下文注入**（Phase D），告诉 LLM "有这些案例文档可供参考格式"。如果未来需要让 LLM 实际读取 sample 内容，再加一个专用的 `read_sample_file` 工具。

### C5. 受影响链路完整清单（R3 补充发布旁路，R7 补充评审选 skill 链路）

| # | 函数 | 文件 | 行号 | 说明 |
|---|------|------|------|------|
| 1 | `list_bound_doc_ids_for_skills()` | `kb_service.py` | ~640 | KB 语义检索入口 |
| 2 | `resolve_readable_doc_ids_for_skill()` | `library_access_service.py` | ~85 | Deep Agent 文件挂载 |
| 3 | `check_kb_readiness()` Check 1 | `kb_service.py` | ~720 | Binding 计数 |
| 4 | `check_kb_readiness()` Check 2 | `kb_service.py` | ~735 | Indexed doc 计数 |
| 5 | `check_kb_readiness()` Check 3 | `kb_service.py` | ~755 | Chunk 存在性 |
| 6 | 发布 KB 绑定警告 | `skill_service.py` | ~1297 | 发布版本时检查是否有知识库绑定 |
| 7 | `_find_selected_published_skill_for_review_type()` 子查询 | `review_service.py` | ~875 | 用户选定 skill 中按 bound_doc_count 排序 |
| 8 | `_find_auto_published_skill_for_review_type()` 子查询 | `review_service.py` | ~900 | 自动选 skill 按 bound_doc_count 排序 |
| 9 | `_find_bound_doc_fallback_skill_for_review_type()` 子查询 | `review_service.py` | ~923 | Fallback：INNER JOIN 要求至少有 binding |
| 10 | `_assert_kb_bindings_ready()` | `review_service.py` | ~978 | strict_mode 校验：binding_count > 0 才通过 |
| 11 | `_find_selected_published_skill()` 子查询 | `load_skill_version.py` | ~322 | 评审图用户选定 skill 按 bound_doc_count 排序 |
| 12 | `_find_auto_published_skill()` 子查询 | `load_skill_version.py` | ~348 | 评审图自动选 skill 按 bound_doc_count 排序 |
| 13 | `_find_bound_doc_fallback_skill()` 子查询 | `load_skill_version.py` | ~371 | 评审图 fallback（INNER JOIN 要求有 binding） |

**#7-13 详情**（R7 新增）：

所有 7 处共享同一个子查询模式：
```sql
SELECT skill_id, COUNT(1) AS bound_doc_count
FROM skill_kb_bindings
WHERE enabled IS TRUE
GROUP BY skill_id
```

sample-only 绑定会导致：
- 排序误判：sample-only skill 被视为"有知识支撑"排在前面
- Fallback 误通过：`_find_bound_doc_fallback_*` 用 INNER JOIN，sample-only 会被当作有效 fallback
- strict_mode 误通过：`binding_count > 0` 但实际无 reference 文档

全部加 `ROLE_REF_FILTER`：
```sql
SELECT skill_id, COUNT(1) AS bound_doc_count
FROM skill_kb_bindings
WHERE enabled IS TRUE
  AND (binding_role IS NULL OR binding_role = 'reference')
GROUP BY skill_id
```

`_assert_kb_bindings_ready()` 同理：
```sql
COUNT(CASE WHEN skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
      THEN skb.binding_id END) AS binding_count
```

**#6 详情**（R3 新增）：

**文件**: `backend/app/services/skill_service.py` ~line 1295

```sql
SELECT COUNT(1) AS cnt FROM skill_kb_bindings
WHERE skill_id = %s AND enabled IS TRUE
  AND (binding_role IS NULL OR binding_role = 'reference')
```

所有 13 处加同一个 `ROLE_REF_FILTER` 条件。

### C6. 旧 KB flex 管理 API 面同步升级（R9 新增）

**问题**：`/skills/{skill_id}/kb-bindings` 系列 API（admin-only + `kb_flex` feature flag）
底层走 `kb_service.py` 的 `list_skill_bindings()` / `bind_existing_doc()`，
前端走 `api.ts` 的 `KbBinding` 类型和 `listSkillBindings()` 等函数。
这些接口不感知 `binding_role`，sample 持久化后会混入不可区分的"KB binding"列表。

**策略：保留旧 API，同步加 `binding_role`。**（不废弃——仍有 KB 管理页面依赖）

#### 后端

**文件**: `backend/app/services/kb_service.py`

`list_skill_bindings()` (~line 1020) SELECT 增加 `skb.binding_role`：
```sql
SELECT skb.binding_id, skb.skill_id, skb.doc_id,
       skb.binding_scope, skb.enabled, skb.priority, skb.created_at,
       skb.binding_role,  -- ← 新增
       d.doc_title, d.doc_type, d.version_label, d.index_status
```

`bind_existing_doc()` (~line 1040) INSERT 增加 `binding_role` 列，默认 `"reference"`：
```python
def bind_existing_doc(
    conn, skill_id, doc_id, *,
    binding_scope="specific_skill", enabled=True, priority=0,
    binding_role="reference",  # ← 新增，旧调用方不传时默认 reference
):
```

#### 写侧 request contract 全链路（R10 新增）

旧 bind mutation API 需要全链路透传 `binding_role`，否则只能通过 service 默认值创建 implicit-reference 绑定。

**文件**: `backend/app/schemas/kb.py`

`BindExistingDocRequest` (~line 23) 加可选字段：
```python
class BindExistingDocRequest(BaseModel):
    doc_id: str
    binding_scope: Literal["specific_skill", "global"] = "specific_skill"
    enabled: bool = True
    priority: int = 0
    binding_role: Optional[Literal["reference", "sample"]] = None  # ← 新增；None = reference
```

> `data_source` 不出现在此枚举中——data_source 走独立的 data-tables import 链路，不经过 KB binding。

**文件**: `backend/app/api/v1/kb.py`

`bind_existing_doc_api()` (~line 161) passthrough 加 `binding_role`：
```python
result = bind_existing_doc(
    conn,
    skill_id,
    payload.doc_id,
    binding_scope=payload.binding_scope,
    enabled=payload.enabled,
    priority=payload.priority,
    binding_role=payload.binding_role or "reference",  # ← 新增
)
```

#### 批量绑定端点 `POST /skills/{skill_id}/kb-bindings` 保持 reference-only（R11 新增）

**文件**: `backend/app/api/v1/kb.py` ~line 113

`bind_kb()` 是更老的批量绑定端点（接受 `{document_ids, binding_scope}`），
内部循环调 `bind_existing_doc()`。**此端点明确保持 reference-only**，不加 `binding_role` 参数：

- 调用方为旧版批量 KB 绑定流程（前端 `api.ts:956`），语义始终是"批量绑定参考文档"
- sample 绑定使用 `/kb-bindings/bind`（单条 + `binding_role`）或新的 file-bindings API
- 如果需要批量 sample，可以在前端循环调用 `/kb-bindings/bind`

无需改代码——`bind_existing_doc()` 默认 `binding_role="reference"` 已经正确。
但在 `bind_kb()` 函数注释中明确标注：

```python
def bind_kb(...):
    """Legacy batch binding endpoint. Always creates reference bindings.
    For sample bindings, use POST /kb-bindings/bind with binding_role.
    """
```

前端 `bindKbDocuments()` (~line 948) 同理不加 `binding_role`——它的 payload 是 `{document_ids, binding_scope}`，语义固定为 reference。

#### 前端

**文件**: `frontend/src/lib/api.ts`

`KbBinding` 类型加字段：
```typescript
export type KbBinding = {
  // ... existing fields ...
  binding_role?: "reference" | "sample" | null;
};
```

`KbBindingMutationResult` 同理加 `binding_role`。

`bindExistingDoc()` (~line 1012) payload 加可选 `binding_role`：
```typescript
export async function bindExistingDoc(
  skillId: string,
  payload: {
    doc_id: string;
    binding_scope?: string;
    enabled?: boolean;
    priority?: number;
    binding_role?: "reference" | "sample";  // ← 新增
  },
  adminToken: string
): Promise<KbBindingMutationResult> {
```

KB 管理页面如果展示 binding 列表，可以用 badge 显示角色（与 FileBindingsPanel 复用同一套颜色方案）。

---

## Phase D: 运行时 prompt 角色注入（修复 R2-P1-1）

### D0. 问题根因

v2 把角色上下文挂在 `_build_skill_runtime_tools()` 上，但实际 system prompt 生成入口是：
- `_build_system_prompt(version)` at line 1132 — 只接收 `version` dict，无 `conn`/`skill_id`
- 被 `_execute_default()` (line 878) 和 `_execute_deep_agent()` (line 995) 调用

**`_build_system_prompt()` 无法查数据库，所以不能在它内部注入角色上下文。**

### D1. 两个挂接点：`run_skill_sync()` + `_run_task()`（修复 R3-P1）

**文件**: `backend/app/services/general_task_service.py`

v3 误称 `run_skill_sync()` 是"唯一"拥有 `conn + skill_id` 的调用点。
实际还有后台异步入口 `_run_task()` (line 1035)，它直接调 `_execute_deep_agent()` / `_execute_default()`。
**两个入口都必须构建 `file_role_context`，否则同步/异步行为分叉。**

#### 入口 1：`run_skill_sync()` (line 338)

```python
def run_skill_sync(conn, *, skill_id, version, input_text, ...):
    # ... existing audit record creation ...

    # Build file role context (needs conn + skill_id)
    file_role_context = _build_file_role_context(conn, skill_id)

    if runtime_mode == "deep_agent":
        result = _execute_deep_agent(
            run_id, version, input_text, bound_files_snapshot,
            file_role_context=file_role_context,  # ← 新增参数
            ...
        )
    else:
        runtime_tools, runtime_executors = _build_skill_runtime_tools(conn, skill_id)
        result = _execute_default(
            version, input_text,
            tools=runtime_tools, tool_executors=runtime_executors,
            file_role_context=file_role_context,  # ← 新增参数
            ...
        )
```

#### 入口 2：`_run_task()` (line 1035)

```python
def _run_task(run_id: str, payload: dict, version: dict) -> None:
    try:
        with get_conn() as conn:
            # ... existing status update ...
            skill_id = version.get("skill_id") or payload.get("skill_id", "")

            # Build file role context — same as run_skill_sync
            file_role_context = _build_file_role_context(conn, skill_id)

            if runtime_mode == "deep_agent":
                # ... existing snapshot + runtime_files resolution ...
                result = _execute_deep_agent(
                    run_id, version, user_message, snapshot,
                    runtime_files=runtime_files,
                    file_role_context=file_role_context,  # ← 新增
                )
            else:
                runtime_tools, runtime_executors = _build_skill_runtime_tools(conn, skill_id)
                result = _execute_default(
                    version, user_message,
                    tools=runtime_tools, tool_executors=runtime_executors,
                    run_id=run_id,
                    file_role_context=file_role_context,  # ← 新增
                )
```

### D2. `_execute_default()` 追加角色上下文

```python
def _execute_default(
    version, input_text, *,
    tools=None, tool_executors=None, run_id=None,
    model_override=None, temperature_override=None,
    file_role_context: str = "",  # ← 新增
) -> dict:
    system_prompt = _build_system_prompt(version)
    if file_role_context:
        system_prompt += "\n\n" + file_role_context  # ← 追加
    # ... rest unchanged
```

### D3. `_execute_deep_agent()` 追加角色上下文

```python
def _execute_deep_agent(
    run_id, version, input_text, bound_files_snapshot_json, *,
    runtime_files=None, model_override=None, temperature_override=None,
    file_role_context: str = "",  # ← 新增
):
    system_prompt = _build_system_prompt(version)
    if file_role_context:
        system_prompt += "\n\n" + file_role_context  # ← 追加
    # ... pass system_prompt to run_deep_agent()
```

### D4. `_build_file_role_context()` 实现

```python
def _build_file_role_context(conn, skill_id):
    """构建文件角色上下文，供 system prompt 使用。"""
    from app.services.data_table_service import list_skill_data_tables
    sections = []

    # reference files (from skill_kb_bindings)
    # 使用 LEFT JOIN files 兼容 legacy 绑定（source_file_id IS NULL）
    ref_rows = fetch_all(conn, """
        SELECT COALESCE(f.original_name, d.doc_title, skb.doc_id) AS display_name
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE skb.skill_id = %s AND skb.enabled = TRUE
          AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
    """, (skill_id,))
    if ref_rows:
        names = ", ".join(r["display_name"] for r in ref_rows)
        sections.append(f"[参考依据] {names} — 可通过 search_skill_kb 工具检索")

    # data_source tables (from skill_data_tables)
    tables = list_skill_data_tables(conn, skill_id)
    if tables:
        names = ", ".join(f'{t["original_name"]}({t["row_count"]}行)' for t in tables)
        sections.append(f"[操作对象] {names} — 可通过 query_data_table 工具查询")

    # sample files (from skill_kb_bindings with binding_role='sample')
    # 同样 LEFT JOIN 兼容 legacy（虽然 sample 不太可能有 legacy 条目，但保持一致）
    sample_rows = fetch_all(conn, """
        SELECT COALESCE(f.original_name, d.doc_title, skb.doc_id) AS display_name
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE skb.skill_id = %s AND skb.enabled = TRUE
          AND skb.binding_role = 'sample'
    """, (skill_id,))
    if sample_rows:
        names = ", ".join(r["display_name"] for r in sample_rows)
        sections.append(f"[案例] {names} — 参考其格式和风格组织输出")

    if not sections:
        return ""
    return "## 绑定文件\n" + "\n".join(f"- {s}" for s in sections)
```

---

## Phase E: AI 对话创建页——三类文件上传 UI（修复 R2-P1-2）

### E1. 角色 hint 传输方案

**R2 指出 v2 的 "system prompt hint" 方案无传输通道：前端只发 `messages/creation_token/file_ids`，
system prompt 完全由后端 `skill_studio.py:1306` 生成。**

**修复：在 `StudioAICreateRequest` 中增加 `file_role_hints` 字段。**

这是最小后端 contract 变更，不改变 `confirm_requirements` 流程——hint 仅影响 system prompt 中的文件描述。

#### 后端

**文件**: `backend/app/schemas/skill_studio.py`（修复 R3-P2-1：类型安全）

```python
from typing import Literal

class FileRoleHint(BaseModel):
    """用户在前端预选的文件角色，仅作为 LLM 参考。"""
    file_id: str
    role: Literal["reference", "data_source", "sample"]

class StudioAICreateRequest(BaseModel):
    messages: list[StudioMessage]
    creation_token: str | None = None
    file_ids: list[str] = Field(default_factory=list)
    file_role_hints: list[FileRoleHint] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_hints_subset(self):
        """file_role_hints 中的 file_id 必须是 file_ids 的子集。"""
        allowed = set(self.file_ids)
        seen = set()
        filtered = []
        for hint in self.file_role_hints:
            if hint.file_id in allowed and hint.file_id not in seen:
                seen.add(hint.file_id)
                filtered.append(hint)
            # 静默丢弃不在 file_ids 中或重复的 hint
        self.file_role_hints = filtered
        return self
```

**文件**: `backend/app/api/v1/skill_studio.py` ~line 1306

```python
system_prompt = _STUDIO_SYSTEM_PROMPT
# ... existing file_structures injection ...
if file_structures:
    system_prompt += "\n\n" + format_file_context(file_structures)

# ← 新增：注入角色 hint（已通过 Pydantic 校验：枚举合法、file_id ⊆ file_ids、已去重）
if req.file_role_hints:
    hint_lines = []
    for h in req.file_role_hints:
        name = next((s["original_name"] for s in file_structures if s.get("file_id") == h.file_id), h.file_id)
        hint_lines.append(f"- {name} → {h.role}")
    if hint_lines:
        system_prompt += (
            "\n\n## 用户文件角色预选\n"
            "用户已为以下文件预选了角色，请在 confirm_requirements 时参考（可根据对话内容调整）：\n"
            + "\n".join(hint_lines)
        )
```

**不变的部分：**
- `confirm_requirements` 的 `file_roles` 校验逻辑不变
- LLM 仍需通过 tool call 最终确认角色
- 后端仅用 hint 丰富 system prompt 上下文

### E1.1. `_STUDIO_SYSTEM_PROMPT` 文案同步更新（R11 新增）

**问题**：当前 `_STUDIO_SYSTEM_PROMPT`（`skill_studio.py` ~line 92/108/158）包含多处与新设计冲突的旧文案：

| 行号 | 旧文案 | 问题 |
|------|--------|------|
| ~92 | `"C. 处理样例（sample）— 仅帮我理解数据格式，不永久绑定"` | sample 现在会持久化到 `skill_kb_bindings`，不再是"不绑定" |
| ~108 | `"告诉用户运行时需自行上传类似文件"` | sample 已绑定，运行时通过 prompt 注入提供，无需用户再上传 |
| ~158 | `"sample → 不绑定"` | 同上 |

**修复**：更新 `_STUDIO_SYSTEM_PROMPT` 中的三处文案：

```python
# ~line 92: 角色说明
"  C. 处理样例（sample）— 帮我理解数据格式和期望输出，会绑定到技能供运行时参考\n"

# ~line 108: sample 分析步骤
"对标注为「处理样例 sample」的文件：\n"
"1. 分析其数据结构\n"
"2. 提取关键格式特征，作为 prompt 中的格式参考\n"

# ~line 158: 阶段 3 创建说明
"  - sample → 绑定到技能，运行时作为格式参考注入 prompt\n"
```

#### 前端

**文件**: `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

```typescript
experimental_prepareRequestBody: ({ messages: msgs }) => ({
  messages: normalizeStudioMessages(msgs),
  ...(creationToken ? { creation_token: creationToken } : {}),
  ...(attachedFiles.length > 0 ? {
    file_ids: attachedFiles.map(f => f.file_id),
    file_role_hints: attachedFiles.map(f => ({
      file_id: f.file_id,
      role: f.role,
    })),
  } : {}),
}),
```

### E2. 前端状态重构

**文件**: `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

```typescript
type FileRole = "reference" | "data_source" | "sample";
type RoleFile = LibraryFile & { role: FileRole };

const [attachedFiles, setAttachedFiles] = useState<RoleFile[]>([]);

// 分组视图（计算属性）
const filesByRole = useMemo(() => ({
  reference: attachedFiles.filter(f => f.role === "reference"),
  data_source: attachedFiles.filter(f => f.role === "data_source"),
  sample: attachedFiles.filter(f => f.role === "sample"),
}), [attachedFiles]);
```

### E3. UI 设计——三分区文件面板

```
┌─────────────────────────────────────────────────┐
│  📎 附件                                    [收起] │
│                                                 │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐      │
│  │📋 参考依据 │  │📊 操作对象 │  │📝 案例    │      │
│  │ blue-50   │  │ amber-50  │  │ green-50 │      │
│  │           │  │           │  │          │      │
│  │ ▪ drug.pdf│  │ ▪ data.csv│  │ (空)     │      │
│  │ ▪ guide.. │  │           │  │          │      │
│  │  [+ 添加] │  │  [+ 添加] │  │ [+ 添加] │      │
│  └──────────┘  └──────────┘  └──────────┘      │
└─────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────┐
│ [消息输入框]                          [发送按钮]   │
└─────────────────────────────────────────────────┘
```

| 类别 | 图标 | 色调 | 标签 | 说明文案 |
|------|------|------|------|----------|
| reference | `BookOpen` | blue-50/blue-500 | 参考依据 | 指南、标准、药典等，将绑定为知识库 |
| data_source | `Table2` | amber-50/amber-600 | 操作对象 | CSV/Excel 数据文件，运行时可 SQL 查询 |
| sample | `FileText` | green-50/green-600 | 案例 | 示例文档，帮助 AI 理解输出格式 |

**交互细节（v2 修订）：**

1. 消息框左侧保留 📎 按钮，点击展开面板
2. 有文件时自动展开
3. 每类 [+ 添加] 打开 `FileBindingPicker`，选中后按当前类别归入
4. **删除拖拽功能**（v1 P2-2 指出无 update API → 不做角色变更，用"删除 + 重新添加到另一类"替代）
5. data_source 类型限制：`FileBindingPicker` 传入文件类型过滤，只显示 CSV/TSV/XLSX
6. Skill 创建后面板锁定（只读），后续走 Runtime Tab

### E4. 实现组件——`FileRolePicker`

**新建**: `frontend/src/components/skill-editor/FileRolePicker.tsx`

```typescript
type FileRolePickerProps = {
  files: RoleFile[];
  onChange: (files: RoleFile[]) => void;
  disabled?: boolean;
};
```

三列布局，每列对应一个角色，各自有 [+ 添加] 和文件列表。

---

## Phase F: FileBindingsPanel 改为统一文件面板

**替换现有 `FileBindingsPanel`，改为同时展示三种角色文件。**

### F1. 数据源

从 `GET /skills/{skill_id}/files/unified`（Phase B）获取所有文件，按角色分组显示。

### F2. 角色 Badge

```typescript
const ROLE_BADGES = {
  reference: { label: "参考依据", className: "bg-blue-50 text-blue-700" },
  data_source: { label: "操作对象", className: "bg-amber-50 text-amber-700" },
  sample: { label: "案例", className: "bg-green-50 text-green-700" },
} as const;
```

旧数据（`binding_role === null && source_type === "kb_binding"`）显示为"参考依据"（默认）。

### F3. 添加文件——按角色分流（修复 R2-P2-3）

用户点击 [+ 添加文件] 时：

1. 先选角色（三选一 popover）
2. 打开 `FileBindingPicker`，**按角色传入不同参数**
3. 根据角色调用不同 API：
   - **reference**: `POST /library/skills/{skillId}/file-bindings` + `{ binding_role: "reference" }`
   - **data_source**: `POST /library/skills/{skillId}/data-tables/import` + `{ file_id }`
   - **sample**: `POST /library/skills/{skillId}/file-bindings` + `{ binding_role: "sample" }`

#### FileBindingPicker 角色感知改造

**问题**：当前 `FileBindingPicker` 把 `!is_searchable` 文件标记为"未就绪"并禁止选择 (line 126)。
但 data_source 导入只需要 `active + 可读 + 格式合法`，不需要 KB indexing。

**修复**：增加 `readinessCheck` prop：

**文件**: `frontend/src/components/skill-editor/FileBindingPicker.tsx`

```typescript
type FileBindingPickerProps = {
  open: boolean;
  onClose: () => void;
  onSelect: (file: LibraryFile) => void;
  boundFileIds: Set<string>;
  // ← 新增
  readinessCheck?: "searchable" | "doc_exists" | "active_only";  // 默认 "searchable"
  fileTypeFilter?: string[];  // 如 [".csv", ".tsv", ".xlsx"]
};

// 在渲染文件列表时
const notReady =
  props.readinessCheck === "active_only"
    ? false                      // data_source / sample：只要 active 就行
    : props.readinessCheck === "doc_exists"
      ? !file.doc_id             // sample：需要 doc_id 但不要求 is_searchable
      : !file.is_searchable;     // reference：需要 KB 就绪
```

**按角色调用：**
```typescript
// reference — 需要 KB 索引完成
<FileBindingPicker readinessCheck="searchable" />

// sample — 需要 doc_id 存在（文件已注册 KB），不要求索引完成
<FileBindingPicker readinessCheck="doc_exists" />

// data_source — 只要 active
<FileBindingPicker
  readinessCheck="active_only"
  fileTypeFilter={[".csv", ".tsv", ".xlsx"]}
/>
```

`fileTypeFilter` 在文件列表中过滤：只显示 `original_name` 以指定后缀结尾的文件。

### F4. 删除文件——按来源分流

- KB binding（reference/sample）: `DELETE /library/skills/{skillId}/file-bindings/{bindingId}`
- Data table: `DELETE /library/skills/{skillId}/data-tables/{tableId}`

### F5. 不支持角色变更（修复 P2-2）

**明确不做角色切换 UI**。原因：
- reference → data_source 需要删除 KB 绑定 + 重新导入为 PG 表
- data_source → reference 需要删除 PG 表 + 重新创建 KB 绑定
- 这是本质不同的操作，不是改个字段能解决的

用户如需变更角色：删除当前条目 → 以新角色重新添加。UI 中明确说明。

---

## Phase G: Runtime Tab 引导提示

**独立于上述 Phase，可最先实施。**

**文件**: `frontend/src/components/skill-editor/InlineSkillEditor.tsx`

```typescript
{draft.runtime_mode === "deep_agent" && (
  <Card className="border-amber-200 bg-amber-50">
    <CardContent className="py-3 space-y-2">
      <p className="text-sm font-medium text-amber-800">
        Deep Agent 模式需要额外配置
      </p>
      <ul className="text-xs text-amber-700 space-y-1 list-disc pl-4">
        <li>确保至少绑定一个参考依据或操作对象文件</li>
        <li>配置 Agent Policy（沙箱参数、超时时间等）</li>
        <li>建议先在"测试"标签页验证运行效果</li>
      </ul>
    </CardContent>
  </Card>
)}
```

---

## Codex 评审 Finding 对照表

### R1（第一轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| data_source 不能走 createFileBinding | P1 | 新建 `POST .../data-tables/import` 端点，FileBindingsPanel 按角色分流 | A6 + F3 |
| 运行时多条链路不按角色过滤 | P1 | `list_bound_doc_ids_for_skills` + `resolve_readable_doc_ids_for_skill` 加 `binding_role` 条件 | C1 + C2 |
| 前端 file_roles 与 confirm_requirements 冲突 | P2 | ~~不改后端 contract~~ → R2 追加修复：增加 `file_role_hints` 字段 | E1 |
| 无 update binding_role API + 拖拽过度设计 | P2 | 删除拖拽功能，不支持角色变更，用删除+重新添加替代 | F5 |
| 旧数据 binding_role=NULL 语义未定义 | 开放 | NULL = reference，查询条件 `(IS NULL OR = 'reference')` | A4 |
| sample 运行时定位不清 | 开放 | sample 不参与 KB 检索/deep agent 挂载，仅 prompt 注入 | C3/C4 + D |

### R2（第二轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| 角色上下文挂接点错误（挂在不生成 system prompt 的函数上） | P1 | 挂接到 `run_skill_sync()` → 传参给 `_execute_default/_execute_deep_agent` → 追加到 system prompt | D0-D3 |
| 角色 hint 无传输通道（前端状态无法到达后端） | P1 | `StudioAICreateRequest` 增加 `file_role_hints` 字段，后端注入 system prompt | E1 |
| UnifiedSkillFile 不处理 Excel 多 sheet | P2 | 模型以 source（binding/table）为粒度，含 `sheet_name` 字段 | B1 |
| `check_kb_readiness()` 不过滤 sample | P2 | 3 个 SQL 都加 `ROLE_REF_FILTER` | C3 |
| FileBindingPicker 禁止非 searchable 文件，但 data_source 不需要 | P2 | 新增 `readinessCheck` prop，data_source 用 `"active_only"` | F3 |

### R3（第三轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| `_run_task()` 异步入口绕过 `run_skill_sync()`，不会拿到 `file_role_context` | P1 | `_run_task()` 同样调 `_build_file_role_context(conn, skill_id)` 传给执行器 | D1 |
| `file_role_hints: list[dict]` 无类型约束，可注入任意文本 | P2 | 专用 `FileRoleHint` model + `Literal` 枚举 + file_id ⊆ file_ids 校验 | E1 |
| `skill_service.py:1297` 发布 KB 绑定警告不过滤 sample | P2 | 加 `ROLE_REF_FILTER` | C5 |
| 关键文件清单仍写 `_build_skill_runtime_tools()` 注入角色上下文（文档不一致） | 文档 | 更正为 `run_skill_sync()` + `_run_task()` + `_execute_default()` + `_execute_deep_agent()` | 关键文件清单 |

### R4（第四轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| unified 视图 JOIN files 会丢失 legacy 绑定（`source_file_id IS NULL`） | P1 | `file_id`/`original_name` 改为 nullable，增加 `display_name`+`is_legacy`+`doc_title` 字段，复用 `list_file_bindings()` 的 legacy 兼容逻辑 | B1 |
| 单表删除无 service + 审计日志处理策略未定义 | P2 | 新增 `delete_single_data_table(conn, skill_id, table_id)`，审计日志保留不删（不可变审计） | A6.1 |

### R5（第五轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| `_build_file_role_context()` 用 `JOIN files` 排除 legacy reference 绑定 | P1 | 改为 `LEFT JOIN files` + `COALESCE(f.original_name, d.doc_title, skb.doc_id)` 作为 display_name，reference 和 sample 查询同步修复 | D4 |
| `delete_single_data_table()` DROP 失败仍删除元数据，产生 orphan table | P2 | DROP 失败时 `raise`（中止），不删元数据，调用方 rollback 或返回错误 | A6.1 |

### R6（第六轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| import API 响应写成单条，但 XLSX 可返回多张表 | P2 | 响应改为 `{ tables: list[dict] }`，始终返回数组 | A6 |
| "审计不可变"只在单表删除成立，`delete_skill_data_tables()` 仍删审计日志 | P2 | 删除 `data_table_service.py:383` 的 `DELETE FROM data_table_query_log` 行，整 skill 删除也保留审计 | A6.1 |

### R7（第七轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| 评审 skill 选择/排序/strict_mode 的 7 处 `bound_doc_count`/`binding_count` 查询把 sample 算作 KB 支撑 | P1 | `review_service.py` 4 处 + `load_skill_version.py` 3 处，子查询全部加 `ROLE_REF_FILTER`。受影响清单从 6 处扩至 13 处 | C5 |

### R8（第八轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| C5 函数名/编号与代码不一致 | P3 | 更正为实际函数名 + `#7-13` + `7 处` | C5 |

### R9（第九轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| 旧 KB flex API（`/kb-bindings`）不感知 `binding_role`，sample 混入不可区分 | P2 | `list_skill_bindings()` SELECT 加 `binding_role`，`bind_existing_doc()` INSERT 加 `binding_role` 默认 `"reference"`，前端 `KbBinding` 类型加字段 | C6 |

### R10（第十轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| C6 写侧 contract role-blind：`BindExistingDocRequest`/路由/前端 `bindExistingDoc()` 均无 `binding_role` | P2 | 全链路补充：schema 加 `Optional[Literal["reference","sample"]]`，路由 passthrough，前端 payload 加可选字段 | C6 |

### R11（第十一轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| sample 仍卡在 KB-ready/searchable 前置条件：`_resolve_file_doc()` 硬性要求 `is_searchable`，FileBindingPicker 默认 `searchable` 模式 | P2 | `_resolve_file_doc()` 按 `binding_role` 分支校验（sample 只要求 `doc_id` 存在，不要求 `is_searchable`）；FileBindingPicker 新增 `"doc_exists"` 模式给 sample 用 | A2, F3 |
| `_STUDIO_SYSTEM_PROMPT` 多处文案与 sample 持久化新设计冲突（"不永久绑定/运行时需自行上传/不绑定"） | P2 | 更新 3 处文案：sample 描述改为"绑定到技能供运行时参考" | E1.1 |
| 批量绑定端点 `POST /kb-bindings` 未在 C6 中定义角色策略 | P2 | 明确声明 reference-only，无需改代码，加注释 | C6 |
| 关键文件清单漏 `backend/app/api/v1/kb.py` | P3 | 补充 | 文件清单 |
| 页首摘要停留在 R1+R2，与正文不一致 | P3 | 更新为 R1-R11 | 摘要 |

### R12（第十二轮）

| Finding | 级别 | 对策 | Phase |
|---------|------|------|-------|
| 开篇架构表 sample 行仍写"当前无持久化/无运行时行为"，与后续 sample 持久化设计冲突 | P3 | 更新为 `skill_kb_bindings (binding_role="sample")` + prompt 上下文注入 | 架构表 |
| 页首 P3 计数写 1 个，实际已有 4 个 | P3 | 更新统计 | 摘要 |

---

## 实施优先级（修订版）

| 顺序 | Phase | 工作量 | 说明 | 依赖 |
|------|-------|--------|------|------|
| 1 | G (引导提示) | 极小 | 独立，立即可见 | 无 |
| 2 | A (数据层) | 小 | 基础设施 | 无 |
| 3 | C (运行时过滤) | 小 | 紧跟 A | A |
| 4 | A6 + B (数据表 API + 统一视图) | 中 | data_source 管道 + 聚合 | A |
| 5 | D (prompt 角色注入) | 小 | 运行时改进 | A, C |
| 6 | F (统一文件面板) | 中 | 替换 FileBindingsPanel | A6, B |
| 7 | E (三类上传 UI) | 中 | AI 对话创建页改造 | F（复用组件） |

---

## 关键文件清单（修订版）

| 文件 | 操作 | Phase |
|------|------|-------|
| `backend/app/core/database_pg.py` | 修改：`skill_kb_bindings` 加 `binding_role` 列 + migration | A |
| `backend/app/services/file_binding_service.py` | 修改：`create_file_binding()` 加 `binding_role` + 枚举校验 | A |
| `backend/app/api/v1/library.py` | 修改：`FileBindingCreateBody` 加字段；新增 data-tables CRUD 端点 | A, A6 |
| `backend/app/services/data_table_service.py` | 修改：新增 `delete_single_data_table()` 单表删除 | A6.1 |
| `backend/app/api/v1/skill_studio.py` | 修改：`_execute_create_skill()` sample 创建 binding + `file_role_hints` 注入 | A, E |
| `backend/app/schemas/skill_studio.py` | 修改：新增 `FileRoleHint` model + `StudioAICreateRequest.file_role_hints` | E |
| `backend/app/schemas/kb.py` | 修改：`BindExistingDocRequest` 加 `binding_role` 可选字段 | C6 |
| `backend/app/api/v1/kb.py` | 修改：`bind_existing_doc_api()` passthrough `binding_role`；`bind_kb()` 加 reference-only 注释 | C6 |
| `backend/app/services/kb_service.py` | 修改：`list_bound_doc_ids_for_skills()` + `check_kb_readiness()` 加 binding_role 过滤 | C |
| `backend/app/services/library_access_service.py` | 修改：`resolve_readable_doc_ids_for_skill()` 加 binding_role 过滤 | C |
| `backend/app/services/skill_service.py` | 修改：发布 KB 绑定警告加 binding_role 过滤 | C |
| `backend/app/services/review_service.py` | 修改：4 处 bound_doc_count/binding_count 子查询加 ROLE_REF_FILTER | C |
| `backend/app/graph/nodes/load_skill_version.py` | 修改：3 处 bound_doc_count 子查询加 ROLE_REF_FILTER | C |
| `backend/app/services/general_task_service.py` | 修改：`run_skill_sync()` + `_run_task()` 构建 `file_role_context`，`_execute_default()` + `_execute_deep_agent()` 接收并追加到 system prompt | D |
| `backend/app/api/v1/skill_eval.py` 或新文件 | 新增：统一文件视图端点 | B |
| `frontend/src/lib/api.ts` | 修改：`FileBinding` + `UnifiedSkillFile` 类型 + API 函数 | A, B |
| `frontend/src/components/skill-editor/FileBindingsPanel.tsx` | **重写**：改为统一文件面板，按角色分组 + 分流操作 | F |
| `frontend/src/components/skill-editor/FileBindingPicker.tsx` | 修改：新增 `readinessCheck` + `fileTypeFilter` props | F |
| `frontend/src/components/skill-editor/FileRolePicker.tsx` | **新建**：三类文件选择组件 | E |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 修改：状态重构 + 三分区 UI + file_role_hints 传递 | E |
| `frontend/src/components/skill-editor/InlineSkillEditor.tsx` | 修改：deep_agent 引导卡片 | G |

---

## 当前代码现状（供实现参考）

### 三条执行链路详情

**1. Reference 链路（KB 检索）**
```
skill_kb_bindings → kb_documents → Qdrant 向量 + PG FTS
消费函数：
  - list_bound_doc_ids_for_skills() [kb_service.py:633]
    → search_skill_kb tool [general_task_service.py:717]
  - resolve_readable_doc_ids_for_skill() [library_access_service.py:85]
    → resolve_bound_files() [general_agent_runtime_service.py:23]
    → deep agent /input:ro 挂载
```

**2. Data Source 链路（SQL 查询）**
```
skill_data_tables + sdt_* 动态 PG 表
写入函数：
  - import_csv_as_table() [data_table_service.py:141]
  - import_excel_as_table() [data_table_service.py:181]
消费函数：
  - list_skill_data_tables() [data_table_service.py:242]
    → query_data_table tool [general_task_service.py:684]
  - query_data_table() [data_table_service.py:286]（SQL 安全校验 + 执行 + 审计）
```

**3. Sample 链路（当前无）**
```
创建时跳过，无持久化，无运行时行为
v2 方案：存入 skill_kb_bindings(binding_role='sample')
运行时：仅 prompt 注入文件名和说明，不参与检索/挂载
```

### `skill_kb_bindings` 当前 schema
```sql
binding_id VARCHAR PRIMARY KEY,
skill_id VARCHAR NOT NULL REFERENCES skills(skill_id),
doc_id VARCHAR NOT NULL REFERENCES kb_documents(doc_id),
binding_scope VARCHAR NOT NULL,  -- "specific_skill" | "global"
enabled BOOLEAN DEFAULT true,
priority INTEGER DEFAULT 0,
created_at VARCHAR NOT NULL
-- v2 新增: binding_role VARCHAR  -- NULL | "reference" | "sample"
```

### `skill_data_tables` 当前 schema
```sql
table_id VARCHAR PRIMARY KEY,
skill_id VARCHAR NOT NULL REFERENCES skills(skill_id),
source_file_id VARCHAR NOT NULL REFERENCES files(file_id),
pg_table_name VARCHAR NOT NULL,
original_name TEXT NOT NULL,
sheet_name TEXT,
column_names TEXT NOT NULL,  -- JSON array
row_count INTEGER DEFAULT 0,
enabled BOOLEAN DEFAULT true,
owner_user_id VARCHAR DEFAULT 'default',
created_at VARCHAR NOT NULL,
updated_at VARCHAR NOT NULL
UNIQUE(skill_id, pg_table_name)
```
