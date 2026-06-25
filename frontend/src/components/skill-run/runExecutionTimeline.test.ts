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

test("backend display fields drive product-facing timeline text", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "tool_call_finished",
    status: "done",
    payload: {
      tool: "execute_command",
      duration_ms: 1312,
      ok: true,
      display_title: "解析 PPI 处方表完成",
      display_summary: "source.xlsx → result.json",
    },
  }));

  assert(item.title === "解析 PPI 处方表完成", `unexpected display title: ${item.title}`);
  assert(item.subtitle === "source.xlsx → result.json", `unexpected display summary: ${item.subtitle}`);
});

test("agent task events map to stable progress timeline text", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "agent_task_updated",
    status: "done",
    payload: {
      task_id: "1",
      task: { task_id: "1", subject: "读取材料", status: "completed" },
      counts: { total: 3, pending: 1, in_progress: 1, completed: 1 },
      display_title: "任务已更新",
      display_summary: "1/3 已完成",
    },
  }));

  assert(item.category === "system", `unexpected category: ${item.category}`);
  assert(item.title === "任务已更新", `unexpected task title: ${item.title}`);
  assert(item.subtitle === "1/3 已完成", `unexpected task subtitle: ${item.subtitle}`);
});

test("PPI table parser command maps to script purpose and filenames only", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "tool_call_started",
    status: "running",
    payload: {
      tool: "execute_command",
      args: {
        command: "python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/2026第一季度PPI处方点评表-上传.xlsx --output /output/result.json",
      },
    },
  }));

  assert(item.title === "解析 PPI 处方表", `unexpected parser title: ${item.title}`);
  assert(item.subtitle === "2026第一季度PPI处方点评表-上传.xlsx → result.json", `unexpected parser subtitle: ${item.subtitle}`);
  assert(!displayedText(item).includes("/input"), "must not expose input path");
  assert(!displayedText(item).includes("/output"), "must not expose output path");
  assert(!displayedText(item).includes("parse_ppi_prescriptions.py"), "must not expose raw script path");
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

test("finished tool events borrow the previous started event semantic label", () => {
  const items = mapSkillRunEventsToTimeline([
    event({
      seq: 1,
      event_type: "tool_call_started",
      status: "running",
      payload: {
        tool: "execute_command",
        args: {
          command: "python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/source.xlsx --output /output/result.json",
        },
      },
    }),
    event({
      seq: 2,
      event_type: "tool_call_finished",
      status: "done",
      payload: { tool: "execute_command", duration_ms: 1312, ok: true },
    }),
  ]);

  assert(items[1].title === "解析 PPI 处方表完成", `unexpected borrowed title: ${items[1].title}`);
  assert(items[1].subtitle === "source.xlsx → result.json", `unexpected borrowed subtitle: ${items[1].subtitle}`);
});

test("read_file events show file name and chunk range without storage path", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "tool_call_started",
    status: "running",
    payload: {
      tool: "read_file",
      args: {
        path: "/output/result.json",
        offset: 3000,
        max_chars: 2000,
      },
    },
  }));

  assert(item.title === "读取文件", `unexpected read title: ${item.title}`);
  assert(item.subtitle === "result.json · 从第 3000 字符继续读取 · 最多 2000 字符", `unexpected read subtitle: ${item.subtitle}`);
  assert(!displayedText(item).includes("/output"), "must not expose output path");
});

test("LLM rounds summarize the next executed action instead of exposing reasoning text", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "llm_round_started", status: "running", payload: { round: 2 } }),
    event({
      seq: 2,
      event_type: "tool_call_started",
      status: "running",
      payload: {
        tool: "execute_command",
        args: {
          command: "python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/source.xlsx --output /output/result.json",
        },
      },
    }),
  ]);

  assert(items[0].subtitle === "第 2 轮 · 下一步：解析 PPI 处方表", `unexpected LLM round subtitle: ${items[0].subtitle}`);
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

test("artifact events keep file size when backend display summary is less specific", () => {
  const item = mapSkillRunEventToTimelineItem(event({
    event_type: "artifact_collected",
    status: "done",
    payload: {
      name: "result.json",
      size_bytes: 4096,
      display_title: "已生成结果文件",
      display_summary: "result.json",
    },
  }));

  assert(item.title === "已生成结果文件", `unexpected artifact title: ${item.title}`);
  assert(item.subtitle === "result.json · 4 KB", `unexpected artifact subtitle: ${item.subtitle}`);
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

test("adjacent completed events fold into one richer display item", () => {
  const items = mapSkillRunEventsToTimeline([
    event({
      seq: 1,
      event_type: "completed",
      status: "done",
      payload: {
        display_title: "运行完成",
        display_summary: "未生成结果文件",
      },
    }),
    event({
      seq: 2,
      event_type: "completed",
      status: "done",
      label: "执行完成",
      payload: { warnings: 0, artifacts: 0 },
    }),
  ]);

  assert(items.length === 1, `expected folded completed item, got ${items.length}`);
  assert(items[0].seq === 2, `expected latest seq to win, got ${items[0].seq}`);
  assert(items[0].title === "运行完成", `unexpected folded title: ${items[0].title}`);
  assert(items[0].subtitle === "未生成结果文件", `unexpected folded subtitle: ${items[0].subtitle}`);
});

test("single completed event remains visible", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "completed", status: "done", payload: { display_title: "运行完成" } }),
  ]);

  assert(items.length === 1, `expected single completed item to remain, got ${items.length}`);
  assert(items[0].title === "运行完成", `unexpected completed title: ${items[0].title}`);
});

test("cancelled progress still wins over stale active work", () => {
  const items = mapSkillRunEventsToTimeline([
    event({ seq: 1, event_type: "tool_call_started", status: "running", payload: { tool: "list_skills" } }),
    event({
      seq: 2,
      event_type: "run_cancel_observed",
      status: "cancelled",
      payload: { display_title: "已停止执行" },
    }),
  ]);
  const current = pickCurrentTimelineItem(items, "cancelled");

  assert(current?.title === "已停止执行", `unexpected cancelled current title: ${current?.title}`);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
