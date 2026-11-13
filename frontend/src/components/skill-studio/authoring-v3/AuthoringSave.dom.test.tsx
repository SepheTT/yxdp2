import assert from 'node:assert/strict';
import {afterEach, mock as nodeMock, test} from 'node:test';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {AuthoringFormDraft, AuthoringFormInput} from '@/lib/api';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/skill-studio/create'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','MouseEvent'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
globalThis.fetch=async()=>{throw new Error('Unexpected network in save regression');};
const fixtures=JSON.parse(readFileSync(resolve(process.cwd(),'../backend/tests/fixtures/authoring_form/entry-save-roundtrip.json'),'utf8')) as {
  route:string;entry_client:AuthoringFormInput;entry_server:AuthoringFormInput;client:AuthoringFormInput;server:AuthoringFormInput;
}[];
const clone=<T,>(value:T):T=>JSON.parse(JSON.stringify(value));
const calls:AuthoringFormInput[]=[];
let queue:{client:AuthoringFormInput;server:AuthoringFormInput;gate?:Promise<void>}[]=[];
let revision=0,renders=0;
async function reply(snapshot:AuthoringFormInput){
  calls.push(clone(snapshot));const next=queue.shift();assert.ok(next,'unexpected save after input became idle');
  assert.deepEqual(snapshot,next.client);if(next.gate)await next.gate;
  return {form_draft_id:'saved-entry',schema_version:'authoring_form_v1',revision:revision++,state:'editing',
    created_at:'2026-11-14T00:00:00Z',updated_at:'2026-11-14T00:00:00Z',form:clone(next.server)} as AuthoringFormDraft;
}
const apiId=require.resolve('@/lib/api');require.cache[apiId]={id:apiId,filename:apiId,loaded:true,exports:{
  createAuthoringForm:async(payload:any)=>reply(payload.form),updateAuthoringForm:async(_id:string,payload:any)=>reply(payload.form),
}} as any;
const {useAuthoringForm}=require('./use-authoring-form') as typeof import('./use-authoring-form');
const {render,screen,fireEvent,cleanup}=require('@testing-library/react');
let current:ReturnType<typeof useAuthoringForm>;
function Harness(){current=useAuthoringForm();renders++;assert.ok(renders<500,'render/update feedback loop');return <>
  <textarea aria-label="原话" value={current.form.authoring_entry?.original_text||''} onChange={e=>current.change({...current.form,
    authoring_entry:{original_text:e.target.value,route:null}})}/><p>{current.dirty?'有未保存修改':'已保存'}</p></>;}
async function settle(){await React.act(async()=>{await new Promise(r=>setImmediate(r));});}
async function tick(ms:number){for(let n=0;n<ms;n+=50){await React.act(async()=>{nodeMock.timers.tick(Math.min(50,ms-n));await new Promise(r=>setImmediate(r));});}}
function leaveBlocked(){const event=new window.Event('beforeunload',{cancelable:true});window.dispatchEvent(event);return event.defaultPrevented;}
afterEach(()=>{cleanup();nodeMock.timers.reset();queue=[];calls.length=0;revision=0;renders=0;window.history.replaceState(null,'','/skill-studio/create');});
for(const f of fixtures)test('actual server defaults stop autosaving after organize/save: '+f.route,async()=>{
  nodeMock.timers.enable({apis:['setTimeout']});render(<React.StrictMode><Harness/></React.StrictMode>);await settle();
  queue.push({client:f.entry_client,server:f.entry_server},{client:f.client,server:f.server});
  await React.act(async()=>{current.change(clone(f.entry_client));});await React.act(async()=>{await current.save();});
  assert.equal(current.dirty,false,'raw entry acknowledged');
  await React.act(async()=>{current.change(clone(f.client));});await React.act(async()=>{await current.save();});
  assert.equal(current.dirty,false,'organized form acknowledged');assert.deepEqual(current.form,f.server);
  assert.equal(leaveBlocked(),false);assert.equal(new URL(window.location.href).searchParams.get('draft_id'),'saved-entry');
  await tick(1500*6);assert.equal(calls.length,2);assert.equal(current.error,null);assert.equal(current.dirty,false);
});
test('first-save reply during rapid typing preserves new text, settles once and clears the leave guard',async()=>{
  nodeMock.timers.enable({apis:['setTimeout']});render(<React.StrictMode><Harness/></React.StrictMode>);await settle();
  const f=fixtures[0];let release!:()=>void;const gate=new Promise<void>(r=>{release=r;});
  queue.push({client:f.entry_client,server:f.entry_server,gate});
  await React.act(async()=>{current.change(clone(f.entry_client));});await tick(1500);assert.equal(calls.length,1);
  const next={...f.entry_client,authoring_entry:{...f.entry_client.authoring_entry!,original_text:'连续输入：仅核对已提供材料，不推断未提供内容。'}};
  const server={...f.entry_server,authoring_entry:{...f.entry_server.authoring_entry!,original_text:next.authoring_entry.original_text}};
  queue.push({client:next,server});const box=screen.getByLabelText('原话');
  for(let n=1;n<=next.authoring_entry.original_text.length;n++)fireEvent.change(box,{target:{value:next.authoring_entry.original_text.slice(0,n)}});
  await React.act(async()=>{release();});await settle();
  assert.equal((box as HTMLTextAreaElement).value,next.authoring_entry.original_text);assert.equal(current.dirty,true);assert.equal(leaveBlocked(),true);
  await tick(1500);assert.equal(current.dirty,false);assert.deepEqual(current.form,server);assert.equal(leaveBlocked(),false);
  const settled=renders;await tick(1500*6);assert.equal(calls.length,2);assert.equal(renders,settled);
});
