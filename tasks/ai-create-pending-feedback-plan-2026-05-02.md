# AI Create 发送后等待反馈体验修复计划（Claude Review Draft）

- 状态：已按 Claude 首轮评审修订，待二次评审
- 作者：Codex
- 日期：2026-05-02
- 目标页面：`/skill-studio/ai-create?from=studio-start&returnTo=%2Fskill-studio`
- 目标文件：`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

## 背景

用户在 Skill Studio 的 AI 对话创建页发送消息后，界面经常没有任何可见反馈：没有“正在处理”、没有“正在回复”、发送按钮也没有明确 loading 状态。用户只能等待，直到后端流式回复或工具结果突然出现。这会让用户误以为发送失败、页面卡死，尤其是在首次创建 skill、确认附件角色、调用 `create_skill_from_chat` 等慢步骤时体验很差。

这个问题不需要先做 Chat 统一化重构。AI Create 页当前是独立的工作流型聊天界面，虽然复用了 `useChat` 和部分 chat 渲染组件，但没有复用普通 Chat 的 `ChatView`。本计划只做 AI Create 页局部体验补洞。

## 当前诊断

### 1. AI Create 页是独立聊天壳

AI Create 页在 `page.tsx` 内直接调用 `useChat`：

- `api: STUDIO_AI_CREATE_API`
- 后端入口为 `/skill-studio/ai-create/messages`
- 请求体发送完整 studio messages、`creation_token`、`file_ids`

普通 Chat 页使用 `ChatView`，走 `/chat/sessions/{sessionId}/messages`，是持久化会话体系。两者不是同一个组件或同一套后端会话。

### 2. 现有 loading 提示条件过窄

当前页面已有一段“思考中/生成中”的 UI，但显示条件类似：

```tsx
{(status === "submitted" || status === "streaming") &&
messages.length > 0 &&
!messages[messages.length - 1]?.content ? (
  <div>...</div>
) : null}
```

问题是：用户刚发送消息时，最后一条消息通常是用户消息，并且有 `content`。所以 `!messages[messages.length - 1]?.content` 为 `false`，loading 提示被隐藏。

这解释了用户观察到的现象：消息已经发出，但界面没有任何等待反馈，直到 assistant message 或 tool invocation 后续到达。

### 3. 输入区已有锁定逻辑，但视觉反馈不足

页面已有：

```tsx
const isLocked = status === "submitted" || status === "streaming";
const canSubmit = (input.trim().length > 0 || hasUnsent) && !isLocked;
```

这能阻止重复发送，但用户看不到“为什么按钮不可用/系统正在做什么”。因此需要把 `isLocked/status` 转成明确的视觉状态。

## 目标

1. 用户发送消息后，立即看到稳定的等待反馈，不再出现“发完后像没反应”的空窗。
2. 区分至少两类状态：
   - `submitted`：请求已发出，正在处理/等待模型开始响应
   - `streaming`：模型正在回复或工具正在执行
3. 工具调用开始但未完成时，显示更具体的执行状态，如“正在执行：创建技能...”
4. 发送按钮在 busy 状态下显示 spinner，强化“已收到请求”的反馈。
5. busy 反馈必须出现在对话窗体中，并在用户发送后自动跟随到底部；发送按钮 spinner 作为输入区辅助反馈。
6. 不改变 skill 创建流程、工具协议、后端接口、消息持久化语义。

## 非目标

- 不把 AI Create 迁移到普通 Chat Session。
- 不复用或重构 `ChatView`。
- 不新增后端接口。
- 不改 `/skill-studio/ai-create/messages` 的流式协议。
- 不改变 `confirm_requirements`、`preview_skill`、`create_skill_from_chat`、`update_skill_prompt` 等工具行为。
- 不处理历史会话持久化、会话列表、跨页面恢复等更大的产品问题。

## 方案概览

在 AI Create 页新增一个轻量的 busy status 派生层，将 `useChat` 的 `status`、当前 messages、未完成 tool invocation 转成用户可见状态。

采用两个必做反馈点：

1. **对话窗体内的临时 assistant busy bubble（主反馈，必做）**：在最新用户消息之后显示 `AI 处理中...` / `正在执行：创建技能...`。它不写入 `messages`，只在渲染层作为临时状态出现，符合用户“发完消息后看对话区回复”的聊天心智。
2. **发送按钮 spinner（必做）**：busy 时将发送图标替换为 loading spinner，并保持按钮 disabled，作为输入区的辅助反馈。

这样即使 assistant message 尚未出现，用户也能马上在对话流中知道系统已经进入处理状态。

v2 修订说明：早版方案曾把主反馈固定在输入区上方，并明确删除消息列表底部 bubble。实际体验评审后发现输入区状态行更像表单状态，不像对话回复；因此本版反转为“对话区临时 assistant bubble + 按钮 spinner”。为避免回到旧版 fragile bubble 的问题，本版仍然不依赖“最后一条 message 是否有 content”，而是继续使用 `busyStatus` 派生；当当前 turn 已经开始输出 assistant 文本时，临时 bubble 隐藏，由真实文本承担视觉反馈。

## 状态规则

### Busy 判断

```ts
const isBusy = status === "submitted" || status === "streaming";
```

### 状态文案优先级

优先级从高到低：

1. 如果当前 turn 存在未完成 tool invocation：`正在执行：{toolLabel}...`
2. 否则如果 `status === "submitted"` 或 `status === "streaming"`：`AI 处理中...`
3. 其他状态：不显示 busy 状态

不再区分 `submitted` 的“正在处理”和 `streaming` 的“正在回复”。这两个阶段通常切换很快，拆成两种文案会造成轻微抖动；`AI 处理中...` 同时覆盖请求已提交、模型排队、模型回复和非工具流式输出阶段。用户真正需要区分的是“普通等待”与“正在执行具体工具”。

### 当前 turn 限定

未完成工具扫描必须限定在**最新一条用户消息之后**，不能扫描整个历史消息列表。

原因：AI Create 页是 stateless 前端消息回放。如果上一次异常中断后留下未完成 tool invocation，下一轮发送期间全局扫描可能误显示旧工具状态。

当前 turn 的建议定义：

```ts
const latestUserIndex = messages.reduce(
  (acc, message, index) => (message.role === "user" ? index : acc),
  -1,
);
const currentTurnMessages = latestUserIndex >= 0
  ? messages.slice(latestUserIndex + 1)
  : messages;
```

所有 pending tool 检测都只看 `currentTurnMessages`。

### Tool label 映射

复用或抽出当前 `ToolResultCard` 内部的工具名映射，避免一处显示“创建技能”、另一处显示原始 `create_skill_from_chat`。

建议映射：

```ts
function getStudioToolLabel(toolName: string): string {
  switch (toolName) {
    case "confirm_requirements": return "确认需求";
    case "create_skill_from_chat": return "创建技能";
    case "preview_skill": return "预览技能";
    case "test_skill_prompt": return "测试提示词";
    case "update_skill_prompt": return "更新技能";
    case "eval_skill": return "评估技能";
    default: return toolName;
  }
}
```

当前 `ToolResultCard` 已有部分映射，但缺少 `confirm_requirements`、`eval_skill`。本次可以顺手补齐，但不改变工具执行逻辑。

## 推荐实现细节

### Step 1：新增工具状态派生 helper

在 `ai-create/page.tsx` 中新增小 helper，先计算当前 turn，再只扫描当前 turn 内最新的未完成 tool invocation。

伪代码：

```ts
function getCurrentTurnMessages(messages: Message[]): Message[] {
  const latestUserIndex = messages.reduce(
    (acc, message, index) => (message.role === "user" ? index : acc),
    -1,
  );
  return latestUserIndex >= 0 ? messages.slice(latestUserIndex + 1) : messages;
}

function findLatestPendingStudioTool(messages: Message[]) {
  const turnMessages = getCurrentTurnMessages(messages);
  for (let i = turnMessages.length - 1; i >= 0; i--) {
    const message = turnMessages[i];
    if (message.role !== "assistant" || !Array.isArray(message.parts)) continue;

    for (let j = message.parts.length - 1; j >= 0; j--) {
      const part = message.parts[j];
      if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
      const inv = part.toolInvocation;
      if (inv.state !== "result") {
        return inv;
      }
    }
  }
  return null;
}
```

注意点：

- 扫描方向从后往前，拿当前 turn 最新未完成工具。
- 只用于展示，不参与业务控制。
- 类型收窄要保持 TypeScript 可通过，避免直接依赖过深的 AI SDK 内部类型。
- 当前 turn 通常只有少量消息；即使 `messages` 在 streaming 过程中频繁更新，扫描成本可接受。若未来 studio 对话长度显著增长，再优化为只扫描倒数最近一条 assistant message。

### Step 2：新增 busy label 派生

```ts
const busyStatus = useMemo(() => {
  if (status !== "submitted" && status !== "streaming") return null;

  const pendingTool = findLatestPendingStudioTool(messages);
  if (pendingTool?.toolName) {
    return `正在执行：${getStudioToolLabel(pendingTool.toolName)}...`;
  }

  return "AI 处理中...";
}, [messages, status]);
```

这比当前“最后一条消息无 content 才显示”更稳定。

短耗时工具（如 `confirm_requirements`、`preview_skill`）可能只短暂显示具体工具名。本次不引入 500ms 最短停留/延迟显示状态机，避免扩大改动；如后续评审认为闪烁不可接受，再增加 `pendingToolName` 延迟显示逻辑。

### Step 3：新增对话窗体内临时 assistant busy bubble（主反馈）

在消息列表末尾显示主反馈，建议堆叠顺序如下：

```text
[消息列表]                         // scroll area
  [user/assistant messages]
  [busyStatus 临时 assistant bubble] // 新增，不写入 messages
[sr-only aria-live announcer]       // 视觉隐藏，辅助技术播报
[error banner]                     // 现有 streamError/error
[pendingNote banner]               // 现有附件变更提示
[attachedFiles badges]             // 现有附件 badge
[form: paperclip + textarea + send] // 现有输入表单
```

busyStatus 跟随最新用户消息，最符合“对话正在回复”的心智。发送按钮 spinner 继续作为输入区的辅助确认。

```tsx
{showBusyStatusBubble ? (
  <div className="flex justify-start">
    <div
      aria-hidden="true"
      className="flex max-w-[85%] items-center gap-2 rounded-xl bg-muted px-4 py-3 text-sm text-muted-foreground"
    >
      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
      <span>{busyStatus}</span>
    </div>
  </div>
) : null}
<span className="sr-only" aria-live="polite" aria-atomic="true">
  {busyStatus ?? ""}
</span>
```

这是本修复的核心：不依赖 assistant message 是否已经出现，也不把临时状态写入真实 messages。当前 turn 一旦开始输出 assistant 文本，视觉 busy bubble 隐藏，由真实文本承担视觉反馈；sr-only announcer 仍可继续播报状态变化。

### Step 4：删除现有 fragile loading bubble

删除当前消息列表中的条件式 loading bubble：

```tsx
{(status === "submitted" || status === "streaming") &&
messages.length > 0 &&
!messages[messages.length - 1]?.content ? (
  ...
) : null}
```

不要保留这段 fragile 条件。新的临时 bubble 必须基于 `busyStatus`，不能再依赖“最后一条 message 是否有 content”。

### Step 5：发送按钮显示 loading spinner

当前 submit button 只在 disabled 时变灰。建议 busy 时显示 spinner：

```tsx
<Button type="submit" size="icon" disabled={!canSubmit} ...>
  {isLocked ? (
    <Loader2 className="h-4 w-4 animate-spin" />
  ) : (
    <Send className="h-4 w-4" />
  )}
</Button>
```

需要在 lucide import 中加入 `Loader2`。busy 时同时设置 `aria-label="AI 处理中"` 与 `title="AI 处理中"`，保证屏幕阅读器用户与视觉用户拿到一致语义。

### Step 6：保留现有错误与重试逻辑

现有 `streamError || error` banner 和 `reload()` 重试逻辑保留。busy 状态只在 `submitted/streaming` 时显示，`status === "error"` 后应自动消失，避免同时显示“正在处理”和错误。

## 不推荐方案

### 不推荐：先重构到 `ChatView`

虽然 AI Create 和普通 Chat 长期可以统一，但这次问题是一个局部 UX 缺口。把 AI Create 迁移到 `ChatView` 会牵涉：

- 普通 chat session 持久化
- studio toolset 选择
- `creation_token` 元数据化
- 附件角色模型
- 右侧 `InlineSkillEditor` 联动

这会显著扩大风险，不适合作为“发送后无反馈”问题的第一步修复。

### 不推荐：把后端首 byte 优化作为本次主路径

后端更早返回 ack/首 byte 与前端本地 busy 反馈并不互斥，未来可以继续优化。但本次问题的最小闭环是：用户点击发送后，前端必须立即基于本地状态显示反馈，不等待后端首 token。

### 不推荐：用 toast 作为主反馈

发送后 toast 一闪而过，不适合表达持续等待状态。主反馈应绑定在聊天窗口或输入区内。

## 验收标准

### 功能验收

1. 在 AI Create 页输入“帮我创建一个文本翻译技能”并发送后，Playwright `locator('[type=submit]').click()` 之后 200ms 内，对话窗体末尾显示 `AI 处理中...`。
2. 该反馈必须出现在最新用户消息之后，呈现为临时 assistant bubble，而不是输入框上方的表单状态行。
3. 当前消息列表底部不再显示旧的“思考中/生成中”fragile loading bubble。
4. 当模型开始流式输出 assistant 文本时，临时 busy bubble 隐藏，由真实 assistant 文本承担视觉反馈。
5. 当当前 turn 出现未完成工具调用时，界面显示“正在执行：确认需求/创建技能/更新技能...”等具体文案。
6. 如果历史消息里存在旧的未完成 tool invocation，新一轮发送时不得显示旧工具状态。
7. busy 状态结束后，loading 文案和 spinner 消失。
8. 请求失败后，现有错误 banner 和重试按钮仍正常出现。
9. 请求失败后点击“重试”（E2E 可用 `getByRole("button", { name: "重试" })` 或 `getByText("重试")`），重试期间对话窗体内再次显示 `AI 处理中...`，结束后消失；发送按钮 spinner 表现一致。
10. 发送期间不能重复提交；按钮显示 loading spinner，而不是静默 disabled。

### 回归验收

1. 附件选择和角色标注流程不变。
2. `confirm_requirements` 后的附件确认状态不变。
3. `create_skill_from_chat` 成功后仍能自动切换右侧 `InlineSkillEditor`。
4. `update_skill_prompt` 成功后仍能触发右侧编辑器 refresh。
5. 离开页面的未保存变更保护逻辑不变。

### 可访问性验收

1. 视觉 busy bubble 使用 `aria-hidden="true"`，并用常驻 `sr-only` 节点承载 `aria-live="polite"`。
2. loading 状态不只依赖颜色变化，必须有文字或 spinner。
3. busy 状态下发送按钮同时设置 `aria-label="AI 处理中"` 与 `title="AI 处理中"`。

## 测试计划

### 手工测试

1. 启动前端：`cd frontend && npm run dev`
2. 打开 `/skill-studio/ai-create?from=studio-start&returnTo=%2Fskill-studio`
3. 发送普通创建请求，观察提交后立即出现 busy 状态。
4. 上传/选择附件并发送，观察附件角色确认过程中的 busy 状态。
5. 走完整创建流程，确认创建成功卡片和右侧编辑器仍出现。
6. 人为断网或让请求失败，确认错误 banner 替代 busy 状态。
7. 使用浏览器 Network throttling 或后端 mock 延迟制造首 token 慢响应，确认等待期间对话窗体内持续显示 busy 状态。
8. 在一次异常/中断后继续发送新消息，确认不会显示上一轮残留的旧工具状态。

### E2E 测试

新增一条 Playwright e2e 文件：

```text
frontend/tests/e2e/ai-create-busy-feedback.spec.ts
```

现有 e2e 基建可直接使用：

- 登录态：`frontend/tests/e2e/global-setup.ts` 已登录并写入 storage state。
- API base：`frontend/tests/e2e/test-env.ts` 提供 `env.apiBaseUrl`。
- 路由 mock 先例：`frontend/tests/e2e/admin-document-access-audits.spec.ts` 已使用 `page.route(...)` 拦截 API。

不允许降级成只做手工测试或组件测试。本修复必须有 Playwright 回归屏障。

#### Case A：慢响应 fallback 文案

目标：请求发出后，即使后端迟迟没有首个有效回复，对话窗体末尾也能在 200ms 内显示 `AI 处理中...`。

mock 骨架：

```ts
await page.route(`${env.apiBaseUrl}/skill-studio/ai-create/messages`, async (route) => {
  await new Promise((resolve) => setTimeout(resolve, 1500));
  await route.fulfill({
    status: 200,
    body:
      '0:""\n' +
      'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n',
    headers: {
      "content-type": "text/plain; charset=utf-8",
      "x-vercel-ai-data-stream": "v1",
    },
  });
});
```

header/body 协议锚点：`backend/app/llm/data_stream_format.py` 的 `data_stream_headers()`、`format_text_delta()`、`format_finish()`。

断言：

1. 进入 `/skill-studio/ai-create?from=studio-start&returnTo=%2Fskill-studio`。
2. 输入文本并点击 submit。
3. `await expect(busyStatusLocator).toBeVisible({ timeout: 200 })`，文本为 `AI 处理中...`。
4. 断言发送按钮出现 loading spinner，并且 `aria-label` 与 `title` 均为 `AI 处理中`。
5. mock stream 结束后，断言 busy 状态和 spinner 消失。

#### Case B：pending tool 文案

目标：当前 turn 收到未完成 tool invocation 后，对话窗体末尾显示具体工具状态，例如 `正在执行：创建技能...`。

mock 必须返回 AI Data Stream tool-call chunk，覆盖前端 `useChat` 能形成 `tool-invocation` 且 `state !== "result"` 的最小片段。实施前先参考现有 `useChat`/AI SDK 数据流格式和后端 `format_tool_call_streaming_start`、`format_tool_call` 输出，确定最小可用 chunk；不要把 pending tool 分支只留给手工测试。

Case B chunk 协议锚点：`backend/app/llm/data_stream_format.py` 中 `b:` 对应 `format_tool_call_streaming_start()`，`9:` 对应 `format_tool_call()`，结束时仍需 `d:` finish chunk。headers 使用与 Case A 相同的 `text/plain; charset=utf-8` 和 `x-vercel-ai-data-stream: v1`。

断言：

1. 点击发送后先出现 `AI 处理中...`。
2. 收到 pending tool chunk 后出现 `正在执行：创建技能...`。
3. 如果历史消息里存在旧 pending tool，新一轮发送时不显示旧工具名。

说明：Case A 不需要完整合规地模拟所有 SSE/tool chunk；只需要延迟 fulfill 即可覆盖 busy fallback 的可见性。Case B 必须覆盖 pending tool 分支。如果实现中发现 AI SDK data stream mock 不稳定，PR 需要明确记录原因，并补一个能够自动验证 `findLatestPendingStudioTool()` 当前 turn 行为的测试，不能只依赖手工测试。

### 静态校验

建议至少运行：

```bash
cd frontend
npm run build
```

如果构建耗时或本地依赖状态不佳，至少运行 TypeScript/ESLint 对应项目命令；若项目没有独立 lint/typecheck 脚本，则记录无法单独运行的原因。

## 风险与缓解

### 风险 1：AI SDK message parts 类型收窄编译失败

缓解：helper 中保持保守类型判断，参考现有 `ToolResultCard` 和 `normalizeStudioMessages()` 的写法，不引入复杂泛型。

### 风险 2：busy bubble 文案短暂闪烁

缓解：本次合并 `submitted/streaming` 为统一文案 `AI 处理中...`，只在 pending tool 出现时切换到具体工具文案。短耗时工具可能一闪而过；如二次评审要求，可增加 500ms 后才显示具体工具名的延迟逻辑。

### 风险 3：工具名映射遗漏

缓解：未知工具 fallback 显示原始 toolName，不阻塞功能。已知 studio tools 在映射中补齐。

### 风险 4：状态不消失

缓解：busy 状态只依赖 `status === "submitted" || status === "streaming"`。只要 `useChat` 进入 `ready/error`，状态自然消失。

### 风险 5：streaming 时重复扫描 messages

缓解：当前 turn 消息量很小，`findLatestPendingStudioTool()` 从后往前扫描成本可接受。若后续 studio 对话变长，再优化为缓存 latest user index 或只扫描最近 assistant message。

## 建议实施顺序

1. 抽出 `getStudioToolLabel()`，让 `ToolResultCard` 与 busy 状态共用。
2. 增加 `getCurrentTurnMessages()`、`findLatestPendingStudioTool()` helper。
3. 增加两档 `busyStatus` 派生：pending tool / `AI 处理中...`。
4. 在消息列表末尾新增临时 assistant busy bubble，作为主反馈；当前 turn 已有 assistant 文本时隐藏该 bubble。
5. 发送按钮 busy 时改为 `Loader2` spinner，并补可访问名称。
6. 删除现有 fragile loading bubble，不再依赖“最后一条 message 是否有 content”。
7. 补一条 busy visibility e2e 文件，覆盖慢响应 fallback、pending tool、assistant text streaming 与 retry case。
8. 手工走一遍创建 skill 主流程和慢响应场景。
9. 运行前端构建或记录无法构建原因。

## Claude 评审重点

请重点评审：

1. 这个方案是否足够小，是否避免了不必要的 Chat 统一化重构。
2. 使用渲染层临时 assistant bubble + 按钮 spinner，是否比输入区状态行更符合聊天体验。
3. 两档 `busyStatus`（pending tool / `AI 处理中...`）是否足够表达等待状态。
4. TypeScript 类型收窄方案是否稳妥。
5. 当前 turn 限定是否足以避免旧 pending tool 误显示。
6. 验收标准是否覆盖了附件角色确认、skill 创建成功、右侧编辑器刷新这些 AI Create 特有路径。
