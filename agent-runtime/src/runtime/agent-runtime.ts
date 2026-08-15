import { Pool } from "pg";
import type { Session } from "@earendil-works/pi-agent-core";

import type { RuntimeConfig } from "../config.js";
import { PostgresSessionRepository } from "../postgres/session-repo.js";
import type { PostgresSessionMetadata } from "../postgres/types.js";
import { quoteIdentifier } from "../postgres/migrations.js";
import { canonicalDomainHash } from "../contracts.js";
import {
  createYxdpPythonGateway,
  type GatewayAuthorization,
} from "../providers/yxdp-python-gateway.js";
import { YxdpPythonToolGateway } from "../providers/yxdp-python-tool-gateway.js";
import { YxdpRunProjection } from "./event-projector.js";
import {
  parseRuntimeProfile,
  runtimeProfilePolicy,
  type RuntimeProfile,
} from "./runtime-profile.js";
import {
  Phase2ManualDriveAdapter,
  type Phase2PreparedRun,
  type Phase2RunPrepareBody,
} from "./manual-drive-adapter.js";

interface RuntimeSession {
  runtimeProfile: RuntimeProfile;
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
  promise: Promise<RuntimeSession>;
}

interface ExecutionProfile {
  sessionId: string;
  runtimeProfile: RuntimeProfile;
  bindingState: "provisioning" | "active" | "failed" | "revoked";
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
  private readonly schema: string;
  private closed = false;

  constructor(private readonly config: RuntimeConfig) {
    if (!config.enabled || config.pgDsn === undefined) throw new Error("agent_runtime_not_enabled");
    this.schema = config.pgSchema;
    this.pool = new Pool({ connectionString: config.pgDsn, max: config.pgPoolMax });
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
    await this.requirePythonGatewayReady("recovery");
  }

  async createSession(sessionId: string): Promise<{ session_id: string; engine_state: "ready" }> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    const profile = await this.resolveExecutionProfile(sessionId, "materialize_or_run");
    await this.ensureSession(sessionId, true, profile.runtimeProfile);
    return { session_id: sessionId, engine_state: "ready" };
  }

  async lookupSession(sessionId: string): Promise<{ session_id: string; engine_state: "ready" }> {
    this.requireIdentity(sessionId, "agent_runtime_session_id");
    const metadata = (await this.repository.list()).find((item) => item.id === sessionId);
    if (metadata === undefined) throw new Error("agent_runtime_session_not_found");
    return { session_id: sessionId, engine_state: "ready" };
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
    const runtime = await this.ensureSession(body.session_id, false, profile.runtimeProfile);
    const prepared = await runtime.adapter.prepare({ body, grantExpiresAt });
    return prepared;
  }

  async lookupRun(runId: string): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
    const prepared = preparedFromRow(row);
    return {
      ...prepared,
      engine_state: row.engine_state ?? "unknown",
      terminal_outcome: row.terminal_outcome,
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
    const runtime = await this.ensureSession(prepared.session_id, false, profile.runtimeProfile);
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
    };
    if (!receiptOnlyReconciliation) {
      await runtime.adapter.activateGrant(prepared.operation_id, grantId, grantExpiresAt);
    }
    if (!this.drives.has(runId)) {
      const drive = runtime.adapter.drivePrepared(prepared.operation_id, pollDeferred)
        .then(() => undefined)
        .finally(() => {
          runtime.authorization.current = undefined;
          this.drives.delete(runId);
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
    if (cached !== undefined && cached.runtimeProfile !== profile.runtimeProfile) {
      throw new Error("agent_runtime_profile_mismatch");
    }
    if (cached === undefined && ["failed", "revoked"].includes(profile.bindingState)) {
      return { run_id: runId, cancel_requested: false, no_active_drive: true };
    }
    const runtime = cached ?? await this.ensureSession(row.session_id, false, profile.runtimeProfile);
    await runtime.adapter.abort();
    return { run_id: runId, cancel_requested: true };
  }

  async events(runId: string, afterSeq: number): Promise<Record<string, unknown>> {
    const row = await this.operationByRun(runId);
    if (row === undefined) throw new Error("agent_runtime_run_not_found");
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
    await Promise.allSettled([
      ...[...this.prepares.values()].map((entry) => entry.promise),
      ...[...this.sessionInitializations.values()].map((entry) => entry.promise),
    ]);
    await Promise.allSettled([...this.drives.values()]);
    await Promise.all([...this.sessions.values()].map((runtime) => runtime.adapter.close()));
    await this.repository.close();
    await this.pool.end();
  }

  private async ensureSession(
    sessionId: string,
    create: boolean,
    resolvedProfile: RuntimeProfile,
  ): Promise<RuntimeSession> {
    const existing = this.sessions.get(sessionId);
    if (existing !== undefined) {
      if (existing.runtimeProfile !== resolvedProfile) throw new Error("agent_runtime_profile_mismatch");
      return existing;
    }
    const inFlight = this.sessionInitializations.get(sessionId);
    if (inFlight !== undefined) {
      if (inFlight.runtimeProfile !== resolvedProfile) throw new Error("agent_runtime_profile_mismatch");
      try {
        return await inFlight.promise;
      } catch (error) {
        if (create && !inFlight.create) {
          if (this.sessionInitializations.get(sessionId) === inFlight) {
            this.sessionInitializations.delete(sessionId);
          }
          return this.ensureSession(sessionId, true, resolvedProfile);
        }
        throw error;
      }
    }
    const promise = this.initializeSession(sessionId, create, resolvedProfile);
    const entry: InFlightSession = { create, runtimeProfile: resolvedProfile, promise };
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
    const gateway = createYxdpPythonGateway({
      baseUrl: this.config.pythonGatewayUrl ?? "",
      serviceToken: this.config.pythonServiceToken ?? "",
      authorization: () => authorization.current,
    });
    const toolGateway = new YxdpPythonToolGateway({
      baseUrl: this.config.pythonGatewayUrl ?? "",
      serviceToken: this.config.pythonServiceToken ?? "",
      authorization: () => authorization.current,
      session,
      policy,
    });
    const runtime: RuntimeSession = {
      runtimeProfile: resolvedProfile,
      session,
      authorization,
      toolGateway,
      adapter: await Phase2ManualDriveAdapter.create({
        session,
        models: gateway.models,
        model: gateway.model,
        tools: toolGateway.tools,
        receiptReconciler: (invocationId: string, identity: { run_id: string; attempt_id: string }) =>
          toolGateway.reconcileInvocation(invocationId, identity),
        systemPrompt: policy.systemPrompt,
      }),
    };
    this.sessions.set(sessionId, runtime);
    return runtime;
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
    return {
      sessionId,
      runtimeProfile,
      bindingState: bindingState as ExecutionProfile["bindingState"],
    };
  }

  private requireIdentity(value: string, field: string): void {
    if (value.length === 0 || value.length > 128) throw new Error(`${field}_invalid`);
  }
}
