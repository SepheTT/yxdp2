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

/** The document's current source anchor — the only thing that stales a target. */
const currentSource = {
  source_run_id: "source-2",
  parse_run_id: "parse-2",
  document_ir_hash: "sha256:ir-2",
};

const anchored = {
  run_kind: "targeted_derivation",
  source_run_id: "source-2",
  source_parse_run_id: "parse-2",
  source_document_ir_hash: "sha256:ir-2",
};

/**
 * A saved target, two reviewable targets, an old-source target, the single
 * execution slot, and a legacy run that is not a target at all.
 */
const targets = [
  {
    run: {
      ...anchored,
      run_id: "run-b-ready",
      targeted_status: "review_pending",
      objective_text: "妊娠期用药建议",
      review_ready: true,
      candidate_count: 8,
      decided_count: 3,
      updated_at: "2026-07-29T10:00:00Z",
    },
    target_result: null,
  },
  {
    run: {
      ...anchored,
      run_id: "run-a-reviewing",
      targeted_status: "review_pending",
      objective_text: "哺乳期监测要点",
      review_ready: false,
      candidate_count: 5,
      decided_count: 1,
      // Same timestamp as run-b: only `run_id` may break the tie.
      updated_at: "2026-07-29T10:00:00Z",
    },
    target_result: null,
  },
  {
    run: {
      ...anchored,
      run_id: "run-saved",
      targeted_status: "review_pending",
      objective_text: "已保存的剂量要点",
      review_ready: true,
      candidate_count: 6,
      decided_count: 6,
      updated_at: "2026-07-29T11:00:00Z",
    },
    target_result: {
      target_result_id: "result-saved",
      status: "saved" as const,
      revision: 2,
      accepted_item_count: 6,
      updated_at: "2026-07-29T11:00:00Z",
    },
  },
  {
    run: {
      ...anchored,
      run_id: "run-stale",
      // An *older source* target: its own anchor no longer matches.
      source_parse_run_id: "parse-1",
      source_document_ir_hash: "sha256:ir-1",
      targeted_status: "review_pending",
      objective_text: "旧原文上的剂量表",
      review_ready: true,
      candidate_count: 4,
      decided_count: 4,
      updated_at: "2026-07-29T12:00:00Z",
    },
    target_result: null,
  },
  {
    run: {
      ...anchored,
      run_id: "run-executing",
      targeted_status: "running",
      objective_text: "正在整理的目标",
      review_ready: false,
      candidate_count: 0,
      decided_count: 0,
      updated_at: "2026-07-29T13:00:00Z",
    },
    target_result: null,
  },
  {
    run: {
      run_id: "run-legacy",
      run_kind: "legacy_full",
      targeted_status: null,
      objective_text: "",
      review_ready: true,
      candidate_count: 9,
      decided_count: 9,
      updated_at: "2026-07-29T14:00:00Z",
    },
    target_result: null,
  },
];

async function run() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { DocumentTargetQueue } = await import("./DocumentTargetQueue");
  const { formatDocumentReviewProgress, projectDocumentReviewWorkspace } = await import(
    "@/lib/document-review-workbench-view-model"
  );
  type WorkspaceRun = (typeof targets)[number]["run"];
  const project = (
    extra: {
      requestedRunId?: string | null;
      sourceReady?: boolean;
      updatedSinceCurrentTargetResultIds?: string[];
    } = {},
  ) =>
    projectDocumentReviewWorkspace<WorkspaceRun>({
      targets: targets as never,
      currentSource,
      ...extra,
    });

  // --- projection -----------------------------------------------------------
  const workspace = project();
  assert.deepEqual(
    workspace.targets.map((target) => target.runId),
    ["run-executing", "run-stale", "run-saved", "run-a-reviewing", "run-b-ready"],
    "newest first, and an equal timestamp falls back to run_id, not array order",
  );
  assert.equal(workspace.executionTarget?.run_id, "run-executing");
  assert.equal(
    workspace.targets.some((target) => target.runId === "run-legacy"),
    false,
    "a legacy full run is not a target",
  );

  const readyTarget = workspace.targets.find((target) => target.runId === "run-b-ready")!;
  assert.equal(readyTarget.reviewed, 3);
  assert.equal(readyTarget.total, 8);
  assert.equal(readyTarget.pending, 5);
  assert.equal(formatDocumentReviewProgress(readyTarget), "已审核 3/8 · 待处理 5");
  assert.equal(readyTarget.status, "review_pending");
  assert.equal(readyTarget.statusLabel, "待审核");
  assert.equal(readyTarget.expectedResultRevision, null, "never saved yet, so no revision to guard");
  const reviewingTarget = workspace.targets.find((target) => target.runId === "run-a-reviewing")!;
  assert.equal(formatDocumentReviewProgress(reviewingTarget), "已审核 1/5 · 待处理 4");
  assert.equal(reviewingTarget.statusLabel, "审核中");
  assert.equal(reviewingTarget.reviewReady, false);

  // 已保存 comes from the target *result*, and it stays reviewable.
  const savedTarget = workspace.targets.find((target) => target.runId === "run-saved")!;
  assert.equal(savedTarget.status, "saved");
  assert.equal(savedTarget.statusLabel, "已独立保存");
  assert.equal(savedTarget.reviewReady, true, "saving is not terminal: the target can be reviewed again");
  assert.equal(savedTarget.expectedResultRevision, 2, "the next save's CAS value comes from the server");
  assert.equal(savedTarget.hasUpdateForMerge, false);
  assert.deepEqual(
    workspace.mergeableTargets.map((target) => target.runId),
    ["run-saved"],
    "only a saved, non-stale target may be merged",
  );
  assert.equal(workspace.canMerge, true);
  assert.equal(workspace.savedCount, 1);
  assert.equal(
    workspace.reviewPendingCount,
    2,
    "待审核 counts only targets waiting for a reviewer — never saved, running or stale ones",
  );
  assert.equal(
    project({ updatedSinceCurrentTargetResultIds: ["result-saved"] }).targets.find(
      (target) => target.runId === "run-saved",
    )!.hasUpdateForMerge,
    true,
    "re-saved after the merge that used it → 有更新待合并",
  );

  // Only the source anchor stales a target.
  const staleTarget = workspace.targets.find((target) => target.runId === "run-stale")!;
  assert.equal(staleTarget.stale, true);
  assert.equal(staleTarget.statusLabel, "原文已变化");
  assert.equal(staleTarget.reviewReady, false, "a stale target is never review-ready, whatever the run says");
  assert.equal(
    projectDocumentReviewWorkspace<WorkspaceRun>({ targets: targets as never, currentSource: null }).targets.find(
      (target) => target.runId === "run-stale",
    )!.stale,
    false,
    "with no resolvable source there is nothing to compare against, so nothing is declared stale",
  );

  // Selection: the URL only wins when it names a real target.
  assert.equal(workspace.selectedRunId, "run-b-ready", "no URL target falls back to a reviewable pending one");
  assert.equal(project({ requestedRunId: "run-a-reviewing" }).selectedRunId, "run-a-reviewing");
  assert.equal(project({ requestedRunId: "run-stale" }).selectedRunId, "run-stale");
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
  // Saved, reviewable and old-source targets do not hold the slot.
  const free = projectDocumentReviewWorkspace<WorkspaceRun>({
    targets: targets.filter((entry) => entry.run.run_id !== "run-executing") as never,
    currentSource,
  });
  assert.equal(free.canCreateTarget, true, "a saved or stale target must not block the next objective");
  assert.equal(free.createBlockReason, "");
  assert.equal(free.executionNote, "", "no execution slot means no note to show");
  const noSaved = projectDocumentReviewWorkspace<WorkspaceRun>({
    targets: targets.filter((entry) => entry.run.run_id !== "run-saved") as never,
    currentSource,
  });
  assert.equal(noSaved.canMerge, false);
  assert.match(noSaved.mergeBlockReason, /先在底部保存这个目标的审核结果/);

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
    [
      "target-queue-card-run-executing",
      "target-queue-card-run-stale",
      "target-queue-card-run-saved",
      "target-queue-card-run-a-reviewing",
      "target-queue-card-run-b-ready",
    ],
    "every target a person can still see is locatable in the queue, in projected order",
  );
  assert.match(
    view.getByTestId("target-queue-status-run-saved").textContent || "",
    /已独立保存/,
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
  assert.match(staleCard.textContent || "", /原文已变化/);
  const staleItem = staleCard.closest("li")!;
  assert.match(
    view.getByTestId("target-queue-stale-run-stale").textContent || "",
    /不能继续审核、保存或合并/,
  );
  const staleActions = Array.from(staleItem.querySelectorAll("button")).filter((button) => button !== staleCard);
  assert.deepEqual(
    staleActions.map((button) => (button.textContent || "").trim()),
    ["放弃并重新整理"],
    "a stale target must not offer any continue/publish action",
  );
  fireEvent.click(view.getByTestId("target-queue-discard-run-stale"));
  assert.deepEqual(discarded, ["run-stale"]);

  // The execution slot is also a footer note, so its state is stated twice
  // deliberately: the card locates it, the note explains why 新建 is blocked.
  const note = view.getByTestId("target-queue-execution-note");
  assert.match(note.textContent || "", /正在整理/);
  assert.equal(note.closest("li"), null, "the execution note must live outside the target list");
  assert.equal(
    cards.some((card) => card.contains(note)),
    false,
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
