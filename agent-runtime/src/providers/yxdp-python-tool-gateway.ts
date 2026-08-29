import { createHash } from "node:crypto";

import type { AgentHarnessTool, AgentHarnessToolInvocation, JsonValue, Session } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";

import { canonicalDomainHash, canonicalSha256, validateContract } from "../contracts.js";
import type { RuntimeProfilePolicy } from "../runtime/runtime-profile.js";
import type { ExecutionToolSpec } from "../runtime/agent-runtime.js";
import type { GatewayAuthorization } from "./yxdp-python-gateway.js";

export const TOOL_RECEIPT_FACT_PREFIX = "yxdp.tool-receipt/";
export const COMPLETION_RECEIPT_FACT_PREFIX = "yxdp.completion/";
export const TOOL_ACCEPTANCE_FACT_PREFIX = "yxdp.tool-acceptance/";
export const ASSISTANT_FINALIZATION_FACT_PREFIX = "yxdp.finalization/";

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
  finalization_kind: "generic_citation_audit" | "default_agent_kb_v2";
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

interface ToolGatewayOptions {
  baseUrl: string;
  serviceToken: string;
  authorization: () => GatewayAuthorization | undefined;
  session: Session;
  policy: RuntimeProfilePolicy;
  toolSpecs?: readonly ExecutionToolSpec[];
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
  if (item.finalization_kind !== "generic_citation_audit" && item.finalization_kind !== "default_agent_kb_v2") {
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

  async prepareDefaultAgentModelRound(identity: { run_id: string; attempt_id: string }): Promise<void> {
    this.requireDefaultAgentProfile();
    const hostResponse = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/start`,
      {
        method: "POST",
        headers: this.serviceHeaders(),
        body: JSON.stringify({ attempt_id: identity.attempt_id }),
      },
    );
    await responseJson(hostResponse);
    const context = await this.finalizationContext(identity);
    if (context.host_state !== "active") throw new Error("agent_host_round_state_invalid");
    const modelCount = context.model_receipt_refs.length;
    if (context.current_round < modelCount || context.current_round > modelCount + 1) {
      throw new Error("agent_host_round_model_receipt_drift");
    }
    const round = modelCount + 1;
    const roundRequest = { run_id: identity.run_id, attempt_id: identity.attempt_id, round };
    const response = await fetch(
      `${this.options.baseUrl}/internal/agent-runtime/v1/runs/${encodeURIComponent(identity.run_id)}/host/rounds/${round}/start`,
      {
        method: "POST",
        headers: this.serviceHeaders(),
        body: JSON.stringify({
          attempt_id: identity.attempt_id,
          request_hash: canonicalSha256(roundRequest),
        }),
      },
    );
    const value = record(await responseJson(response), "agent_host_round_response_invalid");
    if (value.run_id !== identity.run_id || value.attempt_id !== identity.attempt_id || value.round !== round) {
      throw new Error("agent_host_round_response_identity_mismatch");
    }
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
      execute: async (_toolCallId, rawArgs, signal, _onUpdate, _context, invocation) => {
        const args = rawArgs as JsonRecord;
        const authorization = this.options.authorization();
        if (authorization === undefined) throw new Error("agent_tool_authorization_missing");
        const metadata = await this.batchMetadata(invocation);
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
        const timeoutMs = spec?.timeout_ms ?? 30_000;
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
          else if (spec?.execution_mode === "async_job") {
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
    return parseToolReceipt(await responseJson(response));
  }

  private async invocationToolName(invocationId: string): Promise<string | undefined> {
    const register = await this.options.session.getRegister("fact.custom", `${TOOL_ACCEPTANCE_FACT_PREFIX}${invocationId}`);
    const value = register?.value;
    return typeof value === "object" && value !== null && !Array.isArray(value) && typeof value.tool_name === "string"
      ? value.tool_name : undefined;
  }

  private async persistToolAcceptance(
    acceptance: ToolAcceptanceV1,
    argsHash: string,
    toolName: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<void> {
    if (acceptance.status_url !== `/internal/agent-runtime/v1/tool-invocations/${acceptance.invocation_id}`) {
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
      const entry = {
        schema_version: "agent-runtime.v1", custom_type: "yxdp.tool-accepted.v1", ...fact,
      };
      const validation = validateContract("tool-accepted-entry.schema.json", entry);
      if (!validation.valid) throw new Error(`agent_tool_accepted_entry_invalid:${validation.errors.join("|")}`);
      await this.options.session.appendCustomEntry("yxdp.tool-accepted.v1", entry);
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
      tool_name: receipt.tool_name,
      args_hash: receipt.args_hash,
      status: receipt.status,
      effect_committed: receipt.effect_committed,
      termination_eligible: receipt.termination_eligible,
      business_refs: receipt.business_refs,
    });
  }
}
