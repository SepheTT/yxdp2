/**
 * Run with: npx tsx src/components/skill-run/runExecutionTimeline.test.ts
 */
import type { SkillRunProgressEvent } from "@/lib/api";
import {
  mapSkillRunEventToTimelineItem,
  mapSkillRunEventsToTimeline,
  pickCurrentTimelineItem,
} from "./runExecutionTimeline";

function assert(condition: boolean, message = "assertion failed") {
  if (!condition) throw new Error(message);
}

function event(overrides: Partial<SkillRunProgressEvent>): SkillRunProgressEvent {
  return {
    event_id: overrides.event_id ?? `event-${overrides.seq ?? 1}`,
    run_id: overrides.run_id ?? "run-1",
    seq: overrides.seq ?? 1,
    event_type: overrides.event_type ?? "workflow_node_started",
    status: overrides.status ?? "running",
    category: overrides.category ?? "workflow",
    group: overrides.group ?? "workflow_steps",
    title: overrides.title ?? "正在执行工作流步骤",
    summary: overrides.summary ?? null,
    created_at: overrides.created_at ?? "2026-08-12T10:00:00Z",
  };
}

const mapped = mapSkillRunEventToTimelineItem(event({
  seq: 3,
  title: "正在执行生成摘要",
  summary: "工作流正在处理这一步",
}));
assert(mapped.title === "正在执行生成摘要");
assert(mapped.subtitle === "工作流正在处理这一步");
assert(mapped.group === "workflow_steps");
assert(!("rawEventForDebug" in mapped), "business mapper must not retain raw events");

const sorted = mapSkillRunEventsToTimeline([
  event({ seq: 4, title: "生成摘要已完成", status: "success", event_type: "workflow_node_finished" }),
  event({ seq: 2, title: "正在执行生成摘要" }),
]);
assert(sorted.map((item) => item.seq).join(",") === "2,4", "events must be sorted by seq");

const current = pickCurrentTimelineItem([
  mapSkillRunEventToTimelineItem(event({ seq: 1, title: "排队中", category: "system", group: "run_state" })),
  mapSkillRunEventToTimelineItem(event({
    seq: 5,
    event_type: "completed",
    status: "success",
    category: "system",
    group: "run_state",
    title: "运行完成",
  })),
], "success");
assert(current?.title === "运行完成", "terminal success must select completion event");

const serialized = JSON.stringify(sorted);
assert(!serialized.includes("payload"));
assert(!serialized.includes("detail"));
assert(!serialized.includes("command"));

const repeated = mapSkillRunEventsToTimeline([
  event({ seq: 1, event_type: "started", title: "开始执行" }),
  ...[2, 3, 4].map(seq => event({ seq, event_type: "record_writing", title: "正在整理正文", created_at: `2026-08-12T10:00:0${seq}Z` })),
  event({ seq: 5, event_type: "completed", status: "done", title: "执行完成" }),
]);
assert(JSON.stringify(repeated.map(item => item.title)) === JSON.stringify(["开始执行", "正在整理正文", "执行完成"]),
  "consecutive identical progress collapses to one line");
assert(repeated[1].seq === 4, "the collapsed line keeps the latest report");

console.log("runExecutionTimeline safe projection tests passed");
