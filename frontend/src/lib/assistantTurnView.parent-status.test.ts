/** Fixed local replay of the 2026-09-11 read/schema incident; no model calls.
 * Event 77/79/82/83 values are from session 5dfede2a. Parent snapshots are
 * constructed states, not claims to be captured provider/network responses.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { deriveAssistantTurnView } from "./assistantTurnView";
import { deriveMessageBlocks, type MessageLike } from "./messageBlocks";
import { mergeRunProgressState, normalizeRunProgressByToolCall, type RunProgressState } from "./run-progress";
import type { PiChatActivityStatus } from "./pi-chat-activity";

const toolId = "default-agent:parent-status-replay";
const runId = "agent-run-parent-status-replay";
const events = [
  { seq: 77, event_type: "tool_call_failed", status: "error", label: "工具失败", detail: "agent_tool_failed" },
  { seq: 79, event_type: "llm_wait", status: "running", label: "正在思考…" },
  { seq: 82, event_type: "tool_call_started", status: "running", label: "执行工具" },
  { seq: 83, event_type: "tool_call_finished", status: "done", label: "工具完成" },
];

function progress(status: PiChatActivityStatus, seq = 83): RunProgressState {
  return normalizeRunProgressByToolCall({ [toolId]: {
    runId, status, events,
    activity: {
      contract_version: "pi_chat_activity/v1", snapshot_seq: seq,
      revision: String(seq).padStart(64, "0"), run_status: status,
      actions: [], summary: { tool_calls: 3, adopted_documents: 0, verification: status === "running" ? "pending" : "not_completed" },
      admin: { run_id: runId, model_calls: 4, verification: "pending" },
    },
  } })[toolId];
}

function message(result?: string, body?: string, toolName = "default_agent"): MessageLike {
  return { id: "parent-status-message", role: "assistant", parts: [
    { type: "tool-invocation", toolInvocation: { toolCallId: toolId, toolName, state: result ? "result" : "call", ...(result ? { result } : {}) } },
    ...(body ? [{ type: "text" as const, text: body }] : []),
  ] };
}

function view(p: RunProgressState, m = message(), history = false) {
  const blocks = deriveMessageBlocks({ message: m, isStreaming: !history, chatArtifactsEnabled: true,
    isLatestAssistantMessage: !history, isInitialHistoryMessage: history, runProgressByToolCall: { [toolId]: p } });
  return deriveAssistantTurnView({ message: m, blocks, runtimeContext: {
    isStreaming: !history, isLatestAssistantMessage: !history, isInitialHistoryMessage: history,
    chatStatus: history ? "ready" : "streaming",
  } });
}

for (const history of [false, true]) {
  test(`parent running survives intermediate error; history=${history}`, () => {
    const projected = view(progress("running"), message(), history);
    assert.equal(projected.status, "running");
    assert.equal(projected.primaryContent.kind, "progress");
    assert.ok(projected.warningDetails.some(w => w.text.includes("agent_tool_failed")), "failure evidence must remain inspectable");
    assert.equal(projected.bodies.length, 0, "no candidate body is manufactured");
  });
}

for (const childStatus of ["error", "blocked", "cancelled"]) {
  test(`child ${childStatus} is not the active parent terminal`, () => {
    const p = progress("running");
    p.events = [{ ...events[0], status: childStatus }];
    assert.equal(view(p).status, "running");
  });
}

for (const status of ["failed", "cancelled", "degraded"] as const) {
  test(`authoritative ${status} is not hidden by stale call/streaming state`, () => {
    const projected = view(progress(status));
    assert.equal(projected.status, status === "degraded" ? "partial_success" : status);
    if (status !== "degraded") assert.equal(projected.primaryContent.kind, "failure");
  });
}

test("successful terminal retains one canonical body and intermediate diagnostics", () => {
  const result = JSON.stringify({ contract_version: "pi_default_agent_terminal/v1", run_id: runId, status: "success", error_code: null });
  const projected = view(progress("success"), message(result, "已提交的正式答案"), true);
  assert.equal(projected.status, "success");
  assert.equal(projected.bodies.length, 1);
  assert.equal(projected.bodies[0].content, "已提交的正式答案");
  assert.ok(projected.warningDetails.length > 0);
});

test("late earlier running snapshot cannot revert a final failed activity", () => {
  const terminal = progress("failed", 100);
  const merged = mergeRunProgressState(terminal, progress("running", 83));
  assert.equal(view(merged).status, "failed");
});

test("compact failed terminal arriving before activity refresh is not shown running", () => {
  const result = JSON.stringify({ contract_version: "pi_default_agent_terminal/v1", run_id: runId, status: "failed", error_code: "agent_chat_completion_not_qualified" });
  const projected = view(progress("running"), message(result, "UNPUBLISHED CANDIDATE"));
  assert.equal(projected.status, "failed");
  assert.equal(projected.bodies.length, 0);
  assert.equal(projected.summary, undefined);
});

for (const history of [false, true]) {
  for (const code of ["agent_review_output_truncated", "agent_review_incomplete", "agent_review_incomplete:provider_stream_failed"]) {
    test(`review failure is specific, unpublished and consistent; history=${history}, code=${code}`, () => {
      const result = JSON.stringify({ contract_version: "pi_default_agent_terminal/v1", run_id: runId, status: "failed", error_code: code });
      const projected = view(progress("failed"), message(result, "UNPUBLISHED MEDICAL CANDIDATE"), history);
      assert.equal(projected.status, "failed");
      assert.equal(projected.primaryContent.kind, "failure");
      assert.equal(projected.bodies.length, 0);
      assert.match(projected.summary || "", /尚未发布答案/);
      assert.match(projected.summary || "", /不表示资料中没有相关依据/);
      assert.doesNotMatch(projected.summary || "", /UNPUBLISHED/);
    });
  }
}

for (const history of [false, true]) {
  for (const [code, hint] of [
    ["agent_review_incomplete:json_format_invalid", "切换后再发送"],
    ["agent_runtime_run_lost", "这次运行已中断，请重新发送"],
    ["agent_tool_deadline_expired_after_dispatch", "查资料超时"],
    ["agent_controlled_reading_no_progress_after_delivery", "已读取资料"],
    ["agent_controlled_reading_no_progress", "未能完成原文核验"],
    ["agent_source_read_consumption_unknown", "资料读取未完成"],
    ["agent_finalizer_host_state_invalid", "资料读取未完成"],
    ["completion_default_tasks_open", "任务未能正常收尾"],
  ]) {
    test(`source failure terminal keeps plain Chinese hint; history=${history}, code=${code}`, () => {
      const result = JSON.stringify({contract_version:"pi_default_agent_terminal/v1",run_id:runId,status:"failed",error_code:code});
      const projected = view(progress("failed"), message(result, "UNPUBLISHED CANDIDATE"), history);
      assert.equal(projected.status, "failed");
      assert.equal(projected.primaryContent.kind, "failure");
      assert.equal(projected.bodies.length, 0);
      assert.ok(projected.summary?.includes(hint));
      assert.doesNotMatch(projected.summary || "", /UNPUBLISHED/);
    });
  }
}

test("legacy Default Agent without activity keeps its existing fallback", () => {
  const legacy = progress("running"); delete legacy.activity;
  assert.equal(view(legacy).status, "failed");
});

for (const history of [false, true]) {
  test(`direct Skill uses the run lifecycle despite child errors; history=${history}`, () => {
    const skill = message(undefined, undefined, "run_skill");
    const running = progress("running"); delete running.activity;
    assert.equal(view(running, skill, history).status, "running");
    for (const status of ["failed", "cancelled"] as const) {
      const terminal = progress(status); delete terminal.activity;
      assert.equal(view(terminal, skill, history).status, status);
    }
  });
}

test("activity from a different run is not parent authority", () => {
  const p = progress("running"); p.activity!.admin!.run_id = "another-run";
  assert.equal(view(p).status, "failed");
});
