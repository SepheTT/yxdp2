import {
  AgentHarness,
  DEFAULT_COMPACTION_SETTINGS,
  type AgentHarness as AgentHarnessInstance,
  type AgentHarnessTool,
  type AgentMessage,
  type DriveResult,
  type JsonValue,
  type RunResult,
  type Session,
  uuidv7,
} from "@earendil-works/pi-agent-core";
import type { Api, Model, Models } from "@earendil-works/pi-ai";

import {
  COMPLETION_RECEIPT_FACT_PREFIX,
  TOOL_RECEIPT_FACT_PREFIX,
  type EffectProbeSettlement,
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
  ) => Promise<EffectProbeSettlement | undefined>;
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

  private constructor(
    harness: AgentHarnessInstance<TContext>,
    session: Session,
    receiptReconciler: Phase2ManualDriveAdapterOptions<TContext>["receiptReconciler"],
  ) {
    this.harness = harness;
    this.session = session;
    this.receiptReconciler = receiptReconciler;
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
    return new Phase2ManualDriveAdapter(created.harness, options.session, options.receiptReconciler);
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
    await this.harness.runToCompletion();
    const result = await drive;
    const original = this.runPromises.get(operationId);
    if (original !== undefined) {
      await original.catch(() => undefined);
      this.runPromises.delete(operationId);
    }
    await this.finalizeRun(operationId);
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

  private async finalizeRun(operationId: string): Promise<void> {
    const prepared = this.preparedRuns.get(operationId);
    if (prepared === undefined) throw new Error("agent_runtime_prepared_run_missing");
    const prior = await this.harness.session.findEntries({ type: "custom", customType: RUN_TERMINAL_CUSTOM_TYPE, order: "desc" });
    if (prior.some((entry) => entry.type === "custom" && typeof entry.data === "object" && entry.data !== null && !Array.isArray(entry.data) && entry.data.run_id === prepared.run_id)) {
      await this.harness.session.setCustomFact(`${RUN_FACT_PREFIX}${prepared.run_id}`, undefined);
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
    const settlement = typeof last.leafId === "string" && this.receiptReconciler !== undefined
      ? await this.receiptReconciler(last.leafId, {
          run_id: prepared.run_id,
          attempt_id: prepared.attempt_id,
        })
      : undefined;
    const toolReceipt = settlement?.toolReceipt;
    const completionReceipt = settlement?.completionReceipt;
    const receiptQualifiedSuccess =
      last.outcome === "completed" &&
      last.runCompletion === "terminated_tools" &&
      toolReceipt?.status === "succeeded" &&
      toolReceipt.effect_committed &&
      toolReceipt.termination_eligible &&
      completionReceipt?.qualified === true &&
      completionReceipt.tool_receipt_refs.includes(toolReceipt.receipt_id);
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
        ? completionReceipt.completion_receipt_id
        : null,
      cancelled_with_committed_effect: cancelledWithCommittedEffect,
      committed_tool_receipt_refs: toolReceipt?.effect_committed ? [toolReceipt.receipt_id] : [],
      business_refs: toolReceipt?.effect_committed ? toolReceipt.business_refs : [],
      terminal_at: isoWithMicroseconds(Date.now()),
    } satisfies JsonValue;
    const validation = validateContract("run-terminal-entry.schema.json", terminal);
    if (!validation.valid) throw new Error(`agent_runtime_run_terminal_invalid:${validation.errors.join("|")}`);
    await this.harness.session.appendCustomEntry(RUN_TERMINAL_CUSTOM_TYPE, terminal);
    if (toolReceipt !== undefined) {
      await this.harness.session.setCustomFact(`${TOOL_RECEIPT_FACT_PREFIX}${toolReceipt.invocation_id}`, undefined);
      await this.harness.session.setCustomFact(`${COMPLETION_RECEIPT_FACT_PREFIX}${toolReceipt.invocation_id}`, undefined);
    }
    await this.harness.session.setCustomFact(`${RUN_FACT_PREFIX}${prepared.run_id}`, undefined);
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
