import assert from "node:assert/strict";

import { structureCandidateOriginalText, visualTableSuggestionPrefill } from "./DocumentParsedContentDrawer";
import {
  ApiRequestError,
  getLibraryStructureRepairSourceLocation,
} from "../../lib/api";

assert.equal(
  structureCandidateOriginalText({
    kind: "text",
    id: "block-first",
    text: "仅第一个派生块",
    structure_candidate: {
      candidate_kind: "table",
      status: "review_required",
      candidate_hash: "sha256:candidate",
      detector_version: "v1",
      parse_run_id: "parse-1",
      source_item_id: "mineru_p4_i22",
      source_item_type: "code",
      source_item_content_hash: "sha256:item",
      text: "完整 MinerU source item 文本",
      reason_codes: ["mineru_code_in_pdf"],
      derived_blocks: [{ block_id: "block-first" }, { block_id: "block-remainder" }],
      raw_artifact_hash: "sha256:raw",
      document_ir_hash: "sha256:ir",
    },
  }),
  "完整 MinerU source item 文本",
);

assert.deepEqual(
  getLibraryStructureRepairSourceLocation(new ApiRequestError(
    422,
    "source_text_not_verified",
    "source_text_not_verified",
    "source_text_not_verified",
    {
      code: "source_text_not_verified",
      location: { field: "matrix", row: 3, column: 2 },
    },
  )),
  { field: "matrix", index: undefined, row: 3, column: 2 },
);

const visualPrefill = visualTableSuggestionPrefill({
  candidate_kind: "table",
  status: "review_required",
  candidate_hash: "sha256:candidate",
  detector_version: "v1",
  parse_run_id: "parse-1",
  source_item_id: "mineru_p4_i22",
  source_item_type: "code",
  source_item_content_hash: "sha256:item",
  text: "完整 MinerU source item 文本",
  reason_codes: ["mineru_code_in_pdf"],
  derived_blocks: [{ block_id: "block-first" }],
  raw_artifact_hash: "sha256:raw",
  document_ir_hash: "sha256:ir",
  visual_suggestion: {
    status: "suggested",
    validation: { valid: true },
    source_token_alignment: { status: "matched" },
    candidate: {
      structure_kind: "table",
      row_count: 3,
      column_count: 2,
      caption: [{ text: "表1 诊断标准" }],
      cells: [
        { row_index: 1, column_index: 1, text: "诊断标准" },
        { row_index: 1, column_index: 2, text: "阈值" },
        { row_index: 2, column_index: 1, text: "有症状", rowspan: 2 },
        { row_index: 2, column_index: 2, text: "≥11.1 mmol/L" },
        { row_index: 3, column_index: 2, text: "≥7.0 mmol/L" },
      ],
      footnotes: [{ text: "注：空腹至少8 h" }],
    },
  },
});

assert.deepEqual(visualPrefill?.matrix, [
  ["诊断标准", "阈值"],
  ["有症状", "≥11.1 mmol/L"],
  ["^", "≥7.0 mmol/L"],
]);
assert.equal(visualPrefill?.caption, "表1 诊断标准");
assert.equal(visualPrefill?.footnote, "注：空腹至少8 h");
assert.equal(visualPrefill?.suggestionStatus, "suggested");
assert.equal(visualPrefill?.needsHumanReview, false);

const reviewPrefill = visualTableSuggestionPrefill({
  candidate_kind: "table",
  status: "review_required",
  candidate_hash: "sha256:candidate",
  detector_version: "v1",
  parse_run_id: "parse-1",
  source_item_id: "mineru_p4_i22",
  source_item_type: "code",
  source_item_content_hash: "sha256:item",
  text: "完整 MinerU source item 文本",
  reason_codes: ["mineru_code_in_pdf"],
  derived_blocks: [{ block_id: "block-first" }],
  raw_artifact_hash: "sha256:raw",
  document_ir_hash: "sha256:ir",
  visual_suggestion: {
    status: "review_required",
    validation: { valid: true, warnings: ["visual_table_key_token_inventory_incomplete"] },
    source_token_alignment: { status: "matched" },
    candidate: visualPrefill ? {
      structure_kind: "table",
      row_count: visualPrefill.rowCount,
      column_count: visualPrefill.columnCount,
      cells: [
        { row_index: 1, column_index: 1, text: "诊断标准" },
        { row_index: 1, column_index: 2, text: "阈值" },
        { row_index: 2, column_index: 1, text: "有症状", rowspan: 2 },
        { row_index: 2, column_index: 2, text: "≥11.1 mmol/L" },
        { row_index: 3, column_index: 2, text: "≥7.0 mmol/L" },
      ],
    } : undefined,
  },
});
assert.equal(reviewPrefill?.suggestionStatus, "review_required");
assert.equal(reviewPrefill?.needsHumanReview, true);

console.log("DocumentParsedContentDrawer structure repair tests passed");
