import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { groupEvidenceForDisplay } from "./evidence-display-groups";
import type { ControlledExcerptPublication } from "./document-grounded-chat";

const doc = { document_id: "d", document_title: "文献", source_file_id: "f", source_file_sha256: "filehash", parse_run_id: "p", projection_id: "projection", document_ir_hash: "ir" };
function row(table: string, id: string, ref: string) {
  return { unit_ref: ref, source_ref: ref, chunk_id: id, source_unit_id: id, page_no: 3, locator: id,
    text: id, content_hash: id, context_completeness: "not_evaluated", source_type: "table_row",
    structural_ref: { unit_kind: "table_row", table_id: table, row_id: id, cell_ids: [id], paired_structure_kind: "html", paired_structure_hash: table, structure_hydration_status: "exact" } };
}
const publication = { document: doc, excerpts: [row("t5", "r1", "a"), row("t5", "r2", "b"), row("t5", "r2", "c"), row("t5", "r3", "d"), row("t5", "r4", "e"), row("t7", "r1", "f"), row("t7", "r2", "g")] } as ControlledExcerptPublication;
// Distinct retrieval locators may point to the exact same canonical table row.
publication.excerpts[2].locator = "another-retrieval-locator";
const beforeGrouping = JSON.stringify(publication);
const grouped = groupEvidenceForDisplay(publication);
assert.equal(grouped.length, 2);
assert.deepEqual(grouped.map((group) => group.rows.length), [4, 2]);
assert.equal(grouped.flatMap((group) => group.rows.flatMap((row) => row.sourceRefs)).length, 7);
assert.equal(JSON.stringify(publication), beforeGrouping);
const differing = structuredClone(publication);
differing.excerpts[2].text += "不同上下文";
assert.equal(groupEvidenceForDisplay(differing)[0].rows.length, 5);
const versions = structuredClone(publication);
versions.excerpts[2].document = { ...doc, parse_run_id: "other-version" };
assert.equal(groupEvidenceForDisplay(versions).length, 3);
const missing = structuredClone(publication);
delete missing.document;
assert.equal(groupEvidenceForDisplay(missing).length, 7);
const paragraphs = { document: doc, excerpts: ["a", "b"].map((ref) => ({ ...row("", "paragraph1", ref), structural_ref: undefined, source_type: "paragraph" })) } as ControlledExcerptPublication;
assert.equal(groupEvidenceForDisplay(paragraphs)[0].rows.length, 1);
console.log("evidence display grouping: passed");

const fixture = JSON.parse(readFileSync(new URL("../../../backend/tests/fixtures/chat_evidence_reading_lprd.json", import.meta.url), "utf8"));
const realPublication = fixture.publication as ControlledExcerptPublication;
const organized = groupEvidenceForDisplay(realPublication, [fixture.expected], fixture.message_id);
assert.equal(organized.length, 4);
assert.deepEqual(organized.map((g) => g.rows.length), [1, 2, 3, 3]);
assert.equal(organized[2].rows[2].relation, "continuation");
assert.equal(organized[3].rows[2].relation, "continuous");
assert.equal(organized.flatMap((g) => g.rows.flatMap((r) => r.sourceRefs)).length, 9);
const originalBytes = JSON.stringify(realPublication);
for (const mutate of [
  (d: any) => { d.message_id = "other-message"; },
  (d: any) => { d.publication_hash = "other-publication"; },
  (d: any) => { d.groups[0].items[0].source_ref = "injected-ref"; },
  (d: any) => { d.groups[0].items[0].content_hash = "injected-hash"; },
  (d: any) => { d.groups[0].document.parse_run_id = "other-parse"; },
  (d: any) => { d.groups[0].label = "新增医学断言"; },
  (d: any) => { d.groups[2].items[2].relation = "continuous"; },
  (d: any) => { d.groups[2].items[2].fragment.fragment_index = 100; },
  (d: any) => { d.groups[3].items[2].range[0] += 1; },
  (d: any) => { d.groups[2].items[2].position[0] = 1; },
  (d: any) => { d.groups[0].items = []; },
  (d: any) => { d.groups[1].items.push(d.groups[0].items[0]); },
]) {
  const altered = structuredClone(fixture.expected);
  mutate(altered);
  assert.deepEqual(groupEvidenceForDisplay(realPublication, [altered], fixture.message_id), groupEvidenceForDisplay(realPublication));
}
assert.equal(JSON.stringify(realPublication), originalBytes);
const partlyMissing = structuredClone(fixture.expected);
partlyMissing.groups[0].kind = "fallback";
partlyMissing.groups[0].items[0].position = null;
assert.equal(groupEvidenceForDisplay(realPublication, [partlyMissing], fixture.message_id).length, 4);
console.log("fixed-version evidence display: original replay and 12 injection/fallback guards passed");

for (const [name, expectedRows] of [["tables", [4, 2]], ["independent", [4, 1]]] as const) {
  const source = JSON.parse(readFileSync(new URL(`../../../backend/tests/fixtures/chat_evidence_reading_${name}.json`, import.meta.url), "utf8"));
  const groups = groupEvidenceForDisplay(source.publication, [source.expected], source.message_id);
  assert.equal(groups.length, 2);
  assert.deepEqual(groups.map((g) => g.rows.length), expectedRows);
  assert.equal(groups.flatMap((g) => g.rows.flatMap((r) => r.sourceRefs)).length, source.publication.excerpts.length);
  if (name === "independent") assert.equal(groups[1].rows[0].excerpt.source_type, "paragraph");
}
console.log("independent-document prose and existing seven-ref table replay passed");
