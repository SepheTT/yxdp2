/**
 * Run with: npx tsx src/components/chat/agentActivity.test.ts
 */
import type { RunProgressEvent, RunProgressState } from "@/lib/run-progress";
import { agentActivityModeLabel, buildAgentActivityView } from "./agentActivity";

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

function event(overrides: Partial<RunProgressEvent>): RunProgressEvent {
  return {
    seq: overrides.seq ?? 1,
    event_type: overrides.event_type ?? "tool_call_started",
    status: overrides.status ?? "running",
    label: overrides.label ?? "",
    detail: overrides.detail ?? "",
    created_at: overrides.created_at ?? "2026-06-25T10:00:00Z",
    payload: overrides.payload ?? {},
  };
}

function progress(events: RunProgressEvent[], status?: string): RunProgressState {
  return {
    runId: "run-1",
    status,
    events,
  };
}

function rawInlineCandidate(index: number, name = `能力${index}`) {
  return {
    skill_id: `skill-${index}`,
    skill_version_id: `version-${index}`,
    skill_name: name,
    action: "inline",
    validated_target: { kind: "current_task", transport: "messages" },
    launch_summary: "在当前任务中使用",
    execution_route: "child_run",
  };
}

function rawDedicatedCandidate(index: number, name = `能力${index}`) {
  return {
    skill_id: `skill-${index}`,
    skill_version_id: `version-${index}`,
    skill_name: name,
    action: "dedicated",
    validated_target: {
      kind: "run_page",
      product_entry: `/skills/skill-${index}/run?skill_version_id=version-${index}`,
    },
    launch_summary: "在新的专用任务中继续",
    warning: "将创建新的专用任务。",
    handoff_context: {
      parent_run_id: "parent-run",
      parent_session_id: "parent-session",
      original_request: "执行请求",
      file_ids: [],
      referenced_file_ids: [],
      selected_document_ids: [],
      selected_collection_ids: [],
    },
    execution_route: "child_run",
    preferred_entry_shell: "chat",
  };
}

console.log("agentActivity mapper tests:");

for (const runStatus of ["success", "failed", "cancelled", "running"]) {
  test(`open tasks display as incomplete after ${runStatus === "running" ? "isComplete" : runStatus}`, () => {
    const events = ["in_progress", "pending", "blocked", "failed", "completed"].map((status, index) => event({
      seq: index + 1,
      event_type: "agent_task_created",
      status: "done",
      payload: { task: { task_id: String(index), subject: `任务${index}`, status } },
    }));
    const before = JSON.stringify(events);
    const view = buildAgentActivityView(progress(events, runStatus), { isComplete: runStatus === "running" });
    assert(view.tasks.slice(0, 4).every((task) => task.displayStatus === "incomplete" && task.statusLabel === "未完成"));
    assert(view.tasks[0].status === "in_progress" && view.tasks[1].status === "pending", "task facts must be preserved");
    assert(view.tasks[4].displayStatus === "completed" && view.tasks[4].statusLabel === "已完成");
    assert(view.taskCounts?.completed === 1 && view.taskCounts?.incomplete === 4 && view.taskCounts?.total === 5);
    assert(view.subtitle === "1/5 项已完成 · 4 项未完成", `unexpected subtitle: ${view.subtitle}`);
    assert(JSON.stringify(events) === before, "source events must not be changed");
  });
}

test("running task display and host counts remain unchanged", () => {
  const view = buildAgentActivityView(progress(["in_progress", "pending"].map((status, index) => event({
    seq: index + 1,
    event_type: "agent_task_created",
    status: "done",
    payload: {
      task: { task_id: String(index), subject: `任务${index}`, status },
      counts: { total: 2, in_progress: 1, pending: 1, completed: 0 },
    },
  })), "running"));
  assert(view.tasks[0].displayStatus === "in_progress" && view.tasks[0].statusLabel === "进行中");
  assert(view.tasks[1].displayStatus === "pending" && view.tasks[1].statusLabel === "待处理");
  assert(view.taskCounts?.in_progress === 1 && view.taskCounts?.pending === 1 && view.taskCounts?.incomplete === undefined);
  assert(view.subtitle === "0/2 项已完成");
});

test("terminal host counts are projected into completed and incomplete", () => {
  const view = buildAgentActivityView(progress([event({
    event_type: "agent_task_updated",
    status: "done",
    payload: {
      task: { task_id: "1", subject: "检索原文", status: "in_progress" },
      counts: { total: 3, completed: 1, in_progress: 1, pending: 1 },
    },
  })], "success"));
  assert(JSON.stringify(view.taskCounts) === JSON.stringify({ total: 3, completed: 1, incomplete: 2 }));
  assert(view.subtitle === "1/3 项已完成 · 2 项未完成");
});

test("simple direct answer stays compact and does not invent tasks", () => {
  const view = buildAgentActivityView(progress([
    event({ seq: 1, event_type: "completed", status: "done", payload: { display_title: "运行完成" } }),
  ], "success"), { isComplete: true });

  assert(view.status === "success", `unexpected status: ${view.status}`);
  assert(view.compact, "expected compact direct-answer state");
  assert(view.tasks.length === 0, `expected no tasks, got ${view.tasks.length}`);
  assert(view.skillCalls.length === 0, `expected no skill calls, got ${view.skillCalls.length}`);
  assert(agentActivityModeLabel(view) === "回答与核对", "a plain answer keeps the enhanced-verification label");
  assert(agentActivityModeLabel(view, "source_qa") === "资料问答", "source QA keeps its label");
});

test("task events fold by task_id and keep latest compact task", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "agent_task_created",
      status: "done",
      payload: {
        task_id: "1",
        task: { task_id: "1", subject: "梳理材料", status: "pending", updated_at: "t1" },
        counts: { total: 2, pending: 2, in_progress: 0, completed: 0 },
      },
    }),
    event({
      seq: 2,
      event_type: "agent_task_created",
      status: "done",
      payload: {
        task_id: "2",
        task: { task_id: "2", subject: "形成结论", status: "pending", updated_at: "t2" },
        counts: { total: 2, pending: 2, in_progress: 0, completed: 0 },
      },
    }),
    event({
      seq: 3,
      event_type: "agent_task_updated",
      status: "done",
      payload: {
        task_id: "1",
        task: { task_id: "1", subject: "梳理材料", status: "completed", updated_at: "t3" },
        counts: { total: 2, pending: 1, in_progress: 0, completed: 1 },
      },
    }),
  ], "running"));

  assert(view.tasks.length === 2, `expected 2 folded tasks, got ${view.tasks.length}`);
  assert(view.tasks[0].taskId === "1", `unexpected first task: ${view.tasks[0].taskId}`);
  assert(view.tasks[0].status === "completed", `expected latest status, got ${view.tasks[0].status}`);
  assert(view.subtitle === "1/2 项已完成", `unexpected subtitle: ${view.subtitle}`);
});

test("user-visible task and skill names are not rewritten", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "agent_task_created",
      status: "done",
      payload: {
        task_id: "1",
        task: { task_id: "1", subject: "确认 BMI Skill 是否适合", status: "pending" },
        counts: { total: 1, pending: 1, in_progress: 0, completed: 0 },
      },
    }),
    event({
      seq: 2,
      event_type: "child_skill_started",
      status: "running",
      payload: { child_run_id: "child-1", skill_name: "用药点评技能" },
    }),
  ], "running"));

  assert(view.tasks[0].subject === "确认 BMI Skill 是否适合", `unexpected task subject: ${view.tasks[0].subject}`);
  assert(view.skillCalls[0].name === "用药点评技能", `unexpected skill name: ${view.skillCalls[0].name}`);
});

test("list_skills count display is used only when stable display is available", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_finished",
      status: "done",
      payload: {
        tool: "list_skills",
        ok: true,
        display_title: "已找到可用能力",
        display_summary: "找到 3 个可用能力",
      },
    }),
  ], "running"));

  assert(view.discovery?.state === "success", `unexpected discovery state: ${view.discovery?.state}`);
  assert(view.discovery?.summary === "找到 3 个可用能力", `unexpected summary: ${view.discovery?.summary}`);
  assert(view.subtitle === "找到 3 个可用能力", `unexpected subtitle: ${view.subtitle}`);
});

test("list_skills repeat guard maps to choosing from existing candidates", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_failed",
      status: "error",
      payload: {
        tool: "list_skills",
        code: "list_skills_repeat_limit",
        display_title: "已列出可用能力",
        display_summary: "请从已有候选中选择 skill_id，不要重复列出",
      },
    }),
  ], "running"));

  assert(view.discovery?.state === "limited", `unexpected discovery state: ${view.discovery?.state}`);
  assert(view.discovery?.title === "已找到候选能力", `unexpected title: ${view.discovery?.title}`);
  assert(view.discovery?.summary === "正在从已有候选中选择", `unexpected summary: ${view.discovery?.summary}`);
  assert(!view.subtitle.includes("skill_id"), `unexpected subtitle: ${view.subtitle}`);
  assert(view.notices.length === 0, "repeat guard should not be shown as an error notice");
});

test("child skill events produce capability call status", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_started",
      status: "running",
      payload: { tool: "run_skill", args: { skill_name: "医保申诉助手" } },
    }),
    event({
      seq: 2,
      event_type: "child_skill_started",
      status: "running",
      payload: { child_run_id: "child-1", skill_name: "医保申诉助手" },
    }),
    event({
      seq: 3,
      event_type: "child_skill_finished",
      status: "done",
      payload: {
        child_run_id: "child-1",
        skill_name: "医保申诉助手",
        status: "success",
        display_summary: "医保申诉助手 · success",
      },
    }),
  ], "success"));

  assert(view.skillCalls.length === 1, `expected one skill call, got ${view.skillCalls.length}`);
  assert(view.skillCalls[0].name === "医保申诉助手", `unexpected name: ${view.skillCalls[0].name}`);
  assert(view.skillCalls[0].status === "success", `unexpected status: ${view.skillCalls[0].status}`);
  assert(view.skillCalls[0].detail === undefined, `unexpected detail: ${view.skillCalls[0].detail}`);
});

test("cancelled status wins over stale running events", () => {
  const view = buildAgentActivityView(progress([
    event({ seq: 1, event_type: "tool_call_started", status: "running", payload: { tool: "run_skill", args: { skill_name: "医保申诉助手" } } }),
  ], "cancelled"));

  assert(view.status === "cancelled", `unexpected status: ${view.status}`);
  assert(view.title === "已停止", `unexpected title: ${view.title}`);
});

test("failed child call surfaces concise reason", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "child_skill_finished",
      status: "error",
      detail: "缺少费用明细文件",
      payload: { child_run_id: "child-1", skill_name: "医保申诉助手", status: "failed" },
    }),
  ], "failed"));

  assert(view.status === "failed", `unexpected status: ${view.status}`);
  assert(view.skillCalls[0].status === "failed", `unexpected skill status: ${view.skillCalls[0].status}`);
  assert(view.subtitle.includes("缺少费用明细文件"), `expected reason in subtitle, got: ${view.subtitle}`);
});

test("delivery failure stays actionable until a persisted recovery event", () => {
  const failed = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "child_artifact_delivery_failed",
      status: "error",
      detail: "文件已生成，可直接重试交付，不会重新生成",
      payload: { child_run_id: "child-delivery-1", delivery_retryable: true },
    }),
  ], "success"));
  assert(failed.status === "failed", `unexpected status: ${failed.status}`);
  assert(failed.deliveryRecovery?.status === "failed", "delivery retry must remain visible");
  assert(failed.deliveryRecovery?.childRunId === "child-delivery-1", "wrong child run");

  const recovered = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "child_artifact_delivery_failed",
      status: "error",
      payload: { child_run_id: "child-delivery-1" },
    }),
    event({
      seq: 2,
      event_type: "artifact_delivery_recovered",
      status: "done",
      payload: { child_run_id: "child-delivery-1" },
    }),
  ], "success"));
  assert(recovered.status === "success", `unexpected recovered status: ${recovered.status}`);
  assert(recovered.deliveryRecovery?.status === "recovered", "recovery must survive refresh");
});

test("successful runs hide transient internal tool notices", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_failed",
      status: "error",
      detail: "file not found: /output/preview.html",
      payload: { tool: "read_file", display_title: "读取文件失败", display_summary: "preview.html" },
    }),
    event({
      seq: 2,
      event_type: "completed",
      status: "done",
      payload: { display_title: "运行完成" },
    }),
  ], "success"), { isComplete: true });

  assert(view.status === "success", `unexpected status: ${view.status}`);
  assert(view.notices.length === 0, `expected no notices, got ${view.notices.length}`);
  assert(!view.subtitle.includes("/output/"), `unexpected subtitle: ${view.subtitle}`);
});

test("structured skill selection exposes only sanitized CTA candidates", () => {
  const view = buildAgentActivityView({
    runId: "run-selection",
    status: "success",
    events: [event({ seq: 1, event_type: "tool_call_finished", status: "done", payload: {
      tool: "request_skill_selection",
      selection: {
        reason: "ambiguous",
        candidates: [
          {
            ...rawInlineCandidate(1, "能力一"),
            skill_id: "skill-1",
            skill_name: "能力一",
            description: "公开说明",
            secret: "must-not-project",
          },
          {
            ...rawDedicatedCandidate(2, "能力二"),
            execution_route: "entry_shell",
          },
        ],
      },
    } })],
  }, { isComplete: true });

  assert(view.selection?.reason === "ambiguous", `unexpected reason: ${view.selection?.reason}`);
  const expected = [
    {
      skillId: "skill-1",
      skillVersionId: "version-1",
      name: "能力一",
      description: "公开说明",
      action: "inline",
      validatedTarget: { kind: "current_task", transport: "messages" },
      launchSummary: "在当前任务中使用",
      warning: undefined,
      handoffContext: undefined,
      executionRoute: "child_run",
      preferredEntryShell: undefined,
    },
    {
      skillId: "skill-2",
      skillVersionId: "version-2",
      name: "能力二",
      description: undefined,
      action: "dedicated",
      validatedTarget: {
        kind: "run_page",
        product_entry: "/skills/skill-2/run?skill_version_id=version-2",
      },
      launchSummary: "在新的专用任务中继续",
      warning: "将创建新的专用任务。",
      handoffContext: {
        parentRunId: "parent-run",
        parentSessionId: "parent-session",
        originalRequest: "执行请求",
        fileIds: [],
        referencedFileIds: [],
        selectedDocumentIds: [],
        selectedCollectionIds: [],
      },
      executionRoute: "entry_shell",
      preferredEntryShell: "chat",
    },
  ];
  assert(JSON.stringify(view.selection?.candidates) === JSON.stringify(expected), "unexpected candidate projection");
  assert(view.awaitingUserSelection, "a successful selection result must enter the explicit waiting state");
  assert(agentActivityModeLabel(view) === "任务处理", "offering capabilities is task handling, not answer verification");
  assert(view.title === "等待选择能力", `unexpected selection title: ${view.title}`);
  assert(view.badgeLabel === "等待选择", `unexpected selection badge: ${view.badgeLabel}`);
  assert(view.subtitle === "等待你选择能力", `unexpected selection subtitle: ${view.subtitle}`);
});

test("selection state wins over a preceding discovery success", () => {
  const view = buildAgentActivityView({
    runId: "run-selection-precedence",
    status: "success",
    events: [
      event({
        seq: 1,
        event_type: "tool_call_finished",
        status: "done",
        payload: {
          tool: "list_skills",
          total: 6,
          display_summary: "找到 6 个可用能力",
        },
      }),
      event({
        seq: 2,
        event_type: "capability_selection_required",
        status: "done",
        payload: {
          selection: {
            reason: "ambiguous",
            candidates: [
              rawInlineCandidate(1, "能力一"),
              rawDedicatedCandidate(2, "能力二"),
            ],
          },
        },
      }),
    ],
  }, { isComplete: true });

  assert(view.awaitingUserSelection, "selection should be independently visible");
  assert(view.subtitle === "等待你选择能力", `discovery must not mask selection: ${view.subtitle}`);
});

test("terminal unavailable capability failure has one honest terminal notice and no CTA", () => {
  const view = buildAgentActivityView({
    runId: "run-unavailable",
    status: "failed",
    events: [
      event({
        seq: 1,
        event_type: "tool_call_failed",
        status: "error",
        payload: {
          tool: "list_skills",
          code: "capability_execution_unavailable",
          display_summary: "匹配到相关能力，但当前没有可由助手自动执行的版本，请使用对应专用入口",
        },
      }),
      event({
        seq: 2,
        event_type: "terminal_result_failed",
        status: "error",
        payload: {
          code: "capability_execution_unavailable",
          display_summary: "当前匹配到的能力没有可由助手自动执行的版本，请使用对应专用入口或稍后重试。",
        },
      }),
      event({
        seq: 3,
        event_type: "failed",
        status: "error",
        detail: "当前匹配到的能力没有可由助手自动执行的版本，请使用对应专用入口或稍后重试。",
        payload: { code: "capability_execution_unavailable" },
      }),
    ],
  });

  assert(!view.awaitingUserSelection, "terminal failure must not leave a selection CTA");
  assert(view.status === "failed", `unexpected terminal status: ${view.status}`);
  assert(view.notices.length === 1, `expected one terminal notice, got ${view.notices.length}`);
  assert(view.notices[0].text.includes("没有可由助手自动执行"), "terminal notice must preserve the host reason");
});

test("prepare recommendation restores exact-version public requirements", () => {
  const view = buildAgentActivityView({ runId: 'prepare', status: 'success', events: [event({
    event_type: 'capability_selection_required', payload: { selection: {
      reason: 'confirmation_required', more_available: true, candidates: [{
        ...rawInlineCandidate(1, '材料技能'), category: 'data_analysis',
        material_requirements: { description: '用途', category: 'data_analysis', chat_prepare_supported: true,
          fields: [{ label: '固定版本文件', type: 'file', required: true, multiple: false, key: 'PRIVATE' }],
          file_constraints: { accepts_file_types: ['pdf'], max_files_per_run: 1, internal_path: 'PRIVATE' }, skill_config_json: 'PRIVATE' },
      }],
    } },
  })] }, { isComplete: true });
  assert(view.selection?.moreAvailable === true);
  assert(view.selection?.prepareMode === true);
  const candidate = view.selection?.candidates[0];
  assert(candidate?.skillVersionId === 'version-1');
  assert(candidate?.materialRequirements?.fields[0].label === '固定版本文件');
  assert(!JSON.stringify(candidate).includes('PRIVATE'));
});

test("legacy receipt uses the accepted prepare mode without inventing materials", () => {
  const view = buildAgentActivityView({ runId: 'legacy-prepare', status: 'success', events: [event({
    event_type: 'capability_selection_required', payload: { selection: {
      reason: 'confirmation_required', composer_skill_mode: 'prepare', candidates: [rawInlineCandidate(1)],
    } },
  })] });
  assert(view.selection?.prepareMode === true);
  assert(view.selection?.candidates[0].materialRequirements === undefined);
});

test("host recovery selection keeps all delivered CTA candidates without projecting provenance fields", () => {
  const candidates = Array.from({ length: 6 }, (_, index) => rawInlineCandidate(index + 1));
  const view = buildAgentActivityView({
    runId: "run-host-recovery",
    status: "success",
    events: [event({
      seq: 1,
      event_type: "capability_selection_required",
      status: "done",
      payload: {
        decision_source: "host_recovery_after_capability_non_decision",
        model_action: false,
        selection: {
          reason: "ambiguous",
          candidates,
        },
      },
    })],
  }, { isComplete: true });

  assert(view.selection?.candidates.length === 6, "host recovery must not hide the sixth candidate");
  assert(
    view.selection?.candidates.every((candidate) => Object.keys(candidate).every(
      (key) => [
        "skillId", "skillVersionId", "name", "description", "category", "materialRequirements", "action", "validatedTarget",
        "launchSummary", "warning", "handoffContext", "executionRoute", "preferredEntryShell",
        "selectionSourceTurnId",
      ].includes(key),
    )) ?? false,
    "host provenance must stay outside the public candidate projection",
  );
});

test("host pre-dispatch selection survives the run_skill result event that follows it", () => {
  const candidates = Array.from({ length: 6 }, (_, index) => rawInlineCandidate(index + 1));
  const view = buildAgentActivityView({
    runId: "run-host-pre-dispatch",
    status: "success",
    events: [
      event({
        seq: 1,
        event_type: "capability_selection_required",
        status: "done",
        payload: {
          decision_source: "host_pre_dispatch_multiple_candidates",
          model_action: true,
          selection: { reason: "ambiguous", candidates },
        },
      }),
      // The blocked run_skill call still reports itself; it carries no selection
      // and must not clear the host CTA.
      event({
        seq: 2,
        event_type: "tool_call_finished",
        status: "done",
        payload: { tool: "run_skill", ok: true, display_summary: "skill-3" },
      }),
    ],
  }, { isComplete: true });

  assert(view.selection?.reason === "ambiguous", `unexpected reason: ${view.selection?.reason}`);
  assert(view.selection?.candidates.length === 6, "the CTA must keep all six delivered candidates");
  assert(
    JSON.stringify(view.selection?.candidates.map((candidate) => candidate.skillId))
      === JSON.stringify(candidates.map((candidate) => candidate.skill_id)),
    "delivered candidate order must be preserved",
  );
  assert(
    view.selection?.candidates.every((candidate) => Object.keys(candidate).every(
      (key) => [
        "skillId", "skillVersionId", "name", "description", "category", "materialRequirements", "action", "validatedTarget",
        "launchSummary", "warning", "handoffContext", "executionRoute", "preferredEntryShell",
        "selectionSourceTurnId",
      ].includes(key),
    )) ?? false,
    "host provenance must stay outside the public candidate projection",
  );
});

test("host pre-dispatch selection renders the full twenty-candidate ceiling", () => {
  const candidates = Array.from({ length: 20 }, (_, index) => rawInlineCandidate(index + 1));
  const view = buildAgentActivityView({
    runId: "run-host-pre-dispatch-20",
    status: "success",
    events: [event({
      seq: 1,
      event_type: "capability_selection_required",
      status: "done",
      payload: {
        decision_source: "host_pre_dispatch_multiple_candidates",
        model_action: true,
        selection: { reason: "ambiguous", candidates },
      },
    })],
  }, { isComplete: true });

  assert(view.selection?.candidates.length === 20, "all twenty candidates must render");
  assert(
    view.selection?.candidates[19]?.skillId === "skill-20",
    "the twentieth candidate must not be dropped",
  );
});

test("host pre-dispatch single confirmation CTA is projected", () => {
  const view = buildAgentActivityView({
    runId: "run-host-pre-dispatch-single",
    status: "success",
    events: [event({
      seq: 1,
      event_type: "capability_selection_required",
      status: "done",
      payload: {
        decision_source: "host_pre_dispatch_multiple_candidates",
        model_action: true,
        selection: {
          reason: "confirmation_required",
          candidates: [rawInlineCandidate(1, "能力一")],
        },
      },
    })],
  }, { isComplete: true });

  assert(view.selection?.reason === "confirmation_required", "expected a confirmation CTA");
  assert(view.selection?.candidates.length === 1, "expected exactly one candidate");
});

test("entry shell terminal projects a direct navigation CTA", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_finished",
      status: "done",
      payload: {
        tool: "run_skill",
        entry_shell: {
          ...rawDedicatedCandidate(9, "正式工作台"),
          skill_id: "skill-shell",
          skill_version_id: "version-shell",
          description: "在正式入口继续",
          execution_route: "entry_shell",
          validated_target: {
            kind: "case_workspace",
            product_entry: "/skills/skill-shell/run?skill_version_id=version-shell",
          },
          handoff_context: {
            parent_run_id: "parent-run",
            parent_session_id: "parent-session",
            original_request: "执行请求",
            file_ids: [],
            referenced_file_ids: [],
            selected_document_ids: [],
            selected_collection_ids: [],
          },
          preferred_entry_shell: "case_workspace",
        },
      },
    }),
  ], "success"), { isComplete: true });

  assert(view.selection?.candidates[0]?.executionRoute === "entry_shell", "expected entry shell CTA");
  assert(view.selection?.candidates[0]?.preferredEntryShell === "case_workspace", "unexpected entry shell route");
});

test("legacy llm_round_started label is rewritten to the run phase without a round number", () => {
  // Persisted before the backend switched to phase copy: label and
  // display_summary both carried the internal round counter.
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "llm_round_started",
      status: "running",
      label: "第 3 轮",
      payload: { round: 3, display_title: "正在规划下一步", display_summary: "第 3 轮" },
    }),
  ]));

  const step = view.steps.find((item) => item.seq === 1);
  assert(Boolean(step), "expected a step for the legacy round event");
  assert(step!.summary === undefined, `round counter leaked into summary: ${step!.summary}`);
  assert(!JSON.stringify(view).includes("第 3 轮"), "round counter leaked into the view");
});

test("legacy llm_round_started with only round-counter copy falls back to 正在思考…", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "llm_round_started",
      status: "running",
      label: "第 2 轮",
      payload: { round: 2, display_title: "第 2 轮", display_summary: "第 2 轮" },
    }),
  ]));

  const step = view.steps.find((item) => item.seq === 1);
  assert(step?.title === "正在思考…", `unexpected title: ${step?.title}`);
  assert(!JSON.stringify(view).includes("第 2 轮"), "round counter leaked into the view");
});

test("legacy llm_wait label is rewritten to the run phase without a round number", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "llm_wait",
      status: "running",
      label: "第 4 轮思考中",
      detail: "已执行 2 步代码，等待模型响应",
      payload: { iteration: 4 },
    }),
  ]));

  const step = view.steps.find((item) => item.seq === 1);
  assert(step?.title === "正在思考…", `unexpected title: ${step?.title}`);
  assert(step?.summary === "已执行 2 步代码，等待模型响应", `unexpected summary: ${step?.summary}`);
  assert(!JSON.stringify(view).includes("第 4 轮"), "round counter leaked into the view");
});

test("a recovered protocol incident is not reported as a notice", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_protocol_error",
      status: "error",
      detail: "模型返回的工具参数不完整，正在安全恢复",
      payload: { protocol_incident_id: "pi-1" },
    }),
    event({
      seq: 2,
      event_type: "tool_call_protocol_recovered",
      status: "done",
      payload: { protocol_incident_id: "pi-1" },
    }),
    event({ seq: 3, event_type: "failed", status: "failed", detail: "别的失败" }),
  ], "failed"));

  assert(view.notices.length === 1, `expected only the unrelated failure, got ${view.notices.length}`);
  assert(view.notices[0].text === "别的失败", `unexpected notice: ${view.notices[0].text}`);
});

test("a legacy protocol error without an id is still reported as a notice", () => {
  const view = buildAgentActivityView(progress([
    event({
      seq: 1,
      event_type: "tool_call_protocol_error",
      status: "error",
      detail: "模型返回的工具参数不完整，正在安全恢复",
    }),
    event({ seq: 2, event_type: "tool_call_protocol_recovered", status: "done" }),
  ], "failed"));

  assert(view.notices.length === 1, `expected the legacy error to survive, got ${view.notices.length}`);
  assert(view.notices[0].text.includes("工具参数不完整"), `unexpected notice: ${view.notices[0].text}`);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
