# SKILL.md 标准格式对接方案（v2 — 修复 P1/P2）

## Context

**用户目标**：从 GitHub 导入标准 Claude Code Skills（如 awesome-claude-skills 中的 file-organizer），同时保留医疗审核 skill。

**标准 SKILL.md 格式**：frontmatter 仅 `name` + `description`，body 是 LLM system prompt。

**已有双轨架构**：
- `general_task_service.py` 已实现完整执行链（skill_md_path → system prompt → LLM 调用）
- `profile_router.py:45` 抛 `NotImplementedError` 是唯一断点
- `general_runs` 表 + `/api/v1/general-tasks` 端点已存在

**硬规则**：
- 当 SKILL.md 只有 `name` + `description` 时，默认 profile 为 **`general_flexible`**
- `/{skill_id}/export` 默认导出 **latest published** 版本；无 published 版本返回 404；可选 `?version_id=xxx` 指定版本（允许 draft，方便调试）

---

## Step 1：创建 SKILL.md 解析器

**新建** `backend/app/skills_runtime/skillmd_parser.py`

```python
@dataclass
class SkillMdParseResult:
    frontmatter: dict
    body: str                  # frontmatter 后的 markdown body
    full_content: str          # 含 frontmatter 的完整原文（用于 skill_md_path 存储）
    overrides: dict            # 映射后的 create_skill_from_markdown 参数
    is_pharma_skill: bool
    warnings: list[str]
```

**Frontmatter 映射规则**：

| 标准字段 | 药学扩展字段 | DB 字段 |
|---|---|---|
| `name`（必填） | — | `skills.skill_name` |
| `description`（必填） | — | `skill_versions.clinical_intent` |
| `version` | — | `skill_versions.version_label` |
| — | `pharma-profile` / `execution_profile` | `skills.execution_profile` |
| — | `pharma-review-type` / `review_type` | `skills.applicable_review_type` |
| — | `pharma-category` / `category` | `skills.skill_category` |
| `tags` | — | `skill_market_listings.tags`（JSON 数组，已有列） |
| `author` / `license` | — | 存入 `skill_market_listings.extra_meta_json`（新列，Step 8） |

**Profile 推断逻辑**（硬规则，不再默认 medical_strict）：
1. 显式指定 `execution_profile` / `pharma-profile` → 使用指定值
2. 含任意 `pharma-` 前缀字段 或 `review_type` → `medical_strict`
3. **其他所有情况** → `general_flexible`

**复用**：提取 `github_import_service._parse_frontmatter()` 的 yaml.safe_load 逻辑到此模块，github_import_service 改为调用新模块。

---

## Step 2：修改 `skill_service.py` — 双轨导入

**修改** `backend/app/services/skill_service.py`

### 2a. `create_skill_from_markdown()` 入口添加 frontmatter 检测

```python
def create_skill_from_markdown(conn, *, file_name, markdown_text, overrides=None):
    content = _normalize_text(markdown_text)
    overrides = overrides or {}

    # Frontmatter 检测
    parse_result = None
    if content.startswith("---"):
        from app.skills_runtime.skillmd_parser import parse_skill_md
        parse_result = parse_skill_md(content)
        merged = {**parse_result.overrides}
        merged.update({k: v for k, v in overrides.items() if v is not None})
        overrides = merged

    # 根据 execution_profile 分流
    execution_profile = overrides.get("execution_profile", "medical_strict")
    if execution_profile == "general_flexible":
        return _create_general_skill(conn, file_name, content, parse_result, overrides)
    else:
        # 医疗管线：传 body（去掉 frontmatter），避免 frontmatter 行污染规则提取
        medical_content = parse_result.body if parse_result else content
        return _create_medical_skill(conn, file_name, medical_content, parse_result, overrides)
```

### 2b. 新增 `_create_general_skill()`

**解决 P1-1（round-trip）和 P1-2（pack_format/skill_md_path 落库）**

```python
def _create_general_skill(conn, file_name, content, parse_result, overrides):
    """通用 skill 路径：保存完整 SKILL.md，不做规则提取/编译。"""
    skill_name = overrides.get("skill_name") or _extract_markdown_title(content, file_name)

    # 1. 创建 skill（execution_profile="general_flexible"）
    skill_id = create_skill(conn, {
        "skill_name": skill_name,
        "skill_code": overrides.get("skill_code") or _safe_skill_code("general_task", file_name),
        "skill_category": overrides.get("skill_category") or "general",
        "applicable_review_type": "general_task",
        "execution_profile": "general_flexible",
    })

    # 2. 保存完整 SKILL.md 到存储（含 frontmatter，不截断）
    full_content = parse_result.full_content if parse_result else content
    stored_path = _write_skill_md_file(conn, file_name, full_content)

    # 3. 创建 version — 写入 pack_format + skill_md_path
    version_id = _create_general_version(conn, skill_id, overrides, stored_path, full_content)

    return {
        "skill_id": skill_id,
        "version_id": version_id,
        "skill_name": skill_name,
        "skill_code": ...,
        "skill_category": "general",
        "applicable_review_type": "general_task",
        "execution_profile": "general_flexible",
        "parse_summary": {
            "title": skill_name,
            "rule_template_count": 0,
            "decision_rule_count": 0,
            # ... 其他字段为 0/空
        },
        "validation_result": "pass",
        "validation_messages": [],
        "auto_sandbox_passed": True,
    }
```

### 2c. `_write_skill_md_file()` — 专用存储函数

```python
def _write_skill_md_file(conn, file_name, full_content):
    """保存完整 SKILL.md（含 frontmatter）到 storage，返回存储路径。

    复用 _write_import_source_file() 的存储 + files 表写入逻辑，
    仅此一次写入，不重复保存。
    """
    # 改造 _write_import_source_file 返回 (file_id, stored_path) 二元组
    # 而非仅返回 file_id，避免额外 SELECT 查询
    _file_id, stored_path = _write_import_source_file(conn, file_name=file_name, markdown_text=full_content)
    return stored_path
```

**配套改造** `_write_import_source_file()`（skill_service.py:388-410）：

```python
# 现有返回值
return file_id

# 改为
return file_id, str(stored_path)
```

所有现有调用点（skill_service.py:747, :906）改为 `file_id, _ = _write_import_source_file(...)` 或 `file_id = _write_import_source_file(...)[0]`，保持向后兼容。

### 2d. `_create_general_version()` — 写入 pack_format + skill_md_path

**关键：INSERT 语句包含 pack_format 和 skill_md_path 两列**

现有 `create_skill_version()` 的 INSERT（skill_service.py:612-640）不包含这两列。
对于 general skill，新建独立函数直接写入完整字段：

```python
def _create_general_version(conn, skill_id, overrides, stored_path, full_content):
    version_id = str(uuid.uuid4())
    version_label = overrides.get("version_label") or f"md-import-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"

    execute(conn, """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          contraindication_notes, input_schema_json, output_schema_json,
          rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published, release_note,
          pack_format, skill_md_path, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        version_id, skill_id, version_label,
        overrides.get("clinical_intent") or overrides.get("description", ""),
        full_content,                                # logic_notes = 完整内容（不截断）
        None,                                        # 无禁忌症
        dumps_json({"source": "skill_md"}),          # input_schema
        dumps_json({}),                              # output_schema
        dumps_json([]),                              # 空规则列表
        dumps_json([]),                              # 空风险映射
        dumps_json({"rules": [], "compile_meta": {"general_skill": True}}),
        "pass",                                      # 通用 skill 直接 pass
        dumps_json([]),
        0, None,
        "skill_md",                                  # ← pack_format 落库
        str(stored_path),                            # ← skill_md_path 落库
        utc_now_iso(),
    ))
    return version_id
```

**消费闭环验证**：
- `general_task_service._build_system_prompt(version)` 第 227 行读取 `version.get("skill_md_path")`
- `_read_skill_md_safe()` 从 `stored_path` 读取文件内容作为 system prompt
- 数据流：`stored_path` → DB `skill_md_path` 列 → `_build_system_prompt()` → `_call_llm_raw()`

### 2e. 重构 `_create_medical_skill()`

将现有 `create_skill_from_markdown()` 644-783行的医疗逻辑原封不动提取为 `_create_medical_skill(conn, file_name, content, parse_result, overrides)`。

**关键**：`content` 参数接收的是 `parse_result.body`（已去掉 frontmatter），不是原始全文。这样 `_extract_markdown_title()`、`_detect_review_type()`、`_extract_rules_from_markdown()` 等函数不会被 frontmatter 行（如 `name: ...`）污染。

医疗分支同样保存完整 SKILL.md 到 skill_md_path（用于导出 round-trip）：
```python
if parse_result:
    stored_path = _write_skill_md_file(conn, file_name, parse_result.full_content)
    # 创建 version 后 UPDATE skill_md_path
    execute(conn, "UPDATE skill_versions SET skill_md_path = %s, pack_format = 'skill_md' WHERE skill_version_id = %s",
            (str(stored_path), version_id))
```

overrides 已在 2a 步骤合并完毕，医疗管线的规则提取/编译/验证行为完全不变。

---

## Step 3：补完 general_flexible 执行路径

**修改** `backend/app/graph/profile_router.py`（第 45-47 行）

```python
# 现有代码
raise NotImplementedError(
    f"General Engine 尚未实现 (engine_profile={engine_profile})，请等待 PR5"
)

# 改为（友好错误信息，引导正确入口）
raise ValueError(
    "General skills should be executed via POST /api/v1/general-tasks, "
    "not through the medical review pipeline."
)
```

注：general skill 有独立端点 `/api/v1/general-tasks`（已实现），不经过 profile_router。这里只是防御性修复。

---

## Step 4：导出功能

**修改** `backend/app/services/skill_service.py` — 新增 `export_skill_as_md()`

**Round-trip 闭环设计**：

```
导入时：完整 SKILL.md → full_content → _write_skill_md_file() → skill_md_path 列（不截断）
导出时：读 skill_md_path 原文 → 返回（bit-for-bit 一致）
```

```python
def export_skill_as_md(conn, skill_id: str, version_id: str = None) -> str:
    """导出 skill 为 SKILL.md 格式。

    Returns: SKILL.md 完整内容（含 frontmatter）。
    Raises: ValueError 当 skill 不存在或无 published 版本时。
    """
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError(f"skill not found: {skill_id}")

    if version_id:
        # 指定 version_id 时允许导出 draft（方便开发调试），不限制 is_published
        version = fetch_one(conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s",
            (version_id, skill_id))
    else:
        version = fetch_one(conn, """
            SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1
            ORDER BY created_at DESC LIMIT 1
        """, (skill_id,))

    if not version:
        raise ValueError("no published version found for export")

    # 优先级 1：skill_md_path 原文（round-trip bit-for-bit 一致）
    if version.get("skill_md_path"):
        content = _read_skill_md_safe(version["skill_md_path"])
        if content:
            return content

    # 优先级 2：从 DB 元数据重建 SKILL.md（老 skill 无 skill_md_path 时的兜底）
    import yaml
    fm = {"name": skill["skill_name"], "description": version.get("clinical_intent", "")}
    if skill.get("execution_profile") == "medical_strict":
        fm["pharma-profile"] = "medical_strict"
        fm["pharma-review-type"] = skill.get("applicable_review_type", "")
        fm["pharma-category"] = skill.get("skill_category", "")

    body = version.get("logic_notes") or _rules_to_markdown(version)
    return f"---\n{yaml.dump(fm, allow_unicode=True, default_flow_style=False)}---\n\n{body}"
```

**新增** `_rules_to_markdown(version)` — 从 `rule_templates_json` 反向生成简化 markdown（仅作为兜底）。

**`_read_skill_md_safe()`** — 已在 `general_task_service.py:242` 实现。提取为公共函数或在 skill_service 中复制（含 path traversal 防护）。

**修改** `backend/app/api/v1/skills.py` — 新增 `GET /{skill_id}/export`

```python
@router.get("/{skill_id}/export")
async def export_skill(skill_id: str, version_id: str = None, conn=Depends(get_db)):
    content = export_skill_as_md(conn, skill_id, version_id)
    return Response(
        content=content,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{skill_id}_SKILL.md"'},
    )
```

---

## Step 5：增强 GitHub Import — 统一解析

**修改** `backend/app/services/github_import_service.py`

### 5a. `_validate_frontmatter` 改为三层校验

```python
def _validate_frontmatter(meta: dict) -> None:
    # 必填：name + description（标准格式仅此两项）
    if not meta.get("name"):
        raise ValueError("frontmatter missing required field: name")
    if not meta.get("description"):
        raise ValueError("frontmatter missing required field: description")

    # 仅当显式声明 execution_profile 时才校验其值
    ep = meta.get("execution_profile")
    if ep is not None:
        ep = str(ep).strip()
        if ep not in _ALLOWED_EXECUTION_PROFILES:
            raise ValueError("frontmatter invalid execution_profile: must be medical_strict or general_flexible")
        if ep == "medical_strict" and not meta.get("review_type"):
            raise ValueError("frontmatter missing required field: review_type (required for medical_strict)")
    # 无 execution_profile 时不报错 — 由 skillmd_parser 推断为 general_flexible
```

### 5b. `import_skill_from_github` 简化

```python
def import_skill_from_github(conn, *, source_id, skill_path, pin_ref=None):
    # ... download content（不变）...
    meta, body = _parse_frontmatter(content)
    _validate_frontmatter(meta)

    # 将完整内容（含 frontmatter）传给 create_skill_from_markdown
    # Step 2a 的 frontmatter 检测会自动处理 profile 推断和分流
    overrides = {"skill_name": str(meta["name"]).strip()[:120]}
    # 移除原先手动组装 execution_profile/review_type/category 的代码（266-274行）
    # 这些现在由 skillmd_parser 统一处理

    skill_result = create_skill_from_markdown(
        conn,
        file_name=f"{skill_path.replace('/', '_')}_SKILL.md",
        markdown_text=content,  # 传完整内容（含 frontmatter）
        overrides=overrides,
    )
    # ... create listing（不变）...
```

### 5c. 现有测试迁移

| 测试 | 当前行为 | 修改后行为 | 处理方式 |
|------|---------|-----------|---------|
| T-FM1 | 解析标准 frontmatter | 不变 | 保留 |
| T-FM2/2b | name/description 缺失报错 | 不变 | 保留 |
| T-FM3 | YAML 格式错误报错 | 不变 | 保留 |
| T-FM4 | general_flexible 允许自定义 review_type | 不变 | 保留 |
| T-FM5 (line 143) | `medical_strict` 无 `review_type` 报错 | **行为不变**：显式声明 `execution_profile: medical_strict` 时仍要求 `review_type` | **保留不改**（测试数据含 `execution_profile: medical_strict`） |
| T-FM6 | 无效 execution_profile 报错 | 不变 | 保留 |
| **新增 T-FM7** | — | 无 `execution_profile` 字段 → `_validate_frontmatter` 不报错 | 新增测试 |
| **新增 T-FM8** | — | 标准 SKILL.md（仅 name+description）→ 导入为 `general_flexible` | 新增集成测试 |
| **新增 T-FM9** | — | 含 `pharma-profile` → 导入为 `medical_strict` | 新增集成测试 |

---

## Step 6：URL 直接导入端点

**修改** `backend/app/api/v1/skills.py` — 新增 `POST /import-from-url`

```python
@router.post("/import-from-url")
async def import_skill_from_url(
    url: str = Form(...),
    conn=Depends(get_db),
    _admin=Depends(require_admin),      # 强制 admin 鉴权
):
```

**安全措施**（完整 SSRF 防护）：

| 威胁 | 防护措施 | 实现方式 |
|------|---------|---------|
| 内网探测 (SSRF) | 解析后 IP 检查 | `socket.getaddrinfo()` → 遍历所有返回地址 → 拒绝条件：`is_private` / `is_loopback` / `is_link_local` / `is_unspecified` / `is_reserved` / `is_multicast` 任一为 True。IPv4 和 IPv6 同策略。 |
| DNS rebinding | **不做自定义 Host 直连**（复杂度高、易出错）。防护策略：域名白名单 + 解析后公网 IP 检查 + 禁止重定向，三层防护已足够 | — |
| 重定向攻击 | 禁止重定向 | `httpx.Client(follow_redirects=False)` |
| 域名白名单 | 仅允许已知安全域名 | 默认 `github.com`, `raw.githubusercontent.com`, `gitee.com`；通过 `SKILL_IMPORT_ALLOWED_DOMAINS` 环境变量扩展 |
| 文件过大 | 50KB 限制 | 预检 `Content-Length` + 读取时流式截断 |
| 非 HTTPS | 拒绝 HTTP | URL scheme 检查 |
| 未授权访问 | Admin 鉴权 | 复用现有 `require_admin` 中间件（检查 `backend/app/api/` 中现有 admin 鉴权模式） |

**`require_admin` 依赖**：
- **已有实现**：`backend/app/api/deps.py:14` — `require_admin(x_admin_token: str = Header(None, alias="X-Admin-Token"))`
- 校验 `X-Admin-Token` header 与 `settings.admin_token`（环境变量 `ADMIN_TOKEN`）
- 直接 `from app.api.deps import require_admin` 复用，无需新建

---

## Step 7：validator 放宽

**修改** `backend/app/skills_runtime/validator.py`

### 7a. 函数签名变更

```python
# 现有签名（validator.py:21）
def validate_compiled_skill(dsl: dict[str, Any], review_type: str = "") -> tuple[str, list[str]]:

# 改为
def validate_compiled_skill(
    dsl: dict[str, Any],
    review_type: str = "",
    execution_profile: str = "medical_strict",  # 新参数，默认值保持向后兼容
) -> tuple[str, list[str]]:
    rules = dsl.get("rules", [])

    # 通用 skill：空规则合法，直接 pass
    if execution_profile == "general_flexible":
        compile_meta = dsl.get("compile_meta") if isinstance(dsl.get("compile_meta"), dict) else {}
        if compile_meta.get("general_skill"):
            return "pass", []

    # 以下为 medical_strict 现有逻辑，完全不变
    if not isinstance(rules, list):
        return "error", ["rules must be an array"]
    # ... 其余现有代码不变 ...
```

### 7b. 调用方迁移

**修改** `skill_service.py:compile_version()`（~822-823 行）：

```python
# 现有代码
review_type = str(row.get("applicable_review_type") or "")
validation_result, validation_messages = validate_compiled_skill(dsl, review_type=review_type)

# 改为
review_type = str(row.get("applicable_review_type") or "")
execution_profile = str(row.get("execution_profile") or "medical_strict")
validation_result, validation_messages = validate_compiled_skill(
    dsl, review_type=review_type, execution_profile=execution_profile,
)
```

**修改** `compile_version()` 的 SQL（~789-794 行）加入 `s.execution_profile`：

```sql
-- 现有
SELECT sv.*, s.applicable_review_type
FROM skill_versions sv JOIN skills s ON s.skill_id = sv.skill_id
WHERE sv.skill_id = %s AND sv.skill_version_id = %s

-- 改为
SELECT sv.*, s.applicable_review_type, s.execution_profile
FROM skill_versions sv JOIN skills s ON s.skill_id = sv.skill_id
WHERE sv.skill_id = %s AND sv.skill_version_id = %s
```

**其他调用点检查**：`validate_compiled_skill` 在 `validate_version()` 中也有调用（~843行），同样需要传入 `execution_profile`。

注意：通用 skill 的 `_create_general_skill()` 不调用 `compile_version()`，所以这是防御性修复。

---

## Step 8：author/license 元数据存储

**修改** `backend/app/core/database_pg.py`

### 8a. 表定义

```python
# skill_market_listings 表新增列
Column("extra_meta_json", Text),  # {"author": "...", "license": "MIT", ...}
```

### 8b. 迁移语句

```python
# 添加到 _PG_MIGRATIONS 列表
"ALTER TABLE skill_market_listings ADD COLUMN IF NOT EXISTS extra_meta_json TEXT",
```

### 8c. `market_service.py` 改造

**`create_listing()`**（market_service.py:18-67）：

在 INSERT 语句中新增 `extra_meta_json` 列：

```python
# 现有 INSERT 列表（market_service.py:31-35）末尾追加：
#   install_count, created_at, updated_at)
# 改为：
#   install_count, extra_meta_json, created_at, updated_at)

# payload 中新增：
payload.get("extra_meta_json"),  # 在 install_count 之后
```

**`update_listing()`**（market_service.py:70-104）：

在可更新字段列表中新增 `extra_meta_json`：

```python
# 现有（market_service.py:79）
for field in ("display_name", "display_description", "trust_level", "version_id", "status"):
# 改为
for field in ("display_name", "display_description", "trust_level", "version_id", "status", "extra_meta_json"):
```

**`list_listings()` / `get_listing()`**：无需改动 — 使用 `SELECT *`/`SELECT l.*` 自动包含新列。在返回结果中做 JSON 反序列化：

```python
# list_listings 的 for row in rows 循环中追加：
row["extra_meta"] = loads_json(row.get("extra_meta_json"), {})
```

### 8d. 调用方写入路径

在 `github_import_service.import_skill_from_github()` 的 `create_listing()` 调用处：

```python
extra_meta = {}
if meta.get("author"):
    extra_meta["author"] = str(meta["author"])
if meta.get("license"):
    extra_meta["license"] = str(meta["license"])

listing_result = create_listing(conn, {
    # ... 现有字段 ...
    "extra_meta_json": dumps_json(extra_meta) if extra_meta else None,
})
```

### 8e. 测试改造

**修改** `backend/tests/unit/test_skill_market.py`：

- `test_create_listing` 新增 `extra_meta_json` 字段验证
- 新增 `test_create_listing_with_extra_meta`：传入 author/license → 验证落库 → 验证 `list_listings` 返回中包含 `extra_meta`
- 现有测试不传 `extra_meta_json` 时应兼容（列默认 NULL）

---

## 文件变更清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `backend/app/skills_runtime/skillmd_parser.py` | **新建** | 解析器 + frontmatter 映射 + profile 推断 |
| `backend/app/services/skill_service.py` | 修改 | frontmatter 检测 + `_create_general_skill()` + `_write_skill_md_file()` + `_create_general_version()` + `export_skill_as_md()` + `_create_medical_skill()` 重构 |
| `backend/app/graph/profile_router.py` | 修改 | `NotImplementedError` → `ValueError` 友好提示（1行） |
| `backend/app/services/github_import_service.py` | 修改 | 放宽校验 + 简化导入（移除手动 override 组装） |
| `backend/app/api/v1/skills.py` | 修改 | `GET /{skill_id}/export` + `POST /import-from-url`（admin + SSRF 防护） |
| `backend/app/skills_runtime/validator.py` | 修改 | 新增 `execution_profile` 参数 + general 短路 |
| `backend/app/core/database_pg.py` | 修改 | listings 表加 `extra_meta_json` 迁移 |
| `backend/app/services/market_service.py` | 修改 | `create_listing` / `update_listing` / `list_listings` 支持 `extra_meta_json` |
| `backend/tests/unit/test_skillmd_parser.py` | **新建** | 解析器：标准格式、药学格式、profile 推断、边界 |
| `backend/tests/unit/test_github_import.py` | 修改 | 新增 T-FM7/FM8/FM9（T-FM5 **不改**） |
| `backend/tests/unit/test_skill_market.py` | 修改 | 新增 `extra_meta_json` 相关测试 |
| `backend/tests/unit/test_skillmd_roundtrip.py` | **新建** | 导入→导出→重导入 bit-for-bit 一致性测试 |

---

## 数据流总览

```
标准 SKILL.md（name+description only）
  → skillmd_parser.parse_skill_md()
    → is_pharma_skill=False, overrides.execution_profile="general_flexible"
  → create_skill_from_markdown()
    → _create_general_skill()
      → full_content 存入 skill_md_path（含 frontmatter，不截断）
      → pack_format="skill_md" 写入 DB
      → 空规则、空 DSL、validation_result="pass"
      → 不调用 compile_version()
      → 不调用 _create_auto_sandbox_run_for_import()
  → 执行：POST /api/v1/general-tasks
    → general_task_service._build_system_prompt(version)
      → 读 version["skill_md_path"] → _read_skill_md_safe() → 文件内容
    → _call_llm_raw(system_prompt, user_input) → 自由文本输出
  → 导出：GET /api/v1/skills/{id}/export
    → export_skill_as_md() → 读 skill_md_path 原文
    → round-trip bit-for-bit 一致

药学 SKILL.md（含 pharma-* 或 execution_profile/review_type 字段）
  → skillmd_parser.parse_skill_md()
    → is_pharma_skill=True, overrides.execution_profile="medical_strict"
  → create_skill_from_markdown()
    → _create_medical_skill()
      → 现有管线完全不变：规则提取 → 编译 → 验证 → 沙盒
  → 执行：POST /api/v1/reviews（ReviewWorkflow 管线）
  → 导出：读 skill_md_path 或从 DB 重建

无 frontmatter 的纯 markdown（旧格式兼容）
  → content 不以 "---" 开头
  → parse_result = None
  → execution_profile 由 overrides 决定（默认 medical_strict，与现有行为一致）
  → 走 _create_medical_skill()，行为完全不变
```

---

## 验证方式

```bash
# 1. 全量单测（确保不破坏现有 462 tests）
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s tests -p 'test_*.py' -v

# 2. 新增测试专项
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_skillmd_parser -v
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_skillmd_roundtrip -v

# 3. 端到端：导入标准 SKILL.md
curl -X POST http://localhost:8000/api/v1/skills/import-from-url \
  -H "X-Admin-Token: ${ADMIN_TOKEN}" \
  -d "url=https://raw.githubusercontent.com/ComposioHQ/awesome-claude-skills/main/file-organizer/SKILL.md"
# 验证：execution_profile=general_flexible, pack_format=skill_md, skill_md_path 非空

# 4. Round-trip 验证
curl http://localhost:8000/api/v1/skills/${SKILL_ID}/export > exported.md
# 重导入 exported.md，再导出
# diff exported.md re-exported.md → 应为空（bit-for-bit 一致）

# 5. 医疗 skill 回归
# 现有导入测试全部通过，T-FM5 不变
# 新增 T-FM8/FM9 验证药学字段推断

# 6. general_task_service 消费验证
# 导入标准 SKILL.md → 发布 → 安装 → POST /api/v1/general-tasks
# 验证 _build_system_prompt() 正确读取 skill_md_path 内容
```
