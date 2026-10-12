import { parsePiChatActivity, type PiChatActivity } from "@/lib/pi-chat-activity";

export type RunProgressEvent = {
  seq: number;
  event_type: string;
  status: string;
  label: string;
  detail?: string;
  created_at?: string;
  payload?: Record<string, unknown>;
};

export type RunProgressState = {
  runId: string;
  status?: string;
  events: RunProgressEvent[];
  /** ISO 8601 timestamp of last heartbeat UPDATE (null when absent). */
  last_heartbeat_at?: string | null;
  activity?: PiChatActivity;
};

export type RunProgressByToolCall = Record<string, RunProgressState>;

/** Phase copy shown while the model is between tool calls. */
export const RUN_PHASE_THINKING_COPY = "正在思考…";

/**
 * Legacy persisted events labelled the internal LLM round ("第 3 轮",
 * "第 3 轮思考中"). Chat now shows a run phase instead, so those labels are
 * rewritten on read; the round itself still lives in payload.round/iteration.
 */
const ROUND_COUNTER_COPY = /^第\s*\d+\s*轮(?:思考中)?$/;

export function isRoundCounterCopy(value: unknown): boolean {
  return typeof value === "string" && ROUND_COUNTER_COPY.test(value.trim());
}

export type ProtocolIncidentKind = "error" | "recovered" | "exhausted";
export type ProtocolIncidentOutcome = "recovered" | "unrecovered";

export type ProtocolIncidentMarker = {
  incidentId: string;
  kind: ProtocolIncidentKind;
};

export type ProtocolIncidentLedger = {
  outcomeById: Record<string, ProtocolIncidentOutcome>;
  /** True once at least one incident carried an id (legacy runs carry none). */
  identified: boolean;
  /**
   * True when a protocol record was recognised by kind but carried no id, so it
   * cannot be paired with a recovery. Such a record counts as unrecovered.
   */
  hasUnidentifiedProtocol: boolean;
  hasUnrecovered: boolean;
  allRecovered: boolean;
};

const PROTOCOL_INCIDENT_KINDS: Record<string, ProtocolIncidentKind> = {
  tool_call_protocol_error: "error",
  protocol_error: "error",
  tool_call_protocol_retry: "error",
  tool_call_protocol_recovered: "recovered",
  tool_call_protocol_exhausted: "exhausted",
};

function incidentIdOf(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function protocolKindOf(kindKey: unknown): ProtocolIncidentKind | undefined {
  return typeof kindKey === "string" ? PROTOCOL_INCIDENT_KINDS[kindKey.trim()] : undefined;
}

function marker(kindKey: unknown, incidentIdValue: unknown): ProtocolIncidentMarker | null {
  const kind = protocolKindOf(kindKey);
  const incidentId = incidentIdOf(incidentIdValue);
  if (!kind || !incidentId) return null;
  return { incidentId, kind };
}

/** A protocol record recognised by kind but carrying no reconcilable id. */
function isUnidentifiedProtocol(kindKey: unknown, incidentIdValue: unknown): boolean {
  return Boolean(protocolKindOf(kindKey)) && !incidentIdOf(incidentIdValue);
}

function eventIncidentId(event: RunProgressEvent): unknown {
  const payload = event.payload && typeof event.payload === "object" ? event.payload : {};
  return (payload as Record<string, unknown>).protocol_incident_id;
}

export function protocolIncidentMarkerFromEvent(event: RunProgressEvent): ProtocolIncidentMarker | null {
  return marker(event.event_type, eventIncidentId(event));
}

export function protocolIncidentMarkerFromTraceStep(
  step: Record<string, unknown>,
): ProtocolIncidentMarker | null {
  return marker(step.tool, step.protocol_incident_id);
}

/**
 * Reconcile protocol-error recovery cycles by their backend-issued id.
 *
 * A cycle is recovered only when a `tool_call_protocol_recovered` record with
 * the same id exists; `exhausted`, or an error with no recovery, stays
 * unrecovered. A protocol record with no id at all (historical runs) cannot be
 * paired with anything, so it is tracked separately as unrecovered — it must not
 * be silenced by an unrelated recovered incident in the same run.
 */
export function buildProtocolIncidentLedger(sources: {
  events?: RunProgressEvent[];
  traceSteps?: Record<string, unknown>[];
}): ProtocolIncidentLedger {
  const kinds: [unknown, unknown][] = [
    ...(sources.events ?? []).map(
      (event): [unknown, unknown] => [event.event_type, eventIncidentId(event)],
    ),
    ...(sources.traceSteps ?? []).map(
      (step): [unknown, unknown] => [step.tool, step.protocol_incident_id],
    ),
  ];

  const kindsById: Record<string, ProtocolIncidentKind[]> = {};
  let hasUnidentifiedProtocol = false;
  for (const [kindKey, incidentIdValue] of kinds) {
    const item = marker(kindKey, incidentIdValue);
    if (!item) {
      hasUnidentifiedProtocol = hasUnidentifiedProtocol || isUnidentifiedProtocol(kindKey, incidentIdValue);
      continue;
    }
    kindsById[item.incidentId] = [...(kindsById[item.incidentId] ?? []), item.kind];
  }
  const outcomeById: Record<string, ProtocolIncidentOutcome> = {};
  for (const [incidentId, incidentKinds] of Object.entries(kindsById)) {
    // Exhausted always wins: a cycle that ran out of retries is not recovered.
    outcomeById[incidentId] = incidentKinds.includes("recovered") && !incidentKinds.includes("exhausted")
      ? "recovered"
      : "unrecovered";
  }

  const outcomes = Object.values(outcomeById);
  return {
    outcomeById,
    identified: outcomes.length > 0,
    hasUnidentifiedProtocol,
    hasUnrecovered: hasUnidentifiedProtocol || outcomes.some((outcome) => outcome === "unrecovered"),
    allRecovered:
      !hasUnidentifiedProtocol
      && outcomes.length > 0
      && outcomes.every((outcome) => outcome === "recovered"),
  };
}

export function isRecoveredProtocolMarker(
  found: ProtocolIncidentMarker | null,
  ledger: ProtocolIncidentLedger,
): boolean {
  if (!found) return false;
  return ledger.outcomeById[found.incidentId] === "recovered";
}

export function getLatestRunProgressEvent(
  runProgress?: RunProgressState | null,
): RunProgressEvent | null {
  if (!runProgress || runProgress.events.length === 0) {
    return null;
  }
  return runProgress.events[runProgress.events.length - 1] ?? null;
}

function runStatusFromEvents(events: RunProgressEvent[]): string | undefined {
  // A step's error/done is not the lifecycle of the run that owns that step.
  const lifecycle = [...events].reverse().find((event) =>
    ["started", "completed", "complete", "skill_succeeded", "failed", "blocked", "cancelled"].includes(event.event_type),
  );
  return lifecycle?.status || (events.length > 0 ? "running" : undefined);
}

export function isTerminalRunProgressState(
  runProgress?: RunProgressState | null,
): boolean {
  if (!runProgress) {
    return false;
  }
  const status = runProgress.status || runStatusFromEvents(runProgress.events) || "";
  return ["done", "error", "success", "failed", "cancelled"].includes(status);
}

export function mergeRunProgressState(
  current: RunProgressState | undefined,
  incoming: {
    runId: string;
    status?: string;
    events: RunProgressEvent[];
    activity?: unknown;
    last_heartbeat_at?: string | null;
  },
): RunProgressState {
  const seen = new Set<number>((current?.events || []).map((event) => event.seq));
  const merged = [...(current?.events || [])];

  for (const event of incoming.events || []) {
    if (seen.has(event.seq)) {
      continue;
    }
    merged.push(event);
    seen.add(event.seq);
  }

  merged.sort((a, b) => a.seq - b.seq);

  const parsedActivity = parsePiChatActivity(incoming.activity);
  const currentActivity = current?.activity;
  const nextActivity = parsedActivity && (
    !currentActivity
    || parsedActivity.snapshot_seq > currentActivity.snapshot_seq
    || (
      parsedActivity.snapshot_seq === currentActivity.snapshot_seq
      && parsedActivity.revision !== currentActivity.revision
    )
  )
    ? parsedActivity
    : currentActivity;
  const currentHeartbeat = current?.last_heartbeat_at;
  const incomingHeartbeat = incoming.last_heartbeat_at;
  const nextHeartbeat = (() => {
    if (incomingHeartbeat === undefined) return currentHeartbeat;
    if (incomingHeartbeat === null) return currentHeartbeat ?? null;
    if (!currentHeartbeat) return incomingHeartbeat;
    const currentTime = Date.parse(currentHeartbeat);
    const incomingTime = Date.parse(incomingHeartbeat);
    if (Number.isNaN(currentTime) || Number.isNaN(incomingTime)) return currentHeartbeat;
    return incomingTime >= currentTime ? incomingHeartbeat : currentHeartbeat;
  })();

  return {
    runId: incoming.runId || current?.runId || "",
    // For Pi, Python's activity projection owns product terminal truth.  A
    // generic Node event or stale turn row must not relabel failed Completion
    // as success (or keep a restored terminal turn looking active).
    status: nextActivity?.run_status || incoming.status || runStatusFromEvents(merged) || current?.status,
    events: merged,
    last_heartbeat_at: nextHeartbeat,
    ...(nextActivity ? { activity: nextActivity } : {}),
  };
}

export function mergeRunProgressByToolCall(
  current: RunProgressByToolCall,
  toolCallId: string,
  incoming: {
    runId: string;
    status?: string;
    events: RunProgressEvent[];
    activity?: unknown;
    last_heartbeat_at?: string | null;
  },
): RunProgressByToolCall {
  return {
    ...current,
    [toolCallId]: mergeRunProgressState(current[toolCallId], incoming),
  };
}

/**
 * Rebuild history/bootstrap progress through the same strict boundary used by
 * live SSE.  In particular, never trust a server-provided `activity` object
 * merely because it arrived in the typed page response.
 */
export function normalizeRunProgressByToolCall(value: unknown): RunProgressByToolCall {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const normalized: RunProgressByToolCall = {};
  for (const [toolCallId, candidate] of Object.entries(value as Record<string, unknown>)) {
    if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) continue;
    const raw = candidate as Record<string, unknown>;
    const runId = typeof raw.runId === "string" ? raw.runId.trim() : "";
    if (!toolCallId.trim() || !runId || !Array.isArray(raw.events)) continue;
    normalized[toolCallId] = mergeRunProgressState(undefined, {
      runId,
      status: typeof raw.status === "string" ? raw.status : undefined,
      events: raw.events as RunProgressEvent[],
      activity: raw.activity,
      last_heartbeat_at: typeof raw.last_heartbeat_at === "string" || raw.last_heartbeat_at === null
        ? raw.last_heartbeat_at
        : undefined,
    });
  }
  return normalized;
}

function getRunProgressSortKey(runProgress: RunProgressState): number {
  const latest = getLatestRunProgressEvent(runProgress);
  return latest?.seq ?? 0;
}

/**
 * A tool invocation is "complete" if any of the following is true:
 *   1. The SSE stream delivered a result payload (inv.state === "result"), OR
 *   2. The chat was stopped while this tool was mid-flight in THIS session, OR
 *   3. The DB-side run has reached a terminal status — critical on refresh
 *      when wasRunning is reset but runProgressByToolCall still shows the
 *      cancelled/failed state.
 *
 * Why all three: (1) is the happy path; (2) covers mid-run Stop where the
 * tool_result hasn't persisted yet; (3) covers hydrate from DB where neither
 * of the runtime signals is available.
 */
export function isToolInvocationComplete(params: {
  invocationState: string;
  chatStopped: boolean;
  wasRunning: boolean;
  runProgress?: RunProgressState | null;
}): boolean {
  if (params.invocationState === "result") return true;
  if (params.chatStopped && params.wasRunning) return true;
  const status = params.runProgress?.status;
  if (status === "success" || status === "failed" || status === "cancelled") {
    return true;
  }
  return false;
}

export function pickLatestActiveRunProgress(
  runProgressByToolCall: RunProgressByToolCall,
): { toolCallId: string; runProgress: RunProgressState } | null {
  const activeEntries = Object.entries(runProgressByToolCall).filter(([, runProgress]) => !isTerminalRunProgressState(runProgress));
  if (activeEntries.length === 0) {
    return null;
  }

  activeEntries.sort(([, left], [, right]) => getRunProgressSortKey(right) - getRunProgressSortKey(left));
  const [toolCallId, runProgress] = activeEntries[0];
  return { toolCallId, runProgress };
}
