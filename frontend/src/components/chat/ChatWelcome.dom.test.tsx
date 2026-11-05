import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost',pretendToBeVisual:true});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
globalThis.fetch=async()=>{throw Error('Unexpected live fetch');};
let config:any, requests:string[]=[], load:((id:string)=>Promise<any>)|null=null;
const id=require.resolve('@/lib/api');
require.cache[id]={id,filename:id,loaded:true,exports:{getSkillRunConfigV2:async(skillId:string)=>{
  requests.push(skillId);return load?load(skillId):config;
}}} as never;
const {render,screen,cleanup,waitFor,act}=require('@testing-library/react');
const {ChatWelcome}=require('./ChatWelcome');
const pinned={session_type:'pinned_skill',pinned_skill_id:'flow'};
const contract=()=>({skill_id:'flow',skill_name:'说明书摘录流程',skill_kind:'workflow',skill_category:'general',runtime_mode:'workflow',
  clinical_intent:'摘录说明书的禁忌要点',input_schema:{source:'workflow_v2_start',fields:[{key:'internal-key',label:'输入材料',type:'text',required:true}]}});
afterEach(()=>{cleanup();requests=[];load=null;});

test('fixed workflow welcomes with its purpose and existing start-input labels, no unrelated examples',async()=>{
  config=contract();render(<ChatWelcome session={pinned}/>);
  await waitFor(()=>assert.ok(screen.queryByText('开始使用流程：说明书摘录流程')));
  assert.ok(screen.getByText('用途：摘录说明书的禁忌要点'));assert.ok(screen.getByText('请提供：'));
  assert.ok(screen.getByText('输入材料（文字）'));assert.deepEqual(requests,['flow']);
  assert.equal(screen.queryByText(/帮我整理这份病例/),null);assert.equal(screen.queryByText(/internal-key/),null);
});
test('ordinary chat keeps general welcome and never fetches a pinned contract',()=>{
  render(<ChatWelcome session={{session_type:'chat',pinned_skill_id:null}}/>);
  assert.ok(screen.getByText('今天要做什么？'));assert.ok(screen.getByText(/比较两份指南的建议/));assert.equal(document.querySelector('svg'),null);
  assert.deepEqual(requests,[]);
});
test('permission or missing contract gives honest guidance and no generic examples',async()=>{
  load=async()=>{throw Error('403 private details');};render(<ChatWelcome session={pinned}/>);
  await waitFor(()=>assert.ok(screen.queryByText(/暂时无法读取输入说明/)));
  assert.equal(screen.queryByText(/帮我整理这份病例|private details/),null);
});
test('contract mismatch and late previous-skill response cannot show stale purpose or inputs',async()=>{
  let resolve!: (v:any)=>void;
  load=id=>id==='flow'?new Promise(r=>{resolve=r;}):Promise.resolve({...contract(),skill_id:'new',skill_name:'新能力',clinical_intent:'新用途',input_schema:{fields:[{label:'新材料',type:'file'}]}});
  const view=render(<ChatWelcome session={pinned}/>);
  view.rerender(<ChatWelcome session={{...pinned,pinned_skill_id:'new'}}/>);
  await waitFor(()=>assert.ok(screen.queryByText('新材料（文件）')));
  await act(async()=>resolve(contract()));
  assert.equal(screen.queryByText(/输入材料|摘录说明书/),null);
  load=async()=>contract();view.rerender(<ChatWelcome session={{...pinned,pinned_skill_id:'mismatch'}}/>);
  await waitFor(()=>assert.ok(screen.queryByText(/暂时无法读取输入说明/)));
  assert.equal(screen.queryByText(/新材料|新用途/),null);
});
test('non-workflow fixed ability also uses its existing inputs and allows optional fields',async()=>{
  config={...contract(),skill_kind:'prompt',runtime_mode:'default',input_schema:{fields:[{label:'日期',type:'date',required:false}]}};
  render(<ChatWelcome session={pinned}/>);
  await waitFor(()=>assert.ok(screen.queryByText('开始使用能力：说明书摘录流程')));
  assert.ok(screen.getByText('日期（日期） · 可选'));
});
