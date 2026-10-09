import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { GeneralAuthoringSession, BundleAssetOperationRequest } from "@/lib/api";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio" });
for (const key of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event"] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
globalThis.fetch=async()=>{throw new Error("No network in asset DOM tests");};
const api = require("@/lib/api") as typeof import("@/lib/api");
const requests: BundleAssetOperationRequest[]=[];
let failure=false;
let next: GeneralAuthoringSession | null=null;
let reviewed=false;
require.cache[require.resolve("@/lib/api")]!.exports={...api,
  operateAuthoringBundleAsset:async (_id:string,payload:BundleAssetOperationRequest)=>{requests.push(payload);if(failure)throw new Error("409");return next;},
  submitGeneralAuthoringCandidate:async()=>{reviewed=true;return next;},
  uploadLibraryFiles:async()=>({files:[{file_id:"new-file",original_name:"new.xlsx"}],skipped:[],failed:[]}),
};
const {render,cleanup,fireEvent,screen}=require("@testing-library/react") as typeof import("@testing-library/react");
const {renderToStaticMarkup}=require("react-dom/server") as {renderToStaticMarkup:(node:React.ReactNode)=>string};
const {AuthoringBundleAssets}=require("./AuthoringBundleAssets") as typeof import("./AuthoringBundleAssets");
function session(): GeneralAuthoringSession {return {session_id:"session",request_id:"request",object_type:"skill",operation:"revise",state:"ready",revision:4,
  current:{skill_spec:{runtime_mode:"deep_agent"}},can_undo:true,authoring_route_ready:true,runtime_model_ready:true,resources:[],available_resources:[],resource_mode:"inherited_readonly",conversation:[],
  bundle_assets:{schema_version:"authoring_bundle_assets/v1",asset_revision:0,files:[{asset_ref:"target",path:"templates/a.xlsx",size_bytes:8,sha256:"a".repeat(64),editable:false,source_kind:"exact_version_bundle"}]}};}
async function click(name:string){fireEvent.click(screen.getByRole("button",{name}));await React.act(async()=>{await Promise.resolve();});}
afterEach(()=>{cleanup();requests.length=0;failure=false;next=null;reviewed=false;});
test("host summary renders exact path size and hash with no binary text controls",()=>{
  const html=renderToStaticMarkup(<AuthoringBundleAssets session={session()} disabled={false} onChange={()=>undefined}/>);
  assert.ok(html.includes("templates/a.xlsx"));assert.ok(html.includes("8 bytes"));assert.ok(html.includes("a".repeat(64)));assert.ok(!html.includes("textarea"));
});
test("delete confirmation binds exact target old hash and CAS",async()=>{
  render(<AuthoringBundleAssets session={session()} disabled={false} onChange={()=>undefined}/>);
  await click("删除 templates/a.xlsx");assert.equal(requests.length,0);assert.ok(screen.getByRole("dialog",{name:"确认文件操作"}));
  await click("取消");assert.equal(requests.length,0);
  await click("删除 templates/a.xlsx");next=session();await click("确认执行");
  assert.equal(requests[0].target_ref,"target");assert.equal(requests[0].before_sha256,"a".repeat(64));assert.equal(requests[0].expected_revision,4);assert.equal(requests[0].confirmed,true);
});
test("replace conflict keeps selection confirmation and replays identical operation",async()=>{
  render(<AuthoringBundleAssets session={session()} disabled={false} onChange={()=>undefined}/>);
  await click("选择替换目标");fireEvent.change(screen.getByLabelText("上传能力目录文件"),{target:{files:[new dom.window.File(["bytes"],"new.xlsx")]}});
  await React.act(async()=>{await Promise.resolve();});await click("确认替换目标");failure=true;await click("确认执行");
  assert.ok(screen.getByText("已选择：new.xlsx"));assert.ok(screen.getByRole("dialog"));assert.ok(screen.getByRole("alert"));
  next=session();failure=false;await click("确认执行");assert.deepEqual(requests[0],requests[1]);assert.equal(requests[0].role,undefined);assert.equal(requests[0].file_id,"new-file");
});
test("add uses only library identity and six-role selection; review follows asset revision",async()=>{
  const value=session();value.validation={blocking:["asset_review_required"]};next=value;
  render(<AuthoringBundleAssets session={value} disabled={false} onChange={()=>undefined}/>);
  fireEvent.change(screen.getByLabelText("新增文件用途"),{target:{value:"output_sample"}});
  fireEvent.change(screen.getByLabelText("上传能力目录文件"),{target:{files:[new dom.window.File(["bytes"],"new.xlsx")]}});
  await React.act(async()=>{await Promise.resolve();});await click("添加到目录");await click("确认执行");
  assert.equal(requests[0].role,"output_sample");assert.equal(requests[0].action,"add");assert.equal(requests[0].target_ref,undefined);
  assert.ok(!("actor" in requests[0]));assert.ok(!("path" in requests[0]));
  await click("重新核对候选与目录");assert.equal(reviewed,true);
});
test("active or dirty session blocks all asset operations",()=>{
  const value=session();value.state="applying";
  render(<AuthoringBundleAssets session={value} disabled={false} onChange={()=>undefined}/>);
  assert.equal((screen.getByRole("button",{name:"删除 templates/a.xlsx"}) as HTMLButtonElement).disabled,true);
});
