import { createHash } from "node:crypto";

import type { AgentHarnessTool, AgentHarnessToolInvocation, JsonValue, Session } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";

import { canonicalDomainHash, canonicalSha256, validateContract } from "../contracts.js";
import type { RuntimeProfilePolicy } from "../runtime/runtime-profile.js";
import type { ExecutionToolSpec } from "../runtime/agent-runtime.js";
import type { GatewayAuthorization } from "./yxdp-python-gateway.js";
import { completionPreflightNoToolCandidate, dispatchedRevisionCandidateHash, projectReviewReturnBudgetTemplate } from "../runtime/isolated-review-context.js";
import {
  JSON_REVIEW_FORMAT_ERROR, JSON_REVIEW_FORMAT_EXECUTION, JSON_REVIEW_FORMAT_MARKER, jsonReviewSource,
} from "../runtime/json-review.js";

export const TOOL_RECEIPT_FACT_PREFIX = "yxdp.tool-receipt/";
export const COMPLETION_RECEIPT_FACT_PREFIX = "yxdp.completion/";
export const TOOL_ACCEPTANCE_FACT_PREFIX = "yxdp.tool-acceptance/";
export const ASSISTANT_FINALIZATION_FACT_PREFIX = "yxdp.finalization/";
export const MODEL_INPUT_BUDGET_FACT_PREFIX = "yxdp.model-input-budget/";

const PARAMETERS = {
  "effect_probe.increment": Type.Object({
    probe_id: Type.String({ description: "Exact UUID of the pre-authorized test probe." }),
  }, { additionalProperties: false }),
  "authoring.draft.get": Type.Object({
    draft_id: Type.String({ format: "uuid", description: "Exact UUID of the Session-bound draft." }),
  }, { additionalProperties: false }),
  "authoring.draft.revise": Type.Object({
    draft_id: Type.String({ format: "uuid", description: "Exact UUID returned by authoring.draft.get." }),
    base_revision: Type.Object({
      revision: Type.Integer({ minimum: 0 }),
      content_hash: Type.String({ pattern: "^[0-9a-f]{64}$" }),
    }, { additionalProperties: false }),
    commands: Type.Array(Type.Object({
      name: Type.Literal("set_skill_identity"),
      arguments: Type.Object({
        display_name: Type.String({ minLength: 1, maxLength: 120 }),
        description: Type.String({ minLength: 1, maxLength: 1000 }),
      }, { additionalProperties: false }),
    }, { additionalProperties: false }), { minItems: 1, maxItems: 16 }),
  }, { additionalProperties: false }),
} as const;

type JsonRecord = Record<string, unknown>;

export interface ToolReceiptV1 extends JsonRecord {
  schema_version: "agent-runtime.v1";
  receipt_id: string;
  invocation_id: string;
  tool_name: string;
  args_hash: string;
  status: "succeeded" | "failed" | "rejected" | "cancelled";
  replay_policy: "safe" | "never";
  effect_committed: boolean;
  termination_eligible: boolean;
  result: JsonRecord;
  error_code: string | null;
  error_message_safe: string | null;
  business_refs: string[];
  evidence_refs: string[];
  artifact_refs: string[];
  created_at: string;
}

export interface CompletionReceiptV1 extends JsonRecord {
  schema_version: "agent-runtime.v1";
  completion_receipt_id: string;
  verification_id: string;
  request_hash: string;
  run_id: string;
  completion_kind: "effect_probe_v1" | "authoring_revision_v1" | "default_agent_turn_v1";
  qualified: boolean;
  tool_receipt_refs: string[];
  model_receipt_refs: string[];
  business_refs: string[];
  validation_refs: string[];
  failure_codes: string[];
  created_at: string;
}

export interface ToolSettlement {
  toolReceipt: ToolReceiptV1;
  completionReceipt?: CompletionReceiptV1;
}

export interface AssistantFinalizationReceiptV1 extends JsonRecord {
  schema_version: "agent-runtime.v1";
  receipt_id: string;
  request_id: string;
  request_hash: string;
  run_id: string;
  attempt_id: string;
  finalization_kind:
    | "generic_citation_audit"
    | "default_agent_kb_v2"
    | "default_agent_controlled_excerpt_v1"
    | "default_agent_controlled_protocol_incomplete_v1"
    | "default_agent_composable_evidence_v1"
    | "default_agent_composable_evidence_unavailable_v1"
    | "default_agent_composable_mixed_v1"
    | "default_agent_composable_partial_v1"
    | "default_agent_composable_evidence_v2"
    | "default_agent_composable_evidence_unavailable_v2"
    | "default_agent_composable_mixed_v2"
    | "default_agent_composable_ordinary_v2";
  final_text: string;
  final_text_hash: string;
  artifact_projection_json: JsonRecord;
  evidence_refs: string[];
  tool_receipt_refs: string[];
  model_receipt_refs: string[];
  created_at: string;
}

interface DefaultAgentFinalizationContext extends JsonRecord {
  schema_version: "agent-runtime.v1";
  run_id: string;
  attempt_id: string;
  host_state: "active" | "finalizing";
  current_round: number;
  tool_receipt_refs: string[];
  tools_terminal: boolean;
  model_receipt_refs: string[];
  models_healthy: boolean;
  finalization_receipt: AssistantFinalizationReceiptV1 | null;
}

interface ControlledNoToolRecoveryContext extends JsonRecord {
  schema_version: "default-agent-controlled-no-tool-recovery/v1";
  phase: string;
  allowed_actions: string[];
  remaining_model_rounds: number;
  recovery_permitted: boolean;
}

interface ComposableCompletionPreflightContext extends JsonRecord {
  schema_version:
    | "default-agent-composable-completion-preflight/v1"
    | "default-agent-composable-completion-preflight/v2"
    | "default-agent-composable-completion-preflight/v3"
    | "default-agent-composable-completion-preflight/v4";
  recovery_permitted: true;
  recovery_prompt: string;
}

interface ToolGatewayOptions {
  baseUrl: string;
  serviceToken: string;
  authorization: () => GatewayAuthorization | undefined;
  session: Session;
  policy: RuntimeProfilePolicy;
  toolSpecs?: readonly ExecutionToolSpec[];
  isolatedReviewExecution?: {
    maxTokens: number;
    temperature: number;
    parallelToolCalls: false;
  };
  now?: () => number;
}

interface ToolAcceptanceV1 extends JsonRecord {
  schema_version: "agent-runtime.v1";
  invocation_id: string;
  status: "accepted";
  status_url: string;
  poll_after_ms: number;
  deadline_at: string;
}

function record(value: unknown, code: string): JsonRecord {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error(code);
  return value as JsonRecord;
}

function requireString(value: unknown, code: string): string {
  if (typeof value !== "string" || value.length === 0) throw new Error(code);
  return value;
}

function requireText(value: unknown, code: string): string {
  if (typeof value !== "string") throw new Error(code);
  return value;
}

function stringArray(value: unknown, code: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) throw new Error(code);
  return value as string[];
}

function isoWithMicroseconds(value: number): string {
  return new Date(value).toISOString().replace(/(\.\d{3})Z$/, "$1000Z");
}

export function providerAssistantMessage(value: unknown): JsonRecord {
  const message = record(value, "agent_terminal_budget_assistant_invalid");
  if (message.role !== "assistant" || !Array.isArray(message.content)) {
    throw new Error("agent_terminal_budget_assistant_invalid");
  }
  const content = message.content.map((raw) => {
    const item = record(raw, "agent_terminal_budget_assistant_content_invalid");
    if (item.type === "text") return { type: "text", text: requireText(item.text, "agent_terminal_budget_text_invalid") };
    if (item.type === "thinking") {
      return { type: "thinking", thinking: requireText(item.thinking, "agent_terminal_budget_thinking_invalid") };
    }
    if (item.type === "toolCall") {
      return {
        type: "toolCall",
        id: requireString(item.id, "agent_terminal_budget_tool_call_id_invalid"),
        name: requireString(item.name, "agent_terminal_budget_tool_name_invalid"),
        arguments: item.arguments as JsonValue,
      };
    }
    throw new Error("agent_terminal_budget_assistant_content_invalid");
  });
  return { role: "assistant", content, timestamp: Number(message.timestamp) };
}

export function buildTerminalInputBudgetContext(options: {
  modelPayload: JsonValue;
  continuationPayload?: JsonValue;
  assistantMessage: unknown;
  invocationId: string;
  toolCallId: string;
  toolName: string;
  isolatedReviewExecution?: {
    maxTokens: number;
    temperature: number;
    parallelToolCalls: false;
  };
}): JsonRecord {
  const payload = record(options.modelPayload, "agent_terminal_budget_model_payload_invalid");
  const payloadJson = JSON.stringify(payload);
  const continuationPayload = record(
    options.continuationPayload ?? options.modelPayload,
    "agent_terminal_budget_continuation_payload_invalid",
  );
  const payloadContext = record(payload.context, "agent_terminal_budget_model_context_invalid");
  const completionReviewPhase = typeof payloadContext.systemPrompt === "string"
    && payloadContext.systemPrompt.startsWith("You are the completion preflight for one ordinary Chat turn.");
  // A completion-review tool result returns to the small, Host-frozen review
  // request. It must not be measured as though it were appended to the much
  // larger parent continuation. The parent request is measured independently
  // by prepareDefaultAgentModelRound when it actually resumes.
  const terminalBasis = completionReviewPhase ? payload : continuationPayload;
  const nextPayload = structuredClone(terminalBasis) as JsonRecord;
  const context = record(nextPayload.context, "agent_terminal_budget_context_invalid");
  if (!Array.isArray(context.messages)) throw new Error("agent_terminal_budget_messages_invalid");
  const placeholder = `__yxdp_terminal_result_${options.invocationId}__`;
  context.messages = [
    ...(context.messages as JsonValue[]),
    providerAssistantMessage(options.assistantMessage) as JsonValue,
    {
      role: "toolResult",
      toolCallId: options.toolCallId,
      toolName: options.toolName,
      content: [{ type: "text", text: placeholder }],
      isError: false,
      timestamp: 9_999_999_999_999,
    },
  ];
  const serialized = JSON.stringify(completionReviewPhase ? nextPayload
    : projectReviewReturnBudgetTemplate(nextPayload as JsonValue, placeholder));
  const encodedPlaceholder = JSON.stringify(placeholder);
  const marker = serialized.indexOf(encodedPlaceholder);
  if (marker < 0 || marker !== serialized.lastIndexOf(encodedPlaceholder)) {
    throw new Error("agent_terminal_budget_template_placeholder_invalid");
  }
  const preimage: JsonRecord = {
    schema_version: "agent-terminal-input-budget/v1",
    current_model_payload_hash: canonicalSha256(payload),
    current_model_input_bytes: Buffer.byteLength(payloadJson, "utf8"),
    terminal_request_prefix_bytes: Buffer.byteLength(serialized.slice(0, marker), "utf8"),
    terminal_request_suffix_bytes: Buffer.byteLength(
      serialized.slice(marker + encodedPlaceholder.length),
      "utf8",
    ),
    isolated_context_request_prefix_bytes: 0,
    isolated_context_request_suffix_bytes: 0,
  };
  const revisionCandidateHash = dispatchedRevisionCandidateHash(payload as JsonValue);
  if (revisionCandidateHash !== undefined) {
    preimage.schema_version = "agent-terminal-input-budget/v3";
    preimage.dispatched_revision_candidate_hash = revisionCandidateHash;
  }
  const jsonSource = jsonReviewSource(payload);
  if (jsonSource !== undefined) {
    preimage.schema_version = "agent-terminal-input-budget/v2";
    preimage.dispatched_review_context_hash = jsonSource.review_context_hash;
  }
  if (Array.isArray(payloadContext.messages) && payloadContext.messages.length === 1 &&
      Array.isArray(payloadContext.tools) && payloadContext.tools.length === 1 &&
      (payloadContext.tools[0] as JsonRecord)?.name === "document_source_quote") {
    const sourceMessage = payloadContext.messages[0] as JsonRecord;
    if (sourceMessage.role === "user" && typeof sourceMessage.content === "string") {
      let source: JsonRecord | undefined;
      try { source = JSON.parse(sourceMessage.content) as JsonRecord; } catch { /* not an isolated request */ }
      if (source?.schema_version === "default-agent-composable-parent-boundary/v2") {
        const assistant = record(options.assistantMessage, "agent_parent_dispatch_assistant_invalid");
        if (payload.run_id !== source.run_id || payload.attempt_id !== source.attempt_id ||
            typeof payload.logical_call_id !== "string" ||
            typeof assistant.responseId !== "string" || !assistant.responseId ||
            typeof source.completion_token !== "string" || !source.completion_token) {
          throw new Error("agent_parent_dispatch_binding_invalid");
        }
        preimage.schema_version = "agent-terminal-input-budget/v4";
        preimage.dispatched_parent_boundary_hash = canonicalSha256(source);
        preimage.dispatched_parent_completion_token = source.completion_token;
        preimage.dispatched_model_audit_call_id = assistant.responseId;
        preimage.dispatched_model_logical_call_id = payload.logical_call_id;
      }
      if (["host-bound-review-decisions/v2", "host-bound-review-decisions/v3"].includes(String(source?.schema_version))) {
        if (source === undefined) throw new Error("agent_review_dispatch_binding_invalid");
        if (typeof source.review_context_hash !== "string" || !/^sha256:[0-9a-f]{64}$/.test(source.review_context_hash)) {
          throw new Error("agent_review_dispatch_binding_invalid");
        }
        preimage.schema_version = "agent-terminal-input-budget/v2";
        preimage.dispatched_review_context_hash = source.review_context_hash;
      }
    }
  }
  const isolatedPayload = structuredClone(continuationPayload) as JsonRecord;
  const isolatedPlaceholder = `__yxdp_isolated_context_${options.invocationId}__`;
  isolatedPayload.context = isolatedPlaceholder;
  if (options.isolatedReviewExecution !== undefined) {
    isolatedPayload.options = {
      ...record(isolatedPayload.options, "agent_terminal_budget_isolated_options_invalid"),
      ...options.isolatedReviewExecution,
    };
  }
  const isolatedSerialized = JSON.stringify(isolatedPayload);
  const isolatedEncoded = JSON.stringify(isolatedPlaceholder);
  const isolatedMarker = isolatedSerialized.indexOf(isolatedEncoded);
  if (
    isolatedMarker < 0
    || isolatedMarker !== isolatedSerialized.lastIndexOf(isolatedEncoded)
  ) throw new Error("agent_terminal_budget_isolated_template_invalid");
  preimage.isolated_context_request_prefix_bytes = Buffer.byteLength(
    isolatedSerialized.slice(0, isolatedMarker), "utf8",
  );
  preimage.isolated_context_request_suffix_bytes = Buffer.byteLength(
    isolatedSerialized.slice(isolatedMarker + isolatedEncoded.length), "utf8",
  );
  return { ...preimage, context_hash: canonicalSha256(preimage) };
}

function parseToolReceipt(value: unknown): ToolReceiptV1 {
  const validation = validateContract("tool-receipt.schema.json", value);
  if (!validation.valid) throw new Error(`agent_tool_receipt_invalid:${validation.errors.join("|")}`);
  const item = record(value, "agent_tool_receipt_invalid");
  return {
    ...item,
    schema_version: "agent-runtime.v1",
    receipt_id: requireString(item.receipt_id, "agent_tool_receipt_id_invalid"),
    invocation_id: requireString(item.invocation_id, "agent_tool_receipt_invocation_invalid"),
    tool_name: requireString(item.tool_name, "agent_tool_receipt_tool_invalid"),
    args_hash: requireString(item.args_hash, "agent_tool_receipt_hash_invalid"),
    status: item.status as ToolReceiptV1["status"],
    replay_policy: item.replay_policy as ToolReceiptV1["replay_policy"],
    effect_committed: item.effect_committed === true,
    termination_eligible: item.termination_eligible === true,
    result: record(item.result, "agent_tool_receipt_result_invalid"),
    error_code: item.error_code === null ? null : requireString(item.error_code, "agent_tool_receipt_error_invalid"),
    error_message_safe: item.error_message_safe === null
      ? null : requireString(item.error_message_safe, "agent_tool_receipt_message_invalid"),
    business_refs: stringArray(item.business_refs, "agent_tool_receipt_business_refs_invalid"),
    evidence_refs: stringArray(item.evidence_refs, "agent_tool_receipt_evidence_refs_invalid"),
    artifact_refs: stringArray(item.artifact_refs, "agent_tool_receipt_artifact_refs_invalid"),
    created_at: requireString(item.created_at, "agent_tool_receipt_created_at_invalid"),
  };
}

function parseCompletionReceipt(value: unknown): CompletionReceiptV1 {
  const validation = validateContract("completion-receipt.schema.json", value);
  if (!validation.valid) throw new Error(`agent_completion_receipt_invalid:${validation.errors.join("|")}`);
  const item = record(value, "agent_completion_receipt_invalid");
  if (
    item.completion_kind !== "effect_probe_v1" &&
    item.completion_kind !== "authoring_revision_v1" &&
    item.completion_kind !== "default_agent_turn_v1"
  ) {
    throw new Error("agent_completion_kind_invalid");
  }
  return {
    ...item,
    schema_version: "agent-runtime.v1",
    completion_receipt_id: requireString(item.completion_receipt_id, "agent_completion_receipt_id_invalid"),
    verification_id: requireString(item.verification_id, "agent_completion_verification_id_invalid"),
    request_hash: requireString(item.request_hash, "agent_completion_request_hash_invalid"),
    run_id: requireString(item.run_id, "agent_completion_run_invalid"),
    completion_kind: item.completion_kind,
    qualified: item.qualified === true,
    tool_receipt_refs: stringArray(item.tool_receipt_refs, "agent_completion_tool_refs_invalid"),
    model_receipt_refs: stringArray(item.model_receipt_refs, "agent_completion_model_refs_invalid"),
    business_refs: stringArray(item.business_refs, "agent_completion_business_refs_invalid"),
    validation_refs: stringArray(item.validation_refs, "agent_completion_validation_refs_invalid"),
    failure_codes: stringArray(item.failure_codes, "agent_completion_failure_codes_invalid"),
    created_at: requireString(item.created_at, "agent_completion_created_at_invalid"),
  };
}

function parseAssistantFinalizationReceipt(value: unknown): AssistantFinalizationReceiptV1 {
  const validation = validateContract("assistant-finalization-receipt.schema.json", value);
  if (!validation.valid) throw new Error(`agent_finalization_receipt_invalid:${validation.errors.join("|")}`);
  const item = record(value, "agent_finalization_receipt_invalid");
  if (
    item.finalization_kind !== "generic_citation_audit" &&
    item.finalization_kind !== "default_agent_kb_v2" &&
    item.finalization_kind !== "default_agent_controlled_excerpt_v1" &&
    item.finalization_kind !== "default_agent_controlled_protocol_incomplete_v1" &&
    item.finalization_kind !== "default_agent_composable_evidence_v1" &&
    item.finalization_kind !== "default_agent_composable_evidence_unavailable_v1" &&
    item.finalization_kind !== "default_agent_composable_mixed_v1" &&
    item.finalization_kind !== "default_agent_composable_partial_v1" &&
    item.finalization_kind !== "default_agent_composable_evidence_v2" &&
    item.finalization_kind !== "default_agent_composable_evidence_unavailable_v2" &&
    item.finalization_kind !== "default_agent_composable_mixed_v2" &&
    item.finalization_kind !== "default_agent_composable_ordinary_v2"
  ) {
    throw new Error("agent_finalization_kind_invalid");
  }
  return {
    ...item,
    schema_version: "agent-runtime.v1",
    receipt_id: requireString(item.receipt_id, "agent_finalization_receipt_id_invalid"),
    request_id: requireString(item.request_id, "agent_finalization_request_id_invalid"),
    request_hash: requireString(item.request_hash, "agent_finalization_request_hash_invalid"),
    run_id: requireString(item.run_id, "agent_finalization_run_invalid"),
    attempt_id: requireString(item.attempt_id, "agent_finalization_attempt_invalid"),
    finalization_kind: item.finalization_kind,
    final_text: requireText(item.final_text, "agent_finalization_text_invalid"),
    final_text_hash: requireString(item.final_text_hash, "agent_finalization_text_hash_invalid"),
    artifact_projection_json: record(item.artifact_projection_json, "agent_finalization_artifact_projection_invalid"),
    evidence_refs: stringArray(item.evidence_refs, "agent_finalization_evidence_refs_invalid"),
    tool_receipt_refs: stringArray(item.tool_receipt_refs, "agent_finalization_tool_refs_invalid"),
    model_receipt_refs: stringArray(item.model_receipt_refs, "agent_finalization_model_refs_invalid"),
    created_at: requireString(item.created_at, "agent_finalization_created_at_invalid"),
  };
}

function parseFinalizationContext(value: unknown): DefaultAgentFinalizationContext {
  const item = record(value, "agent_finalization_context_invalid");
  if (
    item.schema_version !== "agent-runtime.v1" ||
    (item.host_state !== "active" && item.host_state !== "finalizing") ||
    !Number.isSafeInteger(item.current_round) || Number(item.current_round) < 0 ||
    typeof item.tools_terminal !== "boolean" || typeof item.models_healthy !== "boolean"
  ) throw new Error("agent_finalization_context_invalid");
  const finalizationReceipt = item.finalization_receipt === null
    ? null
    : parseAssistantFinalizationReceipt(item.finalization_receipt);
  return {
    ...item,
    schema_version: "agent-runtime.v1",
    run_id: requireString(item.run_id, "agent_finalization_context_run_invalid"),
    attempt_id: requireString(item.attempt_id, "agent_finalization_context_attempt_invalid"),
    host_state: item.host_state,
    current_round: Number(item.current_round),
    tool_receipt_refs: stringArray(item.tool_receipt_refs, "agent_finalization_context_tool_refs_invalid"),
    tools_terminal: item.tools_terminal,
    model_receipt_refs: stringArray(item.model_receipt_refs, "agent_finalization_context_model_refs_invalid"),
    models_healthy: item.models_healthy,
    finalization_receipt: finalizationReceipt,
  };
}

function parseControlledNoToolRecovery(value: unknown): ControlledNoToolRecoveryContext | null {
  const envelope = record(value, "agent_controlled_no_tool_recovery_invalid");
  const raw = envelope.controlled_no_tool_recovery;
  if (raw === null) return null;
  const recovery = record(raw, "agent_controlled_no_tool_recovery_invalid");
  const allowedActions = stringArray(recovery.allowed_actions, "agent_controlled_no_tool_recovery_actions_invalid");
  const validActions = new Set(["query", "find", "read", "open", "select", "explain", "review", "revise", "stop"]);
  if (
    envelope.schema_version !== "agent-runtime.v1" ||
    recovery.schema_version !== "default-agent-controlled-no-tool-recovery/v1" ||
    typeof recovery.phase !== "string" || recovery.phase.length === 0 ||
    !Number.isSafeInteger(recovery.remaining_model_rounds) || Number(recovery.remaining_model_rounds) < 0 ||
    typeof recovery.recovery_permitted !== "boolean" ||
    allowedActions.length !== new Set(allowedActions).size ||
    allowedActions.some((action) => !validActions.has(action))
  ) throw new Error("agent_controlled_no_tool_recovery_invalid");
  return { ...recovery, schema_version: "default-agent-controlled-no-tool-recovery/v1", phase: recovery.phase,
    allowed_actions: allowedActions, remaining_model_rounds: Number(recovery.remaining_model_rounds),
    recovery_permitted: recovery.recovery_permitted };
}

function parseComposableCompletionPreflight(
  value: unknown,
): ComposableCompletionPreflightContext | null {
  const envelope = record(value, "agent_composable_completion_preflight_invalid");
  const raw = envelope.composable_completion_preflight;
  if (raw === null) return null;
  const context = record(raw, "agent_composable_completion_preflight_invalid");
  const schemaVersion = context.schema_version;
  if (
    envelope.schema_version !== "agent-runtime.v1"
    || ![
      "default-agent-composable-completion-preflight/v1",
      "default-agent-composable-completion-preflight/v2",
      "default-agent-composable-completion-preflight/v3",
      "default-agent-composable-completion-preflight/v4",
    ].includes(String(schemaVersion))
    || context.recovery_permitted !== true
    || typeof context.recovery_prompt !== "string"
    || !context.recovery_prompt.startsWith("[HOST_COMPLETION_PREFLIGHT_V1]\n")
  ) throw new Error("agent_composable_completion_preflight_invalid");
  return {
    ...context,
    schema_version: schemaVersion as ComposableCompletionPreflightContext["schema_version"],
    recovery_permitted: true,
    recovery_prompt: context.recovery_prompt,
  };
}

function sha256Text(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function parseToolAcceptance(value: unknown): ToolAcceptanceV1 {
  const validation = validateContract("tool-acceptance.schema.json", value);
  if (!validation.valid) throw new Error(`agent_tool_acceptance_invalid:${validation.errors.join("|")}`);
  const item = record(value, "agent_tool_acceptance_invalid");
  if (
    item.status !== "accepted" || typeof item.poll_after_ms !== "number" ||
    !Number.isSafeInteger(item.poll_after_ms) || item.poll_after_ms < 100 || item.poll_after_ms > 30_000
  ) throw new Error("agent_tool_acceptance_invalid");
  return {
    ...item,
    schema_version: "agent-runtime.v1",
    invocation_id: requireString(item.invocation_id, "agent_tool_acceptance_invocation_invalid"),
    status: "accepted",
    status_url: requireString(item.status_url, "agent_tool_acceptance_url_invalid"),
    poll_after_ms: item.poll_after_ms,
    deadline_at: requireString(item.deadline_at, "agent_tool_acceptance_deadline_invalid"),
  };
}

async function responseJson(response: Response): Promise<unknown> {
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new Error("agent_python_tool_gateway_response_invalid");
  }
  if (!response.ok) {
    const item = record(value, "agent_python_tool_gateway_rejected");
    const detail = typeof item.detail === "object" && item.detail !== null
      ? record(item.detail, "agent_python_tool_gateway_rejected") : item;
    throw new Error(typeof detail.code === "string" ? detail.code : "agent_python_tool_gateway_rejected");
  }
  return value;
}

export class YxdpPythonToolGateway {
  readonly tools: AgentHarnessTool<object | undefined>[];
  private readonly now: () => number;
  private testBoundaryHook: ((boundary: "receipt_parsed_before_persist") => Promise<void>) | undefined;
  private readonly specs = new Map<string, ExecutionToolSpec>();

  constructor(private readonly options: ToolGatewayOptions) {
    if (options.baseUrl.length === 0 || options.serviceToken.length < 32) {
      throw new Error("agent_python_tool_gateway_config_invalid");
    }
    this.now = options.now ?? Date.now;
    for (const spec of options.toolSpecs ?? []) {
      if (this.specs.has(spec.name)) throw new Error("agent_runtime_tool_specs_duplicate");
      this.specs.set(spec.name, spec);
    }
    this.tools = options.policy.runtimeProfile === "default_agent_v1"
      ? [...this.specs.values()].filter((spec) => spec.owner === "python").map((spec) => this.tool(spec.name, spec))
      : options.policy.toolNames.map((name) => this.tool(name));
  }

  installTestBoundaryHook(hook: ((boundary: "receipt_parsed_before_persist") => Promise<void>) | undefined): void {
    this.testBoundaryHook = hook;
  }

  private startedHostIdentity: string | undefined;
  private toolPolicyIdentity: string | undefined;
  private materialPrepareTools: Set<string> | undefined;

  private captureToolPolicy(host: JsonRecord, identity: { run_id: string; attempt_id: string }): void {
    if (host.run_id !== identity.run_id || host.attempt_id !== identity.attempt_id) {
      throw new Error("agent_host_start_response_identity_mismatch");
    }
    const allowed = host.material_prepare_tools;
    if (allowed !== undefined && (!Array.isArray(allowed) || allowed.length !== 2
      || !allowed.includes("list_skills") || !allowed.includes("request_skill_selection"))) {
      throw new Error("agent_material_prepare_tool_policy_invalid");
    }
    this.toolPolicyIdentity = `${identity.run_id}:${identity.attempt_id}`;
    this.materialPrepareTools = allowed === undefined ? undefined : new Set(allowed as string[]);
  }

  isMaterialPreparation(identity: { run_id: string; attempt_id: string }): boolean {
    return this.toolPolicyIdentity === `${identity.run_id}:${identity.attempt_id}` && this.materialPrepareTools !== undefined;
  }

  async assertDefaultAgentToolAllowed(identity: { run_id: string; attempt_id: string }, name: string): Promise<void> {
    await this.projectMaterialPreparation(identity, {});
    if (this.materialPrepareTools !== undefined && !this.materialPrepareTools.has(name)) {
      throw new Error("material_prepare_tool_forbidden");
    }
  }

  async projectMaterialPreparation(identity: { run_id: string; attempt_id: string }, payload: JsonValue): Promise<JsonValue> {
    if (this.toolPolicyIdentity !== `${identity.run_id}:${identity.attempt_id}`) {
      const response = await fetch(`${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/start`,
        { method: "POST", headers: this.serviceHeaders(), body: JSON.stringify({ attempt_id: identity.attempt_id }) });
      this.captureToolPolicy(record(await responseJson(response), "agent_host_start_response_invalid"), identity);
      this.startedHostIdentity = `${identity.run_id}:${identity.attempt_id}`;
    }
    if (!this.materialPrepareTools) return payload;
    const request = record(payload, "agent_material_prepare_payload_invalid");
    const context = request.context == null ? {} : record(request.context, "agent_material_prepare_context_invalid");
    return { ...request, context: { ...context,
      systemPrompt: "本轮是材料准备：只发现并推荐可用技能，不读材料、不执行任务。先 list_skills；有候选用 request_skill_selection；无候选由平台收尾。",
      tools: (Array.isArray(context.tools) ? context.tools : []).filter(tool =>
        tool !== null && typeof tool === "object" && !Array.isArray(tool) && this.materialPrepareTools!.has(String(tool.name))),
    } };
  }

  async initialSelectedSkillCall(identity: { run_id: string; attempt_id: string }): Promise<import("@earendil-works/pi-ai").ToolCall | undefined> {
    this.requireDefaultAgentProfile();
    const callId = `host-selected-skill:${identity.run_id}`;
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/start`,
      { method: "POST", headers: this.serviceHeaders(), body: JSON.stringify({ attempt_id: identity.attempt_id }) },
    );
    const host = record(await responseJson(response), "agent_host_start_response_invalid");
    this.captureToolPolicy(host, identity);
    if (host.run_id !== identity.run_id || host.attempt_id !== identity.attempt_id) {
      throw new Error("agent_host_start_response_identity_mismatch");
    }
    this.startedHostIdentity = `${identity.run_id}:${identity.attempt_id}`;
    if (host.initial_tool_call == null) return undefined;
    const prior = await this.options.session.findEntries({type: "message", order: "desc"});
    if (prior.some((entry) => entry.type === "message" && entry.message.role === "toolResult"
      && entry.message.toolCallId === callId && entry.message.isError)) {
      // A rejected envelope has no Python invocation. Fail once, rather than
      // dispatching forever or silently switching this request to source QA.
      throw new Error("agent_selected_skill_dispatch_failed");
    }
    const call = record(host.initial_tool_call, "agent_host_initial_tool_call_invalid");
    if (call.id !== `host-selected-skill:${identity.run_id}` || call.name !== "run_skill" || !this.specs.has("run_skill")) {
      throw new Error("agent_host_initial_tool_call_invalid");
    }
    if (!Number.isSafeInteger(call.timeout_ms) || Number(call.timeout_ms) < 1 || Number(call.timeout_ms) > 7_320_000) {
      throw new Error("agent_host_initial_tool_timeout_invalid");
    }
    await this.options.session.setCustomFact(`yxdp.selected-skill-timeout/${identity.run_id}`, Number(call.timeout_ms));
    return { type: "toolCall", id: String(call.id), name: "run_skill",
      arguments: record(call.arguments, "agent_host_initial_tool_args_invalid") };
  }

  async prepareDefaultAgentModelRound(
    identity: { run_id: string; attempt_id: string },
    modelPayload?: unknown,
    continuationPayload?: unknown,
    measurementBasis?: { payload: JsonValue; generatorContractVersion: string | null },
  ): Promise<void> {
    this.requireDefaultAgentProfile();
    if (this.startedHostIdentity !== `${identity.run_id}:${identity.attempt_id}`) {
      const hostResponse = await fetch(
        `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/start`,
        {
          method: "POST",
          headers: this.serviceHeaders(),
          body: JSON.stringify({ attempt_id: identity.attempt_id }),
        },
      );
      this.captureToolPolicy(record(await responseJson(hostResponse), "agent_host_start_response_invalid"), identity);
    }
    this.startedHostIdentity = undefined;
    const context = await this.finalizationContext(identity);
    if (context.host_state !== "active") throw new Error("agent_host_round_state_invalid");
    const modelCount = context.model_receipt_refs.length;
    if (context.current_round < modelCount || context.current_round > modelCount + 1) {
      throw new Error("agent_host_round_model_receipt_drift");
    }
    const round = modelCount + 1;
    const payloadJson = modelPayload === undefined ? undefined : JSON.stringify(modelPayload);
    if (modelPayload !== undefined && payloadJson === undefined) {
      throw new Error("agent_host_model_payload_invalid");
    }
    const payloadHash = payloadJson === undefined ? undefined : canonicalSha256(modelPayload);
    const inputBytes = payloadJson === undefined ? undefined : Buffer.byteLength(payloadJson, "utf8");
    const roundRequest = {
      run_id: identity.run_id,
      attempt_id: identity.attempt_id,
      round,
      ...(payloadHash === undefined ? {} : { payload_hash: payloadHash, input_bytes: inputBytes }),
    };
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/rounds/${round}/start`,
      {
        method: "POST",
        headers: this.serviceHeaders(),
        body: JSON.stringify({
          attempt_id: identity.attempt_id,
          request_hash: canonicalSha256(roundRequest),
          ...(payloadHash === undefined ? {} : { payload_hash: payloadHash, input_bytes: inputBytes }),
        }),
      },
    );
    const value = record(await responseJson(response), "agent_host_round_response_invalid");
    if (value.run_id !== identity.run_id || value.attempt_id !== identity.attempt_id || value.round !== round) {
      throw new Error("agent_host_round_response_identity_mismatch");
    }
    if (modelPayload !== undefined && payloadHash !== undefined && inputBytes !== undefined) {
      const continuationJson = continuationPayload === undefined
        ? payloadJson
        : JSON.stringify(continuationPayload);
      if (continuationJson === undefined) throw new Error("agent_host_continuation_payload_invalid");
      await this.options.session.setCustomFact(`${MODEL_INPUT_BUDGET_FACT_PREFIX}${identity.run_id}`, {
        schema_version: measurementBasis === undefined ? "agent-terminal-model-payload/v2" : "agent-terminal-model-payload/v3",
        run_id: identity.run_id,
        attempt_id: identity.attempt_id,
        payload: modelPayload as JsonValue,
        payload_hash: payloadHash,
        input_bytes: inputBytes,
        continuation_payload: (
          continuationPayload === undefined ? modelPayload : continuationPayload
        ) as JsonValue,
        continuation_payload_hash: canonicalSha256(
          continuationPayload === undefined ? modelPayload : continuationPayload,
        ),
        ...(measurementBasis === undefined ? {} : {
          measurement_basis: measurementBasis,
          measurement_basis_hash: canonicalSha256(measurementBasis),
        }),
      });
    }
  }

  async defaultAgentNoToolRecoveryPrompt(
    identity: { run_id: string; attempt_id: string },
    candidateText = "",
  ): Promise<string | undefined> {
    this.requireDefaultAgentProfile();
    let reviewerRetry = false;
    const factValue = await this.options.session.getCustomFact(
      `${MODEL_INPUT_BUDGET_FACT_PREFIX}${identity.run_id}`,
    );
    if (factValue !== undefined && factValue !== null) {
      const fact = record(factValue, "agent_host_model_payload_invalid");
      if (fact.run_id !== identity.run_id || fact.attempt_id !== identity.attempt_id) {
        throw new Error("agent_host_model_payload_identity_mismatch");
      }
      const originalCandidate = completionPreflightNoToolCandidate(fact.payload as JsonValue);
      // Reviewer prose cannot become a fresh ordinary candidate or overwrite
      // the Host-frozen candidate. Reuse the existing durable recovery lane.
      if (originalCandidate !== undefined) {
        candidateText = originalCandidate;
        reviewerRetry = true;
      }
    }
    const completionResponse = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}` +
        "/composable-completion-preflight",
      {
        method: "POST",
        headers: this.serviceHeaders(),
        body: JSON.stringify({
          attempt_id: identity.attempt_id,
          candidate_text: candidateText,
          candidate_text_hash: sha256Text(candidateText),
        }),
      },
    );
    if (completionResponse.ok) {
      const completion = parseComposableCompletionPreflight(await responseJson(completionResponse));
      if (completion?.recovery_permitted === true) {
        if (!reviewerRetry) return completion.recovery_prompt;
        const prefix = "[HOST_COMPLETION_PREFLIGHT_V1]\n";
        if (!completion.recovery_prompt.startsWith(prefix)) throw new Error("agent_composable_completion_preflight_invalid");
        const renewed = record(JSON.parse(completion.recovery_prompt.slice(prefix.length)), "agent_composable_completion_preflight_invalid");
        // Reissue through Python: v4 verdict bindings belong to the preceding
        // Host round. Copying the old binding into a later retry is invalid.
        return prefix + JSON.stringify({...renewed, review_output_error:"reviewer_returned_text_without_verdict_tool"});
      }
    } else if (completionResponse.status !== 404) {
      await responseJson(completionResponse);
    }
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}` +
        `/controlled-no-tool-recovery?attempt_id=${encodeURIComponent(identity.attempt_id)}`,
      { headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    );
    const recovery = parseControlledNoToolRecovery(await responseJson(response));
    if (
      recovery === null || recovery.recovery_permitted !== true || recovery.allowed_actions.length === 0
    ) return undefined;
    const actions = recovery.allowed_actions.join("、");
    if (recovery.allowed_actions.length === 1 && recovery.allowed_actions[0] === "query") {
      return "[HOST_PROTOCOL_FINALIZATION_V2] 上一响应未提交工具动作，正文未被采用。本轮尚未开始资料查证；请只调用 document_source_quote，并提交 action=query。不要输出正文。";
    }
    return `[HOST_PROTOCOL_FINALIZATION_V2] 上一响应未提交工具动作，正文未被采用。` +
      `请只调用 document_source_quote，并从 Host 当前允许动作（${actions}）中选择恰好一个。` +
      "不要输出正文。";
  }

  async defaultAgentControlledBatchRecoveryPrompt(
    identity: { run_id: string; attempt_id: string },
  ): Promise<string | undefined> {
    this.requireDefaultAgentProfile();
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}` +
        `/controlled-no-tool-recovery?attempt_id=${encodeURIComponent(identity.attempt_id)}`,
      { headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    );
    const recovery = parseControlledNoToolRecovery(await responseJson(response));
    if (
      recovery === null || recovery.recovery_permitted !== true || recovery.allowed_actions.length === 0
    ) return undefined;
    const actions = recovery.allowed_actions.join("、");
    return "[HOST_QFO_ACTION_BATCH_REJECTED_V1] 同一有状态资料任务的一批多个动作已在执行前整体拒绝，未执行任何一个动作。" +
      `请从 Host 当前允许动作（${actions}）中只提交一个，并只使用该动作当前公开的参数。不要输出正文。`;
  }

  async defaultAgentReviewRecoveryPrompt(
    identity: { run_id: string; attempt_id: string },
    kind: "truncation" | "format",
  ): Promise<string | undefined> {
    this.requireDefaultAgentProfile();
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}` +
        `/controlled-no-tool-recovery?attempt_id=${encodeURIComponent(identity.attempt_id)}`,
      { headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    );
    const envelope = record(await responseJson(response), "agent_review_recovery_invalid");
    if (envelope.run_id !== identity.run_id || envelope.attempt_id !== identity.attempt_id) {
      throw new Error("agent_review_recovery_identity_mismatch");
    }
    const recovery = parseControlledNoToolRecovery(envelope);
    if (recovery === null || !recovery.allowed_actions.includes("review")) return undefined;
    const hash = recovery.pending_review_context_hash;
    const execution = recovery.review_execution as JsonRecord | null | undefined;
    const format = kind === "format";
    if (typeof hash !== "string" || !/^sha256:[0-9a-f]{64}$/.test(hash)
      || typeof execution !== "object" || execution === null || Array.isArray(execution)
      || execution.schema_version !== (format ? JSON_REVIEW_FORMAT_EXECUTION : "document-source-limited-explanation-review-execution/v2")
      || execution.max_attempts !== 2
      || execution.truncation_disposition !== (format ? "protocol_unavailable" : "retry_once_then_protocol_unavailable")
      || !recovery.recovery_permitted) {
      throw new Error(format ? JSON_REVIEW_FORMAT_ERROR : "agent_review_output_truncated");
    }
    // Bind the recovery to the actual dispatched review, not only the pending
    // business phase. The next dispatch still goes through the normal Host meter.
    const fact = record(await this.options.session.getCustomFact(
      `${MODEL_INPUT_BUDGET_FACT_PREFIX}${identity.run_id}`,
    ), "agent_review_recovery_payload_missing");
    const payload = record(fact.payload, "agent_review_recovery_payload_missing");
    const context = record(payload.context, "agent_review_recovery_payload_missing");
    const messages = context.messages as JsonRecord[];
    if (fact.run_id !== identity.run_id || fact.attempt_id !== identity.attempt_id
      || canonicalSha256(payload) !== fact.payload_hash || !Array.isArray(messages)
      || messages.length !== 1 || typeof messages[0]?.content !== "string"
      || JSON.parse(messages[0].content).review_context_hash !== hash
      || (format && jsonReviewSource(payload)?.format_retry !== true)) {
      throw new Error("agent_review_recovery_identity_mismatch");
    }
    return `${format ? JSON_REVIEW_FORMAT_MARKER : "[HOST_REVIEW_TRUNCATED_V1]"} ${hash}`;
  }

  async finalizeDefaultAgentAssistant(
    identity: { run_id: string; attempt_id: string },
    candidateText: string,
  ): Promise<AssistantFinalizationReceiptV1> {
    this.requireDefaultAgentProfile();
    const context = await this.finalizationContext(identity);
    if (context.finalization_receipt !== null) return context.finalization_receipt;
    if (!context.tools_terminal) throw new Error("agent_finalizer_tools_pending");
    const request = {
      schema_version: "agent-runtime.v1",
      request_id: `finalization:${sha256Text(`${identity.run_id}\0${identity.attempt_id}`).slice(0, 48)}`,
      request_hash: "",
      attempt_id: identity.attempt_id,
      candidate_text: candidateText,
      candidate_text_hash: sha256Text(candidateText),
      tool_receipt_refs: context.tool_receipt_refs,
      model_receipt_refs: context.model_receipt_refs,
    };
    request.request_hash = canonicalDomainHash("assistant_finalization_request_hash", request);
    const validation = validateContract("assistant-finalization-request.schema.json", request);
    if (!validation.valid) throw new Error(`agent_finalization_request_invalid:${validation.errors.join("|")}`);
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/finalize-assistant`,
      { method: "POST", headers: this.serviceHeaders(), body: JSON.stringify(request) },
    );
    const receipt = parseAssistantFinalizationReceipt(await responseJson(response));
    if (
      receipt.run_id !== identity.run_id || receipt.attempt_id !== identity.attempt_id ||
      receipt.request_id !== request.request_id || receipt.request_hash !== request.request_hash
    ) throw new Error("agent_finalization_receipt_identity_mismatch");
    await this.options.session.setCustomFact(
      `${ASSISTANT_FINALIZATION_FACT_PREFIX}${identity.run_id}`,
      receipt as unknown as JsonValue,
    );
    return receipt;
  }

  async getPersistedDefaultAgentFinalization(
    identity: { run_id: string; attempt_id: string },
  ): Promise<AssistantFinalizationReceiptV1 | undefined> {
    this.requireDefaultAgentProfile();
    const register = await this.options.session.getRegister(
      "fact.custom", `${ASSISTANT_FINALIZATION_FACT_PREFIX}${identity.run_id}`,
    );
    if (register !== undefined) {
      const receipt = parseAssistantFinalizationReceipt(register.value);
      if (receipt.run_id !== identity.run_id || receipt.attempt_id !== identity.attempt_id) {
        throw new Error("agent_finalization_fact_identity_mismatch");
      }
      return receipt;
    }
    const context = await this.finalizationContext(identity);
    if (context.finalization_receipt !== null) {
      await this.options.session.setCustomFact(
        `${ASSISTANT_FINALIZATION_FACT_PREFIX}${identity.run_id}`,
        context.finalization_receipt as unknown as JsonValue,
      );
      return context.finalization_receipt;
    }
    return undefined;
  }

  async verifyDefaultAgentCompletion(
    identity: { run_id: string; attempt_id: string },
    finalization: AssistantFinalizationReceiptV1,
    finalAssistantEntryId: string,
  ): Promise<CompletionReceiptV1> {
    this.requireDefaultAgentProfile();
    if (finalization.run_id !== identity.run_id || finalization.attempt_id !== identity.attempt_id) {
      throw new Error("agent_finalization_receipt_identity_mismatch");
    }
    const request = {
      schema_version: "agent-runtime.v1",
      verification_id: `completion:${sha256Text(`${identity.run_id}\0${identity.attempt_id}`).slice(0, 48)}`,
      request_hash: "",
      run_id: identity.run_id,
      completion_kind: "default_agent_turn_v1" as const,
      tool_receipt_refs: finalization.tool_receipt_refs,
      model_receipt_refs: finalization.model_receipt_refs,
      business_refs: [
        `assistant_finalization:${finalization.receipt_id}`,
        `entry:${finalAssistantEntryId}`,
      ],
    };
    request.request_hash = canonicalDomainHash("completion_request_hash", request);
    const validation = validateContract("completion-request.schema.json", request);
    if (!validation.valid) throw new Error(`agent_completion_request_invalid:${validation.errors.join("|")}`);
    const response = await fetch(`${this.options.baseUrl}/internal/agent-runtime/v1/completions/verify`, {
      method: "POST", headers: this.serviceHeaders(), body: JSON.stringify(request),
    });
    const receipt = parseCompletionReceipt(await responseJson(response));
    if (
      receipt.run_id !== identity.run_id || receipt.completion_kind !== "default_agent_turn_v1" ||
      receipt.verification_id !== request.verification_id || receipt.request_hash !== request.request_hash
    ) throw new Error("agent_completion_receipt_identity_mismatch");
    return receipt;
  }

  private async finalizationContext(
    identity: { run_id: string; attempt_id: string },
  ): Promise<DefaultAgentFinalizationContext> {
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}` +
        `/finalization-context?attempt_id=${encodeURIComponent(identity.attempt_id)}`,
      { headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    );
    const context = parseFinalizationContext(await responseJson(response));
    if (context.run_id !== identity.run_id || context.attempt_id !== identity.attempt_id) {
      throw new Error("agent_finalization_context_identity_mismatch");
    }
    return context;
  }

  private serviceHeaders(): Record<string, string> {
    return {
      authorization: `Bearer ${this.options.serviceToken}`,
      "content-type": "application/json",
    };
  }

  private requireDefaultAgentProfile(): void {
    if (this.options.policy.runtimeProfile !== "default_agent_v1") {
      throw new Error("agent_runtime_profile_mismatch");
    }
  }

  async reconcileInvocation(
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<ToolSettlement | undefined> {
    const toolReceipt = await this.lookupReceipt(invocationId, identity);
    const recovered = toolReceipt ?? (
      this.specs.get((await this.invocationToolName(invocationId)) ?? "")?.execution_mode === "async_job"
        ? await this.pollAsync(invocationId, identity, undefined, undefined)
        : undefined
    );
    if (recovered === undefined) return undefined;
    await this.persistToolReceiptFact(recovered, identity);
    if (
      this.options.policy.completionMode !== "single_terminal_tool" ||
      recovered.status !== "succeeded" || !recovered.effect_committed ||
      !recovered.termination_eligible || recovered.tool_name !== this.options.policy.terminalToolName
    ) return { toolReceipt: recovered };
    return { toolReceipt: recovered, completionReceipt: await this.verifyCompletion(recovered, identity.run_id) };
  }

  async reconcileEffectProbe(
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<ToolSettlement | undefined> {
    if (this.options.policy.runtimeProfile !== "effect_probe_v1") throw new Error("agent_runtime_profile_mismatch");
    return this.reconcileInvocation(invocationId, identity);
  }

  private toolResult(invocationId: string, settlement: ToolSettlement): {
    content: [{ type: "text"; text: string }]; details: JsonValue; terminate: boolean;
  } {
    const { toolReceipt, completionReceipt } = settlement;
    const qualified =
      this.options.policy.completionMode === "single_terminal_tool" &&
      toolReceipt.tool_name === this.options.policy.terminalToolName &&
      toolReceipt.status === "succeeded" && toolReceipt.effect_committed &&
      toolReceipt.termination_eligible && completionReceipt?.qualified === true;
    const hostControl = typeof toolReceipt.result.control === "string" ? toolReceipt.result.control : "continue";
    const hostTerminated = this.options.policy.completionMode === "host_finalizer" &&
      (hostControl === "terminate" || hostControl === "request_user_selection");
    const modelResult = Object.fromEntries(
      Object.entries(toolReceipt.result).filter(([key]) => !key.startsWith("_host_")),
    );
    return {
      content: [{
        type: "text",
        text: this.options.policy.completionMode === "host_finalizer"
          ? JSON.stringify(modelResult)
          : qualified
          ? "The authorized host effect was committed and completion was qualified."
          : `The host returned ${toolReceipt.status} for ${toolReceipt.tool_name}; continue only if the goal is not complete.`,
      }],
      details: {
        schema_version: "agent-runtime.v1",
        invocation_id: invocationId,
        tool_receipt_ref: toolReceipt.receipt_id,
        completion_receipt_ref: completionReceipt?.completion_receipt_id ?? null,
        business_refs: toolReceipt.business_refs,
        termination_qualified: qualified,
        host_control: hostControl,
      },
      terminate: qualified || hostTerminated,
    };
  }

  private tool(name: string, spec?: ExecutionToolSpec): AgentHarnessTool<object | undefined> {
    if (spec === undefined && !(name in PARAMETERS)) throw new Error("agent_runtime_profile_tool_invalid");
    const descriptions: Record<string, { label: string; description: string }> = {
      "effect_probe.increment": {
        label: "Increment authorized effect probe",
        description: "Increment the exact pre-authorized test probe once.",
      },
      "authoring.draft.get": {
        label: "Read bound Authoring draft",
        description: "Read only the current immutable revision of the Session-bound draft.",
      },
      "authoring.draft.revise": {
        label: "Revise bound Authoring draft",
        description: "Commit one identity-only immutable revision. Never Apply or publish.",
      },
    };
    const definition = spec ?? descriptions[name]!;
    return {
      name,
      label: definition.label,
      description: definition.description,
      parameters: spec === undefined
        ? PARAMETERS[name as keyof typeof PARAMETERS]
        : Type.Unsafe(spec.parameters),
      executionMode: "sequential",
      replay: spec?.replay_policy ?? "safe",
      execute: async (toolCallId, rawArgs, signal, _onUpdate, _context, invocation) => {
        const args = rawArgs as JsonRecord;
        const authorization = this.options.authorization();
        if (authorization === undefined) throw new Error("agent_tool_authorization_missing");
        if (this.options.policy.runtimeProfile === 'default_agent_v1') {
          await this.assertDefaultAgentToolAllowed({run_id: authorization.runId, attempt_id: authorization.attemptId}, name);
        }
        const metadata = await this.batchMetadata(invocation);
        if (name === "document_source_quote" && metadata.toolBatchSize !== 1) {
          // The controlled reading state machine is sequential: every legal
          // action depends on the receipt produced by the previous action.
          // Reject the whole provider batch before any Python invocation so a
          // stale sibling call can never be partially executed.
          throw new Error("agent_controlled_tool_batch_must_be_single_call");
        }
        const hostContext = name === "document_source_quote"
          ? await this.terminalInputBudgetContext(
              invocation,
              metadata.toolBatchId,
              toolCallId,
              name,
              authorization,
            )
          : undefined;
        const argsHash = canonicalDomainHash("tool_args_hash", { args });
        if (authorization.grantToken.length === 0) {
          const recovered = await this.reconcileInvocation(invocation.invocationId, {
            run_id: authorization.runId, attempt_id: authorization.attemptId,
          });
          if (recovered === undefined) throw new Error("agent_tool_receipt_missing_for_reconciliation");
          if (
            metadata.toolBatchSize !== 1 || metadata.toolBatchIndex !== 0 ||
            recovered.toolReceipt.invocation_id !== invocation.invocationId ||
            recovered.toolReceipt.args_hash !== argsHash
          ) throw new Error("agent_tool_reconciliation_identity_mismatch");
          return this.toolResult(invocation.invocationId, recovered);
        }
        const selectedTimeout = name === "run_skill" && toolCallId === `host-selected-skill:${authorization.runId}`
          ? await this.options.session.getCustomFact(`yxdp.selected-skill-timeout/${authorization.runId}`) : undefined;
        if (name === "run_skill" && toolCallId === `host-selected-skill:${authorization.runId}`
          && (!Number.isSafeInteger(selectedTimeout) || Number(selectedTimeout) < 1 || Number(selectedTimeout) > 7_320_000)) {
          throw new Error("agent_host_initial_tool_timeout_missing");
        }
        const timeoutMs = selectedTimeout === undefined ? spec?.timeout_ms ?? 30_000 : Number(selectedTimeout);
        const grantExpiry = spec === undefined || authorization.grantExpiresAt === undefined
          ? Number.POSITIVE_INFINITY : Date.parse(authorization.grantExpiresAt);
        const deadlineMs = Math.min(this.now() + timeoutMs, grantExpiry);
        if (!Number.isFinite(deadlineMs) || deadlineMs <= this.now()) throw new Error("agent_tool_deadline_expired");
        const request = {
          schema_version: "agent-runtime.v1",
          invocation_id: invocation.invocationId,
          run_id: authorization.runId,
          attempt_id: authorization.attemptId,
          tool_batch_id: metadata.toolBatchId,
          tool_batch_size: metadata.toolBatchSize,
          tool_batch_index: metadata.toolBatchIndex,
          tool_name: name,
          args,
          args_hash: argsHash,
          grant_id: authorization.grantId,
          grant_token: authorization.grantToken,
          deadline_at: isoWithMicroseconds(deadlineMs),
          cancellation_id: `cancel:${invocation.invocationId}`,
          replay_policy: spec?.replay_policy ?? "safe",
          ...(hostContext === undefined ? {} : { host_context: hostContext }),
        };
        const validation = validateContract("tool-invocation.schema.json", request);
        if (!validation.valid) throw new Error(`agent_tool_invocation_invalid:${validation.errors.join("|")}`);
        let toolReceipt: ToolReceiptV1;
        try {
          const response = await fetch(`${this.options.baseUrl}/internal/agent-runtime/v1/tools/invoke`, {
            method: "POST",
            headers: {
              authorization: `Bearer ${this.options.serviceToken}`,
              "content-type": "application/json",
              "x-agent-grant-token": authorization.grantToken,
            },
            body: JSON.stringify(request),
            ...(signal === undefined ? {} : { signal }),
          });
          const value = await responseJson(response);
          if (response.status === 202) {
            const acceptance = parseToolAcceptance(value);
            if (acceptance.invocation_id !== invocation.invocationId) {
              throw new Error("agent_tool_acceptance_identity_mismatch");
            }
            await this.persistToolAcceptance(acceptance, request.args_hash, name, {
              run_id: authorization.runId, attempt_id: authorization.attemptId,
            });
            toolReceipt = await this.pollAsync(
              invocation.invocationId,
              { run_id: authorization.runId, attempt_id: authorization.attemptId },
              acceptance,
              signal,
            );
          } else {
            toolReceipt = parseToolReceipt(value);
          }
        } catch (error) {
          const reconciled = await this.lookupReceipt(invocation.invocationId, {
            run_id: authorization.runId, attempt_id: authorization.attemptId,
          });
          if (reconciled !== undefined) toolReceipt = reconciled;
          else if (
            spec?.execution_mode === "async_job" &&
            await this.hasPersistedAcceptance(invocation.invocationId)
          ) {
              toolReceipt = await this.pollAsync(
                invocation.invocationId,
                { run_id: authorization.runId, attempt_id: authorization.attemptId },
                undefined,
                signal,
              );
          } else throw error;
        }
        if (toolReceipt.invocation_id !== invocation.invocationId || toolReceipt.args_hash !== request.args_hash) {
          throw new Error("agent_tool_receipt_identity_mismatch");
        }
        await this.testBoundaryHook?.("receipt_parsed_before_persist");
        await this.persistToolReceiptFact(toolReceipt, {
          run_id: authorization.runId, attempt_id: authorization.attemptId,
        });
        const completionReceipt =
          this.options.policy.completionMode === "single_terminal_tool" &&
          toolReceipt.tool_name === this.options.policy.terminalToolName &&
          toolReceipt.status === "succeeded" && toolReceipt.effect_committed && toolReceipt.termination_eligible
            ? await this.verifyCompletion(toolReceipt, authorization.runId) : undefined;
        return this.toolResult(invocation.invocationId, {
          toolReceipt, ...(completionReceipt === undefined ? {} : { completionReceipt }),
        });
      },
    } as AgentHarnessTool<object | undefined>;
  }

  private async batchMetadata(invocation: AgentHarnessToolInvocation): Promise<{
    toolBatchId: string; toolBatchSize: number; toolBatchIndex: number;
  }> {
    const register = await this.options.session.getRegister("op.state", invocation.operationId);
    const state = record(register?.value, "agent_tool_operation_state_missing");
    const phase = record(state.phase, "agent_tool_phase_missing");
    if (phase.kind !== "tools") throw new Error("agent_tool_phase_mismatch");
    const batch = record(phase.batch, "agent_tool_batch_missing");
    if (batch.turnId !== invocation.turnId || !Array.isArray(batch.calls)) {
      throw new Error("agent_tool_batch_identity_mismatch");
    }
    const index = batch.calls.findIndex((candidate) => {
      const call = typeof candidate === "object" && candidate !== null && !Array.isArray(candidate)
        ? candidate as JsonRecord : undefined;
      return call?.resultEntryId === invocation.invocationId;
    });
    if (index < 0) throw new Error("agent_tool_invocation_not_in_batch");
    return {
      toolBatchId: requireString(batch.assistantEntryId, "agent_tool_batch_id_invalid"),
      toolBatchSize: batch.calls.length,
      toolBatchIndex: index,
    };
  }

  private async terminalInputBudgetContext(
    invocation: AgentHarnessToolInvocation,
    assistantEntryId: string,
    toolCallId: string,
    toolName: string,
    authorization: GatewayAuthorization,
  ): Promise<JsonRecord> {
    const factValue = await this.options.session.getCustomFact(
      `${MODEL_INPUT_BUDGET_FACT_PREFIX}${authorization.runId}`,
    );
    const fact = record(factValue, "agent_terminal_budget_model_payload_missing");
    if (
      !["agent-terminal-model-payload/v1", "agent-terminal-model-payload/v2", "agent-terminal-model-payload/v3"].includes(
        String(fact.schema_version),
      ) ||
      fact.run_id !== authorization.runId ||
      fact.attempt_id !== authorization.attemptId
    ) throw new Error("agent_terminal_budget_model_payload_identity_invalid");
    const payload = record(fact.payload, "agent_terminal_budget_model_payload_invalid");
    if (
      canonicalSha256(payload) !== fact.payload_hash ||
      Buffer.byteLength(JSON.stringify(payload), "utf8") !== fact.input_bytes
    ) throw new Error("agent_terminal_budget_model_payload_hash_invalid");

    const assistantEntry = await this.options.session.getEntry(assistantEntryId);
    if (assistantEntry?.type !== "message" || assistantEntry.message.role !== "assistant") {
      throw new Error("agent_terminal_budget_assistant_entry_invalid");
    }
    const continuationPayload = fact.schema_version !== "agent-terminal-model-payload/v1"
      ? fact.continuation_payload
      : fact.payload;
    if (
      fact.schema_version !== "agent-terminal-model-payload/v1"
      && canonicalSha256(continuationPayload) !== fact.continuation_payload_hash
    ) throw new Error("agent_terminal_budget_continuation_payload_hash_invalid");
    const projected = buildTerminalInputBudgetContext({
      modelPayload: payload as JsonValue,
      continuationPayload: continuationPayload as JsonValue,
      assistantMessage: assistantEntry.message,
      invocationId: invocation.invocationId,
      toolCallId,
      toolName,
      ...(this.options.isolatedReviewExecution === undefined
        ? {}
        : { isolatedReviewExecution: this.options.isolatedReviewExecution }),
    });
    if (
      projected.current_model_payload_hash !== fact.payload_hash ||
      projected.current_model_input_bytes !== fact.input_bytes
    ) throw new Error("agent_terminal_budget_model_payload_projection_invalid");
    const modelContext = record(payload.context, "agent_terminal_budget_model_context_invalid");
    const completionPreflight = typeof modelContext.systemPrompt === "string"
      && modelContext.systemPrompt.startsWith("You are the completion preflight for one ordinary Chat turn.");
    if (fact.schema_version === "agent-terminal-model-payload/v3" && !completionPreflight) {
      if (canonicalSha256(fact.measurement_basis) !== fact.measurement_basis_hash) {
        throw new Error("agent_input_measurement_basis_invalid");
      }
      const { context_hash: _hash, ...context } = projected;
      const exact = { ...context, next_request_measurement: "node-projected-request/v1" };
      return { ...exact, context_hash: canonicalSha256(exact) };
    }
    return projected;
  }

  private async lookupReceipt(
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<ToolReceiptV1 | undefined> {
    const query = new URLSearchParams({ run_id: identity.run_id, attempt_id: identity.attempt_id });
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/tool-invocations/${encodeURIComponent(invocationId)}/receipt?${query}`,
      { headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    );
    if (response.status === 404) return undefined;
    const receipt = parseToolReceipt(await responseJson(response));
    if (receipt.invocation_id !== invocationId) throw new Error("agent_tool_receipt_identity_mismatch");
    return receipt;
  }

  private async invocationToolName(invocationId: string): Promise<string | undefined> {
    const register = await this.options.session.getRegister("fact.custom", `${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`);
    const value = register?.value;
    return typeof value === "object" && value !== null && !Array.isArray(value) && typeof value.tool_name === "string"
      ? value.tool_name : undefined;
  }

  private async hasPersistedAcceptance(invocationId: string): Promise<boolean> {
    const register = await this.options.session.getRegister(
      "fact.custom",
      `${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`,
    );
    const value = register?.value;
    return typeof value === "object" && value !== null && !Array.isArray(value) &&
      typeof value.deadline_at === "string" && typeof value.status_url === "string";
  }

  private async persistToolAcceptance(
    acceptance: ToolAcceptanceV1,
    argsHash: string,
    toolName: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<void> {
    if (!acceptance.status_url.startsWith("/internal/agent-runtime/v1/tool-invocations/")) {
      throw new Error("agent_tool_acceptance_url_invalid");
    }
    const key = `${TOOL_ACCEPTANCE_FACT_PREFIX}${acceptance.invocation_id}`;
    const current = await this.options.session.getRegister("fact.custom", key);
    const fact = {
      run_id: identity.run_id, attempt_id: identity.attempt_id,
      invocation_id: acceptance.invocation_id, tool_name: toolName, args_hash: argsHash,
      status_url: acceptance.status_url, poll_after_ms: acceptance.poll_after_ms,
      deadline_at: acceptance.deadline_at,
    };
    if (current === undefined) {
      await this.options.session.appendCustomEntry("yxdp.tool-accepted.v1", {
        schema_version: "agent-runtime.v1", custom_type: "yxdp.tool-accepted.v1", ...fact,
      });
    }
    await this.options.session.setCustomFact(key, fact);
  }

  private async pollAsync(
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
    initial: ToolAcceptanceV1 | undefined,
    signal: AbortSignal | undefined,
  ): Promise<ToolReceiptV1> {
    const stored = await this.options.session.getRegister("fact.custom", `${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`);
    const value = stored?.value;
    const persisted = typeof value === "object" && value !== null && !Array.isArray(value) ? value as JsonRecord : undefined;
    let pollAfterMs = initial?.poll_after_ms ?? Number(persisted?.poll_after_ms ?? 1000);
    const deadlineAt = initial?.deadline_at ?? (typeof persisted?.deadline_at === "string" ? persisted.deadline_at : undefined);
    if (deadlineAt === undefined) throw new Error("agent_tool_acceptance_missing_for_reconciliation");
    const statusPath = initial?.status_url ?? (
      typeof persisted?.status_url === "string" ? persisted.status_url :
        `/internal/agent-runtime/v1/tool-invocations/${encodeURIComponent(invocationId)}`
    );
    while (this.now() <= Date.parse(deadlineAt)) {
      if (signal?.aborted === true) {
        await this.requestCancel(invocationId);
        throw new DOMException("Agent tool request aborted", "AbortError");
      }
      const response = await fetch(`${this.options.baseUrl}${statusPath}`, {
        headers: { authorization: `Bearer ${this.options.serviceToken}` },
        ...(signal === undefined ? {} : { signal }),
      });
      const payload = await responseJson(response);
      if (response.status === 200 && typeof payload === "object" && payload !== null && "receipt_id" in payload) {
        const receipt = parseToolReceipt(payload);
        if (receipt.invocation_id !== invocationId) throw new Error("agent_tool_receipt_identity_mismatch");
        await this.options.session.setCustomFact(`${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`, undefined);
        return receipt;
      }
      const validation = validateContract("tool-invocation-status.schema.json", payload);
      if (!validation.valid) throw new Error(`agent_tool_status_invalid:${validation.errors.join("|")}`);
      const status = record(payload, "agent_tool_status_invalid");
      if (status.invocation_id !== invocationId) throw new Error("agent_tool_status_identity_mismatch");
      if (status.status === "suspended_manual") throw new Error("agent_tool_suspended_manual");
      pollAfterMs = Math.max(100, Math.min(30_000, pollAfterMs));
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(resolve, pollAfterMs);
        signal?.addEventListener("abort", () => {
          clearTimeout(timer);
          reject(new DOMException("Agent tool request aborted", "AbortError"));
        }, { once: true });
      });
    }
    // The execution deadline is not permission to manufacture a local tool
    // error and advance with an unsettled Python invocation. Ask the existing
    // cancellation owner to settle an expired safe read, then use its receipt.
    await this.requestCancel(invocationId);
    const settled = await this.lookupReceipt(invocationId, identity);
    if (settled !== undefined) {
      await this.options.session.setCustomFact(`${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`, undefined);
      return settled;
    }
    throw new Error("agent_tool_poll_deadline_exceeded");
  }

  private async requestCancel(invocationId: string): Promise<void> {
    await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/tool-invocations/${encodeURIComponent(invocationId)}/cancel`,
      { method: "POST", headers: { authorization: `Bearer ${this.options.serviceToken}` } },
    ).catch(() => undefined);
  }

  private async verifyCompletion(toolReceipt: ToolReceiptV1, runId: string): Promise<CompletionReceiptV1> {
    const withoutHash = {
      schema_version: "agent-runtime.v1",
      verification_id: `verify:${toolReceipt.invocation_id}`,
      run_id: runId,
      completion_kind: this.options.policy.completionKind,
      tool_receipt_refs: [toolReceipt.receipt_id],
      model_receipt_refs: [],
      business_refs: toolReceipt.business_refs,
    };
    const request = { ...withoutHash, request_hash: "0".repeat(64) };
    request.request_hash = canonicalDomainHash("completion_request_hash", request);
    const validation = validateContract("completion-request.schema.json", request);
    if (!validation.valid) throw new Error(`agent_completion_request_invalid:${validation.errors.join("|")}`);
    const response = await fetch(`${this.options.baseUrl}/internal/agent-runtime/v1/completions/verify`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${this.options.serviceToken}`,
        "content-type": "application/json",
      },
      body: JSON.stringify(request),
    });
    const receipt = parseCompletionReceipt(await responseJson(response));
    if (
      receipt.completion_kind !== this.options.policy.completionKind ||
      receipt.run_id !== runId ||
      receipt.verification_id !== request.verification_id ||
      receipt.request_hash !== request.request_hash ||
      !receipt.tool_receipt_refs.includes(toolReceipt.receipt_id)
    ) throw new Error("agent_completion_receipt_identity_mismatch");
    await this.options.session.setCustomFact(`${COMPLETION_RECEIPT_FACT_PREFIX}${toolReceipt.invocation_id}`, {
      run_id: runId,
      invocation_id: toolReceipt.invocation_id,
      completion_receipt_ref: receipt.completion_receipt_id,
      qualified: receipt.qualified,
      tool_receipt_refs: receipt.tool_receipt_refs,
      business_refs: receipt.business_refs,
    });
    return receipt;
  }

  private async persistToolReceiptFact(
    receipt: ToolReceiptV1,
    identity: { run_id: string; attempt_id: string },
  ): Promise<void> {
    await this.options.session.setCustomFact(`${TOOL_RECEIPT_FACT_PREFIX}${receipt.invocation_id}`, {
      run_id: identity.run_id,
      attempt_id: identity.attempt_id,
      invocation_id: receipt.invocation_id,
      tool_receipt_ref: receipt.receipt_id,
      status: receipt.status,
      effect_committed: receipt.effect_committed,
      termination_eligible: receipt.termination_eligible,
      business_refs: receipt.business_refs,
    });
  }
}
