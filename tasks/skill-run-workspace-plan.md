# Skill 工作台 Plan (v5)

> v5 修正 v4 的 4 个 P1：sidebar 假设、组件抽取层级、tool_call_id 映射算法、API 错误契约。

## 背景

现有 `/skills/[skillId]/run` 页面具备 pinned session、结构化输入、artifact 面板等后端能力，但前端交互体验远不如 Chat（无流式渲染、无文件上传、无 Plate 编辑）。目标是让 skill 工作台获得与 Chat 同等的交互体验。

---

## 一、当前结构基线

### 全局布局层级

```
layout.tsx → ClientLayout (client-layout.tsx)
  ├─ /login → 无 SidebarLayout
  └─ 所有其他路由 → SidebarLayout（全局 app sidebar）
      └─ (reviewer)/chat/layout.tsx → ChatLayout（chat 会话列表 sidebar）
          └─ [sessionId]/page.tsx → ChatSessionPage → ChatView
```

**关键事实**：
- **所有登录后路由都被全局 `SidebarLayout`（app sidebar）包裹**，包括现有的 `/skills/[skillId]/run`
- Chat 的会话列表 sidebar 是额外的 `ChatLayout`，只作用于 `(reviewer)/chat/*` 路由
- `/skill-run/[skillId]` 如果放在全局路由下，会有全局 app sidebar 但没有 chat 会话列表

### ChatView 的实际边界

`ChatView` 是 `chat/[sessionId]/page.tsx` 中的**内层函数组件**（约 line 187），接收 props，不自己加载数据：

```tsx
function ChatView({
  sessionId,                        // string
  session,                          // ChatSession
  initialMessages,                  // Message[]
  initialRunProgressByToolCall,     // Record<string, RunProgressState>
  models,                           // ChatModel[]
  skills,                           // SkillItem[]
  onSessionUpdate,                  // (s: ChatSession) => void
})
```

外层 `ChatSessionPage`（约 line 93）负责：从 URL 取 sessionId → 加载 session/messages/models/skills → 传给 ChatView。

### tool_call 消息的实际数据

- `tool_call` 消息的 **content = `""`（空字符串）**
- 参数存在 `tool_args_json` 列
- `tool_call_id` 存在 `chat_messages.tool_call_id` 列
- `general_runs` 表**没有 `tool_call_id` 列**

### 现有匹配逻辑

`chat.py` 中已有两个函数：
- `_list_session_run_skill_tool_calls(conn, session_id)` (line 172)：列出 session 内所有 `run_skill` 的 tool_call
- `_match_session_tool_calls_to_runs(tool_calls, runs)` (line 242)：按 `created_at` 时间序贪心匹配 tool_call → run

---

## 二、设计决策（冻结）

### D1: Sidebar 处理

`/skill-run/[skillId]` 放在全局路由下：
- **保留全局 app sidebar**（导航菜单）— 用户可以从 sidebar 导航到其他页面
- **没有 chat 会话列表 sidebar** — 不走 `(reviewer)/chat/layout.tsx`

这是**已有行为**（和 `/skills/[skillId]/run` 一样），不需要额外处理。

### D2: 组件抽取层级

**抽取内层 `ChatView`**（不是外层 `ChatSessionPage`）。

理由：ChatView 接收 props、不自己加载数据、不管理路由——这正是一个可复用的交互组件。ChatSessionPage 是路由容器，不适合跨页面复用。

```
/chat/[sessionId]/page.tsx (路由容器)
  └─ ChatView (共享交互组件) → 搬到 components/chat/ChatView.tsx

/skill-run/[skillId]/page.tsx (路由容器)
  └─ ChatView (同一组件，不同 props)
```

### D3: 文件上传范围

本 Plan 只复用现有 `ChatInputArea` 的**文件选择按钮上传**。拖拽/粘贴为独立增强，不在范围内。

### D4: API 错误契约

- 非法 scope 值 → **一律降级为 `scope=session`**（不返回 400）
- 非 pinned session 传 scope=skill → **一律降级为 `scope=session`**
- session 不属于当前用户 → **403**

理由：降级比报错更友好，前端不需要做额外错误处理。

### D5: tool_call_id 映射

**复用现有 `_list_session_run_skill_tool_calls` + `_match_session_tool_calls_to_runs` 算法**，不自己写 SQL JOIN。

理由：
- 这两个函数已经在生产环境验证过
- 基于时间序贪心匹配，不依赖 content 字段
- 匹配不到时返回 null，前端隐藏 [定位] 按钮

---

## 三、页面设计

### 3.1 路由

`/skill-run/[skillId]`（全局路由下，有 app sidebar，无 chat 会话列表）

### 3.2 布局

```
┌─ app sidebar ─┬──────────────────────────────────────────┐
│               │ SkillRunBar（skill 名称 + 操作按钮）       │
│  全局导航     ├──────────────────────────────────────────┤
│               │ StructuredInputBar（可折叠，有字段时显示） │
│               ├──────────────────────────────────────────┤
│               │                                          │
│               │  ChatView 消息区 + 输入框                 │
│               │                                          │
│               ├──────────────────────────────────────────┤
│               │                    Artifact / RunHistory  │
└───────────────┴──────────────────────────────────────────┘
```

### 3.3 SkillRunBar

**数据来源**：`getSkillRunConfig(skillId)` 返回的字段。

```tsx
interface SkillRunBarProps {
  skillName: string;
  clinicalIntent?: string;     // 副标题，为空不显示
  runtimeMode?: string;        // badge
  onOpenRunHistory: () => void;
  onNewChat: () => void;
}
```

### 3.4 StructuredInputBar

复用现有 `FormPreview` 组件，外层容器可折叠。

**状态流（冻结，必须完整保留现有行为）**：

1. **首次加载**：按 `getSkillRunConfig` 返回的 `input_schema` 生成默认值（遍历 fields，取 `defaultValue`）
2. **历史恢复**：如果 `session.pinned_inputs_json` 存在且可解析，用解析结果覆盖默认值
3. **发送拦截**：必填字段（`field.required=true`）缺失时，前端阻止发送并 toast 提示"请先填写必填项：xxx"
4. **随消息发送**：值通过 `pinnedInputs` prop 传给 ChatView，ChatView 在 `experimental_prepareRequestBody` 中附加到 request body
5. **"重新开始"后**：重置回 schema 默认值，不继承旧 session 已填内容

**UI**：
- 有 input_schema 字段时显示，否则不渲染
- 可折叠：展开显示表单，收起显示摘要（"N 个字段已填写"）

---

## 四、ChatView 抽取

### Phase 1A：纯搬移

将 `ChatView` 函数组件从 `chat/[sessionId]/page.tsx` **原样搬到** `components/chat/ChatView.tsx`。

**操作**：
1. 将 `function ChatView({...})` 及其内部的所有 hooks、handlers、JSX 剪切到新文件
2. 补上 import
3. page.tsx 中 `import { ChatView } from "@/components/chat/ChatView"` 替代原来的本地定义
4. 同时移动 ChatView 依赖的本文件内辅助函数/组件（如果有的话）

**验收标准**：
- **行为等价**：ChatView.tsx 与原 page.tsx 中的 ChatView 函数逻辑完全一致，无条件分支变更
- 允许的差异：import 路径调整、辅助函数/类型的文件归属变化
- `/chat/[sessionId]` 完整回归通过

### Phase 1B：新增 props

在 ChatView 已有 7 个 props 基础上增加：

```tsx
interface ChatViewProps {
  // ... 已有 7 个 props 不变
  pinnedInputs?: Record<string, string>;     // 非空时随消息发送
  submitBlockedReason?: string | null;       // 非空时阻止发送并 toast 提示
  onRunHistoryOpen?: () => void;             // 非空时显示"执行记录"入口
}
```

**行为规则**：
- `models` 为空数组 → 模型切换 UI 不渲染（ChatView 默认可承载模型切换，skill 工作台场景传 `[]` 禁用）
- `skills` 为空数组 → skill 选择 UI 不渲染（同上）
- `pinnedInputs` 非空 → 在 `experimental_prepareRequestBody` 中附加到请求 body
- `submitBlockedReason` 非空 → `wrappedHandleSubmit` 和 Enter 快捷键提交都先检查此值，有值则 `toast.error(reason)` + `preventDefault()`，不发送请求。ChatInputArea 的提交按钮同步置灰
- `onRunHistoryOpen` 非空 → 消息区顶部或输入框附近显示"执行记录"按钮

**提交拦截在 Skill 工作台中的使用方式**：

```tsx
// /skill-run/[skillId]/page.tsx
const submitBlockedReason = useMemo(() => {
  const missing = fields.filter(f => f.required && !(formValues[f.key] || "").trim());
  if (missing.length === 0) return null;
  return `请先填写必填项：${missing.map(f => f.label || f.key).join("、")}`;
}, [fields, formValues]);

<ChatView
  ...
  pinnedInputs={formValues}
  submitBlockedReason={submitBlockedReason}
/>
```

普通 Chat 不传 `submitBlockedReason`（默认 null/undefined），行为不变。

---

## 五、执行记录

### 5.1 API

```
GET /api/v1/chat/sessions/{session_id}/runs?scope=session|skill&limit=50
```

**权限**：session 不属于当前用户 → 403。

**scope 行为**（冻结，无"或"）：
- `scope=session`（默认）：查当前 session 内的 runs
- `scope=skill`：当 session 是 `pinned_skill` 类型时，查该用户 + 该 skill 的所有 pinned sessions（含 archived）的 runs。**非 pinned session 传 scope=skill 时降级为 scope=session**
- **非法 scope 值降级为 scope=session**

**查询边界**：
- scope=skill 时最多查最近 20 个 pinned sessions
- 默认 limit=50，最大 200
- scope=skill 被截断时，响应增加 `truncated: true` 字段

**正式响应 schema**：

```json
{
  "runs": [
    {
      "run_id": "string",                    // 必填
      "skill_name": "string",                // 必填（fallback 到 skills 表）
      "status": "success|error|running",     // 必填
      "duration_ms": 45000,                  // 可 null（运行中或异常）
      "error_text": "string",               // 可 null（成功时为 null）
      "created_at": "ISO8601",              // 必填
      "session_id": "string",               // 必填（run 所属 session）
      "tool_call_id": "string",             // 可 null（匹配不到时为 null）
      "artifacts": [                         // 可为空数组
        {
          "filename": "string",              // 必填
          "size_bytes": 12000,               // 可 null
          "downloadable": true               // 必填（磁盘文件是否存在）
        }
      ]
    }
  ],
  "truncated": false                         // scope=skill 被截断时为 true
}
```

### 5.2 tool_call_id 映射算法（冻结）

**原则：以 run 为主返回，best-effort 附加 tool_call_id。** 未匹配到 tool_call_id 的 run 仍然出现在结果中，`tool_call_id = null`。

复用现有匹配函数构建 run_id → tool_call_id 映射表，然后遍历全部 runs：

```python
def get_session_runs(conn, session_id, scope, user_id, skill_id=None, limit=50):
    # 1. 确定 session_id 列表 + session cap 截断检测
    sessions_truncated = False
    if scope == "skill" and skill_id:
        # 查 max_sessions + 1 条来检测是否被截断
        all_sids = _get_user_skill_pinned_sessions(conn, user_id, skill_id, max_count=21)
        sessions_truncated = len(all_sids) > 20
        session_ids = all_sids[:20]
    else:
        session_ids = [session_id]

    results = []
    for sid in session_ids:
        # 2. 获取全部 runs（以 run 为主）
        runs = _fetch_runs_for_session(conn, sid)
        if not runs:
            continue

        # 3. best-effort 构建 run_id → tool_call_id 映射
        run_to_tcid: dict[str, str] = {}
        try:
            tool_calls = _list_session_run_skill_tool_calls(conn, sid)
            matches = _match_session_tool_calls_to_runs(tool_calls, runs)
            for tc, matched_run in matches:
                if matched_run and tc.get("tool_call_id"):
                    run_to_tcid[matched_run["run_id"]] = tc["tool_call_id"]
        except Exception:
            pass  # 映射失败不影响 run 列表返回

        # 4. 遍历全部 runs 组装返回
        for run in runs:
            artifacts = _parse_artifacts(run)
            results.append({
                "run_id": run["run_id"],
                "skill_name": _get_skill_name(run),
                "status": run["status"],
                "duration_ms": run.get("duration_ms"),
                "error_text": run.get("error_text"),
                "created_at": run["created_at"],
                "session_id": sid,
                "tool_call_id": run_to_tcid.get(run["run_id"]),  # None if unmatched
                "artifacts": artifacts,
            })

    # 5. 排序 + 截断 + truncated 判定
    results.sort(key=lambda r: r["created_at"], reverse=True)
    limit_truncated = len(results) > limit
    truncated = sessions_truncated or limit_truncated
    return {"runs": results[:limit], "truncated": truncated}
```

**truncated 判定规则（冻结）**：
- `sessions_truncated`：实际 pinned sessions 数 > 20（通过查 21 条检测）
- `limit_truncated`：候选 runs 数 > limit
- 任一为 true → 响应 `truncated=true`

**关键保证**：即使 tool_call 匹配全部失败（异常、数据不一致），所有 runs 仍然返回，`tool_call_id` 全部为 null，前端隐藏 [定位] 按钮但正常显示记录。

**skill_name 容错**：应用层 Python 解析 `skill_snapshot_json`（`json.loads` + try/except），不在 SQL 中用 `::json` 强转。

**downloadable 检查**：
```python
artifact_dir = settings.storage_root / "artifacts" / run_id
downloadable = (artifact_dir / filename).is_file()
```

### 5.3 前端组件

`RunHistoryDrawer.tsx`：
- 与 artifact 面板**互斥**：任何时刻只允许一个侧边面板打开
- [定位]：`tool_call_id` 非 null 时显示，点击滚动到对应消息 DOM 元素；null 时隐藏
- [查看]：HTML/markdown 在 artifact 面板打开（关闭抽屉）
- [下载]：`GET /chat/artifacts/{run_id}/{filename}?download=true`
- **截断提示**：当 API 返回 `truncated: true` 时，在抽屉底部显示"仅展示最近历史，更早的记录未加载"

---

## 六、"重新开始"

复用现有 `newPinnedSession(sessionId)` API（不新建接口）：
1. 确认弹窗
2. 调用 `newPinnedSession` → archive 旧 session + 创建新 session
3. 前端重新加载 ChatView
4. 结构化输入重置为默认值
5. 执行记录 scope=skill 仍能看到旧 session 的记录

---

## 七、旧页面处理

| 阶段 | 处理 |
|------|------|
| Phase 2 上线初期 | 旧 `/skills/[skillId]/run` 保留，可访问 |
| Phase 2 稳定 1 周 | 旧页面改为 redirect 到 `/skill-run/[skillId]` |
| 再稳定 1 周 | 删除旧页面代码 |

---

## 改动域清单

| 域 | 涉及文件 | Phase |
|----|----------|-------|
| 前端 - 抽取 | `components/chat/ChatView.tsx`（新，从 page.tsx 搬出） | 1A |
| 前端 - 改造 | `app/(reviewer)/chat/[sessionId]/page.tsx`（改为调用 ChatView） | 1A |
| 前端 - props | ChatView 新增 pinnedInputs / submitBlockedReason / onRunHistoryOpen | 1B |
| 前端 - 新页面 | `app/skill-run/[skillId]/page.tsx` | 2 |
| 前端 - 新组件 | `components/skill-run/SkillRunBar.tsx` | 2 |
| 前端 - 新组件 | `components/skill-run/StructuredInputBar.tsx` | 2 |
| 前端 - 改造 | Skill 卡片跳转路径 | 2 |
| 后端 - 新 API | `chat.py` GET /sessions/{id}/runs | 3 |
| 前端 - 新组件 | `components/chat/RunHistoryDrawer.tsx` | 3 |
| 前端 - API | `lib/api.ts` getSessionRuns | 3 |

---

## 实施阶段

### Phase 1A：ChatView 纯搬移

1. 将 ChatView 函数组件搬到 `components/chat/ChatView.tsx`
2. page.tsx 改为 import + 调用
3. **完整回归验证**（见测试计划）

### Phase 1B：ChatView 新增 props

1. 增加 `pinnedInputs`、`submitBlockedReason`、`onRunHistoryOpen` props
2. `submitBlockedReason` 非空时：`wrappedHandleSubmit` 和 Enter 提交拦截 + toast + 按钮置灰
3. models=[] / skills=[] 时隐藏对应 UI
4. 验证传入完整 props 时行为不变

### Phase 2：Skill 工作台

1. 新建 `/skill-run/[skillId]/page.tsx`（路由容器：加载 config + resolve session + 渲染）
2. SkillRunBar 组件
3. StructuredInputBar 组件
4. 调用 ChatView
5. "重新开始"
6. Skill 卡片跳转更新
7. 旧页面保留

### Phase 3：执行记录

1. 后端 API（复用现有匹配函数）
2. RunHistoryDrawer 组件
3. Skill 工作台集成
4. 普通 Chat 集成

---

## 测试计划

### Phase 1A 回归

- [ ] `/chat/[sessionId]` 发消息 + 流式渲染
- [ ] 停止按钮
- [ ] 文件选择上传
- [ ] Artifact 面板打开/关闭/编辑/导出
- [ ] Plate WYSIWYG + AI 编辑
- [ ] 侧边栏会话列表切换
- [ ] 模型切换
- [ ] 轮询进度不闪烁

### Phase 1B 验收

- [ ] pinnedInputs 随消息发送
- [ ] submitBlockedReason 非空时按钮置灰、Enter 和按钮提交都被拦截并 toast
- [ ] submitBlockedReason 为 null/undefined 时提交行为不变
- [ ] models=[] 时模型切换隐藏
- [ ] skills=[] 时 skill 选择隐藏
- [ ] onRunHistoryOpen 触发

### Phase 2 验收

- [ ] `/skill-run/[skillId]` 有全局 app sidebar，无 chat 会话列表
- [ ] SkillRunBar 显示 skill 名称 + clinical_intent + runtime_mode
- [ ] 发消息走 pinned_skill_turn
- [ ] 文件选择上传可用
- [ ] deep_agent skill 可执行
- [ ] 结构化输入可折叠
- [ ] 结构化输入：首次加载按 input_schema 默认值初始化
- [ ] 结构化输入：回到已有 session 时从 pinned_inputs_json 恢复
- [ ] 结构化输入：必填字段缺失时前端阻止发送并提示
- [ ] "重新开始"：archive + 新建 + 表单重置为默认值
- [ ] Artifact 面板正常
- [ ] 旧页面仍可访问

### Phase 3 验收

- [ ] 执行记录显示**全部**历史 runs（包括未匹配到 tool_call_id 的）
- [ ] 状态正确（成功/失败/执行中）
- [ ] 产出文件 downloadable 正确
- [ ] [下载] 可用
- [ ] [查看] 打开 artifact
- [ ] [定位] 滚动到消息（tool_call_id 非 null）
- [ ] [定位] 隐藏（tool_call_id 为 null，记录仍显示）
- [ ] scope=skill 跨 archived sessions
- [ ] 与 artifact 面板互斥
- [ ] scope=skill 被截断时底部显示"仅展示最近历史"提示

### 失败路径验收

- [ ] 非法 scope → 降级为 session（不报错）
- [ ] 非 pinned session + scope=skill → 降级为 session
- [ ] session 不属于当前用户 → 403
- [ ] options_json 脏数据 → 跳过该条 run
- [ ] skill_snapshot_json 解析失败 → fallback skill_name
- [ ] artifact 文件不存在 → downloadable=false
- [ ] tool_call 匹配全部失败 → 所有 runs 仍返回，tool_call_id 全部 null
- [ ] 超过 limit → 只返回最近 N 条 + truncated=true
- [ ] 同一 skill 存在 21+ 个 pinned sessions → 仅查最近 20 个 + truncated=true

---

## 上线与回滚

### 发布策略

| 阶段 | 动作 |
|------|------|
| Phase 1A | 直接合入（纯重构） |
| Phase 1B | 直接合入（新 props 不传时行为不变） |
| Phase 2 | `/skill-run` 可用 + skill 卡片跳转更新 + 旧页面保留 |
| Phase 2 + 1 周 | 旧页面 redirect |
| Phase 2 + 2 周 | 删除旧页面 |
| Phase 3 | API + 前端抽屉，无破坏性 |

### 回滚方案

| 场景 | 动作 |
|------|------|
| Phase 1A 引入回归 | git revert |
| Phase 2 有 bug | skill 卡片跳转改回旧 URL |
| Phase 3 API 慢/错 | 前端隐藏"执行记录"按钮 |

### 观测指标与阈值

| 指标 | 阈值 | 触发动作 |
|------|------|----------|
| Chat 页面前端错误率（Phase 1A 后） | 上升 > 0.5% | 回滚 Phase 1A |
| `/skill-run/*` 页面加载成功率 | < 95% | 回退 skill 卡片跳转到旧 URL |
| `GET /sessions/{id}/runs` P95 延迟 | > 2s | 加 limit 约束或暂时关闭 scope=skill |
| `GET /sessions/{id}/runs` 错误率 | > 5% | 前端隐藏"执行记录"按钮 |

---

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| ChatView 抽取引入回归 | Chat 异常 | Phase 1A 零逻辑修改 + 完整回归 |
| 结构化输入从左侧改顶部 | 体验变化 | FormPreview 不变，只改容器 |
| tool_call → run 匹配不稳定 | [定位] 失败 | null 时隐藏按钮 |
| scope=skill 查询慢 | API 超时 | 限最近 20 sessions + limit 50 |
| 旧页面删除太早 | 用户打断 | 保留 2 周 + redirect 过渡 |

---

## 工期

```
Phase 1A  ChatView 纯搬移 + 回归    1 天
Phase 1B  新增 props                 0.5 天
Phase 2   Skill 工作台               2-3 天
Phase 3   执行记录面板               2-3 天
```
