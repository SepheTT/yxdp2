# Workflow 编辑器 UX 改造方案（v4）

> 状态：建议采用
> 日期：2026-03-31
> 基线：吸收 v2 与 v3 评审结论后的执行版
> 范围：右侧诊断栏稳定化 + 单列表单 + Undo/Redo + 画布内 Quick Edit Overlay + 节点卡片 `+` 按钮 + 节点间插入 chip + 快捷键/右键菜单 + 测试加固

---

## 1. 方案结论

本版采用以下取舍：

1. **采用 v3 的空间与职责重组**
   - 右侧栏定位为“诊断栏”，不再是重型编辑器
   - 节点高频编辑移到画布内 overlay

2. **不采用 v3 的 command bus**
   - 继续复用现有 `useWorkflowEditorActions.ts`
   - 在其上补 `onBeforeMutate` / `onBeforeDebouncedMutate`
   - 快捷键、右键菜单、按钮入口直接调用已有 actions

3. **采用 v3 的 Action 节点轻量化方向，但补回用户明确要求**
   - 节点卡片右下角增加 `+` 按钮
   - 节点间保留 compact insert chip / edge affordance，作为拖放目标
   - 空态 / 末尾继续保留 terminal insert card

4. **PR1 与 PR2 可并行**
   - PR1：Undo/Redo
   - PR2：右侧单列化 + 诊断栏瘦身

---

## 2. 目标与约束

### 目标

1. 解决右侧编辑区在 360px~400px 下的拥挤与溢出
2. 提供可用且边界明确的 Undo/Redo
3. 把节点高频编辑从远端右栏挪到画布旁边
4. 减少 action 占位节点带来的视觉噪音，但不降低插入/拖放成功率
5. 为快捷键和右键菜单提供统一复用入口，避免行为分叉

### 约束

- 不改后端 workflow DSL / runtime
- 不支持自由连线 / 任意 DAG
- 不更换 `@xyflow/react` 画布底座
- 不让 toolbar 顶部输入框的原生编辑 undo 被 workflow undo 劫持

---

## 3. 总体结构

编辑器稳定为三栏：

1. **左侧目录栏**
   - catalog 搜索、过滤、拖拽来源、目标分支切换

2. **中间画布**
   - 拓扑展示
   - 节点选中
   - 插入 affordance
   - Quick Edit Overlay
   - 拖拽布局

3. **右侧诊断栏**
   - `WorkflowDraftStatusPanel`
   - 节点索引 / 待补齐导航
   - 上下文路径
   - 运行覆盖层摘要
   - 当前选中节点摘要

### 明确不再放在右侧栏里的内容

- `WorkflowStepCard` 完整编辑表单
- `WorkflowConditionEditor` 完整编辑表单

这些内容改由画布内 `WorkflowNodeEditPanel` 承载。

---

## 4. 实施方案

## PR 1：Undo/Redo 系统

### 目标

任何 workflow 结构操作都可撤销，且不污染顶部元数据输入框的原生 undo。

### 实现方式

以 [workflow-undo-redo-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/workflow-undo-redo-plan.md) 为详细实现附件，执行时以该文档的快照栈方案为准，不再引入 command bus。

### 采用的具体策略

- 新建 `useWorkflowHistory.ts`
- 快照只包含：
  - `steps`
  - `conditionDraft`
- 不包含：
  - `skillName`
  - `workflowIntent`
  - 画布拖拽位置
  - runtime overlay 选择态
- 历史上限 50
- `updateStep` / `updateBranchStep` / `updateCondition` 用 400ms~500ms debounce 合并快照
- 取消 destructive confirm 不入栈
- 真正执行 destructive mutation 时才入栈

### 集成点

- 在 `WorkflowEditorPage.tsx` 用 `useWorkflowHistory` 接管 `steps` / `conditionDraft`
- 在 `useWorkflowEditorActions.ts` 增加：
  - `onBeforeMutate`
  - `onBeforeDebouncedMutate`
- 所有 mutation action 在真正改状态前调用对应 hook
- `applyVersion` / `loadEditorData` / 保存成功后执行 `resetHistory`

### 快捷键边界

- `Ctrl/Cmd + Z`
- `Ctrl/Cmd + Shift + Z`

仅在“画布区或 Quick Edit Overlay 焦点域内”生效。

以下情况不触发 workflow undo：

- toolbar 输入框
- 顶部用途说明 textarea
- dialog / drawer / dropdown / select 打开时
- IME 组合输入中

### 验证

- 添加 / 删除 / 复制 / 移动 / 清空 / 分支迁移都可撤销重做
- 模板 textarea 快速输入只产生一条快照
- 保存后 `canUndo=false`
- 切版本后 history 清空

---

## PR 2：单列表单 + 右侧诊断栏瘦身

### 目标

先解决“窄栏塞大表单”的即时问题，同时为后续 overlay 复用表单做准备。

### 改动

#### `WorkflowStepCard.tsx`

- `CardContent` 改为纯单列布局
- 所有按钮从横向铺开改为：
  - 常用按钮：插入、复制、删除
  - 更多菜单：清空、上移、下移、送到 YES/NO、送回主流程、送到另一分支
- `headerActions` 改为结构化数据：

```ts
type WorkflowCardActionItem = {
  key: string;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  tone?: "default" | "danger";
};
```

- 新增 `overflowActions?: WorkflowCardActionItem[]`
- 删除基于 `ReactNode` 直接塞按钮的做法

#### `WorkflowConditionEditor.tsx`

- 纵向布局
- 保留主操作：
  - YES 加一步
  - NO 加一步
- 交换、复制、清空、删除收进更多菜单

#### `WorkflowNodeInspector.tsx`

- 移除重型表单内容
- 只保留 diagnostics / navigation / runtime summary
- 节点索引、上下文路径默认折叠

### 验证

- 360px / 400px 下无横向滚动
- 长 skill 名称 + badge + 运行摘要并存不破版
- 更多菜单中的动作覆盖原有所有行为

---

## PR 3：画布内 Quick Edit Overlay

### 目标

把高频编辑放到用户当前视野附近，但不牺牲右侧诊断能力。

### 交互设计

参考 v2 中较完整的 overlay 规格，采用固定侧滑面板：

- 面板挂在画布容器内
- `position: absolute; right: 0; top: 0; bottom: 0; width: 380px`
- 不跟随 pan/zoom
- 通过 `transform: translateX(...)` 做进出动画
- 动画时长 `duration-200`

### 面板内容

- step / branch-step：渲染单列版 `WorkflowStepCard`
- condition：渲染单列版 `WorkflowConditionEditor`
- Start / End：
  - 不渲染完整表单
  - 显示轻提示卡
  - 提供少量导航/添加动作

### 交互规则

- 选中节点时打开
- 点击另一个节点时直接切换内容，不先关闭再打开
- `Escape`：
  - 若 overlay 打开，先关闭 overlay
  - 若 overlay 已关闭，再清除选中
- overlay 打开时：
  - 画布仍可 pan/zoom
  - 仍可点击其他节点切换编辑对象
  - overlay 区域自身正常接收 pointer events
  - 不需要把画布整体设置为 `pointer-events: none`

### 与右侧栏的分工

- overlay：编辑
- 右侧栏：状态、诊断、导航、运行摘要

### 验证

- 选中节点后侧滑进入
- 切换节点时无闪烁
- Escape 关闭
- Start / End 点击后不出现错误空表单

---

## PR 4：Action 节点轻量化

### 目标

减少大块 action 占位节点，但保留足够的插入命中率与拖放可发现性。

### 三层插入入口

#### 1. 节点卡片上的 `+` 按钮

满足用户明确要求：

- `FlowNodeCard` 右下角加一个小 `+` 按钮
- 行为：
  - Start：插入第一个主流程步骤
  - main-step：在该节点后插入主流程步骤
  - branch-step：在该节点后插入当前分支步骤
  - condition：分别显示 YES / NO 两个小入口，或点击后弹小菜单选分支
  - End：不显示

#### 2. 节点间 compact insert chip

作为拖放目标保留：

- 显示在两节点之间
- 命中区不小于 32px~40px
- 支持点击插入
- 支持 catalog skill 拖放

#### 3. terminal insert card

以下场景保留完整 terminal card：

- 空工作流
- 空分支
- 主流程末尾

### 结果

- 视觉噪音显著下降
- 用户点击插入有明确入口
- catalog 拖放仍有稳定目标

### 验证

- 节点卡 `+` 点击插入正确
- 节点间 chip 点击插入正确
- catalog 拖放到 chip 正确
- 空态 / 末尾 terminal card 正常

---

## PR 5：键盘快捷键 + 右键菜单

### 目标

为已有 actions 补交互入口，而不是新增第二套逻辑。

### 快捷键

- `Delete / Backspace`：删除当前节点
- `Escape`：关闭 overlay 或取消选中
- `Tab / Shift+Tab`：在 inspectable nodes 中循环
- `Ctrl/Cmd + D`：复制当前步骤

### 实现方式

- `WorkflowCanvas.tsx` 接收辅助 props：
  - `onDeleteSelectedNode`
  - `onDuplicateSelectedNode`
  - `onDeselectAll`
  - `onCycleSelectedNode`
- `WorkflowEditorPage.tsx` 根据 `selectedCanvasTarget.kind` 路由到现有 `useWorkflowEditorActions` 返回的函数
- 新增 `resolveActionForNode(selectedCanvasTarget, actionType)` 作为路由辅助函数

### 右键菜单

- 新建 `WorkflowCanvasContextMenu.tsx`
- `onNodeContextMenu` / `onPaneContextMenu` 捕获目标与坐标
- 菜单项直接调用现有 actions
- 菜单项显示快捷键提示

### 关键规则

- 快捷键和右键菜单不得各自维护独立 mutation
- destructive action 继续复用现有 confirm 流
- 空白处右键菜单只提供添加主流程步骤 / 添加条件分支

### 验证

- 按钮、快捷键、右键菜单三处行为一致
- input/textarea/select 聚焦时不误触快捷键
- 右键菜单定位正确

---

## PR 6：测试与回归加固

### 单测

- `useWorkflowHistory.ts`
  - push / undo / redo
  - future 清空
  - maxHistory 截断
  - debounce 合并
  - resetHistory

### 组件/逻辑测试

- `resolveActionForNode`
- `WorkflowStepCard` `overflowActions`
- overlay open / close 状态机

### E2E

- 右栏 360px / 400px 无溢出
- 节点选中后 overlay 打开
- 切换节点 overlay 内容切换
- Undo / Redo
- 节点卡 `+` 插入
- 节点间 chip 插入
- catalog 拖放到 chip
- 快捷键 focus guard
- 右键菜单操作

### 手工验证矩阵

- 320 / 360 / 400 / 768 / 1440 宽度
- 长 skill 名称
- yes/no 双分支
- runtime overlay 打开时编辑器行为
- Start / End 选中

---

## 5. PR 依赖关系

```text
PR1 Undo/Redo 基础设施 ──┐
PR2 单列表单 + 诊断栏瘦身 ─┼── 可并行
                        └─────────────┐
PR3 Quick Edit Overlay  ←─────────────┘
PR4 Action 轻量化       ←── 依赖 PR2/PR3
PR5 快捷键 + 右键菜单   ←── 依赖 PR1 + PR4
PR6 测试与回归加固      ←── 依赖 PR1~PR5
```

---

## 6. 关键文件

### 新建

- `frontend/src/components/skill-editor/workflow-mode/useWorkflowHistory.ts`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeEditPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvasContextMenu.tsx`

### 重点修改

- `frontend/src/components/skill-editor/workflow-mode/useWorkflowEditorActions.ts`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeInspector.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStepCard.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowConditionEditor.tsx`

---

## 7. 最终验收标准

1. 右侧栏在窄宽度下不再破版
2. 右侧栏不再承载完整编辑表单
3. 节点选中后用户可在画布旁直接编辑
4. 节点后插入同时具备：
   - 卡片 `+` 按钮
   - 节点间 chip
   - 末尾 terminal card
5. Undo/Redo 可覆盖所有 workflow 结构操作
6. 按钮 / 右键菜单 / 快捷键行为一致
7. 改造后不引入新的高频回归点

---

## 8. 相比 v3 的明确修正

1. 删除 `useWorkflowCommandBus.ts` 方案
2. 回到现有 `useWorkflowEditorActions.ts` 增量增强
3. PR1 / PR2 改为并行
4. 补回节点卡片上的 `+` 按钮
5. `headerActions` 改为结构化 `overflowActions`
6. Undo/Redo 明确引用详细附件
7. Overlay 补全定位 / 宽度 / 动画 / Start-End 行为规格
