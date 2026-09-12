import assert from "node:assert/strict";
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
