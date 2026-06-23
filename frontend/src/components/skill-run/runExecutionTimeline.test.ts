/**
 * Run with: npx tsx src/components/skill-run/runExecutionTimeline.test.ts
 */
import type { SkillRunEvent } from "@/lib/api";
import {
  mapSkillRunEventToTimelineItem,
  mapSkillRunEventsToTimeline,
  pickCurrentTimelineItem,
} from "./runExecutionTimeline";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

function assert(condition: boolean, message = "assertion failed") {
  if (!condition) {
    throw new Error(message);
  }
}

function event(overrides: Partial<SkillRunEvent>): SkillRunEvent {
  return {
    event_id: overrides.event_id ?? `event-${overrides.seq ?? 1}`,
    run_id: overrides.run_id ?? "run-1",
    seq: overrides.seq ?? 1,
    event_type: overrides.event_type ?? "unknown",
    status: overrides.status ?? "running",
    label: overrides.label ?? "",
    detail: overrides.detail ?? null,
    payload: overrides.payload ?? {},
    created_at: overrides.created_at ?? "2026-06-23T10:00:00Z",
  };
}

function displayedText(item: ReturnType<typeof mapSkillRunEventToTimelineItem>): string {
  return `${item.title}\n${item.subtitle ?? ""}`;
}

console.log("runExecutionTimeline mapper tests:");

test("tool runtime execute_command maps known PPI scripts without exposing command text", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    seq: 10,
    event_type: "tool_call_started",
    status: "running",
    detail: "python /sandbox/scripts/ppi_review_tools.py query-indication --diagnosis GERD",
    payload: {
      tool: "execute_command",
      args: {
        command: "python /sandbox/scripts/ppi_review_tools.py query-indication --diagnosis GERD",
      },
    },
  }));

  assert(item.category === "tool", "expected tool category");
  assert(item.title === "查询适应证依据", `unexpected title: ${item.title}`);
  assert(!displayedText(item).includes("query-indication"), "must not expose raw command");
  assert(!displayedText(item).includes("/sandbox"), "must not expose raw path");
});

test("tool runtime finished events keep stable completion labels", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "tool_call_finished",
    status: "done",
    payload: {
      tool: "execute_command",
      args: {
        command: "python /sandbox/scripts/validate_result.py /output/result.json",
      },
    },
  }));

  assert(item.title === "校验输出结果完成", `unexpected title: ${item.title}`);
});

test("artifact events show filename and size only", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "artifact_collected",
    status: "done",
    payload: {
      name: "/private/tmp/storage/artifacts/run-1/result.json",
      path: "/private/tmp/storage/artifacts/run-1/result.json",
      size_bytes: 2048,
    },
  }));

  assert(item.category === "artifact", "expected artifact category");
  assert(item.subtitle === "result.json · 2 KB", `unexpected subtitle: ${item.subtitle}`);
  assert(!displayedText(item).includes("/private"), "must not expose artifact storage path");
});

test("case and clinical progress events use label or node instead of generic text", () => {
  const labelled = mapSkillRunEventToTimelineItem(event({
    event_type: "start",
    status: "running",
    label: "解析病历 PDF",
    payload: { node: "parse_pdf" },
  }));
  const nodeOnly = mapSkillRunEventToTimelineItem(event({
    event_type: "done",
    status: "done",
    payload: { node: "extract_patient_facts" },
  }));

  assert(labelled.title === "解析病历 PDF", `unexpected labelled title: ${labelled.title}`);
  assert(nodeOnly.title === "extract_patient_facts", `unexpected node title: ${nodeOnly.title}`);
});

test("legacy and default event vocabularies map to safe product labels", () => {
  const plan = mapSkillRunEventToTimelineItem(event({ event_type: "plan", status: "running" }));
  const toolCall = mapSkillRunEventToTimelineItem(event({ event_type: "tool_call", status: "running" }));
  const unknown = mapSkillRunEventToTimelineItem(event({ event_type: "custom_event", status: "running" }));

  assert(plan.title === "正在制定执行计划", `unexpected plan title: ${plan.title}`);
  assert(toolCall.title === "正在调用工具", `unexpected tool_call title: ${toolCall.title}`);
  assert(unknown.title === "执行事件", `unexpected unknown title: ${unknown.title}`);
});

test("current item prefers active meaningful work over later artifact noise", () => {
  const items = mapSkillRunEventsToTimeline([
    event({
      seq: 1,
      event_type: "tool_call_started",
      status: "running",
      payload: { tool: "execute_command", args: { command: "python match_rules.py" } },
    }),
    event({ seq: 2, event_type: "artifact_collected", status: "done", payload: { name: "trace.json" } }),
  ]);
  const current = pickCurrentTimelineItem(items);

  assert(current?.title === "匹配规则", `unexpected current title: ${current?.title}`);
});

test("current item prioritizes failures over active work", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "tool_call_started", status: "running", payload: { tool: "list_files" } }),
    event({ seq: 2, event_type: "tool_call_failed", status: "error", payload: { tool: "execute_command" } }),
  ]);
  const current = pickCurrentTimelineItem(items, "running");

  assert(current?.title === "执行脚本失败", `unexpected failure title: ${current?.title}`);
});

test("successful runs prefer completed over intermediate error events", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "tool_call_started", status: "running", payload: { tool: "execute_command" } }),
    event({ seq: 2, event_type: "required_coverage_failed", status: "error" }),
    event({ seq: 3, event_type: "tool_call_started", status: "running", payload: { tool: "read_file" } }),
    event({ seq: 4, event_type: "completed", status: "success" }),
  ]);
  const current = pickCurrentTimelineItem(items, "success");

  assert(current?.title === "运行完成", `unexpected successful current title: ${current?.title}`);
});

test("successful case runs without completed events prefer latest done step over intermediate errors", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "start", status: "running", label: "解析病历" }),
    event({ seq: 2, event_type: "error", status: "error", label: "检索知识库失败" }),
    event({ seq: 3, event_type: "done", status: "done", label: "生成报告" }),
  ]);
  const current = pickCurrentTimelineItem(items, "success");

  assert(current?.title === "生成报告", `unexpected case success title: ${current?.title}`);
});

test("real case completion aliases map to readable completion labels", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "done", status: "done", label: "完成任务" }),
    event({ seq: 2, event_type: "skill_succeeded", status: "succeeded", label: "技能运行完成" }),
    event({ seq: 3, event_type: "complete", status: "success", label: "已完成" }),
  ]);
  const current = pickCurrentTimelineItem(items, "success");
  const skillSucceeded = items.find((item) => item.eventType === "skill_succeeded");

  assert(current?.title === "运行完成", `unexpected real case completion title: ${current?.title}`);
  assert(skillSucceeded?.title === "技能运行完成", `unexpected skill_succeeded title: ${skillSucceeded?.title}`);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
