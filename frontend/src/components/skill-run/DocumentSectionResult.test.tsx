import assert from "node:assert/strict";
import React from "react";
const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (value: React.ReactNode) => string };
import { DocumentSectionResult } from "./DocumentSectionResult";
const html = renderToStaticMarkup(<DocumentSectionResult value={{ kind: "document_sections/v1", columns: ["药名"], rows: [{ cells: { 药名: "药甲" }, status: "需人工", basis: [{ document_name: "资料", page_no: 2, quote: "逐字原文" }], origins: [{ item_key: "段一" }] }], completion: { status: "partial" }, sections: [{ item_key: "段一", section_path: ["章节"], pages: [1, 2], status: "partial", row_count: 1, reason: "boundary_pending", gaps: [], needs_manual: true, gap_units: [{ unit_id: "missing-body", page_no: 2 }] }, { item_key: "段二", pages: [3], status: "no_entries_declared", row_count: 0 }] }} />);
for (const text of ["已汇总，部分段需人工核对", "逐段完成清单", "无条目（模型声明）", "逐字原文", "药甲", "边界待补", "不证明条目已穷尽", "第1段", "missing-body", "需人工核对"]) assert.ok(html.includes(text), text);
console.log("DocumentSectionResult passed");
