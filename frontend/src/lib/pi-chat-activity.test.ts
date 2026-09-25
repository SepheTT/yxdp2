import assert from "node:assert/strict";
import test from "node:test";

import { parsePiChatActivity, completionLabel } from "./pi-chat-activity";
import { mergeRunProgressState, normalizeRunProgressByToolCall } from "./run-progress";

test("terminal with no completion receipt renders not completed, not pending or failed verdict", () => {
  const raw = activity(3);
  const parsed = parsePiChatActivity({ ...raw, run_status: "failed",
    summary: { ...raw.summary, verification: "not_completed" },
    admin: { run_id: "r", model_calls: 16, verification: "not_completed", completion_receipt_id: null },
  });
  assert.ok(parsed);
  assert.equal(completionLabel(parsed.admin!.verification), "未完成检查（运行已结束）");
});

function activity(snapshotSeq: number, status: "running" | "success" = "running") {
  const revision = status === "running" ? "a".repeat(64) : "b".repeat(64);
  return {
    contract_version: "pi_chat_activity/v1",
    snapshot_seq: snapshotSeq,
    revision,
    run_status: status,
    started_at: "2026-08-19T08:00:00Z",
    duration_ms: 1000,
    actions: [{
      action_id: "tool:inv-1",
      kind: "knowledge_search",
      title: "检索：奥美拉唑适应证",
      summary: status === "success" ? "知识库检索 · 5 条结果" : "知识库检索",
      status,
      started_at: "2026-08-19T08:00:01Z",
      completed_at: status === "success" ? "2026-08-19T08:00:03Z" : null,
    }],
    summary: { tool_calls: 1, adopted_documents: 0, verification: status === "success" ? "passed" : "pending" },
  };
}

test("strict parser accepts the public contract and drops unknown payload fields", () => {
  assert.equal(parsePiChatActivity(activity(1))?.actions[0].title, "检索：奥美拉唑适应证");
  const parsed = parsePiChatActivity({ ...activity(1), actions: [{ ...activity(1).actions[0], raw_args: { secret: true } }] });
  assert.equal(parsed?.actions.length, 1);
  assert.equal("raw_args" in (parsed?.actions[0] || {}), false);
  assert.equal(parsePiChatActivity({ ...activity(1), snapshot_seq: -1 }), null);
  assert.equal(parsePiChatActivity({ ...activity(1), revision: "short" }), null);
  assert.equal(parsePiChatActivity({ ...activity(1), actions: [{ ...activity(1).actions[0], kind: "invented" }] }), null);
});

test("history bootstrap passes through the same strict activity parser", () => {
  const normalized = normalizeRunProgressByToolCall({
    "default-agent:1": { runId: "run-1", status: "running", events: [], activity: activity(1) },
    "default-agent:bad": {
      runId: "run-bad",
      events: [],
      activity: { ...activity(1), contract_version: "private/v9", raw_prompt: "secret" },
    },
  });
  assert.equal(normalized["default-agent:1"].activity?.contract_version, "pi_chat_activity/v1");
  assert.equal(normalized["default-agent:bad"].activity, undefined);
});

test("poll/history merge cannot replace a newer live activity and preserves heartbeat", () => {
  const live = mergeRunProgressState(undefined, {
    runId: "run-1",
    events: [],
    activity: activity(3, "success"),
    last_heartbeat_at: "2026-08-19T08:00:03Z",
  });
  const stalePoll = mergeRunProgressState(live, {
    runId: "run-1",
    events: [],
    activity: activity(2, "running"),
    last_heartbeat_at: "2026-08-19T08:00:02Z",
  });
  assert.equal(stalePoll.activity?.snapshot_seq, 3);
  assert.equal(stalePoll.status, "success");
  assert.equal(stalePoll.last_heartbeat_at, "2026-08-19T08:00:03Z");
});

test("older snapshots cannot roll a completed action back to running", () => {
  const completed = mergeRunProgressState(undefined, { runId: "run-1", events: [], activity: activity(3, "success") });
  const stale = mergeRunProgressState(completed, { runId: "run-1", events: [], activity: activity(2, "running") });
  assert.equal(stale.activity?.snapshot_seq, 3);
  assert.equal(stale.activity?.run_status, "success");
  assert.equal(stale.status, "success");
});

test("same durable sequence may absorb a newly visible semantic row", () => {
  const running = mergeRunProgressState(undefined, { runId: "run-1", events: [], activity: activity(3, "running") });
  const completed = mergeRunProgressState(running, { runId: "run-1", events: [], activity: activity(3, "success") });
  assert.equal(completed.activity?.run_status, "success");
  assert.equal(completed.activity?.revision, "b".repeat(64));
});

 test("completion passing describes process closure, not answer approval", () => {
  assert.equal(completionLabel("passed"), "流程收尾检查通过，不代表回答或内容审核通过");
});
