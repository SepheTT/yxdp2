# Workflow 编辑器 UX 改造方案（v3）

> 状态：建议采用
> 日期：2026-03-31
> 范围：命令层收敛 + 右侧诊断栏稳定化 + 画布内 Quick Edit + 轻量插入 affordance + Undo/Redo + 快捷键/右键菜单

---

## 1. 目标与原则

这次改造不以“多加几个交互入口”为目标，而以“降低编辑器状态复杂度、减少回归点、让所有操作共享同一套行为规则”为目标。

### 目标

1. 解决当前右侧编辑区在 360px~400px 宽度下的拥挤、溢出和操作噪音问题
2. 让节点新增、复制、移动、删除、清空、分支迁移等操作统一走同一套命令分发逻辑
3. 为 Undo/Redo、键盘快捷键、右键菜单提供统一基础设施，避免同一操作在多个入口重复实现
4. 保留当前 workflow 线性/条件分支模型，不改后端 DSL 和 runtime
5. 降低画布视觉噪音，但不牺牲插入命中率和拖放可发现性

### 设计原则

- **保留 `@xyflow/react` 作为画布底座**，本轮不更换画图库
- **不直接移除右侧属性栏**，而是把它收敛为“草稿状态 + 诊断/导航 + 运行摘要”的稳定栏位
- **编辑表单移入画布内 overlay**，但诊断与运行信息继续留在右侧，避免职责混杂
- **先做命令层，再做交互入口**
- **先减少误操作和返工风险，再追求视觉极简**

---

## 2. 当前问题复盘

### 现状问题

1. `WorkflowStepCard` 和 `WorkflowConditionEditor` 同时承担“完整编辑表单 + 一堆动作按钮”，在窄栏里信息密度过高
2. `WorkflowNodeInspector` 不是单纯的编辑器，它还承载了：
   - 节点索引导航
   - 上下文路径导航
   - 待补齐/提醒跳转
   - 运行覆盖层摘要
   - Quick edit
3. 当前节点操作分散在：
   - 右侧 quick edit
   - 完整详情抽屉
   - 画布 action 节点
   - 后续还准备加入快捷键/右键菜单
4. 如果不先统一操作分发，Undo/Redo、快捷键、右键菜单会形成 3 到 4 套平行入口，后续很难维护

### 本轮明确不做

- 不支持自由连线
- 不支持任意 DAG 拓扑
- 不支持画布内直接编辑文本
- 不替换为 LogicFlow / BPMN 等新底座
- 不改后端 workflow schema

---

## 3. 总体方案

## 3.1 结构重组

编辑器拆成 3 个稳定区域：

1. **左侧目录栏**
   - 继续负责 catalog 检索、过滤、拖拽来源、目标分支切换

2. **中间画布区**
   - 只负责拓扑展示、节点选中、拖拽布局、轻量插入 affordance、Quick Edit overlay

3. **右侧诊断栏**
   - 不再承载完整节点编辑表单
   - 只保留：
     - DraftStatusPanel
     - 节点索引/待补齐导航
     - 上下文路径
     - 运行覆盖层摘要
     - 当前选中节点摘要

### 结果

- 右侧不再是“又窄又重的编辑器”
- 画布内编辑不需要把用户视线拉到远处
- 诊断信息与编辑表单职责明确分离

## 3.2 统一命令层

新增一层 workflow command dispatcher，所有会修改 workflow draft 的行为都必须走这层。

### 命令类型

- `add_main_step`
- `insert_main_step_after`
- `duplicate_main_step`
- `move_main_step`
- `remove_main_step`
- `reset_main_step`
- `add_condition`
- `update_condition`
- `remove_condition`
- `add_branch_step`
- `insert_branch_step_after`
- `duplicate_branch_step`
- `move_branch_step`
- `remove_branch_step`
- `reset_branch_step`
- `move_main_step_to_branch`
- `move_branch_step_to_main`
- `move_branch_step_to_other_branch`
- `copy_branch_to_other`
- `clear_branch`
- `swap_condition_branches`
- `update_step`
- `update_branch_step`

### 命令层职责

1. 统一执行真正的 state mutation
2. 统一接入 destructive confirm
3. 统一接入 Undo/Redo history
4. 为 toolbar / quick edit / full detail / context menu / hotkey 提供同一套可复用 action
5. 返回选中节点变化、focus 变化、是否需要滚动到目标节点等 UI side effects

### 实现建议

- 新建 `useWorkflowCommandBus.ts`
- 维护单一 draft state：
  - `steps`
  - `conditionDraft`
  - `selectedCanvasNodeId`
- `skillName` / `workflowIntent` 不进 workflow 命令历史，继续走各自输入控件的原生编辑行为
- 所有快捷键只在“画布区或 Quick Edit overlay 获得焦点时”激活，不覆盖 toolbar 输入框的原生 undo

---

## 4. 分阶段实施

## PR 1：命令层 + Undo/Redo 基础设施

### 目标

先把 mutation 入口收敛，再让 Undo/Redo、快捷键、右键菜单有稳定落点。

### 改动

- 新建 `useWorkflowCommandBus.ts`
- 从 `useWorkflowEditorActions.ts` 中抽离纯 mutation 逻辑与 destructive confirm 路由
- 新建 `useWorkflowHistory.ts`
- history 仅覆盖：
  - `steps`
  - `conditionDraft`
- history 不覆盖：
  - `skillName`
  - `workflowIntent`
  - 画布拖拽位置
  - runtime overlay 选择态
- 历史栈上限 50
- `updateStep` / `updateBranchStep` / `updateCondition` 采用 400ms~500ms 合并策略，连续输入只记一条
- `applyVersion` / `loadEditorData` / 保存成功后 `resetHistory`

### 关键约束

- destructive confirm 只有在真正执行 mutation 时才入栈
- 取消确认不产生 history 记录
- 快捷键层不能直接改 state，只能 dispatch command

### 验证

- 添加/复制/移动/删除/清空/分支迁移都可撤销与重做
- 模板 textarea 连续输入只产生一条 undo 记录
- 保存后 undo disabled
- 切版本后 history 重置

---

## PR 2：右侧诊断栏稳定化 + 表单单列化

### 目标

把现有“右侧大而重的 quick edit”收敛成两个概念：

1. 稳定的诊断栏
2. 可复用的单列表单组件

### 改动

- `WorkflowStepCard`
  - 改成单列布局
  - 头部按钮收敛为：
    - 主按钮：插入、复制、删除
    - 更多菜单：清空、上移、下移、送到 YES/NO、送回主流程等
  - 保留 `headerActions` 的 escape hatch，不强制改成结构化数组
- `WorkflowConditionEditor`
  - 改成单列或双段式纵向布局
  - 分支动作收敛进更多菜单，保留“YES 加一步 / NO 加一步”主操作
- `WorkflowNodeInspector`
  - 不再直接承载完整大表单
  - 聚焦为 diagnostics / navigation / runtime summary
  - 节点索引、上下文路径默认折叠

### 验证

- 360px / 400px 右栏无横向溢出
- 长 skill 名称、错误 badge、运行覆盖层并存时布局不破
- 更多菜单中的动作与原行为一致

---

## PR 3：画布内 Quick Edit Overlay

### 目标

把高频编辑动作移到画布旁边，但不丢失右侧诊断能力。

### 交互

- 点击 step / branch-step / condition 节点时，在画布右侧滑出 `WorkflowNodeEditPanel`
- overlay 固定在画布容器内，不跟随 pan/zoom
- overlay 只承载当前节点表单
- 底部保留“展开完整编辑”按钮，继续打开 `WorkflowFullDetailDrawer`
- Start / End 节点不打开重表单，只显示轻提示或空态

### 保留内容

- `WorkflowPropertyPanel` 继续存在
- 右侧只显示：
  - DraftStatusPanel
  - 节点索引
  - 上下文路径
  - 运行摘要
  - 当前选中节点摘要

### 验证

- 节点切换时 overlay 内容无闪烁切换
- Escape 关闭 overlay
- overlay 打开时画布仍可 pan/zoom/点击切换节点
- 点击其他节点不需先手动关闭 overlay

---

## PR 4：画布插入 affordance 轻量化

### 目标

减少 action 占位节点，但不牺牲插入命中率。

### 方案

不采用“只保留一个小 `+` 按钮”的极简方案，而采用“两级插入 affordance”：

1. **空态/末尾插入**：保留明确可见的 terminal insert card
   - 空工作流
   - 空分支
   - 主流程末尾

2. **节点间插入**：把大块 action 节点改成 compact insert chip / edge affordance
   - 显示在两节点之间
   - 支持点击插入
   - 支持 catalog 拖放
   - 命中区域不小于 32px~40px

### 结果

- 画布更干净
- 插入目标仍然明确
- 拖放不会因为热区过小而变难用

### 验证

- 主流程中间插入
- 分支中间插入
- 主流程末尾插入
- 空分支插入
- catalog 拖放到插入 affordance

---

## PR 5：键盘快捷键 + 右键菜单（复用命令层）

### 目标

所有交互入口复用同一套 command registry。

### 快捷键

- `Delete / Backspace`：删除选中节点
- `Escape`：取消选中或关闭 Quick Edit overlay
- `Tab / Shift+Tab`：在 inspectable nodes 中循环
- `Ctrl/Cmd + D`：复制当前步骤
- `Ctrl/Cmd + Z`：撤销
- `Ctrl/Cmd + Shift + Z`：重做

### 边界规则

- 仅在画布或 Quick Edit overlay 焦点域内生效
- `input` / `textarea` / `select` / dialog / dropdown / IME composition 中不触发 destructive hotkey
- 快捷键实现只 dispatch command，不直接调用 mutation

### 右键菜单

- 新建 `WorkflowCanvasContextMenu.tsx`
- 节点菜单项根据 `selectedCanvasTarget.kind` 映射到 command registry
- 菜单文案、enabled/disabled、确认提示与其他入口完全一致

### 验证

- 快捷键不误伤输入框
- 右键菜单行为与按钮行为一致
- 快捷键与右键菜单走相同 confirm 流

---

## PR 6：收尾与回归加固

### 目标

把这次改造从“看起来能用”收口到“可持续维护”。

### 必做内容

- 补 E2E：
  - 右栏单列无溢出
  - Quick Edit overlay 打开/关闭/切换
  - Undo/Redo
  - context menu
  - hotkey focus guard
  - compact insert affordance 拖放插入
- 补单测：
  - command reducer / dispatcher
  - history 合并规则
  - enabled/disabled action selector
- 手工验证：
  - 320 / 360 / 400 / 768 / 1440 宽度
  - 长名称 skill
  - 条件分支 yes/no 同时存在
  - runtime overlay 打开时编辑器行为

---

## 5. 关键文件建议

### 新建

- `frontend/src/components/skill-editor/workflow-mode/useWorkflowCommandBus.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowHistory.ts`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeEditPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvasContextMenu.tsx`

### 重点修改

- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeInspector.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStepCard.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowConditionEditor.tsx`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowEditorActions.ts`

---

## 6. 验收标准

### 体验验收

- 右栏在 360px 和 400px 下无横向滚动
- 节点选中后无需看向最右栏即可完成高频编辑
- 插入步骤、复制、删除、移动、分支迁移在按钮、快捷键、右键菜单中行为一致
- 不再出现“取消确认也污染 undo 栈”的问题
- 画布视觉噪音下降，但中间插入和拖放成功率不下降

### 技术验收

- 所有 workflow mutation 统一通过 command bus
- 历史记录只在真实 mutation 时入栈
- 快捷键与右键菜单复用同一 command registry
- Quick Edit overlay 与 diagnostics rail 职责清晰，不重复承载同一信息

---

## 7. 与 v2 相比的明确调整

1. **不把 Undo/Redo 直接塞进 24 个 action 函数前面**
   - 改为统一命令层

2. **不直接删除所有 action 节点**
   - 改为 terminal insert card + compact insert affordance

3. **不直接拿 overlay 替代 Inspector**
   - 改为 overlay 承载编辑，右栏保留诊断

4. **不先做快捷键和右键菜单**
   - 必须等命令层稳定后再接

5. **不以“更极简”作为第一目标**
   - 以“更稳、更少返工、更统一”作为第一目标

---

## 8. 推荐实施顺序

1. PR1 命令层 + history
2. PR2 表单单列化 + 诊断栏瘦身
3. PR3 Quick Edit overlay
4. PR4 画布插入 affordance 轻量化
5. PR5 快捷键 + 右键菜单
6. PR6 回归测试与交互收尾

这个顺序的核心价值是：先把编辑器的“内部控制面”稳定下来，再去叠加新的交互入口。这样能显著减少返工。
