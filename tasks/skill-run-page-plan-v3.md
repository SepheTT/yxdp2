# Skill 运行页面 Plan v3

> 目标：在 `/my-skills` 为每个可运行的 Skill 提供「运行」入口，跳转到独立运行页 `/skills/[skillId]/run`，动态生成输入表单，流式展示运行结果。
>
> v3 整合了 v1 的快速交付目标和 v2 的后端驱动架构，并修正了 v2 中过于保守的权限限制。

---

## 一、设计原则

1. **后端驱动**：运行页不接触 prompt/model_config/agent_policy 等内部字段，只传 `inputs`，后端负责版本解析、权限校验、执行。（采纳 v2）
2. **开放运行权限**：所有 published + general_flexible 的 Skill 都可直接运行，不强制先安装。内部工具不需要人为制造摩擦。（修正 v2）
3. **medical_strict V1 不做**：语义不同，不硬塞同一个页面。运行页展示说明态 + 跳转。（采纳 v2）
4. **复用优先**：流式执行核心逻辑从 `skill_test.py` 抽成 shared helper，`run-stream` 和 `test-prompt` 共享。前端流式消费逻辑抽成 shared hook。（折中 v1/v2）
5. **紧凑交付**：2 个 Phase，一个 PR 交付完整闭环。

---

## 二、V1 范围

### 做

- 新增 `/skills/[skillId]/run` 运行页
- 支持所有 published `general_flexible` Skill 的正式运行（owner / installed / shared / system）
- 后端新增 `GET /skills/{id}/run-config` + `POST /skills/{id}/run-stream`
- 基于 `input_schema` 的动态表单
- SSE 流式输出 + Markdown 渲染 + artifact 预览
- `/my-skills` 所有 Tab 的 published general_flexible 卡片显示「运行」按钮

### 不做

- medical_strict 直接执行（显示说明态跳转）
- 文件型输入字段（V1 仅支持 FormPreview 现有字段类型）
- 运行历史、URL 预填、内联快捷运行弹层
- `/my-skills` 内联弹层快捷运行

---

## 三、后端设计

### 3.1 抽取共享执行逻辑

从 `skill_test.py` 中抽取流式执行核心到 `backend/app/services/skill_run_service.py`：

```python
# backend/app/services/skill_run_service.py

async def resolve_runnable_version(
    conn, skill_id: str, user_id: str, version_id: str | None = None
) -> tuple[dict, dict | None]:
    """
    解析可运行版本。返回 (skill_row, version_row | None)。

    版本解析规则：
    - 如果传了 version_id：直接使用（仍需权限校验）
    - 如果用户有 install 且 pin_version=True：使用安装版本
    - 其他情况：使用最新 published 版本
    """

async def check_run_permission(
    conn, skill: dict, version: dict | None, user_id: str
) -> tuple[bool, str | None, str | None]:
    """
    返回 (can_run, block_reason, block_message)。

    阻断条件：
    - execution_profile == "medical_strict" → block_reason="medical_strict"
    - 无 published 版本 → block_reason="no_published_version"
    - deep_agent 且 runtime_status != "ready" → block_reason="runtime_not_ready"
    - skill 不存在 → 404
    """

async def stream_skill_execution(
    conn, skill: dict, version: dict, inputs: dict[str, str]
) -> AsyncGenerator[str, None]:
    """
    核心流式执行逻辑。根据 runtime_mode 分发：
    - default: 变量替换 prompt_template + stream LLM
    - deep_agent: resolve bound files + sandbox execution

    输出格式：AI SDK Data Stream（0: text delta, d: finish）

    此函数同时被 run-stream 和 test-prompt 使用。
    """
```

`skill_test.py` 的 `test-prompt` 重构为调用 `stream_skill_execution`，保持行为不变。

### 3.2 `GET /skills/{skill_id}/run-config`

为运行页提供初始化数据，不暴露内部实现字段。

**路由**：`backend/app/api/v1/skill_run.py`

**返回体**：

```json
{
  "skill_id": "xxx",
  "skill_name": "技能名称",
  "skill_code": "skill_code",
  "skill_category": "general",
  "execution_profile": "general_flexible",
  "clinical_intent": "该技能的用途描述",

  "selected_version_id": "xxx",
  "selected_version_label": "v1.2",
  "runtime_mode": "default",
  "runtime_status": "ready",

  "input_schema": {
    "source": "prompt_editor",
    "fields": [
      { "key": "patient_info", "label": "患者信息", "type": "textarea", "required": true }
    ]
  },

  "can_run": true,
  "block_reason": null,
  "block_message": null
}
```

**不返回的字段**（安全要求）：
- `logic_notes`（prompt template）
- `agent_policy_json`
- `compiled_dsl_json`
- `rule_templates_json`、`risk_mapping_rules_json`
- `output_schema_json`（含 model_config）

**权限规则**：

| 场景 | can_run | 说明 |
|------|---------|------|
| published general_flexible（任何可见 skill） | `true` | owner / installed / shared / system 均可运行 |
| medical_strict | `false` | `block_reason="medical_strict"` |
| 无 published 版本 | `false` | `block_reason="no_published_version"` |
| deep_agent + runtime 未就绪 | `false` | `block_reason="runtime_not_ready"` |
| skill 不存在 | 404 | |
| draft / archived | `false` | `block_reason="not_published"` |

**版本解析优先级**：
1. 用户有 install 且 `pin_version=True` → 使用安装版本
2. 其他 → 最新 published 版本

### 3.3 `POST /skills/{skill_id}/run-stream`

正式运行接口，SSE 流式响应。

**请求体**：

```json
{
  "inputs": {
    "patient_info": "患者张某，65岁...",
    "question": "用药是否合理"
  },
  "version_id": null
}
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `inputs` | 是 | 用户填写的表单值，key 对应 input_schema 的 field.key |
| `version_id` | 否 | 指定版本运行。不传时按 run-config 同样的规则自动解析 |

**接口原则**：
- 不接受 `prompt_template`、`model_config`、`agent_policy` — 后端从版本数据自动读取
- `version_id` 可选传入，支持未来的版本回退/对比场景
- 权限校验复用 `check_run_permission`

**执行流程**：

```
请求到达
  → resolve_runnable_version(skill_id, user_id, version_id)
  → check_run_permission(skill, version, user_id)
  → 若 can_run=false → 返回 403 + block_reason
  → stream_skill_execution(skill, version, inputs)
  → StreamingResponse (AI SDK Data Stream 格式)
```

**与现有接口的关系**：

| 接口 | 用途 | 调用者 | 改动 |
|------|------|--------|------|
| `POST /skill-editor/test-prompt` | 编辑器调试 | SkillEditorPage | 重构为调用 `stream_skill_execution`，行为不变 |
| `POST /skills/{id}/run-stream` | 正式运行 | 运行页 | **新增** |
| `POST /sandbox/runs` | medical_strict 试跑 | /sandbox 页 | 不改 |
| `POST /general-tasks` | 异步任务 | /general-tasks 页 | 不改 |

---

## 四、前端设计

### 4.1 新增类型与 API（`api.ts`）

```typescript
// ─── Types ───────────────────────────────────────────
export type SkillRunConfig = {
  skill_id: string;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  execution_profile: string;
  clinical_intent?: string | null;
  selected_version_id?: string | null;
  selected_version_label?: string | null;
  runtime_mode?: "default" | "deep_agent" | null;
  runtime_status?: string | null;
  input_schema?: { source?: string; fields: FieldSchema[] } | null;
  can_run: boolean;
  block_reason?: string | null;
  block_message?: string | null;
};

// ─── API helpers ─────────────────────────────────────
export async function getSkillRunConfig(skillId: string): Promise<SkillRunConfig> {
  return fetchJSON(`/skills/${skillId}/run-config`);
}

// run-stream 返回原始 Response（SSE），不走 fetchJSON
export async function startSkillRunStream(
  skillId: string,
  inputs: Record<string, string>,
  versionId?: string | null,
): Promise<Response> {
  return fetch(`${API_BASE}/skills/${skillId}/run-stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify({ inputs, version_id: versionId ?? undefined }),
  });
}
```

### 4.2 抽取流式消费 hook（`useStreamOutput.ts`）

从 `TestRunner.tsx` 抽取通用的 SSE 消费逻辑：

```
frontend/src/hooks/useStreamOutput.ts
```

职责：
- 管理 `output`、`running`、`error` 状态
- AbortController 控制停止
- AI SDK Data Stream 解析（`0:` text delta, `d:` finish）
- RAF 批量刷新（复用 TestRunner 的 appendText 优化）

```typescript
export function useStreamOutput() {
  // 返回：
  return {
    output,          // string — 累积的输出文本
    running,         // boolean
    error,           // string | null
    startStream,     // (response: Response) => Promise<void>
    stopStream,      // () => void
  };
}
```

`TestRunner` 重构为使用此 hook，行为不变。`SkillRunPanel` 也使用此 hook。

### 4.3 新建 `SkillRunPanel` 组件

```
frontend/src/components/skill-run/SkillRunPanel.tsx
```

职责：
- 接收 `skillId` + `inputs`
- 调用 `startSkillRunStream` 获取 SSE Response
- 通过 `useStreamOutput` 消费流
- 渲染输出区：Markdown + artifact 检测/预览 + 错误提示
- 运行/停止按钮

```typescript
type SkillRunPanelProps = {
  skillId: string;
  versionId?: string | null;
  runtimeMode?: string | null;
  inputs: Record<string, string>;
};
```

与 `TestRunner` 的区别：
- 不接受 `promptTemplate`、`modelConfig`、`agentPolicyText`
- 不显示 editor-only 提示文案
- 调用 `run-stream` 而非 `test-prompt`

### 4.4 运行页 `/skills/[skillId]/run/page.tsx`

#### 页面布局

```
┌─────────────────────────────────────────────────────┐
│ 面包屑: 我的技能 > {skill_name} > 运行               │
├─────────────────────┬───────────────────────────────┤
│ 左栏 (w-[400px])    │ 右栏 (flex-1)                 │
│                     │                               │
│ ┌─────────────────┐ │ ┌───────────────────────────┐ │
│ │ Skill 信息       │ │ │ SkillRunPanel             │ │
│ │ 名称 / 版本 / 模式│ │ │                           │ │
│ │ clinical_intent  │ │ │ 流式输出                   │ │
│ └─────────────────┘ │ │ Markdown 渲染              │ │
│                     │ │ Artifact 预览              │ │
│ ┌─────────────────┐ │ │ 错误/警告                  │ │
│ │ FormPreview      │ │ │                           │ │
│ │ (动态表单)       │ │ │                           │ │
│ └─────────────────┘ │ │                           │ │
│                     │ │                           │ │
│ [▶ 运行]           │ └───────────────────────────┘ │
└─────────────────────┴───────────────────────────────┘

移动端 (< lg)：上下堆叠，表单在上，结果在下
```

#### 状态机

```
页面加载
  │
  ├─ 调用 getSkillRunConfig(skillId)
  │
  ├─ can_run === true → 【可运行态】
  │   ├─ 渲染 Skill 信息卡片
  │   ├─ 渲染 FormPreview（从 input_schema.fields 生成）
  │   ├─ 渲染运行按钮
  │   └─ 渲染 SkillRunPanel（右栏）
  │
  ├─ execution_profile === "medical_strict" → 【说明态】
  │   ├─ 渲染 Skill 信息
  │   ├─ 说明文案："该技能属于循证医学点评，需要上传病历文档"
  │   └─ CTA 按钮：跳转到 /reviews/new 或 /sandbox
  │
  └─ can_run === false → 【不可运行态】
      ├─ 渲染 Skill 信息
      ├─ 根据 block_reason 显示原因：
      │   ├─ no_published_version → "该技能尚未发布"
      │   ├─ runtime_not_ready → "Deep Agent 运行时未就绪"
      │   └─ not_published → "该技能未发布"
      └─ 不显示运行按钮
```

#### input_schema 解析

```typescript
function parseInputFields(runConfig: SkillRunConfig): FieldSchema[] {
  const schema = runConfig.input_schema;
  if (!schema) return [];
  // 兼容 { source, fields } 和直接的 FieldSchema[]
  if (Array.isArray(schema)) return schema;
  if (Array.isArray(schema.fields)) return schema.fields;
  return [];
}
```

当 fields 为空时，不显示表单区域，直接允许运行（prompt 无变量的 skill）。

### 4.5 `/my-skills` 改动

#### SkillCard

在现有按钮行中增加「运行」按钮：

```tsx
// 所有 published + general_flexible 的 skill 显示运行按钮
{skill.status === "published" && skill.execution_profile === "general_flexible" && (
  <Link href={`/skills/${skill.skill_id}/run`}>
    <Button size="sm">
      <Play className="mr-1 h-3.5 w-3.5" /> 运行
    </Button>
  </Link>
)}
```

**适用范围**：所有 Tab —— 我创建的、系统技能、共享技能。
- 「我创建的」Tab：运行按钮与编辑/分享并列
- 「系统/共享」Tab：`SkillCard` 当前 `showActions=false`，需要单独添加运行按钮（不依赖 showActions flag）

#### InstallCard

```tsx
{install.execution_profile === "general_flexible" && (
  <Link href={`/skills/${install.installed_skill_id}/run`}>
    <Button size="sm">
      <Play className="mr-1 h-3.5 w-3.5" /> 运行
    </Button>
  </Link>
)}
```

---

## 五、文件变更清单

### 新增文件

| 文件 | 说明 |
|------|------|
| `backend/app/api/v1/skill_run.py` | `run-config` + `run-stream` 路由 |
| `backend/app/services/skill_run_service.py` | 版本解析 + 权限检查 + 共享执行逻辑 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | 运行页 |
| `frontend/src/components/skill-run/SkillRunPanel.tsx` | 运行结果面板 |
| `frontend/src/hooks/useStreamOutput.ts` | 通用 SSE 流消费 hook |
| `backend/tests/unit/test_skill_run.py` | 后端单测 |

### 修改文件

| 文件 | 改动 |
|------|------|
| `backend/app/api/v1/skill_test.py` | 重构：流式执行逻辑抽到 skill_run_service |
| `backend/app/api/__init__.py` 或路由注册处 | 注册新路由 |
| `frontend/src/lib/api.ts` | 新增 `SkillRunConfig` 类型 + 2 个 API helper |
| `frontend/src/app/my-skills/page.tsx` | SkillCard / InstallCard 增加运行按钮 |
| `frontend/src/components/skill-editor/TestRunner.tsx` | 重构：流式消费逻辑抽到 useStreamOutput |

---

## 六、实施步骤

### Phase 1：完整闭环（单个 PR）

- [ ] **Step 1 — 后端 service 层**
  - 新建 `skill_run_service.py`
  - 实现 `resolve_runnable_version`、`check_run_permission`、`stream_skill_execution`
  - 从 `skill_test.py` 抽取流式执行逻辑到 `stream_skill_execution`
  - `skill_test.py` 的 `test-prompt` 重构为调用共享逻辑（行为不变）

- [ ] **Step 2 — 后端 API 层**
  - 新建 `skill_run.py` 路由
  - 实现 `GET /skills/{skill_id}/run-config`
  - 实现 `POST /skills/{skill_id}/run-stream`
  - 注册路由

- [ ] **Step 3 — 后端测试**
  - owner 运行自己 published skill → can_run=true
  - 非 owner 运行 shared/system skill → can_run=true
  - medical_strict → can_run=false, block_reason=medical_strict
  - 无 published 版本 → can_run=false
  - deep_agent runtime 未就绪 → can_run=false
  - run-stream 权限校验 + 正常执行
  - run-config 不返回 logic_notes 等内部字段

- [ ] **Step 4 — 前端基础设施**
  - `api.ts` 增加类型 + API helper
  - 抽取 `useStreamOutput` hook
  - `TestRunner` 重构为使用 `useStreamOutput`（行为不变）

- [ ] **Step 5 — 前端运行页**
  - 新建 `/skills/[skillId]/run/page.tsx`
  - 三态渲染：可运行 / 说明态 / 不可运行
  - 新建 `SkillRunPanel`（使用 `useStreamOutput`）
  - 集成 `FormPreview`

- [ ] **Step 6 — 入口接入**
  - `my-skills/page.tsx` 的 `SkillCard` 增加运行按钮
  - `InstallCard` 增加运行按钮
  - 系统/共享 Tab 的卡片也显示运行按钮

### Phase 2：验收与修复

- [ ] **Step 7 — Smoke 测试**
  - 我创建的 published general skill → 可运行
  - 已安装 general skill → 可运行
  - system/shared general skill → 可运行
  - deep_agent ready → 可运行，返回 artifacts
  - deep_agent not ready → 不可运行，显示阻断原因
  - medical_strict → 显示说明态
  - 无 published 版本 → 显示不可运行态
  - input_schema 为空 → 无表单，直接可运行
  - 移动端布局正常
  - `test-prompt` 重构后编辑器测试功能不受影响

- [ ] **Step 8 — 修复与打磨**

---

## 七、风险与注意事项

1. **`test-prompt` 重构风险**：抽取共享逻辑时必须保证编辑器的测试功能完全不受影响。重构后跑一遍编辑器的手工测试。

2. **input_schema 为空**：部分 skill 没有定义输入字段。运行页应处理——不显示表单，直接允许运行。

3. **deep_agent 的 bound files**：deep_agent 模式需要 skill 绑定的文件。`run-stream` 需要像 `test-prompt` 一样调用 `resolve_bound_files` + `stage_input_files`。这部分逻辑在 `stream_skill_execution` 中统一处理。

4. **SSE 超时**：deep_agent 执行可能较慢（最长 600s）。前端 fetch 不设 timeout，靠 AbortController 手动停止。后端 StreamingResponse 需要配置适当的 keep-alive。

5. **并发运行**：V1 不限制同一 skill 的并发运行次数。如果后续发现资源压力，再加限制。

---

## 八、验收标准

1. `/my-skills` 所有 published + general_flexible 的 skill 卡片显示「运行」按钮
2. 点击跳转到 `/skills/{id}/run`，正确加载 run-config 并渲染对应状态
3. 可运行态：动态表单正确渲染 → 填写 → 运行 → 流式输出 + Markdown + artifact
4. 说明态（medical_strict）：显示说明文案 + 跳转按钮
5. 不可运行态：显示阻断原因，无运行按钮
6. 运行中可停止
7. 运行页不暴露 prompt/model_config/agent_policy 等内部字段
8. 编辑器 TestRunner 重构后功能不受影响
9. 移动端布局正常

---

## 九、后续演进（V1 不做）

- V2.1：medical_strict 试跑页（独立设计）
- V2.2：运行历史（基于 general_tasks 表）
- V2.3：文件型输入字段
- V2.4：URL 预填 + 分享运行链接
- V2.5：`/my-skills` 内联快捷运行抽屉（无输入字段的 skill）
- V2.6：system/shared 的「安装」CTA 引导
