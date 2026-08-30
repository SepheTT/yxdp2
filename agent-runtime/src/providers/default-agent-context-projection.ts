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
  retained_original_turn_ordinals: number[];
  projection_elapsed_ms: number;
}

export interface DeepAgentContextProjection {
  context: Context;
  telemetry: DeepAgentContextProjectionTelemetry;
}

interface HistoricalTurn {
  ordinal: number;
  messages: [Message, AssistantMessage];
  characterCount: number;
}

const RETAINED_METADATA_START = "[Retained conversation metadata]";
const RETAINED_METADATA_END = "[End retained conversation metadata]";
const OMITTED_TURN_REPLY = "该部分历史未包含在当前上下文中，请重述相关内容。";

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

function historicalTurns(
  messages: readonly Message[],
  suppliedOrdinals?: readonly number[],
): HistoricalTurn[] {
  const starts = messages.flatMap((message, index) => message.role === "user" ? [index] : []);
  if (suppliedOrdinals !== undefined && suppliedOrdinals.length !== starts.length) {
    throw new Error("deep_agent_context_metadata_invalid");
  }
  const turns: HistoricalTurn[] = [];
  for (let index = 0; index < starts.length; index += 1) {
    const start = starts[index]!;
    const end = starts[index + 1] ?? messages.length;
    const user = messages[start];
    if (user?.role !== "user") continue;
    const assistant = finalVisibleAssistant(messages.slice(start + 1, end));
    if (assistant === undefined) continue;
    const retained: [Message, AssistantMessage] = [user, assistant];
    turns.push({
      ordinal: suppliedOrdinals?.[index] ?? index + 1,
      messages: retained,
      characterCount: messagesCharacterCount(retained),
    });
  }
  return turns;
}

function splitRetainedMetadata(systemPrompt: string | undefined): {
  systemPrompt: string | undefined;
  ordinals?: number[];
  earlierTurnsOmitted?: boolean;
} {
  if (systemPrompt === undefined) return { systemPrompt };
  const marker = `\n\n${RETAINED_METADATA_START}\n`;
  const markerIndex = systemPrompt.lastIndexOf(marker);
  const startsAtBeginning = systemPrompt.startsWith(`${RETAINED_METADATA_START}\n`);
  const start = markerIndex >= 0 ? markerIndex + 2 : startsAtBeginning ? 0 : -1;
  if (start < 0) return { systemPrompt };
  const metadata = systemPrompt.slice(start);
  if (!metadata.endsWith(RETAINED_METADATA_END)) {
    throw new Error("deep_agent_context_metadata_invalid");
  }
  const match = metadata.match(/original conversation turns ([0-9, and]+), in chronological order\./);
  if (match === null) throw new Error("deep_agent_context_metadata_invalid");
  const ordinals = [...match[1]!.matchAll(/[0-9]+/g)].map((value) => Number(value[0]));
  if (
    ordinals.length === 0 ||
    ordinals.some((value) => !Number.isSafeInteger(value) || value < 1) ||
    ordinals.some((value, index) => index > 0 && value <= ordinals[index - 1]!)
  ) {
    throw new Error("deep_agent_context_metadata_invalid");
  }
  const omittedLine = "Earlier completed turns are not included.";
  const completeLine = "No earlier completed turns are omitted.";
  const hasOmittedLine = metadata.includes(`\n${omittedLine}\n`);
  const hasCompleteLine = metadata.includes(`\n${completeLine}\n`);
  if (hasOmittedLine === hasCompleteLine) throw new Error("deep_agent_context_metadata_invalid");
  const base = markerIndex >= 0 ? systemPrompt.slice(0, markerIndex) : undefined;
  return { systemPrompt: base, ordinals, earlierTurnsOmitted: hasOmittedLine };
}

function ordinalList(ordinals: readonly number[]): string {
  if (ordinals.length === 1) return String(ordinals[0]);
  if (ordinals.length === 2) return `${ordinals[0]} and ${ordinals[1]}`;
  return `${ordinals.slice(0, -1).join(", ")}, and ${ordinals.at(-1)}`;
}

function retainedMetadata(ordinals: readonly number[], earlierTurnsOmitted: boolean): string {
  return [
    RETAINED_METADATA_START,
    `The retained completed turns below correspond to original conversation turns ${ordinalList(ordinals)}, in chronological order.`,
    earlierTurnsOmitted
      ? "Earlier completed turns are not included."
      : "No earlier completed turns are omitted.",
    `If the user refers to an omitted turn, reply exactly: "${OMITTED_TURN_REPLY}" Do not infer omitted content.`,
    "Do not renumber retained turns from 1 or describe them using local or window turn numbers.",
    RETAINED_METADATA_END,
  ].join("\n");
}

function withRetainedMetadata(
  systemPrompt: string | undefined,
  ordinals: readonly number[],
  earlierTurnsOmitted: boolean,
): string | undefined {
  if (ordinals.length === 0) return systemPrompt;
  const metadata = retainedMetadata(ordinals, earlierTurnsOmitted);
  return systemPrompt === undefined ? metadata : `${systemPrompt}\n\n${metadata}`;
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
        retained_original_turn_ordinals: [],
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
  const parsedMetadata = splitRetainedMetadata(context.systemPrompt);
  const completedTurns = historicalTurns(historicalMessages, parsedMetadata.ordinals);
  const retainedNewestFirst: HistoricalTurn[] = [];
  let retainedCharacters = 0;
  for (let index = completedTurns.length - 1; index >= 0; index -= 1) {
    const turn = completedTurns[index]!;
    if (retainedNewestFirst.length >= options.historyTurns) break;
    if (retainedCharacters + turn.characterCount > options.historyChars) break;
    retainedNewestFirst.push(turn);
    retainedCharacters += turn.characterCount;
  }
  retainedNewestFirst.reverse();
  const retainedHistory = retainedNewestFirst.flatMap((turn) => turn.messages);
  const retainedOrdinals = retainedNewestFirst.map((turn) => turn.ordinal);
  const projectedMessages = [...retainedHistory, ...currentMessages];
  const dropped = droppedContentCounts(historicalMessages);
  const historicalTurnCount = historicalMessages.filter((message) => message.role === "user").length;
  const projectedSystemPrompt = withRetainedMetadata(
    parsedMetadata.systemPrompt,
    retainedOrdinals,
    parsedMetadata.earlierTurnsOmitted === true || historicalTurnCount > retainedNewestFirst.length,
  );
  return {
    context: {
      ...(projectedSystemPrompt === undefined ? {} : { systemPrompt: projectedSystemPrompt }),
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
      retained_original_turn_ordinals: retainedOrdinals,
      projection_elapsed_ms: performance.now() - startedAt,
    },
  };
}
