/**
 * PlatformAuthoringPanel data flow tests.
 * Validates that structured array editing produces correct StructuredDraftObject output.
 * Run with: npx tsx src/components/skill-editor/PlatformAuthoringPanel.test.ts
 */
import assert from "node:assert/strict";
import type { StructuredDraftObject } from "./types";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e}`);
    failed++;
  }
}

// Mirror the helper logic used in the component
function asStructuredRecord(value: StructuredDraftObject): Record<string, unknown> {
  if (value && value !== null) return { ...value };
  return {};
}

function updateArrayField(
  draft: StructuredDraftObject,
  fieldName: string,
  items: Record<string, unknown>[],
): StructuredDraftObject {
  const record = asStructuredRecord(draft);
  if (items.length > 0) {
    record[fieldName] = items;
  } else {
    delete record[fieldName];
  }
  return Object.keys(record).length > 0 ? record : undefined;
}

function extractArrayField(
  draft: StructuredDraftObject,
  fieldName: string,
): Record<string, unknown>[] {
  if (!draft || draft === null) return [];
  const arr = (draft as Record<string, unknown>)[fieldName];
  return Array.isArray(arr)
    ? arr.filter((item) => item && typeof item === "object") as Record<string, unknown>[]
    : [];
}

// ─── Tests ──────────────────────────────────────────────────────────

console.log("PlatformAuthoringPanel data flow tests:");

test("extractArrayField from undefined draft returns empty", () => {
  assert.deepStrictEqual(extractArrayField(undefined, "sections"), []);
  assert.deepStrictEqual(extractArrayField(null, "sections"), []);
});

test("extractArrayField from draft with array returns items", () => {
  const draft: StructuredDraftObject = {
    schema_id: "test",
    sections: [{ code: "admission" }, { code: "discharge" }],
  };
  const items = extractArrayField(draft, "sections");
  assert.equal(items.length, 2);
  assert.equal(items[0].code, "admission");
});

test("updateArrayField adds items to draft", () => {
  const draft: StructuredDraftObject = { schema_id: "test" };
  const result = updateArrayField(draft, "sections", [
    { code: "admission", section_type: "入院记录" },
  ]);
  assert.ok(result);
  assert.equal((result as Record<string, unknown>).schema_id, "test");
  const sections = (result as Record<string, unknown>).sections as unknown[];
  assert.equal(sections.length, 1);
});

test("updateArrayField with empty items removes field", () => {
  const draft: StructuredDraftObject = {
    schema_id: "test",
    sections: [{ code: "x" }],
  };
  const result = updateArrayField(draft, "sections", []);
  assert.ok(result);
  assert.equal((result as Record<string, unknown>).schema_id, "test");
  assert.equal((result as Record<string, unknown>).sections, undefined);
});

test("updateArrayField on empty draft with empty items returns undefined", () => {
  const result = updateArrayField(undefined, "sections", []);
  assert.equal(result, undefined);
});

test("section_schema round-trip: add section, read back, modify, read back", () => {
  let draft: StructuredDraftObject = { schema_id: "inpatient_cn_base_v1" };

  // Add 2 sections
  draft = updateArrayField(draft, "sections", [
    { code: "admission_note", section_type: "入院记录", checklist_category: "入院记录" },
    { code: "discharge_note", section_type: "出院记录", checklist_category: "出院记录" },
  ]);
  const items = extractArrayField(draft, "sections");
  assert.equal(items.length, 2);
  assert.equal(items[0].code, "admission_note");

  // Modify one section (simulates inline edit)
  const updatedItems = [...items];
  updatedItems[1] = { ...updatedItems[1], scan_pattern: "出院.*记录" };
  draft = updateArrayField(draft, "sections", updatedItems);
  const items2 = extractArrayField(draft, "sections");
  assert.equal(items2[1].scan_pattern, "出院.*记录");
  assert.equal(items2[0].code, "admission_note"); // unchanged
});

test("facts_contract round-trip: add outputs, verify structure", () => {
  let draft: StructuredDraftObject = { contract_id: "chart_qc_inpatient_v1" };
  draft = updateArrayField(draft, "outputs", [
    { checklist_category: "病案首页", result_file_key: "binganshouye" },
    { checklist_category: "入院记录", result_file_key: "ruyuanjilu" },
  ]);
  const items = extractArrayField(draft, "outputs");
  assert.equal(items.length, 2);
  assert.equal(items[0].result_file_key, "binganshouye");
});

test("report_template round-trip: add sections with keys", () => {
  let draft: StructuredDraftObject = {
    template_id: "chart_qc_v1",
    header: { title: "病历质控报告" },
  };
  draft = updateArrayField(draft, "sections", [
    { key: "summary", title: "摘要" },
    { key: "findings", title: "发现", severity_filter: "high" },
  ]);
  const items = extractArrayField(draft, "sections");
  assert.equal(items.length, 2);
  assert.equal(items[1].severity_filter, "high");
  // Verify header untouched
  assert.deepStrictEqual(
    (draft as Record<string, unknown>).header,
    { title: "病历质控报告" },
  );
});

test("reorder simulation: move item up", () => {
  const items = [
    { code: "a" },
    { code: "b" },
    { code: "c" },
  ];
  // Move index 2 up to index 1
  const reordered = [...items];
  [reordered[1], reordered[2]] = [reordered[2], reordered[1]];
  assert.equal(reordered[0].code, "a");
  assert.equal(reordered[1].code, "c");
  assert.equal(reordered[2].code, "b");
});

test("delete simulation: remove middle item", () => {
  const items = [
    { code: "a" },
    { code: "b" },
    { code: "c" },
  ];
  const filtered = items.filter((_, i) => i !== 1);
  assert.equal(filtered.length, 2);
  assert.equal(filtered[0].code, "a");
  assert.equal(filtered[1].code, "c");
});

test("JSON sync: structured edit produces valid JSON", () => {
  let draft: StructuredDraftObject = { schema_id: "test" };
  draft = updateArrayField(draft, "sections", [
    { code: "x", section_type: "测试" },
  ]);
  // Should be valid JSON
  const json = JSON.stringify(draft);
  const parsed = JSON.parse(json);
  assert.equal(parsed.schema_id, "test");
  assert.equal(parsed.sections[0].code, "x");
});

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);
