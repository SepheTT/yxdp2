/**
 * Run with: npx tsx src/lib/document-distillation-workbench.test.ts
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  getDocumentDistillationActionSuccessMessage,
  getDocumentDistillationPrimaryAction,
  hasForbiddenDocumentDistillationContent,
} from "./document-distillation-workbench";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
  }
}

console.log("document-distillation-workbench tests:");

test("maps each state to exactly one primary action", () => {
  const states = [
    "upload_source",
    "preflight",
    "start",
    "retry",
    "review_content",
    "create_source_manifest",
    "seal_raw_output",
    "parse_raw_output",
    "create_reviewer_decisions",
    "validate_pack",
    "remediate_validation",
    "import_staging",
    "export_db_reviewer_pack",
    "apply_db_review_decisions",
    "query_source_grounding",
  ];
  for (const next_action of states) {
    const action = getDocumentDistillationPrimaryAction({ next_action });
    assert.equal(typeof action.kind, "string", next_action);
    assert.equal(typeof action.label, "string", next_action);
    assert.ok(action.label.length > 0, next_action);
  }
});

test("does not point failed validation at staging import", () => {
  const action = getDocumentDistillationPrimaryAction({ next_action: "remediate_validation" });
  assert.notEqual(action.kind, "import-staging");
});

test("detects forbidden source text response keys recursively", () => {
  assert.equal(
    hasForbiddenDocumentDistillationContent({
      result: [{ source_refs: [{ quote_hash: "sha256:x" }] }],
    }),
    false,
  );
  assert.equal(
    hasForbiddenDocumentDistillationContent({
      result: [{ source_refs: [{ quote_excerpt: "逐字源文" }] }],
    }),
    true,
  );
  assert.equal(
    hasForbiddenDocumentDistillationContent({
      result: { nested: { claim_text: "模型改写 claim" } },
    }),
    true,
  );
  assert.equal(
    hasForbiddenDocumentDistillationContent({
      result: { nested: { section: "禁止泄露源文段落" } },
    }),
    true,
  );
});

test("document-first workspace removes internal identifiers and duplicate approval", () => {
  const here = fileURLToPath(new URL(".", import.meta.url));
  const pageSource = readFileSync(
    new URL("../app/(admin)/document-distillation/page.tsx", `file://${here}`).pathname,
    "utf8",
  );
  const intakeSource = readFileSync(
    new URL("../components/document-distillation/DocumentDistillationIntakeDialog.tsx", `file://${here}`).pathname,
    "utf8",
  );
  const detailSource = readFileSync(
    new URL("../app/(admin)/document-distillation/documents/[documentId]/page.tsx", `file://${here}`).pathname,
    "utf8",
  );
  const reviewSource = readFileSync(
    new URL("../components/document-distillation/DocumentContentReview.tsx", `file://${here}`).pathname,
    "utf8",
  );
  assert.match(intakeSource, /triggerTestId = "primary-action"/);
  assert.equal((intakeSource.match(/data-testid=\{triggerTestId\}/g) ?? []).length, 1);
  // `runId` sat in this list while the page was a document overview, which had
  // no business addressing a single run. 文档知识任务 is a queue whose rows *are*
  // runs — 打开审核 must deep-link to one — so what is guarded here is the
  // user-visible vocabulary and the internal ids, not the identifier a row
  // carries in state. 运行标识 (the label) is still banned.
  assert.doesNotMatch(pageSource, /运行标识|collection_id|manifest_id/);
  assert.doesNotMatch(pageSource, /source_manifest/);
  assert.doesNotMatch(pageSource, /source_packet_text/);
  assert.doesNotMatch(pageSource, /model_profile/);
  assert.doesNotMatch(pageSource, /broader_run_status/);
  assert.match(pageSource, /文档知识/);
  // The document page now treats a saved target as work to merge, not as a
  // direct replacement for the document's current result.
  assert.match(detailSource, /DocumentTargetMergeDrawer/);
  assert.match(detailSource, /saveDocumentTargetResult/);
  assert.match(detailSource, /kind: "save-target"/);
  assert.doesNotMatch(detailSource, /publishReviewedDocumentVersion/);
  assert.match(reviewSource, /statement_text/);
  assert.match(reviewSource, /pdf_spot_check_passed/);
  assert.match(reviewSource, /保存后这个目标可以参加合并发布；当前整理结果不变/);
  assert.match(reviewSource, /kind: "save-target"/);
  assert.doesNotMatch(reviewSource, /publishReviewedDocumentVersion/);
  assert.doesNotMatch(reviewSource, /selectedApprovalIds|批准所选/);
  assert.equal((reviewSource.match(/data-testid="review-primary-action"/g) ?? []).length, 1);
});

test("success messages distinguish file writes, dry runs, and read-only actions", () => {
  assert.match(getDocumentDistillationActionSuccessMessage("prepare"), /处理资料已准备完成/);
  assert.match(getDocumentDistillationActionSuccessMessage("import-staging"), /知识审核内容已准备完成/);
  assert.match(getDocumentDistillationActionSuccessMessage("query-source-grounding"), /审核通过的知识/);
});

if (failed > 0) {
  console.error(`${failed} failed, ${passed} passed`);
  process.exit(1);
}

console.log(`${passed} passed`);
