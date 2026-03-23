# Plan: Skill Output -> Stored HTML Artifact 直达机制（修订版）

## Context

当 deep_agent skill 生成大型 HTML 输出时，当前 chat 路径存在两个真实问题：

1. 大 HTML 被放进 `run_skill` tool result，左侧 tool card 会带出大段 raw JSON
2. 后续 LLM 需要中继 HTML，容易在 `max_tokens=8000` 和 `_truncate_tool_result()` 两处被截断

当前仓库里还有两个必须纳入设计的事实：

- 普通 chat 和 pinned skill 是两条不同的执行链路，二者都可能返回 skill HTML
- 前端 API 访问主要依赖 `Authorization: Bearer ...`，不能把受保护资源简单塞给 `iframe src`

所以本次修订版不再走“assistant 消息里嵌 `<artifact contentUrl=...>`”或“直接 iframe 指向下载端点”的方案，而是改成：

**tool_result 只返回摘要 + artifact 元数据，前端在需要渲染时用带鉴权的 fetch 拉取 HTML 内容。**

---

## V1 Scope

### 本轮要解决

- 仅解决 **大型 HTML skill 输出** 在 chat 中的完整展示问题
- 覆盖 **普通 chat run_skill** 和 **pinned skill** 两条链路
- 保证 **live streaming** 和 **页面刷新后的历史回放** 行为一致
- 保证 artifact 内容 **不再进入 LLM relay 路径**
- 保证 artifact 内容访问 **有鉴权**

### 本轮明确不做

- 不新增 SSE artifact 专用事件
- 不新增 `<artifact contentUrl="...">` 新语法
- 不改现有 assistant 文本 `<artifact>...</artifact>` 解析链路
- 不把 markdown 一起并入 stored artifact 方案；markdown 继续走现有路径

---

## 核心决策

### 1. 单一事实源 = tool_result

skill 产生的大 HTML 不再通过 assistant 文本 relay，也不额外写一条 assistant artifact 消息。

普通 chat 和 pinned skill 都统一输出同一个增强版 `tool_result` JSON：

```json
{
  "skill_name": "frontend-slides",
  "output": "[技能已生成 HTML 演示文稿，约 27 KB]",
  "output_format": "text",
  "original_output_format": "html",
  "run_id": "uuid",
  "runtime_mode": "deep_agent",
  "inline_artifact": {
    "kind": "stored_html",
    "artifact_type": "html",
    "title": "frontend-slides 输出",
    "run_id": "uuid",
    "filename": "_chat_output.html",
    "summary": "[技能已生成 HTML 演示文稿，约 27 KB]",
    "size_bytes": 27654,
    "source": "stdout_html"
  },
  "artifacts": []
}
```

约束：

- `output` 永远是给 LLM 和 UI 摘要区看的短文本，不再放完整大 HTML
- `output_format` 描述 `output` 本身，所以 stored artifact 场景固定为 `"text"`
- `original_output_format` 只用于前端判断“原始产物是不是 HTML”
- `inline_artifact` 只在“大 HTML 已落盘”的情况下出现

### 2. 优先复用已有 artifact 文件；没有才补存 stdout HTML

优先级固定如下：

1. 如果 `run_skill_sync()` 返回的 `artifacts[]` 中已经有持久化的 `.html` 文件，直接选它作为 `inline_artifact`
2. 否则，如果 `output` 被 `_detect_output_format()` 判断为 HTML 且长度超过阈值（V1 设为 `4000` 字符），把 stdout HTML 额外持久化成 `storage/artifacts/{run_id}/_chat_output.html`
3. 其他情况保持现状，不创建 `inline_artifact`

这样可以避免短期/长期两套完全不同的数据源：

- deep_agent 已经把 `/output/*.html` 产物通过 `_persist_artifacts()` 落盘时，直接复用
- 只有“HTML 只存在于 stdout”时，才补写 `_chat_output.html`

### 3. 前端渲染时再拉取 HTML，且必须带鉴权

前端不再使用：

- `iframe src=/api/v1/chat/artifacts/...`
- `<a href=/api/v1/chat/artifacts/...>` 直接下载

而是统一走带 `userHeaders()` 的 fetch：

1. 打开 artifact panel 时，请求 `/api/v1/chat/artifacts/{run_id}/{filename}`
2. 带 `Authorization` 头拉取 HTML 文本
3. 前端拿到文本后，用现有 `wrapHtmlArtifact()` 包装，再放到 iframe `srcDoc`
4. 下载按钮也走 authenticated fetch + blob download

这样能同时解决：

- 资源访问鉴权
- live path 与 history path 一致
- 不依赖浏览器给 iframe 或 `<a>` 自动带认证 header

### 4. 普通 chat 和 pinned skill 共用同一打包逻辑

不允许两条链路各自拼自己的 tool result 结构。

新增一个共享 helper，负责：

- 选择/补存 HTML artifact
- 生成 `output` 摘要
- 生成 `inline_artifact`
- 返回统一 `tool_result_data`

普通 chat 的 `execute_run_skill()` 和 pinned skill 的专用执行器都调用这一个 helper。

---

## 后端改动

### 1. 新增 shared helper：skill run 结果 -> chat tool_result

新增文件：

- `backend/app/services/chat_inline_artifact_service.py`

新增职责：

- `build_skill_tool_result(skill_name, run_result, *, html_threshold_chars=4000) -> dict`
- `select_existing_html_artifact(run_result) -> dict | None`
- `persist_stdout_html_artifact(run_id, html_text) -> dict`
- `build_skill_output_summary(...) -> str`

行为约束：

- `persist_stdout_html_artifact()` 只写 `storage/artifacts/{run_id}/_chat_output.html`
- 文件名固定，便于定位和幂等处理
- `size_bytes` 以实际字节数回填到 `inline_artifact`
- 若写文件失败，降级为现有行为并附带 warning，不让 run_skill 整体失败

### 2. `chat_tools.py`：普通 chat run_skill 改为返回增强版 tool_result

修改文件：

- `backend/app/llm/chat_tools.py`

改动：

- 在 `execute_run_skill()` 中移除“大 HTML 直接塞回 output”的默认返回思路
- 调用 `build_skill_tool_result(...)`
- 当存在 `inline_artifact` 时，返回摘要文本 + metadata，不返回完整 HTML
- 小 HTML / text / markdown 保持现有返回结构

注意：

- 这里不新增 assistant artifact message
- 这里不新增 SSE artifact event
- 这里只改变 tool result payload

### 3. `chat.py`：pinned skill 复用同一 helper

修改文件：

- `backend/app/api/v1/chat.py`

改动：

- pinned skill 路径不再自己手搓 `tool_result_data`
- 改为调用 `build_skill_tool_result(...)`
- 对于存在 `inline_artifact` 的场景，assistant summary 也使用摘要文本，不再写 `output[:2000]`

目标：

- 普通 chat 和 pinned skill 的 tool_result contract 完全一致
- 两条链路的前端逻辑不再分叉

### 4. `/chat/artifacts/{run_id}/{filename}` 端点补鉴权与 owner 校验

修改文件：

- `backend/app/api/v1/chat.py`

改动：

- 给路由增加 `current_user = Depends(get_current_user)` 或等价依赖
- 校验 `general_runs.run_id = {run_id}` 对应的 `user_id`
- 规则：owner 可读，admin 可读，其他用户 404/403
- 增加 `download` 查询参数：
  - 默认 `download=0`：按 inline render 语义返回文件
  - `download=1`：按 attachment 语义返回文件

实现要求：

- `run_id` 的权威来源统一定义为 `general_runs.run_id`
- 普通 chat `run_skill` 和 pinned skill 都是通过 `run_skill_sync()` 执行，而 `run_skill_sync()` 会先写入 `general_runs`
- 因此本端点的 owner 校验只查 `general_runs(user_id)`，不再额外回查 `chat_messages`
- 若 `run_id` 在 `general_runs` 中不存在，直接按不存在资源处理（404）
- 不再无条件传 `filename=...` 触发默认 attachment 语义
- 对 HTML 文本 fetch 场景，允许前端拿到原始内容即可

### 5. 幂等与一致性

本次 plan 明确采用以下顺序：

1. skill run 完成
2. 共享 helper 选择已有 HTML artifact，或补写 `_chat_output.html`
3. 生成最终 `tool_result_data`
4. 再持久化 `tool_result`

约束：

- 不新增第二条 assistant artifact message，因此不引入新的 message 去重问题
- `tool_result` 仍由现有 `append_tool_result_if_absent()` 负责幂等
- `_chat_output.html` 只以 `run_id + 固定文件名` 写一次，同一 run 重入时覆盖同名文件即可

---

## 前端改动

### 1. ToolInvocationCard 成为 stored HTML 的主消费方

修改文件：

- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

改动：

- 在 `ToolInvocationCard` 中解析 `parsedResult.inline_artifact`
- 当 `inline_artifact.kind === "stored_html"` 时：
  - tool card 不再显示大段 JSON
  - 显示摘要、类型 badge、打开按钮、下载按钮
  - 保留 warnings 展示

这里是 V1 的核心 UI 入口。

### 2. auto-open 逻辑同时支持 live 和 history

修改文件：

- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

改动点有两个：

- 页面初次加载历史消息时，只扫描**最后一个** `run_skill` tool_result，若存在 `inline_artifact`，自动打开 artifact panel
- live streaming 中，如果连续多次运行 skill，也只对**最新完成的一次** `inline_artifact` 自动打开 panel

这样可以保证：

- 刷新页面后行为一致
- live path 和 history path 不再分叉
- 自动打开行为可预测，不会因为一个会话里有多个旧 artifact 而连续抢焦点

补充约束：

- auto-open 只负责“最后一个 stored HTML artifact”
- 会话中更早的 artifact 仍然保留在各自的 `ToolInvocationCard` 中，用户可随时点开

### 3. `ArtifactPanel` 支持“远端受保护 HTML artifact”

修改文件：

- `frontend/src/components/chat/ArtifactPanel.tsx`
- `frontend/src/lib/api.ts`

新增能力：

- `ArtifactPanelData` 扩展为两种模式：
  - 现有 inline 模式：`code` 直接在前端已有
  - 新的 stored-html 模式：只保存 `runId`、`filename`、`title`、`summary`

stored-html 模式行为：

1. `useEffect` 中通过 `fetchChatArtifactText(runId, filename)` 拉取 HTML
2. fetch 时使用 `userHeaders()`
3. 拉到内容后复用现有 `wrapHtmlArtifact()` 与 iframe `srcDoc`
4. 面板关闭前不把 HTML 写回消息内容

错误处理：

- 401/403：显示“无权访问该 artifact”
- 404：显示“artifact 文件不存在”
- 拉取失败：显示重试按钮和摘要文本

### 4. 下载统一改成 authenticated fetch

修改文件：

- `frontend/src/lib/api.ts`
- `frontend/src/components/chat/ArtifactPanel.tsx`
- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

新增：

- `downloadChatArtifact(runId, filename, suggestedName)`

行为：

- 使用 `fetch(..., { headers: userHeaders() })`
- 拿到 blob 后触发浏览器下载
- 不再依赖裸 `<a href>` 访问受保护 artifact URL

### 5. 本轮不改 `parseArtifacts.ts` / `ArtifactCard.tsx`

原因：

- V1 的 stored artifact 入口在 tool_result，不在 assistant 文本
- 现有 `<artifact>...</artifact>` 逻辑仍保留，用于 LLM 自己生成的小 artifact
- 这样可以把改动范围收束在真正消费 `run_skill` 结果的组件上

---

## 数据流（修订后）

### 普通 chat

```text
deep_agent skill 执行
  ↓
run_skill_sync()
  ↓ output / artifacts / run_id
chat_inline_artifact_service.build_skill_tool_result()
  ├─ 优先复用已有 html artifact
  ├─ 否则必要时补写 _chat_output.html
  └─ 返回 summary + inline_artifact metadata
chat.py tool loop
  ├─ SSE 发送普通 tool_result（小 JSON）
  ├─ llm_messages 只看到摘要 JSON
  └─ LLM 最终回复不再 relay HTML
前端 ToolInvocationCard
  ├─ 识别 inline_artifact
  ├─ 自动打开 ArtifactPanel
  └─ ArtifactPanel 带鉴权 fetch HTML 再渲染
```

### pinned skill

```text
pinned skill 执行
  ↓
run_skill_sync()
  ↓
chat_inline_artifact_service.build_skill_tool_result()
  ↓
写 tool_result + assistant 摘要
  ↓
前端复用同一 inline_artifact UI 逻辑
```

---

## 关键文件清单

| 文件 | 改动 |
|------|------|
| `backend/app/services/chat_inline_artifact_service.py` | 新增 shared helper，统一生成 stored-html tool_result |
| `backend/app/llm/chat_tools.py` | 普通 chat run_skill 改为返回摘要 + `inline_artifact` |
| `backend/app/api/v1/chat.py` | pinned skill 复用同一 helper；artifact 端点补鉴权与 inline/download 语义 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | `ToolInvocationCard` 与 auto-open 支持 `inline_artifact` |
| `frontend/src/components/chat/ArtifactPanel.tsx` | stored-html 模式下按需拉取并渲染 HTML |
| `frontend/src/lib/api.ts` | 新增受保护 artifact 的 fetch/download helper |

明确不改：

- `backend/app/services/chat_artifact_service.py`
- `backend/app/services/chat_message_adapter.py`
- `frontend/src/components/chat/parseArtifacts.ts`
- `frontend/src/components/chat/ArtifactCard.tsx`

---

## Verification

### 后端

1. 普通 chat：large HTML stdout，无 `/output/*.html` 文件 -> 返回 `inline_artifact.source = "stdout_html"`，`output` 为摘要
2. 普通 chat：存在 `/output/output.html` -> 直接复用该文件，返回 `inline_artifact.source = "artifact_file"`
3. pinned skill：同样返回相同 schema 的 `tool_result`
4. 非 HTML 输出 -> 完全保持现有行为
5. artifact endpoint：owner 200，admin 200，其他用户 403/404
6. `download=1` 返回 attachment；默认 fetch 场景可正常读取内容

### 前端

1. live chat 中执行 large HTML skill -> tool card 不再显示大段 HTML JSON，artifact panel 自动打开
2. 刷新页面后，最后一个 stored HTML artifact 仍可自动打开
3. download 按钮在 JWT 模式下可用
4. artifact fetch 失败时有错误态和重试按钮
5. 小 HTML / markdown / text 输出不回归

### 回归

1. 现有 assistant `<artifact>...</artifact>` 消息仍按旧逻辑渲染
2. `_truncate_tool_result()` 不再接触完整大 HTML
3. 工具执行断线后刷新页面，已持久化的 `tool_result` 仍可恢复 artifact 展示

---

## Test Plan

### 后端单测

- `test_build_skill_tool_result_prefers_existing_html_artifact`
- `test_build_skill_tool_result_persists_stdout_html_when_large`
- `test_build_skill_tool_result_keeps_small_html_unchanged`
- `test_download_artifact_requires_owner_or_admin`
- `test_pinned_skill_uses_same_inline_artifact_schema`

### 前端测试

- `ToolInvocationCard` 识别 `inline_artifact` 后显示摘要和打开按钮
- history auto-open 与 live auto-open 都能打开 stored-html panel
- `ArtifactPanel` stored-html 模式 fetch 成功/失败/403 三类状态
- authenticated download helper 正常生成 blob 下载

---

## Rollout Notes

- 本次改动是 **加法兼容**：小输出和现有 `<artifact>` assistant path 不变
- 旧前端即使暂未支持 `inline_artifact`，也只会看到摘要文本，不会再被大 HTML 冲爆
- 等这一版稳定后，再考虑是否把 markdown 也纳入 stored artifact 方案
