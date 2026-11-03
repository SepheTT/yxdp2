import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "NodeFilter", "HTMLInputElement", "getComputedStyle"])
 Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
let status = "complete";
let requests: unknown[][] = [];
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
 searchPatientRecord: async (v: string, q: string, p: number, other: boolean) => {
  requests.push([v,q,p,other]);
  return { version_id:v,query:q,page:p,page_size:20,total:status === "complete" ? 21 : 0,
   items:status === "complete" ? [{source_kind:"mda_medcase",unit_id:"u",page_no:null,match_start:1,match_end:3,
    locator:{kind:"snapshot_detail",version_id:v,detail_id:"d",segment_index:2,detail_start:4000},
    can_highlight:true,quality_grade:null,document:{source_kind:"mda_medcase",document_type:"日常病程记录",document_id:"sid:0",detail_ids:["d"],group_kind:"detail",date_raw:null},
    snippet:{before:"😀",match:"目标",after:"\n"}}] : [],
   completeness:{source_kind:"mda_medcase",status,directory_complete:status==="complete",failed_pages:0,processing_pages:0,empty_source:status==="empty"}};
 }
} } as never;

test("snapshot search paginates, preserves locator and distinguishes no result from incomplete/empty", async () => {
 const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordSearch } = await import("./RecordSearch");
 const hits: unknown[] = [];
 for (const value of ["complete","not_ready","partial","empty"]) {
  status=value; requests=[];
  render(<RecordSearch versionId="old:v" sourceKind="mda_medcase" onLocate={h=>hits.push(h)} />);
  fireEvent.change(screen.getByLabelText("在本版原文中搜索"),{target:{value:"目标"}});
  fireEvent.submit(screen.getByRole("search"));
  await waitFor(()=>assert.ok(screen.getByText(value === "complete" ? "找到 21 处" : "找到 0 处")));
  assert.equal(screen.queryByText(/包含页面上的其他文字/),null);
  if (value==="complete") {
   const hit=screen.getByRole("button",{name:/明细 · 第 3 段/});fireEvent.click(hit);
   assert.equal((hits[0] as {locator:{version_id:string}}).locator.version_id,"old:v");
   fireEvent.click(screen.getByRole("button",{name:"下一页"}));
   await waitFor(()=>assert.equal(requests[1]?.[2],2));
  } else {
   assert.equal(screen.queryByText("没有找到匹配文字"),null);
   assert.ok(screen.getByText(value==="empty" ? /这个病案没有明细内容/ : "尚不能确认是否有匹配文字"));
  }
  cleanup();
 }
});
