import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent','HTMLInputElement'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
globalThis.fetch=async()=>{throw Error('Unexpected live fetch');};
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const params=new URLSearchParams('version_id=v1&screen=test');
const router={replace:()=>{}};
mock('next/navigation',{useRouter:()=>router,useSearchParams:()=>params});
mock('next/link',{__esModule:true,default:({href,children,...rest}:any)=><a href={href} {...rest}>{children}</a>});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'admin'}})});
mock('@/components/layout/header',{Header:()=>null});
const rawCatalog=require('./__fixtures__/workflow-v2-catalog.json');
const {createWorkflowV2Starter}=require('./workflow-v2-definition');
const definition=createWorkflowV2Starter();
let published=false, receipt:any, calls:any[]=[];
const ready={skill_id:'flow',version_id:'v1',config_ok:true,tested:true,publishable:true,config_issues:[],test_blocking_code:null,can_access:true,is_published:false,
  test_run_id:'proof',warnings:[],workflow_cards_display_snapshot:{steps:[{step_id:'a',label:'摘录',skill_name:'固定能力',skill_id:'child',skill_version_id:'child-v1',version_label:'固定版',node_map:{container:'call',skill:'call',extracts:[],merge:null}}]}};
const original=require('@/lib/api');
mock('@/lib/api',{...original,
  getWorkflowV2NodeCatalog:async()=>rawCatalog,
  getWorkflowV2ResourceCatalog:async()=>({capabilities:[]}),
  getExternalOperationCatalog:async()=>({operations:[]}),
  getSkillDetail:async()=>({skill_id:'flow',skill_name:'流程',skill_kind:'workflow',skill_category:'general',owner_user_id:'owner'}),
  listSkillVersions:async()=>[{skill_id:'flow',skill_version_id:'v1',version_label:'固定版',is_published:published,compiled_dsl:definition,validation_result:'pass',validation_messages:[]}],
  getWorkflowV2Draft:async()=>({skill_id:'flow',version_id:'v1',draft_etag_hash:'saved'}),
  getWorkflowV2PublishReadiness:async()=>ready,
  getWorkflowV2PublishResult:async()=>receipt,
  publishSkillVersion:async(...args:any[])=>{calls.push(args);published=true;},
});
mock('./WorkflowV2TestWorkbench',{__esModule:true,default:({onOpenPublish,publishEnabled}:any)=><button disabled={!publishEnabled} onClick={onOpenPublish}>打开发布核对</button>});
for(const name of ['WorkflowV2BusinessView','WorkflowV2Canvas','WorkflowV2ConversationDrawer','WorkflowV2Inspector','WorkflowV2IterationDialog'])
  mock('./'+name,{__esModule:true,default:()=>null});
const {render,screen,fireEvent,cleanup,waitFor,act}=require('@testing-library/react');
const {ToastProvider}=require('@/components/Toast');
const {GeneralWorkflowV2EditorPage}=require('./GeneralWorkflowV2EditorPage');
const {WorkflowV2PublishSuccess}=require('./WorkflowV2PublishSuccess');
afterEach(()=>{cleanup();published=false;calls=[];});
const success=()=>({skill_id:'flow',version_id:'v1',is_published:true,workflow_name:'流程',version_label:'固定版',
  published_at:'2026-10-10T10:09:05.990830+08:00',test_record:{run_id:'proof'},dependencies_frozen:true,dependencies:{capability_count:0}});

test('publish receipt formats ISO as local date and retains missing or invalid timestamp fallback',async()=>{
  receipt=success();const props={skillId:'flow',versionId:'v1',versionLabel:'固定版',workflowName:'流程',onBackToEditor:()=>{}};
  const view=render(<WorkflowV2PublishSuccess {...props}/>);
  const expected=new Date(receipt.published_at).toLocaleString('zh-CN',{hour12:false});
  await waitFor(()=>assert.ok(screen.queryByText(expected)));assert.equal(screen.queryByText(receipt.published_at),null);
  receipt={...success(),version_id:'v2',published_at:null};view.rerender(<WorkflowV2PublishSuccess {...props} versionId="v2"/>);
  await waitFor(()=>assert.equal(screen.getByText('发布时间').nextElementSibling.textContent,'未提供'));
  receipt={...success(),version_id:'v3',published_at:'invalid'};view.rerender(<WorkflowV2PublishSuccess {...props} versionId="v3"/>);
  await act(async()=>{});assert.equal(screen.getByText('发布时间').nextElementSibling.textContent,'未提供');
});

test('real editor publish uses existing timed toast and expires across detail/chat navigation even with hover',async(t)=>{
  receipt=success();
  const view=render(<ToastProvider><GeneralWorkflowV2EditorPage skillId="flow"/></ToastProvider>);
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'打开发布核对'}).disabled,false));
  fireEvent.click(screen.getByRole('button',{name:'打开发布核对'}));
  await waitFor(()=>assert.ok(screen.queryByRole('checkbox')));
  fireEvent.click(screen.getByRole('checkbox'));
  await waitFor(()=>assert.equal(screen.getByRole('button',{name:'确认发布'}).disabled,false));
  t.mock.timers.enable({apis:['setTimeout']});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'确认发布'})));
  assert.deepEqual(calls,[['flow','v1','流程发布']]);assert.ok(screen.getByText('流程已发布'));
  fireEvent.mouseEnter(screen.getByText('流程已发布'));
  view.rerender(<ToastProvider><div>详情页</div></ToastProvider>);
  assert.ok(screen.getByText('流程已发布'));
  view.rerender(<ToastProvider><div>对话页</div></ToastProvider>);
  act(()=>t.mock.timers.tick(3499));assert.ok(screen.getByText('流程已发布'));
  act(()=>t.mock.timers.tick(1));assert.equal(screen.queryByText('流程已发布'),null);
  t.mock.timers.reset();
});
