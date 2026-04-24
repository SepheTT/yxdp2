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
};

export type RunProgressByToolCall = Record<string, RunProgressState>;

export function getLatestRunProgressEvent(
  runProgress?: RunProgressState | null,
): RunProgressEvent | null {
  if (!runProgress || runProgress.events.length === 0) {
    return null;
  }
  return runProgress.events[runProgress.events.length - 1] ?? null;
}

export function isTerminalRunProgressState(
  runProgress?: RunProgressState | null,
): boolean {
  if (!runProgress) {
    return false;
  }
  const latest = getLatestRunProgressEvent(runProgress);
  const status = runProgress.status || latest?.status || "";
  return ["done", "error", "success", "failed", "cancelled"].includes(status);
}

export function mergeRunProgressState(
  current: RunProgressState | undefined,
  incoming: {
    runId: string;
    status?: string;
    events: RunProgressEvent[];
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
  const latest = merged.length > 0 ? merged[merged.length - 1] : null;

  return {
    runId: incoming.runId || current?.runId || "",
    status: incoming.status || latest?.status || current?.status,
    events: merged,
  };
}

export function mergeRunProgressByToolCall(
  current: RunProgressByToolCall,
  toolCallId: string,
  incoming: {
    runId: string;
    status?: string;
    events: RunProgressEvent[];
  },
): RunProgressByToolCall {
  return {
    ...current,
    [toolCallId]: mergeRunProgressState(current[toolCallId], incoming),
  };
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
