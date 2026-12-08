import type { SkillRunProgressEvent } from "@/lib/api";

export type ExecutionTimelineCategory =
  | "llm"
  | "tool"
  | "workflow"
  | "artifact"
  | "validation"
  | "system"
  | "unknown";

export type ExecutionTimelineItem = {
  id: string;
  seq: number;
  status: string;
  title: string;
  subtitle?: string;
  category: ExecutionTimelineCategory;
  time?: string | null;
  eventType: string;
  group: string;
};

const TERMINAL_STATUSES = new Set(["done", "success", "succeeded", "failed", "error", "cancelled", "blocked"]);
const ACTIVE_STATUSES = new Set(["running", "progress", "start", "queued", "enqueueing"]);
const SUCCESS_RUN_STATUSES = new Set(["success", "succeeded", "done", "completed"]);

function statusKey(value: string | null | undefined): string {
  return String(value || "").trim().toLowerCase();
}

function isTerminalEvent(item: ExecutionTimelineItem): boolean {
  return TERMINAL_STATUSES.has(statusKey(item.status)) || ["completed", "complete", "skill_succeeded"].includes(item.eventType);
}

function isActiveEvent(item: ExecutionTimelineItem): boolean {
  return ACTIVE_STATUSES.has(statusKey(item.status));
}

function isSuccessfulRunStatus(value: string | null | undefined): boolean {
  return SUCCESS_RUN_STATUSES.has(statusKey(value));
}

function isSuccessfulEvent(item: ExecutionTimelineItem): boolean {
  const status = statusKey(item.status);
  return item.eventType === "completed"
    || item.eventType === "complete"
    || item.eventType === "skill_succeeded"
    || item.eventType === "done"
    || status === "success"
    || status === "succeeded"
    || status === "done";
}

function latestBySeq(items: ExecutionTimelineItem[]): ExecutionTimelineItem | null {
  return [...items].sort((left, right) => right.seq - left.seq)[0] ?? null;
}

function priority(item: ExecutionTimelineItem): number {
  const status = statusKey(item.status);
  if (["failed", "error", "cancelled", "blocked"].includes(status)) return 800;
  if (item.eventType === "completed") return 700;
  if (item.eventType === "tool_call_started") return 600;
  if (item.eventType === "llm_round_started") return 550;
  if (["start"].includes(item.eventType) && isActiveEvent(item)) return 520;
  if (["plan", "execute", "tool_call"].includes(item.eventType) && isActiveEvent(item)) return 500;
  if (!isTerminalEvent(item)) return 300;
  return 100;
}

export function mapSkillRunEventToTimelineItem(event: SkillRunProgressEvent): ExecutionTimelineItem {
  const eventType = String(event.event_type || "unknown");
  return {
    id: event.event_id || `${event.run_id || "run"}::${event.seq}`,
    seq: Number(event.seq || 0),
    status: event.status || "progress",
    title: event.title || "执行事件",
    subtitle: event.summary || undefined,
    category: event.category as ExecutionTimelineCategory,
    group: event.group || "other",
    time: event.created_at ?? null,
    eventType,
  };
}

// A step that reports the same progress several times in a row reads as one line (the latest one).
function sameStep(left: ExecutionTimelineItem, right: ExecutionTimelineItem) {
  return left.eventType === right.eventType && left.status === right.status
    && left.title === right.title && left.subtitle === right.subtitle;
}

export function mapSkillRunEventsToTimeline(events: SkillRunProgressEvent[]): ExecutionTimelineItem[] {
  const sorted = events
    .map(mapSkillRunEventToTimelineItem)
    .sort((left, right) => left.seq - right.seq);
  return sorted.filter((item, index) => index === sorted.length - 1 || !sameStep(item, sorted[index + 1]));
}

export function pickCurrentTimelineItem(
  items: ExecutionTimelineItem[],
  runStatus?: string | null,
): ExecutionTimelineItem | null {
  if (items.length === 0) return null;
  if (isSuccessfulRunStatus(runStatus)) {
    const completed = latestBySeq(items.filter((item) => item.eventType === "completed"));
    if (completed) return completed;
    const successful = latestBySeq(items.filter(isSuccessfulEvent));
    if (successful) return successful;
  }
  return [...items].sort((left, right) => {
    const byPriority = priority(right) - priority(left);
    if (byPriority !== 0) return byPriority;
    return right.seq - left.seq;
  })[0] ?? null;
}
