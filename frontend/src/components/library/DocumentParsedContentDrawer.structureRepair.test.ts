import assert from "node:assert/strict";

import { structureCandidateOriginalText } from "./DocumentParsedContentDrawer";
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

console.log("DocumentParsedContentDrawer structure repair tests passed");
