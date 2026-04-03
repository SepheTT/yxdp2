# execution_protocol 判定与管理（v2，基于 Codex 评审修订）

## Context

v1 方案把协议建议、用户 override、发布入口、运行时可执行性混成了一件事，但这四者的输入源和状态机不同。Codex 评审指出了 5 个根本性问题。本版按评审建议的修订顺序重写。

## 第一步：冻结运行时契约

**结论：`tool_runtime_v1` 仅支持 bundle skill。**

理由：
- `skill_test.py:236` 已明确拒绝无 bundle 的 `tool_runtime_v1`
- `skill_service.py:1297` preflight 要求 `bundle_root_path`
- tool_runtime_v1 runner 的工具（read_file /skill/...、execute_command）依赖 bundle 挂载到沙箱

影响：
- 手动创建、AI 创建的 skill **不自动升级为 `tool_runtime_v1`**
- 这些 skill 如果需要 tool_runtime_v1，必须先有 bundle（通过 GitHub 导入或手动上传 bundle）
- 编辑器中可以显示当前协议，但不提供切换到 `tool_runtime_v1` 的选项（除非有 bundle）

## 第二步：各创建路径的检测输入源

| 创建路径 | 权威输入 | 能否自动判定 | 判定时机 |
|---------|---------|-------------|---------|
| GitHub 导入 | SKILL.md + tree_entries（scripts/、references/） | ✅ 能 | `import_skill_from_github()` 中 scanner 判定 |
| GitHub refresh | 同上 | ✅ 能 | `refresh_listing()` 中重新 scan |
| 手动编辑 | 无 SKILL.md 全文、无 bundle | ❌ 不能 | 不自动判定 |
| AI 创建 | 无 bundle | ❌ 不能 | 不自动判定 |

**统一判定 helper 的输入/输出：**

```python
def suggest_execution_protocol(
    *,
    runtime_mode: str,
    has_scripts: bool,
    script_manifest: list[str] | None,
    allowed_tools_frontmatter: str | None,  # SKILL.md frontmatter 的 allowed-tools 字段
) -> str:
    """返回 'tool_runtime_v1' 或 'code_block_v1'"""
```

判定规则：
1. `runtime_mode != "deep_agent"` → `code_block_v1`
2. `has_scripts and script_manifest` → `tool_runtime_v1`（现有逻辑）
3. `allowed_tools_frontmatter` 包含 `write_file` 或 `execute_command` → `tool_runtime_v1`（新增）
4. 其他 → `code_block_v1`

**不做正文关键词扫描。** 只用结构化字段（frontmatter 的 `allowed-tools`），避免误报。

## 第三步：状态模型

替换 `execution_protocol_overridden BOOLEAN` 为三元模型：

```
skill_versions 表：
  execution_protocol          VARCHAR DEFAULT 'code_block_v1'   -- 实际生效值
  execution_protocol_source   VARCHAR DEFAULT 'auto'            -- 'auto' | 'user' | 'import'
  suggested_execution_protocol VARCHAR DEFAULT NULL              -- scanner 建议值（仅供展示）
```

更新规则：

| 场景 | execution_protocol | source | suggested |
|------|-------------------|--------|-----------|
| GitHub 导入/refresh | scanner 建议值 | `import` | scanner 建议值 |
| 用户在编辑器手动切换 | 用户选择值 | `user` | 不变 |
| 用户点"恢复自动" | suggested 值 | `auto` | 不变 |
| 发布时 source=auto | 重新计算 suggested，如果变了则跟随 | `auto` | 新建议值 |
| 发布时 source=user | 不覆盖 | `user` | 可更新 suggested 供参考 |
| 发布时 source=import | 不覆盖（已由导入决定） | `import` | 可更新 |

## 第四步：改动面

### 改动 1：统一判定 helper

**文件：** `backend/app/services/compatibility_scanner.py`

- 抽出 `suggest_execution_protocol()` 函数（上述签名）
- 现有 `scan_bundle()` 第 301-304 行的逻辑改为调用此函数
- `allowed_tools_frontmatter` 从 SKILL.md 的 frontmatter 解析（已有 `_extract_frontmatter()` 可复用）

### 改动 2：GitHub 导入/refresh 路径（已基本可用，微调）

**文件：** `backend/app/services/github_import_service.py`

- 第 942-947 行：改为调用 `suggest_execution_protocol()`，增加 `allowed_tools_frontmatter` 输入
- refresh 路径（第 1266-1271 行）：同样调用

### 改动 3：发布路径 — 同时覆盖 `publish_version` 和 `publish_listing`

**文件：** `backend/app/services/skill_service.py`

**`publish_version`（第 1384 行）：**
- 仅对 `source == 'auto'` 的版本重新判定
- 非 bundle skill 无法判定，跳过（保持 code_block_v1）
- Bundle skill：从 bundle 读 SKILL.md，调用 `suggest_execution_protocol()`

**`publish_listing`（第 1605 行）：**
- 同样对 `source == 'auto'` 或 `source == 'import'` 的版本重新判定
- 从 bundle 读 SKILL.md + 检查 scripts/，调用 helper

### 改动 4：编辑器 UI

**文件：** `frontend/src/components/skill-editor/SkillEditorPage.tsx`

当前第 466 行已显示 `execution_protocol`，改为：
- 显示 `execution_protocol`（当前生效值）
- 如果有 bundle 且 `runtime_mode === "deep_agent"`，显示下拉框可切换
- 如果无 bundle，下拉框禁用，tooltip 提示"需要 bundle 才能使用 tool_runtime_v1"
- 显示 `suggested_execution_protocol`（如果与当前值不同，显示提示）
- 提供"恢复自动"按钮（将 source 改回 `auto`）

**后端 API：**
- 需要在 skill version 的保存/更新接口中支持 `execution_protocol` + `execution_protocol_source` 字段更新
- 当前 `PATCH /skill-editor/{skill_id}` 只更新 skill 级字段，version 级字段通过 `POST /skills/{id}/versions` 和 `publish` 管理
- 不改 PATCH 接口，而是在创建新版本时（`create_skill_version`）接受 `execution_protocol` 参数

### 改动 5：run-config 返回 execution_protocol

**文件：** `backend/app/services/skill_run_service.py`

`build_run_config()`（第 207 行）增加返回 `execution_protocol` 字段，前端 Skill Run 页面可以显示 badge。

### 不做的事

- **不对手动/AI 创建的 skill 自动判定** — 没有可靠输入
- **不扫描正文关键词** — 误报风险太高
- **不改 PATCH /skill-editor/{skill_id}** — 避免接口语义混乱

## 数据库变更

```sql
ALTER TABLE skill_versions
  ADD COLUMN execution_protocol_source VARCHAR DEFAULT 'auto',
  ADD COLUMN suggested_execution_protocol VARCHAR DEFAULT NULL;
```

历史数据回填：
- 所有 `origin_listing_id IS NOT NULL` 的版本：`source = 'import'`
- 其他：`source = 'auto'`
- `suggested_execution_protocol` 不回填（下次 refresh/publish 时自动填充）

## 关键文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/compatibility_scanner.py` | 抽出 `suggest_execution_protocol()` |
| `backend/app/services/github_import_service.py` | 调用新 helper，传入 allowed_tools |
| `backend/app/services/skill_service.py` | `publish_version` + `publish_listing` 中调用判定 |
| `backend/app/services/skill_run_service.py` | `build_run_config` 返回 execution_protocol |
| `backend/app/core/database_pg.py` | 加 `execution_protocol_source`、`suggested_execution_protocol` 列 |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | 有 bundle 时显示可切换下拉框 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | 显示 execution_protocol badge |

## 验证

### 导入路径
1. 导入 minimax-docx（有 scripts/）→ `tool_runtime_v1`, source=`import`
2. 导入 pptx-generator（无 scripts/，但 allowed-tools 有 write_file）→ `tool_runtime_v1`, source=`import`
3. 导入 paper-planning（allowed-tools 有 write_file）→ `tool_runtime_v1`, source=`import`
4. 导入简单 skill（无 scripts、无 write_file）→ `code_block_v1`, source=`import`

### 编辑器
5. 有 bundle 的 deep_agent skill → 可切换协议，source 变为 `user`
6. 无 bundle 的 skill → 下拉框禁用
7. 点"恢复自动"→ source 回到 `auto`，值跟随 suggested

### 发布
8. source=`auto` 的 bundle skill 发布 → 重新判定
9. source=`user` 的 skill 发布 → 不覆盖
10. `publish_listing` 路径 → 同样遵循上述规则

### 运行时
11. tool_runtime_v1 + 无 bundle → 测试/发布被拒绝（现有行为不变）
12. Skill Run 页面显示 execution_protocol badge

## 与 v1 方案的差异

| v1 | v2 |
|----|-----|
| 四条路径统一自动判定 | bundle 路径自动判定，非 bundle 路径不判定 |
| BOOLEAN override | suggested + effective + source 三元模型 |
| 只覆盖 publish_version | 同时覆盖 publish_version + publish_listing |
| 正文关键词扫描 | 仅 frontmatter allowed-tools 结构化字段 |
| 手动/AI skill 也自动升级 | 手动/AI skill 保持 code_block_v1 除非有 bundle |
