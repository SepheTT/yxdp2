/**
 * The review workbench's left target queue and the projection behind it.
 *
 * Covers the numbers and the selection everyone shares (stable order, a URL that
 * only selects a target it really identifies, N/M/P, and why 新建目标 is blocked),
 * the queue's own behaviour (accessible cards, `run_id` on select, a stale target
 * whose only exit is discard, an execution note that never occupies a card), and
 * the fact that the old header Select is gone from the review layout.
 *
 * Run with: npx tsx src/components/document-distillation/DocumentReviewTargetQueue.dom.test.tsx
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
// This harness compiles JSX with the classic runtime; shared components that do
// not import React themselves need it in scope.
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const currentVersionId = "version-3";

/** Two reviewable targets, one stale target, and the single execution slot. */
const runs = [
  {
    run_id: "run-b-ready",
    run_kind: "targeted_derivation",
    targeted_status: "review_pending",
    objective_text: "妊娠期用药建议",
    review_ready: true,
    expected_current_version_id: currentVersionId,
    candidate_count: 8,
    decided_count: 3,
    updated_at: "2026-07-29T10:00:00Z",
  },
  {
    run_id: "run-a-reviewing",
    run_kind: "targeted_derivation",
    targeted_status: "review_pending",
    objective_text: "哺乳期监测要点",
    review_ready: false,
    expected_current_version_id: currentVersionId,
    candidate_count: 5,
    decided_count: 1,
    // Same timestamp as run-b: only `run_id` may break the tie.
    updated_at: "2026-07-29T10:00:00Z",
  },
  {
    run_id: "run-stale",
    run_kind: "targeted_derivation",
    targeted_status: "review_pending",
    objective_text: "旧版本上的剂量表",
    review_ready: true,
    expected_current_version_id: "version-2",
    candidate_count: 4,
    decided_count: 4,
    updated_at: "2026-07-29T12:00:00Z",
  },
  {
    run_id: "run-executing",
    run_kind: "targeted_derivation",
    targeted_status: "running",
    objective_text: "正在整理的目标",
    review_ready: false,
    expected_current_version_id: currentVersionId,
    candidate_count: 0,
    decided_count: 0,
    updated_at: "2026-07-29T13:00:00Z",
  },
  // A legacy full run is not a target and must never enter the queue.
  {
    run_id: "run-legacy",
    run_kind: "legacy_full",
    targeted_status: null,
    objective_text: "",
    review_ready: true,
    expected_current_version_id: currentVersionId,
    candidate_count: 9,
    decided_count: 9,
    updated_at: "2026-07-29T14:00:00Z",
  },
];

async function run() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { DocumentTargetQueue } = await import("./DocumentTargetQueue");
  const { formatDocumentReviewProgress, projectDocumentReviewWorkspace } = await import(
    "@/lib/document-review-workbench-view-model"
  );
  type WorkspaceRun = (typeof runs)[number];
  const project = (extra: { requestedRunId?: string | null; sourceReady?: boolean } = {}) =>
    projectDocumentReviewWorkspace<WorkspaceRun>({ runs, currentVersionId, ...extra });

  // --- projection -----------------------------------------------------------
  const workspace = project();
  assert.deepEqual(
    workspace.targets.map((target) => target.runId),
    ["run-stale", "run-a-reviewing", "run-b-ready"],
    "newest first, and an equal timestamp falls back to run_id, not array order",
  );
  assert.equal(workspace.executionTarget?.run_id, "run-executing");
  assert.equal(
    workspace.targets.some((target) => target.runId === "run-executing" || target.runId === "run-legacy"),
    false,
    "the execution slot and legacy runs are not reviewable targets",
  );

  const readyTarget = workspace.targets.find((target) => target.runId === "run-b-ready")!;
  assert.equal(readyTarget.reviewed, 3);
  assert.equal(readyTarget.total, 8);
  assert.equal(readyTarget.pending, 5);
  assert.equal(formatDocumentReviewProgress(readyTarget), "已审核 3/8 · 待处理 5");
  assert.equal(readyTarget.statusLabel, "待审核");
  const reviewingTarget = workspace.targets.find((target) => target.runId === "run-a-reviewing")!;
  assert.equal(formatDocumentReviewProgress(reviewingTarget), "已审核 1/5 · 待处理 4");
  assert.equal(reviewingTarget.statusLabel, "审核中");
  assert.equal(reviewingTarget.reviewReady, false);

  const staleTarget = workspace.targets.find((target) => target.runId === "run-stale")!;
  assert.equal(staleTarget.stale, true);
  assert.equal(staleTarget.statusLabel, "已过期");
  assert.equal(staleTarget.reviewReady, false, "a stale target is never review-ready, whatever the run says");

  // Selection: the URL only wins when it names a real target.
  assert.equal(workspace.selectedRunId, "run-b-ready", "no URL target falls back to the newest actionable one");
  assert.equal(project({ requestedRunId: "run-a-reviewing" }).selectedRunId, "run-a-reviewing");
  assert.equal(project({ requestedRunId: "run-stale" }).selectedRunId, "run-stale");
  assert.equal(
    project({ requestedRunId: "run-executing" }).selectedRunId,
    "run-b-ready",
    "the execution run is not selectable, so the fallback stands",
  );
  assert.equal(project({ requestedRunId: "run-missing" }).selectedRunId, "run-b-ready");

  // Creating a target: one serial slot, and a source that is not ready first.
  assert.equal(workspace.canCreateTarget, false);
  assert.equal(
    workspace.createBlockReason,
    "已有一个正在执行或待恢复的目标，完成或放弃后才能新建下一个。",
  );
  assert.match(workspace.executionNote, /正在整理/);
  const parsing = project({ sourceReady: false });
  assert.equal(parsing.canCreateTarget, false);
  assert.match(parsing.createBlockReason, /解析或索引未就绪/, "an unusable source outranks the busy slot");
  const free = projectDocumentReviewWorkspace<WorkspaceRun>({
    runs: runs.filter((entry) => entry.run_id !== "run-executing"),
    currentVersionId,
  });
  assert.equal(free.canCreateTarget, true);
  assert.equal(free.createBlockReason, "");
  assert.equal(free.executionNote, "", "no execution slot means no note to show");

  // --- queue DOM ------------------------------------------------------------
  const selections: string[] = [];
  const discarded: string[] = [];
  const view = render(
    <DocumentTargetQueue
      targets={workspace.targets as never}
      selectedRunId={workspace.selectedRunId}
      onSelectTarget={(runId) => selections.push(runId)}
      executionNote={workspace.executionNote}
      createBlockReason={workspace.createBlockReason}
      createTrigger={<button type="button">新建整理目标</button>}
      onDiscardStaleTarget={(discardRun) => discarded.push((discardRun as unknown as WorkspaceRun).run_id)}
    />,
  );

  const queue = view.getByTestId("document-review-target-queue");
  assert.equal(queue.getAttribute("aria-label"), "整理目标队列");
  const cards = Array.from(queue.querySelectorAll("[data-testid^='target-queue-card-']"));
  assert.deepEqual(
    cards.map((card) => card.getAttribute("data-testid")),
    ["target-queue-card-run-stale", "target-queue-card-run-a-reviewing", "target-queue-card-run-b-ready"],
    "the queue renders the projected order as-is",
  );
  for (const card of cards) {
    assert.equal(card.tagName, "BUTTON", "a target card must be operable by keyboard, not a clickable div");
    assert.match(card.getAttribute("aria-label") || "", /^选择整理目标：/);
  }
  const selectedCard = view.getByTestId("target-queue-card-run-b-ready");
  assert.equal(selectedCard.getAttribute("aria-current"), "true");
  assert.match(selectedCard.textContent || "", /已审核 3\/8 · 待处理 5/);
  assert.match(selectedCard.textContent || "", /当前审核/);
  assert.equal(view.getByTestId("target-queue-card-run-a-reviewing").getAttribute("aria-current"), null);
  assert.match(view.getByTestId("target-queue-card-run-a-reviewing").textContent || "", /审核中/);
  assert.match(view.getByTestId("target-queue-create-blocked").textContent || "", /完成或放弃后才能新建下一个/);
  assert.ok(view.getByText("新建整理目标"), "the create trigger stays in the queue header");

  // Selecting passes the run_id, and only that.
  fireEvent.click(view.getByTestId("target-queue-card-run-a-reviewing"));
  fireEvent.click(view.getByTestId("target-queue-card-run-stale"));
  assert.deepEqual(selections, ["run-a-reviewing", "run-stale"]);

  // The stale target explains itself and offers discard as its only exit.
  const staleCard = view.getByTestId("target-queue-card-run-stale");
  assert.match(staleCard.textContent || "", /已过期/);
  const staleItem = staleCard.closest("li")!;
  assert.match(view.getByTestId("target-queue-stale-run-stale").textContent || "", /不能继续审核或发布/);
  const staleActions = Array.from(staleItem.querySelectorAll("button")).filter((button) => button !== staleCard);
  assert.deepEqual(
    staleActions.map((button) => (button.textContent || "").trim()),
    ["放弃并重新整理"],
    "a stale target must not offer any continue/publish action",
  );
  fireEvent.click(view.getByTestId("target-queue-discard-run-stale"));
  assert.deepEqual(discarded, ["run-stale"]);

  // The execution slot is a footer note, never a card competing for review.
  const note = view.getByTestId("target-queue-execution-note");
  assert.match(note.textContent || "", /正在整理/);
  assert.equal(note.closest("li"), null, "the execution note must live outside the target list");
  assert.equal(
    cards.some((card) => card.contains(note)),
    false,
  );
  assert.equal(
    (queue.textContent || "").includes("正在整理的目标"),
    false,
    "the executing run's objective must not read as a reviewable target",
  );

  view.rerender(
    <DocumentTargetQueue targets={[] as never} selectedRunId="" onSelectTarget={() => {}} />,
  );
  assert.ok(view.getByText("当前没有待审核目标。"));
  assert.equal(view.queryByTestId("target-queue-execution-note"), null);
  cleanup();

  // --- the old header Select is gone from the review layout ------------------
  const pagePath = path.join(
    path.dirname(fileURLToPath(import.meta.url)),
    "../../app/(admin)/document-distillation/documents/[documentId]/page.tsx",
  );
  const pageSource = readFileSync(pagePath, "utf8");
  const occurrences = pageSource.split('data-testid="document-target-queue"').length - 1;
  assert.equal(occurrences, 1, "the legacy target Select should exist in exactly one place");
  const legacyIndex = pageSource.indexOf('data-testid="document-target-queue"');
  const guard = pageSource.slice(Math.max(0, legacyIndex - 200), legacyIndex);
  assert.match(
    guard,
    /tab !== "review" &&[^?]*\?\s*<div[^>]*$/,
    "the legacy Select must be rendered only on the non-review branch",
  );

  console.log("DocumentReviewTargetQueue DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
