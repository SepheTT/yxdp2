import assert from "node:assert/strict";

import {
  parseTableRepairTsv,
  structureCandidateOriginalText,
} from "./DocumentParsedContentDrawer";

const parsed = parseTableRepairTsv(
  "危险因素\t预防建议\n呼吸衰竭\t使用PPIs\n凝血功能障碍\t^",
);
assert.equal(parsed.error, null);
assert.equal(parsed.rowCount, 3);
assert.equal(parsed.columnCount, 2);
assert.equal(parsed.inheritedCount, 1);
assert.deepEqual(parsed.matrix[2], ["凝血功能障碍", "^"]);

assert.match(
  parseTableRepairTsv("危险因素\t预防建议\n呼吸衰竭").error || "",
  /列数必须一致/,
);
assert.match(
  parseTableRepairTsv("危险因素\t^\n呼吸衰竭\t建议").error || "",
  /表头不能为空/,
);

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

console.log("DocumentParsedContentDrawer structure repair TSV tests passed");
