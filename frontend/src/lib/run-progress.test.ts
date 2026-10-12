/**
 * Pure function tests for run-progress helpers.
 * Run with: npx tsx src/lib/run-progress.test.ts
 */
import {
  buildProtocolIncidentLedger,
  getLatestRunProgressEvent,
  isRecoveredProtocolMarker,
  isRoundCounterCopy,
  isTerminalRunProgressState,
  isToolInvocationComplete,
  mergeRunProgressByToolCall,
  mergeRunProgressState,
  pickLatestActiveRunProgress,
  protocolIncidentMarkerFromEvent,
  protocolIncidentMarkerFromTraceStep,
  RUN_PHASE_THINKING_COPY,
  type RunProgressEvent,
} from "./run-progress";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    failed++;
    console.log(`  ✗ ${name}`);
    console.log(`    ${e}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) throw new Error(msg);
}

console.log("run-progress tests:");

test("mergeRunProgressState dedupes by seq and keeps order", () => {
  const merged = mergeRunProgressState(
    {
      runId: "run-1",
      status: "running",
      events: [{ seq: 1, event_type: "started", status: "running", label: "开始执行" }],
    },
    {
      runId: "run-1",
      events: [
        { seq: 1, event_type: "started", status: "running", label: "开始执行" },
        { seq: 2, event_type: "llm_wait", status: "running", label: "第 1 轮思考中" },
      ],
    },
  );

  assert(merged.events.length === 2);
  assert(merged.events[0].seq === 1);
  assert(merged.events[1].seq === 2);
});

test("getLatestRunProgressEvent returns the last event", () => {
  const latest = getLatestRunProgressEvent({
    runId: "run-1",
    events: [
      { seq: 1, event_type: "started", status: "running", label: "开始执行" },
      { seq: 3, event_type: "execute", status: "running", label: "执行第 1 步代码" },
    ],
  });

  assert(latest?.seq === 3);
});

test("isTerminalRunProgressState recognizes terminal status from merged events", () => {
  const merged = mergeRunProgressState(
    {
      runId: "run-1",
      status: "running",
      events: [{ seq: 1, event_type: "started", status: "running", label: "开始执行" }],
    },
    {
      runId: "run-1",
      events: [{ seq: 2, event_type: "completed", status: "done", label: "执行完成" }],
    },
  );

  assert(isTerminalRunProgressState(merged));
});

test("pickLatestActiveRunProgress ignores terminal runs", () => {
  const current = mergeRunProgressByToolCall(
    {
      "tc-done": {
        runId: "run-done",
        status: "success",
        events: [{ seq: 4, event_type: "completed", status: "done", label: "执行完成" }],
      },
    },
    "tc-running",
    {
      runId: "run-running",
      status: "running",
      events: [{ seq: 5, event_type: "execute", status: "running", label: "执行第 2 步代码" }],
    },
  );

  const picked = pickLatestActiveRunProgress(current);
  assert(picked?.toolCallId === "tc-running");
  assert(picked?.runProgress.runId === "run-running");
});

test("isTerminalRunProgressState recognizes cancelled as terminal", () => {
  const cancelled = {
    runId: "run-cancelled",
    status: "cancelled",
    events: [{ seq: 3, event_type: "run_progress", status: "cancelled", label: "已取消" }],
  };
  assert(isTerminalRunProgressState(cancelled));
});

test("pickLatestActiveRunProgress ignores cancelled runs", () => {
  const current = mergeRunProgressByToolCall(
    {
      "tc-cancelled": {
        runId: "run-cancelled",
        status: "cancelled",
        events: [{ seq: 3, event_type: "run_progress", status: "cancelled", label: "已取消" }],
      },
    },
    "tc-active",
    {
      runId: "run-active",
      status: "running",
      events: [{ seq: 4, event_type: "execute", status: "running", label: "执行中" }],
    },
  );

  const picked = pickLatestActiveRunProgress(current);
  assert(picked?.toolCallId === "tc-active");
});

// —— isToolInvocationComplete: R4/R6 regression tests ——

test("isToolInvocationComplete: result state always wins", () => {
  assert(isToolInvocationComplete({
    invocationState: "result",
    chatStopped: false,
    wasRunning: false,
  }) === true);
});

test("isToolInvocationComplete: mid-session Stop on still-running tool completes it", () => {
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: true,
    wasRunning: true,
  }) === true);
});

test("isToolInvocationComplete: mid-session Stop on a tool never seen running stays incomplete", () => {
  // wasRunning is false when the tool card mounts after stop — this should
  // not flip to complete just because chatStopped is true.
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: true,
    wasRunning: false,
  }) === false);
});

test("isToolInvocationComplete: refresh after Stop — cancelled runProgress marks complete even without tool_result", () => {
  // R4 / R6 regression: pre-fix this returned false (spinner stuck).
  assert(isToolInvocationComplete({
    invocationState: "call",           // tool_result never persisted
    chatStopped: false,                // new tab, no live stop
    wasRunning: false,                 // fresh mount, no running history
    runProgress: {
      runId: "r-cancelled",
      status: "cancelled",
      events: [],
    },
  }) === true);
});

test("isToolInvocationComplete: refresh with failed runProgress marks complete", () => {
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: false,
    wasRunning: false,
    runProgress: {
      runId: "r-failed",
      status: "failed",
      events: [],
    },
  }) === true);
});

test("isToolInvocationComplete: refresh with success runProgress marks complete", () => {
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: false,
    wasRunning: false,
    runProgress: {
      runId: "r-success",
      status: "success",
      events: [],
    },
  }) === true);
});

test("isToolInvocationComplete: running runProgress stays incomplete", () => {
  // Sanity: running tool in new session should still show spinner.
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: false,
    wasRunning: false,
    runProgress: {
      runId: "r-running",
      status: "running",
      events: [],
    },
  }) === false);
});

test("isToolInvocationComplete: no runProgress + no stop signal stays incomplete", () => {
  // Fresh live tool invocation in progress — should spin.
  assert(isToolInvocationComplete({
    invocationState: "call",
    chatStopped: false,
    wasRunning: true,
  }) === false);
});

function protocolEvent(seq: number, eventType: string, incidentId?: string): RunProgressEvent {
  return {
    seq,
    event_type: eventType,
    status: eventType === "tool_call_protocol_recovered" ? "done" : "error",
    label: "协议",
    payload: incidentId ? { protocol_incident_id: incidentId } : {},
  };
}

test("single recovered incident is reconciled by its id", () => {
  const events = [
    protocolEvent(1, "tool_call_protocol_error", "pi-1"),
    protocolEvent(2, "tool_call_protocol_retry", "pi-1"),
    protocolEvent(3, "tool_call_protocol_recovered", "pi-1"),
  ];
  const ledger = buildProtocolIncidentLedger({ events });

  assert(ledger.outcomeById["pi-1"] === "recovered");
  assert(ledger.identified);
  assert(!ledger.hasUnidentifiedProtocol);
  assert(!ledger.hasUnrecovered);
  assert(ledger.allRecovered);
  assert(isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(events[0]), ledger));
});

test("mixed recovered and unrecovered incidents keep the unrecovered one visible", () => {
  const events = [
    protocolEvent(1, "tool_call_protocol_error", "pi-1"),
    protocolEvent(2, "tool_call_protocol_recovered", "pi-1"),
    protocolEvent(3, "tool_call_protocol_error", "pi-2"),
    protocolEvent(4, "tool_call_protocol_exhausted", "pi-2"),
  ];
  const ledger = buildProtocolIncidentLedger({ events });

  assert(ledger.outcomeById["pi-1"] === "recovered");
  assert(ledger.outcomeById["pi-2"] === "unrecovered");
  assert(!ledger.hasUnidentifiedProtocol);
  assert(ledger.hasUnrecovered);
  assert(!ledger.allRecovered, "one unrecovered cycle must block allRecovered");
  assert(isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(events[0]), ledger));
  assert(!isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(events[2]), ledger));
});

test("legacy protocol records with no id stay unrecovered", () => {
  const events = [
    protocolEvent(1, "tool_call_protocol_error"),
    protocolEvent(2, "tool_call_protocol_recovered"),
  ];
  const ledger = buildProtocolIncidentLedger({ events });

  assert(Object.keys(ledger.outcomeById).length === 0);
  assert(!ledger.identified);
  assert(ledger.hasUnidentifiedProtocol);
  assert(ledger.hasUnrecovered);
  assert(!ledger.allRecovered);
  assert(protocolIncidentMarkerFromEvent(events[0]) === null);
});

test("a recovered incident never silences a legacy no-id protocol error", () => {
  // The historical run and the identified cycle coexist in one tool call: the
  // legacy error has no id to pair with, so nothing may be suppressed.
  const ledger = buildProtocolIncidentLedger({
    events: [
      protocolEvent(1, "tool_call_protocol_error", "pi-1"),
      protocolEvent(2, "tool_call_protocol_recovered", "pi-1"),
      protocolEvent(3, "tool_call_protocol_error"),
    ],
  });

  assert(ledger.identified);
  assert(ledger.hasUnidentifiedProtocol);
  assert(ledger.hasUnrecovered);
  assert(!ledger.allRecovered, "an unidentified protocol marker must block allRecovered");
});

test("trace steps and events reconcile into the same incident", () => {
  const traceSteps = [
    { tool: "protocol_error", protocol_incident_id: "pi-9" },
    { tool: "web_fetch", status: "failed" },
  ];
  const ledger = buildProtocolIncidentLedger({
    events: [protocolEvent(1, "tool_call_protocol_recovered", "pi-9")],
    traceSteps,
  });

  assert(ledger.allRecovered);
  assert(isRecoveredProtocolMarker(protocolIncidentMarkerFromTraceStep(traceSteps[0]), ledger));
  assert(protocolIncidentMarkerFromTraceStep(traceSteps[1]) === null);
});

test("isRoundCounterCopy only matches the internal round counter copy", () => {
  assert(isRoundCounterCopy("第 3 轮"));
  assert(isRoundCounterCopy("第 3 轮思考中"));
  assert(isRoundCounterCopy("第1轮"));
  assert(!isRoundCounterCopy(RUN_PHASE_THINKING_COPY));
  assert(!isRoundCounterCopy("第三轮讨论"));
  assert(!isRoundCounterCopy(undefined));
});

test("child tool outcomes never complete a still-running parent", () => {
  for (const [event_type, status] of [["tool_call_failed", "error"], ["tool_call_finished", "done"], ["tool_call_protocol_recovered", "done"]]) {
    const merged = mergeRunProgressState(undefined, {runId: "pinned-run", events: [
      {seq:1,event_type:"started",status:"running",label:"开始执行"},
      {seq:2,event_type,status,label:"read_uploaded_file"},
    ]});
    assert(merged.status === "running", `${event_type} became ${merged.status}`);
    assert(!isTerminalRunProgressState(merged));
  }
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
