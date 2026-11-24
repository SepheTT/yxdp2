/**
 * Untrusted table repair entries and actionable parsed-content notices.
 * Run with: npx tsx src/components/library/DocumentParsedContentDrawer.untrustedTable.dom.test.tsx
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
let role = "admin";
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role, user_id: "admin-1" } }), useOptionalAuth: () => ({ user: { role, user_id: "admin-1" }, loading: false }) },
} as never;

const candidate = { candidate_kind:"table", repair_origin:"untrusted_table", status:"review_required",
  candidate_hash:"current",detector_version:"untrusted-table-image/v1",parse_run_id:"parse",source_item_id:"one",
  source_item_type:"table",source_item_content_hash:"rawitem",page_no:6,bbox:[100,200,800,600],
  bbox_space:"mineru_normalized_1000",text:"bad OCR",reason_codes:["table_structure_untrusted"],derived_blocks:[],
  raw_artifact_hash:"raw",document_ir_hash:"ir",raw_ocr_draft:{draft_origin:"identified_matrix_unverified",
    caption:[],matrix:[["对象","数值"],["甲","20"]],footnote:[]}};
const table = {kind:"table",id:"table",page_no:6,matrix_status:"untrusted",structure_candidate:candidate};
const figure = {kind:"figure",id:"figure",page_no:2,graph_extraction_status:"unsupported",graph_review_status:"unreviewed"};
const page = {items:[figure],review_items:[figure,table],unextracted_figure_count:1,
  source_kind:"canonical_ir",source_document_id:"doc",document_id:"doc",parse_run_id:"parse",document_ir_hash:"ir",
  state:"ready_with_warnings",capabilities:{text:"none",tables:"available_with_limits",figures:"available_with_limits"},
  limitations:["table_structure_untrusted","figure_structure_unavailable"],total:2,next_cursor:"next",generated_at:"now"};
let readMore=0;
let includeTableOnFirstPage = false;
Object.defineProperty(globalThis, "fetch", { configurable: true, value: async (input: unknown) => {
  const url=String(input);
  if (url.includes("/document-structure")) return new Response(JSON.stringify({detail:"structure_unavailable"}), {status:422});
  if (url.endsWith("/figures/figure/asset")) return new Response(new Blob(["fixture figure pixels"]));
  if (url.includes("/asset?full_page=true")) return new Response(new Blob(["fixture page pixels"]));
  if (url.includes("/parsed-content?")) {
    const more=url.includes("cursor=next"); if(more) readMore++;
    return new Response(JSON.stringify({success:true,data:more || includeTableOnFirstPage ? {...page,items:[table],next_cursor:null} : page}), {headers:{"Content-Type":"application/json"}});
  }
  throw new Error(`unexpected URL ${url}`);
}});
async function run() {
  const {render,fireEvent,waitFor,cleanup}=require("@testing-library/react") as typeof import("@testing-library/react");
  const {CapabilitySummary,ParsedItem,FigureItem,DocumentParsedContentDrawer}=require("./DocumentParsedContentDrawer") as typeof import("./DocumentParsedContentDrawer");
  let jumped="";
  const summary=render(<CapabilitySummary page={page as never} canRepairStructure canReviewFigures onJump={item=>{jumped=item.id;}} />);
  assert.ok(summary.getByText("部分内容需核对"));
  fireEvent.click(summary.getByRole("button",{name:"第 6 页表格"}));
  assert.equal(jumped,"table");
  assert.equal(summary.queryByRole("button",{name:"第 2 页图形"}),null);
  assert.ok(summary.getByText(/有 1 张图可查看原图/));
  cleanup();
  const clear=render(<CapabilitySummary page={{...page,items:[],review_items:[],unextracted_figure_count:0,limitations:[]} as never} onJump={()=>{}} />);
  assert.ok(!clear.queryByRole("region",{name:"内容核对提示"}), "a page without limitations has no review card");
  cleanup();
  const unsupported=render(<><CapabilitySummary page={{...page,items:[figure],review_items:[figure]} as never} canRepairStructure canReviewFigures onJump={()=>{}} /><ParsedItem fileId="file" item={figure as never} /></>);
  assert.equal(unsupported.queryByText("部分内容需核对"),null);
  assert.equal(unsupported.getAllByText(/有 1 张图可查看原图，问答时不会使用这些图/).length, 1);
  assert.ok(unsupported.getByRole("button", { name: "查看原图" }));
  assert.doesNotMatch(unsupported.container.textContent||"",/unsupported|unreviewed|需核对/);
  cleanup();
  for (const status of ["unsupported","parse_failed"]) {
    const loaded=render(<FigureItem fileId="file" item={{...figure,graph_extraction_status:status} as never}
      detail={{figure_id:"figure",graph_extraction_status:status,graph_review_status:"unreviewed",qa_eligible:false} as never}
      loading={false} onLoad={()=>{}} canReviewStructure />);
    assert.equal(loaded.queryByText(/请逐条对照原图核对箭头/),null);
    assert.equal(loaded.queryByRole("button",{name:"确认无误"}),null);
    assert.equal(loaded.queryByRole("button",{name:"需要修改"}),null);
    cleanup();
  }
  const figureLoaded = render(<FigureItem fileId="file" item={figure as never} detail={null} loading={false} onLoad={() => {}} />);
  assert.ok(figureLoaded.getByRole("button", { name: "查看原图" }));
  figureLoaded.rerender(<FigureItem fileId="file" item={figure as never} loading={false} onLoad={() => {}}
    detail={{ figure_id: "figure", graph_extraction_status: "unsupported", bbox: [0, 0, 32, 32], parse_run_id: "parse" } as never} />);
  assert.ok(await figureLoaded.findByRole("img", { name: "图形 原图裁剪" }));
  assert.equal(figureLoaded.queryByRole("button", { name: "查看原图" }), null);
  cleanup();
  for (const [item,allowed] of [[{...table,structure_candidate:{...candidate,repair_unavailable_reason:"untrusted_table_location_unavailable"}},true],[table,false]] as const) {
    const blocked=render(<><CapabilitySummary page={{...page,items:[item],review_items:[item]} as never} canRepairStructure={allowed} onJump={()=>{}} /><ParsedItem fileId="file" item={item as never} canRepairStructure={allowed} /></>);
    assert.equal(blocked.queryByText("部分内容需核对"),null);
    assert.equal(blocked.queryByRole("button",{name:"核对并修复"}),null);
    assert.ok(blocked.getByRole("button",{name:"查看表格识别结果"}));
    cleanup();
  }
  const file = {file_id:"file",original_name:"fixture.pdf"};
  const view=render(<DocumentParsedContentDrawer open onOpenChange={()=>{}} file={{...file,owner_user_id:"admin-1",visibility_scope:"user"} as never} />);
  await waitFor(()=>assert.ok(view.getByRole("button",{name:"第 6 页表格"})));
  fireEvent.click(view.getByRole("button",{name:"图形"}));
  fireEvent.click(view.getByRole("button",{name:"第 6 页表格"}));
  await waitFor(()=>assert.ok(view.getByRole("button",{name:"核对并修复"})));
  await waitFor(()=>assert.equal(document.activeElement,view.getByTestId("parsed-content-table")));
  assert.equal(readMore,1);
  assert.equal(view.getByRole("button",{name:"全部"}).getAttribute("aria-pressed"),"true");
  assert.ok(view.getByText("结构不可信"));
  assert.doesNotMatch(view.container.textContent||"",/untrusted|unsupported|unreviewed/);
  fireEvent.click(view.getByRole("button",{name:"核对并修复"}));
  await waitFor(()=>assert.equal((view.getByTestId("matrix-cell-2-2") as HTMLInputElement).value,"20"));
  assert.ok(view.getByText(/未经核验的识别草稿/));
  await waitFor(()=>assert.ok(view.getByTestId("repair-target-bbox")));
  assert.equal(view.getByRole("button",{name:"确认并生成新版本"}).hasAttribute("disabled"),true);
  cleanup();

  includeTableOnFirstPage = true;
  const systemFile = {...file, owner_user_id:"system", visibility_scope:"system"};
  const systemAdmin = render(<DocumentParsedContentDrawer open onOpenChange={()=>{}} file={systemFile as never} />);
  await waitFor(()=>assert.ok(systemAdmin.getByRole("button",{name:"核对并修复"})));
  cleanup();

  for (const [userRole, currentFile, hint] of [
    ["admin", {...file, owner_user_id:"other", visibility_scope:"user"}, "仅上传该资料的管理员可修复"],
    ["member", systemFile, "仅管理员可修复"],
  ] as const) {
    role = userRole;
    const blocked = render(<DocumentParsedContentDrawer open onOpenChange={()=>{}} file={currentFile as never} />);
    await waitFor(()=>assert.equal(blocked.getAllByText(new RegExp(hint)).length,2));
    assert.equal(blocked.queryByRole("button",{name:"核对并修复"}),null);
    cleanup();
  }
  console.log("untrusted table entry, pagination navigation, unsupported figure and Chinese badges DOM: PASS");
}
void run().catch(error=>{console.error(error);process.exit(1);});

