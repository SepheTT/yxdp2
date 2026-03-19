# 交互式 Artifact UI 系统 — 技术方案 v17（终版）

> 状态：待实现，评审已收口（十七轮 Codex 评审）
> 日期：2026-03-17

## 修订历史

| 版本 | 核心修订 |
|------|---------|
| v16→v17 | 全文同步流式行为：删旧"源码+生成中"、complete=false 标为 Phase 2 预留、验收 #2 改写、checklist 说明同步 |
| v15→v16 | streaming 时不解析 artifact（P1）、#15/#16 纳入 PR checklist、case 数修正 |
| v14→v15 | 前端也限最后一个 text part 解析 artifact（P1）、补中间轮误输出负向验收、/features 非 2xx 明确为已接受盲区 |
| v13→v14 | artifact 限最终轮提取（P1）、删错误推论、prompt 补最终轮规则、测试补 tool-round 场景 |
| v12→v13 | artifact 契约改"每 DB row"（P1）、prompt 补 type=html 硬规则（P2）、签字改 PR checklist（P2）、语法失配加日志（P2） |
| v11→v12 | Phase 1 范围收缩为仅 html（P1）、手工验证签字口径（P1）、prompt 补属性顺序规则（P2）、工时修正（P2） |
| v10→v11 | 伪代码 art_type 覆盖修复（P1）、属性顺序冻结（P1）、半截标签测试（P2）、flag 非 2xx 观测说明（P2）、case 数对齐（P2） |
| v9→v10 | 流式未闭合加正则验证（P1）、未知 type 后端归一化 code（P1）、渲染级测试正式风险接受（P1）、首屏验收收紧（P2） |
| v8→v9 | 测试表同步严格规则（P1）、未闭合 vs malformed 唯一区分（P1）、渲染级测试明确手工-only + 风险说明（P1）、flag 失败加观测项（P2）、case 数对齐（P2） |
| v7→v8 | 提取规则收紧为 open==1&&close==1（P0）、未知属性改不识别（P1）、flag 失败加 console.warn（P1）、测试补 unknown-attr/no-type/multi-artifact 边界（P2） |
| v6→v7 | `</artifact>` 检测改提取前扫描（P0）、flag catch+默认（P1）、comparator 顺序（P1）、前后端语法统一（P1）、首屏表述修正（P2） |
| v5→v6 | flag+memo 修复、`</artifact>` 协议规避、多 iframe 验收 |

## Phase 1 范围

**仅 `type="html"`**。标准代码块 + 现有 CodeArtifact 已覆盖代码展示，不需要 `<artifact type="code">`。未知 type 后端归一化为 `"code"` 保留（纯容错/前向兼容，不作为产品能力，不纳入验收）。

## 1. 数据契约（冻结）

body fragment。超长（>50k）后端不提取 + 前端不识别。title 单行 ≤100 字符，禁止 `"<>]:\n`，提取前先清洗。

**artifact 提取时机**：仅对**最终轮 assistant text**（即流式结束、无后续工具调用的最后一次 `append_message`）执行 `extract_artifact`。中间轮（工具调用前的 assistant text）即使包含 `<artifact>` 标签也不提取——这些中间轮的文本通常是"我来帮你..."之类的过渡语句，不应产出交互式 UI。

这避免了 `core_to_ui_messages` 合并多个 assistant text rows 时出现多 artifact 的问题——因为只有最后一个 row 可能有 `artifact_json`。

## 2. 安全模型（冻结）

`sandbox="allow-scripts"`，CSP `default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:`。

## 3. 历史上下文闭环

DB 新增 `artifact_json`。chat_service.py SELECT/INSERT 加列。core_to_ui_messages 还原 `<artifact>` 标签。build_core_messages_for_llm 基于 artifact_json 生成摘要。

## 4. 提取安全规则（冻结）

### 唯一规则

**仅在 `open_count == 1 && close_count == 1` 时提取**。其他情况一律不提取，正文原样保留。

这一条覆盖所有风险场景：
- 字面 `</artifact>` 在内容中 → close_count > 1 → 不提取
- 多个 artifact → open_count > 1 → 不提取
- 嵌套 artifact → open_count > 1 → 不提取
- 不完整标签 → close_count == 0 → 不提取

**前端 parser 同样适用**，但需区分两种场景：

| 场景 | open_count | close_count | 行为 |
|------|-----------|-------------|------|
| 流式未闭合（正在生成） | 1 | 0 | parser 返回 `complete=false`（**Phase 2 预留能力**，Phase 1 不会被 UI 调用——streaming 时一律不解析） |
| 正常完成 | 1 | 1 | artifact segment, complete=true |
| 其他所有 malformed | ≠1 或 >1 | 任意 | **整段 text**（不识别为 artifact） |

**唯一区分规则**：`open=1, close=0` 且开始标签已**完整匹配冻结正则** `<artifact\s+type="([^"]+)"(?:\s+title="([^"]*)")?\s*>` 时才是合法流式中间态。半截标签（如 `<artifact typ`）、单引号、未知属性等不满足正则的情况一律当 text。后端提取只在 `(1,1)` 时执行（不存在流式场景）。

### 算法

```python
import re

_ARTIFACT_RE = re.compile(
    r'<artifact\s+type="([^"]+)"(?:\s+title="([^"]*)")?\s*>([\s\S]*?)</artifact>'
)

def extract_artifact(raw_text: str) -> tuple[str, dict | None]:
    """提取 artifact。仅在恰好 1 开 1 闭时提取，否则原样返回。"""
    open_count = len(re.findall(r'<artifact\s', raw_text))
    close_count = raw_text.count('</artifact>')

    if open_count != 1 or close_count != 1:
        if open_count > 0:
            logger.warning("artifact tags malformed (open=%d close=%d), skipping", open_count, close_count)
        return raw_text, None

    match = _ARTIFACT_RE.search(raw_text)
    if not match:
        # open/close 计数通过但正则不匹配 → 语法漂移（属性顺序/格式不对）
        logger.info("artifact start tag present but syntax invalid, skipping")
        return raw_text, None

    # 未知 type 归一化为 "code"（与前端解析行为一致）
    KNOWN_TYPES = {"html", "code"}
    raw_type = match.group(1)
    art_type = raw_type if raw_type in KNOWN_TYPES else "code"

    title = _sanitize_title(match.group(2) or "")
    content = match.group(3)

    # 5. 超长检查
    if len(content) > 50_000:
        logger.info("artifact too large (%d chars), skipping extraction", len(content))
        return raw_text, None

    # 6. 提取成功
    placeholder = f'[artifact:{art_type}:{title}]'
    new_text = raw_text[:match.start()] + placeholder + raw_text[match.end():]
    artifact = {"type": art_type, "title": title, "content": content}
    return new_text, artifact
```

**关键**：步骤 2 在 regex 匹配之前，用纯计数判断。`open_count=1, close_count≠1` → 内容含字面 `</artifact>` 或标签不完整 → 整体降级不提取。

## 5. `<artifact>` 开始标签语法（前后端统一，冻结）

| 语法 | 行为 | 前端 parser | 后端 extract |
|------|------|------------|-------------|
| `<artifact type="html" title="标题">` | 正常识别 | ✅ | ✅ |
| `<artifact type="html">` (无 title) | title="" | ✅ | ✅ |
| `<artifact type='html'>` (单引号) | **不识别** | text | 不提取 |
| `<artifact type="html" foo="bar">` (未知属性) | **不识别** | text | 不提取 |
| `<artifact>` (无 type) | **不识别** | text | 不提取 |

**前后端用同一正则**：`<artifact\s+type="([^"]+)"(?:\s+title="([^"]*)")?\s*>`。

严格约束：
- 只接受 `type`（必填）和 `title`（可选）
- **属性顺序固定**：`type` 在前，`title` 在后。`<artifact title="x" type="html">` 不识别
- 任何额外属性导致不识别
- System prompt 中已明确语法示例，模型会按此顺序输出

## 6. Feature Flag + MessageBubble memo

### 6.1 后端

```python
# config.py
feature_chat_artifacts: bool  # 默认 false
# features.py
return { ..., "chat_artifacts": s.feature_chat_artifacts }
```

### 6.2 前端接线（冻结）

```tsx
// page.tsx
const [chatArtifactsEnabled, setChatArtifactsEnabled] = useState(false);
useEffect(() => {
  getFeatureFlags()
    .then(flags => setChatArtifactsEnabled(flags.chat_artifacts ?? false))
    .catch(() => { console.warn("Failed to fetch chat_artifacts flag, artifacts disabled"); });
}, []);
```

接受与 layout 重复请求（Phase 1 刻意取舍，避免引入 Context）。请求失败 → artifact 功能关闭（fail-closed），不影响 chat 核心功能，不重试。

### 6.3 MessageBubble comparator 修复（顺序冻结）

```tsx
// page.tsx L577 — comparator 重写
}, (prev, next) => {
  // 1. flag 变化必须重渲染（必须在 identity fast-path 之前）
  if (prev.chatArtifactsEnabled !== next.chatArtifactsEnabled) return false;

  // 2. identity fast-path
  if (prev.message === next.message && prev.isStreaming === next.isStreaming) return true;

  // 3. 原有深度比较 ...
  if (prev.message.id !== next.message.id) return false;
  const prevParts = prev.message.parts || [];
  const nextParts = next.message.parts || [];
  if (prevParts.length !== nextParts.length) return false;
  // ...
});
```

**关键**：`chatArtifactsEnabled` 比较**在 `prev.message === next.message` 之前**。否则 identity fast-path 会跳过 flag 变化。

### 6.4 首屏行为

flag 加载前（可能几十毫秒到几百毫秒），用户可能看到 `<artifact>` 标签原文。flag 加载后 comparator 触发重渲染 → 切换为 iframe 预览。**可接受的短暂过渡**。

### 6.5 回滚

| 级别 | 操作 |
|------|------|
| 紧急止损 | `FEATURE_CHAT_ARTIFACTS=false` |
| 稳定降级 | 同时删 ARTIFACT_INSTRUCTION |

## 7. ArtifactCard

内部 `useState` 管展开态。不做全局互斥。

**默认展开判定**：MessageBubble 传入 `isLatestAssistantMessage: boolean` prop（page.tsx 计算：当前 message 是 messages 数组中最后一个 role=assistant 的消息）。ArtifactCard 根据此 prop 决定初始状态：
- `isLatestAssistantMessage=true` → 默认展开
- `isLatestAssistantMessage=false`（历史消息） → 默认折叠

MessageBubble comparator 已有 `message` identity 比较，此 prop 随 messages 数组变化自然更新，无需额外处理。

## 8. 流式渲染

**Phase 1 不做流式 artifact 预览**。streaming 期间所有 text part 走 MarkdownRenderer，用户看到 `<artifact>` 标签作为原始文本逐字出现。流结束后（`isStreaming=false`）最后一个 text part 解析 artifact → 挂载 iframe。

### 前端 artifact 解析时机（冻结）

**两条规则**：
1. **`isStreaming=true` 时一律不解析 artifact**——所有 text part 走 MarkdownRenderer
2. **`isStreaming=false` 时只对最后一个 text part 解析 artifact**——前面的 text part 走 MarkdownRenderer

```tsx
// MessageBubble 中遍历 parts
{message.parts.map((part, i) => {
  if (part.type === "text") {
    const isLastTextPart = !message.parts.slice(i + 1).some(p => p.type === "text");
    if (chatArtifactsEnabled && !isStreaming && isLastTextPart) {
      const segments = parseMessageSegments(part.text);
      ...
    } else {
      return <MarkdownRenderer content={part.text} />;
    }
  }
})}
```

**行为**：
- 流式输出中 → 用户看到 `<artifact>` 标签作为 Markdown 文本实时出现（不闪现 iframe）
- 流式结束 → `isStreaming` 变 false → comparator 触发重渲染 → 最后一个 text part 解析出 artifact → 挂载 iframe
- 中间轮 text → 始终纯文本（不是最后一个 text part）
- **实时和历史行为完全一致**：都是对最后 text part 的完成态解析

**代价**：用户在流式期间看不到 artifact 实时预览（只能看到标签文本），流结束后才出现 iframe。这是为了保证中间轮不误渲染而做的明确取舍。Phase 2 可通过后端流式信号实现流式 artifact 预览。

## 9. 错误处理

可检测：空内容、iframe load 超时 10s → 回退源码。不可检测（静默）：CSP 拦截、JS 异常。

## 10. System Prompt

```python
ARTIFACT_INSTRUCTION = """
## Artifact 能力

当用户明确要求创建可交互的组件时：

<artifact type="html" title="标题">
body fragment
</artifact>

规则：
- CSS/JS 必须内联，禁止任何外部 URL
- 禁止在 artifact 内容中包含字面 </artifact>（如需此字符串请拆分）
- type 只允许 "html"，不要使用其他类型
- 每条回复最多 1 个 artifact，仅在用户明确要求时使用
- artifact 只能出现在最终回复中（使用工具后的中间文本不要包含 artifact）
- title 限单行纯文本 ≤100 字符
- 属性顺序固定：type 在前，title 在后（`<artifact type="html" title="标题">`）
- 超长（>50k）改用标准代码块
"""
```

## 11. 解析器协议

| 场景 | 行为 |
|------|------|
| 正常闭合 | artifact segment |
| 流式未闭合 (open=1, close=0) | parser 返回 `complete=false`（**Phase 2 预留**，Phase 1 UI 不调用此路径） |
| 流式半截标签 | text |
| 未知 type | 降级 code |
| 嵌套 `<artifact>` (open>1) | 整段 text |
| `</artifact>` 字面 (close>1) | 整段 text |
| > 50k | text |
| 多个 artifact (open>1) | 整段 text |
| 缺 title | title="" |
| 单引号属性 | 不识别，text |
| 无 type | 不识别，text |

## 12. 文件变更清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `frontend/src/components/chat/parseArtifacts.ts` | **新建** | ~80 行 |
| `frontend/src/components/chat/parseArtifacts.test.ts` | **新建** | ~120 行（15 case） |
| `frontend/src/components/chat/wrapHtmlArtifact.ts` | **新建** | ~15 行 |
| `frontend/src/components/chat/ArtifactCard.tsx` | **新建** | ~180 行 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | 修改 | flag + MessageBubble comparator 重写 + text part 分支（~35 行） |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 修改 | wrapHtmlArtifact + interactive sandbox + ArtifactPanelData.interactive（~12 行） |
| `frontend/src/lib/api.ts` | 修改 | FeatureFlags 补 chat_artifacts（~1 行） |
| `frontend/package.json` | 修改 | devDeps 加 tsx，scripts 加 test:artifacts（~2 行） |
| `backend/app/api/v1/chat.py` | 修改 | prompt + extract_artifact()（~60 行） |
| `backend/app/api/v1/features.py` | 修改 | chat_artifacts（~1 行） |
| `backend/app/services/chat_service.py` | 修改 | SELECT + INSERT 加 artifact_json（~4 行） |
| `backend/app/services/chat_message_adapter.py` | 修改 | 还原 + 摘要（~25 行） |
| `backend/app/core/config.py` | 修改 | feature_chat_artifacts（~2 行） |
| `backend/app/core/database_pg.py` | 修改 | artifact_json 列（~2 行） |
| `backend/tests/unit/test_chat_artifact.py` | **新建** | ~140 行（14 case） |

**总计**：5 新建 + 10 修改，约 650+ 行（parser 边界处理和测试不确定性较高）。

## 13. 测试计划

### 后端单测（`test_chat_artifact.py`）

| 测试 |
|------|
| 正常提取 → placeholder + artifact_json |
| 无 artifact → 不变 |
| 多 artifact (open>1) → 不提取，整体降级 |
| 超 50k → 不提取 |
| **`</artifact>` 违规（open=1, close=2）→ 不提取** |
| title 清洗 |
| roundtrip：提取 → INSERT → SELECT → core_to_ui 还原 |
| 摘要基于 artifact_json |
| 单引号属性 → 不提取 |
| 未知属性 `foo="bar"` → 不提取 |
| 无 type → 不提取 |
| open=2, close=2 → 不提取（整体降级） |
| 未知 type "svg" → artifact_json.type 归一化为 "code" |
| 中间轮 assistant text 含 artifact → 不提取（仅最终轮提取） |

### 前端纯函数测试（`parseArtifacts.test.ts`）

| 测试 |
|------|
| 纯文本 |
| text + artifact + text |
| 未闭合 → complete=false（Phase 2 预留，Phase 1 parser 支持但 UI 不消费） |
| 未知 type → code |
| 空 content |
| 多 artifact (open>1) → 整段 text |
| 嵌套 (open>1) → 整段 text |
| > 50k → text |
| 缺 title → title="" |
| 单引号 → text |
| 未知属性 → text |
| 无 type → text |
| open=1, close=2（字面 `</artifact>`）→ 整段 text |
| 半截开始标签（`<artifact typ`）→ text |
| 属性顺序反转（`<artifact title="x" type="html">`）→ text |

### 渲染级验证——正式接受的发布风险

**无渲染级自动化测试**。当前前端无 DOM 测试框架，搭建成本超出 Phase 1 范围。

**已接受的发布风险**。以下高风险路径仅靠手工验收。**合并前需第二人在 PR 描述的 `Artifact QA Checklist` 中逐项勾选 #3/#8/#14/#15/#16 通过**：
- `chatArtifactsEnabled` 异步加载 → memo comparator 触发重渲染（#14）
- 刷新页面后历史消息 artifact 还原（#8）
- 带工具调用的回复：最终文本 artifact 正常，中间文本不解析（#15/#16）
- 流式结束后自动解析并切换为 iframe（#3）
- 首屏 flag 过渡：/features 返回后自动从纯文本切为 artifact（#14）

**后续**：Phase 2 评估是否引入 Vitest + testing-library，补渲染级 smoke。（不需要手动刷新/交互）

### 手工验收

| # | 场景 | 预期 |
|---|------|------|
| 1 | html artifact | 交互式 iframe |
| 2 | 流式输出中 | 标签作为原始文本逐字出现（不渲染 iframe） |
| 3 | 流式结束 | 自动解析并切换为 iframe 预览 |
| 4 | 面板打开 | ArtifactPanel 侧栏 |
| 5 | JS 交互 | 正常 |
| 6 | 外链 script | CSP 静默阻止 |
| 7 | parent 访问 | sandbox 阻止 |
| 8 | **刷新页面** | 历史还原正常 |
| 9 | 多轮对话 | content 不膨胀 |
| 10 | flag=false | 纯文本 |
| 11 | 超 50k | 原文 |
| 12 | 移动端 | Dialog |
| 13 | 连续展开 3 个 | 页面无浏览器假死，交互仍可点击 |
| 14 | **flag 首屏过渡** | 单次 /features 返回后自动完成切换，不需要用户再次输入/刷新/点击 |
| 15 | **带工具调用的回复** | 最终文本含 artifact → 正常渲染；中间文本不解析 artifact |
| 16 | **中间轮误输出 artifact**（负向） | 即使模型中间文本含合法 `<artifact>` 标签，live UI 和刷新后都显示为纯文本 |
| 17 | 编辑/导出 | 不在本期范围 |

## 14. 观测

| 指标 | 来源 | 阈值 |
|------|------|------|
| artifact 生成率 | `artifact_json IS NOT NULL` | 突降 0 → 检查 |
| content 长度 | `length(content)` | 验证脱离 |
| 超长降级 | `logger.info` | > 10/天 → 调 prompt |
| `</artifact>` 违规降级 | `logger.warning` | > 0 → 检查 prompt |
| iframe 超时 | 前端 console.warn | 人工巡检 |
| flag fetch 失败（网络异常） | page.tsx catch 中 console.warn | 人工巡检 |
| flag fetch 非 2xx（静默降级） | getFeatureFlags() 返回默认值，**无告警信号** | **已接受的观测盲区**——HTTP 失败静默关闭 artifact，Phase 1 不补埋点，与 layout chat flag 行为一致 |
| 语法漂移（start tag invalid） | 后端 `logger.info` | 持续出现 → prompt 修正或正则放宽 |
