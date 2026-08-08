/**
 * Autosave must not lose an edit and must not claim one was saved.
 *
 * Each case below is a way the previous build could do exactly that: send
 * before the ETag existed, overwrite a dirty draft on 409, let a slow reply
 * confirm a newer draft, or report `idle` (rendered as 已自动保存) after a
 * network failure.
 */
import assert from "node:assert/strict";

import {
  autosaveReducer,
  hasUnsavedWork,
  initialAutosaveState,
  readyToSend,
  SAVE_STATE_COPY,
  serverConfigAccepted,
  serverValidationIssues,
  type AutosaveState,
} from "./workflow-v2-autosave";

type Draft = { v: number };

const apply = (state: AutosaveState<Draft>, ...events: Parameters<typeof autosaveReducer<Draft>>[1][]) =>
  events.reduce((current, event) => autosaveReducer(current, event), state);

// --- 1. nothing is sent before the ETag is known -----------------------------
{
  let state = initialAutosaveState<Draft>();
  assert.equal(state.status, "loading");
  state = apply(state, { type: "edited", definition: { v: 1 } });
  assert.equal(readyToSend(state), false, "an edit before the ETag stays local");
  assert.equal(state.status, "dirty");
  assert.equal(hasUnsavedWork(state), true);
  state = apply(state, { type: "etag_loaded", etag: "e1" });
  assert.equal(readyToSend(state), true, "the queued edit may be sent once the ETag exists");
}

// --- 2. one request at a time; a newer edit queues ---------------------------
{
  let state = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
  state = apply(state, { type: "edited", definition: { v: 1 } });
  const firstGeneration = state.generation;
  state = apply(state, { type: "send_started", generation: firstGeneration });
  assert.equal(state.status, "saving");

  // The user keeps typing while the save is in flight.
  state = apply(state, { type: "edited", definition: { v: 2 } });
  assert.equal(readyToSend(state), false, "a second request must not be started");
  assert.deepEqual(state.pending, { v: 2 });

  // The first save comes back. It may not mark the newer draft saved.
  state = apply(state, { type: "saved", generation: firstGeneration, etag: "e2" });
  assert.equal(state.status, "dirty", "the newer edit is still unsaved");
  assert.deepEqual(state.pending, { v: 2 });
  assert.equal(state.etag, "e2");
  assert.equal(readyToSend(state), true);
}

// --- 3. a stale reply cannot confirm anything --------------------------------
{
  let state = apply(
    initialAutosaveState<Draft>(),
    { type: "etag_loaded", etag: "e1" },
    { type: "edited", definition: { v: 1 } },
  );
  const stale = state.generation;
  state = apply(state, { type: "send_started", generation: stale });
  state = apply(state, { type: "edited", definition: { v: 2 } });
  state = apply(state, { type: "saved", generation: stale, etag: "e2" });
  state = apply(state, { type: "send_started", generation: state.generation });
  // The abandoned first request finally answers.
  const afterStale = apply(state, { type: "saved", generation: stale, etag: "OLD" });
  assert.equal(afterStale.etag, "e2", "a stale reply must not move the ETag backwards");
  assert.equal(afterStale.status, "saving");
}

// --- 4. a 409 keeps the local draft ------------------------------------------
{
  let state = apply(
    initialAutosaveState<Draft>(),
    { type: "etag_loaded", etag: "e1" },
    { type: "edited", definition: { v: 7 } },
  );
  const generation = state.generation;
  state = apply(state, { type: "send_started", generation });
  state = apply(state, {
    type: "conflict",
    generation,
    currentDefinition: { v: 99 },
    currentEtag: "server-etag",
  });
  assert.equal(state.status, "conflict");
  assert.deepEqual(state.pending, { v: 7 }, "the user's unsaved edit survives the conflict");
  assert.deepEqual(state.conflictDefinition, { v: 99 });
  assert.equal(hasUnsavedWork(state), true, "publishing must stay blocked during a conflict");

  // Explicitly keeping the local draft re-queues it against the new ETag.
  const kept = apply(state, { type: "edited", definition: { v: 7 } });
  assert.equal(readyToSend(kept), true);
  assert.equal(kept.etag, "server-etag");

  // Explicitly taking the server draft drops the local one.
  const taken = apply(state, { type: "conflict_reloaded", etag: "server-etag" });
  assert.equal(taken.pending, null);
  assert.equal(taken.status, "saved");
}

// --- 5. a failure is never rendered as 已自动保存 -----------------------------
{
  let state = apply(
    initialAutosaveState<Draft>(),
    { type: "etag_loaded", etag: "e1" },
    { type: "edited", definition: { v: 1 } },
  );
  const generation = state.generation;
  state = apply(state, { type: "send_started", generation });
  state = apply(state, { type: "failed", generation, code: "version_immutable" });
  assert.equal(state.status, "error");
  assert.deepEqual(state.pending, { v: 1 }, "the draft is still there to retry");
  assert.notEqual(SAVE_STATE_COPY[state.status], SAVE_STATE_COPY.saved);
  assert.match(SAVE_STATE_COPY.error, /没有成功/);
  assert.equal(hasUnsavedWork(state), true);
}

// --- 6. the only state that reads 已自动保存 is `saved` -----------------------
{
  const saved = apply(
    initialAutosaveState<Draft>(),
    { type: "etag_loaded", etag: "e1" },
    { type: "edited", definition: { v: 1 } },
  );
  const generation = saved.generation;
  const done = apply(
    saved,
    { type: "send_started", generation },
    { type: "saved", generation, etag: "e2" },
  );
  assert.equal(done.status, "saved");
  assert.equal(SAVE_STATE_COPY.saved, "已自动保存");
  assert.equal(hasUnsavedWork(done), false);
  for (const state of ["loading", "dirty", "saving", "error", "conflict"] as const) {
    assert.notEqual(SAVE_STATE_COPY[state], "已自动保存", `${state} must not read as saved`);
  }
}

// --- 7. the host's verdict on the stored draft is the page's fact source -----
// The browser's structural check cannot see an ACL change, a withdrawn document
// or a disabled operation. The previous build threw away the `validation_result`
// every autosave returned and kept reading the version row loaded at page open,
// so a draft the server had just rejected still showed 配置检查通过 and let the
// user walk into 测试.
{
  const pass = { result: "pass", messages: [] };
  const fail = {
    result: "error",
    messages: [{ code: "workflow_dependency_unresolved", message: "资料不可用", node_id: "kb" }],
  };

  const send = (state: AutosaveState<Draft>, definition: Draft) => {
    const edited = apply(state, { type: "edited", definition });
    return { state: apply(edited, { type: "send_started", generation: edited.generation }), generation: edited.generation };
  };

  // A rejected draft is not 通过, whatever the browser thinks of its shape.
  {
    const start = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
    const { state, generation } = send(start, { v: 1 });
    const done = apply(state, { type: "saved", generation, etag: "e2", validation: fail });
    assert.equal(serverConfigAccepted(done), false, "the host rejected this draft");
    assert.deepEqual(
      serverValidationIssues(done).map((item) => item.code),
      ["workflow_dependency_unresolved"],
      "the host's own reasons are what the page shows",
    );
  }

  // An accepted draft is, and its issue list is empty.
  {
    const start = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
    const { state, generation } = send(start, { v: 1 });
    const done = apply(state, { type: "saved", generation, etag: "e2", validation: pass });
    assert.equal(serverConfigAccepted(done), true);
    assert.deepEqual(serverValidationIssues(done), []);
  }

  // A late reply from an older generation cannot resurrect its verdict.
  {
    const start = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
    const first = send(start, { v: 1 });
    const older = apply(first.state, { type: "saved", generation: first.generation, etag: "e2", validation: fail });
    assert.equal(serverConfigAccepted(older), false);

    const second = send(older, { v: 2 });
    const newer = apply(second.state, { type: "saved", generation: second.generation, etag: "e3", validation: pass });
    assert.equal(serverConfigAccepted(newer), true, "the newest accepted generation wins");
    assert.equal(newer.serverValidationGeneration, second.generation);

    // The stale reply arrives now; it must not drag the page back to 未通过.
    const afterLate = apply(newer, { type: "saved", generation: first.generation, etag: "e2", validation: fail });
    assert.equal(afterLate.serverValidationGeneration, second.generation);
    assert.equal(serverConfigAccepted(afterLate), true, "a late reply never moves the verdict backwards");
  }

  // Nothing carries a previous 通过 across unsaved work, a conflict or a failure.
  {
    const start = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
    const { state, generation } = send(start, { v: 1 });
    const accepted = apply(state, { type: "saved", generation, etag: "e2", validation: pass });
    assert.equal(serverConfigAccepted(accepted), true);

    const dirty = apply(accepted, { type: "edited", definition: { v: 2 } });
    assert.equal(serverConfigAccepted(dirty), false, "the newest draft has no verdict yet");
    assert.deepEqual(serverValidationIssues(dirty), []);

    const inFlight = apply(dirty, { type: "send_started", generation: dirty.generation });
    const conflicted = apply(inFlight, {
      type: "conflict",
      generation: dirty.generation,
      currentDefinition: { v: 9 },
      currentEtag: "e9",
    });
    assert.equal(serverConfigAccepted(conflicted), false, "a conflict is not a pass");

    const failedState = apply(inFlight, { type: "failed", generation: dirty.generation, code: null });
    assert.equal(serverConfigAccepted(failedState), false, "a failed save is not a pass");
  }

  // Before any verdict exists at all, nothing is claimed.
  {
    const start = apply(initialAutosaveState<Draft>(), { type: "etag_loaded", etag: "e1" });
    assert.equal(serverConfigAccepted(start), false, "no verdict is not a pass");
  }
}

console.log("workflow v2 autosave tests passed");
