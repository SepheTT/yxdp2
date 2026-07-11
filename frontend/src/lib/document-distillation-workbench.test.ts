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

test("admin page declares exactly one primary action element", () => {
  const here = fileURLToPath(new URL(".", import.meta.url));
  const pageSource = readFileSync(
    new URL("../app/(admin)/document-distillation/page.tsx", `file://${here}`).pathname,
    "utf8",
  );
  const matches = pageSource.match(/data-testid="primary-action"/g) ?? [];
  assert.equal(matches.length, 1);
  assert.doesNotMatch(pageSource, /source_manifest/);
  assert.doesNotMatch(pageSource, /source_packet_text/);
  assert.doesNotMatch(pageSource, /model_profile/);
  assert.doesNotMatch(pageSource, /broader_run_status/);
  assert.doesNotMatch(pageSource, /已完成，默认 dry-run 未提交写入/);
  assert.match(pageSource, /加载已有运行/);
  assert.match(pageSource, /模型建议：/);
  assert.match(pageSource, /不能批准知识/);
  assert.match(pageSource, /已对照原 PDF 核实当前证据页码与内容/);
  assert.match(pageSource, /pdf_spot_check_passed/);
  assert.doesNotMatch(pageSource, /placeholder="collection_id"/);
  assert.doesNotMatch(pageSource, />暂存预检<\/Button>/);
  assert.doesNotMatch(pageSource, />审批预检<\/Button>/);
  assert.match(pageSource, /主按钮只推进当前下一步/);
  assert.match(pageSource, /保存中/);
  assert.match(pageSource, /保存失败/);
});

test("success messages distinguish file writes, dry runs, and read-only actions", () => {
  assert.match(getDocumentDistillationActionSuccessMessage("prepare"), /写入本地工作台目录/);
  assert.match(getDocumentDistillationActionSuccessMessage("import-staging"), /数据库变更已回滚/);
  assert.match(getDocumentDistillationActionSuccessMessage("query-source-grounding"), /只读/);
});

if (failed > 0) {
  console.error(`${failed} failed, ${passed} passed`);
  process.exit(1);
}

console.log(`${passed} passed`);
