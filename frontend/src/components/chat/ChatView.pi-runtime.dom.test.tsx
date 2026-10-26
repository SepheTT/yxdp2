import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";


const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
for (const name of [
  "HTMLElement", "Element", "Node", "NodeFilter", "Event", "CustomEvent", "MutationObserver",
  "DOMRect", "HTMLTextAreaElement", "HTMLInputElement",
]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });


async function main() {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { ChatInputArea } = await import("./ChatInputArea");
  const { freshKbAnswerProgress, MessageBubble, PendingChatTurnStatus } = await import("./ChatView");
  const { useChat } = await import("@ai-sdk/react");
  const { deriveMessageBlocks } = await import("../../lib/messageBlocks");
  const { deriveAssistantTurnView } = await import("../../lib/assistantTurnView");
  const { AuthProvider } = await import("../../lib/auth-context");
  const { AppRouterContext } = await import("next/dist/shared/lib/app-router-context.shared-runtime");
  let modelChanges = 0;
  render(
    <ChatInputArea
      input=""
      onInputChange={() => undefined}
      onSubmit={(event) => event.preventDefault()}
      onKeyDown={() => undefined}
      onStop={() => undefined}
      status="ready"
      models={[{ id: "agent-model", name: "Agent Model", default: true }]}
      modelSelectionLocked
      currentModel="agent-model"
      onModelChange={async () => { modelChanges += 1; }}
      skills={[]}
      onSkillSelect={() => undefined}
      attachedFiles={[]}
      onFileSelect={() => undefined}
      onRemoveFile={() => undefined}
      fileInputRef={React.createRef<HTMLInputElement>()}
      referencedFiles={[]}
      onOpenReferencePicker={() => undefined}
      onRemoveReference={() => undefined}
      onClearContext={() => undefined}
      messagesLength={1}
      canSubmit={false}
      hasUploadingFiles={false}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "工具" }));
  await waitFor(() => assert.ok(screen.getByText("模型（本会话已锁定）")));
  const modelButton = screen.getByRole("button", { name: /Agent Model/ });
  assert.equal(modelButton.hasAttribute("disabled"), true);
  fireEvent.click(modelButton);
  assert.equal(modelChanges, 0);
  cleanup();

  const pendingPi = render(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="submitted"
      lastMessage={{ id: "client-pending", role: "user" } as never}
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(pendingPi.container.querySelectorAll('[data-testid="pi-provisional-turn"]').length, 1);
  // 用户口径（2026-10-09）："发了内容，左侧应该立即出来思考，不应有延迟，不论增强检索还是资料问答"
  // —— 提交那一刻执行卡片就渲染（2026-09-25 那条"没有真实活动就整块不渲染"已作废，
  // 见 PiChatExecutionRail 顶部注释）；但**不恢复**当年被否掉的蓝色加载条，
  // 没有真实活动、也没有检索进度时只给一行「正在思考…」。
  assert.equal(pendingPi.container.querySelectorAll('[data-testid="pi-execution-rail"]').length, 1);
  assert.equal(pendingPi.container.querySelectorAll('[data-testid="pi-execution-pending"]').length, 1);
  assert.equal(pendingPi.container.textContent?.includes("正在思考…"), true);
  assert.equal(pendingPi.container.querySelectorAll('[data-testid="pi-execution-mobile"]').length, 0);
  assert.equal(pendingPi.container.textContent?.includes("已提交，正在开始"), false);
  assert.equal(pendingPi.container.querySelectorAll('[data-testid="pi-activity-skeleton"]').length, 0);
  assert.equal(pendingPi.container.textContent?.includes("正在思考..."), false);
  assert.equal(
    pendingPi.container.querySelector('[data-testid="pi-provisional-turn"]')?.getAttribute("data-tool-call-id"),
    "default-agent:client-pending",
  );
  cleanup();

  const pendingFastAnswer = render(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="submitted"
      lastMessage={{ id: "client-fast", role: "user" } as never}
      requestUsesDirectEndpoint
      kbFastProgress={null}
      runProgressByToolCall={{}}
    />,
  );
  // 用户口径（2026-10-09）："发了内容，左侧应该立即出来思考，不应有延迟，不论增强检索还是资料问答"
  // —— 资料检索这条同样在提交那一刻就渲染卡片（此刻标题是「资料检索」、正文是「正在思考…」，
  // 因为还没拿到检索进度）；下面 rerender 带上进度后才出现进度条。
  assert.equal(pendingFastAnswer.queryAllByText("资料检索").length, 1);
  assert.equal(pendingFastAnswer.container.textContent?.includes("正在思考…"), true);
  assert.equal(pendingFastAnswer.container.textContent?.includes("已提交，正在开始"), false);
  assert.equal(pendingFastAnswer.queryByTestId("pi-kb-fast-progress"), null);
  pendingFastAnswer.rerender(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="streaming"
      lastMessage={{ id: "assistant-fast", role: "assistant" } as never}
      pendingUserMessage={{ id: "client-fast", role: "user" } as never}
      requestUsesDirectEndpoint
      kbFastProgress={{ stage: "validating", message: "正在核验引用和来源" }}
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(pendingFastAnswer.getAllByText("正在核验引用和来源").length >= 1, true);
  assert.equal(pendingFastAnswer.getAllByTestId("pi-kb-fast-progress").length >= 1, true);
  assert.equal(pendingFastAnswer.container.textContent?.includes("生成中"), false);
  cleanup();

  const runningActivity = {
    contract_version: "pi_chat_activity/v1",
    snapshot_seq: 1,
    revision: "a".repeat(64),
    run_status: "running",
    actions: [{
      action_id: "search-1",
      kind: "knowledge_search",
      title: "正在检索知识库",
      status: "running",
    }],
    summary: { tool_calls: 1, adopted_documents: 0, verification: "pending" },
  };
  const currentProgress = render(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="streaming"
      lastMessage={{ id: "client-current", role: "user" } as never}
      runProgressByToolCall={{
        "default-agent:client-stale": { runId: "stale", events: [], activity: { ...runningActivity, actions: [{ ...runningActivity.actions[0], title: "旧任务不应显示" }] } as never },
        "default-agent:client-current": { runId: "current", events: [], activity: runningActivity as never },
      }}
    />,
  );
  assert.equal(currentProgress.container.textContent?.includes("正在检索知识库"), true);
  assert.equal(currentProgress.container.textContent?.includes("旧任务不应显示"), false);
  cleanup();

  // Local component replay of session 5dfede2a's intermediate failure followed
  // by continued reading. These snapshots are fixtures, not a new model run.
  const parentToolId = "default-agent:parent-status-dom";
  const parentRunId = "parent-status-dom-run";
  const parentEvents = [
    { seq: 77, event_type: "tool_call_failed", status: "error", label: "工具失败", detail: "agent_tool_failed" },
    { seq: 79, event_type: "llm_wait", status: "running", label: "正在思考…" },
    { seq: 83, event_type: "tool_call_finished", status: "done", label: "工具完成" },
  ];
  function parentBubble(status: string, history = false) {
    const complete = status === "success";
    const body = complete ? "正式答案仅显示一次" : "";
    return <MessageBubble
      message={{ id: "parent-status-dom-message", role: "assistant", content: body, parts: [
        { type: "tool-invocation", toolInvocation: {
          toolCallId: parentToolId, toolName: "default_agent", args: {}, state: complete ? "result" : "call",
          ...(complete ? { result: JSON.stringify({ contract_version: "pi_default_agent_terminal/v1", run_id: parentRunId, status: "success", error_code: null }) } : {}),
        } },
        ...(complete ? [{ type: "text", text: body }] : []),
      ] } as never}
      artifactPanelState={{ isOpen: false }}
      sessionId="parent-status-dom-session"
      chatStatus={history ? "ready" : "streaming"}
      isStreaming={!history}
      isLatestAssistantMessage={!history}
      isInitialHistoryMessage={history}
      runProgressByToolCall={{ [parentToolId]: {
        runId: parentRunId, status, events: parentEvents,
        activity: { ...runningActivity, snapshot_seq: 83, run_status: status,
          admin: { run_id: parentRunId, model_calls: 4, verification: "pending" },
        } as never,
      } }}
    />;
  }
  const parentReplay = render(parentBubble("running"));
  for (const history of [false, true]) {
    parentReplay.rerender(parentBubble("running", history));
    assert.equal(parentReplay.container.querySelector("[data-assistant-turn-status]")?.getAttribute("data-assistant-turn-status"), "running");
    assert.equal(parentReplay.container.querySelector("[data-assistant-primary-kind]")?.getAttribute("data-assistant-primary-kind"), "progress");
    assert.equal(parentReplay.container.textContent?.includes("未能完成"), false);
    assert.equal(parentReplay.getByTestId("pi-execution-rail").textContent?.includes("进行中"), true);
  }
  for (const [status, expectedTitle] of [["failed", "未能完成"], ["cancelled", "已停止处理"]]) {
    parentReplay.rerender(parentBubble(status));
    assert.equal(parentReplay.container.querySelector("[data-assistant-turn-status]")?.getAttribute("data-assistant-turn-status"), status);
    assert.equal(parentReplay.container.textContent?.includes(expectedTitle), true);
  }
  parentReplay.rerender(parentBubble("success", true));
  assert.equal(parentReplay.container.querySelector("[data-assistant-turn-status]")?.getAttribute("data-assistant-turn-status"), "success");
  assert.equal(parentReplay.getAllByText("正式答案仅显示一次").length, 1);
  assert.equal(parentReplay.container.textContent?.includes("未能完成"), false);
  cleanup();

  const assistantGap = render(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="streaming"
      lastMessage={{ id: "assistant-shell", role: "assistant" } as never}
      pendingUserMessage={{ id: "client-gap", role: "user" } as never}
      assistantHasDefaultAgentTool={false}
      runProgressByToolCall={{}}
    />,
  );
  // 同上（2026-10-09 口径）：还没有真实活动时就渲染卡片、给一行「正在思考…」，不再等第一个 activity。
  assert.equal(assistantGap.container.querySelectorAll('[data-testid="pi-execution-rail"]').length, 1);
  assert.equal(assistantGap.container.querySelectorAll('[data-testid="pi-execution-pending"]').length, 1);
  assert.equal(
    assistantGap.container.querySelector('[data-testid="pi-provisional-turn"]')?.getAttribute("data-tool-call-id"),
    "default-agent:client-gap",
  );
  assistantGap.rerender(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="streaming"
      lastMessage={{ id: "assistant-shell", role: "assistant" } as never}
      pendingUserMessage={{ id: "client-gap", role: "user" } as never}
      assistantHasDefaultAgentTool
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(assistantGap.container.innerHTML, "");
  cleanup();

  const legacyPending = render(
    <PendingChatTurnStatus
      runtimeKind="legacy"
      status="submitted"
      lastMessage={{ id: "legacy-pending", role: "user" } as never}
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(legacyPending.container.textContent?.includes("正在思考..."), true);
  assert.equal(legacyPending.container.querySelectorAll('[data-testid="pi-execution-rail"]').length, 0);
  cleanup();

  const legacyFast = render(
    <PendingChatTurnStatus
      runtimeKind="legacy"
      status="streaming"
      lastMessage={{ id: "legacy-fast-shell", role: "assistant" } as never}
      pendingUserMessage={{ id: "legacy-fast", role: "user" } as never}
      requestUsesDirectEndpoint
      kbFastProgress={{ stage: "generating", message: "正在生成回答" }}
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(legacyFast.getByTestId("kb-answer-progress").textContent?.includes("正在生成回答"), true);
  assert.equal(legacyFast.container.textContent?.includes("正在生成回复..."), false);
  cleanup();

  const assistantShell = {
    id: "assistant-fast-shell",
    role: "assistant",
    content: "",
    parts: [{ type: "text", text: "" }],
  } as never;
  const streamingBadge = render(
    <MessageBubble
      message={assistantShell}
      artifactPanelState={{ isOpen: false }}
      sessionId="fast-stream-session"
      isStreaming
    />,
  );
  assert.ok(streamingBadge.getByText("生成中"));
  streamingBadge.rerender(
    <MessageBubble
      message={assistantShell}
      artifactPanelState={{ isOpen: false }}
      sessionId="fast-stream-session"
      isStreaming
      suppressStreamingBadge
    />,
  );
  assert.equal(streamingBadge.queryByText("生成中"), null);
  cleanup();

  const readyPi = render(
    <PendingChatTurnStatus
      runtimeKind="pi_v1"
      status="ready"
      lastMessage={{ id: "client-done", role: "user" } as never}
      runProgressByToolCall={{}}
    />,
  );
  assert.equal(readyPi.container.innerHTML, "");
  cleanup();

  const fastStreamControllers: ReadableStreamDefaultController<Uint8Array>[] = [];
  const encoder = new TextEncoder();
  function ControlledFastStreamHarness() {
    const chat = useChat({
      id: "kb-fast-progress-reducer-contract",
      api: "/api/v1/chat/test/fast-answer",
      fetch: async () => new Response(new ReadableStream<Uint8Array>({
        start(controller) {
          fastStreamControllers.push(controller);
        },
      }), {
        status: 200,
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "x-vercel-ai-data-stream": "v1",
        },
      }),
    });
    const lastMessage = chat.messages[chat.messages.length - 1];
    const pendingUserMessage = [...chat.messages].reverse().find((message) => message.role === "user");
    const assistant = [...chat.messages].reverse().find((message) => message.role === "assistant");
    const progressCursorRef = React.useRef(0);
    const [fastProgress, setFastProgress] = React.useState<ReturnType<typeof freshKbAnswerProgress>["progress"]>(null);
    React.useEffect(() => {
      const next = freshKbAnswerProgress(chat.data, progressCursorRef.current);
      progressCursorRef.current = next.cursor;
      if (next.progress) setFastProgress(next.progress);
    }, [chat.data]);
    const startFastAnswer = () => {
      progressCursorRef.current = Array.isArray(chat.data) ? chat.data.length : 0;
      setFastProgress(null);
      void chat.append({ role: "user", content: "PPI 疗程" });
    };
    return (
      <div data-testid="fast-stream-harness" data-status={chat.status}>
        <button type="button" onClick={startFastAnswer}>
          发送快速回答
        </button>
        <PendingChatTurnStatus
          runtimeKind="pi_v1"
          status={chat.status}
          lastMessage={lastMessage as never}
          pendingUserMessage={pendingUserMessage as never}
          requestUsesDirectEndpoint
          kbFastProgress={fastProgress}
          runProgressByToolCall={{}}
        />
        {assistant ? (
          <MessageBubble
            message={assistant as never}
            artifactPanelState={{ isOpen: false }}
            sessionId="kb-fast-progress-session"
            chatStatus={chat.status}
            isLatestAssistantMessage
            isStreaming={chat.status === "streaming"}
            suppressStreamingBadge
          />
        ) : null}
      </div>
    );
  }

  const controlledFast = render(<ControlledFastStreamHarness />);
  fireEvent.click(screen.getByRole("button", { name: "发送快速回答" }));
  await waitFor(() => assert.equal(fastStreamControllers.length, 1));
  assert.equal(controlledFast.getByTestId("fast-stream-harness").getAttribute("data-status"), "submitted");
  // 同上：不再先弹"已提交，正在开始"占位，等真实进度事件到达后才显示。
  assert.equal(controlledFast.queryAllByText("已提交，正在开始").length, 0);
  assert.equal(controlledFast.queryByText("正在检索并核验资料"), null);

  fastStreamControllers[0].enqueue(encoder.encode(`2:${JSON.stringify([{
    type: "kb_answer_progress",
    stage: "retrieving",
    message: "正在检索并核验资料",
  }])}\n`));
  await waitFor(() => assert.equal(controlledFast.getAllByText("正在检索并核验资料").length >= 1, true));
  assert.equal(controlledFast.getByTestId("fast-stream-harness").getAttribute("data-status"), "streaming");

  fastStreamControllers[0].enqueue(encoder.encode(`2:${JSON.stringify([{
    type: "kb_answer_progress",
    stage: "generating",
    message: "正在生成回答",
  }])}\n`));
  fastStreamControllers[0].enqueue(encoder.encode(`0:${JSON.stringify("回答正文 [1]")}\n`));
  await waitFor(() => assert.ok(controlledFast.getByText(/回答正文/)));
  assert.equal(controlledFast.queryByText("生成中"), null);

  fastStreamControllers[0].enqueue(encoder.encode(`2:${JSON.stringify([{
    type: "kb_answer_progress",
    stage: "validating",
    message: "正在核验引用和来源",
  }])}\n`));
  await waitFor(() => assert.equal(controlledFast.getAllByText("正在核验引用和来源").length >= 1, true));
  fastStreamControllers[0].enqueue(encoder.encode(`d:${JSON.stringify({
    finishReason: "stop",
    usage: { promptTokens: 0, completionTokens: 0 },
  })}\n`));
  fastStreamControllers[0].close();
  await waitFor(() => assert.equal(
    controlledFast.getByTestId("fast-stream-harness").getAttribute("data-status"),
    "ready",
  ));
  assert.equal(controlledFast.queryByTestId("pi-provisional-turn"), null);

  fireEvent.click(screen.getByRole("button", { name: "发送快速回答" }));
  await waitFor(() => assert.equal(fastStreamControllers.length, 2));
  assert.equal(
    controlledFast.queryByText("正在核验引用和来源"),
    null,
    "a second request must not inherit the prior validating stage",
  );
  fastStreamControllers[1].enqueue(encoder.encode(`d:${JSON.stringify({
    finishReason: "stop",
    usage: { promptTokens: 0, completionTokens: 0 },
  })}\n`));
  fastStreamControllers[1].close();
  await waitFor(() => assert.equal(
    controlledFast.getByTestId("fast-stream-harness").getAttribute("data-status"),
    "ready",
  ));
  cleanup();

  const fullMarkdown = [
    "## 奥美拉唑口服制剂适应症",
    "",
    "| 项目 | 结论 |",
    "|---|---|",
    "| 消化性溃疡 | 适用 |",
    "",
    ...Array.from({ length: 9 }, (_, index) => `${index + 1}. 适应症 ${index + 1}`),
  ].join("\n");
  const toolCallId = "default-agent:client-stream";
  const safeResult = JSON.stringify({
    contract_version: "pi_default_agent_terminal/v1",
    run_id: "agent-run-stream",
    status: "success",
    error_code: null,
  });
  const streamPayload = [
    `9:${JSON.stringify({ toolCallId, toolName: "default_agent", args: { mode: "default_agent_chat" } })}\n`,
    `0:${JSON.stringify(fullMarkdown)}\n`,
    `a:${JSON.stringify({ toolCallId, result: safeResult })}\n`,
    `d:${JSON.stringify({ finishReason: "stop", usage: { promptTokens: 0, completionTokens: 0 } })}\n`,
  ].join("");

  let reducedAssistant: any = null;
  function StreamHarness() {
    const chat = useChat({
      id: "pi-stream-reducer-contract",
      api: "/api/v1/chat/test",
      fetch: async () => new Response(streamPayload, {
        status: 200,
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "x-vercel-ai-data-stream": "v1",
        },
      }),
    });
    const assistant = [...chat.messages].reverse().find((message) => message.role === "assistant");
    React.useEffect(() => {
      if (chat.status === "ready" && assistant) reducedAssistant = assistant;
    }, [assistant, chat.status]);
    return (
      <div>
        <button type="button" onClick={() => void chat.append({ role: "user", content: "请检索" })}>
          发送测试消息
        </button>
        {assistant ? (
          <MessageBubble
            message={assistant as never}
            artifactPanelState={{ isOpen: false }}
            sessionId="pi-stream-session"
            chatStatus={chat.status}
            isLatestAssistantMessage
            isInitialHistoryMessage={false}
          />
        ) : null}
      </div>
    );
  }

  const streamed = render(<StreamHarness />);
  fireEvent.click(screen.getByRole("button", { name: "发送测试消息" }));
  await waitFor(() => assert.ok(reducedAssistant), { timeout: 5000 });
  assert.deepEqual(
    reducedAssistant.parts.map((part: { type: string }) => part.type),
    ["tool-invocation", "text"],
  );
  assert.equal(reducedAssistant.parts[0].toolInvocation.state, "result");
  assert.equal(reducedAssistant.parts[1].text, fullMarkdown);

  const liveBlocks = deriveMessageBlocks({
    message: reducedAssistant,
    isStreaming: false,
    chatArtifactsEnabled: true,
    isLatestAssistantMessage: true,
    isInitialHistoryMessage: false,
    runProgressByToolCall: {},
  });
  const liveView = deriveAssistantTurnView({ message: reducedAssistant, blocks: liveBlocks });
  const historyMessage = {
    id: "history-stream-final",
    role: "assistant",
    content: fullMarkdown,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId,
          toolName: "default_agent",
          args: { mode: "default_agent_chat" },
          state: "result",
          result: safeResult,
        },
      },
      { type: "text", text: fullMarkdown },
    ],
  };
  const historyBlocks = deriveMessageBlocks({
    message: historyMessage,
    isStreaming: false,
    chatArtifactsEnabled: true,
    isLatestAssistantMessage: false,
    isInitialHistoryMessage: true,
    runProgressByToolCall: {},
  });
  const historyView = deriveAssistantTurnView({ message: historyMessage, blocks: historyBlocks });

  assert.equal(liveView.bodies.length, 1);
  assert.equal(liveView.bodies[0].content, fullMarkdown);
  assert.equal(liveView.summary, undefined);
  assert.deepEqual(
    {
      bodies: liveView.bodies.map((body) => ({ type: body.type, content: body.content })),
      summary: liveView.summary,
      consumedTypes: liveView.consumedBlockIds.map((id) => id.split(":").at(-2)),
    },
    {
      bodies: historyView.bodies.map((body) => ({ type: body.type, content: body.content })),
      summary: historyView.summary,
      consumedTypes: historyView.consumedBlockIds.map((id) => id.split(":").at(-2)),
    },
  );
  assert.equal(streamed.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
  /* 这两条只查**答案正文**：执行卡片里现在会有一行「正在思考…」（2026-10-09 口径：发完立刻出思考），
     拿整个容器去查 "…" 会把那行也算进来。 */
  const streamedSurface = streamed.container.querySelector("[data-assistant-primary-surface]");
  assert.ok(streamedSurface, "答案正文表面应存在");
  assert.equal(streamedSurface.textContent?.includes("…"), false);
  assert.equal((streamedSurface.textContent?.match(/奥美拉唑口服制剂适应症/g) || []).length, 1);
  cleanup();

  const producerMessage = {
    id: "history-hidden-producer-compact",
    role: "assistant",
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "pinned-producer-compact",
          toolName: "run_skill",
          state: "result",
          result: JSON.stringify({
            run_id: "producer-run",
            artifacts: [{ name: "report.md", path: "out/report.md" }],
          }),
        },
      },
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent-after-producer",
          toolName: "default_agent",
          state: "result",
          result: safeResult,
        },
      },
      { type: "text", text: "SECRET ADJACENT BODY" },
    ],
  };
  const testRouter = {
    back: () => undefined,
    forward: () => undefined,
    push: () => undefined,
    replace: () => undefined,
    refresh: () => undefined,
    prefetch: async () => undefined,
  };
  const producerRendered = render(
    <AppRouterContext.Provider value={testRouter as never}>
      <AuthProvider>
        <MessageBubble
          message={producerMessage as never}
          artifactPanelState={{ isOpen: false }}
          sessionId="producer-compact-session"
          chatStatus="ready"
          isLatestAssistantMessage={false}
          isInitialHistoryMessage
        />
      </AuthProvider>
    </AppRouterContext.Provider>,
  );
  assert.equal(producerRendered.container.textContent?.includes("SECRET ADJACENT BODY"), false);
  assert.equal(producerRendered.container.textContent?.includes("report.md"), true);
  cleanup();

  const literalSource = [
    "已取得以下原文展示单元。",
    "",
    "### 原文单元 1",
    "",
    "````",
    "<!--必须可见--><img src=x onerror=alert(1)>",
    "[链接文字](https://example.invalid) ![图片](https://example.invalid/x.png)",
    "# 行首标题",
    "> 行首引用",
    "```围栏内容```",
    "````",
  ].join("\n");
  const nativeExcerptMessage = {
    id: "history-controlled-excerpt",
    role: "assistant",
    content: literalSource,
    parts: [
      {
        type: "tool-invocation",
        toolInvocation: {
          toolCallId: "default-agent:controlled-excerpt",
          toolName: "default_agent",
          args: { mode: "default_agent_chat" },
          state: "result",
          result: safeResult,
        },
      },
      { type: "text", text: literalSource },
    ],
  };
  for (const isHistory of [false, true]) {
    const rendered = render(
      <MessageBubble
        message={nativeExcerptMessage as never}
        artifactPanelState={{ isOpen: false }}
        sessionId="controlled-excerpt-session"
        chatStatus="ready"
        isLatestAssistantMessage={!isHistory}
        isInitialHistoryMessage={isHistory}
      />,
    );
    await waitFor(() => assert.ok(rendered.container.querySelector("pre")));
    const literal = rendered.container.querySelector("pre")?.textContent || "";
    assert.equal(literal.includes("<!--必须可见--><img src=x onerror=alert(1)>") , true);
    assert.equal(literal.includes("[链接文字](https://example.invalid)"), true);
    assert.equal(literal.includes("# 行首标题"), true);
    assert.equal(literal.includes("> 行首引用"), true);
    assert.equal(rendered.container.querySelector("img"), null);
    assert.equal(rendered.container.querySelector("a[href='https://example.invalid']"), null);
    cleanup();
  }
  for (const isHistory of [false, true]) {
    let openedFiles = 0;
    const fileMeta = {
      artifact_id: "art-child-result", title: "执行结果.xlsx", content_type: "code",
      current_version: 1, editable: false, source_type: "job_run",
    };
    const rendered = render(
      <MessageBubble
        message={{
          id: "finalized-with-child-file", role: "assistant",
          content: "本轮未取得合格原文片段。", parts: [{ type: "text", text: "本轮未取得合格原文片段。" }],
          artifact_metas: [fileMeta, fileMeta],
        } as never}
        artifactPanelState={{ isOpen: false }} sessionId="same-chat"
        chatStatus="ready" isLatestAssistantMessage={!isHistory} isInitialHistoryMessage={isHistory}
        onOpenSessionFiles={() => { openedFiles += 1; }}
      />,
    );
    const buttons = screen.getAllByRole("button", { name: "执行结果.xlsx 查看 / 下载" });
    assert.equal(buttons.length, 1);
    fireEvent.click(buttons[0]);
    assert.equal(openedFiles, 1);
    assert.ok(rendered.container.textContent?.includes("本轮未取得合格原文片段。"));
    cleanup();
  }
  console.log("Pi Chat runtime DOM tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
