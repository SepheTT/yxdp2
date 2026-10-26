import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
const { render, cleanup, within } = require("@testing-library/react");
const { PatientRecordReport } = require("./PatientRecordReport");
const view = render(<PatientRecordReport report={{ encounter_ref: { encounter_id: "e", version_id: "v" },
  facts: [], issues: [], gaps: [], ledger_status: "partial", record_evidence_status: "partial",
  basis_status: "not_found", clinical_review_status: "pending_pharmacist_review", ledger: [
    { entry_id: "unknown", name: "合成未知药", source_role: "order", verdict: "class_confirmation_required", reason: "类别无法确定，需药师确认" },
    { entry_id: "unchecked", name: "合成范围内药", source_role: "order", verdict: "not_checked", reason: "缺少适用检查材料" },
  ] }} />);
assert.match(within(view.getByRole("table", { name: "需人工确认药物类别" })).getByText("合成未知药").textContent, /合成未知药/);
assert.equal(within(view.getByRole("table", { name: "没查成" })).queryByText("合成未知药"), null);
assert.ok(within(view.getByRole("table", { name: "没查成" })).getByText("合成范围内药"));
cleanup();
console.log("Patient report: unresolved class visible separately from unchecked medication passed");
