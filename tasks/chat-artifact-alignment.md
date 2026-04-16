# Chat Artifact 体验对齐 Skill Run 页面

## Context

用户在 Chat 中通过 `run_skill` 执行技能后，artifact 下载按钮和“在面板中打开”按钮都藏在折叠面板内部；Skill Run 页面已经把这些动作提到了折叠面板外，默认可见。当前体验差异主要体现在：

- Chat 必须先展开卡片，才能看到下载和打开动作
- Skill Run 的“在面板中打开”仍然走页面内 raw `fetch()`，没有复用 `ArtifactPanel` 已有的 lazy-load、错误态和 retry
- Chat 与 Skill Run 对“哪些结果可以在面板中打开”的约定没有冻结，后续容易继续漂移

## 目标与范围

### 目标

对齐 Chat 与 Skill Run 中 `run_skill` 结果卡片的 artifact 相关体验，保证：

- 下载按钮在卡片折叠状态下始终可见
- “在面板中打开”按钮在两处页面遵循同一套展示规则
- `stored_html` artifact 统一走 `ArtifactPanel` 的 `storedArtifact` lazy-load 模式
- 卡片展开后不重复渲染相同动作

### 本次范围

- 仅调整 `run_skill` 工具结果卡片
- 仅调整 artifact 动作区和 panel 打开行为
- 复用现有 `ArtifactPanel` 能力，不改后端返回结构

### 明确不在本次范围

- 不调整非 `run_skill` 工具卡片
- 不修改 `backend/app/services/chat_inline_artifact_service.py`
- 不在本次统一 Chat 与 Skill Run 的正文渲染策略
  - 如果 `run_skill` 返回的是 `text` 输出且伴随下载型 artifact，本次只保证下载动作外提；Chat 正文仍沿用当前渲染分支

## 现状校验

### Chat

`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

- 已有 `run_skill` 结果解析逻辑
- 已有 `downloadChatArtifact()` 调用
- 已有 `openRunSkillArtifact()` helper，可打开 `stored_html`、HTML、markdown 输出
- 问题在于下载按钮和“在面板中打开”都写在 `<CollapsibleContent>` 内部

### Skill Run

`frontend/src/app/skills/[skillId]/run/page.tsx`

- 下载按钮已经在折叠面板外
- “在面板中打开”当前用 raw `fetch()` 取回完整 HTML，再把字符串传给 panel
- 这个分支没有复用 `ArtifactPanel` 内置的 loading、error、retry

### ArtifactPanel

`frontend/src/components/chat/ArtifactPanel.tsx`

- 已支持 `storedArtifact`
- 已内置 lazy-load、加载态、错误态、retry
- 已支持 HTML 和 markdown 面板展示

## 交互契约

本次把“在面板中打开”的规则明确固定为以下行为，两处页面必须一致：

- 展示按钮：
  - `inline_artifact.kind === "stored_html"` 时展示
  - `output_format === "html"` 时展示
  - `output_format === "markdown"` 时展示
- 不展示按钮：
  - 纯 `text` 输出
  - 只有下载 artifact、没有可在 panel 中展示的正文
  - 结果无法解析为结构化 `run_skill` payload
- 下载按钮：
  - 只要 `run_skill` 结果中存在 `artifacts.length > 0` 且有 `run_id`，就在折叠态显示
  - 下载文件路径统一使用 `artifact.path || artifact.name`
- 动作区布局：
  - 下载按钮和“在面板中打开”合并成同一个 action strip
  - action strip 放在 `CollapsibleTrigger` 下方、`CollapsibleContent` 上方
  - 展开内容区后不得再重复展示同一组动作

## 方案

### 改动 1：抽出共享 helper，冻结两页的打开逻辑

新增共享模块：

- `frontend/src/lib/run-skill-artifacts.ts`

导出以下内容：

- `RunSkillArtifactFile`
- `RunSkillResultPayload`
- `isStoredHtmlArtifact(value)`
- `buildRunSkillPanelData(parsedResult, toolCallId)`

`buildRunSkillPanelData()` 的返回规则固定为：

- `stored_html`：返回 `type: "html"`，`code: ""`，并携带 `storedArtifact`
- `output_format === "html"`：返回 HTML panel data，直接使用 `parsedResult.output`
- `output_format === "markdown"`：返回 markdown panel data，直接使用 `parsedResult.output`
- 其他情况：返回 `null`

这样 Chat 和 Skill Run 都从同一个 helper 决定：

- 是否展示“在面板中打开”
- 点击后传给 `ArtifactPanel` 的 payload 长什么样

本次顺手移除两页里重复的 type guard / panel data 拼装逻辑，避免后续再次漂移。

### 改动 2：Chat ToolInvocationCard 外提统一 action strip

文件：

- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

具体调整：

- 将现有 `RunSkillResultPayload`、`isStoredHtmlArtifact()`、`openRunSkillArtifact()` 从页面内移到共享 helper
- 在 `ToolInvocationCard` 中基于以下条件生成动作区：
  - `inv.toolName === "run_skill"`
  - `inv.state === "result"`
  - `parsedResult` 可解析
  - 存在可下载 artifact 或 `buildRunSkillPanelData()` 返回非空
- 在 `</CollapsibleTrigger>` 和 `<CollapsibleContent>` 之间插入单个 action strip
  - 下载按钮使用 `Button` + `FileText`
  - “在面板中打开”使用 `Button variant="link"`
  - 两类动作共用一行容器，支持 `flex-wrap`
- 从 `<CollapsibleContent>` 内删除重复的下载链接和“在面板中打开”按钮
- 保留现有 summary、warnings、markdown 渲染、HTML 简述文本

布局要求：

- action strip 只渲染一次
- 同时存在下载和打开动作时，只出现一个 `border-t`
- 多个 artifact 时按钮自动换行
- 长文件名不新增截断逻辑，先沿用现有按钮换行行为

### 改动 3：Skill Run 页面改用共享 helper + storedArtifact lazy-load

文件：

- `frontend/src/app/skills/[skillId]/run/page.tsx`

具体调整：

- 使用共享的 `buildRunSkillPanelData()` 决定是否展示“在面板中打开”
- 删除当前 onClick 中的 raw `fetch()` 分支
- 点击时直接把 helper 返回的 panel data 传给 `openArtifact`
- 保留非 `stored_html` 的 fallback：
  - HTML 输出直接用 `parsedResult.output`
  - markdown 输出直接用 `parsedResult.output`
- 如果 helper 返回 `null`，则不显示“在面板中打开”

顺手清理：

- 删除仅为 raw `fetch()` 服务的局部逻辑
- 如果不再需要，移除 `API_BASE`、`userHeaders` 等相关引用

### 改动 4：失败路径直接复用 ArtifactPanel 既有行为

本次不在 Chat / Skill Run 卡片层新增额外 toast 或错误提示，统一复用 `ArtifactPanel` 的现有行为：

- `storedArtifact` 打开后先展示加载态
- 拉取失败时展示错误信息和重试按钮
- 如果存在 `summary`，在纯错误态下继续显示 summary

这条规则同时适用于 Chat 和 Skill Run，避免两套页面各自维护失败 UX。

## 关键文件

| 文件 | 作用 | 改动类型 |
|------|------|----------|
| `frontend/src/lib/run-skill-artifacts.ts` | `run_skill` artifact 共享 helper | 新增 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | Chat 页面 ToolInvocationCard | 主要改动：外提统一 action strip，删除重复动作 |
| `frontend/src/app/skills/[skillId]/run/page.tsx` | Skill Run 页面 ToolResultCard | 主要改动：切换到共享 helper，移除 raw fetch |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 共享 artifact 查看面板 | 仅复用，无需改动 |
| `frontend/src/lib/api.ts` | `downloadChatArtifact()` / `fetchChatArtifactText()` | 仅复用，无需改动 |

## 验证方式

### 自动验证

1. 运行 `npm --prefix frontend run test:artifacts`
2. 运行 `npm --prefix frontend run build`

### 手工验证

1. Chat 中执行 `run_skill`，返回 `stored_html` 且包含下载型 artifact
   - 不展开卡片即可看到下载按钮和“在面板中打开”
   - 展开后正文仍显示 summary / warnings，但不重复显示动作
2. Chat 中执行 `run_skill`，返回 `output_format === "markdown"`
   - 折叠态能看到“在面板中打开”
   - 点击后在侧栏以 markdown panel 打开
3. Chat 中执行 `run_skill`，返回 `output_format === "text"` 且含 `artifacts`
   - 折叠态能看到下载按钮
   - 不显示“在面板中打开”
4. Skill Run 页面执行同样三类结果
   - 下载按钮仍在折叠面板外
   - “在面板中打开”与 Chat 使用同一展示规则
5. `storedArtifact` 加载失败场景
   - 面板能展示错误态
   - 点击“重试”后重新发起加载
6. 多 artifact / 长文件名 / 窄屏
   - action strip 正常换行
   - 不出现按钮遮挡或第二条重复分隔线
7. 非 `run_skill` 工具结果
   - 不新增任何 artifact action strip

## 验收标准

- Chat 与 Skill Run 对 `run_skill` 的下载按钮可见性一致
- Chat 与 Skill Run 对“在面板中打开”的展示规则一致
- Skill Run 不再手写 raw `fetch()` 拉 HTML
- `stored_html` 两处页面都统一走 `ArtifactPanel` lazy-load
- 卡片展开后不重复显示下载/打开动作

## 估算

- 净改动量：约 1 个新 helper 文件，2 个页面文件小到中等改动
- 无后端改动
- 无新增依赖
