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


import { withToolArgumentRecovery } from "./tool-argument-recovery.js";
import { JSON_REVIEW_FORMAT_ERROR } from "./json-review.js";

const RUN_BINDING_HOOK_ID = "yxdp.run-binding.v1";
const RUN_BINDING_CUSTOM_TYPE = "yxdp.run-binding.v1";
const RUN_TERMINAL_CUSTOM_TYPE = "yxdp.run-terminal.v1";
export const HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE = "yxdp.host-no-tool-recovery.v1";

/** A failed safe read may terminate control flow, never qualify tool success. */
export function isHostToolDeadlineCloseout(
  receipt: ToolReceiptV1,
  identity: { run_id: string; attempt_id: string },
): boolean {
  const result = receipt.result;
  const rawFailure = result.execution_failure;
  if (typeof rawFailure !== "object" || rawFailure === null || Array.isArray(rawFailure)) return false;
  const failure = rawFailure as Record<string, unknown>;
  return receipt.tool_name === "document_source_quote" && receipt.status === "failed"
    && !receipt.effect_committed && !receipt.termination_eligible && receipt.replay_policy === "safe"
    && ["agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"].includes(receipt.error_code ?? "")
    && failure.invocation_id === receipt.invocation_id && failure.run_id === identity.run_id
    && failure.attempt_id === identity.attempt_id && failure.error_code === receipt.error_code
    && result.error === receipt.error_code && result.discarded_after_execution === true
    && result.local_completion === true && result.qfo_closed_for_parent_turn === true
    && result.terminal === true && result.control === "terminate" && result.output === ""
    && result.terminal_reason === "default_agent_composable_evidence_result_v1"
    && result.units === undefined && result.evidence_refs === undefined
    && receipt.evidence_refs.length === 0 && receipt.artifact_refs.length === 0;
}

export async function persistedHostNoToolRecoveryMessage(
  session: Session,
  runId: string,
  recoveryTag?: string,
  inMemoryMessages: AgentMessage[] = [],
): Promise<Extract<AgentMessage, { role: "user" }> | undefined> {
  const markers = await session.findEntries({
    type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, order: "asc",
  });
  const messages = await session.findEntries({ type: "message", order: "asc" });
  for (const marker of markers) {
    if (marker.type !== "custom" || typeof marker.data !== "object" || marker.data === null || Array.isArray(marker.data)) continue;
    const data = marker.data as Record<string, unknown>;
    if (
      data.schema_version !== HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE
      || typeof data.content_hash !== "string"
      || (recoveryTag !== undefined && data.content_hash !== canonicalSha256(recoveryTag))
    ) continue;
    if (data.run_id !== runId && data.operation_id !== runId) continue;
    const persistedMessage = messages.find((entry) => (
      entry.seq > marker.seq
      && entry.type === "message"
      && entry.message.role === "user"
      && typeof entry.message.content === "string"
      && canonicalSha256(entry.message.content) === data.content_hash
    ));
    if (persistedMessage?.type === "message" && persistedMessage.message.role === "user") {
      return persistedMessage.message;
    }
    const pendingMessage = inMemoryMessages.find((message) => (
      message.role === "user"
      && typeof message.content === "string"
      && canonicalSha256(message.content) === data.content_hash
      && message.timestamp >= marker.timestamp
    ));
    if (pendingMessage?.role === "user") return pendingMessage;
  }
  return undefined;
}

async function appendDetachedHostRecoveryMarker(
  session: Session,
  runId: string,
  operationId: string,
  recoveryTag: string,
): Promise<void> {
  await session.mutate("main", async (mutator) => {
    const leaf = await mutator.getRegister("lane.leaf", "main");
    if (leaf === undefined) throw new Error("agent_runtime_recovery_marker_lane_missing");
    await mutator.commit({
      writes: [{
        kind: "entry",
        entry: {
          id: session.idGenerator.next(),
          parentId: leaf.value,
          type: "custom",
          customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE,
          data: {
            schema_version: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE,
            run_id: runId,
            operation_id: operationId,
            content_hash: canonicalSha256(recoveryTag),
          },
        },
      }],
    });
  });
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
    beforeModelRequest?: (identity: { run_id: string; attempt_id: string }) => Promise<void>;
    beforeModelPayload?: (
      identity: { run_id: string; attempt_id: string },
      payload: unknown,
    ) => Promise<void>;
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
    resolveControlledBatchRejection?: (
      identity: { run_id: string; attempt_id: string },
    ) => Promise<string | undefined>;
    resolveReviewTruncation?: (
      identity: { run_id: string; attempt_id: string },
    ) => Promise<string | undefined>;
    resolveReviewFormat?: (
      identity: { run_id: string; attempt_id: string },
    ) => Promise<string | undefined>;
  };
  runtimeObserver?: (
    runId: string,
    event: Record<string, unknown>,
  ) => void | Promise<void>;
  noToolTerminalRecovery?: {
    followUp?: string;
    resolveFollowUp?: (
      identity: { run_id: string; attempt_id: string },
      candidateText: string,
    ) => Promise<string | undefined>;
    repeatable?: boolean;
    maxRecoveries?: number;
  };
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
  private readonly noToolRecoveryPending = new Map<string, string>();
  private readonly noToolRecoveryUsed = new Set<string>();
  private readonly noToolRecoveryCounts = new Map<string, number>();

  private constructor(
    harness: AgentHarnessInstance<TContext>,
    session: Session,
    receiptReconciler: Phase2ManualDriveAdapterOptions<TContext>["receiptReconciler"],
    hostFinalizer: Phase2ManualDriveAdapterOptions<TContext>["hostFinalizer"],
    runtimeObserver: Phase2ManualDriveAdapterOptions<TContext>["runtimeObserver"],
    noToolTerminalRecovery: Phase2ManualDriveAdapterOptions<TContext>["noToolTerminalRecovery"],
  ) {
    this.harness = harness;
    this.session = session;
    this.receiptReconciler = receiptReconciler;
    this.hostFinalizer = hostFinalizer;
    this.runtimeObserver = runtimeObserver;
    const staticFollowUp = noToolTerminalRecovery?.followUp;
    const resolveFollowUp = noToolTerminalRecovery?.resolveFollowUp;
    const repeatableRecovery = noToolTerminalRecovery?.repeatable === true;
    const maxRecoveries = noToolTerminalRecovery?.maxRecoveries ?? 1;
    const recoveryCountForRun = async (runId: string): Promise<number> => {
      const entries = await this.session.findEntries({
        type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, order: "asc",
      });
      return entries.filter((entry) => (
        entry.type === "custom"
        && typeof entry.data === "object"
        && entry.data !== null
        && !Array.isArray(entry.data)
        && entry.data.schema_version === HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE
        && (entry.data.run_id === runId || entry.data.operation_id === runId)
      )).length;
    };
    if (noToolTerminalRecovery !== undefined) {
      if (
        (staticFollowUp === undefined) === (resolveFollowUp === undefined)
        || !Number.isSafeInteger(maxRecoveries)
        || maxRecoveries < 1
        || maxRecoveries > 8
      ) {
        throw new Error("agent_runtime_no_tool_recovery_config_invalid");
      }
      const markerForRun = async (runId: string, recoveryTag: string): Promise<boolean> => {
        const entries = await this.session.findEntries({
          type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, order: "asc",
        });
        return entries.some((entry) => (
          entry.type === "custom"
          && typeof entry.data === "object"
          && entry.data !== null
          && !Array.isArray(entry.data)
          && entry.data.schema_version === HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE
          && (entry.data.run_id === runId || entry.data.operation_id === runId)
          && entry.data.content_hash === canonicalSha256(recoveryTag)
        ));
      };
      this.harness.hooks.on(
        "transform_context",
        async ({ runId, messages }) => {
          const persistedCount = await recoveryCountForRun(runId);
          this.noToolRecoveryCounts.set(runId, persistedCount);
          if (!repeatableRecovery && await persistedHostNoToolRecoveryMessage(this.session, runId, undefined, messages)) {
            this.noToolRecoveryUsed.add(runId);
          }
          return undefined;
        },
        { id: "yxdp.controlled-no-tool-context.v1" },
      );
      this.harness.hooks.on(
        "before_run_end",
        async ({ runId, messages }) => {
          const recoveryTag = this.noToolRecoveryPending.get(runId);
          if (recoveryTag === undefined) return undefined;
          this.noToolRecoveryPending.delete(runId);
          if (await persistedHostNoToolRecoveryMessage(this.session, runId, recoveryTag, messages)) return undefined;
          if (!await markerForRun(runId, recoveryTag)) {
            await appendDetachedHostRecoveryMarker(
              this.session,
              this.identityForOperation(runId).run_id,
              runId,
              recoveryTag,
            );
          }
          // Returning followUp transfers this run into the single Host-owned
          // recovery round.  Mark it here as well as in transform_context:
          // the harness may deliver that follow-up without invoking the
          // transform hook again, while the durable marker remains the source
          // used by the controlled model boundary and restart recovery.
          this.noToolRecoveryUsed.add(runId);
          this.noToolRecoveryCounts.set(
            runId,
            Math.max(this.noToolRecoveryCounts.get(runId) ?? 0, await recoveryCountForRun(runId)),
          );
          return { followUp: recoveryTag };
        },
        { id: "yxdp.controlled-no-tool-run-end.v1", failureMode: "propagate" },
      );
    }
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
      const beforeModelPayload = this.hostFinalizer.beforeModelPayload;
      const beforeModelRequest = this.hostFinalizer.beforeModelRequest;
      if (beforeModelPayload !== undefined && beforeModelRequest !== undefined) {
        throw new Error("agent_host_model_budget_hook_invalid");
      }
      if (beforeModelPayload !== undefined) {
        this.harness.hooks.on(
          "before_payload",
          async ({ runId, payload }) => {
            await beforeModelPayload(this.identityForOperation(runId), payload);
            return undefined;
          },
          critical,
        );
      } else if (beforeModelRequest !== undefined) {
        this.harness.hooks.on(
          "before_request",
          async ({ runId, step }) => {
            if (step !== "assistant") return undefined;
            await beforeModelRequest(this.identityForOperation(runId));
            return undefined;
          },
          critical,
        );
      }
      this.harness.hooks.on(
        "after_response",
        async ({ runId, message }) => {
          const formatFailure = message.stopReason === "error" && message.errorMessage === JSON_REVIEW_FORMAT_ERROR;
          if (message.stopReason === "length" || formatFailure) {
            const resolveRecovery = formatFailure ? this.hostFinalizer?.resolveReviewFormat : this.hostFinalizer?.resolveReviewTruncation;
            const recoveryTag = await resolveRecovery?.(this.identityForOperation(runId));
            if (recoveryTag !== undefined && noToolTerminalRecovery !== undefined) {
              // Only the durable Host continuation is adopted; discard the failed response.
              const markers = await this.session.findEntries({
                type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, order: "asc",
              });
              if (markers.some((entry) => entry.type === "custom"
                && typeof entry.data === "object" && entry.data !== null && !Array.isArray(entry.data)
                && (entry.data.run_id === this.identityForOperation(runId).run_id || entry.data.operation_id === runId)
                && entry.data.content_hash === canonicalSha256(recoveryTag))) {
                throw new Error(formatFailure ? JSON_REVIEW_FORMAT_ERROR : "agent_review_output_truncated");
              }
              this.noToolRecoveryPending.set(runId, recoveryTag);
              const { errorMessage: _errorMessage, ...receipt } = message;
              return { message: { ...receipt, content: [], stopReason: "stop" as const } };
            }
            throw new Error(formatFailure ? JSON_REVIEW_FORMAT_ERROR : "agent_finalizer_terminal_output_truncated");
          }
          // Preserve gateway/Host machine codes through the failed terminal.
          // Free-text errors stay with Pi's generic assistant_error classification.
          if (message.stopReason === "error" && /^agent_[a-z0-9_.:-]{2,153}$/.test(message.errorMessage ?? "")) {
            throw new Error(message.errorMessage);
          }
          const toolCalls = message.content.filter(
            (item): item is Extract<typeof item, { type: "toolCall" }> => item.type === "toolCall",
          );
          if (
            toolCalls.length > 1
            && toolCalls.some((item) => item.name === "document_source_quote")
            && this.hostFinalizer?.resolveControlledBatchRejection !== undefined
          ) {
            const recoveryTag = await this.hostFinalizer.resolveControlledBatchRejection(
              this.identityForOperation(runId),
            );
            if (typeof recoveryTag === "string" && recoveryTag.trim().length > 0) {
              this.noToolRecoveryPending.set(runId, recoveryTag);
              return {
                message: { ...message, content: [], stopReason: "stop" as const },
              };
            }
            throw new Error("agent_controlled_tool_batch_must_be_single_call");
          }
          if (message.stopReason !== "stop") return undefined;
          if (message.content.some((item) => item.type === "toolCall")) {
            throw new Error("agent_finalizer_terminal_message_contains_tool_call");
          }
          const candidateText = message.content
            .filter((item): item is Extract<typeof item, { type: "text" }> => item.type === "text")
            .map((item) => item.text)
            .join("");
          if (
            noToolTerminalRecovery !== undefined &&
            (
              repeatableRecovery
                ? (this.noToolRecoveryCounts.get(runId) ?? await recoveryCountForRun(runId)) < maxRecoveries
                : !this.noToolRecoveryUsed.has(runId)
            )
          ) {
            const identity = this.identityForOperation(runId);
            const recoveryTag = staticFollowUp ?? await resolveFollowUp!(identity, candidateText);
            if (typeof recoveryTag === "string" && recoveryTag.trim().length > 0) {
              this.noToolRecoveryPending.set(runId, recoveryTag);
              return {
                message: {
                  ...message,
                  content: [],
                },
              };
            }
          }
          const finalization = await this.hostFinalizer!.finalizeAssistant(
            this.identityForOperation(runId),
            candidateText,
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
    const tools = (options.tools ?? []).map(withToolArgumentRecovery);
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
      options.noToolTerminalRecovery,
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
      // Tools are frozen for this run. An invented tool cannot become
      // available by waiting; persist its actual failure before finalization.
      if (result.ok && result.value.kind === "waiting"
        && result.value.reason === "missing_identities" && result.value.missing.tools.length > 0) {
        throw new Error("agent_runtime_tool_unavailable");
      }
    } catch (error) {
      await drive.catch(() => undefined);
      await this.settleRunPromise(operationId);
      await this.persistFailedLaneResult(operationId, false, error);
      await this.finalizeRun(operationId);
      throw error;
    }
    // Deferred/retry/yielded drives still own their operation and have no
    // lane.lastResult yet. Leave them resumable instead of making a terminal.
    if (!result.ok || result.value.kind !== "settled") return result;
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
    let terminalInvocationId: string | undefined;
    if (
      (
        last.outcome === "aborted" ||
        (last.outcome === "completed" && last.runCompletion === "terminated_tools")
      ) &&
      typeof last.leafId === "string"
    ) {
      let terminalLeafId = last.leafId;
      let terminalLeaf = await this.session.getEntry(terminalLeafId);
      // Python tools settle asynchronously. The accepted-effect carrier can be
      // appended immediately after the tool-result message and therefore own
      // the lane leaf when a host control ends the run. It is not the terminal
      // invocation: unwrap exactly that carrier to the receipt-bearing result.
      if (
        terminalLeaf?.type === "custom" &&
        terminalLeaf.customType === "yxdp.tool-accepted.v1" &&
        typeof terminalLeaf.parentId === "string"
      ) {
        terminalLeafId = terminalLeaf.parentId;
        terminalLeaf = await this.session.getEntry(terminalLeafId);
      }
      const isToolResult = terminalLeaf?.type === "message" && terminalLeaf.message.role === "toolResult";
      if (!isToolResult && last.outcome === "completed") {
        throw new Error("agent_terminal_tool_invocation_identity_invalid");
      }
      if (terminalLeaf?.type === "message" && terminalLeaf.message.role === "toolResult") {
        const details = terminalLeaf.message.details;
        if (
          typeof details === "object" && details !== null && !Array.isArray(details) &&
          "invocation_id" in details && details.invocation_id !== terminalLeafId
        ) {
          throw new Error("agent_terminal_tool_invocation_identity_invalid");
        }
        terminalInvocationId = terminalLeafId;
      }
    }
    const settlement = terminalInvocationId !== undefined && this.receiptReconciler !== undefined
      ? await this.receiptReconciler(terminalInvocationId, {
          run_id: prepared.run_id,
          attempt_id: prepared.attempt_id,
        })
      : undefined;
    const toolReceipt = settlement?.toolReceipt;
    let completionReceipt = settlement?.completionReceipt;
    let finalAssistantEntryId = last.finalAssistantEntryId;
    let hostFinalization: AssistantFinalizationReceiptV1 | undefined;
    if (this.hostFinalizer !== undefined && last.outcome === "completed") {
      const identity = { run_id: prepared.run_id, attempt_id: prepared.attempt_id };
      hostFinalization = await this.hostFinalizer.persistedFinalization(identity);
      if (last.runCompletion === "terminated_tools") {
        if (toolReceipt === undefined || (
          (toolReceipt.status !== "succeeded" || !toolReceipt.effect_committed)
          && !isHostToolDeadlineCloseout(toolReceipt, identity)
        )) {
          throw new Error("agent_finalizer_terminal_tool_receipt_invalid");
        }
        if (hostFinalization === undefined) {
          const terminalReason = String(toolReceipt.result.terminal_reason ?? "");
          const candidate = terminalReason === "default_agent_kb_v2"
            ? ""
            : String(toolReceipt.result.output ?? "").trim();
          hostFinalization = await this.hostFinalizer.finalizeAssistant(identity, candidate);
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
      // Host closeouts are qualified by Python receipts. Preserve unfinished
      // task statuses instead of rewriting them as completed to pass the gate.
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
    if (terminalOutcome === "failed" && completionReceipt?.qualified === false) {
      const code = completionReceipt.failure_codes.find((value) => /^completion_[a-z0-9_.:-]{2,148}$/.test(value));
      if (code !== undefined) laneLastResult.error = { code, message: code };
    }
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
