import type { AgentHarnessTool, AgentHarnessToolInvocation, JsonValue, Session } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";

import { canonicalDomainHash, validateContract } from "../contracts.js";
import type { RuntimeProfilePolicy } from "../runtime/runtime-profile.js";
import type { GatewayAuthorization } from "./yxdp-python-gateway.js";

export const TOOL_RECEIPT_FACT_PREFIX = "yxdp.tool-receipt/";
export const COMPLETION_RECEIPT_FACT_PREFIX = "yxdp.completion/";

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
  completion_kind: "effect_probe_v1" | "authoring_revision_v1";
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

interface ToolGatewayOptions {
  baseUrl: string;
  serviceToken: string;
  authorization: () => GatewayAuthorization | undefined;
  session: Session;
  policy: RuntimeProfilePolicy;
  now?: () => number;
}

function record(value: unknown, code: string): JsonRecord {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error(code);
  return value as JsonRecord;
}

function requireString(value: unknown, code: string): string {
  if (typeof value !== "string" || value.length === 0) throw new Error(code);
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
  if (item.completion_kind !== "effect_probe_v1" && item.completion_kind !== "authoring_revision_v1") {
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

  constructor(private readonly options: ToolGatewayOptions) {
    if (options.baseUrl.length === 0 || options.serviceToken.length < 32) {
      throw new Error("agent_python_tool_gateway_config_invalid");
    }
    this.now = options.now ?? Date.now;
    this.tools = options.policy.toolNames.map((name) => this.tool(name));
  }

  installTestBoundaryHook(hook: ((boundary: "receipt_parsed_before_persist") => Promise<void>) | undefined): void {
    this.testBoundaryHook = hook;
  }

  async reconcileInvocation(
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
  ): Promise<ToolSettlement | undefined> {
    const toolReceipt = await this.lookupReceipt(invocationId, identity);
    if (toolReceipt === undefined) return undefined;
    await this.persistToolReceiptFact(toolReceipt, identity);
    if (
      toolReceipt.status !== "succeeded" || !toolReceipt.effect_committed ||
      !toolReceipt.termination_eligible || toolReceipt.tool_name !== this.options.policy.terminalToolName
    ) return { toolReceipt };
    return { toolReceipt, completionReceipt: await this.verifyCompletion(toolReceipt, identity.run_id) };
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
      toolReceipt.tool_name === this.options.policy.terminalToolName &&
      toolReceipt.status === "succeeded" && toolReceipt.effect_committed &&
      toolReceipt.termination_eligible && completionReceipt?.qualified === true;
    return {
      content: [{
        type: "text",
        text: qualified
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
      },
      terminate: qualified,
    };
  }

  private tool(name: string): AgentHarnessTool<object | undefined> {
    if (!(name in PARAMETERS)) throw new Error("agent_runtime_profile_tool_invalid");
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
    const definition = descriptions[name]!;
    return {
      name,
      label: definition.label,
      description: definition.description,
      parameters: PARAMETERS[name as keyof typeof PARAMETERS],
      executionMode: "sequential",
      replay: "safe",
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
          deadline_at: isoWithMicroseconds(this.now() + 30_000),
          cancellation_id: `cancel:${invocation.invocationId}`,
          replay_policy: "safe",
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
          toolReceipt = parseToolReceipt(await responseJson(response));
        } catch (error) {
          const reconciled = await this.lookupReceipt(invocation.invocationId, {
            run_id: authorization.runId, attempt_id: authorization.attemptId,
          });
          if (reconciled === undefined) throw error;
          toolReceipt = reconciled;
        }
        if (toolReceipt.invocation_id !== invocation.invocationId || toolReceipt.args_hash !== request.args_hash) {
          throw new Error("agent_tool_receipt_identity_mismatch");
        }
        await this.testBoundaryHook?.("receipt_parsed_before_persist");
        await this.persistToolReceiptFact(toolReceipt, {
          run_id: authorization.runId, attempt_id: authorization.attemptId,
        });
        const completionReceipt =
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
