import assert from "node:assert/strict";
import {test} from "node:test";
import React from "react";
import {JSDOM} from "jsdom";
const dom=new JSDOM("<!doctype html><html><body></body></html>",{url:"http://127.0.0.1/"});
for(const name of ["window","document","navigator","HTMLElement","Element","Node","MutationObserver","getComputedStyle","Event","MouseEvent"]){
  Object.defineProperty(globalThis,name,{value:name==="window"?dom.window:(dom.window as unknown as Record<string,unknown>)[name],configurable:true});
}
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true,React});
const calls:unknown[][]=[];const routes:string[]=[];let failed=true;let readKeys:string[]=[];let emptyRow=false;
const apiPath=require.resolve("@/lib/api");
require.cache[apiPath]={id:apiPath,filename:apiPath,loaded:true,exports:{
  listHisSourceRecords:async(...args:unknown[])=>{calls.push(args);return {total:1,items:[{source_record_id:"s",mc_code:"synthetic",visit_type:2,visit_date:"2026-01-01",detail_count:emptyRow?0:7,last_read_at:emptyRow?"2026-10-08T16:19:25.366059+00:00":null}]};},
  readHisSourceRecord:async(_id:string,key:string)=>{readKeys.push(key);if(failed){failed=false;throw new Error("temporary");}return {version:{version_id:"frozen"}};},
}} as never;
const navPath=require.resolve("next/navigation");
require.cache[navPath]={id:navPath,filename:navPath,loaded:true,exports:{useRouter:()=>({push:(route:string)=>routes.push(route)})}} as never;

test("HIS list filters minimum metadata; read retry preserves key and navigates to identity",async()=>{
  const {render,screen,waitFor,fireEvent,cleanup}=await import("@testing-library/react");
  const {HisSourceList}=await import("./HisSourceList");
  render(<HisSourceList />);
  await waitFor(()=>assert.ok(screen.getByText("synthetic")));
  assert.ok(screen.getByText("7"));assert.ok(screen.getByText("尚未读入"));
  assert.equal(screen.queryByText(/姓名|正文/),null);
  fireEvent.change(screen.getByLabelText("病案号"),{target:{value:"00012345"}});
  fireEvent.change(screen.getByLabelText("就诊日期"),{target:{value:"2026-01-01"}});
  fireEvent.click(screen.getByRole("button",{name:"筛选"}));
  await waitFor(()=>assert.deepEqual(calls.at(-1),["00012345","2026-01-01",0]));
  await waitFor(()=>assert.ok(screen.getByRole("button",{name:"读入"})));
  fireEvent.click(screen.getByRole("button",{name:"读入"}));
  await waitFor(()=>assert.ok(screen.getByRole("alert")));
  // Read errors keep the source row available for retry.
  fireEvent.click(screen.getByRole("button",{name:"重试列表"}));
  await waitFor(()=>assert.ok(screen.getByRole("button",{name:"读入"})));
  fireEvent.click(screen.getByRole("button",{name:"读入"}));
  await waitFor(()=>assert.deepEqual(routes,["/patient-records/uploads/frozen"]));
  assert.equal(readKeys.length,2);assert.equal(readKeys[0],readKeys[1]);
  cleanup();
});


test("zero-detail source explains why it cannot be read and retains read button", async () => {
 const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { HisSourceList } = await import("./HisSourceList");
 emptyRow=true;render(<HisSourceList />);
 await waitFor(()=>assert.ok(screen.getByText(/这个病案没有明细内容/)));
 assert.ok(screen.getByText("10月9日 00:19"));
 assert.equal(screen.getByRole("button",{name:"读入"}).hasAttribute("disabled"),false);
 cleanup();emptyRow=false;
});
