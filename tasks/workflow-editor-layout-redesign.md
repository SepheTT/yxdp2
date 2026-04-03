# Workflow 编辑器布局重设计方案

> 状态：修订中（v5，基于 Codex 四轮评审修订）
> 日期：2026-03-31
> 目标页面：/skill-studio/flow 及 /skill-studio/flow/[skillId]

---

## 1. 现状问题

### 1.1 可验证的核心问题

| 问题 | 验收指标 | 当前状态 |
|------|---------|---------|
| 首屏无法看到画布 | 打开页面后无需滚动即可看到可编辑画布 | 需要滚过 Hero + 基础信息才能看到 |
| 保存/发布操作不可见 | 保存/发布按钮始终在视口内 | 藏在右栏某处，需要滚动 |
| 两套重复编辑面 | 编辑一个节点只在一个地方操作 | 画布检查器 + 下方步骤卡片两处都能编辑 |
| 目录到画布拖拽距离过大 | 从目录拖到画布的鼠标行程 < 500px | 当前从右下角到左栏中部 > 1000px |
| 新建态信息过载 | 新建时只显示必要控件 | 显示了版本管理、运行覆盖层等编辑态控件 |

### 1.2 与行业工具的差距

| 维度 | Dify / n8n / Langflow | 当前页面 |
|------|----------------------|---------|
| 画布占比 | 80%+ 视口 | ~30% 视口 |
| 节点编辑 | 点击节点 → 侧边面板 | 点击节点 → 滚动到下方 |
| 节点面板 | 左侧浮动可折叠 | 右下角固定列 |
| 保存/发布 | 顶部工具栏 | 右栏某位置 |

---

## 2. 设计原则

1. **画布即页面**：画布不是 section，画布就是页面本身
2. **一次只做一件事**：编辑态和运行态分开
3. **渐进式暴露**：新建态只展示必要控件
4. **就近操作**：编辑一个节点的所有操作在节点旁边完成
5. **核心路径不滚动**：toolbar + 画布 + 面板内的操作不需要页面级滚动（面板内部可滚动）

---

## 3. 目标布局

### 3.1 整体结构（IDE 风格）

```
┌─────────────────────────────────────────────────────────────────────┐
│ Toolbar                                                             │
│ [← 返回] [名称输入框] [版本▼] [保存] [发布] [▶运行] [⚙] [脏状态] │
├────────────┬────────────────────────────────────────┬───────────────┤
│            │                                        │               │
│  节点面板   │            React Flow 画布              │  属性面板     │
│  (可折叠)   │      (占满剩余空间，固定高度)           │  (可折叠)     │
│            │                                        │               │
│  240px     │       flex-1                           │  400px        │
│  折叠→48px │                                        │  折叠→48px   │
│            │                                        │  内部可滚动   │
│            │                                        │               │
├────────────┴────────────────────────────────────────┴───────────────┤
│ 状态栏 [步骤:5] [待补齐:2] [版本:v3] [上次运行:成功]               │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.2 Toolbar（顶部工具栏）

取代现有 Header + Hero + 基础信息卡片 + 版本发布卡片：

| 元素 | 说明 |
|------|------|
| ← 返回 | 返回 Studio，带离开保护 |
| 名称输入框 | 内联可编辑（不再是独立卡片） |
| 版本下拉 | 编辑态显示，切换前确认未保存 |
| 保存 | 保存当前草稿（有 validation error 时 disable） |
| 发布 | 发布版本（有未保存修改时 disable + 提示） |
| ▶ 运行最新发布版本 (vX) | 跳转 `/skill-run/{skillId}`，始终运行最新已发布版本。按钮文案显示"▶ 运行最新发布版本 (v3)"。当选中的不是最新已发布版本时，tooltip 提示"运行的是最新发布版本 v3，不是当前查看的版本"。无已发布版本时 disable |
| ⚙ | 设置面板（用途说明、创建范围、DSL 预览） |
| 脏状态 badge | "有未保存修改" / "已同步" |
| Beta badge | 一个小标记即可 |

### 3.3 节点面板（左侧，可折叠）

从现有右栏的"可编排子 Skill"迁移：

- 搜索框 + 一键清空
- 过滤按钮（visibility / usage）
- 可拖拽的 Skill 卡片列表
- 每个卡片显示已用次数
- 拖到画布 action 节点即可添加
- **宽度**：240px（折叠后 48px）

### 3.4 画布（中间，主区域）

- **占满 toolbar 和状态栏之间的全部空间**
- 高度固定：`calc(100vh - toolbar - statusbar)`
- 保留全部现有能力：action 节点、节点内按钮、路径聚焦、拖拽投放、minimap

### 3.5 属性面板（右侧，可折叠）

#### 编辑分层：Quick Edit + Full Detail

属性面板内部分两层，解决 360-400px 宽度承载不了完整编辑表单的问题：

**Quick Edit 层（面板内直接显示，面板内可滚动）**：

选中 Skill 节点时：
- 子 Skill 选择下拉
- 输入模式选择（prev_output / template）
- 输出变量名
- 操作按钮（复制、删除、移动等）
- 错误/警告提示
- 引用信息摘要（N 个下游依赖）
- 【展开完整编辑】按钮

选中条件节点时：
- 条件类型选择
- 条件值输入
- YES/NO 分支操作按钮
- 错误/警告提示

未选中时：
- 工作流摘要（步骤数、待补齐数、版本状态）
- 就绪度反馈列表（validation issues + warnings）

**Full Detail 层（Drawer 弹出，overlay 在属性面板上方）**：

点击【展开完整编辑】后弹出更宽的 Drawer（600px+），承载：
- 模板 textarea（完整宽度）
- 变量引用插入菜单
- 引用消费者详情列表
- 完整的引用分析

**宽度**：400px（折叠后 48px）；Full Detail Drawer 600px

### 3.6 新建态

```
┌──────────────────────────────────────────────────────────────┐
│ [← 返回] [输入workflow名称...] [个人▼] [保存]               │
│           [用途说明（可选）... ▾]                             │
├───────────┬──────────────────────────────────────────────────┤
│           │                                                  │
│ 子 Skill  │           空画布 + 引导提示                       │
│ 目录      │     "从左侧拖入子 Skill 开始编排"                │
│           │     "或点击画布中的 + 按钮添加步骤"              │
│           │                                                  │
└───────────┴──────────────────────────────────────────────────┘
```

Toolbar 第二行为可折叠的"用途说明"输入区，默认收起，点击展开 textarea。保证 `workflowIntent` 在首次保存前有入口，与现有 `createSkillVersion` 的 `clinical_intent` 参数一致。

不显示：版本选择、▶运行、⚙设置、右侧属性面板（选中节点后才出现）。

### 3.7 运行态

#### Runtime Contract

| 规则 | 说明 |
|------|------|
| ▶ 运行始终跑最新已发布版本 | 不改 run-config/run-stream API。按钮文案"▶ 运行最新发布版本 (v3)"。选中旧版本时 tooltip 提示"运行的是 v3，不是当前查看的版本"。无已发布版本时 disable。后续可增强为支持指定 version_id 运行 |
| 覆盖层按当前选中版本过滤 | 调试覆盖层用 `skill_version_id = 当前选中版本` 过滤历史 run。与 ▶ 运行可能不是同一版本——这是有意的：运行始终跑最新发布版本，覆盖层用于回看任意已发布版本的历史 run |
| 运行覆盖层按版本过滤 | 只展示 `skill_version_id = 当前选中版本的 version_id` 的 `general_runs` 记录，不只按 `skill_id` |
| 切版本后清空覆盖层 | `applyVersion` 时 `clearRunOverlay()` |
| 保存新版本后清空覆盖层 | `loadEditorData` 时 `clearRunOverlay()` |
| run trace 的 nodeId 必须与当前画布 nodeId 匹配才显示 | 不匹配的 step 在画布上不标记状态 |
| 后端 API 支持 | `listGeneralTaskAudits` 加 `skill_version_id` 过滤参数；前端 `WorkflowTraceStep` 已有 `output_key` 字段用于匹配 |

#### 交互方式（方案 B：底部弹出面板）

- Toolbar 的 ▶ 按钮旁有"调试"图标按钮
- 点击 → 底部弹出可拖拽高度的面板
- 面板内：最近运行列表 + 选中 run 的 trace summary
- 画布自动叠加 run 状态（节点 badge）
- 关闭面板 → 清空覆盖层，回到纯编辑态

---

## 4. Guardrail 迁移矩阵

所有现有保护逻辑的迁移去向：

| 现有位置 | 触发条件 | 阻断级别 | 新位置 | 新交互 |
|---------|---------|---------|--------|--------|
| Alert: unsupported workflow 版本 | 当前版本的 format 不被 beta 编辑器支持 | 阻断编辑 | Toolbar 下方 inline banner | 居中黄色横幅，画布灰化 |
| Alert: 当前版本不是 workflow | 选中了 default/deep_agent 版本 | 提示 | Toolbar 版本下拉旁 tooltip/badge | "非 workflow 版本" badge |
| Alert: 新建入口提示 | 从 Studio 带 scope/from 参数进入 | 信息 | 新建态画布空状态引导文案 | 合并到空画布提示 |
| 保存按钮 disable | validation error 存在 | 阻断保存 | Toolbar 保存按钮 disable + tooltip | 鼠标悬停显示第一条错误 |
| 发布按钮 disable | 未保存修改 / 非 workflow 版本 | 阻断发布 | Toolbar 发布按钮 disable + tooltip | 鼠标悬停显示原因 |
| 版本切换确认弹框 | 有未保存修改时切换版本 | 确认 | Toolbar 版本下拉切换时弹框 | 保持 AlertDialog |
| 离开页面确认弹框 | 有未保存修改时返回/后退 | 确认 | Toolbar 返回按钮 + popstate + beforeunload | 保持现有三路保护 |
| 删除步骤确认弹框 | 删除已配置的步骤/条件/分支 | 确认 | 画布节点内按钮 / 属性面板按钮 触发 | 保持 AlertDialog |
| 步骤移动引用检查 | 移动步骤影响下游引用 | 确认 | 画布节点内按钮 / 属性面板按钮 触发 | 保持 AlertDialog |
| 还原到已保存版本 | 有未保存修改时点还原 | 确认 | 属性面板或 Toolbar 设置内 | 保持 AlertDialog |
| 条件分支前需要主流程步骤 | 添加条件时主流程为空 | 阻断 | 画布 action 节点"加条件"按钮 disable | 保持现有 disable + 文案 |
| 草稿就绪度反馈 | validation issues / warnings | 提示 | 属性面板（未选中时）+ 状态栏 | 保持列表展示 |

---

## 5. 页面状态矩阵

| 状态 | Toolbar | 左侧节点面板 | 画布 | 右侧属性面板 | 状态栏 |
|------|---------|-------------|------|-------------|--------|
| **新建态** | 名称 + 范围 + 用途(可折叠) + 保存 | 显示 | 空画布 + 引导 | 隐藏（选中后显示） | 隐藏 |
| **编辑态（无选中）** | 完整 toolbar | 显示 | 正常画布 | 摘要 + 就绪度 | 显示 |
| **编辑态（选中 skill）** | 完整 toolbar | 显示 | 选中高亮 | Quick Edit | 显示 |
| **编辑态（选中 condition）** | 完整 toolbar | 显示 | 选中高亮 | 条件编辑 | 显示 |
| **编辑态（Full Detail）** | 完整 toolbar | 显示 | 选中高亮 | Drawer 覆盖 | 显示 |
| **运行覆盖态** | 完整 toolbar | 显示 | 叠加 run 状态 | Quick Edit + runtime 摘要 | 显示 + run 信息 |
| **unsupported 版本** | 版本下拉可切换 | 隐藏 | 灰化 + banner | 隐藏 | 隐藏 |
| **non-workflow 版本** | 版本下拉 + badge | 显示 | 空画布 + 提示 | 提示"先添加步骤" | 隐藏 |
| **左面板折叠** | 不变 | 图标条 48px | 画布变宽 | 不变 | 不变 |
| **右面板折叠** | 不变 | 不变 | 画布变宽 | 图标条 48px | 不变 |

---

## 6. 实施顺序

### PR 0：状态与组件抽离 + e2e 基础设施（不改布局）

**目的**：降低后续 PR 的风险，先把 4200 行文件拆成可独立测试的模块，并建立 e2e 测试基础设施。

内容：
1. 抽出 `WorkflowStepCard` 为独立文件（已经是独立函数，移到独立 .tsx）
2. 抽出条件编辑区为 `WorkflowConditionEditor.tsx`
3. 抽出 run overlay 状态管理为 `useWorkflowRunOverlay.ts` hook
4. 抽出 toolbar 动作为 `useWorkflowToolbarActions.ts` hook（save/publish/leave/revert）
5. 抽出 destructive confirm 管理为 `useWorkflowDestructiveConfirm.ts` hook
6. 抽出 catalog 状态为 `useWorkflowCatalog.ts` hook
7. 引入 Playwright + 基础 e2e 配置（`playwright.config.ts` + `frontend/tests/e2e/` 目录）
8. 登录策略：用 `storageState` 持久化 admin JWT token（通过 `global-setup.ts` 调用 `/api/v1/auth/login` 获取）。前置条件：e2e 环境必须设置 `INITIAL_ADMIN_PASSWORD`（非空），或使用 `AUTH_DEBUG_MODE=true` 绕过登录。`playwright.config.ts` 从 `.env.test` 或环境变量读取凭据，不硬编码
9. 测试数据策略：e2e 用例使用 API 在 `beforeAll` 中创建 workflow skill + 发布版本，`afterAll` 清理
10. 写一个 smoke test：登录 → 打开 `/skill-studio/flow` → 页面加载成功 → 画布区域可见

验证：
- `WorkflowEditorPage.tsx` 减至 ~2500 行
- 所有现有功能不变
- `npm run test:workflow` 通过
- `tsc --noEmit` 通过
- `npx playwright test` smoke test 通过

### PR 1：Toolbar + 固定布局骨架

内容：
1. 新建 `WorkflowToolbar.tsx`（名称、版本、保存/发布/运行/设置/返回/脏状态）
2. `WorkflowEditorPage.tsx` 从 `space-y-6` 改为 `h-screen flex flex-col`
3. 画布从 PageSectionCard 内改为 `flex-1` 撑满
4. 删除 Hero section（渐变背景 + 统计卡片 + Badge 堆叠）
5. Guardrail 迁移：unsupported/non-workflow alert → toolbar 内 inline 处理
6. 暂时左右面板用占位 div

验证：
- 页面打开后画布占满视口（首屏可见）
- 保存/发布按钮始终在 toolbar 可见
- 版本切换确认、离开保护仍然工作
- unsupported 版本仍然提示且阻断编辑

### PR 2：节点面板（左侧）

内容：
1. 新建 `WorkflowNodePanel.tsx`，从现有"可编排子 Skill"迁移
2. 搜索 + 过滤 + 拖拽 + 已用计数
3. 可折叠（240px ↔ 48px）
4. 删除原右栏的目录卡片

验证：
- 目录搜索、过滤、拖拽到画布功能正常
- 折叠/展开不影响画布

### PR 3：属性面板（右侧）Quick Edit 层

内容：
1. 新建 `WorkflowPropertyPanel.tsx`
2. Quick Edit：技能选择、输入模式、输出变量、操作按钮、错误/警告
3. 条件编辑：条件类型、条件值、分支操作
4. 未选中：摘要 + 就绪度反馈
5. 面板内可滚动
6. 可折叠（400px ↔ 48px）
7. 删除原"画布快捷操作" section

验证：
- 选中节点 → 面板显示 Quick Edit
- 所有操作（复制、删除、移动等）仍然工作
- 确认弹框仍然弹出
- 面板内滚动正常，页面不滚动

### PR 4：属性面板 Full Detail Drawer + 删除旧步骤编排

内容：
1. Quick Edit 中添加【展开完整编辑】按钮
2. 实现 Full Detail Drawer（600px+ overlay）
3. Drawer 内：模板 textarea、变量引用插入、引用分析详情
4. 删除原"步骤编排" section（主流程卡片 + 条件 + 分支列表）
5. 删除原"节点检查器" section

验证：
- Quick Edit 覆盖 80% 编辑操作（不需要打开 drawer）
- 模板编辑在 Drawer 中有足够空间
- 变量引用插入菜单正常
- 引用分析详情完整

### PR 5：状态栏 + 运行态分离 + 版本过滤 + 设置弹窗

内容：
1. 新建 `WorkflowStatusBar.tsx`（步骤数、待补齐、版本、上次运行）
2. 运行覆盖层改为底部弹出面板（调试按钮触发）
3. runtime contract 执行：切版本/保存后清空 overlay
4. **后端**：`audit_service.py` 的 `list_general_task_audits` 新增 `skill_version_id` 可选过滤参数
5. **后端**：`audits.py` API 路由接受 `skill_version_id` query param
6. **前端**：`api.ts` 的 `listGeneralTaskAudits` 调用传入 `skill_version_id`
7. **前端**：`useWorkflowRunOverlay` hook 用当前选中版本的 `skill_version_id` 过滤
8. **前端**：Toolbar ▶ 运行按钮文案显示"运行最新发布版本 (vX)"，无已发布版本时 disable，选中旧版本时 tooltip 提示
9. 新建 `WorkflowSettingsDialog.tsx`（用途说明、范围、DSL 预览）
10. 删除原右栏的"运行覆盖层"卡片和"结构预览"卡片

验证：
- 底部状态栏显示核心指标
- 运行面板弹出/收起不影响编辑
- 切版本后 overlay 自动清空
- **切到 v2 后只显示 v2 的历史 run，不显示 v3 的 run**
- **无已发布版本时 ▶ 运行按钮 disable；选中旧版本时 tooltip 提示**
- DSL 预览在设置弹窗中可见
- 后端单元测试覆盖 `skill_version_id` 过滤

### PR 6：新建态简化 + 收尾

内容：
1. 新建态隐藏版本下拉、▶运行、⚙设置、右侧属性面板
2. 空画布引导提示
3. 删除剩余冗余代码
4. 最小响应式：≤1280px 自动折叠左面板、≤1024px 自动折叠右面板

验证：
- 新建态只显示名称 + 范围 + 用途(可折叠) + 保存 + 目录 + 画布
- 用途说明默认收起，点击可展开 textarea
- 首次添加步骤后属性面板自动出现
- 小屏面板自动折叠

---

## 7. 验收清单

### 功能回归（每个 PR 必须过）

| 场景 | 验证方法 |
|------|---------|
| 新建 workflow → 添加步骤 → 保存 → 跳转编辑页 | 手动 |
| 编辑 workflow → 修改步骤 → 保存版本 | 手动 |
| 发布 workflow 版本 | 手动 |
| 版本切换（有未保存修改） | 手动 |
| 离开页面（有未保存修改） | 手动 |
| 浏览器后退（有未保存修改） | 手动 |
| 删除已配置步骤 → 确认弹框 | 手动 |
| 移动步骤影响下游引用 → 确认弹框 | 手动 |
| 条件分支添加/删除/交换 | 手动 |
| 画布拖拽添加子 Skill | 手动 |
| 画布 action 节点点击添加 | 手动 |
| 画布路径聚焦 | 手动 |
| unsupported 版本提示 | 手动 |
| non-workflow 版本切换 | 手动 |
| 还原到已保存版本 | 手动 |

### 自动化测试

**纯逻辑测试（已有）**：

| 文件 | 覆盖内容 | 执行方式 |
|------|---------|---------|
| `workflow-definition.test.ts` | DSL parse/build round-trip | `npm run test:workflow` |
| `workflow-canvas-focus.test.ts` | 路径聚焦逻辑 | `npm run test:workflow` |
| `workflow-reference-analysis.test.ts` | 引用分析 | `npm run test:workflow` |
| `skill-studio-navigation.test.ts` | 导航 helper | `npm run test:workflow` |

**页面级 e2e 测试（PR 0 引入 Playwright，PR 1 起每 PR 补）**：

| 用例 | PR | 说明 |
|------|---|------|
| 打开 flow 编辑器 → 画布在首屏可见 | PR 1 | 验证核心布局变更 |
| toolbar 保存/发布按钮可见且可交互 | PR 1 | 验证 toolbar 功能 |
| 左面板搜索 → 拖拽到画布 → 步骤创建 | PR 2 | 验证拖拽链路 |
| 选中节点 → 右面板显示 Quick Edit | PR 3 | 验证属性面板 |
| Quick Edit → 展开 Full Detail Drawer | PR 4 | 验证分层编辑 |
| 有未保存修改 → 切版本 → 确认弹框 | PR 1 | 验证 guardrail 迁移 |
| 有未保存修改 → 点返回 → 确认弹框 | PR 1 | 验证离开保护 |

### 回滚方案

不做 feature flag，但保证每个 PR 可独立 revert：

| 阶段 | 回滚操作 | 效果 |
|------|---------|------|
| PR 0 出问题 | `git revert PR0` | 回到原始 4200 行单文件（功能完全不变） |
| PR 1 出问题 | `git revert PR1` | 回到 PR 0 状态（抽离后的旧布局） |
| PR 2-6 出问题 | `git revert 该 PR` | 回到上一个 PR 的稳定状态 |

**关键保证**：PR 0 纯抽离不改布局，所以即使后续所有 PR 都 revert，系统也回到一个更干净的旧布局版本。

---

## 8. 不做的事情

| 内容 | 原因 |
|------|------|
| Feature flag 切换新旧编辑器 | 内部工具用户量小，直接替换 |
| 画布内直接编辑节点属性 | 交互复杂度过高，属性面板已足够 |
| 多标签页 | 超出范围 |
| 完整运行模式（调试模式） | 先用底部弹出面板 |
| 键盘快捷键体系 | 后续再补 |
| 触屏拖拽适配 | 桌面端优先，后续再补 |

---

## 9. 响应式断点

| 视口宽度 | 布局行为 |
|---------|---------|
| ≥1440px | 三栏全部展开（240 + flex + 400） |
| 1280-1439px | 三栏全部展开，属性面板缩至 360px |
| 1024-1279px | 左面板自动折叠 |
| <1024px | 左右面板都折叠；Toolbar 折叠为汉堡菜单 |
| <768px | 不做适配（提示"请在桌面端使用 workflow 编辑器"） |
