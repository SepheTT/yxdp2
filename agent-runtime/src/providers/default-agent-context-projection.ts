import type { AssistantMessage, Context, Message } from "@earendil-works/pi-ai";

export type DeepAgentContextBudgetMode = "off" | "bounded";

export interface DeepAgentContextBudgetOptions {
  mode: DeepAgentContextBudgetMode;
  historyTurns: number;
  historyChars: number;
}

export interface DeepAgentContextProjectionTelemetry {
  context_budget_mode: DeepAgentContextBudgetMode;
  original_message_count: number;
  projected_message_count: number;
  original_character_count: number;
  projected_character_count: number;
  retained_history_turns: number;
  dropped_history_turns: number;
  dropped_tool_call_count: number;
  dropped_tool_result_count: number;
  dropped_thinking_count: number;
  current_turn_message_count: number;
  projection_elapsed_ms: number;
}

export interface DeepAgentContextProjection {
  context: Context;
  telemetry: DeepAgentContextProjectionTelemetry;
}

interface HistoricalTurn {
  messages: [Message, AssistantMessage];
  characterCount: number;
}

function codePointLength(value: string): number {
  return [...value].length;
}

function contentCharacterCount(message: Message): number {
  if (message.role === "user") {
    if (typeof message.content === "string") return codePointLength(message.content);
    return message.content.reduce((total, item) => (
      total + (item.type === "text" ? codePointLength(item.text) : codePointLength(item.data))
    ), 0);
  }
  if (message.role === "toolResult") {
    return message.content.reduce((total, item) => (
      total + (item.type === "text" ? codePointLength(item.text) : codePointLength(item.data))
    ), 0);
  }
  return message.content.reduce((total, item) => {
    if (item.type === "text") return total + codePointLength(item.text);
    if (item.type === "thinking") return total + codePointLength(item.thinking);
    return total + codePointLength(item.id) + codePointLength(item.name) +
      codePointLength(JSON.stringify(item.arguments));
  }, 0);
}

function messagesCharacterCount(messages: readonly Message[]): number {
  return messages.reduce((total, message) => total + contentCharacterCount(message), 0);
}

function finalVisibleAssistant(messages: readonly Message[]): AssistantMessage | undefined {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role !== "assistant" || message.stopReason !== "stop") continue;
    const visible = message.content.filter((item) => item.type === "text" && item.text.length > 0);
    if (visible.length === 0) continue;
    const {
      deferred: _deferred,
      diagnostics: _diagnostics,
      errorMessage: _errorMessage,
      rawStopReason: _rawStopReason,
      ...safe
    } = message;
    return { ...safe, content: visible };
  }
  return undefined;
}

function historicalTurns(messages: readonly Message[]): HistoricalTurn[] {
  const starts = messages.flatMap((message, index) => message.role === "user" ? [index] : []);
  const turns: HistoricalTurn[] = [];
  for (let index = 0; index < starts.length; index += 1) {
    const start = starts[index]!;
    const end = starts[index + 1] ?? messages.length;
    const user = messages[start];
    if (user?.role !== "user") continue;
    const assistant = finalVisibleAssistant(messages.slice(start + 1, end));
    if (assistant === undefined) continue;
    const retained: [Message, AssistantMessage] = [user, assistant];
    turns.push({ messages: retained, characterCount: messagesCharacterCount(retained) });
  }
  return turns;
}

function droppedContentCounts(messages: readonly Message[]): {
  toolCalls: number;
  toolResults: number;
  thinking: number;
} {
  let toolCalls = 0;
  let toolResults = 0;
  let thinking = 0;
  for (const message of messages) {
    if (message.role === "toolResult") {
      toolResults += 1;
    } else if (message.role === "assistant") {
      toolCalls += message.content.filter((item) => item.type === "toolCall").length;
      thinking += message.content.filter((item) => item.type === "thinking").length;
    }
  }
  return { toolCalls, toolResults, thinking };
}

export function projectDefaultAgentModelContext(
  context: Context,
  options: DeepAgentContextBudgetOptions,
): DeepAgentContextProjection {
  const startedAt = performance.now();
  const originalMessages = context.messages;
  const originalCharacterCount = messagesCharacterCount(originalMessages);
  if (options.mode === "off") {
    let currentTurnStart = -1;
    for (let index = originalMessages.length - 1; index >= 0; index -= 1) {
      if (originalMessages[index]?.role === "user") {
        currentTurnStart = index;
        break;
      }
    }
    const historicalMessages = currentTurnStart < 0 ? [] : originalMessages.slice(0, currentTurnStart);
    return {
      context,
      telemetry: {
        context_budget_mode: "off",
        original_message_count: originalMessages.length,
        projected_message_count: originalMessages.length,
        original_character_count: originalCharacterCount,
        projected_character_count: originalCharacterCount,
        retained_history_turns: historicalMessages.filter((message) => message.role === "user").length,
        dropped_history_turns: 0,
        dropped_tool_call_count: 0,
        dropped_tool_result_count: 0,
        dropped_thinking_count: 0,
        current_turn_message_count: currentTurnStart < 0
          ? originalMessages.length
          : originalMessages.length - currentTurnStart,
        projection_elapsed_ms: performance.now() - startedAt,
      },
    };
  }

  let currentTurnStart = -1;
  for (let index = originalMessages.length - 1; index >= 0; index -= 1) {
    if (originalMessages[index]?.role === "user") {
      currentTurnStart = index;
      break;
    }
  }
  if (currentTurnStart < 0) throw new Error("deep_agent_context_current_user_missing");

  const historicalMessages = originalMessages.slice(0, currentTurnStart);
  const currentMessages = originalMessages.slice(currentTurnStart);
  const completedTurns = historicalTurns(historicalMessages);
  const retainedNewestFirst: HistoricalTurn[] = [];
  let retainedCharacters = 0;
  for (let index = completedTurns.length - 1; index >= 0; index -= 1) {
    const turn = completedTurns[index]!;
    if (retainedNewestFirst.length >= options.historyTurns) break;
    if (retainedCharacters + turn.characterCount > options.historyChars) break;
    retainedNewestFirst.push(turn);
    retainedCharacters += turn.characterCount;
  }
  const retainedHistory = retainedNewestFirst.reverse().flatMap((turn) => turn.messages);
  const projectedMessages = [...retainedHistory, ...currentMessages];
  const dropped = droppedContentCounts(historicalMessages);
  const historicalTurnCount = historicalMessages.filter((message) => message.role === "user").length;
  return {
    context: {
      ...(context.systemPrompt === undefined ? {} : { systemPrompt: context.systemPrompt }),
      messages: projectedMessages,
      ...(context.tools === undefined ? {} : { tools: context.tools }),
    },
    telemetry: {
      context_budget_mode: "bounded",
      original_message_count: originalMessages.length,
      projected_message_count: projectedMessages.length,
      original_character_count: originalCharacterCount,
      projected_character_count: messagesCharacterCount(projectedMessages),
      retained_history_turns: retainedNewestFirst.length,
      dropped_history_turns: historicalTurnCount - retainedNewestFirst.length,
      dropped_tool_call_count: dropped.toolCalls,
      dropped_tool_result_count: dropped.toolResults,
      dropped_thinking_count: dropped.thinking,
      current_turn_message_count: currentMessages.length,
      projection_elapsed_ms: performance.now() - startedAt,
    },
  };
}
