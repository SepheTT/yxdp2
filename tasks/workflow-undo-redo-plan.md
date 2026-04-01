# Workflow 编辑器 Undo/Redo 方案

> 状态：待评审
> 日期：2026-03-31

---

## 1. 现状问题

当前 workflow 编辑器没有撤销/重做能力。用户误操作（删除步骤、移动节点、清空分支等）后只能手动重建，或者切回已保存版本丢失全部修改。现有 destructive confirm 弹框只防误点，不防"确认后又后悔"。

---

## 2. 方案：状态快照栈

### 为什么选快照而不是 Command Pattern

| 维度 | 快照栈 | Command Pattern |
|------|--------|----------------|
| 实现复杂度 | 低——只需拷贝 `{steps, conditionDraft}` | 高——每种操作都要写 execute + undo |
| 新增操作时 | 零改动 | 必须写新 command 的反向逻辑 |
| 内存开销 | workflow 通常 <10 步，每个快照 <5KB，50 步历史 <250KB | 更省，但差距可忽略 |
| 正确性风险 | 快照 = ground truth，不可能漂移 | undo 逻辑如果有 bug 会导致状态不一致 |

结论：快照栈对当前规模最合适。

### 核心数据结构

```typescript
type WorkflowSnapshot = {
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
};

type WorkflowHistory = {
  past: WorkflowSnapshot[];     // 从旧到新
  present: WorkflowSnapshot;    // 当前状态
  future: WorkflowSnapshot[];   // redo 栈
};
```

### Hook 接口

```typescript
// useWorkflowHistory.ts
function useWorkflowHistory(options: {
  maxHistory?: number;  // 默认 50
}): {
  // 当前状态
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;

  // 替代原来的 setSteps / setConditionDraft
  updateDraft: (next: {
    steps: WorkflowStepDraft[];
    conditionDraft: WorkflowConditionDraft | null;
  }) => void;

  // undo/redo
  undo: () => void;
  redo: () => void;
  canUndo: boolean;
  canRedo: boolean;
  undoCount: number;

  // 重置历史（切版本/保存后调用）
  resetHistory: (snapshot: WorkflowSnapshot) => void;
};
```

---

## 3. 集成方式

### 3.1 替换 WorkflowEditorPage 中的 state

**Before（当前）：**
```typescript
const [steps, setSteps] = useState<WorkflowStepDraft[]>([]);
const [conditionDraft, setConditionDraft] = useState<WorkflowConditionDraft | null>(null);
```

**After：**
```typescript
const {
  steps,
  conditionDraft,
  updateDraft,
  undo,
  redo,
  canUndo,
  canRedo,
  undoCount,
  resetHistory,
} = useWorkflowHistory({ maxHistory: 50 });
```

### 3.2 改造 useWorkflowEditorActions

当前所有修改 steps/conditionDraft 的操作（addStep、removeStep、moveStep、updateStep 等）都通过 `setSteps` 和 `setConditionDraft` 改状态。改为调用 `updateDraft({ steps: newSteps, conditionDraft: newCondition })`。

注意：`updateDraft` 接受完整的 `{steps, conditionDraft}` 对象，不是 setter 函数。所以 `setSteps(prev => [...prev, newStep])` 这类用法需要改为先计算新值再传入。

### 3.3 需要调用 resetHistory 的时机

| 时机 | 说明 |
|------|------|
| `applyVersion(version)` | 切换版本后，历史归零 |
| `loadEditorData()` 完成后 | 保存/加载后，以新状态为基线 |
| 新建态初始化 | 初始状态即 present |

### 3.4 Toolbar 集成

在 `WorkflowToolbar` 中添加两个按钮：

```
[← 返回] [名称] [版本▼] [↩ 撤销] [↪ 重做] [保存] [发布] [▶运行] [调试] [⚙]
```

- 撤销：`disabled={!canUndo}`，onClick 调 `undo()`
- 重做：`disabled={!canRedo}`，onClick 调 `redo()`
- Tooltip 显示 "撤销 (Ctrl+Z)" / "重做 (Ctrl+Shift+Z)"

### 3.5 键盘快捷键

在 `useWorkflowHistory` 或独立 hook 中注册：

```typescript
useEffect(() => {
  const handler = (e: KeyboardEvent) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "z") {
      e.preventDefault();
      if (e.shiftKey) {
        redo();
      } else {
        undo();
      }
    }
  };
  window.addEventListener("keydown", handler);
  return () => window.removeEventListener("keydown", handler);
}, [undo, redo]);
```

### 3.6 状态栏显示

在 `WorkflowStatusBar` 中可选显示"可撤销 N 步"：

```
[步骤:3] [就绪度:完整] [版本:v2] [可撤销:5步]
```

---

## 4. 快照粒度

**每次 `updateDraft` 调用 = 一个快照点。** 具体对应：

| 用户操作 | 快照 |
|---------|------|
| 添加步骤 | ✅ |
| 删除步骤 | ✅ |
| 移动步骤 | ✅ |
| 复制步骤 | ✅ |
| 清空步骤配置 | ✅ |
| 添加/删除条件分支 | ✅ |
| 交换 YES/NO | ✅ |
| 清空分支 | ✅ |
| 修改步骤字段（skillId、inputMode、outputKey） | ✅ |
| 修改输入模板（textarea 每次 onChange） | ⚠️ 需要 debounce |
| 修改条件类型/条件值 | ⚠️ 需要 debounce |

**textarea 和 input 的去抖**：模板编辑和条件值输入不应该每次按键都推快照。两种方案：
- **方案 A**：在 `updateDraft` 内部做 300ms debounce（简单但粗暴）
- **方案 B**：区分"结构变化"和"字段编辑"，只对字段编辑做 debounce（更精确）

推荐方案 B：给 `updateDraft` 加一个 `debounce?: boolean` 参数。结构操作（add/delete/move）直接推快照；字段编辑（template/conditionValue）用 debounce 推快照。

---

## 5. 不做的事

| 内容 | 原因 |
|------|------|
| skillName / workflowIntent 的 undo | 这是元数据，不是 workflow 结构，单独管理 |
| canvas 节点拖拽位置的 undo | 画布拖拽只影响展示，不影响 workflow 定义 |
| 跨版本 undo | 切版本后历史清空，这是合理的 |
| 持久化 history 到 localStorage | 过度设计，刷新页面重置即可 |

---

## 6. 实施顺序

### PR 1：useWorkflowHistory hook（纯逻辑，不改 UI）

1. 新建 `useWorkflowHistory.ts`
2. 实现 past/present/future 栈、undo/redo/resetHistory
3. 实现 debounce 参数
4. 单元测试覆盖：push/undo/redo/maxHistory 截断/resetHistory/debounce

### PR 2：集成到 WorkflowEditorPage + Toolbar

1. 替换 `setSteps`/`setConditionDraft` 为 `updateDraft`
2. 改造 `useWorkflowEditorActions` 的所有修改函数
3. `applyVersion` 和 `loadEditorData` 调用 `resetHistory`
4. Toolbar 加撤销/重做按钮
5. 注册 Ctrl+Z / Ctrl+Shift+Z 快捷键
6. StatusBar 显示 undoCount

### PR 3：补 e2e 测试

1. 添加步骤 → 撤销 → 步骤消失
2. 撤销 → 重做 → 步骤恢复
3. 保存后 → 撤销按钮 disabled

---

## 7. 验收标准

| 场景 | 预期 |
|------|------|
| 添加步骤后 Ctrl+Z | 步骤消失，画布更新 |
| Ctrl+Z 后 Ctrl+Shift+Z | 步骤恢复 |
| 删除步骤后 Ctrl+Z | 步骤恢复（包括 skillId、inputMode 等全部字段） |
| 移动步骤后 Ctrl+Z | 步骤回到原位 |
| 连续 undo 到底 | 撤销按钮 disable，不报错 |
| 中间 undo 后做新操作 | future 栈清空（标准 undo 行为） |
| 切换版本 | 历史清空，undo 不可用 |
| 保存版本 | 历史清空，以新版本为基线 |
| 模板 textarea 快速输入 | 不会产生逐字符快照，debounce 后推一个 |
