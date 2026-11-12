import type { JsonValue } from "@earendil-works/pi-agent-core";

import { canonicalSha256 } from "../contracts.js";
import { providerAssistantMessage } from "../providers/yxdp-python-tool-gateway.js";
import { projectControlledContinuation } from "./isolated-review-context.js";
import { limitModelToolResults } from "./tool-result-limit.js";

type ObjectValue = Record<string, unknown>;
const invalid = "agent_runtime_input_measurement_invalid";

function object(value: unknown): ObjectValue {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error(invalid);
  return value as ObjectValue;
}

/** A single database snapshot; this path never materializes/drives a Session. */
export interface InputMeasurementSnapshot {
  session_id: string;
  run_id: string;
  attempt_id: string;
  terminal_outcome: string | null;
  fact: unknown;
  state: unknown;
  assistant_id: string;
  assistant: unknown;
  result_committed: boolean;
}

export function measureControlledNextInput(
  runId: string, input: ObjectValue, snapshot: InputMeasurementSnapshot | undefined,
): ObjectValue {
  const keys = ["schema_version", "attempt_id", "invocation_id", "current_model_payload_hash", "public_result", "public_result_hash"];
  if (Object.keys(input).length !== keys.length || keys.some(key => !(key in input)) ||
      input.schema_version !== "agent-next-input-measurement/v1" ||
      ![runId, input.attempt_id, input.invocation_id].every(v => typeof v === "string" && v.length > 0 && v.length <= 128) ||
      ![input.current_model_payload_hash, input.public_result_hash].every(v => typeof v === "string" && /^[0-9a-f]{64}$/.test(v))) {
    throw new Error(invalid);
  }
  const publicResult = object(input.public_result);
  if (Object.keys(publicResult).some(key => key.startsWith("_host_")) ||
      canonicalSha256(publicResult) !== input.public_result_hash) throw new Error(invalid);
  if (snapshot === undefined || snapshot.run_id !== runId || snapshot.attempt_id !== input.attempt_id ||
      snapshot.terminal_outcome !== null || snapshot.result_committed) {
    throw new Error("agent_runtime_input_measurement_identity_mismatch");
  }
  const fact = object(snapshot.fact);
  const payload = object(fact.payload);
  const basis = object(fact.measurement_basis);
  const raw = object(basis.payload);
  if (fact.schema_version !== "agent-terminal-model-payload/v3" || fact.run_id !== runId ||
      fact.attempt_id !== input.attempt_id || fact.payload_hash !== input.current_model_payload_hash ||
      canonicalSha256(payload) !== fact.payload_hash ||
      Buffer.byteLength(JSON.stringify(payload), "utf8") !== fact.input_bytes ||
      canonicalSha256(basis) !== fact.measurement_basis_hash ||
      ![payload, raw].every(p => p.run_id === runId && p.attempt_id === input.attempt_id && p.session_id === snapshot.session_id) ||
      raw.logical_call_id !== payload.logical_call_id ||
      !(basis.generatorContractVersion === null || typeof basis.generatorContractVersion === "string")) {
    throw new Error("agent_runtime_input_measurement_context_mismatch");
  }
  const phase = object(object(snapshot.state).phase);
  const batch = object(phase.batch);
  const call = Array.isArray(batch.calls) && batch.calls.length === 1 ? object(batch.calls[0]) : undefined;
  const assistantEntry = object(snapshot.assistant);
  const assistant = providerAssistantMessage(assistantEntry.message);
  const toolCalls = (assistant.content as ObjectValue[]).filter(c => c.type === "toolCall");
  const toolCall = toolCalls[Number(call?.sourceIndex)];
  if (phase.kind !== "tools" || call === undefined || call.resultEntryId !== input.invocation_id || call.status === "completed" ||
      snapshot.assistant_id !== batch.assistantEntryId || toolCalls.length !== 1 ||
      toolCall?.name !== "document_source_quote") {
    throw new Error("agent_runtime_input_measurement_invocation_mismatch");
  }
  const next = structuredClone(raw);
  const context = object(next.context);
  if (!Array.isArray(context.messages)) throw new Error(invalid);
  context.messages.push(assistant, {
    role: "toolResult", toolCallId: toolCall.id, toolName: toolCall.name,
    content: [{ type: "text", text: JSON.stringify(publicResult) }], isError: false,
    // The real result gets a current 13-digit timestamp. Keep the same width;
    // the receipt hash names this measured template, not a future dispatch.
    timestamp: 9_999_999_999_999,
  });
  const projected = limitModelToolResults(projectControlledContinuation(next as JsonValue,
    typeof basis.generatorContractVersion === "string" ? basis.generatorContractVersion : undefined));
  return {
    schema_version: "agent-next-input-measurement/v1", run_id: runId,
    attempt_id: input.attempt_id, invocation_id: input.invocation_id,
    current_model_payload_hash: input.current_model_payload_hash,
    public_result_hash: input.public_result_hash,
    input_bytes: Buffer.byteLength(JSON.stringify(projected), "utf8"),
    measured_template_hash: canonicalSha256(projected),
  };
}
