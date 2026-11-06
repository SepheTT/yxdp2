export const PI_CHAT_ACTIVITY_VERSION = "pi_chat_activity/v1" as const;

export type PiChatActivityStatus = "running" | "success" | "degraded" | "failed" | "cancelled";
/** "skipped": a host rule refused the step before it ran; its summary says why. */
export type PiChatActivityActionStatus = PiChatActivityStatus | "skipped" | "no_match";

export type PiChatActivityAction = {
  action_id: string;
  kind: "knowledge_search" | "skill_call" | "file_work" | "artifact_work" | "web_lookup" | "other_tool" | "finalization";
  title: string;
  summary?: string;
  status: PiChatActivityActionStatus;
  started_at?: string | null;
  completed_at?: string | null;
  duration_ms?: number;
};

export type PiChatActivity = {
  contract_version: typeof PI_CHAT_ACTIVITY_VERSION;
  snapshot_seq: number;
  revision: string;
  run_status: PiChatActivityStatus;
  started_at?: string | null;
  updated_at?: string | null;
  duration_ms?: number;
  actions: PiChatActivityAction[];
  summary: {
    tool_calls: number;
    adopted_documents: number;
    verification: "pending" | "passed" | "failed" | "not_completed";
    omitted_actions?: number;
  };
  admin?: {
    run_id: string;
    finalization_receipt_id?: string | null;
    completion_receipt_id?: string | null;
    model_calls: number;
    verification: "pending" | "passed" | "failed" | "not_completed";
  };
};

const STATUSES = new Set(["running", "success", "degraded", "failed", "cancelled"]);
const ACTION_STATUSES = new Set([...STATUSES, "skipped", "no_match"]);
const KINDS = new Set([
  "knowledge_search", "skill_call", "file_work", "artifact_work",
  "web_lookup", "other_tool", "finalization",
]);
const VERIFICATIONS = new Set(["pending", "passed", "failed", "not_completed"]);

export function completionLabel(value: PiChatActivity["summary"]["verification"]): string {
  return { pending: "待检查", passed: "流程收尾检查通过，不代表回答或内容审核通过", failed: "检查未通过", not_completed: "未完成检查（运行已结束）" }[value];
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function text(value: unknown, max = 240): string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= max
    ? value.trim()
    : "";
}

function nonNegativeInteger(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function optionalIso(value: unknown): string | null | undefined {
  if (value === null || value === undefined || value === "") return value === null ? null : undefined;
  if (typeof value !== "string" || Number.isNaN(Date.parse(value))) return undefined;
  return value;
}

export function parsePiChatActivity(value: unknown): PiChatActivity | null {
  const raw = record(value);
  if (!raw || raw.contract_version !== PI_CHAT_ACTIVITY_VERSION) return null;
  const snapshotSeq = nonNegativeInteger(raw.snapshot_seq);
  const revision = text(raw.revision, 64);
  const runStatus = text(raw.run_status, 20);
  const summary = record(raw.summary);
  if (snapshotSeq === null || !/^[a-f0-9]{64}$/.test(revision) || !STATUSES.has(runStatus) || !summary) return null;
  const toolCalls = nonNegativeInteger(summary.tool_calls);
  const adoptedDocuments = nonNegativeInteger(summary.adopted_documents);
  const verification = text(summary.verification, 20);
  if (toolCalls === null || adoptedDocuments === null || !VERIFICATIONS.has(verification)) return null;
  if (!Array.isArray(raw.actions) || raw.actions.length > 24) return null;

  const actions: PiChatActivityAction[] = [];
  const ids = new Set<string>();
  for (const item of raw.actions) {
    const action = record(item);
    if (!action) return null;
    const actionId = text(action.action_id, 180);
    const kind = text(action.kind, 40);
    const title = text(action.title, 200);
    const status = text(action.status, 20);
    const summaryText = action.summary === undefined ? "" : text(action.summary, 240);
    if (!actionId || ids.has(actionId) || !KINDS.has(kind) || !title || !ACTION_STATUSES.has(status)) return null;
    if (action.summary !== undefined && !summaryText) return null;
    const startedAt = optionalIso(action.started_at);
    const completedAt = optionalIso(action.completed_at);
    if (action.started_at !== undefined && startedAt === undefined) return null;
    if (action.completed_at !== undefined && completedAt === undefined) return null;
    const duration = action.duration_ms === undefined ? undefined : nonNegativeInteger(action.duration_ms);
    if (action.duration_ms !== undefined && duration === null) return null;
    ids.add(actionId);
    actions.push({
      action_id: actionId,
      kind: kind as PiChatActivityAction["kind"],
      title,
      ...(summaryText ? { summary: summaryText } : {}),
      status: status as PiChatActivityActionStatus,
      ...(startedAt !== undefined ? { started_at: startedAt } : {}),
      ...(completedAt !== undefined ? { completed_at: completedAt } : {}),
      ...(typeof duration === "number" ? { duration_ms: duration } : {}),
    });
  }

  const adminRaw = raw.admin === undefined ? null : record(raw.admin);
  if (raw.admin !== undefined && !adminRaw) return null;
  let admin: PiChatActivity["admin"];
  if (adminRaw) {
    const runId = text(adminRaw.run_id, 240);
    const modelCalls = nonNegativeInteger(adminRaw.model_calls);
    const adminVerification = text(adminRaw.verification, 20);
    if (!runId || modelCalls === null || !VERIFICATIONS.has(adminVerification)) return null;
    admin = {
      run_id: runId,
      finalization_receipt_id: typeof adminRaw.finalization_receipt_id === "string" ? adminRaw.finalization_receipt_id : null,
      completion_receipt_id: typeof adminRaw.completion_receipt_id === "string" ? adminRaw.completion_receipt_id : null,
      model_calls: modelCalls,
      verification: adminVerification as PiChatActivity["summary"]["verification"],
    };
  }

  return {
    contract_version: PI_CHAT_ACTIVITY_VERSION,
    snapshot_seq: snapshotSeq,
    revision,
    run_status: runStatus as PiChatActivityStatus,
    started_at: optionalIso(raw.started_at),
    updated_at: optionalIso(raw.updated_at),
    duration_ms: nonNegativeInteger(raw.duration_ms) ?? undefined,
    actions,
    summary: {
      tool_calls: toolCalls,
      adopted_documents: adoptedDocuments,
      verification: verification as PiChatActivity["summary"]["verification"],
      ...(nonNegativeInteger(summary.omitted_actions) !== null
        ? { omitted_actions: nonNegativeInteger(summary.omitted_actions)! }
        : {}),
    },
    ...(admin ? { admin } : {}),
  };
}
