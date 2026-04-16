# 统一 Chat / Skill Run 的 Run 进度展示

## Summary
- 当前问题分两层：Skill Run 页完全没接 `run_progress`；Chat 页虽然有一段消费逻辑，但没有形成你要求的“显式当前状态 + 可展开时间线”效果。
- 目标标准按本次讨论锁定为：`Chat` 和 `Skill Run` 两页都要有一个始终可见的运行状态条，并且能展开完整事件时间线；刷新页面后，`当前这次 run` 的进度还能补回并继续更新。
- 不做“全部历史 run 都能回放”；只保证当前活跃 run，以及最近 1 次已结束 run 的时间线可补回。
- 首期优先补展示，不重写 Skill Run 页的消息发送底层；Skill Run 继续保留现有手写 `fetch + SSE` 链路。

## Key Changes
- 后端扩展 `GET /chat/sessions/{session_id}` 返回：
  - 新增 `runProgressByToolCall`，结构为 `Record<toolCallId, { runId, status, events[] }>`。
  - 返回当前 session 内所有未完成 run，以及最近 1 次已完成或失败的 run 时间线，兜住 SSE 最后一批进度事件丢失后的刷新场景。
  - `events[]` 直接复用现有 `general_run_events` 字段形状：`seq / event_type / status / label / detail / created_at / payload`。
- 保持现有 SSE 协议不变：
  - 继续用现有 `run_progress` data part 作为实时增量。
  - 前端只需要在刷新后先吃 `runProgressByToolCall`，直播时再按 `toolCallId + seq` 合并。
- 前端统一进度展示模型：
  - 抽出共享的 `RunProgressEvent / RunProgressState / mergeRunProgressEvents / latestRunProgress` 工具。
  - 抽出共享 UI：`RunStatusStrip`（始终可见）和 `RunProgressList`（完整时间线）。
  - `RunStatusStrip` 放在消息滚动容器外侧、消息区域上方的固定位置，不接受只藏在工具卡片里，也不能随着消息滚动离开视口。
- Chat 页改造：
  - 保留 `useChat` 实时流。
  - 首次加载 session 时，用 `getChatSession().runProgressByToolCall` 预热本地进度状态。
  - 流式期间继续消费 `useChat().data` 里的 `run_progress`，合并到同一份状态。
  - 顶部状态条显示当前最新事件；对应 `tool-invocation` 卡片内保留完整时间线。
- Skill Run 页改造：
  - 首期保留当前“手写 fetch + SSE + 完成后 reload”的实现，不切到 `useChat`。
  - 在现有 `handleSend` 的 SSE 消费循环里解析 `run_progress`，并与共享的进度状态模型合并。
  - 保留 pinned inputs / new pinned session / 手动 reload 这些现有行为，避免首期把进度展示问题扩大成整页流式状态重写。
  - 顶部状态条与 Chat 页共用同一组件和交互。
- 分阶段实施：
  - Phase 1：补后端 hydration 数据、共享进度状态模型、Chat 页顶部状态条、Skill Run 页现有 SSE 链路上的进度解析。
  - Phase 2：仅在 Phase 1 稳定后，再评估是否把 Skill Run 的发送底层统一到 `useChat`。
- 完成态规则：
  - 运行中：顶部状态条显示最新阶段。
  - 结束后：顶部状态条消失，完整时间线保留在对应工具卡片中。
  - 刷新后：如果当前 run 仍活跃，或刚结束但属于最近 1 次 terminal run，时间线都要恢复。

## API / Type Changes
- `getChatSession()` 前端返回类型从 `ChatSession & { messages: ApiChatMessage[] }` 扩展为：
  - `ChatSession & { messages: ApiChatMessage[]; runProgressByToolCall?: Record<string, { runId: string; status: string; events: RunProgressEvent[] }> }`
- 后端 `ChatSession` 详情接口同步返回该字段。
- 不修改现有 `run_progress` SSE wire shape，避免再引入第二套直播协议。

## Test Plan
- 后端单测：
  - session 详情接口在存在 pending `run_skill` 时返回正确的 `runProgressByToolCall`。
  - 除当前活跃 run 外，最近 1 次 terminal run 也会出现在 `runProgressByToolCall`。
  - 更早的旧 run 不应再出现在 `runProgressByToolCall`。
  - 同一 `toolCallId` 刷新后拿到的事件列表按 `seq` 去重并有序。
- 前端状态单测：
  - `runProgressByToolCall` 首屏 hydration 后能正确生成顶部状态条。
  - SSE 增量 `run_progress` 能按 `toolCallId + seq` 合并，不重复、不乱序。
  - 完成/失败后顶部状态条消失，但工具卡片时间线仍可展开。
  - Skill Run 页在保留现有手写 SSE 的前提下，也能正确解析 `run_progress` 并渲染共享 UI。
- 手工验收：
  - Chat 页运行技能时，顶部能实时看到“第 N 轮思考 / 执行第 N 步代码”。
  - Skill Run 页同样实时显示，不再只有“技能执行中...”。
  - 中途刷新页面，当前 run 的状态条和时间线能恢复。
  - run 结束后，结果卡片里仍能看见完整进度事件。

## Assumptions
- 本轮只覆盖 `Chat` 与 `Skill Run` 两页，不扩展到其它管理页。
- “可回放”仅指当前活跃 run 和最近 1 次 terminal run，不做全历史 run 浏览器。
- 现有 `general_run_events` 已足够作为唯一进度事实来源，不新增第二套进度存储。
- Skill Run 页与 Chat 页应共享同一套视觉和状态模型，但首期不强制共享同一套发送底层实现。
