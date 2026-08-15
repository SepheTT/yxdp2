import type { CommittedWrite, JsonValue } from "@earendil-works/pi-agent-core";

import type {
  PostgresProjection,
  ProjectionCommitContext,
  ProjectionMutation,
  ProjectionSnapshot,
} from "../postgres/types.js";
import { validateContract } from "../contracts.js";

const RUN_BINDING = "yxdp.run-binding.v1";
const RUN_TERMINAL = "yxdp.run-terminal.v1";

function record(value: unknown): Record<string, unknown> | undefined {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function payloadFromWrite(write: CommittedWrite): { type: string; data: Record<string, unknown>; sourceSeq: number } | undefined {
  if (write.kind === "entry" && write.type === "custom" && (write.customType === RUN_BINDING || write.customType === RUN_TERMINAL)) {
    const data = record(write.data);
    if (data !== undefined) return { type: write.customType, data, sourceSeq: write.seq };
  }
  if (write.kind === "register" && write.op === "set" && write.namespace === "pending.entry") {
    const pending = record(write.value);
    if (pending?.type !== "custom" || (pending.customType !== RUN_BINDING && pending.customType !== RUN_TERMINAL)) return undefined;
    const data = record(pending.payload);
    if (data !== undefined) return { type: String(pending.customType), data, sourceSeq: write.seq };
  }
  return undefined;
}

function bindingMutations(
  data: Record<string, unknown>,
  sourceSeq: number,
  eventType: string,
  sessionId: string,
): ProjectionMutation[] {
  const validation = validateContract("run-binding-entry.schema.json", data);
  if (!validation.valid) throw new Error(`agent_runtime_projection_binding_invalid:${validation.errors.join("|")}`);
  const runId = String(data.run_id);
  const operationId = String(data.operation_id);
  return [
    {
      kind: "operation.upsert",
      operationId,
      updatedSeq: sourceSeq,
      snapshot: data as JsonValue,
      runId,
      lane: "main",
      attemptId: String(data.attempt_id),
      prepareRequestId: String(data.prepare_request_id),
      prepareRequestHash: String(data.prepare_request_hash),
      initialGrantId: String(data.initial_grant_id),
      engineState: "prepared",
    },
    {
      kind: "event.append",
      eventId: `${runId}:${eventType}`,
      eventType,
      sourceSeq,
      payload: { run_id: runId, session_id: sessionId, attempt_id: String(data.attempt_id), status: "prepared" },
    },
  ];
}

function terminalMutations(
  data: Record<string, unknown>,
  sourceSeq: number,
  eventType: string,
  sessionId: string,
): ProjectionMutation[] {
  const validation = validateContract("run-terminal-entry.schema.json", data);
  if (!validation.valid) throw new Error(`agent_runtime_projection_terminal_invalid:${validation.errors.join("|")}`);
  const runId = String(data.run_id);
  const operationId = String(data.operation_id);
  const terminalOutcome = String(data.terminal_outcome);
  return [
    {
      kind: "operation.upsert",
      operationId,
      updatedSeq: sourceSeq,
      snapshot: data as JsonValue,
      runId,
      lane: "main",
      attemptId: String(data.attempt_id),
      engineState: "terminal",
      terminalOutcome,
    },
    {
      kind: "event.append",
      eventId: `${runId}:${eventType}:${terminalOutcome}`,
      eventType,
      sourceSeq,
      payload: terminalOutcome === "cancelled"
        ? {
            run_id: runId,
            session_id: sessionId,
            attempt_id: String(data.attempt_id),
            cancelled_with_committed_effect: data.cancelled_with_committed_effect === true,
            committed_tool_receipt_refs: data.committed_tool_receipt_refs as JsonValue,
            business_refs: data.business_refs as JsonValue,
          }
        : {
            run_id: runId,
            session_id: sessionId,
            attempt_id: String(data.attempt_id),
            status: terminalOutcome,
          },
    },
  ];
}

function runFactMutations(
  runId: string,
  fact: Record<string, unknown>,
  sourceSeq: number,
  snapshot: boolean,
  sessionId: string,
): ProjectionMutation[] {
  const operationId = String(fact.operation_id ?? "");
  const attemptId = String(fact.attempt_id ?? "");
  if (operationId.length === 0 || attemptId.length === 0) {
    throw new Error("agent_runtime_projection_active_fact_identity_missing");
  }
  const authorizationState = String(fact.authorization_state ?? "");
  const engineState = authorizationState === "active" ? "running" : authorizationState;
  const eventType = snapshot
    ? "run.snapshot"
    : authorizationState === "active"
      ? "run.started"
      : authorizationState === "suspended_manual"
        ? "run.suspended"
        : "run.waiting";
  return [
    {
      kind: "operation.upsert",
      operationId,
      updatedSeq: sourceSeq,
      snapshot: fact as JsonValue,
      runId,
      lane: "main",
      attemptId,
      engineState,
    },
    {
      kind: "event.append",
      eventId: snapshot ? `${runId}:run.snapshot:${engineState}` : `${runId}:${eventType}:${sourceSeq}`,
      eventType,
      sourceSeq,
      payload: { run_id: runId, session_id: sessionId, attempt_id: attemptId, status: engineState },
    },
  ];
}

function terminalEventType(outcome: string): string {
  if (outcome === "succeeded") return "run.completed";
  if (outcome === "cancelled") return "run.cancelled";
  return "run.failed";
}

function projectPayload(
  type: string,
  data: Record<string, unknown>,
  seq: number,
  sessionId: string,
  snapshot = false,
): ProjectionMutation[] {
  if (type === RUN_BINDING) return bindingMutations(data, seq, snapshot ? "run.snapshot" : "run.accepted", sessionId);
  return terminalMutations(
    data,
    seq,
    snapshot ? "run.snapshot" : terminalEventType(String(data.terminal_outcome)),
    sessionId,
  );
}

export class YxdpRunProjection implements PostgresProjection {
  readonly name = "yxdp.run-projection.v1";

  projectCommit(context: ProjectionCommitContext): readonly ProjectionMutation[] {
    const result: ProjectionMutation[] = [];
    for (const write of context.writes) {
      const payload = payloadFromWrite(write);
      if (payload !== undefined) result.push(...projectPayload(payload.type, payload.data, payload.sourceSeq, context.sessionId));
      if (
        write.kind === "register" &&
        write.op === "set" &&
        write.namespace === "fact.custom" &&
        write.key.startsWith("yxdp.run/")
      ) {
        const fact = record(write.value);
        const runId = write.key.slice("yxdp.run/".length);
        if (
          fact !== undefined &&
          ["active", "waiting_authorization", "suspended_manual"].includes(String(fact.authorization_state ?? ""))
        ) {
          result.push(...runFactMutations(runId, fact, write.seq, false, context.sessionId));
        }
      }
    }
    return result;
  }

  rebuild(snapshot: ProjectionSnapshot): readonly ProjectionMutation[] {
    const bindings = new Map<string, { data: Record<string, unknown>; seq: number }>();
    const terminals = new Map<string, { data: Record<string, unknown>; seq: number }>();
    const activeFacts = new Map<string, { data: Record<string, unknown>; seq: number }>();
    for (const entry of snapshot.entries) {
      if (entry.type !== "custom" || (entry.customType !== RUN_BINDING && entry.customType !== RUN_TERMINAL)) continue;
      const data = record(entry.data);
      const runId = String(data?.run_id ?? "");
      if (data === undefined || runId.length === 0) continue;
      (entry.customType === RUN_BINDING ? bindings : terminals).set(runId, { data, seq: entry.seq });
    }
    for (const register of snapshot.registers) {
      if (register.namespace === "fact.custom" && register.key.startsWith("yxdp.run/")) {
        const fact = record(register.value);
        if (
          fact !== undefined &&
          ["active", "waiting_authorization", "suspended_manual"].includes(String(fact.authorization_state ?? ""))
        ) {
          activeFacts.set(register.key.slice("yxdp.run/".length), { data: fact, seq: register.seq });
        }
      }
      if (register.namespace !== "pending.entry") continue;
      const pending = record(register.value);
      const data = record(pending?.payload);
      const runId = String(data?.run_id ?? "");
      if (data === undefined || runId.length === 0) continue;
      if (pending?.customType === RUN_BINDING) bindings.set(runId, { data, seq: register.seq });
      if (pending?.customType === RUN_TERMINAL) terminals.set(runId, { data, seq: register.seq });
    }
    const result: ProjectionMutation[] = [];
    for (const [runId, binding] of bindings) {
      const terminal = terminals.get(runId);
      result.push(...projectPayload(RUN_BINDING, binding.data, binding.seq, snapshot.sessionId, true));
      const active = activeFacts.get(runId);
      if (active !== undefined && terminal === undefined) {
        result.push(...runFactMutations(runId, active.data, active.seq, true, snapshot.sessionId));
      }
      if (terminal !== undefined) {
        result.push(...projectPayload(RUN_TERMINAL, terminal.data, terminal.seq, snapshot.sessionId, true));
      }
    }
    return result;
  }
}
