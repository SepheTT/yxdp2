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
  const { MessageBubble } = await import("./ChatView");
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
    run_id: "agent-run-stream",
    status: "success",
    final_message_ref: "entry:stream-final",
    finalization_receipt_id: "assistant-finalization-stream",
    completion_receipt_id: "completion-stream",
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
  assert.equal(streamed.container.textContent?.includes("…"), false);
  assert.equal((streamed.container.textContent?.match(/奥美拉唑口服制剂适应症/g) || []).length, 1);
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
  console.log("Pi Chat runtime DOM tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
