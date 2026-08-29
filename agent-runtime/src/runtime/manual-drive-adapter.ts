import {
  AgentHarness,
  DEFAULT_COMPACTION_SETTINGS,
  type AgentHarness as AgentHarnessInstance,
  type AgentHarnessTool,
  type AgentMessage,
  type DriveResult,
  type JsonValue,
  type LaneLastResult,
  type RunState,
  type RunResult,
  type Session,
  uuidv7,
} from "@earendil-works/pi-agent-core";
import type { Api, Model, Models } from "@earendil-works/pi-ai";

import {
  COMPLETION_RECEIPT_FACT_PREFIX,
  TOOL_RECEIPT_FACT_PREFIX,
  type AssistantFinalizationReceiptV1,
  type CompletionReceiptV1,
  type ToolSettlement,
  type ToolReceiptV1,
} from "../providers/yxdp-python-tool-gateway.js";

import {
  canonicalDomainHash,
  canonicalSha256,
  readRuntimeConstants,
  validateContract,
  uuidV5,
} from "../contracts.js";

const RUN_BINDING_HOOK_ID = "yxdp.run-binding.v1";
const RUN_BINDING_CUSTOM_TYPE = "yxdp.run-binding.v1";
const RUN_TERMINAL_CUSTOM_TYPE = "yxdp.run-terminal.v1";
const TOOL_ACCEPTANCE_CUSTOM_TYPE = "yxdp.tool-accepted.v1";

/** @internal */
export type TerminalToolInvocationIdentity =
  | {
      invocationId: string;
      source: "tool_result";
    }
  | {
      invocationId: string;
      source: "tool_acceptance";
      toolName: string;
      argsHash: string;
    };

type TerminalLaneLastResult = Extract<LaneLastResult, { kind: "run" }>;

function isValidIsoMicrosecondsUtc(value: string): boolean {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$/.test(value)) {
    return false;
  }
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) && new Date(timestamp).toISOString() === `${value.slice(0, 23)}Z`;
}

/** @internal */
export async function resolveTerminalToolInvocationIdentity(
  session: Session,
  options: {
    leafId: string;
    prepared: Phase2PreparedRun;
    lastResult: TerminalLaneLastResult;
  },
): Promise<TerminalToolInvocationIdentity> {
  const invalid = (): never => {
    throw new Error("agent_terminal_tool_invocation_identity_invalid");
  };
  if (
    options.lastResult.operationId !== options.prepared.operation_id ||
    options.lastResult.leafId !== options.leafId
  ) invalid();
  const entry = await session.getEntry(options.leafId);
  if (entry?.type === "message") {
    if (entry.message.role !== "toolResult") return invalid();
    const details = entry.message.details;
    if (details !== undefined && (typeof details !== "object" || details === null || Array.isArray(details))) {
      return invalid();
    }
    if (details !== undefined && "invocation_id" in details) {
      if (
        typeof details.invocation_id !== "string" ||
        details.invocation_id.length === 0 ||
        details.invocation_id !== options.leafId
      ) return invalid();
    }
    return { invocationId: options.leafId, source: "tool_result" };
  }
  if (entry?.type !== "custom" || entry.customType !== TOOL_ACCEPTANCE_CUSTOM_TYPE) return invalid();
  if (typeof entry.data !== "object" || entry.data === null || Array.isArray(entry.data)) return invalid();
  const validation = validateContract("tool-accepted-entry.schema.json", entry.data);
  if (!validation.valid) invalid();
  const data = entry.data as Record<string, unknown>;
  const invocationId = data.invocation_id;
  const toolName = data.tool_name;
  const argsHash = data.args_hash;
  const statusUrl = data.status_url;
  const deadlineAt = data.deadline_at;
  if (
    data.run_id !== options.prepared.run_id ||
    data.attempt_id !== options.prepared.attempt_id ||
    typeof invocationId !== "string" || invocationId.length === 0 ||
    typeof toolName !== "string" || toolName.length === 0 ||
    typeof argsHash !== "string" || !/^[0-9a-f]{64}$/.test(argsHash) ||
    statusUrl !== `/internal/agent-runtime/v1/tool-invocations/${invocationId}` ||
    typeof deadlineAt !== "string" || !isValidIsoMicrosecondsUtc(deadlineAt)
  ) return invalid();
  return { invocationId, source: "tool_acceptance", toolName, argsHash };
}

/** @internal */
export async function validateReconciledTerminalToolReceiptIdentity(
  session: Session,
  prepared: Phase2PreparedRun,
  identity: TerminalToolInvocationIdentity,
  receipt: ToolReceiptV1,
): Promise<void> {
  const register = await session.getRegister(
    "fact.custom",
    `${TOOL_RECEIPT_FACT_PREFIX}${identity.invocationId}`,
  );
  const fact = register?.value;
  if (
    receipt.invocation_id !== identity.invocationId ||
    typeof fact !== "object" || fact === null || Array.isArray(fact) ||
    fact.run_id !== prepared.run_id ||
    fact.attempt_id !== prepared.attempt_id ||
    fact.invocation_id !== identity.invocationId ||
    fact.tool_receipt_ref !== receipt.receipt_id ||
    fact.tool_name !== receipt.tool_name ||
    fact.args_hash !== receipt.args_hash ||
    fact.status !== receipt.status ||
    fact.effect_committed !== receipt.effect_committed ||
    fact.termination_eligible !== receipt.termination_eligible
  ) {
    throw new Error("agent_terminal_tool_receipt_identity_invalid");
  }
  if (
    identity.source === "tool_acceptance" &&
    (receipt.tool_name !== identity.toolName || receipt.args_hash !== identity.argsHash)
  ) {
    throw new Error("agent_terminal_tool_receipt_identity_invalid");
  }
}

/** @internal */
export function validateHostTerminalToolReceipt(receipt: ToolReceiptV1): void {
  const control = receipt.result.control;
  if (
    receipt.status !== "succeeded" ||
    !receipt.effect_committed ||
    !receipt.termination_eligible ||
    (control !== "terminate" && control !== "request_user_selection")
  ) {
    throw new Error("agent_finalizer_terminal_tool_receipt_invalid");
  }
}

function safeDriveFailure(error: unknown): { code: string; message: string } {
  const errors: Error[] = [];
  let candidate = error;
  for (let depth = 0; depth < 4 && candidate instanceof Error; depth += 1) {
    errors.push(candidate);
    candidate = candidate.cause;
  }
  if (errors.length === 0) {
    return {
      code: "agent_runtime_drive_failed",
      message: "Agent Runtime drive failed before terminal finalization",
    };
  }
  for (const current of [...errors].reverse()) {
    const normalized = String(current.message ?? "")
      .replace(/[\u0000-\u001f\u007f]/g, " ")
      .trim();
    if (/^[a-z][a-z0-9_.:-]{2,159}$/.test(normalized)) {
      return { code: normalized, message: normalized };
    }
  }
  const primaryError = errors[0]!;
  const safeName = String(primaryError.name || "error").toLowerCase().replace(/[^a-z0-9_.:-]/g, "_").slice(0, 80);
  return {
    code: `agent_runtime_drive_failed:${safeName || "error"}`,
    message: "Agent Runtime drive failed before terminal finalization",
  };
}
const RUN_FACT_PREFIX = "yxdp.run/";
const runtimeConstants = readRuntimeConstants();
const resumeNamespace = runtimeConstants.AGENT_RUNTIME_RESUME_NAMESPACE;
if (typeof resumeNamespace !== "string") throw new Error("agent_runtime_resume_namespace_invalid");
const RESUME_NAMESPACE = resumeNamespace;

export interface Phase2RunPrepareBody {
  run_id: string;
  session_id: string;
  initial_messages: AgentMessage[];
  initial_grant_id: string;
  prepare_request_id: string;
}

export interface Phase2PrepareOptions {
  body: Phase2RunPrepareBody;
  grantExpiresAt: string;
  attemptId?: string;
  createdAt?: string;
}

export interface Phase2PreparedRun {
  run_id: string;
  session_id: string;
  operation_id: string;
  attempt_id: string;
  prepare_request_id: string;
  prepare_request_hash: string;
  initial_grant_id: string;
  engine_state: "prepared";
  pi_entry_ids: {
    initial_message_entry_ids: string[];
    run_binding_entry_id: string;
  };
}

export interface Phase2ManualDriveAdapterOptions<TContext extends object | undefined> {
  session: Session;
  models: Models;
  model: Model<Api>;
  tools?: AgentHarnessTool<TContext>[];
  toolContext?: TContext | (() => TContext | Promise<TContext>);
  systemPrompt?: string | ((context: TContext) => string | Promise<string>);
  receiptReconciler?: (
    invocationId: string,
    identity: { run_id: string; attempt_id: string },
  ) => Promise<ToolSettlement | undefined>;
  hostFinalizer?: {
    beforeModelRequest: (identity: { run_id: string; attempt_id: string }) => Promise<void>;
    finalizeAssistant: (
      identity: { run_id: string; attempt_id: string },
      candidateText: string,
    ) => Promise<AssistantFinalizationReceiptV1>;
    persistedFinalization: (
      identity: { run_id: string; attempt_id: string },
    ) => Promise<AssistantFinalizationReceiptV1 | undefined>;
    verifyCompletion: (
      identity: { run_id: string; attempt_id: string },
      finalization: AssistantFinalizationReceiptV1,
      finalAssistantEntryId: string,
    ) => Promise<CompletionReceiptV1>;
    terminalMessage: (finalization: AssistantFinalizationReceiptV1) => AgentMessage;
  };
  runtimeObserver?: (
    runId: string,
    event: Record<string, unknown>,
  ) => void | Promise<void>;
}

export type Phase4ReconciliationDisposition =
  | { kind: "receipt_only"; invocationId: string }
  | { kind: "waiting_authorization" }
  | { kind: "suspended_manual" };

interface PendingPrepare {
  runId: string;
  resumeData: JsonValue;
}

function isoWithMicroseconds(now: number): string {
  return new Date(now).toISOString().replace(/(\.\d{3})Z$/, "$1000Z");
}

function requireIsoMicroseconds(value: string, field: string): void {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$/.test(value)) {
    throw new Error(`${field}_invalid`);
  }
}

function requireIdentity(value: string, field: string): void {
  if (value.length === 0 || value.length > 128) throw new Error(`${field}_invalid`);
}

function validatePrepareBody(body: Phase2RunPrepareBody): void {
  const keys = Object.keys(body).sort();
  const expected = ["initial_grant_id", "initial_messages", "prepare_request_id", "run_id", "session_id"];
  if (keys.length !== expected.length || keys.some((key, index) => key !== expected[index])) {
    throw new Error("agent_runtime_prepare_schema_invalid");
  }
  requireIdentity(body.run_id, "agent_runtime_run_id");
  requireIdentity(body.session_id, "agent_runtime_session_id");
  requireIdentity(body.initial_grant_id, "agent_runtime_initial_grant_id");
  requireIdentity(body.prepare_request_id, "agent_runtime_prepare_request_id");
  if (!Array.isArray(body.initial_messages) || body.initial_messages.length === 0) {
    throw new Error("agent_runtime_initial_messages_invalid");
  }
}

function operationRecord(value: unknown, operationId: string): {
  intent: { kind: "run"; promptEntryIds: string[]; resumeData?: Record<string, JsonValue> };
} {
  if (typeof value !== "object" || value === null || !("intent" in value)) {
    throw new Error("agent_runtime_operation_metadata_missing");
  }
  const intent = value.intent as Record<string, unknown>;
  if (
    typeof intent !== "object" ||
    intent === null ||
    intent.kind !== "run" ||
    !Array.isArray(intent.promptEntryIds) ||
    intent.promptEntryIds.some((entryId) => typeof entryId !== "string")
  ) {
    throw new Error(`agent_runtime_operation_metadata_invalid:${operationId}`);
  }
  return value as {
    intent: { kind: "run"; promptEntryIds: string[]; resumeData?: Record<string, JsonValue> };
  };
}

/**
 * Phase 2's product-profile carrier adapter. It intentionally exposes only the
 * single-main-lane, manual-drive subset needed to prove that yxdp run/grant
 * references coexist with Pi's op.meta/op.state program counter.
 *
 * Service authentication, prepare idempotency, Python gateways, terminal
 * finalization, and product endpoints remain Phase 3 responsibilities.
 */
export class Phase2ManualDriveAdapter<TContext extends object | undefined = object | undefined> {
  private pendingPrepare: PendingPrepare | undefined;
  private readonly runPromises = new Map<string, Promise<RunResult>>();
  private readonly preparedRuns = new Map<string, Phase2PreparedRun>();
  private readonly harness: AgentHarnessInstance<TContext>;
  private readonly session: Session;
  private readonly receiptReconciler: Phase2ManualDriveAdapterOptions<TContext>["receiptReconciler"];
  private readonly hostFinalizer: Phase2ManualDriveAdapterOptions<TContext>["hostFinalizer"];
  private readonly runtimeObserver: Phase2ManualDriveAdapterOptions<TContext>["runtimeObserver"];
  private readonly pendingCommittedEntries = new Map<string, string>();

  private constructor(
    harness: AgentHarnessInstance<TContext>,
    session: Session,
    receiptReconciler: Phase2ManualDriveAdapterOptions<TContext>["receiptReconciler"],
    hostFinalizer: Phase2ManualDriveAdapterOptions<TContext>["hostFinalizer"],
    runtimeObserver: Phase2ManualDriveAdapterOptions<TContext>["runtimeObserver"],
  ) {
    this.harness = harness;
    this.session = session;
    this.receiptReconciler = receiptReconciler;
    this.hostFinalizer = hostFinalizer;
    this.runtimeObserver = runtimeObserver;
    this.harness.hooks.on(
      "before_run",
      ({ runId }) => {
        const pending = this.pendingPrepare;
        if (pending === undefined || pending.runId !== runId) {
          throw new Error("agent_runtime_prepare_context_missing");
        }
        return { resumeData: pending.resumeData };
      },
      { id: RUN_BINDING_HOOK_ID },
    );
    if (this.hostFinalizer !== undefined) {
      const critical = { failureMode: "propagate" } as const;
      this.harness.hooks.on(
        "before_request",
        async ({ runId, step }) => {
          if (step !== "assistant") return undefined;
          await this.hostFinalizer!.beforeModelRequest(this.identityForOperation(runId));
          return undefined;
        },
        critical,
      );
      this.harness.hooks.on(
        "after_response",
        async ({ runId, message }) => {
          if (message.stopReason === "length") {
            throw new Error("agent_finalizer_terminal_output_truncated");
          }
          if (message.stopReason !== "stop") return undefined;
          if (message.content.some((item) => item.type === "toolCall")) {
            throw new Error("agent_finalizer_terminal_message_contains_tool_call");
          }
          const finalization = await this.hostFinalizer!.finalizeAssistant(
            this.identityForOperation(runId),
            message.content
              .filter((item): item is Extract<typeof item, { type: "text" }> => item.type === "text")
              .map((item) => item.text)
              .join(""),
          );
          return {
            message: {
              ...message,
              content: [
                ...message.content.filter((item) => item.type !== "text"),
                { type: "text" as const, text: finalization.final_text },
              ],
            },
          };
        },
        critical,
      );
    }
    const observe = (event: Record<string, unknown>): void | Promise<void> => {
      const operationId = typeof event.runId === "string" ? event.runId : "";
      const prepared = this.preparedRuns.get(operationId);
      if (prepared === undefined || this.runtimeObserver === undefined) return undefined;
      return this.runtimeObserver(prepared.run_id, event);
    };
    this.harness.events.on("message_start", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("message_update", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("message_end", (event) => {
      if (typeof event.entryId === "string" && typeof event.runId === "string") {
        this.pendingCommittedEntries.set(event.entryId, event.runId);
      }
      return observe(event as unknown as Record<string, unknown>);
    });
    this.harness.events.on("entry_added", (event) => {
      const operationId = this.pendingCommittedEntries.get(event.entry.id);
      if (operationId === undefined) return undefined;
      this.pendingCommittedEntries.delete(event.entry.id);
      return observe({ type: "message_committed", runId: operationId, entry: event.entry });
    });
    this.harness.events.on("tool_start", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("tool_update", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("tool_end", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("run_suspend", (event) => observe(event as unknown as Record<string, unknown>));
    this.harness.events.on("run_end", (event) => {
      for (const [entryId, operationId] of this.pendingCommittedEntries) {
        if (operationId === event.runId) this.pendingCommittedEntries.delete(entryId);
      }
      return observe(event as unknown as Record<string, unknown>);
    });
  }

  static async create<TContext extends object | undefined = object | undefined>(
    options: Phase2ManualDriveAdapterOptions<TContext>,
  ): Promise<Phase2ManualDriveAdapter<TContext>> {
    const tools = options.tools ?? [];
    const created = await AgentHarness.create<TContext>({
      session: options.session,
      models: options.models,
      model: options.model,
      tools,
      activeToolNames: tools.map((tool) => tool.name),
      drive: "manual",
      retry: { enabled: false, maxRetries: 0, baseDelayMs: 0 },
      compaction: { ...DEFAULT_COMPACTION_SETTINGS, enabled: false },
      ...(options.toolContext === undefined ? {} : { toolContext: options.toolContext }),
      ...(options.systemPrompt === undefined ? {} : { systemPrompt: options.systemPrompt }),
    });
    const lanes = await created.harness.lanes();
    if (lanes.length !== 1 || lanes[0]?.name !== "main") {
      await created.harness.close();
      throw new Error("agent_runtime_single_main_lane_required");
    }
    return new Phase2ManualDriveAdapter(
      created.harness,
      options.session,
      options.receiptReconciler,
      options.hostFinalizer,
      options.runtimeObserver,
    );
  }

  async prepare(options: Phase2PrepareOptions): Promise<Phase2PreparedRun> {
    if (this.pendingPrepare !== undefined) throw new Error("agent_runtime_prepare_already_pending");
    validatePrepareBody(options.body);
    if (options.body.session_id !== this.session.metadata.id) {
      throw new Error("agent_runtime_prepare_session_mismatch");
    }
    requireIsoMicroseconds(options.grantExpiresAt, "agent_runtime_grant_expires_at");
    const prepareRequestHash = canonicalDomainHash("prepare_request_hash", options.body);
    const attemptId = options.attemptId ?? uuidv7();
    requireIdentity(attemptId, "agent_runtime_attempt_id");
    const createdAt = options.createdAt ?? isoWithMicroseconds(Date.now());
    requireIsoMicroseconds(createdAt, "agent_runtime_created_at");
    const resumeData = {
      run_id: options.body.run_id,
      attempt_id: attemptId,
      prepare_request_id: options.body.prepare_request_id,
      prepare_request_hash: prepareRequestHash,
      initial_grant_id: options.body.initial_grant_id,
    } satisfies JsonValue;

    this.pendingPrepare = { runId: "", resumeData };
    try {
      if ((await this.harness.inspectExecution()).current !== null) {
        throw new Error("agent_runtime_prepare_lane_busy");
      }
      let resolveRunStart: ((operationId: string) => void) | undefined;
      const runStarted = new Promise<string>((resolve) => {
        resolveRunStart = resolve;
      });
      const unsubscribe = this.harness.events.on("run_start", (event) => resolveRunStart?.(event.runId));
      const runPromise = this.harness.prompt(options.body.initial_messages);
      runPromise.catch(() => undefined);
      try {
        const hookAction = await this.waitForAction();
        if (hookAction.kind !== "hook.before_run") throw new Error("agent_runtime_prepare_hook_not_parked");
        const operationId = this.actionOperationId(hookAction.details);
        this.pendingPrepare.runId = operationId;
        await this.harness.executeAction();
        const admissionFailure = runPromise.then((result) => {
          if (!result.ok) throw result.error;
          return new Promise<never>(() => {});
        });
        const startedOperationId = await Promise.race([runStarted, admissionFailure]);
        if (startedOperationId !== operationId) throw new Error("agent_runtime_prepare_operation_mismatch");
        this.runPromises.set(operationId, runPromise);
        const procedureAction = await this.waitForAction();
        if (procedureAction.kind === "hook.before_run") throw new Error("agent_runtime_prepare_hook_repeated");

        const [metadata, state] = await Promise.all([
          this.session.getRegister("op.meta", operationId),
          this.session.getRegister("op.state", operationId),
        ]);
        if (metadata === undefined || state === undefined) throw new Error("agent_runtime_prepare_state_missing");
        const operation = operationRecord(metadata.value, operationId);
        const persistedResumeData = operation.intent.resumeData?.[RUN_BINDING_HOOK_ID];
        if (persistedResumeData === undefined || canonicalSha256(persistedResumeData) !== canonicalSha256(resumeData)) {
          throw new Error("agent_runtime_prepare_resume_data_mismatch");
        }

        const bindingData = {
          schema_version: "agent-runtime.v1",
          custom_type: RUN_BINDING_CUSTOM_TYPE,
          run_id: options.body.run_id,
          session_id: options.body.session_id,
          operation_id: operationId,
          attempt_id: attemptId,
          prepare_request_id: options.body.prepare_request_id,
          prepare_request_hash: prepareRequestHash,
          initial_grant_id: options.body.initial_grant_id,
          created_at: createdAt,
        } satisfies JsonValue;
        const validation = validateContract("run-binding-entry.schema.json", bindingData);
        if (!validation.valid) throw new Error(`agent_runtime_run_binding_invalid:${validation.errors.join("|")}`);
        const runBindingEntryId = await this.harness.session.appendCustomEntry(RUN_BINDING_CUSTOM_TYPE, bindingData);
        const resumeRequestId = uuidV5(
          RESUME_NAMESPACE,
          `${options.body.run_id}:${attemptId}:${options.body.initial_grant_id}`,
        );
        await this.harness.session.setCustomFact(`${RUN_FACT_PREFIX}${options.body.run_id}`, {
          operation_id: operationId,
          attempt_id: attemptId,
          current_grant_id: options.body.initial_grant_id,
          grant_expires_at: options.grantExpiresAt,
          resume_request_id: resumeRequestId,
          authorization_state: "prepared",
        });

        const prepared: Phase2PreparedRun = {
          run_id: options.body.run_id,
          session_id: options.body.session_id,
          operation_id: operationId,
          attempt_id: attemptId,
          prepare_request_id: options.body.prepare_request_id,
          prepare_request_hash: prepareRequestHash,
          initial_grant_id: options.body.initial_grant_id,
          engine_state: "prepared",
          pi_entry_ids: {
            initial_message_entry_ids: [...operation.intent.promptEntryIds],
            run_binding_entry_id: runBindingEntryId,
          },
        };
        this.preparedRuns.set(operationId, prepared);
        return prepared;
      } finally {
        unsubscribe();
      }
    } finally {
      this.pendingPrepare = undefined;
    }
  }

  async activateGrant(operationId: string, grantId: string, grantExpiresAt: string): Promise<void> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    requireIdentity(grantId, "agent_runtime_current_grant_id");
    requireIsoMicroseconds(grantExpiresAt, "agent_runtime_grant_expires_at");
    await this.harness.session.setCustomFact(`${RUN_FACT_PREFIX}${prepared.run_id}`, {
      operation_id: prepared.operation_id,
      attempt_id: prepared.attempt_id,
      current_grant_id: grantId,
      grant_expires_at: grantExpiresAt,
      resume_request_id: uuidV5(RESUME_NAMESPACE, `${prepared.run_id}:${prepared.attempt_id}:${grantId}`),
      authorization_state: "active",
    });
  }

  async reconciliationDisposition(operationId: string): Promise<Phase4ReconciliationDisposition> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    const register = await this.session.getRegister("op.state", operationId);
    const state = register?.value;
    if (typeof state !== "object" || state === null || Array.isArray(state)) {
      return { kind: "waiting_authorization" };
    }
    if (state.kind !== "run") return { kind: "waiting_authorization" };
    const phase = state.phase;
    if (typeof phase !== "object" || phase === null || Array.isArray(phase) || phase.kind !== "tools") {
      return { kind: "waiting_authorization" };
    }
    const batch = phase.batch;
    if (typeof batch !== "object" || batch === null || Array.isArray(batch) || !Array.isArray(batch.calls)) {
      return { kind: "waiting_authorization" };
    }
    const pendingCount = batch.calls.filter((candidate) => candidate.status === "effect_pending").length;
    if (batch.calls.some((candidate) => candidate.status === "effect_pending" && candidate.replay === "never")) {
      return { kind: "suspended_manual" };
    }
    const pending = batch.calls.find((candidate) => candidate.status === "effect_pending");
    if (batch.calls.length !== 1 || pendingCount !== 1 || pending?.status !== "effect_pending" || pending.replay !== "safe") {
      return { kind: "waiting_authorization" };
    }
    const invocationId = pending.resultEntryId;
    if (typeof invocationId !== "string" || invocationId.length === 0) {
      return { kind: "waiting_authorization" };
    }
    return { kind: "receipt_only", invocationId };
  }

  async markControllerState(
    operationId: string,
    state: "waiting_authorization" | "suspended_manual",
  ): Promise<void> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    const key = `${RUN_FACT_PREFIX}${prepared.run_id}`;
    const register = await this.session.getRegister("fact.custom", key);
    const value = register?.value;
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new Error("agent_runtime_run_fact_missing");
    }
    await this.session.setCustomFact(key, { ...value, authorization_state: state });
  }

  attachPrepared(prepared: Phase2PreparedRun): void {
    const existing = this.preparedRuns.get(prepared.operation_id);
    if (existing !== undefined) {
      const identity = (value: Phase2PreparedRun) => ({
        run_id: value.run_id,
        session_id: value.session_id,
        operation_id: value.operation_id,
        attempt_id: value.attempt_id,
        prepare_request_id: value.prepare_request_id,
        prepare_request_hash: value.prepare_request_hash,
        initial_grant_id: value.initial_grant_id,
      });
      if (canonicalSha256(identity(existing)) !== canonicalSha256(identity(prepared))) {
        throw new Error("agent_runtime_prepared_run_conflict");
      }
      return;
    }
    this.preparedRuns.set(prepared.operation_id, prepared);
  }

  async drivePrepared(operationId: string, pollDeferred = false): Promise<DriveResult> {
    const drive = this.harness.drive({ operationId, waitForRetry: false, pollDeferred });
    let driveSettled = false;
    void drive.finally(() => {
      driveSettled = true;
    }).catch(() => undefined);
    for (let attempt = 0; attempt < 1_000 && !driveSettled; attempt++) {
      if (await this.harness.peekAction() !== undefined) break;
      await new Promise<void>((resolve) => setImmediate(resolve));
    }
    let result: DriveResult;
    try {
      await this.harness.runToCompletion();
      result = await drive;
    } catch (error) {
      await drive.catch(() => undefined);
      await this.settleRunPromise(operationId);
      await this.persistFailedLaneResult(operationId, false, error);
      await this.finalizeRun(operationId);
      throw error;
    }
    await this.settleRunPromise(operationId);
    try {
      await this.finalizeRun(operationId);
    } catch (error) {
      await this.persistFailedLaneResult(operationId, true, error);
      await this.finalizeFailedRun(operationId);
      throw error;
    }
    return result;
  }

  inspectExecution() {
    return this.harness.inspectExecution();
  }

  steer(message: string | AgentMessage) {
    return this.harness.steer(message);
  }

  followUp(message: string | AgentMessage) {
    return this.harness.followUp(message);
  }

  abort() {
    return this.harness.abort();
  }

  close(): Promise<void> {
    return this.harness.close();
  }

  private async settleRunPromise(operationId: string): Promise<void> {
    const original = this.runPromises.get(operationId);
    if (original === undefined) return;
    await original.catch(() => undefined);
    this.runPromises.delete(operationId);
  }

  private async persistFailedLaneResult(
    operationId: string,
    overwriteSettled = false,
    failure?: unknown,
  ): Promise<void> {
    await this.session.mutate("main", async (mutator) => {
      const [laneLeaf, laneState, priorLastResult, operationState, toolArgs, preparations] = await Promise.all([
        mutator.getRegister("lane.leaf", "main"),
        mutator.getRegister("lane.state", "main"),
        mutator.getRegister("lane.lastResult", "main"),
        mutator.getRegister("op.state", operationId),
        mutator.listRegisters("op.tool_args", `${operationId}:`),
        mutator.listRegisters("op.preparation", `${operationId}:`),
      ]);
      const settledForOperation = priorLastResult?.value.operationId === operationId;
      if (settledForOperation && priorLastResult.value.outcome === "failed") return;
      if (settledForOperation && !overwriteSettled) return;
      if (!settledForOperation && laneState?.value.currentOperationId !== operationId) {
        throw new Error("agent_runtime_failed_run_ownership_lost");
      }
      const leafId = settledForOperation ? priorLastResult.value.leafId : laneLeaf?.value;
      if (typeof leafId !== "string" || leafId.length === 0) {
        throw new Error("agent_runtime_failed_run_leaf_missing");
      }
      const state = operationState?.value;
      if (!settledForOperation && (state === undefined || state.kind !== "run")) {
        throw new Error("agent_runtime_failed_run_state_missing");
      }
      const runState = state?.kind === "run" ? state as RunState : undefined;
      const pendingIds = runState === undefined ? [] : [
        ...runState.inbox.steer,
        ...runState.inbox.followUp,
        ...runState.inbox.writes,
        ...(runState.control.status === "cancel_requested"
          ? [...runState.control.drainedSteer, ...runState.control.drainedFollowUp]
          : []),
      ];
      const safeFailure = safeDriveFailure(failure);
      const lastResult: LaneLastResult = {
        operationId,
        kind: "run",
        outcome: "failed",
        leafId,
        error: safeFailure,
      };
      await mutator.commit({
        writes: [
          { kind: "register", op: "delete", namespace: "op.meta", key: operationId },
          { kind: "register", op: "delete", namespace: "op.state", key: operationId },
          ...toolArgs.map((register) => ({
            kind: "register" as const,
            op: "delete" as const,
            namespace: "op.tool_args" as const,
            key: register.key,
          })),
          ...preparations.map((register) => ({
            kind: "register" as const,
            op: "delete" as const,
            namespace: "op.preparation" as const,
            key: register.key,
          })),
          ...pendingIds.map((entryId) => ({
            kind: "register" as const,
            op: "delete" as const,
            namespace: "pending.entry" as const,
            key: entryId,
          })),
          { kind: "register", op: "set", namespace: "lane.lastResult", key: "main", value: lastResult },
          {
            kind: "register",
            op: "set",
            namespace: "lane.state",
            key: "main",
            value: { ...laneState!.value, currentOperationId: null },
          },
        ],
      });
    });
  }

  private async finalizeFailedRun(operationId: string): Promise<void> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    const prior = await this.session.findEntries({ type: "custom", customType: RUN_TERMINAL_CUSTOM_TYPE, order: "desc" });
    if (prior.some((entry) => entry.type === "custom" && typeof entry.data === "object" && entry.data !== null && !Array.isArray(entry.data) && entry.data.run_id === prepared.run_id)) {
      await this.session.setCustomFact(`${RUN_FACT_PREFIX}${prepared.run_id}`, undefined);
      return;
    }
    const last = (await this.session.getRegister("lane.lastResult", "main"))?.value;
    if (last === undefined || last.kind !== "run" || last.operationId !== operationId || last.outcome !== "failed") {
      throw new Error("agent_runtime_failed_terminal_last_result_missing");
    }
    const terminal = {
      schema_version: "agent-runtime.v1",
      custom_type: RUN_TERMINAL_CUSTOM_TYPE,
      run_id: prepared.run_id,
      operation_id: prepared.operation_id,
      attempt_id: prepared.attempt_id,
      terminal_outcome: "failed",
      lane_last_result: {
        operationId: last.operationId,
        kind: "run",
        leafId: last.leafId,
        outcome: "failed",
        error: {
          code: String(last.error.code).slice(0, 160),
          message: String(last.error.message).slice(0, 2_048),
        },
      },
      qualifying_completion_receipt_ref: null,
      cancelled_with_committed_effect: false,
      committed_tool_receipt_refs: [],
      business_refs: [],
      terminal_at: isoWithMicroseconds(Date.now()),
    } satisfies JsonValue;
    const validation = validateContract("run-terminal-entry.schema.json", terminal);
    if (!validation.valid) throw new Error(`agent_runtime_run_terminal_invalid:${validation.errors.join("|")}`);
    await this.appendTerminalAtomic(terminal, [`${RUN_FACT_PREFIX}${prepared.run_id}`]);
  }

  private async finalizeRun(operationId: string): Promise<void> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    const prior = await this.session.findEntries({ type: "custom", customType: RUN_TERMINAL_CUSTOM_TYPE, order: "desc" });
    if (prior.some((entry) => entry.type === "custom" && typeof entry.data === "object" && entry.data !== null && !Array.isArray(entry.data) && entry.data.run_id === prepared.run_id)) {
      await this.session.setCustomFact(`${RUN_FACT_PREFIX}${prepared.run_id}`, undefined);
      return;
    }
    const register = await this.session.getRegister("lane.lastResult", "main");
    const last = register?.value;
    if (last === undefined || last.kind !== "run" || last.operationId !== operationId) {
      throw new Error("agent_runtime_terminal_last_result_missing");
    }
    const laneLastResult: Record<string, JsonValue> = {
      operationId: last.operationId,
      kind: "run",
      leafId: last.leafId,
      outcome: last.outcome,
    };
    if (last.finalAssistantEntryId !== undefined) laneLastResult.finalAssistantEntryId = last.finalAssistantEntryId;
    if (last.outcome === "completed") laneLastResult.runCompletion = last.runCompletion;
    if (last.outcome === "failed") {
      laneLastResult.error = {
        code: String(last.error.code).slice(0, 160),
        message: String(last.error.message).slice(0, 2_048),
      };
    }
    let terminalIdentity: TerminalToolInvocationIdentity | undefined;
    if (
      (
        last.outcome === "aborted" ||
        (last.outcome === "completed" && last.runCompletion === "terminated_tools")
      )
    ) {
      if (typeof last.leafId !== "string") {
        if (last.outcome === "aborted") {
          terminalIdentity = undefined;
        } else {
          throw new Error("agent_terminal_tool_invocation_identity_invalid");
        }
      } else if (last.outcome === "completed") {
        terminalIdentity = await resolveTerminalToolInvocationIdentity(this.session, {
          leafId: last.leafId,
          prepared,
          lastResult: last,
        });
      } else {
        const terminalLeaf = await this.session.getEntry(last.leafId);
        const canResolveAbortedIdentity =
          (terminalLeaf?.type === "message" && terminalLeaf.message.role === "toolResult") ||
          (terminalLeaf?.type === "custom" && terminalLeaf.customType === TOOL_ACCEPTANCE_CUSTOM_TYPE);
        if (canResolveAbortedIdentity) {
          terminalIdentity = await resolveTerminalToolInvocationIdentity(this.session, {
            leafId: last.leafId,
            prepared,
            lastResult: last,
          });
        }
      }
    }
    const settlement = terminalIdentity !== undefined && this.receiptReconciler !== undefined
      ? await this.receiptReconciler(terminalIdentity.invocationId, {
          run_id: prepared.run_id,
          attempt_id: prepared.attempt_id,
        })
      : undefined;
    const toolReceipt = settlement?.toolReceipt;
    if (terminalIdentity !== undefined && toolReceipt !== undefined) {
      await validateReconciledTerminalToolReceiptIdentity(
        this.session,
        prepared,
        terminalIdentity,
        toolReceipt,
      );
    }
    if (last.outcome === "completed" && last.runCompletion === "terminated_tools") {
      if (terminalIdentity === undefined || toolReceipt === undefined) {
        throw new Error("agent_terminal_tool_invocation_identity_invalid");
      }
      if (this.hostFinalizer !== undefined) validateHostTerminalToolReceipt(toolReceipt);
    }
    let completionReceipt = settlement?.completionReceipt;
    let finalAssistantEntryId = last.finalAssistantEntryId;
    let hostFinalization: AssistantFinalizationReceiptV1 | undefined;
    if (this.hostFinalizer !== undefined && last.outcome === "completed") {
      const identity = { run_id: prepared.run_id, attempt_id: prepared.attempt_id };
      hostFinalization = await this.hostFinalizer.persistedFinalization(identity);
      if (last.runCompletion === "terminated_tools") {
        if (toolReceipt === undefined) throw new Error("agent_finalizer_terminal_tool_receipt_invalid");
        if (hostFinalization === undefined) {
          const terminalReason = String(toolReceipt.result.terminal_reason ?? "");
          const candidate = terminalReason === "default_agent_kb_v2"
            ? ""
            : String(toolReceipt.result.output ?? "").trim();
          hostFinalization = await this.hostFinalizer.finalizeAssistant(identity, candidate);
        }
        if (
          hostFinalization.finalization_kind === "default_agent_kb_v2" &&
          toolReceipt.result.terminal_reason !== "default_agent_kb_v2"
        ) {
          throw new Error("agent_finalizer_terminal_reason_invalid");
        }
        finalAssistantEntryId = await this.ensureHostFinalAssistant(hostFinalization);
        laneLastResult.finalAssistantEntryId = finalAssistantEntryId;
      } else if (last.runCompletion === "assistant") {
        if (hostFinalization === undefined || finalAssistantEntryId === undefined) {
          throw new Error("agent_finalizer_precommit_receipt_missing");
        }
      }
      if (hostFinalization === undefined || finalAssistantEntryId === undefined) {
        throw new Error("agent_finalizer_completion_input_missing");
      }
      completionReceipt = await this.hostFinalizer.verifyCompletion(
        identity,
        hostFinalization,
        finalAssistantEntryId,
      );
    }
    const receiptQualifiedSuccess = this.hostFinalizer === undefined
      ? (
          last.outcome === "completed" &&
          last.runCompletion === "terminated_tools" &&
          toolReceipt?.status === "succeeded" &&
          toolReceipt.effect_committed &&
          toolReceipt.termination_eligible &&
          completionReceipt?.qualified === true &&
          completionReceipt.tool_receipt_refs.includes(toolReceipt.receipt_id)
        )
      : last.outcome === "completed" && completionReceipt?.qualified === true;
    const cancelledWithCommittedEffect =
      last.outcome === "aborted" && toolReceipt?.effect_committed === true;
    const terminalOutcome = last.outcome === "aborted"
      ? "cancelled"
      : receiptQualifiedSuccess
        ? "succeeded"
        : "failed";
    const terminal = {
      schema_version: "agent-runtime.v1",
      custom_type: RUN_TERMINAL_CUSTOM_TYPE,
      run_id: prepared.run_id,
      operation_id: prepared.operation_id,
      attempt_id: prepared.attempt_id,
      terminal_outcome: terminalOutcome,
      lane_last_result: laneLastResult,
      qualifying_completion_receipt_ref: receiptQualifiedSuccess
        ? completionReceipt?.completion_receipt_id ?? null
        : null,
      cancelled_with_committed_effect: cancelledWithCommittedEffect,
      committed_tool_receipt_refs: hostFinalization?.tool_receipt_refs ?? (
        toolReceipt?.effect_committed ? [toolReceipt.receipt_id] : []
      ),
      business_refs: completionReceipt?.business_refs ?? (
        toolReceipt?.effect_committed ? toolReceipt.business_refs : []
      ),
      terminal_at: isoWithMicroseconds(Date.now()),
    } satisfies JsonValue;
    const validation = validateContract("run-terminal-entry.schema.json", terminal);
    if (!validation.valid) throw new Error(`agent_runtime_run_terminal_invalid:${validation.errors.join("|")}`);
    await this.appendTerminalAtomic(terminal, [
      `${RUN_FACT_PREFIX}${prepared.run_id}`,
      ...(toolReceipt === undefined ? [] : [
        `${TOOL_RECEIPT_FACT_PREFIX}${toolReceipt.invocation_id}`,
        `${COMPLETION_RECEIPT_FACT_PREFIX}${toolReceipt.invocation_id}`,
      ]),
    ]);
  }

  private async appendTerminalAtomic(terminal: JsonValue, factKeys: string[]): Promise<void> {
    await this.session.mutate("main", async (mutator) => {
      const leaf = await mutator.getRegister("lane.leaf", "main");
      if (leaf === undefined) throw new Error("agent_runtime_terminal_lane_missing");
      const terminalEntryId = this.session.idGenerator.next();
      await mutator.commit({
        writes: [
          {
            kind: "entry",
            entry: {
              id: terminalEntryId,
              parentId: leaf.value,
              type: "custom",
              customType: RUN_TERMINAL_CUSTOM_TYPE,
              data: terminal,
            },
          },
          { kind: "register", op: "set", namespace: "lane.leaf", key: "main", value: terminalEntryId },
          ...factKeys.map((key) => ({
            kind: "register" as const,
            op: "delete" as const,
            namespace: "fact.custom" as const,
            key,
          })),
        ],
      });
    });
  }

  private identityForOperation(operationId: string): { run_id: string; attempt_id: string } {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    return { run_id: prepared.run_id, attempt_id: prepared.attempt_id };
  }

  private async ensureHostFinalAssistant(finalization: AssistantFinalizationReceiptV1): Promise<string> {
    if (this.hostFinalizer === undefined) throw new Error("agent_default_host_finalizer_missing");
    const entries = await this.session.findEntries({ type: "message", order: "desc" });
    const existing = entries.find((entry) =>
      entry.type === "message" && entry.message.role === "assistant" &&
      entry.message.responseId === finalization.receipt_id,
    );
    if (existing !== undefined) return existing.id;
    return this.session.appendMessage(this.hostFinalizer.terminalMessage(finalization));
  }

  private async waitForAction() {
    for (let attempt = 0; attempt < 1_000; attempt++) {
      const action = await this.harness.peekAction();
      if (action !== undefined) return action;
      await new Promise<void>((resolve) => setImmediate(resolve));
    }
    throw new Error("agent_runtime_prepare_action_timeout");
  }

  private actionOperationId(details: JsonValue | undefined): string {
    if (typeof details !== "object" || details === null || Array.isArray(details)) {
      throw new Error("agent_runtime_prepare_action_details_invalid");
    }
    const operationId = details.operationId;
    if (typeof operationId !== "string") throw new Error("agent_runtime_prepare_action_operation_id_missing");
    return operationId;
  }
}
