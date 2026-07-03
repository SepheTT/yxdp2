/**
 * Pure function tests for live artifact preview state.
 * Run with: npx tsx src/lib/liveArtifactPreview.test.ts
 */
import {
  isArtifactPreviewEvent,
  liveArtifactPanelData,
  persistedPanelDataFromPreview,
  reduceLiveArtifactPreviewEvent,
  type LiveArtifactPreviewState,
} from "./liveArtifactPreview";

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

const startEvent = {
  type: "artifact_preview",
  phase: "start",
  toolCallId: "tool-1",
  runId: "run-1",
  previewId: "preview-1",
  source: "default_agent",
  title: "药品清单",
  contentType: "markdown",
  language: "markdown",
  artifactPath: "drugs.md",
  canAutoOpen: true,
} as const;

console.log("liveArtifactPreview tests:");

test("accepts default_agent artifact preview events", () => {
  assert(isArtifactPreviewEvent(startEvent));
  assert(!isArtifactPreviewEvent({ ...startEvent, source: "run_skill" }));
  assert(!isArtifactPreviewEvent({ ...startEvent, phase: "unknown" }));
});

test("start creates a running shell only when canAutoOpen is true", () => {
  const state = reduceLiveArtifactPreviewEvent({}, startEvent);
  const preview = state["preview-1"];
  assert(preview.status === "running");
  assert(preview.canAutoOpen === true);
  assert(preview.artifactPath === "drugs.md");

  const bookkeeping = reduceLiveArtifactPreviewEvent({}, {
    ...startEvent,
    previewId: "preview-2",
    canAutoOpen: false,
  });
  assert(bookkeeping["preview-2"].status === "finalizing");
  assert(bookkeeping["preview-2"].canAutoOpen === false);
});

test("snapshot is ignored in C3-lite", () => {
  const state = reduceLiveArtifactPreviewEvent({}, startEvent);
  const next = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "snapshot",
    content: "# should be ignored",
  });
  assert(next === state);
});

test("delta appends content by monotonic seq and ignores old seq", () => {
  let state: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "# 报告\n",
  });
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "delta",
    seq: 2,
    appendMarkdown: "正文",
  });
  const afterOld = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "旧内容",
  });
  assert(afterOld === state);
  assert(state["preview-1"].lastGoodContent === "# 报告\n正文");
  assert(state["preview-1"].lastSeq === 2);
});

test("delta without start is ignored", () => {
  const state = reduceLiveArtifactPreviewEvent({}, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "正文",
  });
  assert(Object.keys(state).length === 0);
});

test("finish marks finalized and produces persisted panel data", () => {
  let state: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "finish",
    artifactId: "art-1",
  });
  const preview = state["preview-1"];
  assert(preview.status === "finalized");
  assert(preview.artifactId === "art-1");
  const panel = persistedPanelDataFromPreview(preview);
  assert(panel?.artifactId === "art-1");
  assert(panel?.type === "markdown");
});

test("finish without artifact id marks running preview as error", () => {
  let state: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "draft",
  });
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "finish",
  });

  const preview = state["preview-1"];
  assert(preview.status === "error");
  assert(preview.lastGoodContent === "draft");
  assert(preview.message?.includes("未能保存") === true);
});

test("error and cancelled preserve last good content", () => {
  let cancelledState: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  cancelledState = {
    ...cancelledState,
    "preview-1": {
      ...cancelledState["preview-1"],
      lastGoodContent: "current content",
    },
  };
  cancelledState = reduceLiveArtifactPreviewEvent(cancelledState, {
    ...startEvent,
    phase: "cancelled",
    message: "用户已取消",
  });
  assert(cancelledState["preview-1"].status === "cancelled");
  assert(cancelledState["preview-1"].lastGoodContent === "current content");

  let errorState: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  errorState = {
    ...errorState,
    "preview-1": {
      ...errorState["preview-1"],
      lastGoodContent: "current content",
    },
  };
  errorState = reduceLiveArtifactPreviewEvent(errorState, {
    ...startEvent,
    phase: "error",
    message: "失败",
  });
  assert(errorState["preview-1"].status === "error");
  assert(errorState["preview-1"].lastGoodContent === "current content");
});

test("terminal states ignore late delta finish start and snapshot events", () => {
  let state: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "first",
  });
  state = reduceLiveArtifactPreviewEvent(state, {
    ...startEvent,
    phase: "cancelled",
    message: "用户已取消",
  });
  const cancelled = state;

  assert(reduceLiveArtifactPreviewEvent(cancelled, {
    ...startEvent,
    phase: "delta",
    seq: 2,
    appendMarkdown: " late",
  }) === cancelled);
  assert(reduceLiveArtifactPreviewEvent(cancelled, {
    ...startEvent,
    phase: "finish",
    artifactId: "artifact-late",
  }) === cancelled);
  assert(reduceLiveArtifactPreviewEvent(cancelled, {
    ...startEvent,
    phase: "start",
    title: "late start",
  }) === cancelled);
  assert(reduceLiveArtifactPreviewEvent(cancelled, {
    ...startEvent,
    phase: "snapshot",
    content: "late snapshot",
  }) === cancelled);
  assert(cancelled["preview-1"].status === "cancelled");
  assert(cancelled["preview-1"].lastGoodContent === "first");

  let errorState: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  errorState = reduceLiveArtifactPreviewEvent(errorState, {
    ...startEvent,
    phase: "error",
    message: "失败",
  });
  assert(reduceLiveArtifactPreviewEvent(errorState, {
    ...startEvent,
    phase: "finish",
    artifactId: "artifact-late",
  }) === errorState);
  assert(reduceLiveArtifactPreviewEvent(errorState, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "late",
  }) === errorState);

  let finalized: LiveArtifactPreviewState = reduceLiveArtifactPreviewEvent({}, startEvent);
  finalized = reduceLiveArtifactPreviewEvent(finalized, {
    ...startEvent,
    phase: "finish",
    artifactId: "artifact-1",
  });
  assert(reduceLiveArtifactPreviewEvent(finalized, {
    ...startEvent,
    phase: "delta",
    seq: 1,
    appendMarkdown: "late",
  }) === finalized);
});

test("live panel data uses live artifact id and status", () => {
  const state = reduceLiveArtifactPreviewEvent({}, startEvent);
  const panel = liveArtifactPanelData(state["preview-1"]);
  assert(panel.artifactId === "live-preview-1");
  assert(panel.livePreviewId === "preview-1");
  assert(panel.liveStatus === "running");
  assert(panel.liveArtifactPath === "drugs.md");
});

test("events without required ids or path are ignored", () => {
  assert(Object.keys(reduceLiveArtifactPreviewEvent({}, { ...startEvent, previewId: "" })).length === 0);
  const noPath = reduceLiveArtifactPreviewEvent({}, { ...startEvent, artifactPath: "" });
  assert(Object.keys(noPath).length === 0);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
