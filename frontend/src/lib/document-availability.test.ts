/**
 * Document availability presentation contract (Phase 6).
 * Run with: npx tsx src/lib/document-availability.test.ts
 *
 * The three rules that this whole file exists to hold:
 *
 * 1. availability comes from `availability_state` + `ingest_warning_codes`, never
 *    from re-reading `index_status`;
 * 2. `deferred` is its own bucket — it is not "可以问答" and not "正在处理";
 * 3. the internal `ingest_deferred` token is never displayed.
 */
import assert from "node:assert/strict";

import {
  availabilityBadge,
  actionableWarningMessages,
  availabilityBucket,
  activationBlockedReasonLabel,
  canRebuildWithMinerU,
  canQueryDocument,
  canReprocessDocument,
  countByAvailability,
  hasNewerFailedAttempt,
  ingestStageBadge,
  isActivationBlockedDeferred,
  resolveAvailabilityState,
  warningMessages,
} from "./document-availability";

function run() {
  // ── availability_state wins over index_status ───────────────────────
  //
  // This is the load-bearing case: a warned document is deliberately still
  // index_status='success' so that every readiness/recall consumer keeps
  // treating it as usable. Deriving the badge from index_status would erase the
  // warning entirely.
  assert.equal(
    resolveAvailabilityState({
      availability_state: "ready_with_warnings",
      index_status: "success",
      is_searchable: true,
    }),
    "ready_with_warnings",
  );
  assert.equal(availabilityBadge({ availability_state: "ready_with_warnings" }).label, "可以问答 · 部分内容待核对");
  assert.equal(availabilityBadge({ availability_state: "ready_with_warnings" }).tone, "warning");
  // Warnings nearly every document carries do not paint the row as a caution.
  const routine = { availability_state: "ready_with_warnings", ingest_warning_codes: ["program_recognized_unreviewed", "figure_structure_unverified"] };
  assert.deepEqual([availabilityBadge(routine).label, availabilityBadge(routine).tone, availabilityBucket(routine)], ["可以问答", "ready", "ready"]);
  const actionable = { ...routine, ingest_warning_codes: ["program_recognized_unreviewed", "table_structure_unverified"] };
  assert.deepEqual([availabilityBadge(actionable).label, availabilityBucket(actionable)], ["可以问答 · 部分内容待核对", "warning"]);
  assert.equal(availabilityBadge({ ...routine, ingest_warning_codes: ["some_future_code"] }).tone, "warning");
  assert.deepEqual(actionableWarningMessages(actionable), ["表格结构未验证"]);

  // ── in-flight stage labels ─────────────────────────────────────────
  assert.equal(
    ingestStageBadge({
      availability_state: "processing",
      latest_ingest_request_status: "queued",
      latest_ingest_stage: "request_created",
    }).label,
    "等待后台处理",
  );
  assert.equal(
    ingestStageBadge({
      availability_state: "processing",
      latest_ingest_request_status: "running",
      latest_ingest_stage: "request_created",
    }).label,
    "OCR / 解析中",
  );
  assert.equal(
    ingestStageBadge({ availability_state: "processing", latest_ingest_stage: "ir_persisted" }).label,
    "切片 / 索引中",
  );
  assert.equal(
    ingestStageBadge({ availability_state: "processing", latest_ingest_stage: "verified" }).label,
    "校验完成，正在启用",
  );
  assert.equal(
    ingestStageBadge({ availability_state: "ready", latest_ingest_stage: "activated" }).label,
    "可以问答",
    "terminal availability still wins over the stage ledger",
  );

  // ── deferred is not "可以问答" and not "正在处理" ─────────────────────────
  const deferred = availabilityBadge({
    availability_state: "deferred",
    index_status: "ingest_deferred",
    parse_status: "pending",
  });
  assert.equal(deferred.label, "索引暂缓");
  assert.notEqual(deferred.label, "可以问答");
  assert.notEqual(deferred.label, "正在处理");
  // The raw token must never reach the screen.
  assert.doesNotMatch(deferred.label, /ingest_deferred/);
  assert.equal(availabilityBucket({ availability_state: "deferred" }), "deferred");

  // A deferred document holds parse_status='pending' by contract, but nothing is
  // queued — folding it into 处理中 makes a paused deployment look stuck.
  assert.notEqual(availabilityBucket({ availability_state: "deferred", parse_status: "pending" }), "processing");

  // ── legacy rows with no availability_state ──────────────────────────
  assert.equal(resolveAvailabilityState({ index_status: "ingest_deferred" }), "deferred");
  assert.equal(resolveAvailabilityState({ index_status: "success", is_searchable: true }), "ready");
  assert.equal(resolveAvailabilityState({ index_status: "failed" }), "failed");
  assert.equal(resolveAvailabilityState({ index_status: "running" }), "processing");
  assert.equal(resolveAvailabilityState(null), "processing");
  // An unknown value must not be trusted as ready.
  assert.equal(resolveAvailabilityState({ availability_state: "totally_new" }), "processing");

  // ── 问文档 gating ────────────────────────────────────────────────────
  assert.equal(canQueryDocument({ availability_state: "ready" }), true);
  assert.equal(canQueryDocument({ availability_state: "ready_with_warnings" }), true);
  assert.equal(canQueryDocument({ availability_state: "processing" }), false);
  assert.equal(canQueryDocument({ availability_state: "deferred" }), false);
  assert.equal(canQueryDocument({ availability_state: "failed" }), false);

  // ── reprocess gating ────────────────────────────────────────────────
  //
  // Creating a request is exactly what the paused mode exists to prevent, so
  // the button must be disabled rather than failing on click.
  assert.equal(canReprocessDocument({ availability_state: "deferred" }), false);
  assert.equal(canReprocessDocument({ availability_state: "processing" }), false);
  assert.equal(canReprocessDocument({ availability_state: "ready" }), true);
  assert.equal(canReprocessDocument({ availability_state: "failed" }), true);

  // ── verified, waiting for activation ──────────────────────────────
  const shadowBlocked = {
    availability_state: "deferred" as const,
    latest_ingest_failure_code: "shadow_mode_no_activation",
  };
  assert.equal(isActivationBlockedDeferred(shadowBlocked), true);
  assert.equal(availabilityBadge(shadowBlocked).label, "已验证，等待启用");
  assert.match(
    activationBlockedReasonLabel(shadowBlocked.latest_ingest_failure_code),
    /影子模式/,
  );
  assert.equal(
    canRebuildWithMinerU(shadowBlocked, { isLibraryPdf: true, readinessSatisfied: true }),
    true,
  );
  assert.equal(
    canRebuildWithMinerU(shadowBlocked, { isLibraryPdf: true, readinessSatisfied: false }),
    false,
  );
  assert.equal(
    canRebuildWithMinerU(shadowBlocked, { isLibraryPdf: false, readinessSatisfied: true }),
    false,
  );
  assert.equal(
    canRebuildWithMinerU(
      { availability_state: "deferred", latest_ingest_failure_code: "queue_unavailable" },
      { isLibraryPdf: true, readinessSatisfied: true },
    ),
    false,
  );
  assert.equal(
    canRebuildWithMinerU(
      { availability_state: "ready", parse_strategy: "mineru_table_first" },
      { isLibraryPdf: true, readinessSatisfied: true },
    ),
    false,
  );

  // ── warnings ────────────────────────────────────────────────────────
  const messages = warningMessages({
    availability_state: "ready_with_warnings",
    ingest_warning_codes: ["ocr_not_authorized", "graph_failed"],
  });
  assert.equal(messages.length, 2);
  assert.ok(messages[0].includes("OCR"));
  assert.deepEqual(
    warningMessages({
      ingest_warning_codes: ["table_pages_excluded"],
      excluded_page_numbers: [2, 5],
    }),
    ["文档已可用，AI将跳过表格校验失败页面；相关回答可能不完整（已排除第2、5页）"],
  );
  // An unmapped code degrades to the code itself rather than disappearing.
  assert.deepEqual(
    warningMessages({ ingest_warning_codes: ["some_future_code"] }),
    ["some_future_code"],
  );
  assert.deepEqual(warningMessages({}), []);

  // ── previous active + latest failed ─────────────────────────────────
  assert.equal(
    hasNewerFailedAttempt({ active_parse_run_id: "prun-1", latest_parse_run_id: "prun-2" }),
    true,
  );
  assert.equal(
    hasNewerFailedAttempt({ active_parse_run_id: "prun-1", latest_parse_run_id: "prun-1" }),
    false,
  );
  // The server-computed flag wins when present.
  assert.equal(hasNewerFailedAttempt({ has_newer_attempt: false, latest_parse_run_id: "x" }), false);

  // ── the KB admin page's counters ────────────────────────────────────
  const counts = countByAvailability([
    { availability_state: "ready" },
    { availability_state: "ready" },
    { availability_state: "ready_with_warnings" },
    { availability_state: "deferred", parse_status: "pending" },
    { availability_state: "processing" },
    { availability_state: "failed" },
  ]);
  assert.deepEqual(counts, { ready: 2, warning: 1, processing: 1, deferred: 1, failed: 1 });
  // Deferred must not inflate 处理中.
  assert.equal(counts.processing, 1);

  console.log("document availability presentation contract: passed");
}

run();
