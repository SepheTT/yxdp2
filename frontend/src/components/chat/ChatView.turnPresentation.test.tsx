/**
 * Run with: npx tsx src/components/chat/ChatView.turnPresentation.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
});

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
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
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "fetch", {
  value: async () => new Response(null, { status: 204 }),
  configurable: true,
});

async function main() {
  const { cleanup, render, waitFor } = await import("@testing-library/react");
  const { MessageBubble } = await import("./ChatView");

  const baseProps = {
    artifactPanelState: { isOpen: false },
    sessionId: "session-test",
  } as const;

  const inlineText = "这是唯一应显示的回答正文。";
  const ordinary = render(
    <MessageBubble
      {...baseProps}
      message={{
        id: "message-inline",
        role: "assistant",
        content: inlineText,
        parts: [
          {
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: "tool-inline",
              toolName: "default_agent",
              args: {},
              state: "result",
              result: JSON.stringify({
                run_id: "run-inline",
                output: inlineText,
                output_format: "text",
                answer_surface: "chat_inline",
              }),
            },
          },
          { type: "text", text: inlineText },
        ],
      }}
    />,
  );
  assert.equal(ordinary.container.querySelectorAll("[data-assistant-turn-root]").length, 1);
  assert.equal(ordinary.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
  assert.equal((ordinary.container.textContent?.match(new RegExp(inlineText, "g")) || []).length, 1);
  assert.equal(ordinary.container.textContent?.includes("查看结果"), false);
  cleanup();

  const mixed = render(
    <MessageBubble
      {...baseProps}
      message={{
        id: "message-mixed-tools",
        role: "assistant",
        content: "已完成查询。",
        parts: [
          {
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: "tool-supported",
              toolName: "run_skill",
              args: {},
              state: "result",
              result: JSON.stringify({
                run_id: "run-supported",
                output: "已完成查询。",
                output_format: "text",
              }),
            },
          },
          {
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: "tool-unknown",
              toolName: "debug_json",
              args: {},
              state: "result",
              result: "{\"ok\":true}",
            },
          },
        ],
      }}
    />,
  );
  assert.equal(mixed.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
  assert.equal(mixed.container.querySelectorAll("[data-assistant-diagnostics-trigger]").length, 1);
  assert.equal(mixed.container.textContent?.includes("debug_json"), false);
  cleanup();

  const artifact = render(
    <MessageBubble
      {...baseProps}
      chatArtifactsEnabled
      isLatestAssistantMessage
      message={{
        id: "message-inline-artifact",
        role: "assistant",
        content: "说明\n<artifact type=\"markdown\" title=\"notes.md\"># Notes</artifact>",
        parts: [{
          type: "text",
          text: "说明\n<artifact type=\"markdown\" title=\"notes.md\"># Notes</artifact>",
        }],
        hasArtifact: true,
      } as never}
    />,
  );
  assert.equal(artifact.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
  assert.equal(artifact.container.querySelectorAll("[data-testid='assistant-turn-result-list']").length, 1);
  assert.equal(artifact.container.textContent?.includes("notes.md"), true);
  cleanup();

  const selection = render(
    <MessageBubble
      {...baseProps}
      message={{
        id: "message-selection",
        role: "assistant",
        content: "",
        parts: [{
          type: "tool-invocation",
          toolInvocation: {
            toolCallId: "tool-selection",
            toolName: "default_agent",
            args: {},
            state: "result",
            result: JSON.stringify({ run_id: "run-selection" }),
          },
        }],
      }}
      runProgressByToolCall={{
        "tool-selection": {
          runId: "run-selection",
          status: "success",
          events: [{
            seq: 1,
            event_type: "tool_call_finished",
            status: "done",
            label: "请选择能力",
            payload: {
              tool: "request_skill_selection",
              selection: {
                reason: "ambiguous",
                candidates: [
                  {
                    skill_id: "skill-1",
                    skill_version_id: "version-skill-1",
                    action: "inline",
                    launch_summary: "在当前任务中使用",
                    validated_target: { kind: "current_task", transport: "messages" },
                    selection_source_turn_id: "synthetic-turn-1",
                    skill_name: "能力一",
                    execution_route: "child_run",
                  },
                  {
                    skill_id: "skill-2",
                    skill_version_id: "version-skill-2",
                    action: "inline",
                    launch_summary: "在当前任务中使用",
                    validated_target: { kind: "current_task", transport: "messages" },
                    selection_source_turn_id: "synthetic-turn-2",
                    skill_name: "能力二",
                    execution_route: "child_run",
                  },
                ],
              },
            },
          }],
        },
      }}
      onSelectCapability={() => {}}
    />,
  );
  assert.equal(selection.container.querySelectorAll("[data-assistant-primary-surface]").length, 1);
  assert.equal(selection.container.querySelectorAll("[data-testid='assistant-turn-capability-selection']").length, 1);
  assert.equal((selection.container.textContent?.match(/请选择一个能力继续/g) || []).length, 1);
  cleanup();

  let sessionFilesOpened = 0;
  const generatedFileMessage = {
    id: "message-generated-file",
    role: "assistant" as const,
    content: "文件已生成。",
    parts: [
      {
        type: "tool-invocation" as const,
        toolInvocation: {
          toolCallId: "tool-generated-file",
          toolName: "default_agent",
          args: {},
          state: "result" as const,
          result: JSON.stringify({
            run_id: "parent-run",
            output: "文件已生成。",
            output_format: "text",
            answer_surface: "chat_inline",
            session_files: [{
              artifact_id: "art-pptx-1",
              title: "宇宙的意义.pptx",
              source_run_id: "child-run",
            }],
            session_files_auto_open: true,
          }),
        },
      },
      { type: "text" as const, text: "文件已生成。" },
    ],
  };
  const generated = render(
    <MessageBubble
      {...baseProps}
      message={generatedFileMessage}
      chatStatus="ready"
      isLatestAssistantMessage
      isInitialHistoryMessage={false}
      hydratedRef={{ current: true }}
      autoOpenedSessionFilesRef={{ current: new Set<string>() }}
      onOpenSessionFiles={() => { sessionFilesOpened += 1; }}
    />,
  );
  assert.ok(generated.getByRole("button", { name: "会话文件" }));
  await waitFor(() => assert.equal(sessionFilesOpened, 1));
  cleanup();

  render(
    <MessageBubble
      {...baseProps}
      message={generatedFileMessage}
      chatStatus="ready"
      isLatestAssistantMessage
      isInitialHistoryMessage
      hydratedRef={{ current: true }}
      autoOpenedSessionFilesRef={{ current: new Set<string>() }}
      onOpenSessionFiles={() => { sessionFilesOpened += 1; }}
    />,
  );
  await new Promise((resolve) => window.setTimeout(resolve, 0));
  assert.equal(sessionFilesOpened, 1);
  cleanup();

  console.log("ChatView turn presentation tests passed");
}

void main().catch((error) => {
  console.error(error);
  process.exit(1);
});
