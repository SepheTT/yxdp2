# Skill 创建流程重构：模式引导 + 资料绑定就绪态

## Context
用户反馈 skill 执行慢（95 秒+），根因不是单点性能问题，而是 `default` 和 `deep_agent` 两种运行模式在创建阶段没有被清晰区分，导致：
- 本应走 KB 检索的 skill 被错误做成 `deep_agent`
- 用户不知道“参考资料预绑定”和“运行时上传文件”的差别
- prompt、测试方式、运行模式三者经常错配，最终把简单 skill 做成重流程

**目标：**
在两个创建入口里把运行模式讲清楚，并把后续动作串起来：
- **Entry A：手动创建 / 编辑**，让用户在真正开始创建时就选模式
- **Entry B：AI 对话创建**，让模式确认在第一轮对话中显式发生
- 对 `default` 模式给出“上传并绑定参考资料”的可执行后续步骤
- 对 `deep_agent` 模式明确区分“线上运行可上传文件”和“编辑器内测试需样例文件”

## 现状约束
- **文件绑定依赖 `skillId`。** 因此手动新建页在 skill 创建前只能做模式引导，不能真正完成绑定。
- **文件上传后不会立刻可绑定。** `uploadLibraryFiles` 返回成功时，文件通常仍处于索引中；只有 `is_searchable=true` 后才能 `createFileBinding`。
- **AI 创建页已存在“选文件”能力。** 左侧 `FileBindingPicker` 选择的 `file_ids` 会进入 `skill_studio`，并在 `create_skill_from_chat` 成功后自动绑定到 skill。

---

## 两种模式定义

| | 纯 LLM 模式 (`default`) | Deep Agent 模式 (`deep_agent`) |
|---|---|---|
| **运行方式** | 单次 LLM 调用 + KB 检索，2-5 秒 | Docker 沙箱 + 多轮 agent 循环，60-180 秒 |
| **生产环境数据来源** | 预先绑定到 skill 的参考资料 | 终端用户在运行时上传文件 |
| **创建/测试时的数据策略** | 绑定 searchable 的 KB 文件作为参考资料 | 线上可运行时上传；若要在编辑器测试，仍建议绑定样例文件或准备 bundle |
| **典型场景** | 规则查询、知识问答、审核点评 | 数据分析、代码执行、文件处理、格式转换 |

### 模式文案原则
- `default`：强调“参考资料先准备好，运行时走检索”
- `deep_agent`：强调“最终用户可上传文件”，但不能省略“作者测试时仍可需要样例文件”

---

## Part 1: Entry A — 手动创建与编辑页增强

### 1.1 新建 `RuntimeModeSelector.tsx`
**文件:** `frontend/src/components/skill-editor/RuntimeModeSelector.tsx`

抽出统一的 radio-card 组件，供手动创建页、编辑页、AI 创建页右侧内嵌编辑器复用。

两个卡片：
- **纯 LLM 模式** — 图标 `Brain`，描述“绑定参考资料到知识库，运行时通过检索快速回答（2-5 秒）”
- **Deep Agent 模式** — 图标 `Bot`，描述“终端用户可在运行时上传文件，在沙箱中执行分析（1-3 分钟）”

交互：
- 选中时高亮边框
- `onChange` 回调现有 `SET_RUNTIME_MODE` action
- 支持传入 `helperText` 区块，在各入口显示不同的下一步提示

### 1.2 更新手动新建页 `prompt/page.tsx`
**文件:** `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`

这是 Entry A 的真实起点，必须纳入改造。

改动：
1. 将“运行时”页签内的 `<select>` 替换为 `RuntimeModeSelector`
2. 在选择器下方显示模式相关提示文字：
   - `default`: “创建完成后，下一步请在「文件绑定」里上传并绑定参考资料”
   - `deep_agent`: “终端用户可在运行时上传文件；若你要在编辑器内测试，仍建议先绑定样例文件”
3. 调整右侧测试区：
   - `default`：保持现有预保存测试能力
   - `deep_agent`：在 skill 尚未创建时，不再渲染可执行的 `TestRunner`
   - 改为显示只读引导卡片：“Deep Agent 测试需要先保存 Skill，并在编辑页绑定样例文件或准备 bundle”
4. `handleCreate` 成功后，按模式跳转到编辑页并带上入口参数：
   - `default` -> `/skill-studio/prompt/${skill_id}?tab=files&from=create&mode=default`
   - `deep_agent` -> `/skill-studio/prompt/${skill_id}?tab=runtime&from=create&mode=deep_agent`

说明：
- 这里**不尝试**在新建页直接绑定文件，因为绑定依赖已存在的 `skillId`
- `default` 模式的“资料准备”动作在创建成功后的编辑页完成
- `deep_agent` 模式在新建页阶段也**不允许伪测试**，避免用户点击一个必然失败的运行入口

### 1.3 更新 `SkillEditorPage.tsx`
**文件:** `frontend/src/components/skill-editor/SkillEditorPage.tsx`

改动：
- 将现有运行时下拉替换为 `RuntimeModeSelector`
- 支持读取 `tab / from / mode` 查询参数，作为首屏聚焦依据
- 当 `from=create&mode=default` 时：
  - 默认打开 `files` 页签
  - 顶部显示一次性 banner：“下一步：上传并绑定参考资料，完成后即可获得稳定的 KB 检索效果”
- 当 `from=create&mode=deep_agent` 时：
  - 默认打开 `runtime` 页签
  - 在模式说明中补充：“终端用户可运行时上传文件；如需在编辑器中测试，请先绑定样例文件或准备 bundle”

### 1.4 增强 `FileBindingsPanel.tsx` — 上传、等待就绪、再绑定
**文件:** `frontend/src/components/skill-editor/FileBindingsPanel.tsx`

当前面板只能从已有库文件中选择绑定。新增“上传文件”按钮，但流程改为**异步就绪态**，不再假设上传完成即可绑定：

1. 用户选择本地文件
2. 调用已有 `uploadLibraryFiles` API 上传
3. 为每个上传成功的文件创建本地 pending item，状态为“处理中”
4. 使用已有 `getLibraryFile(file_id)` 轮询文件状态，直到 `is_searchable=true`
5. 文件 searchable 后，再调用 `createFileBinding`
6. 绑定成功后刷新 `listFileBindings`
7. 若超时（例如 60 秒）仍未就绪：
   - 保留 pending 状态
   - 提供“重试绑定”按钮
   - 文案提示“文件仍在索引，稍后可继续绑定”

错误处理：
- `uploadLibraryFiles` 部分成功时，逐文件反馈
- `createFileBinding` 返回 `FILE_NOT_READY_FOR_BINDING` 时，继续保留 pending，不弹误导性的失败 toast
- 只有真实上传失败、权限失败、skill 不存在等场景才提示 error

复用能力：
- `uploadLibraryFiles`
- `getLibraryFile`
- `createFileBinding`
- 现有 `FileBindingPicker` / `listFileBindings`

### 1.5 更新 `InlineSkillEditor.tsx`
**文件:** `frontend/src/components/skill-editor/InlineSkillEditor.tsx`

与 `SkillEditorPage.tsx` 保持一致：
- 将 `<select>` 替换为 `RuntimeModeSelector`
- 复用相同的模式说明文案
- `deep_agent` 文案必须保留“编辑器测试可先绑定样例文件”的说明，避免和实际测试链路冲突

---

## Part 2: Entry B — AI 对话创建流程增强

### 2.1 修改系统提示词 — 新增 Phase 0（模式确认）
**文件:** `backend/app/api/v1/skill_studio.py` (`_STUDIO_SYSTEM_PROMPT`)

在现有“阶段 1 — 理解意图”之前插入 **Phase 0（模式确认）**：

```md
## Phase 0 — 模式确认（必选）
在开始设计 skill 之前，你必须先确认运行模式，只问一个问题，不要一次追问所有细节。

> 请选择这个 skill 的运行模式：
>
> **A. 纯 LLM 模式** — 参考资料会预先绑定到知识库，运行时通过检索快速回答（推荐用于规则查询、知识问答、审核点评，2-5 秒）
>
> **B. Deep Agent 模式** — 终端用户可在运行时上传文件，在沙箱里执行代码分析（适用于数据处理、统计分析、文件转换，1-3 分钟）

确认后，后续需求收集、prompt 编写、预览和创建都必须基于该模式展开。
```

### 2.2 Phase 1 按模式分支
**文件:** `backend/app/api/v1/skill_studio.py` (`_STUDIO_SYSTEM_PROMPT`)

在“需求收集”阶段按模式给出不同引导：

- **纯 LLM 模式**
  - 追问知识来源、问答边界、回答格式
  - 若当前会话已选择文件，明确告知“这些文件会在 skill 创建后自动绑定为参考资料”
  - 若未选择文件，提醒用户后续去编辑器的“文件绑定”页补充参考资料

- **Deep Agent 模式**
  - 追问分析任务、输入文件格式、期望输出
  - 若当前会话已选择文件，明确告知“这些文件将作为样例/测试资料自动绑定；终端用户后续仍可在运行时上传文件”
  - prompt 中继续遵循 deep agent 现有编写规范

### 2.3 更新 `preview_skill` 工具
**文件:** `backend/app/api/v1/skill_studio.py`

改动：
- 在 `preview_skill` 的 schema 中新增 `runtime_mode` 字段（`"default" | "deep_agent"`）
- `_execute_preview_skill` 在返回的 `preview` 数据里透传 `runtime_mode`
- 若上下文里存在 `file_ids`，可额外返回 `attached_file_count`，方便前端展示“将自动绑定 N 个文件”

### 2.4 闭环 `runtime_mode` 在 preview / create / update 三阶段的传递
**文件:** `backend/app/api/v1/skill_studio.py`

不能只在 `preview_skill` 里传 `runtime_mode`，还要让它在真正写库时不丢失。这里必须考虑当前 AI 创建接口是 **stateless** 的，不能把兜底状态只放在单次请求内的 `tool_context`。

改动：
1. `preview_skill`、`create_skill_from_chat`、`update_skill_prompt` 三个工具都显式接受 `runtime_mode`
2. 系统提示词补充硬约束：
   - 一旦用户完成 Phase 0 模式确认，后续所有工具调用都必须显式传入同一个 `runtime_mode`
   - 不允许 preview 是 `deep_agent`、create 却省略 `runtime_mode`
3. 服务端新增辅助函数，例如 `_extract_confirmed_runtime_mode(messages)`
   - 从 `req.messages` 中回放最近一次已确认的模式
   - 优先读取最近一次 `preview_skill` / `create_skill_from_chat` / `update_skill_prompt` 的工具参数里的 `runtime_mode`
   - 若工具参数缺失，可退回读取最近一次 `preview_skill` 结果中的 `preview.runtime_mode`
   - 不从自然语言正文猜测模式，避免误判
4. 每次请求初始化 `tool_context` 时，将恢复出的模式写入 `tool_context["confirmed_runtime_mode"]`
   - 因为 `req.messages` 会跨请求带回历史 tool invocations，这个值可以覆盖“预览 -> 用户确认 -> 再创建”的多次请求链路
5. 当 `create_skill_from_chat` 或 `update_skill_prompt` 漏传 `runtime_mode` 时：
   - 优先使用本次工具参数里的显式值
   - 否则回填 `tool_context["confirmed_runtime_mode"]`
   - 若两者都没有，则返回结构化错误：`runtime_mode is required after Phase 0 confirmation`
6. `_execute_create_skill` 和 `_execute_update_skill_prompt` 的实现都按相同规则取最终模式值，避免 preview 与落库模式不一致
7. `creation_token` 仍只负责恢复 `created_skill_id`，本次不扩展它来存 `runtime_mode`；模式恢复统一依赖 `req.messages` 中已有的 tool history

### 2.5 更新 AI 创建页前端展示
**文件:** `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

这部分不是“自动生效”，需要显式前端改动。

改动：
1. 左侧文件选择区的文案改为：
   - 标题：“参考资料 / 样例文件”
   - 说明：“这里选择的文件会在 skill 创建后自动绑定到该 skill”
2. `preview_skill` 结果卡片新增：
   - `runtime_mode` badge
   - 当 `attached_file_count > 0` 时显示“创建后将自动绑定 N 个文件”
   - `deep_agent` 模式下额外显示说明：“这些文件主要用于样例/测试；终端用户仍可在运行时上传文件”
3. `create_skill_from_chat` 成功后的结果提示改为基于真实返回值：
   - `auto_bound_count > 0 && auto_bind_failed_count = 0`：显示“已自动绑定 N 个参考资料/样例文件”
   - `auto_bound_count > 0 && auto_bind_failed_count > 0`：显示“已绑定 N 个文件，另有 M 个待稍后处理”
   - `auto_bound_count = 0 && auto_bind_failed_count > 0`：显示 warning，而不是误报“已自动绑定”

### 2.6 保留现有自动绑定机制，但补充结构化结果
**文件:** `backend/app/api/v1/skill_studio.py`

保留现有 `create_skill_from_chat` “创建成功后按 `file_ids` 自动绑定”的机制，但不再只写日志。

改动：
- 继续使用上下文里的 `file_ids`
- 继续在 skill 创建成功后自动调用 `create_file_binding`
- 收集绑定结果并写入返回值，例如：
  - `auto_bound_count`
  - `auto_bind_failed_count`
  - `auto_bind_failures`（可选，含 `file_id` + `reason`）
  - `warnings`

前端据此决定 success / warning 文案，不再依据“用户是否选过文件”进行猜测。

本次重点：
- 保留原有 auto-bind 触发时机
- 让前端拿到真实结果
- 避免部分失败时给出错误确认

---

## Part 3: 实施顺序

1. **共享组件**：新建 `RuntimeModeSelector.tsx`
2. **Entry A 新建页**：更新 `prompt/page.tsx`，让模式选择发生在真正的创建入口
3. **Entry A 编辑页**：更新 `SkillEditorPage.tsx`，支持 `tab/from/mode` 跳转和一次性引导 banner
4. **文件绑定异步流程**：更新 `FileBindingsPanel.tsx`，实现“上传 -> 轮询 searchable -> 绑定”
5. **AI 创建后端**：更新 `_STUDIO_SYSTEM_PROMPT`、三类工具的 `runtime_mode` 传递规则，以及 auto-bind 结果返回
6. **AI 创建前端**：更新 `ai-create/page.tsx` 的文件文案、preview card 和基于真实结果的提示
7. **内嵌编辑器同步**：更新 `InlineSkillEditor.tsx`，复用相同模式说明

## 关键复用

- `uploadLibraryFiles`: `frontend/src/lib/api.ts`
- `getLibraryFile`: `frontend/src/lib/api.ts`
- `createFileBinding`: `frontend/src/lib/api.ts`
- `SET_RUNTIME_MODE`: `frontend/src/components/skill-editor/useSkillEditorState.ts`
- `EditorDraft.runtime_mode`: 已有字段
- `FileBindingPicker`: 已有 searchable gating，可继续复用
- `skill_studio.py` 中 `create_skill_from_chat` 的 auto-bind 逻辑：继续复用

## 涉及文件清单

| 文件 | 操作 |
|------|------|
| `backend/app/api/v1/skill_studio.py` | 修改：系统提示词、三类工具的 `runtime_mode` 传递规则、`preview_skill` 返回值、auto-bind 结果返回 |
| `frontend/src/components/skill-editor/RuntimeModeSelector.tsx` | 新建 |
| `frontend/src/app/(admin)/skill-studio/prompt/page.tsx` | 修改：真实手动创建入口增加模式选择、禁用 deep_agent 预保存测试、创建后跳转引导 |
| `frontend/src/components/skill-editor/SkillEditorPage.tsx` | 修改：替换运行时下拉、支持首屏聚焦和创建后 banner |
| `frontend/src/components/skill-editor/FileBindingsPanel.tsx` | 修改：上传、轮询 `is_searchable`、成功后绑定 |
| `frontend/src/components/skill-editor/InlineSkillEditor.tsx` | 修改：替换运行时下拉、统一文案 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 修改：文件区说明、preview card、创建成功反馈 |

## 验证

1. **Entry A — 手动新建 `default`**
   - 打开新建页，先看到双卡片模式选择器
   - 选择 `default` 后，提示“创建后去文件绑定上传并绑定参考资料”
   - 保存后跳到编辑页 `files` 页签，并出现一次性引导 banner
   - 上传文件后先看到“处理中”，文件 searchable 后自动绑定成功

2. **Entry A — 手动新建 `deep_agent`**
   - 新建页选择 `deep_agent`
   - 提示明确区分“线上运行时上传”和“编辑器测试可先绑样例文件”
   - 右侧不出现可执行的预保存 deep_agent 测试按钮，只显示引导说明
   - 保存后跳到 `runtime` 页签，文案与测试链路一致

3. **Entry B — AI 对话**
   - 第一轮问题必须先确认模式
   - 选择文件后，页面文案明确说明“创建后会自动绑定”
   - 预览卡片能看到 `runtime_mode`
   - 若已选文件，预览里能看到“将自动绑定 N 个文件”
   - 创建成功后，结果提示基于真实返回的 `auto_bound_count / auto_bind_failed_count`
   - 若 create/update 漏传 `runtime_mode`，后端会自动回填已确认模式；若无法回填，则返回明确错误而不是静默落成 `default`

4. **回归验证**
   - 编辑已有 skill 时，模式选择器正确显示当前模式
   - `deep_agent` 编辑器测试仍保留原有 runtime/agent policy 行为
   - 未就绪文件不会被错误标记为“绑定失败”
   - admin 其他页面正常

## 建议补充测试

### 前端
- `RuntimeModeSelector` 交互与文案渲染
- 手动新建页的模式选择与跳转参数
- `FileBindingsPanel` 的 pending -> searchable -> bound 流程
- AI 创建页 preview card 对 `runtime_mode` / `attached_file_count` 的展示

### 后端
- `preview_skill` 接受并返回 `runtime_mode`
- AI 创建模式确认后的 preview/create/update 参数传递，以及基于 `req.messages` 的跨请求模式恢复
- `create_skill_from_chat` 返回真实的 auto-bind 成功/失败结果
