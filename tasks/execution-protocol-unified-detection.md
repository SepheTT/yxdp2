# execution_protocol 统一判定：所有创建路径 + 发布时自动建议

## Context

当前 `execution_protocol` 只在 GitHub 导入且有 `scripts/` 目录时才会被设为 `tool_runtime_v1`。但实际上：
- pptx-generator 没有 `scripts/`，SKILL.md 里描述的是 write_file + execute_command 工作流，应该走 `tool_runtime_v1` 但被误判为 `code_block_v1`
- 手动创建、AI 创建的 skill 完全没有协议判定逻辑，永远是 `code_block_v1`
- 发布新版本时不会重新判定

目标：不管 skill 怎么创建，发布时都跑一次统一的协议判定，给出建议，用户可以 override。

## 当前状态

| 创建方式 | 当前状态 | 应该怎么做 |
|---------|---------|-----------|
| GitHub 导入 | scanner 判定（仅看 scripts/） | 补充 SKILL.md 关键词判定 |
| 手动编辑 | 无，默认 code_block_v1 | 编辑器加协议选择下拉框 |
| AI 创建 | 无，默认 code_block_v1 | 发布时自动分析 SKILL.md 内容判定 |
| 发布新版本时 | 不重新判定 | 每次发布时重新 scan 建议 |

## 方案

### 改动 1：统一判定函数 `suggest_execution_protocol()`

**文件：** `backend/app/services/compatibility_scanner.py`

新增函数，输入为 SKILL.md 内容 + bundle 目录信息（可选），输出为建议的 `execution_protocol`。

判定规则（按优先级）：
1. `runtime_mode != "deep_agent"` → 不适用，返回 `None`
2. 有 `scripts/` 目录 → `tool_runtime_v1`
3. SKILL.md frontmatter 中 `allowed-tools` 包含 `write_file`、`execute_command`、`read_file`、`edit_file` 中任意一个 → `tool_runtime_v1`
4. SKILL.md 正文中出现 `write_file`、`execute_command` 等 tool_call 调用模式描述（如 `tool_call: write_file`、`使用 write_file`） → `tool_runtime_v1`
5. 以上都不满足 → `code_block_v1`

这个函数独立于现有的 `scan_bundle()`，可以被任何路径调用。

### 改动 2：GitHub 导入时调用新判定

**文件：** `backend/app/services/github_import_service.py`

在 `import_skill_from_github()` 中，扫描完成后调用 `suggest_execution_protocol()`，将结果写入 `skill_versions.execution_protocol`。

替代现有仅看 `scripts/` 目录的判定逻辑。同时把建议值写入 `compatibility_report_json.suggested_execution_protocol`。

### 改动 3：发布时自动重新判定

**文件：** `backend/app/services/skill_service.py`（`publish_version` 函数）

发布版本时：
1. 读取该版本的 SKILL.md 内容（从 `compiled_dsl_json` 或 `bundle_root_path` 获取）
2. 调用 `suggest_execution_protocol()`
3. 如果当前 `execution_protocol` 是默认值（`code_block_v1`）且建议值是 `tool_runtime_v1` → 自动更新
4. 如果用户已手动设置过（通过编辑器 override） → 不覆盖

需要在 `skill_versions` 表加一个标记字段（如 `execution_protocol_overridden BOOLEAN DEFAULT FALSE`），区分"默认值"和"用户主动选择"。

### 改动 4：编辑器加协议选择 UI

**文件：** `frontend/src/components/skill-editor/SkillEditorPage.tsx`

在 skill 编辑页面的设置区域（运行模式旁边）增加一个下拉选择框：

- 仅在 `runtime_mode === "deep_agent"` 时显示
- 选项：`code_block_v1`（代码块模式）、`tool_runtime_v1`（工具调用模式）
- 显示当前值 + 系统建议值（如果不同，显示提示"系统建议使用 tool_runtime_v1"）
- 用户选择后标记 `execution_protocol_overridden = true`

**后端 API：** `PATCH /skill-editor/{skill_id}` 已支持更新 skill 版本字段，需确认 `execution_protocol` 在允许更新的字段列表中。

### 改动 5：AI 创建路径

**文件：** `backend/app/api/v1/skill_test.py`（或 AI 创建流程的发布入口）

AI 创建的 skill 发布时，走改动 3 的统一发布判定逻辑。不需要额外改动，只要发布路径调用了 `publish_version`，就会自动触发判定。

### 改动 6：前端提示

在以下位置增加协议相关提示：
- **Skill Run 页面**：卡片区域显示当前执行协议（已有 "Deep Agent" badge，旁边加 "tool_call" 或 "code_block"）
- **编辑器**：发布时如果协议变更，toast 提示"执行协议已自动更新为 tool_runtime_v1"

## 关键文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/compatibility_scanner.py` | 新增 `suggest_execution_protocol()` |
| `backend/app/services/github_import_service.py` | 导入时调用新判定函数 |
| `backend/app/services/skill_service.py` | `publish_version` 中调用判定 + 尊重 override |
| `backend/app/core/database_pg.py` | `skill_versions` 加 `execution_protocol_overridden` 字段 |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | 编辑器加协议选择下拉框 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | 显示当前执行协议 badge |

## 验证

1. 导入 pptx-generator（无 scripts/ 但 SKILL.md 有 write_file）→ 自动判定为 `tool_runtime_v1`
2. 导入 minimax-docx（有 scripts/）→ 自动判定为 `tool_runtime_v1`
3. 导入 paper-planning（无 scripts/、allowed-tools 是 write_file 等）→ 自动判定为 `tool_runtime_v1`
4. 手动创建简单 skill（无 write_file 相关）→ 保持 `code_block_v1`
5. 编辑器中手动切换协议 → override 标记生效，后续发布不覆盖
6. 已有 skill 发布新版本 → 重新判定，但不覆盖用户 override
