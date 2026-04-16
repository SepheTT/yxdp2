# Workflow 编辑器 UX 全面改进方案（v2）

> 状态：待评审
> 日期：2026-03-31
> 范围：右面板单列化 + Undo/Redo + Action 节点消除 + 键盘快捷键 + 右键菜单 + 画布侧边编辑面板

---

## 背景

当前 workflow 编辑器存在三类 UX 问题：
1. **右面板布局乱** — 400px 宽度里塞了双列 grid + 8 个操作按钮
2. **画布交互笨拙** — 零键盘快捷键、零右键菜单、Action 占位节点浪费空间、删除/复制只能通过面板
3. **无撤销能力** — 误操作后无法回退

方案分 6 个 PR。PR1/2/3 可并行，PR4→PR5→PR6 串行。

---

## PR 1：右面板单列化 + 操作按钮收敛

**目标**：消除 400px 面板内的布局溢出

### 改动

**WorkflowStepCard.tsx**
- `CardContent` 去掉 `lg:grid-cols-[1.1fr_0.9fr]`，改为纯单列 `grid gap-4`
- 删除所有 `lg:col-span-2`
- 操作按钮从 8 个并排 → 3 个内联（插入、复制、删除）+ 1 个 MoreHorizontal 下拉菜单（清空、上移、下移、送到 YES/NO）
- `headerActions` prop 改为结构化 `Array<{label, onClick, disabled?}>`，渲染到下拉菜单

**WorkflowNodeInspector.tsx**
- "节点索引" section 默认折叠（Collapsible, `open={false}`）
- "上下文路径" section 默认折叠
- 状态摘要、运行覆盖层、步骤编辑器保持常开

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStepCard.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeInspector.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowConditionEditor.tsx`

### 验证
- 360px 和 400px 宽度下无溢出、无水平滚动
- 所有操作按钮可通过下拉菜单触达
- 折叠 section 可展开/收起

---

## PR 2：Undo/Redo 系统

**目标**：任何 workflow 结构操作都可撤销

### 方案：状态快照栈

每次修改 steps/conditionDraft 前，把当前状态推入 history 栈。Ctrl+Z 弹出恢复，Ctrl+Shift+Z 重做。

### 新建文件
- `useWorkflowHistory.ts` — 快照栈 hook（past/present/future）
- `useWorkflowHistory.test.ts` — 单元测试

### 改动

**useWorkflowEditorActions.ts**
- 新增 `onBeforeMutate` 回调参数
- 在每个 action 函数开头调用（~24 个函数）
- `updateStep`/`updateBranchStep`/`updateCondition` 用 `onBeforeDebouncedMutate`（500ms 去抖）

**WorkflowEditorPage.tsx**
- 实例化 `useWorkflowHistory`，注入 `onBeforeMutate`
- `applyVersion` / `loadEditorData` 后调 `resetHistory`
- 注册全局 Ctrl+Z / Ctrl+Shift+Z 监听

**WorkflowToolbar.tsx**
- 保存按钮前加 ↩撤销 / ↪重做 按钮

### 关键决策
- 快照仅包含 `{ steps, conditionDraft }`，不含 skillName/workflowIntent
- 画布拖拽位置不进 undo
- 切版本/保存后清空历史
- 最大 50 步

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowHistory.ts`（新建）
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowEditorActions.ts`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowToolbar.tsx`

### 验证
- 添加步骤 → Ctrl+Z → 步骤消失 → Ctrl+Shift+Z → 恢复
- 模板 textarea 快速输入 → undo 一次回退整段
- 保存/切版本后 undo 按钮 disabled
- 单元测试全过

---

## PR 3：消灭 Action 占位节点，+ 按钮移到节点卡片上

**目标**：画布节点数量减半，视觉噪音大幅下降

### Before → After

```
Before:
┌──────┐   ┌─────────────┐   ┌──────┐   ┌─────────────┐   ┌─────┐
│Start │→│ 在这里插入... │→│Step 1│→│ 在这里插入... │→│ End │
└──────┘   └─────────────┘   └──────┘   └─────────────┘   └─────┘

After:
┌──────────┐        ┌──────────┐        ┌──────┐
│  Start   │───────→│  Step 1  │───────→│ End  │
│      [+] │        │      [+] │        │      │
└──────────┘        └──────────┘        └──────┘
```

### 改动

**WorkflowCanvas.tsx**

1. **FlowNodeCard 组件**：在卡片右下角加一个 `+` 小按钮
   - 点击：调用 `onInsertMainStepAfter(index)` 或 `onAddBranchStep(branch)` 或 `onAddMainStep()`
   - 拖放：接受 catalog skill 的拖放（从 FlowActionNode 迁移拖放逻辑）
   - Start 节点：+ 按钮插入第一个主流程步骤
   - End 节点：不显示 + 按钮
   - 条件节点：+ 按钮可添加 YES/NO 分支步骤

2. **删除 FlowActionNode 组件**：整个组件移除（约 80 行）
3. **`getPositionedGraph` 函数**：不再生成 action 类型节点，只生成 start/skill/condition/end 节点
4. **`CANVAS_X_GAP`**：从 250 缩小到 180-200（节点间不再有占位卡片）
5. **`createActionNode` 函数**：删除
6. **`nodeTypes` 注册**：移除 `action` 类型

### 拖放迁移
- FlowActionNode 的 `onDragOver`/`onDrop` 处理逻辑迁移到 FlowNodeCard 的 + 按钮区域
- 从目录拖拽 Skill → 悬停到节点的 + 区域 → 松手插入到该节点之后

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`

### 验证
- 画布只显示 Start/Skill/Condition/End 节点，无 action 占位节点
- 点击 + 按钮正确插入步骤
- 从 catalog 拖放到 + 区域正确插入
- 边线正确连接各节点
- 节点间距合理

---

## PR 4：画布键盘快捷键

**目标**：选中节点后可直接用键盘操作

### 快捷键表

| 按键 | 行为 | 条件 |
|------|------|------|
| Delete / Backspace | 删除选中节点（弹确认） | 选中 step/condition/branch-step |
| Escape | 取消选中 | 有选中节点 |
| Tab | 选中下一节点 | — |
| Shift+Tab | 选中上一节点 | — |
| Ctrl+D / Cmd+D | 复制选中步骤 | 选中 step/branch-step |

### 改动

**WorkflowCanvas.tsx**
- 外层 div 加 `tabIndex={0}` + `onKeyDown`
- `isTextInputFocused()` 守卫防止 input/textarea 聚焦时误触
- 新增 props：`onDeleteSelectedNode`、`onDuplicateSelectedNode`、`onDeselectAll`、`onCycleSelectedNode`

**WorkflowEditorPage.tsx**
- 根据 `selectedCanvasTarget.kind` 路由到对应 action

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`

### 验证
- 选中步骤 → Delete → 弹确认 → 确认后删除
- 在右面板 input 里按 Delete → 不触发删除
- Tab 循环所有可检查节点

---

## PR 5：画布右键菜单

**目标**：右键快速访问节点操作

### 改动

**新建 WorkflowCanvasContextMenu.tsx**
- 用 ReactFlow 的 `onNodeContextMenu` + `onPaneContextMenu` 捕获位置和目标
- 用 shadcn DropdownMenu 手动定位渲染（避免与 ReactFlow 事件冲突）
- 菜单项显示对应快捷键提示（Del、Ctrl+D 等）

### 菜单内容

| 右键目标 | 菜单项 |
|---------|--------|
| 步骤节点 | 编辑、复制、上移、下移、删除 |
| 条件节点 | 编辑、交换 YES/NO、删除条件 |
| 分支步骤 | 编辑、复制、送回主流程、删除 |
| 画布空白 | 添加主流程步骤、添加条件分支 |
| Start/End | 仅导航 |

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvasContextMenu.tsx`（新建）
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`

### 验证
- 右键节点 → 菜单在鼠标位置出现
- 菜单项显示快捷键提示（Del、Ctrl+D）
- 操作行为与面板按钮一致

---

## PR 6：画布侧边编辑面板（替代右面板 Inspector）

**目标**：点击节点后在画布右侧弹出编辑面板，不再需要跳到远处的右面板

### 交互设计

参考 Dify 的做法——**不是浮动跟随节点**，而是从画布右侧滑出一个固定宽度的编辑面板，覆盖在画布上方：

```
┌────────────────────────────────────────────────────────┐
│ Toolbar                                                 │
├──────┬─────────────────────────────────┬───────────────┤
│      │                                 │               │
│ 目录  │         React Flow 画布          │  编辑面板     │
│      │                                 │  (overlay)    │
│      │  ┌──────┐    ┌──────┐          │  ┌─────────┐  │
│      │  │Step 1│───→│Step 2│          │  │Skill ▼  │  │
│      │  └──────┘    └──┬───┘          │  │输入模式▼ │  │
│      │                 ↑ 选中          │  │输出变量  │  │
│      │                                 │  │[保存]    │  │
│      │                                 │  └─────────┘  │
├──────┴─────────────────────────────────┴───────────────┤
│ 状态栏                                                  │
└────────────────────────────────────────────────────────┘
```

### 与当前右面板的区别
- 当前右面板是 grid 的第三列，占据固定空间，画布被压缩
- 新方案：编辑面板 **overlay 在画布上方**，画布保持全宽，不被压缩
- 取消选中或按 Escape → 面板滑回，画布恢复完整
- 面板内容就是 PR1 做好的单列表单

### 改动

**新建 WorkflowNodeEditPanel.tsx**
- 从画布右侧滑入的面板（`position: absolute; right: 0; top: 0; bottom: 0; width: 380px`）
- 内容：WorkflowStepCard（单列版，来自 PR1）
- 底部固定"展开完整编辑"按钮（打开 Full Detail Drawer）
- 进出动画：`transition-transform duration-200`

**WorkflowEditorPage.tsx**
- 选中节点时渲染 WorkflowNodeEditPanel（overlay 在画布区域内）
- **去掉右面板的 WorkflowNodeInspector**（PR6 后右面板只保留 DraftStatusPanel）
- 或者：保留右面板但它只显示草稿状态 + 就绪度，不再承载节点编辑

### 关键决策
- 面板用 CSS absolute 定位在画布容器内，不是 grid 第三列
- 面板宽度 380px，固定不跟随 pan/zoom
- 面板打开时画布仍可 pan/zoom/点击其他节点（面板内容切换）

### 关键文件
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeEditPanel.tsx`（新建）
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowPropertyPanel.tsx`

### 验证
- 选中节点 → 面板从右滑入，显示节点编辑表单
- 点击另一个节点 → 面板内容切换，不关闭再打开
- Escape → 面板滑出，画布恢复完整
- 面板打开时画布仍可操作（pan/zoom/拖放）
- 面板内编辑（改 Skill、改输入模式）实时生效

---

## PR 依赖与并行关系

```
PR1 (右面板单列)  ──┐
PR2 (Undo/Redo)    ──┼── 可并行
PR3 (消灭 Action)  ──┘
        │
PR4 (键盘快捷键)  ←── 软依赖 PR2（undo 按键）+ PR3（节点路由）
PR5 (右键菜单)    ←── 软依赖 PR4（复用快捷键映射）
PR6 (侧边编辑)    ←── 依赖 PR1（单列表单）+ PR3（干净画布）
```

## 不做的事

| 内容 | 原因 |
|------|------|
| 节点间拖拽连线 | 当前 workflow 是线性模型，拓扑由步骤顺序决定，支持任意连线需要后端 runtime 根本性改造 |
| 自由 DAG 图结构 | 同上，后续可作为 v2 方向 |
| 画布内直接编辑文本 | 复杂度过高，侧边面板已足够 |
| 多标签页 | 超出当前范围 |

## 验证总览

| 验证项 | 方法 |
|--------|------|
| 右面板 360/400px 无溢出 | 手动 + DevTools |
| Undo/Redo | `useWorkflowHistory.test.ts` + 手动 |
| 画布无 action 节点 + 节点自带 + 按钮 | 手动 |
| 键盘快捷键不误触 | 手动 |
| 右键菜单定位 | 手动 |
| 侧边编辑面板滑入滑出 | 手动 |
| 所有 PR 独立可 revert | 每个 PR 合入前验证 |
