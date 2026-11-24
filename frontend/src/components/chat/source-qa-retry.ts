import { isSourceQaResult, type SourceQaResult } from "./source-qa-presentation";

const prefix = "default-agent:";

function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;
}

function snapshot(value: unknown, expected: SourceQaResult, messageId?: string) {
  const state = object(value);
  const result = state?.sourceQa;
  return state?.terminal === true && state.status === "failed" && isSourceQaResult(result)
    && result.turn_id === expected.turn_id && result.question === expected.question
    && (!messageId || !state.message_id || state.message_id === messageId);
}

export function sourceQaRetryOrigin(result: SourceQaResult, message: { id: string; parts?: unknown[] }, history: unknown) {
  if (result.status !== "failed" || !result.question?.trim()) return undefined;
  const keys = new Set<string>();
  for (const part of message.parts ?? []) {
    const invocation = object(object(part)?.toolInvocation);
    if (invocation?.toolName !== "default_agent" || typeof invocation.toolCallId !== "string") continue;
    let terminal = invocation.result;
    if (typeof terminal === "string") {
      try { terminal = JSON.parse(terminal); } catch { continue; }
    }
    if (snapshot(terminal, result)) keys.add(invocation.toolCallId);
  }
  for (const [key, value] of Object.entries(object(history) ?? {})) {
    if (snapshot(object(value)?.sourceQa, result, message.id)) keys.add(key);
  }
  const key = keys.size === 1 ? [...keys][0] : undefined;
  return key?.startsWith(prefix) && key.length > prefix.length ? key.slice(prefix.length) : undefined;
}

export type SourceQaRetryRequest = {content: string; retry_source_message_id: string; client_message_id: string};
