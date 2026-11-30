/**
 * 资料详情四步处理进度（二院移植）。只展示，不改变能否问答的判定。
 * Run with: node --import tsx --test src/lib/document-processing-steps.test.ts
 */
import assert from "node:assert/strict";
import test from "node:test";
import { resolveDocumentProcessingSteps, type DocumentIngestLike } from "./document-availability";

const statuses = (doc: DocumentIngestLike) =>
  (resolveDocumentProcessingSteps(doc) ?? []).map((step) => `${step.id}:${step.status}`).join(" ");

test("parsing in progress", () => {
  assert.equal(
    statuses({ availability_state: "processing", parse_status: "running", latest_ingest_request_status: "running", latest_ingest_stage: "request_created" }),
    "upload:done parse:active index:pending qa:pending",
  );
});

test("parsed, building retrieval", () => {
  assert.equal(
    statuses({ availability_state: "processing", parse_status: "success", latest_ingest_request_status: "running", latest_ingest_stage: "pg_staged" }),
    "upload:done parse:done index:active qa:pending",
  );
});

test("parse failure stops at parse", () => {
  assert.equal(statuses({ availability_state: "failed", parse_status: "failed", index_status: "failed" }), "upload:done parse:failed index:pending qa:pending");
});

test("index failure after a successful parse", () => {
  assert.equal(statuses({ availability_state: "failed", parse_status: "success", index_status: "failed" }), "upload:done parse:done index:failed qa:pending");
});

test("a retry in progress is not stuck on the old index failure", () => {
  assert.equal(
    statuses({ availability_state: "processing", parse_status: "success", index_status: "failed", latest_ingest_request_status: "running", latest_ingest_stage: "local_projected" }),
    "upload:done parse:done index:active qa:pending",
  );
});

test("deferred pauses retrieval", () => {
  assert.equal(statuses({ availability_state: "deferred", parse_status: "success", index_status: "ingest_deferred" }), "upload:done parse:done index:paused qa:paused");
});

test("source-QA summary wins: available means every step done", () => {
  assert.equal(
    statuses({ availability_state: "processing", parse_status: "running", document_source_qa_summary: { state: "available" } }),
    "upload:done parse:done index:done qa:done",
  );
});

test("ready document", () => {
  assert.equal(statuses({ availability_state: "ready", parse_status: "success", index_status: "success" }), "upload:done parse:done index:done qa:done");
  assert.equal(resolveDocumentProcessingSteps(null), null);
});
