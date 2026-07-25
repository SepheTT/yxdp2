# Sidebar 任务优先导航与发送后建任务开发计划

## 0. 文档状态

- 状态：R3，已补齐 closure review 唯一 P2，等待最终确认；尚未批准实施
- 评审对象：本计划本身，不是代码实现
- 计划日期：2026-07-25
- 范围：Sidebar 信息架构、任务默认入口、无草稿任务首屏、首条消息交接
- 建议交付：一个 PR，两个按顺序构建和验证的提交；Commit 2 依赖 Commit 1
- 代码核对基线：`main@8a94a1853563a3ecb982559d055bb82902d9894a`；
  当时 `main` 与 `origin/main` 一致
- 当前工作树存在与本计划无关的 LLM/RAG 修改和证据图改写；批准实施后必须使用基于届时最新 `origin/main` 的干净 worktree
- 定稿视觉参考（本机文件，不纳入仓库）：`/Users/ryan/.codex/generated_images/019f9563-76f0-76a3-bfde-58123326f0bd/call_VseBjAtGTiC2yKnDyDUpK2NT.png`

本文只是一份实施计划，没有授权修改生产代码、数据库或运行服务。

---

## 1. 冻结的产品决策

### 1.1 Sidebar 一级导航

桌面 Product Shell 的一级顺序固定为：

```text
任务
能力
知识
定时执行
运行记录
管理中心
```

含义：

- 原“对话”改名为“任务”，路由继续是 `/chat`。
- 原“任务”是 Skill/Agent 执行历史，改名为“运行记录”，路由继续是 `/skill-runs`。
- “能力”是 `/my-skills` 的扁平入口，不在 Sidebar 展开 5 个二级菜单。
- “管理中心”是 `/platform-config` 的扁平入口，不在 Sidebar 展开管理二级菜单。
- “定时执行”恢复为 `/scheduled-tasks` 一级入口，继续受角色和 `scheduler` Feature Flag 控制。
- 首页不再出现在正常导航，也不再是登录后的默认落点。

### 1.2 任务首屏

```text
进入 /chat
  → 显示中性任务输入页
  → 不打开最近任务
  → 不创建 chat_session
  → 不显示“未命名任务”或草稿行
```

- 点击左侧已有任务进入 `/chat/[sessionId]`，继续使用现有 ChatView 发送消息。
- 点击“新建任务”只进入 `/chat`，不调用创建 API。
- 用户在 `/chat` 点击发送后，才调用现有创建会话 API。
- 新任务只有在第一条 user message 被现有消息接口接受后，才显示在最近任务列表。

### 1.3 数据对象边界

本计划继续复用：

- `/chat`
- `/chat/[sessionId]`
- `POST /chat/sessions`
- `POST /chat/sessions/{sessionId}/messages`
- `chat_sessions`
- `chat_messages`
- 现有 Chat streaming、文件、资料引用、能力选择和 Artifact 链路

用户可见名称改为“任务”，但内部 API、数据库表、代码类型和日志继续使用
`chat/session`，不做机械重命名。

---

## 2. 最短实现路径

### 2.1 为什么不新增后端协议

现有代码已经具有：

1. 创建 session 的 `createChatSession()`。
2. 向已有 session 发送消息并返回 AI Data Stream 的现有接口。
3. 不依赖 session 的文件上传和资料引用能力。
4. ChatView 的完整消息、工具、证据、Artifact 和运行进度渲染。
5. `initialDraft` 和 `sessionStorage` 的短生命周期交接先例。

因此本计划不新增：

- `/sessions/first-message`；
- 数据库字段或索引；
- 请求指纹；
- exactly-once 或通用幂等系统；
- 新的流式协议或 Response Header；
- PostgreSQL 并发门禁；
- 通用草稿系统。

### 2.2 首条消息顺序

```text
用户点击发送
  → 同步锁定提交，防止双击
  → 校验文本、文件上传和资料引用状态
  → POST /chat/sessions，传 title 和当前 model_name
  → 进入 handoff_ready，保存 sessionId 和一次性 PendingFirstTurn
  → PendingFirstTurn 成功写入 sessionStorage
  → router.push(/chat/[sessionId])
  → ChatView 消费 PendingFirstTurn
  → POST /chat/sessions/[sessionId]/messages
  → 消息接口开始响应
  → 刷新最近任务列表
  → 继续使用现有流式渲染
```

创建 session 发生在用户点击发送之后，满足“发送后才创建任务”。任务列表又只展示
`message_count > 0` 的 session，因此第一条消息未被接受前不会出现任务行。

### 2.3 明确接受的 MVP 取舍

两次现有请求之间不是数据库原子事务。极端情况下：

```text
session 创建成功
消息请求在写入前失败
```

会留下一个 `message_count=0` 的 session。处理规则：

- 不在最近任务和全局对话搜索中展示；
- 不自动删除，避免在“消息其实已经被接受但响应丢失”时误删数据；
- 消息接口在返回响应前失败时，当前挂载的 ChatView 保留首发快照和错误提示，
  显式重试继续使用同一个消息 body；
- 若后端已提交 user message、但浏览器没有收到成功 response，前端无法区分“未接受”和
  “响应丢失”；用户显式重试可能产生重复消息。本 PR 不自动重试，也不为这个极端情况
  增加幂等协议；
- 本 PR 不新增后台清理器或数据修复任务。

这是为保持最短路径而接受的技术取舍。只有未来出现可复现的空 session 堆积问题，
才单独评估合并端点或清理策略。

---

## 3. 首条消息交接契约

### 3.1 一次性 payload

新增一个前端内部类型，不进入公共 API：

```text
PendingFirstTurn {
  submissionId: string
  content: string
  requestedSkillId?: string
  files: Array<{
    fileId: string
    displayName: string
  }>
  referencedFiles: Array<{
    fileId: string
    displayName: string
  }>
}
```

固定边界：

- 只保存已上传完成的 `fileId`，不保存 `File` 二进制对象。
- 不包含 pinned skill、document validation 或通用 draft 字段。
- key 使用 `chat:first-turn:${sessionId}`。
- payload 只在当前浏览器 tab 的 `sessionStorage` 中短暂存在。

首发字段的 owner 和 API 去向固定如下：

| 字段 | `/chat` 生产者 | `PendingFirstTurn` | API 去向 |
| --- | --- | --- | --- |
| `title` | 首条文本摘要或首个文件名 | 不保存 | `POST /chat/sessions.title` |
| `model_name` | 模型选择器当前值 | 不保存 | `POST /chat/sessions.model_name` |
| `content` | 输入框 | `content` | 消息请求 `content` |
| `requested_skill_id` | `ChatInputArea.onSkillSelect(prompt, skillId)` 返回的 `skillId` | `requestedSkillId` | 消息请求 `requested_skill_id` |
| 上传文件 | 已上传成功的文件 | `files[].fileId` | 消息请求 `file_ids` |
| 资料引用 | 资料选择器 | `referencedFiles[].fileId` | 消息请求 `referenced_file_ids` |
| `submissionId` | 根页每次有效提交生成 | `submissionId` | 不传后端，仅防止当前挂载周期重复消费 |

模型属于 session 创建参数，不进入消息 payload。能力菜单选择属于首条消息的
`requested_skill_id`，本计划不把它写成 `default_skill_id`，也不改变后续消息的现有
能力选择语义。

### 3.2 `/chat` 根页

将当前 `/chat` 的“查询最近会话并自动创建” effect 全部删除，改为
`NewTaskComposer` 或等价的小组件：

- 加载现有模型与可用能力数据。
- 复用 `ChatInputArea`。
- 复用现有文件上传、解析状态和资料选择组件。
- 默认 placeholder 为“输入任务需求”。
- “自动匹配能力”只是弱提示，不新增路由算法。
- 输入、上传或校验失败时不创建 session。

提交规则：

1. 使用同步 `ref` 锁防止双击；React state 只负责视觉 disabled。
2. 文本为空时，仅在存在已就绪文件或资料引用时允许发送，保持现有 ChatView 规则。
3. session 标题优先使用压缩空白后的首条文本前 30 个字符；纯文件输入使用第一个文件名；不写入“未命名任务”。
4. 调用 `createChatSession({ title, model_name: selectedModelId })`；不把模型塞进消息请求。
5. `ChatInputArea.onSkillSelect` 最小扩展为同时回传 `prompt` 和 `skillId`；根页保存
   `skillId`，现有 ChatView 可以忽略新增的第二个参数，避免改变既有能力菜单行为。
6. `createChatSession()` 失败时回到 `idle`，留在 `/chat`，保留输入和文件。
7. 根页只使用四个局部阶段：
   `idle → creating → handoff_ready(sessionId, payload) → navigating`。创建成功后立即
   保存 sessionId 和完整 payload；此后提交锁不再回到 `idle`，任何恢复动作都只处理
   这个 session。
8. 在 `handoff_ready` 写 `sessionStorage`。若 `setItem()` 抛错，留在根页并显示
   “无法保存任务交接信息，请重试进入”；重试只再次写入同一 payload，不再创建 session。
9. 写入成功后进入 `navigating` 并调用 `router.push()`。Next App Router 的
   `push()` 返回 `void`，不得 `await` 或把它当作可捕获的导航成功信号。
10. 只要组件仍停留在 `/chat`，就显示“进入已创建任务”操作；点击时确认同一
    `PendingFirstTurn` 已写入，并再次 push 同一个 `/chat/${sessionId}`，不得重新调用
    `createChatSession()`。

### 3.3 `/chat/[sessionId]` 消费

详情页读取 `chat:first-turn:${sessionId}`，并通过一个新的
`initialSubmission` prop 交给 ChatView：

1. ChatView 初始化完成后把 payload 固定为当前挂载周期的 immutable 首发快照，
   用 `submissionId` ref 保证只启动一次。
2. 调用现有 `append()`，请求仍发往现有
   `/chat/sessions/{sessionId}/messages`。
3. `experimental_prepareRequestBody` 在首条消息被接受前始终从该快照构造同一个
   `content`、`file_ids`、`referenced_file_ids` 和 `requested_skill_id`；后续消息
   继续读取 ChatView 自身状态。
4. 在实际调用第一次 `append()` 前删除 sessionStorage payload，防止刷新后自动重复发送；
   删除后不删除内存快照。
5. `useChat.onResponse(response)` 只在 `response.ok` 时视为现有消息端点已保存 user
   message：此时触发一次任务列表失效事件，并清除内存首发快照。非 2xx response
   仍按“接受前失败”处理，不得提前清除快照。
6. 若在 `onResponse` 前进入 `onError`，保留 optimistic user message 和内存快照。
   错误区的“重试”使用现有 `reload({ body })`，由同一快照重建完全相同的 body；
   不追加第二条 optimistic user message，也不创建第二个 session。
7. `onResponse` 之后的流中断沿用现有 ChatView 重试语义；本 PR 不承诺消息 exactly-once。
8. 不新增自动重试。用户刷新页面会结束这个仅当前挂载周期有效的失败恢复能力，也不会
   自动重发首条消息；这是无草稿、无持久重试前提下接受的 MVP 边界。

`submissionId` 只用于前端一次性消费保护，不传给后端，也不承诺跨刷新 exactly-once。

### 3.4 任务列表刷新

在现有 `chat-session-events.ts` 增加一个简单的列表失效事件，或为现有事件增加
无 payload 的 invalidate 用法：

```text
app:chat-session-list-invalidated
```

事件只做一件事：让当前挂载的任务列表重新执行 `listChatSessions()`。不建立全局
任务状态管理器，不引入新的 React Query cache。

---

## 4. Sidebar 目标态

### 4.1 桌面 Product Shell

```text
品牌
＋ 新建任务

任务
能力
知识
定时执行        Member/Admin + scheduler=true
运行记录
管理中心        Admin only

最近任务        仅 /chat 和 /chat/* 显示
搜索任务
已持久化任务列表

用户
```

规则：

- 继续使用现有深色 Sidebar Token。
- 保持当前 Sidebar 宽度；只有浏览器截图证明任务标题不可读时，才在本 PR 内做
  最小宽度调整，不预先冻结 280px。
- 收起态继续使用现有 48px 图标模式，隐藏最近任务区。
- “新建任务”只执行 `router.push('/chat')`。
- `/chat` 根页不选中任何历史任务行；`/chat/[sessionId]` 只选中对应任务。
- 最近任务只在任务路由显示，其他页面不长期占用空间。

### 4.2 最近任务组件

不创建新的通用任务列表框架。最短改法是给现有
`ChatSessionSidebarNav`/`ChatSessionListContent` 增加 `embedded` 展示方式：

- `embedded` 仅属于 Commit 2；标准 Product Shell 的 AppSidebar 在任务路由内嵌
  现有列表内容。
- Chat layout 不再在主内容右侧渲染第二条浅色 Sidebar。
- 加载、分页、搜索、重命名和删除继续使用现有实现。
- 增加显式 `showOnlyPersistedTasks` 展示参数；标准任务工作区和 chat_first 任务列表传
  `true`，默认值为 `false`。
- `SkillWorkspacePage` 不修改，继续使用默认值和现有 pinned session 入口。
- `chat_first` 继续使用现有 Chat-only shell，不改变权限模型。

### 4.3 可见任务过滤

增加一个纯前端 helper：

```text
isVisibleTaskSession(session) = session.message_count > 0
```

在以下两个用户表面复用：

- 最近任务列表；
- 全局对话/任务标题搜索。

过滤只在 `showOnlyPersistedTasks=true` 的任务工作区启用，不能改变
`SkillWorkspacePage` 的 pinned session 列表。后端 `list_sessions()` 的默认查询语义
不修改，也不增加 `include_empty` 参数。

列表状态职责固定为：

- `loadedSessions`：后端返回的原始集合；`offset=loadedSessions.length`，加载更多条件为
  `loadedSessions.length < rawTotal`。
- `visibleTaskSessions`：仅在 `showOnlyPersistedTasks=true` 时从 raw 集合过滤
  `message_count=0`；负责任务列表的基础可见行和“暂无任务”空态。
- `filteredTaskSessions`：从 `visibleTaskSessions` 做标题搜索；负责搜索结果和
  “没有匹配任务”空态。
- 全局搜索：先过滤 `message_count=0`，再做标题匹配和 `perGroupLimit` 截断。

不得用过滤后的长度作为后端 offset，也不得用 raw 集合判断任务空态。若当前 raw 页只有
空 session 但后端仍有更多页，继续显示现有“加载更多”，不引入自动翻页或后端新参数。

### 4.4 主导航权限

| 顺序 | 名称 | 路由 | 可见条件 |
| --- | --- | --- | --- |
| 1 | 任务 | `/chat` | `chat=true`；Viewer/Member/Admin |
| 2 | 能力 | `/my-skills` | Viewer/Member/Admin |
| 3 | 知识 | `/library` | Viewer/Member/Admin |
| 4 | 定时执行 | `/scheduled-tasks` | `scheduler=true` 且 Member/Admin |
| 5 | 运行记录 | `/skill-runs` | Viewer/Member/Admin |
| 6 | 管理中心 | `/platform-config` | Admin |

- 能力和管理中心改为扁平 `NavLink`。
- 继续使用现有 `activeMatch`，让能力和管理子路由高亮对应父入口。
- 删除 `CHAT_ITEM.collapseSidebarOnClick` 的桌面自动收起。
- Feature Flag 状态 unknown 时继续使用现有安全隐藏策略。

### 4.5 移动端

底部主导航改为：

```text
任务 | 能力 | 知识 | 运行记录
```

- 移除首页。
- 定时执行和管理中心继续从移动 Sidebar Sheet 进入。
- standard ChatLayout 增加一个仅移动端显示的 Product `SidebarTrigger`；它打开已经
  内嵌最近任务和六项导航的 Product Sidebar。移除旧 Chat Sidebar 后仍必须保留该入口。
- `chat_first` 不使用 Product Sidebar，继续使用现有 Chat-only 会话列表 Sheet。
- 不重做移动端交互体系。

---

## 5. 首页、登录与 Access Profile

### 5.1 首页

“取消首页”在本 PR 中定义为：

- 不出现在 Sidebar；
- 不出现在移动底栏；
- 不出现在全局页面搜索；
- 不作为登录默认路由；
- 品牌在 Chat 可用时进入 `/chat`。

`frontend/src/app/page.tsx` 保留为不可见兼容/回滚页面。直接访问 `/` 仍可打开，
本 PR 不新增 `/`、`/chat` 和 Feature Flag 之间的重定向 resolver。

### 5.2 登录默认路由

保留安全 `next` 优先规则。没有 `next` 时：

```text
standard + chat=true  → /chat
standard + chat=false → /   // 现有兼容回退
chat_first             → /chat
```

`chat_first` 已被 AuthGuard 锁定在 `/chat`，不能把 `/` 作为其 Feature Flag fallback。

### 5.3 `chat_first`

本 PR 不改变 `chat_first` 的产品权限：

- 继续被 AuthGuard 限制在 `/chat`；
- 继续使用 Chat-only shell；
- 同步“任务”文案、“新建任务”动作和发送后建任务语义；
- 不向其展示无法访问的能力、知识、运行记录或管理中心入口；
- 不修改 `access_profile` 数据、后端约束或用户管理页面。

Chat Feature Flag 的失败路径按壳层区分：

- standard：Chat 不可用时继续回退到 `/`。
- `chat_first`：留在 `/chat`，渲染稳定的“任务功能当前不可用”状态和刷新操作，不跳转
  到 `/`，不显示无限 loading，不形成 `/ ↔ /chat` 循环。

若未来希望 `chat_first` 使用完整六项 Sidebar，应另行决定是否废除该权限 profile。

---

## 6. Product Registry 与文案同步

只更新与本次用户可见导航直接相关的条目：

| Capability ID | 变更 |
| --- | --- |
| `home.dashboard` | `showInPrimaryNav=false`、`showInGlobalSearch=false` |
| `agents.chat` | label 改“任务”；保留“对话/聊天”搜索关键词 |
| `agents.chat_session` | label 改“历史任务” |
| `tasks.scheduled` | label 改“定时执行”；Product Shell 可作为一级入口 |
| `tasks.runs` | label 改“运行记录” |
| `platform.directory` | 保持“管理中心”，Admin 扁平一级入口 |

不修改 capability ID、route、owner domain、backend policy 或 access profile。

所有用户可见“新建对话”“最近会话”“搜索会话”等文案在本次涉及的 Sidebar 和
Task 页面内改为“新建任务”“最近任务”“搜索任务”。不机械改写后台代码、API
错误和不在本次路径中的技术用语。

---

## 7. 旧定时任务只读核验

恢复入口之前增加一个独立的只读检查，不把数据恢复混入本 PR。交付文件固定为：

`tasks/sidebar-scheduled-tasks-read-only-audit-2026-07-25.md`

1. 记录目标运行环境实际使用的 `PG_DSN` 和数据库身份，输出时脱敏密码。
2. 记录查询时间；查询当前目标库 `scheduled_tasks` 的总数、active 数和最近更新时间。
3. 对照当前部署配置、历史 `.env`/部署清单和可用备份，判断是否曾指向其他数据库。
4. 核对 scheduler API 是否返回与数据库一致的结果。
5. 若无法访问历史运行环境，明确记录未核验的环境和证据缺口，不能用本地空库代替。
6. 报告只能得出证据支持的结论：
   - 当前目标库有任务；
   - 当前目标库没有任务；
   - 发现旧数据库/备份候选；
   - 证据不足，无法判断去向。

该只读报告是本计划完成和 PR 合并前的证据门禁；门禁要求是报告存在、环境身份和证据
边界可复查，不要求必须找到旧任务。它不是产品代码，也不授权恢复数据。

本 PR 不：

- 恢复、导入或删除定时任务；
- 猜测旧任务已被删除；
- 因当前库为空而修改 scheduler 数据模型。

---

## 8. 分提交实施

### Commit 1：中性任务根页与发送后创建

建议提交：

```text
feat(chat): create tasks after first submit
```

主要文件：

- `frontend/src/app/(reviewer)/chat/page.tsx`
- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/ChatInputArea.tsx`
- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`
- `frontend/src/components/chat/chat-session-events.ts`
- `frontend/src/components/layout/header.tsx`
- 新增首发 payload helper 及对应测试

实施内容：

1. `/chat` 移除自动打开和自动创建逻辑。
2. 增加 `NewTaskComposer`。
3. 点击发送后调用现有 `createChatSession()`。
4. 完成 `PendingFirstTurn` 写入、读取、一次性消费和错误保留。
5. ChatView 继续调用现有消息流接口。
6. Header 与会话栏“新建任务”只进入 `/chat`。
7. 当前任务工作区启用 `showOnlyPersistedTasks`，不影响 pinned Skill Workspace。
8. 新消息被接受后刷新列表。
9. 本提交只扩展现有 Sidebar 的过滤契约，不引入 `embedded`；标准页面仍可用旧壳层。

提交级验收：

- 打开、刷新 `/chat` 不调用 `POST /chat/sessions`。
- 点击“新建任务”不创建 session。
- 双击发送只创建一个 session。
- 创建失败保留输入。
- sessionStorage 写入失败和导航未完成时，恢复动作只进入同一个 session。
- 创建成功后首条文本、文件、资料引用和 requested skill 均进入现有消息请求。
- 消息被接受后任务进入列表；消息接受前没有任务行。
- 消息接受前失败时不显示空任务，显式重试使用完全相同的消息 body。

### Commit 2：Task-first Sidebar 与导航

建议提交：

```text
refactor(nav): adopt task-first sidebar
```

主要文件：

- `frontend/src/lib/product-capability-registry.json`
- `frontend/src/lib/product-capabilities.test.ts`
- `frontend/src/components/layout/sidebar-data.ts`
- `frontend/src/components/layout/sidebar-data.test.ts`
- `frontend/src/components/layout/types.ts`
- `frontend/src/components/layout/nav-group.tsx`
- `frontend/src/components/layout/nav-group.test.ts`
- `frontend/src/components/layout/app-sidebar.tsx`
- `frontend/src/components/layout/mobile-primary-nav.tsx`
- `frontend/src/components/chat/ChatShellHeader.tsx`
- `frontend/src/app/(reviewer)/chat/layout.tsx`
- `frontend/src/app/login/page.tsx`
- `frontend/src/components/search/useUnifiedSearch.ts`
- 对应 Sidebar/Chat DOM 测试

实施内容：

1. Registry 同步最小文案和显示元数据。
2. Product Shell 改为六个扁平一级入口及角色/Flag 过滤。
3. 标准任务路由把现有任务列表内嵌到 AppSidebar。
4. 标准任务页面删除第二条浅色 Sidebar。
5. 移动底栏移除首页。
6. standard Chat 移动端增加 Product Sidebar trigger。
7. standard 用户登录默认进入 `/chat`。
8. `chat_first` 保持 Chat-only 权限和壳层；Chat 关闭时留在 `/chat` 显示不可用态。
9. Chat-only shell 中直接面向用户的“聊天/对话”文案同步为“任务”，不改内部类型。

提交级验收：

- Admin 顺序为六项。
- Member 无管理中心；Viewer 无定时执行和管理中心。
- `scheduler=false/unknown` 时隐藏定时执行。
- 能力和管理中心没有 Sidebar 子菜单，真实子路由仍高亮父入口。
- 标准任务页面桌面只有一条 Sidebar。
- 标准任务页面移动端可以打开 Product Sidebar 和最近任务。
- `chat_first` 不出现无权入口，仍可使用任务。
- `chat_first + chat=false` 不发生重定向循环。
- `/` 不在正常导航和搜索中，但直接访问仍可用。

---

## 9. 验证

### 9.1 前端测试

至少执行：

```bash
cd frontend
npm run test:route-ledger
npx tsx src/lib/product-capabilities.test.ts
npx tsx src/components/layout/sidebar-data.test.ts
npx tsx src/components/layout/nav-group.test.ts
npx tsx src/components/chat/chat-session-list.test.ts
npx tsx src/components/chat/ChatSessionSidebarNav.test.tsx
npm run test:phase0-capabilities
npm run build
```

新增 focused tests：

- `/chat` mount 不创建 session。
- Header、Sidebar 和 Chat session nav 的“新建任务”只导航。
- 同一提交事件只调用一次 `createChatSession()`。
- `model_name` 只进入 session 创建请求；requested skill 和文件上下文进入消息请求。
- `PendingFirstTurn` 序列化、读取和当前挂载周期消费一次。
- `sessionStorage.setItem()` 失败后重试不再次创建 session。
- `router.push()` 未完成时，“进入已创建任务”始终使用原 sessionId。
- 非 2xx `onResponse` 不清除首发快照，也不触发任务列表失效。
- 首发请求在 `onResponse` 前失败时，`reload()` 保留文本、文件、资料引用和
  requested skill，且不追加第二条 optimistic user message。
- `message_count=0` 不在任务列表和全局任务搜索中；raw offset/total 不受过滤影响。
- pinned Skill Workspace 未启用任务过滤，既有空 pinned session 行为不变。
- 删除当前 active task 后只回 `/chat`，不得隐式创建 session。
- role、Feature Flag、activeMatch 与导航顺序矩阵。
- standard ChatLayout 的移动 DOM 必须存在 Product `SidebarTrigger`；点击后打开
  AppSidebar，可见最近任务及按当前角色/Feature Flag 过滤的一级导航。该契约由对应
  ChatLayout/AppSidebar DOM focused test 承担。
- `chat_first` 在 Chat 开启时正常进入任务，关闭时留在稳定不可用态。

本计划没有后端生产修改，因此不新增后端测试模块或 PostgreSQL 集成门禁。

### 9.2 浏览器验收

使用真实本地栈验证以下代表场景：

| 视口 | 用户 | 场景 |
| --- | --- | --- |
| 1440×1024 | Admin standard | 六项导航、单 Sidebar、首发 |
| 1280×800 | Member standard | 定时执行权限、已有任务继续发送 |
| 390×844 | Member standard | 四项底栏、Product Sidebar trigger、首发 |
| 390×844 | Member chat_first | Chat-only 会话 Sheet、首发 |
| 1280×800 | Member chat_first | `chat=true` 正常任务态；`chat=false` 稳定不可用态 |

同时检查：

- 实际 URL；
- Sidebar 数量和 active 状态；
- standard 移动端 Product Sidebar trigger；
- console error；
- network 请求顺序；
- `chat_sessions` / `chat_messages` 计数；
- 刷新后的任务列表。

关键证据：

```text
访问 /chat：
  POST /chat/sessions = 0

点击“新建任务”：
  POST /chat/sessions = 0

首次有效发送：
  POST /chat/sessions = 1
  POST /chat/sessions/{id}/messages = 1

消息接口开始响应后：
  chat_sessions Δ = 1
  user chat_messages Δ = 1
  左侧可见任务 Δ = 1
```

失败取舍证据：

```text
session 创建成功、消息写入前失败：
  chat_sessions 可能 Δ = 1
  user chat_messages Δ = 0
  左侧可见任务 Δ = 0
```

---

## 10. 非目标

1. 不新增首条消息后端端点。
2. 不修改数据库 schema、索引或 migration。
3. 不实现 exactly-once、请求指纹或通用消息幂等。
4. 不新增后台空 session 清理器。
5. 不修改现有 Chat streaming、tool、Artifact、证据和运行协议。
6. 不修改 pinned Skill Workspace。
7. 不取消或扩展 `chat_first` 权限。
8. 不删除或重定向 `/` 页面。
9. 不重建 scheduler，不恢复或迁移旧定时任务。
10. 不修改能力中心和管理中心页面内部结构。
11. 不新增通用 Task 表、任务编排器或治理平台。
12. 不为了效果图预先修改全站 Sidebar 宽度。

---

## 11. 回滚

- 回滚顺序固定为 Commit 2 → Commit 1；不得在保留 Commit 2 时单独回滚 Commit 1。
- 回滚 Commit 2：恢复旧导航和独立 Chat Sidebar；发送后创建语义继续有效。
- 回滚 Commit 1：恢复旧 `/chat` 自动打开/创建行为。
- 回滚不删除任何真实 session、message 或 scheduled task。
- `sessionStorage` 中遗留的 `chat:first-turn:*` 只属于当前 tab，可安全忽略。

---

## 12. 完成定义

只有同时满足以下条件才算完成：

- Sidebar 顺序、文案、角色和 Feature Flag 符合 §4。
- 能力与管理中心不展示 Sidebar 二级菜单。
- 首页不再是正常导航或登录默认入口。
- 定时执行入口恢复，并完成旧数据只读核验报告。
- `/chat` 是无 session 的中性输入态。
- 打开、刷新和点击新建都不创建 session。
- 点击有效发送后只创建一个 session，并由现有消息接口处理首条消息。
- 首条文本、文件、资料引用、模型和 requested skill 没有丢失。
- sessionStorage 写入失败、导航未完成和消息接受前失败都不会创建第二个 session；
  消息重试使用同一 body。
- `message_count=0` 不出现在最近任务或全局任务搜索。
- 已有任务继续复用现有 ChatView。
- standard 桌面任务页只有一条 Sidebar。
- standard 移动任务页仍可打开 Product Sidebar。
- `chat_first` 权限没有被扩大。
- `chat_first + chat=false` 留在 `/chat` 显示稳定不可用态，不循环重定向。
- 定时任务只读报告位于约定路径，并明确环境身份、时间、计数、API 对照和证据边界。
- 没有后端、数据库、scheduler 或 Skill Workspace 范围漂移。
- PR 不混入当前工作树中的 LLM/RAG 和证据图修改。

---

## 13. Claude 评审要求

请 Claude 基于当前代码严格评审本计划，重点检查：

1. 是否仍有不必要的新抽象、协议或跨模块重构。
2. `PendingFirstTurn` 是否能无损携带现有首发输入。
3. producer → storage → create/message API 的字段 owner 是否闭环。
4. 双击、创建失败、sessionStorage 失败、导航未完成和消息接受前失败是否按计划收口。
5. 前端 raw/visible 分层是否会破坏分页、空态、全局搜索或 pinned session。
6. standard 移动入口与 `chat_first + chat=false` 是否形成稳定壳层。
7. 两个提交是否按顺序可构建、可测试，并能按 Commit 2 → Commit 1 回滚。
8. 定时任务只读报告是否既是可复查门禁，又没有扩大为恢复任务。

每项问题按 P0/P1/P2 给出触发条件、代码证据、影响和最小修订建议。不要把未来泛化、
exactly-once、后台清理、全站视觉重构或 access profile 改造升级为本次阻塞项。

最终只给出：

```text
APPROVE
```

或：

```text
CHANGES REQUIRED
```
