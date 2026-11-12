/** Run with: npx tsx src/lib/document-repair-workspace.test.ts */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const component = readFileSync(
  new URL("../components/document-distillation/DocumentRepairWorkspace.tsx", import.meta.url),
  "utf8",
);
const page = readFileSync(
  new URL("../app/(admin)/document-distillation/documents/[documentId]/page.tsx", import.meta.url),
  "utf8",
);
const feedback = readFileSync(
  new URL("../components/document-distillation/DocumentFeedbackWorkspace.tsx", import.meta.url),
  "utf8",
);

const tests: Array<[string, () => void]> = [
  ["repair state has one primary action marker", () => {
    assert.equal((component.match(/data-testid="repair-primary-action"/g) || []).length, 1);
  }],
  ["full evidence is rendered without hover-only truncation", () => {
    assert.match(component, /whitespace-pre-wrap/);
    assert.doesNotMatch(component, /line-clamp|truncate.*source_text|quote_excerpt/);
  }],
  ["creator cannot see the approve action", () => {
    assert.match(component, /activeRevision\.created_by !== currentUserId/);
    assert.match(component, /创建人不能批准自己的草案/);
  }],
  ["activation and case completion remain distinct", () => {
    assert.match(component, /修复处理中/);
    assert.match(component, /再处理一个问题/);
    assert.match(component, /完成此反馈/);
    assert.match(component, /知识修复已生效，Skill 暂不可用/);
  }],
  ["document feedback routes to repair without the old manual backend workflow", () => {
    assert.match(page, /tab === "feedback".*<DocumentFeedbackWorkspace/);
    assert.match(page, /cases=\{detail\.remediation_cases\} initialCaseId=\{caseId\}/);
    assert.match(feedback, /import \{ caseStatusLabel, DocumentRepairWorkspace \}/);
    assert.match(feedback, /selectedCase \? <DocumentRepairWorkspace/);
    assert.match(feedback, /runId=\{selectedCase\.run_id\} currentUserId=\{currentUserId\} cases=\{\[selectedCase\]\} initialCaseId=\{selectedCase\.case_id\}/);
    assert.doesNotMatch(page, /通过草案|暂存待审|激活替换|请先在知识审核中批准修复项/);
    assert.doesNotMatch(feedback, /通过草案|暂存待审|激活替换|请先在知识审核中批准修复项/);
  }],
  ["business labels replace backend state names", () => {
    assert.match(component, /待处理/);
    assert.match(component, /草案待复核/);
    assert.match(component, /已生效/);
    assert.doesNotMatch(component, />awaiting_review<|>staged<|capsule|stable_item_key/);
  }],
];

let failed = 0;
for (const [name, run] of tests) {
  try {
    run();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.error(`  ✗ ${name}`);
    console.error(error);
  }
}

if (failed) process.exit(1);
console.log(`${tests.length} passed`);
