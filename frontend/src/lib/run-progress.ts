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
