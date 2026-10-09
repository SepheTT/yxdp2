import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import type { WorkflowV2CallContract as Contract } from '@/lib/api';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://127.0.0.1/'});
for (const [key,value] of Object.entries({window:dom.window, document:dom.window.document,
  navigator:dom.window.navigator, HTMLElement:dom.window.HTMLElement, React, IS_REACT_ACT_ENVIRONMENT:true})) {
  Object.defineProperty(globalThis,key,{value,configurable:true});
}
const {createRoot} = require('react-dom/client') as {createRoot(e:Element):{render(n:React.ReactNode):void;unmount():void}};
const {WorkflowV2CallContract} = require('./WorkflowV2CallContract') as typeof import('./WorkflowV2CallContract');
const element = document.createElement('div'); document.body.append(element);
const root = createRoot(element);
const contract: Contract = {schema_version:1,skill_id:'child',version_id:'v1',callable:true,reason_code:null,
  version_label:'旧版',input_fields:[{key:'internal_date',label:'审核日期',raw_type:'date',type:null,required:true}]};
async function render(loadContract:()=>Promise<Contract>,versionId='v1') {
  await React.act(async()=>root.render(<WorkflowV2CallContract skillId="child" versionId={versionId} loadContract={loadContract}>
    {(c)=><div>{c.input_fields?.map(f=><label key={f.key}>{f.label}</label>)}</div>}
  </WorkflowV2CallContract>));
}
(async()=>{
  await render(async()=>contract);
  assert.match(element.textContent || '',/固定版本：旧版/);
  assert.match(element.textContent || '',/审核日期.*当前流程不能确认/);
  assert.doesNotMatch(element.textContent || '',/internal_date/);
  await render(async()=>{throw Error('private internal details')});
  assert.match(element.querySelector('[role=alert]')?.textContent || '',/未能读取/);
  assert.doesNotMatch(element.textContent || '',/private|旧版|审核日期/);
  await render(async()=>({...contract,callable:false,reason_code:'workflow_skill_unavailable'}));
  assert.match(element.textContent || '',/当前不可调用/);
  assert.doesNotMatch(element.textContent || '',/审核日期/);
  let release!:(c:Contract)=>void;
  const pending=new Promise<Contract>(resolve=>{release=resolve});
  await render(()=>pending);
  await render(async()=>({...contract,version_id:'v2',version_label:'新版'}),'v2');
  await React.act(async()=>release(contract));
  assert.match(element.textContent || '',/新版/); assert.doesNotMatch(element.textContent || '',/旧版/);
  await render(async()=>contract,'v2');
  assert.match(element.textContent || '',/未能读取/);
  React.act(()=>root.unmount());
  console.log('WorkflowV2CallContract DOM: 5 checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});
