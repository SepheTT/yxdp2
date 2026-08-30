import assert from "node:assert/strict";
import test from "node:test";

import type {
  AssistantMessage,
  Context,
  Message,
  ToolResultMessage,
  Usage,
} from "@earendil-works/pi-ai";

import {
  projectDefaultAgentModelContext,
  type DeepAgentContextBudgetOptions,
} from "../providers/default-agent-context-projection.js";

const usage: Usage = {
  input: 1,
  output: 1,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 2,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

const bounded: DeepAgentContextBudgetOptions = {
  mode: "bounded",
  historyTurns: 4,
  historyChars: 12_000,
};

function user(text: string, timestamp: number): Message {
  return { role: "user", content: text, timestamp };
}

function assistant(
  timestamp: number,
  stopReason: AssistantMessage["stopReason"],
  content: AssistantMessage["content"],
): AssistantMessage {
  return {
    role: "assistant",
    content,
    api: "yxdp-python-gateway-v1",
    provider: "yxdp-python-gateway",
    model: "default_agent_turn_v1",
    usage,
    stopReason,
    timestamp,
  };
}

function toolResult(timestamp: number, id: string, isError = false): ToolResultMessage {
  return {
    role: "toolResult",
    toolCallId: id,
    toolName: "search_skill_kb",
    content: [{ type: "text", text: `receipt-${id}` }],
    isError,
    timestamp,
  };
}

function completedTurn(index: number): Message[] {
  const callId = `call-${index}`;
  return [
    user(`历史问题${index}`, index * 10),
    assistant(index * 10 + 1, "toolUse", [
      { type: "thinking", thinking: `历史思考${index}` },
      { type: "toolCall", id: callId, name: "search_skill_kb", arguments: { q: `query-${index}` } },
    ]),
    toolResult(index * 10 + 2, callId),
    assistant(index * 10 + 3, "stop", [
      { type: "thinking", thinking: `最终思考${index}` },
      { type: "text", text: `历史答案${index}` },
    ]),
  ];
}

test("mode off returns the original context byte-for-byte", () => {
  const context: Context = {
    systemPrompt: "system",
    messages: [...completedTurn(1), user("当前问题", 20)],
    tools: [{ name: "search_skill_kb", description: "search", parameters: { type: "object" } }],
  };
  const before = JSON.stringify(context);
  const result = projectDefaultAgentModelContext(context, { ...bounded, mode: "off" });
  assert.equal(result.context, context);
  assert.equal(JSON.stringify(result.context), before);
  assert.equal(result.telemetry.original_message_count, result.telemetry.projected_message_count);
  assert.equal(result.telemetry.dropped_tool_result_count, 0);
});

test("bounded mode retains four complete historical turns and the byte-exact current turn", () => {
  const current: Message[] = [
    user("当前问题🙂", 100),
    assistant(101, "toolUse", [
      { type: "thinking", thinking: "当前必要思考" },
      { type: "text", text: "当前工具前文字" },
      { type: "toolCall", id: "current-1", name: "search_skill_kb", arguments: { exact: "原样" } },
      { type: "toolCall", id: "current-2", name: "other_tool", arguments: { n: 2 } },
    ]),
    toolResult(102, "current-1"),
    toolResult(103, "current-2", true),
  ];
  const context: Context = {
    systemPrompt: "system",
    messages: [...completedTurn(1), ...completedTurn(2), ...completedTurn(3), ...completedTurn(4), ...completedTurn(5), current[0]!, current[1]!, current[2]!, current[3]!],
    tools: [{ name: "search_skill_kb", description: "search", parameters: { type: "object" } }],
  };
  const before = structuredClone(context);
  const result = projectDefaultAgentModelContext(context, bounded);
  assert.deepEqual(context, before);
  assert.deepEqual(result.context.messages.slice(-current.length), current);
  assert.equal(result.context.systemPrompt, context.systemPrompt);
  assert.equal(result.context.tools, context.tools);
  assert.deepEqual(
    result.context.messages.slice(0, -current.length).map((message) => message.role),
    ["user", "assistant", "user", "assistant", "user", "assistant", "user", "assistant"],
  );
  assert.equal(JSON.stringify(result.context).includes("历史问题1"), false);
  assert.equal(JSON.stringify(result.context).includes("历史思考"), false);
  assert.equal(JSON.stringify(result.context).includes("receipt-call"), false);
  assert.equal(result.telemetry.retained_history_turns, 4);
  assert.equal(result.telemetry.dropped_history_turns, 1);
  assert.equal(result.telemetry.dropped_tool_call_count, 5);
  assert.equal(result.telemetry.dropped_tool_result_count, 5);
  assert.equal(result.telemetry.dropped_thinking_count, 10);
  assert.equal(result.telemetry.current_turn_message_count, current.length);
});

test("history character cap keeps newer whole Unicode turns and never truncates a turn", () => {
  const context: Context = {
    messages: [
      user("旧", 1),
      assistant(2, "stop", [{ type: "text", text: "答" }]),
      user("🙂🙂", 3),
      assistant(4, "stop", [{ type: "text", text: "中文" }]),
      user("当前", 5),
    ],
  };
  const result = projectDefaultAgentModelContext(context, { ...bounded, historyChars: 4 });
  assert.deepEqual(result.context.messages.map((message) => message.timestamp), [3, 4, 5]);
  assert.equal(result.telemetry.retained_history_turns, 1);
  assert.equal(result.telemetry.dropped_history_turns, 1);

  const oversizedNewest = projectDefaultAgentModelContext(context, { ...bounded, historyChars: 3 });
  assert.deepEqual(oversizedNewest.context.messages.map((message) => message.timestamp), [5]);
  assert.equal(oversizedNewest.telemetry.retained_history_turns, 0);
});

test("unfinished historical turns are removed instead of leaking drafts or orphan tool protocol", () => {
  const context: Context = {
    messages: [
      user("unfinished", 1),
      assistant(2, "toolUse", [
        { type: "text", text: "draft" },
        { type: "toolCall", id: "old-call", name: "search_skill_kb", arguments: {} },
      ]),
      toolResult(3, "old-call"),
      user("current", 4),
    ],
  };
  const result = projectDefaultAgentModelContext(context, bounded);
  assert.deepEqual(result.context.messages, [context.messages[3]]);
  assert.equal(result.telemetry.dropped_history_turns, 1);
  assert.equal(result.telemetry.dropped_tool_call_count, 1);
  assert.equal(result.telemetry.dropped_tool_result_count, 1);
});

test("projection is idempotent and preserves an oversized current turn without clipping", () => {
  const longCurrent = "🙂".repeat(140_000);
  const context: Context = {
    messages: [...completedTurn(1), user(longCurrent, 20)],
  };
  const once = projectDefaultAgentModelContext(context, bounded).context;
  const twice = projectDefaultAgentModelContext(once, bounded).context;
  assert.deepEqual(twice, once);
  const last = once.messages.at(-1);
  assert.equal(last?.role, "user");
  assert.equal(last?.role === "user" ? last.content : "", longCurrent);
});

test("bounded projection fails closed when no current user boundary exists", () => {
  const context: Context = { messages: [assistant(1, "stop", [{ type: "text", text: "orphan" }])] };
  assert.throws(
    () => projectDefaultAgentModelContext(context, bounded),
    /deep_agent_context_current_user_missing/,
  );
});
