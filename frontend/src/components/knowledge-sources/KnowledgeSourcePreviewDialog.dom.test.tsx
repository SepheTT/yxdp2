import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock } from "@/components/chat/entry-audit-test-support";
import { createHash } from "node:crypto";

const bytes = "%PDF sample";
const sha = createHash("sha256").update(bytes).digest("hex");
const width = 600, height = 800;
mock("@/components/document-distillation/SourcePdfCanvas", {pdfjs: {
  getDocument: () => ({
    promise: Promise.resolve({numPages: 30, getPage: async () => ({
      view: [0, 0, width, height],
      getViewport: ({scale}: {scale:number}) => ({width: width * scale, height: height * scale, rotation: 0}),
      render: () => ({promise: Promise.resolve(), cancel() {}}),
    })}), destroy: async () => {},
  }),
}});
mock("next/dynamic", {__esModule:true, default: () => require("./CitationPdfCanvas").CitationPdfCanvas});
Object.defineProperty(window.HTMLCanvasElement.prototype, "getContext", {configurable:true, value: () => ({drawImage() {}})});


const { act, cleanup, render, screen, fireEvent, waitFor } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { KnowledgeSourcePreviewDialog } = require("./KnowledgeSourcePreviewDialog") as typeof import("./KnowledgeSourcePreviewDialog");
const { setAuthToken } = require("@/lib/api") as typeof import("@/lib/api");

const owner = { runtime: "chat", sessionId: "session", messageId: "message" } as const;
const base = "/api/v1/chat/sessions/session/messages/message/knowledge-sources/ref";
afterEach(() => {
  cleanup();
  setAuthToken("");
});

function mount() {
  return render(<KnowledgeSourcePreviewDialog open onOpenChange={() => {}} owner={owner} sourceRef="ref" initialPage={3} />);
}

const { CitationOpen } = require("./CitationOpen") as typeof import("./CitationOpen");
const { CitationReviewNotice } = require("./CitationReviewNotice") as typeof import("./CitationReviewNotice");
type BBox = [number, number, number, number];
const cases: {sample:string; page:number; bbox:BBox; suggest:boolean}[] = [
  {sample:"S064",page:1,bbox:[416,786,788,856],suggest:true},
  {sample:"S071",page:2,bbox:[132,40,495,85],suggest:true},
  {sample:"S087",page:1,bbox:[337,214,443,247],suggest:true},
  {sample:"S088",page:2,bbox:[87,638,470,714],suggest:true},
  {sample:"walkthrough",page:2,bbox:[436,828,557,892],suggest:true},
  {sample:"S027",page:24,bbox:[160,51,455,68],suggest:false},
  {sample:"S041",page:5,bbox:[134,98,905,114],suggest:false},
];
function locationPage(page:number, boxes:{bbox:BBox;role:string}[], complete=true, roles?:string[]) {
  return {page_no:page, geometry:{width,height,rotation:0,pdf_view:[0,0,width,height]}, boxes, complete, roles};
}
function mockRead(pages:ReturnType<typeof locationPage>[], suggest:boolean, expectedSha=sha) {
  const requests:string[] = [];
  setAuthToken("synthetic-token");
  globalThis.fetch = async (input, init) => {
    const path = new URL(String(input)).pathname;
    requests.push(path);
    assert.equal(new Headers(init?.headers).get("Authorization"), "Bearer synthetic-token");
    if (path === base + "/meta") return Response.json({original_name:"示例资料.pdf",preview_supported:"pdf"});
    if (path === base + "/citation-location") return Response.json({suggest_review:suggest,citation_location:{
      source_file_sha256:expectedSha,pages,complete:pages.every(p=>p.complete),
    }});
    assert.equal(path,base + "/download");
    return new Response(new Blob([bytes],{type:"application/pdf"}),{headers:{"X-Source-File-Sha256":sha}});
  };
  return requests;
}
function assertBox(element:HTMLElement,bbox:BBox) {
  [element.style.left,element.style.top,element.style.width,element.style.height].forEach((style,index) => {
    const [x,y,right,bottom] = bbox;
    assert.ok(Math.abs(parseFloat(style)-[x/10,y/10,(right-x)/10,(bottom-y)/10][index]) < 1e-6);
  });
}
for (const {sample,page,bbox,suggest} of cases) {
  test(sample+" original page and zoom use the independently frozen box", async () => {
    const requests=mockRead([locationPage(page,[{bbox,role:"content"}])],suggest);
    render(<CitationOpen owner={owner} sourceRef="ref" page={page} title="示例资料.pdf">查看引用</CitationOpen>);
    await waitFor(()=>assert.ok(requests.includes(base+"/citation-location")));
    if (suggest) assert.ok(screen.getByText("建议核对原文"));
    else await waitFor(()=>assert.equal(screen.queryByText("建议核对原文"),null));
    assert.ok(!requests.some(path=>path.endsWith("/download")));
    fireEvent.click(screen.getByRole("button",{name:"查看引用"}));
    const box=await screen.findByTestId("source-unit-highlight");
    assertBox(box,bbox);
    const zoom = screen.getByTestId("source-zoom");
    const canvas = zoom.querySelector("canvas")!;
    const zoomBox = zoom.querySelector<HTMLElement>(".border-yellow-500")!;
    assert.equal(canvas.parentElement!.style.boxSizing, "content-box");
    // The clipped canvas and the overlay must use the same two axes. The
    // previous intrinsic-height canvas drifted vertically at the page bottom.
    const [x, y, right, bottom] = bbox;
    const percent = (value: string) => parseFloat(value);
    assert.ok(Math.abs((percent(zoomBox.style.left) - percent(canvas.style.left)) / percent(canvas.style.width) - x / 1000) < 1e-6);
    assert.ok(Math.abs((percent(zoomBox.style.top) - percent(canvas.style.top)) / percent(canvas.style.height) - y / 1000) < 1e-6);
    assert.ok(Math.abs(percent(zoomBox.style.width) / percent(canvas.style.width) - (right - x) / 1000) < 1e-6);
    assert.ok(Math.abs(percent(zoomBox.style.height) / percent(canvas.style.height) - (bottom - y) / 1000) < 1e-6);
    assert.ok(screen.getByTestId("source-original-page").querySelector("canvas"));
    assert.match(screen.getByRole("link",{name:"放大整页（新窗口）"}).getAttribute("href")!,new RegExp("#page="+page+"$"));
    assert.equal(requests.filter(path=>path.endsWith("/download")).length,1);
    assert.ok(requests.includes(base+"/meta"));
  });
}
test("two boxes on the cited page, inherited table header and fallback page", async () => {
  const bbox:BBox=[275,131,939,370], second:BBox=[45,400,200,480], header:BBox=[273,133,939,884];
  const requests=mockRead([locationPage(14,[{bbox,role:"content"},{bbox:second,role:"content"}]),locationPage(13,[{bbox:header,role:"header"}])],true);
  mount();
  await screen.findByTestId("source-original-page");
  const boxes=screen.getAllByTestId("source-unit-highlight");
  assert.equal(boxes.length,2); assertBox(boxes[0],bbox); assertBox(boxes[1],second);
  fireEvent.click(screen.getByRole("button",{name:"第 13 页／表头"}));
  assertBox(await screen.findByTestId("source-unit-highlight"),header);
  fireEvent.click(screen.getByRole("button",{name:"上一页"}));
  assert.ok(await screen.findByText("这段摘录无法定位到原文中的唯一位置。"));
  assert.equal(screen.queryByTestId("source-zoom"),null);
  assert.equal(screen.queryByTestId("source-unit-highlight"),null);
  assert.equal(requests.filter(path=>path.endsWith("/download")).length,1);
});
test("same-page citation and table header are both named, even for a shared box", async () => {
  const bbox:BBox=[275,131,939,370];
  mockRead([locationPage(14,[{bbox,role:"citation"}],true,["citation","header"])],true);
  mount();
  assert.ok(await screen.findByRole("button",{name:"第 14 页／引用内容、表头"}));
  assertBox(await screen.findByTestId("source-unit-highlight"),bbox);
});

const frozenBox:BBox=[416,786,788,856];
function frozenLocation(bbox:BBox, page=1) {
  return {suggest_review:true,citation_location:{source_file_sha256:sha,complete:true,
    pages:[locationPage(page,[{bbox,role:"citation"}])]}};
}
function pdfResponse() {
  return new Response(new Blob([bytes],{type:"application/pdf"}),{headers:{"X-Source-File-Sha256":sha}});
}

for (const entry of [
  {name:"ordinary chat",owner,base},
  {name:"skill run",owner:{runtime:"skill_run",runId:"run"} as const,base:"/api/v1/skill-runs/run/knowledge-sources/ref"},
  {name:"Source QA",owner:{runtime:"citation",path:"/chat/sessions/session/source-qa/turn/sources"} as const,
    base:"/api/v1/chat/sessions/session/source-qa/turn/sources/ref"},
]) {
  test(entry.name+" first click draws frozen S064 while the automatic audit is unresolved", async () => {
    let finishAudit!: (response:Response)=>void;
    const audit=new Promise<Response>(resolve=>{finishAudit=resolve;});
    const requests:string[]=[];
    globalThis.fetch=async input=>{
      const url=new URL(String(input));
      requests.push(url.pathname+url.search);
      if (url.pathname===entry.base+"/citation-location") {
        return url.searchParams.get("geometry_only")==="true" ? Response.json(frozenLocation(frozenBox)) : audit;
      }
      if (url.pathname===entry.base+"/meta") {
        return Response.json({original_name:"示例资料.pdf",preview_supported:"pdf",
          ...(entry.owner.runtime==="citation" ? frozenLocation(frozenBox) : {})});
      }
      assert.equal(url.pathname,entry.base+"/download");
      return pdfResponse();
    };
    render(<CitationOpen owner={entry.owner} sourceRef="ref" page={1}>查看引用</CitationOpen>);
    try {
      await waitFor(()=>assert.ok(requests.includes(entry.base+"/citation-location")));
      fireEvent.click(screen.getByRole("button",{name:"查看引用"}));
      assertBox(await screen.findByTestId("source-unit-highlight"),frozenBox);
      assert.ok(screen.getByText("建议核对原文"));
      assert.equal(screen.queryByText("这段摘录无法定位到原文中的唯一位置。"),null);
      if(entry.owner.runtime!=="citation") assert.ok(requests.includes(entry.base+"/citation-location?geometry_only=true"));
    } finally {
      await act(async()=>finishAudit(Response.json({suggest_review:true,citation_location:null})));
    }
    assertBox(screen.getByTestId("source-unit-highlight"),frozenBox);
  });
}

test("late geometry responses from a previous citation cannot replace the current reference or reopen a closed preview", async () => {
  let finishOld!: (response:Response)=>void;
  const old=new Promise<Response>(resolve=>{finishOld=resolve;});
  const currentBox:BBox=[132,40,495,85];
  const requests:string[]=[];
  globalThis.fetch=async input=>{
    const url=new URL(String(input));
    requests.push(url.pathname+url.search);
    if(url.pathname.endsWith("/meta")) return Response.json({original_name:"示例资料.pdf",preview_supported:"pdf"});
    if(url.pathname===base+"/citation-location") return old;
    if(url.pathname.endsWith("/citation-location")) return Response.json(frozenLocation(currentBox,2));
    assert.ok(url.pathname.endsWith("/download"));
    return pdfResponse();
  };
  const view=mount();
  await waitFor(()=>assert.ok(requests.includes(base+"/citation-location?geometry_only=true")));
  view.rerender(<KnowledgeSourcePreviewDialog open onOpenChange={()=>{}} owner={owner} sourceRef="next" initialPage={2}/>);
  assertBox(await screen.findByTestId("source-unit-highlight"),currentBox);
  await act(async()=>finishOld(Response.json(frozenLocation(frozenBox))));
  assertBox(screen.getByTestId("source-unit-highlight"),currentBox);
  assert.ok(!requests.includes(base+"/download"));
  view.rerender(<KnowledgeSourcePreviewDialog open={false} onOpenChange={()=>{}} owner={owner} sourceRef="next" initialPage={2}/>);
  assert.equal(screen.queryByTestId("source-unit-highlight"),null);
  // Unmount a dialog with a fresh, unresolved request before it arrives.
  let finishClosed!: (response:Response)=>void;
  const closed=new Promise<Response>(resolve=>{finishClosed=resolve;});
  globalThis.fetch=async input=>{
    const url=new URL(String(input));
    if(url.pathname.endsWith("/meta")) return Response.json({original_name:"示例资料.pdf",preview_supported:"pdf"});
    requests.push(url.pathname+url.search);
    if(url.pathname.endsWith("/citation-location")) return closed;
    return pdfResponse();
  };
  const closing=render(<KnowledgeSourcePreviewDialog open onOpenChange={()=>{}} owner={owner} sourceRef="closed" initialPage={1}/>);
  await waitFor(()=>assert.ok(requests.some(url=>url.endsWith("/closed/citation-location?geometry_only=true"))));
  closing.unmount();
  await act(async()=>finishClosed(Response.json(frozenLocation(frozenBox))));
  assert.equal(screen.queryByTestId("source-unit-highlight"),null);
  assert.ok(!requests.some(url=>url.endsWith("/closed/download")));
});

test("proven electronic citations have no notice; unknown citations retain it and do not download", async () => {
  for(const page of [24,5]) {
    const requests=mockRead([locationPage(page,[])],false);
    const rendered=render(<CitationReviewNotice owner={owner} sourceRef="ref" page={page}/>);
    await waitFor(()=>assert.equal(screen.queryByText("建议核对原文"),null));
    assert.deepEqual(requests,[base+"/citation-location"]);
    rendered.unmount();
  }
  const requests=mockRead([],true);
  render(<CitationReviewNotice owner={owner} sourceRef="ref" page={1}/>);
  await waitFor(()=>assert.deepEqual(requests,[base+"/citation-location"]));
  assert.ok(screen.getByText("建议核对原文"));
});
test("mismatched file SHA cannot display a yellow box", async () => {
  mockRead([locationPage(1,[{bbox:[100,200,300,400],role:"content"}])],true,"0".repeat(64));
  mount();
  await screen.findByText("原页读取失败，以下保留已保存的摘录。");
  assert.equal(screen.queryByTestId("source-unit-highlight"),null);
});

test("a download-only source keeps the authorized download entry without launching the reader", async () => {
  globalThis.fetch = async input => {
    assert.equal(new URL(String(input)).pathname, base + "/meta");
    return Response.json({ original_name: "示例原文", preview_supported: "download",
      content_type: "application/octet-stream" });
  };
  mount();
  assert.ok(await screen.findByText("此文件请下载后查看"));
  assert.ok(screen.getByRole("button", { name: "下载原文件" }));
  assert.equal(screen.getByRole("dialog").querySelector("iframe"), null);
  assert.equal(screen.queryByText("application/octet-stream"), null);
});
