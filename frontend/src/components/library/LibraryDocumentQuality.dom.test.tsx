import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent, PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "admin", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

import type { LibraryDocumentQuality } from "../../lib/api";
const summary: LibraryDocumentQuality = {
  state: "needs_attention", issues: [{code:"table_structure", title:"表格行列待核对", description:"请对照原件核对。", action:"content", reviewable:true}],
  fingerprint:"a".repeat(64), can_mark_reviewed:true, reviewed_at:null,
};
let posts = 0, changes = 0, action = "";
let pausePost = false;
let releasePost: (() => void) | null = null;
Object.defineProperty(globalThis, "fetch", {configurable:true,value:async (_url:unknown, init?:RequestInit)=>{
  posts += 1;
  assert.equal(JSON.parse(String(init?.body)).fingerprint, summary.fingerprint);
  if (pausePost) await new Promise<void>(resolve => { releasePost = resolve; });
  return {ok:true,status:200,json:async()=>({success:true,data:{...summary,state:"reviewed_with_limits",can_mark_reviewed:false,reviewed_at:"2026-11-18"},error:null})};
}});
async function main(){
  const {render,fireEvent,waitFor,cleanup}=await import("@testing-library/react");
  const {LibraryDocumentQuality}=await import("./LibraryDocumentQuality");
  const props={fileId:"f1",summary,canWrite:true,onAction:(v:string)=>{action=v},onChanged:()=>{changes+=1}};
  const view=render(<LibraryDocumentQuality {...props}/>);
  assert.match(view.getByTestId("library-document-quality").textContent||"",/表格行列待核对/);
  fireEvent.click(view.getByRole("button",{name:"核对识别内容"}));
  assert.equal(action,"content");
  fireEvent.click(view.getByRole("button",{name:"标记已核对"}));
  assert.equal(posts,0);
  fireEvent.click(view.getByRole("button",{name:"确认已核对"}));
  await waitFor(()=>assert.equal(changes,1));
  await waitFor(()=>assert.match(view.getByTestId("library-document-quality").textContent||"",/已核对，仍有限制/));
  assert.match(view.getByTestId("library-document-quality").textContent||"",/表格行列待核对/);
  assert.equal(view.queryByRole("button",{name:"标记已核对"}),null);
  view.rerender(<LibraryDocumentQuality {...props} summary={{...summary,fingerprint:"b".repeat(64)}}/>);
  await waitFor(()=>assert.ok(view.getByRole("button",{name:"标记已核对"})));
  view.rerender(<LibraryDocumentQuality {...props} canWrite={false}/>);
  assert.equal(view.queryByRole("button",{name:"标记已核对"}),null);
  view.rerender(<LibraryDocumentQuality {...props} summary={{...summary,can_mark_reviewed:false,issues:[{code:"missing_body",title:"正文有缺页",description:"部分原页没有内容",action:"supplement",reviewable:false}]}}/>);
  assert.equal(view.queryByRole("button",{name:"标记已核对"}),null);
  fireEvent.click(view.getByRole("button",{name:"查看正文与补录"}));
  assert.equal(action,"supplement");
  cleanup();
  pausePost = true;
  const pending = render(<LibraryDocumentQuality {...props}/>);
  fireEvent.click(pending.getByRole("button",{name:"标记已核对"}));
  fireEvent.click(pending.getByRole("button",{name:"确认已核对"}));
  await waitFor(()=>assert.ok(releasePost));
  pending.rerender(<LibraryDocumentQuality {...props} summary={{...summary}}/>);
  releasePost!();
  await waitFor(()=>assert.equal(changes,2,"same-version object refresh cannot discard a successful POST"));
  await waitFor(()=>assert.match(pending.getByTestId("library-document-quality").textContent||"",/已核对，仍有限制/));
  pending.rerender(<LibraryDocumentQuality {...props} summary={{...summary}}/>);
  assert.match(pending.getByTestId("library-document-quality").textContent||"",/已核对，仍有限制/);
  cleanup();
  releasePost = null;
  const switched = render(<LibraryDocumentQuality {...props}/>);
  fireEvent.click(switched.getByRole("button",{name:"标记已核对"}));
  fireEvent.click(switched.getByRole("button",{name:"确认已核对"}));
  await waitFor(()=>assert.ok(releasePost));
  switched.rerender(<LibraryDocumentQuality {...props} fileId="f2" summary={{...summary,fingerprint:"c".repeat(64)}}/>);
  releasePost!();
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(changes,2,"old file POST cannot refresh or overwrite a new selection");
  assert.ok(switched.getByRole("button",{name:"标记已核对"}));
  cleanup();
  const ocrIssues: LibraryDocumentQuality = {...summary, can_mark_reviewed:false, issues:[
    {code:"ocr_quality_rejected", title:"识别结果有严重错误", description:"请上传清晰的扫描件或电子版。",
      action:"upload_clear_copy", reviewable:false, pages:[1,3]},
  ]};
  const member = render(<LibraryDocumentQuality {...props} showMaintenance={false} summary={ocrIssues}/>);
  assert.match(member.getByTestId("library-document-quality").textContent||"",/第 1、3 页/);
  fireEvent.click(member.getByRole("button",{name:"上传清晰件"}));
  assert.equal(action,"upload_clear_copy");
  assert.equal(member.queryByRole("button",{name:"标记已核对"}),null);
  member.rerender(<LibraryDocumentQuality {...props} showMaintenance={false} summary={ocrIssues}
    hiddenActions={["upload_clear_copy"]}/>);
  assert.equal(member.queryByRole("button",{name:"上传清晰件"}),null);
  member.rerender(<LibraryDocumentQuality {...props} showMaintenance={false} summary={{...ocrIssues, issues:[{
    ...ocrIssues.issues[0], code:"ocr_quality_pages_excluded", title:"部分页面识别不可靠",
  }]}}/>);
  assert.match(member.getByTestId("library-document-quality").textContent||"",/第 1、3 页识别内容不可靠/);
  assert.ok(member.getByRole("button",{name:"上传清晰件"}));
  const candidate = {...ocrIssues, fingerprint:"candidate", issues:[{
    ...ocrIssues.issues[0], code:"ocr_quality_candidate_pages_excluded", title:"本次识别有页面待核对",
    description:"本次识别结果尚未用于问答。请核对原件或上传清晰版。",
  }]};
  member.rerender(<LibraryDocumentQuality {...props} showMaintenance={false} summary={candidate}/>);
  assert.equal(member.queryByTestId("library-document-quality"), null);
  member.rerender(<LibraryDocumentQuality {...props} showMaintenance summary={candidate}/>);
  assert.match(member.getByTestId("library-document-quality").textContent||"",/本次识别结果尚未用于问答/);
  cleanup();
  console.log("Quality actions, review confirmation, retained limits, new versions and read-only permissions: passed");
}
void main().catch(e=>{console.error(e);process.exit(1)});
