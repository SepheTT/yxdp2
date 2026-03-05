# Skill 编辑器：通用 AI 应用构建平台

## Context

用户需要一个通用的 Skill 创建/编辑器，核心定位是 **AI 应用构建平台**（类似 Dify/Coze 的 Prompt 编辑器）。当前 skill 编辑页 (`skills/[skillId]/edit/page.tsx`) 使用 raw JSON textarea 编辑所有字段，UX 极差。

**设计目标**：
- Prompt Mode 是主力编辑模式：定义 Prompt 模板 + 输入字段 + 模型配置 → 生成可运行的 AI 工具
- medical_strict 技能统一到新编辑器（Prompt + Rules 扩展面板）
- 工作流模式（React Flow）纳入完整规划

**参考设计文档**：`tasks/Skilldev.md`（CodeMirror + Schema Editor + React Flow + AI 生成）

---

## 现有系统分析

### 后端（大部分可复用，少量新增）

**数据模型**：
- `skills` 表：skill_id, skill_name, skill_code, skill_category, applicable_review_type, status(draft/published), execution_profile(medical_strict/general_flexible)
- `skill_versions` 表（immutable）：version_label, clinical_intent, logic_notes, contraindication_notes, input_schema_json, output_schema_json, rule_templates_json, risk_mapping_rules_json, compiled_dsl_json, validation_result, is_published, pack_format, skill_md_path

**执行模型**：
| Profile | 创建流程 | 运行时 |
|---|---|---|
| `medical_strict` | 提取规则 → 编译 DSL → 校验 → 沙箱测试 → 发布 | LangGraph 工作流：规则推理 + 证据约束 |
| `general_flexible` | 存 SKILL.md → 自动发布 | 独立 general_task 队列，LLM 直接调用 |

**⚠️ General Runtime 当前执行链路（必须理解）**：
- `_build_system_prompt(version)` 优先级：`skill_md_path`(文件) → `clinical_intent`(文本) → fallback
- `_call_llm_raw()` 使用**全局** LLM 配置（`settings.llm_model_name/temperature/max_tokens`），无 per-skill 覆盖
- `logic_notes` 和 `output_schema_json` **不被 general runtime 读取**
- 关键文件：`backend/app/services/general_task_service.py` lines 397-415, 444-513

**⚠️ General Flexible 发布链路（必须理解）**：
- 导入时：`_create_general_skill()` 直接设 `is_published=1` + `status='published'`（自动发布，无需 sandbox）
- `publish_version()` **不检查 execution_profile**，对所有 skill 都要求 `sandbox_runs.passed=1`
- 因此：编辑器通过 `POST /skills/{id}/versions` 创建新草稿后，无法直接调用 `publish_version()` 发布 general_flexible 版本（会卡在 sandbox 检查）
- 关键文件：`backend/app/services/skill_service.py` lines 687-781（自动发布），1016-1081（publish 检查）

**已有 API 端点**：
- CRUD: `GET/POST /skills`, `GET /skills/{id}`, `GET /skills/{id}/versions`, `POST /skills/{id}/versions`
- 编译发布: `POST /skills/{id}/compile`, `/validate`, `/publish`, `/rollback`
- 导入: `POST /skills/import-markdown`, `/import-from-url`
- KB 绑定: `GET/POST/PUT/DELETE /skills/{id}/kb-bindings/*`
- 导出: `GET /skills/{id}/export`

### 前端（需重写）

**当前编辑页** (`skills/[skillId]/edit/page.tsx`, 642行)：
- 全 Antd 组件，单文件
- rule_templates / schemas / risk_mapping 全部 raw JSON textarea
- 不区分 execution_profile 的编辑体验
- general_flexible 的 SKILL.md 内容存在 logic_notes 中但编辑器不知道

**已安装依赖**：antd, tailwindcss, @tanstack/react-query, react-markdown, remark-gfm, lucide-react, shadcn/ui (badge/button/textarea/collapsible/popover/tooltip/separator/dropdown-menu)

**未安装**：CodeMirror 6 (@codemirror/*), React Flow, Zustand, dnd-kit

---

## Phase 1+2：Prompt 模式编辑器（核心交付）

### 页面布局

```
┌──────────────────────────────────────────────────────────────┐
│  顶部栏：Skill 名称(可编辑) │ 分类 │ Profile Badge │ 版本  │
│          [保存草稿] [编译校验▼] [发布▼] [导出]              │
├──────────────────────────────────────────────────────────────┤
│  左侧 55%                        │  右侧 45%               │
│  ┌────────────────────────────┐  │  ┌────────────────────┐  │
│  │ Tabs:                      │  │  │ 表单预览           │  │
│  │  [Prompt] [输入字段]       │  │  │ (Schema → Form)    │  │
│  │  [模型配置] [规则*] [KB*]  │  │  │                    │  │
│  │                            │  │  │ ┌────────────────┐ │  │
│  │ [Prompt Tab]               │  │  │ │ 患者姓名 [___] │ │  │
│  │  CodeMirror 6              │  │  │ │ 年龄     [___] │ │  │
│  │  {{变量}} 高亮 + 补全      │  │  │ │ [测试运行]     │ │  │
│  │  可用变量标签快速插入      │  │  │ └────────────────┘ │  │
│  │                            │  │  │                    │  │
│  │ [输入字段 Tab]             │  │  │ ─── 测试输出 ───   │  │
│  │  Schema Editor             │  │  │ (流式 LLM 响应)    │  │
│  │  增删字段/类型/必填/分组   │  │  │                    │  │
│  │                            │  │  │                    │  │
│  │ [模型配置 Tab]             │  │  │                    │  │
│  │  模型选择 / Temperature    │  │  │                    │  │
│  │  MaxTokens                 │  │  │                    │  │
│  │                            │  │  │                    │  │
│  │ [规则 Tab]* medical only   │  │  │                    │  │
│  │  结构化规则表格            │  │  │                    │  │
│  │                            │  │  │                    │  │
│  │ [KB 绑定 Tab]*             │  │  │                    │  │
│  │  知识库文档绑定管理        │  │  │                    │  │
│  └────────────────────────────┘  │  └────────────────────┘  │
└──────────────────────────────────────────────────────────────┘
  * 规则 Tab 和 KB Tab 仅 medical_strict profile 显示
```

### 新增依赖

```bash
npm install @codemirror/state @codemirror/view @codemirror/language @codemirror/autocomplete @codemirror/commands @codemirror/search
npx shadcn@latest add tabs card input label select switch dialog
```

### 文件结构

```
frontend/src/
├── components/skill-editor/
│   ├── types.ts                      # 编辑器类型定义
│   ├── useSkillEditorState.ts        # useReducer 状态管理 hook
│   │
│   ├── SkillEditorPage.tsx           # 主编辑器容器（左右分栏 + Tabs）
│   ├── EditorHeader.tsx              # 顶部栏：名称/分类/版本/操作按钮
│   │
│   ├── PromptEditor.tsx              # CodeMirror 6 + {{变量}} 高亮 + 自动补全
│   ├── SchemaEditor.tsx              # 输入字段定义（增删改 + 类型选择）
│   ├── SchemaFieldRow.tsx            # 单个字段配置（Collapsible Card）
│   ├── ModelConfigPanel.tsx          # 模型选择 + temperature + max_tokens
│   ├── FormPreview.tsx               # Schema → 实时表单渲染
│   ├── TestRunner.tsx                # 流式测试运行 + 结果展示
│   │
│   ├── RuleEditor.tsx                # 结构化规则表格（medical_strict 专用）
│   ├── RuleRow.tsx                   # 单条规则可展开编辑
│   ├── RiskMappingEditor.tsx         # 风险映射（medical 专用）
│   ├── CompileValidatePanel.tsx      # 编译/校验/DSL预览（medical 专用）
│   ├── SandboxPanel.tsx             # 沙箱测试入口 + 状态展示（medical 专用）
│   ├── KbBindingPanel.tsx            # KB 绑定管理
│   └── PublishPanel.tsx              # 发布/回滚（medical 含 sandbox 状态门禁）
│
└── app/(admin)/skills/[skillId]/edit/
    └── page.tsx                      # 重写为 SkillEditorPage 入口

backend/app/api/v1/
└── skill_test.py                     # 新增：流式 Prompt 测试端点
```

### 核心类型定义 — `types.ts`

```typescript
// 输入字段 Schema
export type FieldSchema = {
  key: string;
  label: string;
  type: 'text' | 'number' | 'textarea' | 'select' | 'date' | 'switch';
  required?: boolean;
  placeholder?: string;
  description?: string;
  defaultValue?: unknown;
  options?: { label: string; value: string }[];  // select 类型
  span?: 1 | 2;          // 1=半宽 2=全宽
  group?: string;         // 分组名
};

// 模型配置
export type ModelConfig = {
  model: string;          // 模型 ID
  temperature: number;    // 0-2
  max_tokens: number;     // 256-16384
};

// 规则模板（medical_strict 专用）
export type RuleTemplate = {
  id: string;
  check: string;          // 检查点
  condition: string;      // 条件
  action: string;         // 动作
  rule_type: 'decision' | 'info_check';
  section_title: string;
  emits_finding: boolean;
  source_anchor?: Record<string, unknown>;
};

// 编辑器状态
export type EditorDraft = {
  prompt_template: string;          // Prompt 模板内容
  input_schema: FieldSchema[];      // 输入字段定义
  model_config: ModelConfig;        // 模型配置
  // medical 扩展
  clinical_intent?: string;
  contraindication_notes?: string;
  rule_templates?: RuleTemplate[];
  risk_mapping_rules?: Record<string, unknown>[];
};
```

### 数据映射（编辑器状态 ↔ 后端 API）

**重要约束**：
1. 后端 `create_skill_version()` 的 `input_schema` 参数类型是 **dict**（不是 array）。`publish_version()` 读取 `input_schema.get("source")` 判断来源。
2. **General runtime 不读 `logic_notes` / `output_schema_json`**，只读 `skill_md_path` → `clinical_intent`。编辑器改 Prompt/模型参数必须通过 runtime 适配才能生效。

| 编辑器字段 | 后端 SkillVersion 字段 | 映射方式 |
|---|---|---|
| `prompt_template` | `logic_notes` | 存入 logic_notes（runtime 最高优先级，编辑器回读源） |
| `input_schema` | `input_schema_json` | **包裹为 dict**: `{ "source": "prompt_editor", "fields": FieldSchema[] }` |
| `model_config` | `output_schema_json` | **包裹为 dict**: `{ "source": "prompt_editor", "model_config": ModelConfig }` |
| `clinical_intent` | `clinical_intent` | **general_flexible**: 用户可选填临床意图描述（独立于 prompt_template，不互相覆盖）；**medical_strict**: 必填，由用户独立填写 |
| `contraindication_notes` | `contraindication_notes` | medical 专用，直接映射 |
| `rule_templates` | `rule_templates_json` | medical 专用，RuleTemplate[] 直接映射 |
| `risk_mapping_rules` | `risk_mapping_rules_json` | medical 专用，直接映射 |

**读取时**：检测 `input_schema.source === "prompt_editor"` → 取 `.fields` 为 `FieldSchema[]`；`logic_notes` → `prompt_template`（优先于 clinical_intent，因为 clinical_intent 可能是变量替换后的结果）
**保存时**：`EditorDraft` → 按上表包裹后调用 `createSkillVersion()`

#### Runtime 适配（必须修改后端）

**修改文件 1**：`backend/app/services/general_task_service.py`

1. **`_build_system_prompt(version)` (line 397)**：增加 `logic_notes` 为最高优先级
   ```
   优先级变更：logic_notes(非空) → skill_md_path(文件) → clinical_intent → fallback
   ```
   原因：编辑器的 prompt_template 存入 logic_notes，必须让 runtime 优先读取。

2. **`_call_llm_raw()` (line 444)**：支持 per-skill 模型配置
   ```python
   # 从 version 的 output_schema_json 读取 model_config（如果存在且 source=prompt_editor）
   model_config = _extract_model_config(version)  # 新增 helper
   payload["model"] = model_config.get("model") or settings.llm_model_name
   payload["temperature"] = model_config.get("temperature", settings.llm_temperature)
   payload["max_tokens"] = model_config.get("max_tokens", settings.llm_max_tokens)
   ```
   新增 `_extract_model_config(version)` helper：解析 `output_schema_json`，如果 `source === "prompt_editor"` 则返回 `model_config` dict，否则返回 `{}`（全部 fallback 到全局配置）。

**修改文件 2**：`backend/app/services/skill_service.py`

3. **`publish_version()` (line 1016)**：增加 execution_profile 分支，general_flexible 跳过 sandbox 检查
   ```python
   # 获取 skill 的 execution_profile
   skill = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,))

   if skill["execution_profile"] == "general_flexible":
       # General flexible: 跳过 sandbox 检查，直接发布
       pass
   else:
       # Medical strict: 必须 sandbox 通过
       sandbox = fetch_one(conn, "SELECT passed FROM sandbox_runs WHERE skill_version_id = %s ORDER BY created_at DESC LIMIT 1", (version_id,))
       if not sandbox:
           # ... 已有的 auto-sandbox for markdown imports 逻辑
       if not sandbox or int(sandbox["passed"]) != 1:
           raise ValueError("latest sandbox run must pass before publish")
   ```
   原因：当前 `publish_version()` 不检查 execution_profile，general_flexible 版本无法通过标准发布流程。导入路径通过 `_create_general_skill()` 绕过了 publish，但编辑器保存新版本后必须走 publish 才能生效。

### 核心组件设计

#### 1. PromptEditor（CodeMirror 6 + 变量系统）

- 自定义 Language Support：`{{variable}}` 语法高亮（HighlightStyle + 自定义 tag）
- `{{` 触发变量名自动补全（`@codemirror/autocomplete` CompletionSource，从 input_schema 动态读取）
- 变量标签栏（Badge 列表），点击快速插入（通过 EditorView.dispatch 插入文本）
- 主题：浅色自定义 theme（`EditorView.theme`），自动换行（`EditorView.lineWrapping`）
- SSR 处理：`next/dynamic({ ssr: false })`（CodeMirror 依赖 DOM）
- 优势：包体积远小于 Monaco（~50KB vs ~2MB），无需 web worker

#### 2. SchemaEditor（输入字段编辑器）

- 字段列表：Collapsible Card 展开/折叠
- 每个字段：key, label, type(下拉), required(开关), placeholder, description, group, span
- select 类型时显示 options 编辑器（增删选项）
- 底部 "添加字段" 按钮
- 空状态提示："添加字段后用 {{field_key}} 在 Prompt 中引用"
- 未来扩展：拖拽排序（dnd-kit）

#### 3. FormPreview + TestRunner（右侧面板）

**FormPreview**：
- 根据 `input_schema` 实时渲染表单（text→Input, textarea→Textarea, select→Select, 等）
- 分组渲染（group 字段）
- span=2 占整行

**TestRunner**：
- "测试运行" 按钮
- 收集表单值 → 将 `prompt_template`（原始模板）+ `inputs`（键值对）发送到后端
- **变量替换由后端统一执行**（`POST /skills/test-prompt` 接收模板 + inputs，服务端 `{{var}}` 替换后调用 LLM）
- 前端不做模板替换，避免双重替换/转义不一致
- 流式展示 LLM 输出（逐字输出）
- 支持停止生成（AbortController）

#### 4. RuleEditor（medical_strict 专用）

替代 raw JSON textarea 的结构化规则编辑：
- 表格视图：rule_type | 检查点(截断) | 条件(截断) | 操作按钮
- 点击行展开编辑面板（所有字段）
- 增删规则
- "JSON 视图" 切换按钮（CodeMirror 6 + JSON language support 显示 raw JSON 兜底）
- 数据转换：`rule_templates_json` string ↔ `RuleTemplate[]`

#### 5. EditorHeader（顶部操作栏）

- Skill 名称（可编辑 Input）
- 分类 Badge
- execution_profile Badge（通用/医学）
- 版本选择器（Dropdown，切换版本 → 填充编辑器）
- 操作按钮组：保存草稿 / 编译校验(medical) / 沙箱测试(medical) / 发布 / 导出 SKILL.md

#### 6. SandboxPanel（medical_strict 专用 — 发布前置条件）

**背景**：`publish_version()` 要求 `sandbox_runs.passed=1`（`skill_service.py:1080`）。当前 sandbox UI 在独立的 `/sandbox` 页面。编辑器必须集成此步骤，否则 medical 新版本无法发布。

**方案**：在 PublishPanel 中嵌入 sandbox 测试入口
- 发布按钮旁显示 sandbox 状态 Badge（未测试/通过/失败）
- "沙箱测试" 按钮 → 弹出 Dialog：选择测试文件 + run_mode(quick/full) → 调用 `POST /sandbox/runs`
- 测试完成后刷新状态，通过则解锁发布按钮
- 复用已有 API：`POST /sandbox/runs`（`backend/app/api/v1/sandbox.py`）
- 复用已有服务：`run_sandbox()`（`backend/app/services/sandbox_service.py`）
- **无需新增后端端点**，仅前端集成

### 后端新增 — 流式 Prompt 测试端点

**新文件**：`backend/app/api/v1/skill_test.py`

```python
POST /api/v1/skill-editor/test-prompt
Headers: Authorization: Bearer <token> (prod) 或 X-User-Id (AUTH_DEBUG_MODE=true)
  # 鉴权由 get_user_id() 统一处理：prod 需 Bearer token，本地开发 debug 模式信任 X-User-Id
Request: {
  "prompt_template": str,        # 带 {{变量}} 的模板
  "inputs": dict,                # 变量值
  "model_config": {              # 可选
    "model": str,
    "temperature": float,
    "max_tokens": int
  }
}
Response: StreamingResponse (Data Stream format)
```

**安全约束**：
- **鉴权**：`user_id: str = Depends(get_user_id)`，复用现有身份依赖（`backend/app/api/deps.py`）
- **输入长度限制**：`prompt_template` ≤ 8000 字符，`inputs` 各值 ≤ 2000 字符，总替换后 ≤ 12000 字符
- **模型白名单**：`model_config.model` 必须在 `chat_available_models` 中，否则 422
- **Token 上限**：`max_tokens` 硬上限 4096（即使前端传更大值也截断）
- **频率限制**：同一 user_id 同时仅允许 1 个活跃 test-prompt 流（内存 dict 跟踪，请求完成后释放）
- **变量替换由后端统一执行**：`re.sub(r'\{\{(\w+)\}\}', lambda m: inputs.get(m.group(1), ''), template)`

**实现**：
1. 校验输入（长度、模型白名单、频率）
2. 服务端 `{{variables}}` 替换 → 得到完整 prompt
3. 调用 `stream_chat_completion()` 并正确处理事件流：
   ```python
   async def generate():
       async for event in stream_chat_completion(
           messages=[{"role": "user", "content": resolved_prompt}],
           model=model, temperature=temperature, max_tokens=max_tokens,
           tools=None,  # test-prompt 不需要 tools
       ):
           if event.type == "text":
               yield format_text_delta(event.data)
           # tool_call 事件在 test-prompt 场景不会出现（tools=None）
       yield format_finish(finish_reason="stop")
   ```
   **注意**：`stream_chat_completion()` 返回 `AsyncGenerator[StreamEvent, None]`，每个 `StreamEvent` 有 `.type`（"text"|"tool_call_start"|...）和 `.data`。必须按 `event.type` 分发处理，不能直接将 event 传给 `format_text_delta()`。
4. 返回 `StreamingResponse(generate(), headers=data_stream_headers())`
   - **必须使用 `data_stream_headers()`** 返回响应头，包含：
     - `Content-Type: text/plain; charset=utf-8`
     - `Cache-Control: no-cache, no-transform`
     - `Connection: keep-alive`
     - `x-vercel-ai-data-stream: v1`（前端 AI SDK 解析协议标识）
5. 不持久化，纯内存执行

**复用**：
- `backend/app/llm/chat_stream.py` — `stream_chat_completion()` → `AsyncGenerator[StreamEvent]`
- `backend/app/llm/data_stream_format.py` — `format_text_delta()`, `format_finish()`, **`data_stream_headers()`**
- `backend/app/core/config.py` — `chat_available_models` 验证模型名
- `backend/app/api/deps.py` — `get_user_id()` 鉴权

### API 清单（含新增端点）

| 操作 | API | 变动 |
|---|---|---|
| 加载 skill | `GET /skills/{id}` | 无 |
| **更新 skill 元数据** | `PATCH /skill-editor/{id}` | **新增**：skill_name, skill_category 等可编辑字段（独立前缀避免与 `/{skill_id}` 冲突） |
| 版本列表 | `GET /skills/{id}/versions` | 无 |
| 保存草稿 | `POST /skills/{id}/versions` | 无（input_schema/output_schema 为 dict，见数据映射） |
| 编译 | `POST /skills/{id}/compile` | 无 |
| 校验 | `POST /skills/{id}/validate` | 无 |
| 发布 | `POST /skills/{id}/publish` | **修改**：general_flexible 跳过 sandbox 检查 |
| 回滚 | `POST /skills/{id}/rollback` | 无 |
| 导出 | `GET /skills/{id}/export` | 无 |
| KB 绑定 | `/skills/{id}/kb-bindings/*` | 无 |
| 沙箱测试 | `POST /sandbox/runs` | 无（已有，SandboxPanel 复用） |
| **可用模型列表** | `GET /skill-editor/models` | **新增**：独立前缀 `/skill-editor/*` 避免被 `/{skill_id}` 抢匹配 |
| **Prompt 测试** | `POST /skill-editor/test-prompt` | **新增**：流式 LLM 调用（带鉴权 + 安全约束） |

---

## 实施步骤

### Step 1: 安装依赖 + shadcn 组件
- `npm install @codemirror/state @codemirror/view @codemirror/language @codemirror/autocomplete @codemirror/commands @codemirror/search`
- `npx shadcn@latest add tabs card input label select switch dialog`

### Step 2: types.ts + useSkillEditorState.ts
- 类型定义
- useReducer hook：从现有 page.tsx 提取状态逻辑，增加 EditorDraft 管理
- 数据转换函数：`versionToEditorDraft()` / `editorDraftToPayload()`

### Step 3: EditorHeader + PublishPanel + KbBindingPanel
- 从现有 page.tsx 提取为独立组件
- EditorHeader 新增可编辑名称、profile badge

### Step 4: PromptEditor（CodeMirror 6）
- `next/dynamic({ ssr: false })` 包装
- 自定义 Language Support: `{{variable}}` 语法高亮
- `@codemirror/autocomplete` CompletionSource: `{{` 触发变量补全
- 变量标签栏（从 input_schema 读取，点击插入）

### Step 5: SchemaEditor + SchemaFieldRow
- 字段列表 CRUD
- 类型选择、必填开关、分组、宽度
- select 类型的 options 编辑

### Step 6: ModelConfigPanel
- 模型下拉（从 `GET /skills/models` 加载）
- Temperature slider + 数字输入
- Max tokens 输入

### Step 7: FormPreview
- `FieldSchema[]` → 实时表单渲染
- 按 group 分组显示
- 响应 schema 变化实时更新

### Step 8: 后端变更
- **`backend/app/services/general_task_service.py`**：
  - `_build_system_prompt()`: 增加 `logic_notes` 为最高优先级（logic_notes → skill_md_path → clinical_intent → fallback）
  - `_call_llm_raw()`: 新增 `_extract_model_config(version)` helper，支持从 `output_schema_json` 读取 per-skill 模型配置
- **`backend/app/services/skill_service.py`**：
  - `publish_version()`: 增加 `execution_profile` 分支，general_flexible 跳过 sandbox 检查直接发布
- **`backend/app/api/v1/skill_test.py`**（新文件）：
  - `POST /skills/test-prompt` — 带鉴权 + 输入校验 + 频率限制 + 服务端变量替换 + 正确处理 StreamEvent 事件流 + `data_stream_headers()` 响应头
  - `GET /skills/models` — 独立模型列表
  - `PATCH /skills/{id}` — skill 元数据更新
- 注册到路由 + 编写单元测试

### Step 9: TestRunner（前端）
- 收集 FormPreview 的表单值（raw inputs dict）
- 发送 `{ prompt_template, inputs, model_config }` 到后端（**前端不做变量替换**）
- 后端统一替换后流式返回
- 逐字展示 LLM 输出 + AbortController 停止按钮

### Step 10: RuleEditor + RiskMappingEditor + SandboxPanel（medical 扩展）
- 结构化规则表格（替代 JSON textarea）
- 双模：表格视图 ↔ JSON 视图
- CompileValidatePanel（编译/校验/DSL 预览）
- **SandboxPanel**：sandbox 状态 Badge + 测试入口 Dialog + 调用 `POST /sandbox/runs` + 通过后解锁发布

### Step 11: SkillEditorPage 组装
- 左右分栏
- 左侧 Tabs（按 profile 显示/隐藏 tabs）
- 右侧 FormPreview + TestRunner
- 保存/版本切换/脏状态检测

### Step 12: 重写 page.tsx
- 轻量入口，加载 skill 后渲染 SkillEditorPage

---

## 关键风险与缓解

| 风险 | 缓解 |
|---|---|
| **P1-fix** general runtime 不读 logic_notes/output_schema_json | 修改 `_build_system_prompt()` 增加 logic_notes 优先级 + `_call_llm_raw()` 支持 per-skill model_config |
| **P1-fix** medical 发布卡在 sandbox 前置检查 | SandboxPanel 集成到编辑器 PublishPanel，调用已有 `POST /sandbox/runs` |
| **P1-fix** general_flexible 编辑器保存后无法发布 | `publish_version()` 增加 execution_profile 分支，general_flexible 跳过 sandbox 直接发布 |
| **P2-fix** 变量替换前后端双重执行 | 变量替换**仅由后端执行**，前端发送原始模板 + inputs dict |
| **P2-fix** test-prompt 开放 LLM 中转风险 | 鉴权 + 模型白名单 + 输入长度限制 + token 上限 4096 + 单用户并发=1 |
| **P2-fix** Data Stream 响应头缺失 | 显式使用 `data_stream_headers()` 返回 `x-vercel-ai-data-stream: v1` 等必需头 |
| **P2-fix** stream_chat_completion 返回事件对象非文本 | 按 `event.type == "text"` 分发处理，`event.data` 才是文本 token |
| rule_templates 结构不统一 | RuleEditor 容忍缺失字段，用默认值填充 |
| CodeMirror 6 SSR 问题 | `next/dynamic({ ssr: false })` 包装 |
| "保存=新版本" 语义 | 保存按钮旁明确提示"将创建新版本" |
| Antd + Tailwind 混用 | 已有先例，新组件用 Tailwind，已有功能保留 Antd |
| model_config 复用 output_schema_json | 读取时检测 `source === "prompt_editor"` 格式，兼容旧数据 |

---

## Phase 3：工作流模式（后续规划）

### 概要设计

```
┌──── 工作流模式 ─────────────────────────────────────────────┐
│  React Flow 画布（全宽）                                     │
│  ┌─────────────────────────────────────────────────────────┐ │
│  │                                                         │ │
│  │   [输入] ──→ [RAG检索] ──→ [条件判断] ──→ [LLM调用]    │ │
│  │                              ↓                          │ │
│  │                         [规则引擎] ──→ [输出]           │ │
│  │                                                         │ │
│  └─────────────────────────────────────────────────────────┘ │
│  右侧抽屉：选中节点的配置面板                                 │
└──────────────────────────────────────────────────────────────┘
```

### 依赖
- `@xyflow/react` (React Flow)
- 可能需要 Zustand（React Flow 状态复杂度高于 Prompt 模式）

### 节点类型
- InputNode：定义输入字段
- LLMNode：Prompt + 模型配置（复用 Prompt 模式的 CodeMirror 6 编辑器）
- RAGNode：知识库检索配置
- ConditionNode：条件分支
- CodeNode：Python/JS 代码执行
- OutputNode：输出格式定义

### 后端需求
- **新增**：`POST /skills/{id}/workflow` — 保存 workflow JSON
- **新增**：workflow JSON → LangGraph 动态编译器
- **新增**：workflow 执行引擎（区别于现有 medical pipeline）

### 前端结构
```
components/skill-editor/workflow/
├── WorkflowCanvas.tsx        # React Flow 画布主组件
├── nodes/                    # 自定义节点
│   ├── InputNode.tsx
│   ├── LLMNode.tsx
│   ├── RAGNode.tsx
│   ├── ConditionNode.tsx
│   ├── CodeNode.tsx
│   └── OutputNode.tsx
├── NodeConfigPanel.tsx       # 节点配置侧边栏
└── NodeToolbar.tsx           # 添加节点工具栏
```

### 模式切换
- 编辑器顶部栏增加 `[Prompt] [工作流]` 模式切换
- Prompt → 工作流：将 prompt 自动包装为单个 LLM 节点 + 输入/输出节点
- 工作流 → Prompt：警告会丢失节点，需确认

---

## 验证计划

### Phase 1+2 验证
1. `cd frontend && npm run build` — 编译通过
2. `cd backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s tests -p 'test_*.py' -v` — 测试通过（含 runtime 适配测试）
3. 打开 general_flexible skill → CodeMirror 加载内容、{{变量}} 高亮、补全工作
4. Schema Editor 增删字段 → FormPreview 实时更新
5. 填写表单 → 测试运行 → 流式输出正确（验证后端变量替换，前端不做替换）
6. 保存 → 创建新版本 → 版本切换正确
7. **General 端到端闭环**：编辑器改 Prompt/模型 → 保存（新版本）→ 发布（无需 sandbox）→ 通过 `/general-tasks` 执行 → 确认使用了新 Prompt 和模型参数
8. **General 发布验证**：general_flexible 版本调用 `POST /skills/{id}/publish` 应直接成功（不要求 sandbox）
9. 打开 medical_strict skill → 额外显示规则/KB tabs → 编译 → 校验 → **沙箱测试** → 发布流程正常
10. medical 发布前未通过 sandbox → 发布按钮应被禁用
11. 新建 skill → 进入编辑器 → 完整创建流程
12. test-prompt 安全性：超长输入被拒绝、非白名单模型被拒绝、并发请求被限制

### Phase 3 验证（后续）
1. React Flow 画布渲染 + 节点拖拽
2. 节点连线 + 配置面板
3. 保存 workflow JSON
4. 工作流执行测试
