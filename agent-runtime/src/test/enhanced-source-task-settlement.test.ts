import assert from "node:assert/strict";
import test from "node:test";
import type { Session } from "@earendil-works/pi-agent-core";
import { settleSourceFailureTasks } from "../runtime/default-agent-local-tools.js";

test("source terminal closes open tasks with the true failure outcome and keeps completed tasks", async () => {
  for (const outcome of ["execution_failed", "insufficient_evidence"]) {
    let state: any = { next_id: 3, tasks: [
      { task_id: "1", status: "in_progress", metadata: { user_tag: "kept" } },
      { task_id: "2", status: "completed", metadata: { outcome: "answered" } },
    ] };
    const session = { getRegister: async (_kind: string, key: string) => {
      assert.equal(key, "yxdp.tasks/run"); return { value: state };
    }, setCustomFact: async (_key: string, value: unknown) => { state = value; } } as unknown as Session;
    await settleSourceFailureTasks(session, "run", outcome, "finalization");
    assert.equal(state.tasks[0].status, "completed");
    assert.equal(state.tasks[0].metadata.outcome, outcome);
    assert.equal(state.tasks[0].metadata.user_tag, "kept");
    assert.equal(state.tasks[0].metadata.finalization_ref, "finalization");
    assert.equal(state.tasks[1].metadata.outcome, "answered");
    const settled = structuredClone(state);
    await settleSourceFailureTasks(session, "run", outcome, "finalization");
    assert.deepEqual(state, settled);
  }
});

test("a successful or partial answer never auto-closes tasks", async () => {
  const session = { getRegister: async () => { throw new Error("must not bypass task closure"); } } as unknown as Session;
  for (const outcome of ["answered", "partial", "", "pending"]) {
    await settleSourceFailureTasks(session, "run", outcome, "finalization");
  }
});
