/**
 * Visual structure repair editor contract.
 * Run with: npx tsx src/components/library/DocumentParsedContentDrawer.structureRepair.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLTextAreaElement: dom.window.HTMLTextAreaElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "admin-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(dom.window, "confirm", { value: () => true, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, {
    value() { return false; },
    configurable: true,
  });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis.URL, "createObjectURL", { value: () => "blob:table-candidate", configurable: true });
Object.defineProperty(globalThis.URL, "revokeObjectURL", { value() {}, configurable: true });

const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: "admin", user_id: "admin-1" } }), useOptionalAuth: () => ({ user: { role: "admin", user_id: "admin-1" }, loading: false }) },
} as never;


const submitted: Record<string, unknown>[] = [];
Object.defineProperty(globalThis, "fetch", { configurable: true, value: async (input: unknown, init?: RequestInit) => {
  const url=String(input);
  if (url.includes("/asset?full_page=true")) return new Response(new Blob(["fixture page pixels"]));
  if (url.endsWith("/structure-repairs") && init?.method==="POST") {
    submitted.push(JSON.parse(String(init.body)));
    return new Response(JSON.stringify({success:true,data:{repair_id:"fixture",status:"active"}}), {headers:{"Content-Type":"application/json"}});
  }
  throw new Error(`unexpected URL ${url}`);
}});
async function run() {
  const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react") as typeof import("@testing-library/react");
  const { TableStructureRepairSheet } = require("./DocumentParsedContentDrawer") as typeof import("./DocumentParsedContentDrawer");
  const candidate = { candidate_kind:"table", repair_origin:"failed_table", status:"review_required",
    candidate_hash:"current",detector_version:"failed-table-image/v1",parse_run_id:"parse",source_item_id:"one",
    source_item_type:"table",source_item_content_hash:"rawitem",page_no:1,bbox:[100,200,800,600],
    bbox_space:"mineru_normalized_1000",text:"bad OCR",reason_codes:["table_alignment_failed"],derived_blocks:[],
    raw_artifact_hash:"raw",document_ir_hash:"ir",raw_ocr_draft:{draft_origin:"mineru_raw_unverified",
      caption:["Original table"],matrix:[["Object","Value"],["Alpha","20"]],footnote:[]}};
  let complete=0;
  const view=render(<TableStructureRepairSheet fileId="file" candidate={candidate as never} originalText="bad OCR" open onOpenChange={()=>{}} onRepaired={async()=>{complete++;}} />);
  const submit=view.getByRole("button",{name:"确认并生成新版本"});
  assert.equal(submit.hasAttribute("disabled"),true);
  await waitFor(()=>assert.ok(view.getByTestId("repair-target-bbox")));
  assert.equal(view.getByRole("link",{name:"在新窗口放大原页"}).getAttribute("target"),"_blank");
  assert.match(view.getByText(/原解析草稿已预填/).textContent ?? "",/2 行 × 2 列/);
  assert.equal((view.getByTestId("matrix-cell-2-2") as HTMLInputElement).value,"20");
  const confirm=view.getByRole("checkbox");
  fireEvent.click(confirm);
  await waitFor(()=>assert.equal(submit.hasAttribute("disabled"),false));
  fireEvent.change(view.getByTestId("matrix-cell-2-2"),{target:{value:"21"}});
  await waitFor(()=>assert.equal(submit.hasAttribute("disabled"),true));
  fireEvent.click(confirm);
  fireEvent.click(submit);
  await waitFor(()=>assert.equal(complete,1));
  assert.equal(submitted.length,1);
  assert.equal((submitted[0].image_confirmation as Record<string,string>).contract_version,"table-image-confirmation/v1");
  assert.match((submitted[0].image_confirmation as Record<string,string>).page_asset_hash,/^sha256:[a-f0-9]{64}$/);
  assert.equal((submitted[0].matrix as string[][])[1][1],"21");
  cleanup();
  console.log("failed table image confirmation DOM: PASS");
}
void run().catch(error=>{ console.error(error);process.exit(1); });
