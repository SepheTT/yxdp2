# execution_protocol 小补丁：导入判定 + 编辑器手选

## Scope 定义

本轮仅做两件事：
1. GitHub 导入/refresh 时，scanner 加 `allowed-tools` frontmatter 检测，提高 `tool_runtime_v1` 建议准确率
2. 在主编辑器（SkillEditorPage）中允许用户手动选择 `execution_protocol`

## 明确的非目标

- 不处理 runtime_mode 治理（建议/裁决/状态机）
- 不做发布时重判定（publish_version / publish_listing）
- 不加新数据库字段（无 source、无 suggested）
- 不做历史数据迁移
- 不做手动/AI 创建 skill 的自动协议判定
- 不单独为 InlineSkillEditor、Skill Studio、import preview 设计协议选择 UI。但由于改动放在共享的 EditorDraft / payload 链路上，这些入口会被动继承 `execution_protocol` 字段的读写能力——这是预期行为，不是漏项

## 改动 1：scanner 加 allowed-tools 检测

**文件：** `backend/app/services/compatibility_scanner.py`

当前判定逻辑（~line 301-304）：
```python
if report.suggested_runtime_mode == "deep_agent" and report.script_manifest:
    report.suggested_execution_protocol = "tool_runtime_v1"
```

改为：
```python
if report.suggested_runtime_mode == "deep_agent":
    if report.script_manifest:
        report.suggested_execution_protocol = "tool_runtime_v1"
    elif _frontmatter_has_tool_call_tools(frontmatter_text):
        report.suggested_execution_protocol = "tool_runtime_v1"
```

`_frontmatter_has_tool_call_tools()` 的判定方式：
- 从已有的 `_extract_frontmatter()` 拿到 frontmatter 文本
- 用 YAML 解析（已有 yaml 依赖）得到 `allowed-tools` 字段
- 归一化为 `set[str]`：支持两种格式——YAML list（`["write_file", "read_file"]`）和空格/逗号分隔字符串（`"write_file read_file"`），统一小写、去空格
- 如果包含 `write_file` 或 `execute_command` → 返回 True
- 非法值/空值/缺失字段 → 返回 False
- frontmatter YAML 解析异常（malformed YAML）→ 返回 False，不影响导入流程其他逻辑
- 不做正文扫描，只用结构化的 frontmatter 字段

## 改动 2：编辑器加 execution_protocol 下拉框

共享状态链路改动，涉及多个文件：

### 2a. 前端类型 + bundle 字段透传

**文件：** `frontend/src/lib/api.ts`

- `SkillVersion` 类型已有 `execution_protocol`（`api.ts:282`），无需改
- `CreateSkillVersionPayload`（~line 314）**补上** `execution_protocol?: string`——当前缺失，后端已支持（`skill_service.py:676`）
- `SkillVersion` 类型**补上** `has_bundle?: boolean`——用于前端判断是否允许选择 `tool_runtime_v1`

**后端：** 版本详情返回时补上 `has_bundle: bool(bundle_root_path)`，改动很小

### 2b. 编辑器共享状态

**文件：** `frontend/src/components/skill-editor/types.ts`（~line 38）

`EditorDraft` 类型加 `execution_protocol?: string`。

**文件：** `frontend/src/components/skill-editor/useSkillEditorState.ts`（~line 125）

- 从 version 读入 `execution_protocol` 到 draft
- `editorDraftToPayload` 中把 `execution_protocol` 写入创建版本 payload

### 2c. 编辑器页面 UI

**文件：** `frontend/src/components/skill-editor/SkillEditorPage.tsx`

当前 ~line 466 已有只读显示：
```tsx
协议: <code>{selectedVersion.execution_protocol ?? "code_block_v1"}</code>
```

改为下拉框：
- 仅在 `runtime_mode === "deep_agent"` 时显示
- 选项：`code_block_v1`（代码块模式）、`tool_runtime_v1`（工具调用模式）
- 无 bundle 时的处理：通过 `has_bundle` 字段（后端补上）在前端**禁用** `tool_runtime_v1` 选项，tooltip 提示"需要 bundle 才能使用工具调用模式"。这样从源头阻止用户保存不可运行的协议配置，不依赖发布时的 preflight 兜底
- 选择后更新 draft，随下次保存/创建版本持久化

### 2d. 后端

后端 `skill_service.py:676` 创建版本时**已接受** `execution_protocol` 参数，无需新增后端改动。

## 波及范围说明

由于 EditorDraft 和 editorDraftToPayload 是共享的，以下入口会受到波及：
- **Skill Studio prompt 编辑页**（`/skill-studio/prompt/[skillId]`）：直接复用 SkillEditorPage 组件，**会同步显示** execution_protocol 下拉框——这是预期行为，不是越界改动
- **InlineSkillEditor**：复用 payload helper，仅继承字段读写能力，**不会新增下拉框 UI**

## 关键文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/compatibility_scanner.py` | 加 `_frontmatter_has_tool_call_tools()` |
| `backend/app/services/skill_service.py` 或版本序列化处 | 返回 `has_bundle` 字段 |
| `frontend/src/lib/api.ts` | `SkillVersion` 补 `has_bundle`，`CreateSkillVersionPayload` 补 `execution_protocol` |
| `frontend/src/components/skill-editor/types.ts` | `EditorDraft` 加 `execution_protocol` |
| `frontend/src/components/skill-editor/useSkillEditorState.ts` | draft 读写 + payload 输出 |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | 下拉框 UI |

## 验证

### Scanner
1. 重新导入 pptx-generator（无 scripts/，但 allowed-tools 有 write_file）→ 自动 `tool_runtime_v1`
2. 重新导入 paper-planning（allowed-tools 有 write_file）→ 自动 `tool_runtime_v1`
3. 导入无 allowed-tools 的简单 skill → 保持 `code_block_v1`
4. allowed-tools 为 YAML list 格式 → 正确解析
5. allowed-tools 为空格分隔字符串格式 → 正确解析
6. allowed-tools 缺失或非法值 → 返回 False，不影响其他判定

### 编辑器
7. 编辑器中手动切换 execution_protocol → 保存/创建新版本后生效
8. 无 bundle 的 skill → tool_runtime_v1 选项禁用，无法选择
9a. 无 bundle 时尝试保存 tool_runtime_v1 → 前端阻止，不会落库
9. Skill Studio prompt 编辑页 → 显示与主编辑器相同的下拉框
10. InlineSkillEditor 保存版本 → execution_protocol 字段正确携带，不显示下拉框

### Scanner 异常路径
7. frontmatter YAML 格式错误（malformed）→ 返回 False，导入不中断

### 回归
12. 运行时执行链路不改；仅新增手动选择入口
13. InlineSkillEditor 通过共享 payload 正确携带字段，不出错
