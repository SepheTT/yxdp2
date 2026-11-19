import { Pool } from "pg";
import type { JsonValue, Session } from "@earendil-works/pi-agent-core";

import type { RuntimeConfig } from "../config.js";
import { PostgresSessionRepository } from "../postgres/session-repo.js";
import type { PostgresSessionMetadata } from "../postgres/types.js";
import { quoteIdentifier } from "../postgres/migrations.js";
import { canonicalDomainHash, canonicalSha256, validateContract } from "../contracts.js";
import {
  createYxdpPythonGateway,
  type GatewayAuthorization,
} from "../providers/yxdp-python-gateway.js";
import { YxdpPythonToolGateway, MODEL_INPUT_BUDGET_FACT_PREFIX } from "../providers/yxdp-python-tool-gateway.js";
import { measureControlledNextInput, type InputMeasurementSnapshot } from "./controlled-input-measurement.js";
import { YxdpRunProjection } from "./event-projector.js";
import {
  parseRuntimeProfile,
  runtimeProfilePolicy,
  type RuntimeProfile,
} from "./runtime-profile.js";
import {
  Phase2ManualDriveAdapter,
  persistedHostNoToolRecoveryMessage,
  type Phase2PreparedRun,
  type Phase2RunPrepareBody,
} from "./manual-drive-adapter.js";
import { DefaultAgentLocalTools } from "./default-agent-local-tools.js";
import { limitModelToolResults } from "./tool-result-limit.js";
import {
  isolateComposableCompletionPreflightRequest,
  isolateControlledReviewRequest,
  projectControlledContinuation,
  needsUnprojectedReviewReturnBudget,
  stripCompletedComposableQfoHistory,
  stripCompletedControlledToolHistory,
} from "./isolated-review-context.js";
import { JSON_REVIEW_FORMAT_MARKER } from "./json-review.js";

interface RuntimeSession {
  runtimeProfile: RuntimeProfile;
  controlledPublicationContractHash?: string;
  composableQfoEnabled?: boolean;
  session: Session<PostgresSessionMetadata>;
  adapter: Phase2ManualDriveAdapter;
  authorization: { current: GatewayAuthorization | undefined };
  toolGateway?: YxdpPythonToolGateway;
}

interface OperationRow {
  session_id: string;
  operation_id: string;
  run_id: string | null;
  attempt_id: string | null;
  prepare_request_id: string | null;
  prepare_request_hash: string | null;
  initial_grant_id: string | null;
  engine_state: string | null;
  terminal_outcome: string | null;
  snapshot: unknown;
  updated_seq: string | number;
}

interface InFlightPrepare {
  sessionId: string;
  prepareRequestId: string;
  prepareRequestHash: string;
  initialGrantId: string;
  grantExpiresAt: string;
  promise: Promise<Phase2PreparedRun>;
}

interface InFlightSession {
  create: boolean;
  runtimeProfile: RuntimeProfile;
  controlledPublicationContractHash?: string;
  composableQfoEnabled?: boolean;
  promise: Promise<RuntimeSession>;
}

interface ExecutionProfile {
  sessionId: string;
  runtimeProfile: RuntimeProfile;
  bindingState: "provisioning" | "active" | "failed" | "revoked";
  toolSpecs: ExecutionToolSpec[];
  systemPrompt?: string;
  controlledPublicationContractHash?: string;
  controlledPublicationContractVersion?: string;
  composableQfoEnabled?: boolean;
}

interface RuntimeLiveEvent {
  schema_version: "agent-runtime.v1";
  run_id: string;
  live_seq: number;
  kind: "model_delta" | "tool_progress" | "artifact_preview";
  payload: Record<string, unknown>;
}

export interface ExecutionToolSpec {
  name: string;
  label: string;
  description: string;
  parameters: Record<string, unknown>;
  owner: "node" | "python";
  execution_mode: "immediate" | "async_job";
  timeout_ms: number;
  replay_policy: "safe" | "never";
  max_effect: "read" | "draft_write" | "artifact_write" | "external_write";
}

function safeNumber(value: string | number): number {
  const number = typeof value === "string" ? Number(value) : value;
  if (!Number.isSafeInteger(number) || number < 0) throw new Error("agent_runtime_sequence_invalid");
  return number;
}

function preparedFromRow(row: OperationRow): Phase2PreparedRun {
  if (
    row.run_id === null || row.attempt_id === null || row.prepare_request_id === null ||
    row.prepare_request_hash === null || row.initial_grant_id === null
  ) {
    throw new Error("agent_runtime_operation_projection_incomplete");
  }
  return {
    run_id: row.run_id,
    session_id: row.session_id,
    operation_id: row.operation_id,
    attempt_id: row.attempt_id,
    prepare_request_id: row.prepare_request_id,
    prepare_request_hash: row.prepare_request_hash,
    initial_grant_id: row.initial_grant_id,
    engine_state: "prepared",
    pi_entry_ids: { initial_message_entry_ids: [], run_binding_entry_id: "projection-restored" },
  };
}

export class AgentRuntimeService {
  private readonly pool: Pool;
  private readonly repository: PostgresSessionRepository;
  private readonly sessions = new Map<string, RuntimeSession>();
  private readonly sessionInitializations = new Map<string, InFlightSession>();
  private readonly prepares = new Map<string, InFlightPrepare>();
  private readonly drives = new Map<string, Promise<void>>();
  private readonly liveEvents = new Map<string, RuntimeLiveEvent[]>();
  private readonly liveSeq = new Map<string, number>();
  private readonly durableEventChains = new Map<string, Promise<void>>();
  private readonly sessionsNeedingReload = new Set<string>();
  private readonly schema: string;
  private closed = false;
  private maintenanceTimer: ReturnType<typeof setInterval> | undefined;

  constructor(private readonly config: RuntimeConfig) {
    if (!config.enabled || config.pgDsn === undefined) throw new Error("agent_runtime_not_enabled");
    this.schema = config.pgSchema;
    this.pool = new Pool({ connectionString: config.pgDsn, max: config.pgPoolMax });
    // An idle client dropped by Postgres (restart, OOM kill) emits "error" on the pool.
    // Unhandled, it kills the whole process; the pool already discards that client.
    this.pool.on("error", (error) => {
      process.stderr.write(`${JSON.stringify({
        event: "agent_runtime_pg_idle_client_error",
        error: error instanceof Error ? error.message : String(error),
      })}\n`);
    });
    this.repository = new PostgresSessionRepository({
      pool: this.pool,
      schema: config.pgSchema,
      writerLease: { ttlMs: config.leaseTtlMs, heartbeatIntervalMs: config.leaseHeartbeatMs },
      projections: [new YxdpRunProjection()],
    });
  }

  async initialize(): Promise<void> {
    await this.repository.migrate();
    await this.pool.query("SELECT 1");
    await this.repository.purgeExpiredDeletionRequests();
    this.maintenanceTimer = setInterval(() => {
      void this.repository.purgeExpiredDeletionRequests().catch(() => undefined);
    }, 24 * 60 * 60 * 1000);
    this.maintenanceTimer.unref();
    await this.requirePythonGatewayReady("recovery");
  }

  async createSession(sessionId: string): Promise<{ session_id: string; engine_state: "ready" }> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    await this.resolveExecutionProfile(sessionId, "materialize_or_run");
    const metadata = (await this.repository.list()).find((item) => item.id === sessionId);
    if (metadata === undefined) {
      const session = await this.repository.create({ id: sessionId });
      await session.close();
    }
    return { session_id: sessionId, engine_state: "ready" };
  }

  async lookupSession(sessionId: string): Promise<{ session_id: string; engine_state: "ready" }> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    const metadata = (await this.repository.list()).find((item) => item.id === sessionId);
    if (metadata === undefined) throw new Error("agent_runtime_session_not_found");
    return { session_id: sessionId, engine_state: "ready" };
  }

  async deleteSession(
    sessionId: string,
    requestId: string,
    expectedCursorEpoch: number,
  ): Promise<{ session_id: string; deleted: true; already_absent: boolean; request_id: string }> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    this.requireIdentity(requestId, "agent_runtime_delete_request_id");
    const schema = quoteIdentifier(this.schema);
    const active = await this.pool.query(`
      SELECT operation_id FROM ${schema}.agent_operation_index
      WHERE session_id = $1
        AND COALESCE(engine_state, '') NOT IN ('terminal','completed','cancelled','failed','suspended','suspended_manual')
      LIMIT 1
    `, [sessionId]);
    if (active.rowCount !== 0) throw new Error("agent_runtime_session_delete_busy");
    const runtime = this.sessions.get(sessionId);
    if (runtime !== undefined) {
      await runtime.adapter.close();
      this.sessions.delete(sessionId);
    }
    return this.repository.deleteIdempotent(sessionId, requestId, expectedCursorEpoch);
  }

  async prepare(body: Phase2RunPrepareBody, grantExpiresAt: string): Promise<Phase2PreparedRun> {
    this.requireIdentity(body.run_id, "agent_runtime_run_id");
    const prepareRequestHash = canonicalDomainHash("prepare_request_hash", body);
    const inFlight = this.prepares.get(body.run_id);
    if (inFlight !== undefined) {
      if (
        inFlight.sessionId !== body.session_id ||
        inFlight.prepareRequestId !== body.prepare_request_id ||
        inFlight.prepareRequestHash !== prepareRequestHash ||
        inFlight.initialGrantId !== body.initial_grant_id ||
        inFlight.grantExpiresAt !== grantExpiresAt
      ) {
        throw new Error("agent_run_prepare_conflict");
      }
      return inFlight.promise;
    }
    const promise = this.prepareOnce(body, grantExpiresAt);
    const entry: InFlightPrepare = {
      sessionId: body.session_id,
      prepareRequestId: body.prepare_request_id,
      prepareRequestHash,
      initialGrantId: body.initial_grant_id,
      grantExpiresAt,
      promise,
    };
    this.prepares.set(body.run_id, entry);
    try {
      return await promise;
    } finally {
      if (this.prepares.get(body.run_id) === entry) this.prepares.delete(body.run_id);
    }
  }

  private async prepareOnce(body: Phase2RunPrepareBody, grantExpiresAt: string): Promise<Phase2PreparedRun> {
    const profile = await this.resolveExecutionProfile(body.session_id, "materialize_or_run");
    const existing = await this.operationByRun(body.run_id);
    if (existing !== undefined) {
      const prepared = preparedFromRow(existing);
      const candidateHash = canonicalDomainHash("prepare_request_hash", body);
      if (
        prepared.session_id !== body.session_id ||
        prepared.prepare_request_id !== body.prepare_request_id ||
        prepared.prepare_request_hash !== candidateHash ||
        prepared.initial_grant_id !== body.initial_grant_id
      ) {
        throw new Error("agent_run_prepare_conflict");
      }
      return prepared;
    }
    await this.requirePythonGatewayReady("full", profile.runtimeProfile);
    const runtime = await this.ensureSession(
      body.session_id, false, profile.runtimeProfile, profile.controlledPublicationContractHash,
      profile.composableQfoEnabled,
    );
    const prepared = await runtime.adapter.prepare({ body, grantExpiresAt });
    return prepared;
  }

  async lookupRun(runId: string): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
    const prepared = preparedFromRow(row);
    const snapshot = (
      typeof row.snapshot === "object" && row.snapshot !== null && !Array.isArray(row.snapshot)
        ? row.snapshot as Record<string, unknown>
        : undefined
    );
    const laneLastResult = (
      typeof snapshot?.lane_last_result === "object"
      && snapshot.lane_last_result !== null
      && !Array.isArray(snapshot.lane_last_result)
        ? snapshot.lane_last_result as Record<string, unknown>
        : undefined
    );
    const terminalError = (
      typeof laneLastResult?.error === "object"
      && laneLastResult.error !== null
      && !Array.isArray(laneLastResult.error)
        ? laneLastResult.error as Record<string, unknown>
        : undefined
    );
    const specificAssistantCode = terminalError?.code === "assistant_error"
      && typeof terminalError.message === "string"
      && /^agent_[a-z0-9_.:-]{2,153}$/.test(terminalError.message)
        ? terminalError.message : undefined;
    const terminalErrorCode = specificAssistantCode ?? (typeof terminalError?.code === "string"
      ? terminalError.code.slice(0, 160)
      : row.terminal_outcome === "failed"
        ? "agent_runtime_unqualified_completion"
        : row.terminal_outcome === "cancelled"
          ? "agent_runtime_cancelled"
          : undefined);
    return {
      ...prepared,
      engine_state: row.engine_state ?? "unknown",
      terminal_outcome: row.terminal_outcome,
      ...(terminalErrorCode === undefined ? {} : { terminal_error_code: terminalErrorCode }),
      updated_seq: safeNumber(row.updated_seq),
      controller_active: this.drives.has(runId),
    };
  }

  async start(
    runId: string,
    attemptId: string,
    grantId: string,
    grantToken: string,
    grantExpiresAt: string,
    pollDeferred = false,
    reconciliationMode: "authorized" | "receipt_only" | "authorization_denied" = "authorized",
  ): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
    const prepared = preparedFromRow(row);
    this.requireIdentity(grantId, "agent_runtime_grant_id");
    if (!pollDeferred && reconciliationMode !== "authorized") {
      throw new Error("agent_runtime_reconciliation_mode_invalid");
    }
    const receiptOnlyReconciliation = pollDeferred && reconciliationMode === "receipt_only";
    const authorizationDeniedReconciliation = pollDeferred && reconciliationMode === "authorization_denied";
    if (reconciliationMode === "authorized" && grantToken.length === 0) {
      throw new Error("agent_runtime_grant_token_invalid");
    }
    if ((receiptOnlyReconciliation || authorizationDeniedReconciliation) && grantToken.length !== 0) {
      throw new Error("agent_runtime_reconciliation_token_forbidden");
    }
    if (prepared.attempt_id !== attemptId) throw new Error("agent_runtime_attempt_mismatch");
    if (!pollDeferred && prepared.initial_grant_id !== grantId) throw new Error("agent_runtime_initial_grant_mismatch");
    if (row.engine_state === "terminal") return this.lookupRun(runId);
    const profile = await this.resolveExecutionProfile(prepared.session_id, "materialize_or_run");
    if (!authorizationDeniedReconciliation) {
      await this.requirePythonGatewayReady(
        receiptOnlyReconciliation ? "receipt_only" : "full",
        profile.runtimeProfile,
      );
    }
    const runtime = await this.ensureSession(
      prepared.session_id, false, profile.runtimeProfile, profile.controlledPublicationContractHash,
      profile.composableQfoEnabled,
    );
    runtime.adapter.attachPrepared(prepared);
    if (authorizationDeniedReconciliation) {
      await runtime.adapter.markControllerState(prepared.operation_id, "waiting_authorization");
      return { ...prepared, engine_state: "waiting_authorization" };
    }
    if (receiptOnlyReconciliation) {
      if (runtime.toolGateway === undefined) throw new Error("agent_runtime_receipt_reconciliation_unavailable");
      const disposition = await runtime.adapter.reconciliationDisposition(prepared.operation_id);
      if (disposition.kind === "suspended_manual") {
        await runtime.adapter.markControllerState(prepared.operation_id, "suspended_manual");
        return { ...prepared, engine_state: "suspended_manual" };
      }
      if (disposition.kind === "waiting_authorization") {
        await runtime.adapter.markControllerState(prepared.operation_id, "waiting_authorization");
        return { ...prepared, engine_state: "waiting_authorization" };
      }
      const settlement = await runtime.toolGateway.reconcileInvocation(disposition.invocationId, {
        run_id: runId,
        attempt_id: attemptId,
      });
      if (
        settlement?.toolReceipt.status !== "succeeded" || !settlement.toolReceipt.effect_committed ||
        !settlement.toolReceipt.termination_eligible || settlement.completionReceipt?.qualified !== true
      ) {
        await runtime.adapter.markControllerState(prepared.operation_id, "waiting_authorization");
        return { ...prepared, engine_state: "waiting_authorization" };
      }
    }
    runtime.authorization.current = {
      runId,
      sessionId: prepared.session_id,
      attemptId,
      grantId,
      grantToken,
      grantExpiresAt,
    };
    if (!receiptOnlyReconciliation) {
      await runtime.adapter.activateGrant(prepared.operation_id, grantId, grantExpiresAt);
    }
    if (!this.drives.has(runId)) {
      let driveFailed = false;
      const drive = runtime.adapter.drivePrepared(prepared.operation_id, pollDeferred)
        .then(() => undefined)
        .catch((error) => {
          driveFailed = true;
          throw error;
        })
        .finally(() => {
          runtime.authorization.current = undefined;
          this.drives.delete(runId);
          // AgentHarness treats a propagated Host/provider invariant failure as
          // a fault of the materialized harness. The failed run remains fully
          // persisted and terminal, but that in-memory harness must not own the
          // next user turn. Rehydrate the same durable session on demand; never
          // retry or rewrite the failed operation.
          if (driveFailed) this.sessionsNeedingReload.add(prepared.session_id);
        });
      this.drives.set(runId, drive);
      drive.catch(() => undefined);
    }
    return {
      ...prepared,
      engine_state: pollDeferred ? "reconciling" : "running",
    };
  }

  async cancel(runId: string): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
    const profile = await this.resolveExecutionProfile(row.session_id, "cancel_or_rebuild");
    const cached = this.sessions.get(row.session_id);
    if (
      cached !== undefined &&
      (cached.runtimeProfile !== profile.runtimeProfile ||
        cached.controlledPublicationContractHash !== profile.controlledPublicationContractHash ||
        cached.composableQfoEnabled !== profile.composableQfoEnabled)
    ) {
      throw new Error("agent_runtime_profile_mismatch");
    }
    if (cached === undefined && ["failed", "revoked"].includes(profile.bindingState)) {
      return { run_id: runId, cancel_requested: false, no_active_drive: true };
    }
    const runtime = cached ?? await this.ensureSession(
      row.session_id, false, profile.runtimeProfile, profile.controlledPublicationContractHash,
      profile.composableQfoEnabled,
    );
    await runtime.adapter.abort();
    return { run_id: runId, cancel_requested: true };
  }

  async events(runId: string, afterSeq: number): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
    // Observer events are serialized per run.  Do not let a terminal lookup
    // race the final model/message durability writes and permanently omit
    // them from the product's last progress poll.
    await this.durableEventChains.get(runId);
    const schema = quoteIdentifier(this.schema);
    const result = await this.pool.query<{
      cursor_epoch: string | number;
      seq: string | number;
      event_id: string;
      event_type: string;
      payload: unknown;
    }>(`
      SELECT cursor_epoch, seq, event_id, event_type, payload
      FROM ${schema}.agent_events
      WHERE session_id = $1 AND seq > $2 AND payload->>'run_id' = $3
      ORDER BY seq
      LIMIT 500
    `, [row.session_id, afterSeq, runId]);
    const epoch = result.rows[0]?.cursor_epoch ?? (await this.pool.query<{ cursor_epoch: string | number }>(
      `SELECT cursor_epoch FROM ${schema}.agent_sessions WHERE session_id = $1`,
      [row.session_id],
    )).rows[0]?.cursor_epoch;
    return {
      cursor_epoch: epoch === undefined ? 1 : safeNumber(epoch),
      events: result.rows.map((event) => ({
        seq: safeNumber(event.seq),
        event_id: event.event_id,
        event_type: event.event_type,
        payload: event.payload,
      })),
    };
  }

  async live(runId: string, afterLiveSeq: number): Promise<RuntimeLiveEvent[] | { reset: true }> {
    await this.lookupRun(runId);
    const events = this.liveEvents.get(runId);
    if (events === undefined) return afterLiveSeq > 0 ? { reset: true } : [];
    return events.filter((event) => event.live_seq > afterLiveSeq);
  }

  async committedMessages(sessionId: string, afterSeq: number, limit: number): Promise<Record<string, unknown>> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    if (!Number.isSafeInteger(afterSeq) || afterSeq < 0) throw new Error("agent_runtime_after_seq_invalid");
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > 200) throw new Error("agent_runtime_message_limit_invalid");
    const schema = quoteIdentifier(this.schema);
    const session = await this.pool.query<{ cursor_epoch: string | number }>(
      `SELECT cursor_epoch FROM ${schema}.agent_sessions WHERE session_id = $1`,
      [sessionId],
    );
    const cursorEpoch = session.rows[0]?.cursor_epoch;
    if (cursorEpoch === undefined) throw new Error("agent_runtime_session_not_found");
    const result = await this.pool.query<{
      id: string;
      seq: string | number;
      parent_id: string | null;
      timestamp_ms: string | number;
      message: unknown;
    }>(`
      SELECT id, seq, parent_id, timestamp_ms, payload->'message' AS message
      FROM ${schema}.agent_entries
      WHERE session_id = $1 AND entry_type = 'message' AND seq > $2
      ORDER BY seq
      LIMIT $3
    `, [sessionId, afterSeq, limit + 1]);
    const hasMore = result.rows.length > limit;
    const selected = result.rows.slice(0, limit);
    const items = selected.map((row) => {
      if (typeof row.message !== "object" || row.message === null || Array.isArray(row.message)) {
        throw new Error("agent_runtime_committed_message_corrupt");
      }
      const message = row.message as Record<string, unknown>;
      const role = String(message.role ?? "");
      const content = message.content;
      const toolCallIds = Array.isArray(content)
        ? content.flatMap((item) => {
            if (typeof item !== "object" || item === null || Array.isArray(item)) return [];
            const value = item as Record<string, unknown>;
            return value.type === "toolCall" && typeof value.id === "string" ? [value.id] : [];
          })
        : [];
      const kind = role === "toolResult"
        ? "tool_result"
        : role === "assistant" && toolCallIds.length > 0 && !(
            Array.isArray(content) && content.some((item) =>
              typeof item === "object" && item !== null && !Array.isArray(item) && (item as Record<string, unknown>).type === "text"
            )
          )
          ? "tool_call"
          : role;
      if (!["user", "assistant", "tool_call", "tool_result"].includes(kind)) {
        throw new Error("agent_runtime_committed_message_role_invalid");
      }
      return {
        entry_id: row.id,
        ref_id: `entry:${row.id}`,
        seq: safeNumber(row.seq),
        parent_id: row.parent_id,
        timestamp_ms: safeNumber(row.timestamp_ms),
        kind,
        message,
        content_hash: canonicalSha256(message),
        tool_call_ids: toolCallIds,
      };
    });
    const response = {
      schema_version: "agent-runtime.v1",
      session_id: sessionId,
      cursor_epoch: safeNumber(cursorEpoch),
      items,
      next_after_seq: items.at(-1)?.seq ?? afterSeq,
      has_more: hasMore,
    };
    const validation = validateContract("committed-messages.schema.json", response);
    if (!validation.valid) throw new Error("agent_runtime_committed_messages_contract_invalid");
    return response;
  }

  metrics(): string {
    const lines = [
      "# HELP yxdp_agent_runtime_sessions_loaded Loaded Pi sessions in this process.",
      "# TYPE yxdp_agent_runtime_sessions_loaded gauge",
      `yxdp_agent_runtime_sessions_loaded ${this.sessions.size}`,
      "# HELP yxdp_agent_runtime_runs_active Active in-process run drives.",
      "# TYPE yxdp_agent_runtime_runs_active gauge",
      `yxdp_agent_runtime_runs_active ${this.drives.size}`,
      "# HELP yxdp_agent_runtime_pg_pool_total PostgreSQL pool clients.",
      "# TYPE yxdp_agent_runtime_pg_pool_total gauge",
      `yxdp_agent_runtime_pg_pool_total ${this.pool.totalCount}`,
      "# HELP yxdp_agent_runtime_pg_pool_idle Idle PostgreSQL pool clients.",
      "# TYPE yxdp_agent_runtime_pg_pool_idle gauge",
      `yxdp_agent_runtime_pg_pool_idle ${this.pool.idleCount}`,
      "# HELP yxdp_agent_runtime_pg_pool_waiting PostgreSQL pool waiters.",
      "# TYPE yxdp_agent_runtime_pg_pool_waiting gauge",
      `yxdp_agent_runtime_pg_pool_waiting ${this.pool.waitingCount}`,
      "# HELP yxdp_agent_runtime_process_rss_bytes Resident process memory.",
      "# TYPE yxdp_agent_runtime_process_rss_bytes gauge",
      `yxdp_agent_runtime_process_rss_bytes ${process.memoryUsage().rss}`,
    ];
    return `${lines.join("\n")}\n`;
  }

  async rebuildSessionProjections(sessionId: string): Promise<number> {
    const profile = await this.resolveExecutionProfile(sessionId, "cancel_or_rebuild");
    const metadata = (await this.repository.list()).find((item) => item.id === sessionId);
    if (metadata === undefined) throw new Error("agent_runtime_session_not_found");
    const runtime = this.sessions.get(sessionId);
    if (runtime !== undefined) {
      if (runtime.runtimeProfile !== profile.runtimeProfile) throw new Error("agent_runtime_profile_mismatch");
      await runtime.adapter.close();
      this.sessions.delete(sessionId);
    }
    return this.repository.rebuildProjections(metadata);
  }

  async close(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    if (this.maintenanceTimer !== undefined) clearInterval(this.maintenanceTimer);
    await Promise.allSettled([
      ...[...this.prepares.values()].map((entry) => entry.promise),
      ...[...this.sessionInitializations.values()].map((entry) => entry.promise),
    ]);
    await Promise.allSettled([...this.drives.values()]);
    await Promise.all([...this.sessions.values()].map((runtime) => runtime.adapter.close()));
    await Promise.allSettled([...this.durableEventChains.values()]);
    await this.repository.close();
    await this.pool.end();
  }

  private async ensureSession(
    sessionId: string,
    create: boolean,
    resolvedProfile: RuntimeProfile,
    controlledPublicationContractHash?: string,
    composableQfoEnabled?: boolean,
  ): Promise<RuntimeSession> {
    let existing = this.sessions.get(sessionId);
    if (this.sessionsNeedingReload.has(sessionId)) {
      if (existing !== undefined) {
        await existing.adapter.close().catch(() => undefined);
        if (this.sessions.get(sessionId) === existing) this.sessions.delete(sessionId);
      }
      this.sessionsNeedingReload.delete(sessionId);
      existing = undefined;
    }
    if (existing !== undefined) {
      if (existing.runtimeProfile !== resolvedProfile) throw new Error("agent_runtime_profile_mismatch");
      if (
        existing.controlledPublicationContractHash === controlledPublicationContractHash
        && existing.composableQfoEnabled === composableQfoEnabled
      ) {
        return existing;
      }
      throw new Error("agent_runtime_controlled_contract_changed_while_materialized");
    }
    const inFlight = this.sessionInitializations.get(sessionId);
    if (inFlight !== undefined) {
      if (
        inFlight.runtimeProfile !== resolvedProfile ||
        inFlight.controlledPublicationContractHash !== controlledPublicationContractHash ||
        inFlight.composableQfoEnabled !== composableQfoEnabled
      ) throw new Error("agent_runtime_profile_mismatch");
      try {
        return await inFlight.promise;
      } catch (error) {
        if (create && !inFlight.create) {
          if (this.sessionInitializations.get(sessionId) === inFlight) {
            this.sessionInitializations.delete(sessionId);
          }
          return this.ensureSession(
            sessionId, true, resolvedProfile, controlledPublicationContractHash,
            composableQfoEnabled,
          );
        }
        throw error;
      }
    }
    const promise = this.initializeSession(
      sessionId, create, resolvedProfile, controlledPublicationContractHash,
      composableQfoEnabled,
    );
    const entry: InFlightSession = {
      create,
      runtimeProfile: resolvedProfile,
      ...(controlledPublicationContractHash === undefined ? {} : {
        controlledPublicationContractHash,
      }),
      ...(composableQfoEnabled === true ? { composableQfoEnabled: true } : {}),
      promise,
    };
    this.sessionInitializations.set(sessionId, entry);
    try {
      return await promise;
    } finally {
      if (this.sessionInitializations.get(sessionId) === entry) {
        this.sessionInitializations.delete(sessionId);
      }
    }
  }

  private async initializeSession(
    sessionId: string,
    create: boolean,
    resolvedProfile: RuntimeProfile,
    controlledPublicationContractHash?: string,
    composableQfoEnabled?: boolean,
  ): Promise<RuntimeSession> {
    const metadata = (await this.repository.list()).find((item) => item.id === sessionId);
    let session: Session<PostgresSessionMetadata>;
    if (metadata === undefined) {
      if (!create) throw new Error("agent_runtime_session_not_found");
      session = await this.repository.create({ id: sessionId }) as Session<PostgresSessionMetadata>;
    } else {
      session = await this.repository.open(metadata);
    }
    const authorization: { current: GatewayAuthorization | undefined } = { current: undefined };
    const policy = runtimeProfilePolicy(resolvedProfile);
    if (resolvedProfile === "effect_probe_v1" && !this.config.testOnlyEffectProbeEnabled) {
      throw new Error("agent_effect_probe_test_only_disabled");
    }
    const executionProfile = resolvedProfile === "default_agent_v1"
      ? await this.resolveExecutionProfile(sessionId, "materialize_or_run")
      : undefined;
    if (
      executionProfile?.controlledPublicationContractHash !== controlledPublicationContractHash ||
      executionProfile?.composableQfoEnabled !== composableQfoEnabled
    ) throw new Error("agent_runtime_controlled_contract_changed_during_materialization");
    const toolGateway = new YxdpPythonToolGateway({
      baseUrl: this.config.pythonGatewayUrl ?? "",
      serviceToken: this.config.pythonServiceToken ?? "",
      authorization: () => authorization.current,
      session,
      policy,
      toolSpecs: executionProfile?.toolSpecs ?? [],
      ...(["default-agent-document-limited-explanation/v9", "default-agent-document-limited-explanation/v10", "default-agent-medical-document-evidence/v11", "default-agent-medical-document-structure-evidence/v12", "default-agent-medical-document-doctor-test/v13", "default-agent-medical-document-doctor-test/v14"]
        .includes(executionProfile?.controlledPublicationContractVersion ?? "") || executionProfile?.composableQfoEnabled === true
        ? {
            isolatedReviewExecution: {
              maxTokens: 16_384,
              temperature: 0,
              parallelToolCalls: false as const,
            },
          }
        : {}),
    });
    const qfoModelBoundary = executionProfile?.controlledPublicationContractHash === undefined
      && executionProfile?.composableQfoEnabled !== true
      ? undefined
      : async (payload: JsonValue): Promise<JsonValue> => {
          const current = authorization.current;
          if (current === undefined) throw new Error("agent_runtime_gateway_authorization_missing");
          const identity = { run_id: current.runId, attempt_id: current.attemptId };
          payload = await toolGateway.projectMaterialPreparation(identity, payload);
          if (toolGateway.isMaterialPreparation(identity)) {
            await toolGateway.prepareDefaultAgentModelRound(identity);
            return payload;
          }
          const payloadRecord = payload as Record<string, JsonValue>;
          const payloadContext = payloadRecord.context as Record<string, JsonValue>;
          const rawMessages = Array.isArray(payloadContext?.messages) ? payloadContext.messages : [];
          const payloadMessages = rawMessages as unknown as import("@earendil-works/pi-agent-core").AgentMessage[];
          const persistedHostContinuation = await persistedHostNoToolRecoveryMessage(
            session, current.runId, undefined, payloadMessages,
          );
          const formatMessage = [...payloadMessages].reverse().find(message => message.role === "user"
            && typeof message.content === "string" && message.content.startsWith(`${JSON_REVIEW_FORMAT_MARKER} `));
          const requestedFormatMarker = formatMessage?.role === "user" && typeof formatMessage.content === "string"
            ? formatMessage.content : undefined;
          const persistedFormatMessage = requestedFormatMarker === undefined ? undefined
            : persistedHostContinuation?.content === requestedFormatMarker ? persistedHostContinuation
            : await persistedHostNoToolRecoveryMessage(session, current.runId, requestedFormatMarker, payloadMessages);
          const ownedFormatMessage = persistedFormatMessage !== undefined && persistedFormatMessage.timestamp === formatMessage?.timestamp;
          const authorizedFormatMarker = ownedFormatMessage && formatMessage === payloadMessages.at(-1) ? requestedFormatMarker : undefined;
          if (ownedFormatMessage) {
            // Remove only the exact Host-owned message. A user's lookalike
            // must still start a fresh turn and discard previous private evidence.
            payload = {
              ...payloadRecord,
              context: { ...payloadContext, messages: rawMessages.filter((_, index) => payloadMessages[index] !== formatMessage) },
            };
          }
          const hostContinuationTimestamps = new Set(
            persistedHostContinuation === undefined ? [] : [persistedHostContinuation.timestamp],
          );
          const activePayload = executionProfile?.controlledPublicationContractHash !== undefined
            ? stripCompletedControlledToolHistory(payload, hostContinuationTimestamps)
            : executionProfile?.composableQfoEnabled === true
              ? stripCompletedComposableQfoHistory(payload)
              : payload;
          const continuationPayload = projectControlledContinuation(
            activePayload,
            executionProfile?.composableQfoEnabled === true
              ? "default-agent-controlled-excerpt-tool/v14"
              : undefined,
          );
          const dispatchedPayload = limitModelToolResults(isolateComposableCompletionPreflightRequest(
            isolateControlledReviewRequest(continuationPayload, authorizedFormatMarker),
          ));
          await toolGateway.prepareDefaultAgentModelRound({
            run_id: current.runId,
            attempt_id: current.attemptId,
          }, dispatchedPayload, needsUnprojectedReviewReturnBudget(continuationPayload)
            ? activePayload : continuationPayload, {
              payload: activePayload,
              generatorContractVersion: executionProfile?.composableQfoEnabled === true
                ? "default-agent-controlled-excerpt-tool/v14" : null,
            });
          return dispatchedPayload;
        };
    const gateway = createYxdpPythonGateway({
      baseUrl: this.config.pythonGatewayUrl ?? "",
      serviceToken: this.config.pythonServiceToken ?? "",
      modelId: policy.syntheticModelId,
      authorization: () => authorization.current,
      ...(policy.completionMode !== "host_finalizer" ? {} : {
        initialToolCall: async () => {
          const current = authorization.current;
          if (current === undefined) throw new Error("agent_runtime_gateway_authorization_missing");
          return toolGateway.initialSelectedSkillCall({ run_id: current.runId, attempt_id: current.attemptId });
        },
        beforeRequest: qfoModelBoundary ?? (async (payload: JsonValue) => {
          const current = authorization.current;
          if (current === undefined) throw new Error("agent_runtime_gateway_authorization_missing");
          const projected = await toolGateway.projectMaterialPreparation({run_id: current.runId, attempt_id: current.attemptId}, payload);
          await toolGateway.prepareDefaultAgentModelRound({ run_id: current.runId, attempt_id: current.attemptId });
          return projected;
        }),
      }),
      ...(executionProfile?.controlledPublicationContractHash === undefined
        && executionProfile?.composableQfoEnabled !== true
        ? {}
        : { parallelToolCalls: false }),
    });
    const localTools = new DefaultAgentLocalTools(
      session,
      executionProfile?.toolSpecs ?? [],
      () => authorization.current,
      Date.now,
      async (name) => {
        const current = authorization.current;
        if (current === undefined) throw new Error('agent_tool_authorization_missing');
        await toolGateway.assertDefaultAgentToolAllowed({run_id: current.runId, attempt_id: current.attemptId}, name);
      },
    );
    const tools = [...localTools.tools, ...toolGateway.tools];
    const runtime: RuntimeSession = {
      runtimeProfile: resolvedProfile,
      ...(controlledPublicationContractHash === undefined ? {} : {
        controlledPublicationContractHash,
      }),
      ...(executionProfile?.composableQfoEnabled === true ? { composableQfoEnabled: true } : {}),
      session,
      authorization,
      toolGateway,
      adapter: await Phase2ManualDriveAdapter.create({
        session,
        models: gateway.models,
        model: gateway.model,
        tools,
        runtimeObserver: (runId, event) => this.observeRuntimeEvent(sessionId, runId, event),
        receiptReconciler: (invocationId: string, identity: { run_id: string; attempt_id: string }) =>
          toolGateway.reconcileInvocation(invocationId, identity),
        ...(policy.completionMode !== "host_finalizer" ? {} : {
          hostFinalizer: {
            finalizeAssistant: (
              identity: { run_id: string; attempt_id: string },
              candidateText: string,
            ) => toolGateway.finalizeDefaultAgentAssistant(identity, candidateText),
            persistedFinalization: (identity: { run_id: string; attempt_id: string }) =>
              toolGateway.getPersistedDefaultAgentFinalization(identity),
            verifyCompletion: (identity, finalization, entryId) =>
              toolGateway.verifyDefaultAgentCompletion(identity, finalization, entryId),
            terminalMessage: (finalization) => ({
              role: "assistant" as const,
              content: [{ type: "text" as const, text: finalization.final_text }],
              api: gateway.model.api,
              provider: gateway.model.provider,
              model: gateway.model.id,
              responseId: finalization.receipt_id,
              usage: {
                input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
                cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
              },
              stopReason: "stop" as const,
              timestamp: Date.now(),
            }),
            ...(executionProfile?.composableQfoEnabled === true
              ? {
                  resolveControlledBatchRejection: (
                    identity: { run_id: string; attempt_id: string },
                  ) => toolGateway.defaultAgentControlledBatchRecoveryPrompt(identity),
                  resolveReviewTruncation: (
                    identity: { run_id: string; attempt_id: string },
                  ) => toolGateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"),
                  resolveReviewFormat: (
                    identity: { run_id: string; attempt_id: string },
                  ) => toolGateway.defaultAgentReviewRecoveryPrompt(identity, "format"),
                }
              : {}),
          },
        }),
        systemPrompt: executionProfile?.systemPrompt ?? policy.systemPrompt,
        ...(![
          "default-agent-document-limited-explanation/v8",
          "default-agent-document-limited-explanation/v9",
          "default-agent-document-limited-explanation/v10",
          "default-agent-medical-document-evidence/v11",
          "default-agent-medical-document-structure-evidence/v12",
          "default-agent-medical-document-doctor-test/v13",
          "default-agent-medical-document-doctor-test/v14",
        ].includes(executionProfile?.controlledPublicationContractVersion ?? "")
          && executionProfile?.composableQfoEnabled !== true
          ? {}
          : {
              noToolTerminalRecovery: {
                resolveFollowUp: (
                  identity: { run_id: string; attempt_id: string },
                  candidateText: string,
                ) => toolGateway.defaultAgentNoToolRecoveryPrompt(identity, candidateText),
                ...(executionProfile?.composableQfoEnabled === true
                  ? { repeatable: true, maxRecoveries: 4 }
                  : {}),
              },
            }),
      }),
    };
    this.sessions.set(sessionId, runtime);
    return runtime;
  }

  async measureNextInput(runId: string, input: Record<string, unknown>): Promise<Record<string, unknown>> {
    this.requireIdentity(runId, "agent_runtime_run_id");
    const schema = quoteIdentifier(this.schema);
    // One MVCC snapshot binds the model basis, pending call, and assistant.
    // Do not acquire the session lease: the caller is its in-flight tool.
    const result = await this.pool.query<InputMeasurementSnapshot>(`
      SELECT op.session_id, op.run_id, op.attempt_id, op.terminal_outcome,
             fact.value AS fact, state.value AS state, assistant.id AS assistant_id, assistant.payload AS assistant,
             EXISTS (SELECT 1 FROM ${schema}.agent_entries done
                     WHERE done.session_id=op.session_id AND done.id=$3) AS result_committed
      FROM ${schema}.agent_operation_index op
      JOIN ${schema}.agent_registers fact ON fact.session_id=op.session_id
        AND fact.namespace='fact.custom' AND fact.register_key=$2
      JOIN ${schema}.agent_registers state ON state.session_id=op.session_id
        AND state.namespace='op.state' AND state.register_key=op.operation_id
      JOIN ${schema}.agent_entries assistant ON assistant.session_id=op.session_id
        AND assistant.id=state.value->'phase'->'batch'->>'assistantEntryId'
      WHERE op.run_id=$1
    `, [runId, `${MODEL_INPUT_BUDGET_FACT_PREFIX}${runId}`, input.invocation_id]);
    return measureControlledNextInput(runId, input, result.rows[0]);
  }

  private async operationByRun(runId: string): Promise<OperationRow | undefined> {
    this.requireIdentity(runId, "agent_runtime_run_id");
    const schema = quoteIdentifier(this.schema);
    const result = await this.pool.query<OperationRow>(`
      SELECT session_id, operation_id, run_id, attempt_id, prepare_request_id,
             prepare_request_hash, initial_grant_id, engine_state, terminal_outcome,
             snapshot, updated_seq
      FROM ${schema}.agent_operation_index
      WHERE run_id = $1
    `, [runId]);
    return result.rows[0];
  }

  private nextLiveEvent(
    runId: string,
    kind: RuntimeLiveEvent["kind"],
    payload: Record<string, unknown>,
  ): RuntimeLiveEvent {
    const liveSeq = (this.liveSeq.get(runId) ?? 0) + 1;
    this.liveSeq.set(runId, liveSeq);
    const event: RuntimeLiveEvent = {
      schema_version: "agent-runtime.v1",
      run_id: runId,
      live_seq: liveSeq,
      kind,
      payload,
    };
    const validation = validateContract("live-event.schema.json", event);
    if (!validation.valid) throw new Error("agent_runtime_live_event_invalid");
    const buffer = [...(this.liveEvents.get(runId) ?? []), event].slice(-1000);
    this.liveEvents.set(runId, buffer);
    return event;
  }

  private queueDurableEvent(
    sessionId: string,
    runId: string,
    eventType: string,
    payload: Record<string, unknown>,
  ): Promise<void> {
    const prior = this.durableEventChains.get(runId) ?? Promise.resolve();
    const next = prior.then(async () => {
      const schema = quoteIdentifier(this.schema);
      const client = await this.pool.connect();
      try {
        await client.query("BEGIN");
        const allocated = await client.query<{ cursor_epoch: string | number; seq: string | number }>(`
          UPDATE ${schema}.agent_sessions
             SET next_event_seq=next_event_seq+1
           WHERE session_id=$1
       RETURNING cursor_epoch,next_event_seq-1 AS seq
        `, [sessionId]);
        const cursor = allocated.rows[0];
        if (cursor === undefined) throw new Error("agent_runtime_session_not_found");
        const suffix = safeNumber(cursor.seq);
        await client.query(`
          INSERT INTO ${schema}.agent_events(
            session_id,cursor_epoch,seq,event_id,event_type,source_seq,payload
          ) VALUES ($1,$2,$3,$4,$5,0,$6::jsonb)
          ON CONFLICT (session_id,event_id) DO NOTHING
        `, [
          sessionId,
          safeNumber(cursor.cursor_epoch),
          suffix,
          `${runId}:${eventType}:${suffix}`,
          eventType,
          JSON.stringify({ run_id: runId, session_id: sessionId, ...payload }),
        ]);
        await client.query("COMMIT");
      } catch (error) {
        await client.query("ROLLBACK").catch(() => undefined);
        throw error;
      } finally {
        client.release();
      }
    });
    this.durableEventChains.set(runId, next);
    void next.finally(() => {
      if (this.durableEventChains.get(runId) === next) this.durableEventChains.delete(runId);
    }).catch(() => undefined);
    return next;
  }

  private async observeRuntimeEvent(
    sessionId: string,
    runId: string,
    event: Record<string, unknown>,
  ): Promise<void> {
    const type = String(event.type ?? "");
    const message = typeof event.message === "object" && event.message !== null
      ? event.message as Record<string, unknown>
      : undefined;
    if (type === "message_update") {
      const update = typeof event.event === "object" && event.event !== null
        ? event.event as Record<string, unknown>
        : undefined;
      if (update?.type === "text_delta" && typeof update.delta === "string" && update.delta.length > 0) {
        // Controlled-publication drafts are not user-visible content.  Only the
        // Host-finalized message may cross the live-event boundary.
        if (
          this.sessions.get(sessionId)?.controlledPublicationContractHash === undefined
          && this.sessions.get(sessionId)?.composableQfoEnabled !== true
        ) {
          this.nextLiveEvent(runId, "model_delta", { text: update.delta });
        }
      }
      return;
    }
    if (type === "message_start" && message?.role === "assistant") {
      await this.queueDurableEvent(sessionId, runId, "model.started", {});
      return;
    }
    if (type === "message_end" && message?.role === "assistant") {
      await this.queueDurableEvent(sessionId, runId, "model.completed", {});
      return;
    }
    if (type === "message_committed") {
      const entry = typeof event.entry === "object" && event.entry !== null
        ? event.entry as Record<string, unknown>
        : undefined;
      const committed = typeof entry?.message === "object" && entry.message !== null
        ? entry.message as Record<string, unknown>
        : undefined;
      const entryId = String(entry?.id ?? "");
      const role = String(committed?.role ?? "");
      if (entryId.length > 0 && role.length > 0) {
        await this.queueDurableEvent(sessionId, runId, "message.committed", {
          ref_id: `entry:${entryId}`,
          kind: role,
        });
      }
      if (role === "assistant" && Array.isArray(committed?.content)) {
        const text = committed.content.flatMap((item) => (
          typeof item === "object" && item !== null && !Array.isArray(item) &&
          (item as Record<string, unknown>).type === "text" &&
          typeof (item as Record<string, unknown>).text === "string"
            ? [String((item as Record<string, unknown>).text)]
            : []
        )).join("");
        if (text.length > 0) {
          this.nextLiveEvent(runId, "model_delta", { text, final: true, ref_id: `entry:${entryId}` });
        }
      }
      return;
    }
    if (type === "tool_start") {
      const toolName = String(event.toolName ?? "");
      this.nextLiveEvent(runId, "tool_progress", { tool_name: toolName, status: "running" });
      await this.queueDurableEvent(sessionId, runId, "tool.started", {
        tool_name: toolName,
        tool_call_id: String(event.toolCallId ?? ""),
      });
      return;
    }
    if (type === "tool_update") {
      this.nextLiveEvent(runId, "tool_progress", {
        tool_name: String(event.toolName ?? ""), status: "running",
      });
      return;
    }
    if (type === "tool_end") {
      const toolName = String(event.toolName ?? "");
      const succeeded = event.isError !== true;
      this.nextLiveEvent(runId, "tool_progress", {
        tool_name: toolName, status: succeeded ? "done" : "error",
      });
      await this.queueDurableEvent(sessionId, runId, "tool.completed", {
        tool_name: toolName,
        tool_call_id: String(event.toolCallId ?? ""),
        succeeded,
        ...(succeeded ? {} : { error_code: "agent_tool_failed" }),
      });
      return;
    }
    if (type === "run_suspend") {
      await this.queueDurableEvent(sessionId, runId, "run.suspended", {
        reason: String(event.reason ?? "unknown"),
      });
    }
  }

  private async requirePythonGatewayReady(
    mode: "full" | "recovery" | "receipt_only",
    runtimeProfile?: RuntimeProfile,
  ): Promise<void> {
    const readinessPath = mode === "recovery"
      ? "recovery-ready"
      : mode === "receipt_only"
        ? "receipt-recovery-ready"
        : "ready";
    const query = mode === "recovery"
      ? ""
      : `?runtime_profile=${encodeURIComponent(runtimeProfile ?? "")}`;
    const response = await fetch(`${this.config.pythonGatewayUrl ?? ""}/internal/agent-runtime/v1/${readinessPath}${query}`, {
      method: "GET",
      headers: { authorization: `Bearer ${this.config.pythonServiceToken ?? ""}` },
      signal: AbortSignal.timeout(5_000),
    });
    if (!response.ok) throw new Error("agent_runtime_python_gateway_not_ready");
    const value: unknown = await response.json();
    if (typeof value !== "object" || value === null || !("ready" in value) || value.ready !== true) {
      throw new Error("agent_runtime_python_gateway_not_ready");
    }
  }

  private async resolveExecutionProfile(
    sessionId: string,
    purpose: "materialize_or_run" | "cancel_or_rebuild",
  ): Promise<ExecutionProfile> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    const response = await fetch(
      `${this.config.pythonGatewayUrl ?? ""}/internal/agent-runtime/v1/sessions/${encodeURIComponent(sessionId)}/execution-profile`,
      {
        headers: { authorization: `Bearer ${this.config.pythonServiceToken ?? ""}` },
        signal: AbortSignal.timeout(5_000),
      },
    );
    if (response.status === 404) throw new Error("agent_runtime_session_binding_not_found");
    if (!response.ok) throw new Error("agent_runtime_execution_profile_unavailable");
    const raw: unknown = await response.json();
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
      throw new Error("agent_runtime_execution_profile_invalid");
    }
    const value = raw as Record<string, unknown>;
    const runtimeProfile = parseRuntimeProfile(value.runtime_profile);
    const bindingState = value.binding_state;
    if (!["provisioning", "active", "failed", "revoked"].includes(String(bindingState))) {
      throw new Error("agent_runtime_binding_state_invalid");
    }
    if (value.session_id !== sessionId) throw new Error("agent_runtime_execution_profile_mismatch");
    if (purpose === "materialize_or_run" && !["provisioning", "active"].includes(String(bindingState))) {
      throw new Error("agent_runtime_session_binding_inactive");
    }
    const toolSpecs = runtimeProfile === "default_agent_v1"
      ? this.parseExecutionToolSpecs(value.tool_specs)
      : [];
    const systemPrompt = runtimeProfile === "default_agent_v1"
      ? String(value.system_prompt ?? "")
      : undefined;
    const controlledPublicationContractHash = value.controlled_publication_contract_hash == null
      ? undefined
      : String(value.controlled_publication_contract_hash);
    if (
      controlledPublicationContractHash !== undefined &&
      !/^[0-9a-f]{64}$/.test(controlledPublicationContractHash)
    ) throw new Error("agent_runtime_controlled_contract_hash_invalid");
    if (controlledPublicationContractHash !== undefined && systemPrompt?.length === 0) {
      throw new Error("agent_runtime_system_prompt_invalid");
    }
    const controlledPublicationContractVersion = value.controlled_publication_contract_version == null
      ? undefined
      : String(value.controlled_publication_contract_version);
    if (
      controlledPublicationContractHash !== undefined &&
      !(
        /^default-agent-document-(?:excerpt|bounded-reading|limited-explanation)\/v(?:[1-9]|10)$/.test(
          controlledPublicationContractVersion ?? "",
        ) || [
          "default-agent-medical-document-evidence/v11",
          "default-agent-medical-document-structure-evidence/v12",
          "default-agent-medical-document-doctor-test/v13",
          "default-agent-medical-document-doctor-test/v14",
        ].includes(controlledPublicationContractVersion ?? "")
      )
    ) throw new Error("agent_runtime_controlled_contract_version_invalid");
    const composableQfoEnabled = value.composable_qfo_enabled === true;
    if (value.composable_qfo_enabled != null && typeof value.composable_qfo_enabled !== "boolean") {
      throw new Error("agent_runtime_composable_qfo_flag_invalid");
    }
    return {
      sessionId,
      runtimeProfile,
      bindingState: bindingState as ExecutionProfile["bindingState"],
      toolSpecs,
      ...(systemPrompt === undefined || systemPrompt.length === 0 ? {} : { systemPrompt }),
      ...(controlledPublicationContractHash === undefined ? {} : {
        controlledPublicationContractHash,
      }),
      ...(controlledPublicationContractVersion === undefined ? {} : {
        controlledPublicationContractVersion,
      }),
      ...(composableQfoEnabled ? { composableQfoEnabled: true } : {}),
    };
  }

  private parseExecutionToolSpecs(value: unknown): ExecutionToolSpec[] {
    if (!Array.isArray(value) || value.length === 0) throw new Error("agent_runtime_tool_specs_invalid");
    const names = new Set<string>();
    return value.map((raw) => {
      if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
        throw new Error("agent_runtime_tool_specs_invalid");
      }
      const item = raw as Record<string, unknown>;
      const name = String(item.name ?? "");
      if (name.length === 0 || names.has(name)) throw new Error("agent_runtime_tool_specs_invalid");
      names.add(name);
      if (
        typeof item.label !== "string" || typeof item.description !== "string" ||
        typeof item.parameters !== "object" || item.parameters === null || Array.isArray(item.parameters) ||
        !["node", "python"].includes(String(item.owner)) ||
        !["immediate", "async_job"].includes(String(item.execution_mode)) ||
        !Number.isSafeInteger(item.timeout_ms) || Number(item.timeout_ms) < 1 || Number(item.timeout_ms) > (name === "run_skill" ? 7_320_000 : 1_800_000) ||
        !["safe", "never"].includes(String(item.replay_policy)) ||
        !["read", "draft_write", "artifact_write", "external_write"].includes(String(item.max_effect))
      ) throw new Error("agent_runtime_tool_specs_invalid");
      return {
        name, label: item.label, description: item.description,
        parameters: item.parameters as Record<string, unknown>, owner: item.owner as ExecutionToolSpec["owner"],
        execution_mode: item.execution_mode as ExecutionToolSpec["execution_mode"],
        timeout_ms: Number(item.timeout_ms), replay_policy: item.replay_policy as ExecutionToolSpec["replay_policy"],
        max_effect: item.max_effect as ExecutionToolSpec["max_effect"],
      };
    });
  }

  private requireIdentity(value: string, field: string): void {
    if (value.length === 0 || value.length > 128) throw new Error(`${field}_invalid`);
  }
}
