# Skill 运行页面 Plan

> **目标**：在 `/my-skills` 每个 Skill 卡片上增加「运行」按钮，点击后跳转到独立的运行页 `/skills/[id]/run`，根据 Skill 的 `input_schema` 动态生成输入表单，执行后展示流式结果。

---

## 一、背景与动机

### 现状问题
- `/my-skills` 页面的 Skill 卡片是纯展示，无法直接运行
- 现有执行入口分散在三处，普通用户难以找到：
  - **Skill 编辑器** → `TestRunner` 组件（流式，但只在编辑时可用）
  - **`/sandbox` 管理页** → medical_strict 试跑（管理员专用）
  - **`/general-tasks` 页** → general_flexible 异步执行（需先安装 + 手选 skill，轮询体验差）
- 用户看到 Skill 后没有"一键运行"的直觉操作路径

### 目标体验
用户在 `/my-skills` 看到感兴趣的 Skill → 点击「运行」→ 跳转到该 Skill 的专属运行页 → 根据提示填写输入 → 点击运行 → 实时看到流式输出和 artifact。

---

## 二、涉及的现有代码

### 前端

| 文件 | 作用 | 改动类型 |
|------|------|----------|
| `frontend/src/app/my-skills/page.tsx` | 我的技能页，`SkillCard` 组件 | **修改** — 加运行按钮 |
| `frontend/src/app/skills/[id]/run/page.tsx` | **新建** — Skill 运行页 | **新建** |
| `frontend/src/components/skill-editor/FormPreview.tsx` | 根据 `FieldSchema[]` 渲染动态表单 | **复用** — 直接 import |
| `frontend/src/components/skill-editor/TestRunner.tsx` | SSE 流式执行 + 输出渲染 | **复用** — 直接 import |
| `frontend/src/components/skill-editor/types.ts` | `FieldSchema`、`ModelConfig` 类型 | **复用** |
| `frontend/src/components/chat/MarkdownRenderer.tsx` | Markdown 渲染 | **复用**（TestRunner 内部已用） |
| `frontend/src/components/chat/ArtifactPanel.tsx` | Artifact 预览面板 | **复用**（TestRunner 内部已用） |
| `frontend/src/lib/api.ts` | API 客户端 | **可能修改** — 加 helper 函数 |

### 后端

| 文件 | 作用 | 改动类型 |
|------|------|----------|
| `backend/app/api/v1/skill_test.py` | `POST /skill-editor/test-prompt` SSE 流式 | **可能修改** — 权限检查放宽 |
| `backend/app/api/v1/sandbox.py` | `POST /sandbox/runs` medical_strict 执行 | **复用** — 不改 |
| `backend/app/api/v1/skills.py` | `GET /skills/{id}`, `GET /skills/{id}/versions` | **复用** — 不改 |

---

## 三、详细设计

### 3.1 `/my-skills` 卡片改动

在 `SkillCard` 组件中增加「运行」按钮：

```tsx
// 所有 published 状态的 skill 显示运行按钮（不限于自己创建的）
{skill.status === "published" && (
  <Link href={`/skills/${skill.skill_id}/run`}>
    <Button size="sm">
      <Play className="mr-1 h-3.5 w-3.5" /> 运行
    </Button>
  </Link>
)}
```

**设计决策**：
- 只有 `status === "published"` 的 skill 才显示运行按钮（draft/archived 不可运行）
- 所有 Tab（我创建的、系统、共享）都显示运行按钮
- 按钮位置：与现有"编辑"、"分享"按钮同行

### 3.2 新建运行页 `/skills/[id]/run/page.tsx`

#### 3.2.1 页面结构

```
┌─────────────────────────────────────────────────────┐
│ 面包屑: 我的技能 > {skill_name} > 运行               │
├────────────────────┬────────────────────────────────┤
│ 左栏 (40%)         │ 右栏 (60%)                     │
│                    │                                │
│ ┌────────────────┐ │ ┌──────────────────────────┐   │
│ │ Skill 信息卡片  │ │ │ 输出结果区                │   │
│ │ - 名称          │ │ │                          │   │
│ │ - 版本          │ │ │ 状态: 空闲/运行中/完成     │   │
│ │ - 执行模式      │ │ │                          │   │
│ │ - clinical_intent│ │ │ [流式文本输出]             │   │
│ └────────────────┘ │ │ [Markdown 渲染]            │   │
│                    │ │ [Artifact 预览]            │   │
│ ┌────────────────┐ │ │ [错误/警告]                │   │
│ │ 动态输入表单    │ │ │                          │   │
│ │ (FormPreview)   │ │ │                          │   │
│ │ 根据 input_schema│ │ │                          │   │
│ │ 自动生成        │ │ │                          │   │
│ └────────────────┘ │ │                          │   │
│                    │ │                          │   │
│ ┌────────────────┐ │ │                          │   │
│ │ 文件上传区      │ │ │                          │   │
│ │(medical_strict  │ │ │                          │   │
│ │ 时显示)         │ │ │                          │   │
│ └────────────────┘ │ └──────────────────────────┘   │
│                    │                                │
│ [▶ 运行] [■ 停止] │                                │
└────────────────────┴────────────────────────────────┘
```

移动端 (< lg) 改为上下布局：输入区在上，结果区在下。

#### 3.2.2 数据加载流程

```
页面挂载 (useEffect)
  │
  ├─ 1. getSkillDetail(skillId)
  │     → skill_name, skill_code, execution_profile, status
  │
  ├─ 2. listSkillVersions(skillId)
  │     → 找到 is_published === 1 的版本
  │     → 如果没有 published 版本，显示提示"该技能尚未发布"
  │
  └─ 3. 解析 published 版本字段:
        ├─ input_schema_json → JSON.parse → { fields: FieldSchema[] }
        │   → 传入 FormPreview 渲染动态表单
        │
        ├─ logic_notes → prompt_template
        │   → 作为 TestRunner 的 promptTemplate
        │
        ├─ output_schema_json → JSON.parse → { model_config: {...} }
        │   → 作为 TestRunner 的 modelConfig
        │
        ├─ runtime_mode → "default" | "deep_agent"
        │   → 决定 TestRunner 的 runtimeMode
        │
        └─ agent_policy_json → agentPolicyText
            → 传入 TestRunner (deep_agent 模式)
```

#### 3.2.3 执行路径分支

```
用户点击「运行」
  │
  ├─ execution_profile === "general_flexible"
  │   │
  │   ├─ runtime_mode === "default"
  │   │   → 复用 TestRunner 组件
  │   │   → POST /skill-editor/test-prompt (SSE)
  │   │   → 实时流式输出 + Markdown 渲染 + Artifact 检测
  │   │
  │   └─ runtime_mode === "deep_agent"
  │       → 复用 TestRunner 组件 (runtimeMode="deep_agent")
  │       → POST /skill-editor/test-prompt (SSE, 后端走沙箱容器)
  │       → 输出含执行轨迹 + artifacts
  │
  └─ execution_profile === "medical_strict"
      → 需要上传 PDF/文档（复用 sandbox 页面的上传逻辑）
      → POST /sandbox/runs { skill_version_id, test_file_id, run_mode }
      → 显示 findings / hard_blockers / warnings / matched_rules
```

#### 3.2.4 组件复用策略

| 组件 | 用于 | 改动 |
|------|------|------|
| `FormPreview` | 左栏动态表单 | 无需改动，直接 `import` |
| `TestRunner` | 右栏流式输出（general_flexible） | 无需改动，已支持 `inlineArtifacts` prop |
| 文件上传 | 左栏（medical_strict） | 从 `/sandbox/page.tsx` 提取上传逻辑，或简单内联实现 |
| `MarkdownRenderer` | 结果渲染 | TestRunner 内部已集成 |
| `ArtifactPanel` | Artifact 预览 | TestRunner 内部已集成 |

**关键点**：`TestRunner` 组件接受的 props 正好匹配我们需要传的数据：

```tsx
<TestRunner
  promptTemplate={promptTemplate}      // 从 logic_notes 解析
  inputs={formValues}                   // FormPreview 收集的用户输入
  modelConfig={modelConfig}             // 从 output_schema_json 解析
  skillId={skillId}                     // URL 参数
  skillVersionId={publishedVersionId}   // 查到的 published 版本 ID
  runtimeMode={runtimeMode}             // 从版本数据读取
  agentPolicyText={agentPolicyJson}     // deep_agent 模式
  inlineArtifacts                       // 启用内联 artifact 预览
/>
```

### 3.3 Medical Strict 的结果展示

medical_strict 走 `/sandbox/runs` API，返回结构与 general_flexible 不同，需要专门的结果卡片：

```tsx
// 复用 /sandbox/page.tsx 中的结果展示逻辑
<div>
  {result.hard_blockers > 0 && <Badge variant="danger">硬性阻断 {result.hard_blockers}</Badge>}
  {result.warnings > 0 && <Badge variant="warning">警告 {result.warnings}</Badge>}

  {/* matched_rules 表格 */}
  <Table>
    <TableHeader>...</TableHeader>
    <TableBody>
      {result.matched_rules.map(rule => (...))}
    </TableBody>
  </Table>

  {/* findings 列表 (full 模式) */}
  {result.generated_findings?.map(finding => (...))}
</div>
```

### 3.4 API 层面考虑

#### 权限检查
`POST /skill-editor/test-prompt` 当前的权限模型需确认：
- 编辑器场景下，用户只能测试自己的 skill
- 运行页场景下，用户需要能运行 shared/system 的 skill

**待确认**：检查 `skill_test.py` 是否有 `owner_user_id` 校验。如果有，需要放宽为 "published + (owner/shared/system)" 可运行。

#### 新增 API 函数（`api.ts`）

```typescript
// 获取 skill 的 published 版本详情（含 input_schema、prompt 等）
export async function getPublishedSkillVersion(skillId: string): Promise<SkillVersion | null> {
  const versions = await listSkillVersions(skillId);
  return versions.find(v => v.is_published) ?? null;
}
```

或者后端新增一个便捷端点 `GET /skills/{id}/published-version`（可选优化）。

---

## 四、实施步骤

### Phase 1: 核心运行页（general_flexible）
- [ ] **Step 1**: 新建 `frontend/src/app/skills/[id]/run/page.tsx`
  - 页面骨架：面包屑 + 左右分栏布局
  - 数据加载：`getSkillDetail` + `listSkillVersions` → 解析 published 版本
  - 左栏：Skill 信息摘要 + `FormPreview` 动态表单
  - 右栏：`TestRunner` 流式输出
  - 处理边界情况：skill 不存在、无 published 版本、加载失败

- [ ] **Step 2**: 修改 `frontend/src/app/my-skills/page.tsx`
  - `SkillCard` 增加「运行」按钮（published 状态才显示）
  - 非 `showActions` 场景（系统/共享 Tab）也显示运行按钮

- [ ] **Step 3**: 后端权限确认
  - 检查 `skill_test.py` 的 test-prompt 接口是否限制了 owner
  - 如需放宽，增加 published + visible scope 的检查逻辑

### Phase 2: Medical Strict 支持
- [ ] **Step 4**: 运行页增加 medical_strict 分支
  - 左栏增加文件上传组件（PDF/Word/TXT）
  - 调用 `createSandboxRun` API
  - 右栏展示 sandbox 结果（findings / blockers / warnings / matched_rules）

### Phase 3: 体验优化（可选）
- [ ] **Step 5**: 运行历史
  - 显示该 skill 最近的运行记录（general_tasks / sandbox_runs 表已有数据）
- [ ] **Step 6**: 输入预填
  - URL query param 支持预填输入值，方便分享运行链接
- [ ] **Step 7**: 快捷运行抽屉
  - 对于无输入字段或单个简单文本输入的 skill，可在 `/my-skills` 页直接弹出 Sheet 运行，无需跳转

---

## 五、风险与注意事项

1. **权限边界**：运行别人的 shared/system skill 时，`test-prompt` 接口需要能读取该 skill 的 prompt_template 和 model_config。当前编辑器场景可能假设了 owner 身份，需验证。

2. **input_schema 为空的 skill**：部分 skill 可能没有定义 `input_schema`（prompt 中无 `{{variable}}`）。运行页应处理这种情况 — 不显示表单，直接允许运行。

3. **deep_agent 模式的依赖**：deep_agent 需要 Docker 沙箱环境就绪（`runtime_status === "ready"`）。运行页应检查此状态，未就绪时禁用运行按钮并提示。

4. **medical_strict 的文件上传**：需要先上传文件获取 `test_file_id`，再传给 sandbox API。可复用 sandbox 页面已有的上传逻辑。

5. **TestRunner 组件耦合度**：`TestRunner` 目前设计为编辑器内组件，props 接口已足够通用。但它内部引用了编辑器特有的类型（`ModelConfig`）。如果类型不兼容，可能需要微调 import 路径。

---

## 六、验收标准

1. `/my-skills` 页面所有 published skill 卡片显示「运行」按钮
2. 点击后跳转到 `/skills/{id}/run`，页面正确加载 skill 信息和动态表单
3. `general_flexible` + `default` 模式：填写表单 → 运行 → 流式输出正确显示
4. `general_flexible` + `deep_agent` 模式：运行 → 沙箱执行 → 结果 + artifacts 正确显示
5. `medical_strict` 模式：上传文件 → 运行 → findings/blockers/warnings 正确显示
6. 无 published 版本时显示友好提示
7. 运行中可以点击「停止」终止流式请求
8. 移动端布局正常（上下排列）
