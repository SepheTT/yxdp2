import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://127.0.0.1/'});
for (const name of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver',
  'Event','CustomEvent','DocumentFragment','NodeFilter','HTMLInputElement','HTMLSelectElement']) {
  Object.defineProperty(globalThis,name,{value:name==='window'?dom.window:(dom.window as any)[name],configurable:true});
}
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),React,
  requestAnimationFrame:(callback:FrameRequestCallback)=>setTimeout(()=>callback(0),0),cancelAnimationFrame:clearTimeout,
  sessionStorage:dom.window.sessionStorage,localStorage:dom.window.localStorage});
const record = {encounter_id:'e',uploaded_by:'u',display_summary:'合成病历',identifier_summary:[],revision:1,
  hospital:null,source:null,encounter_time:null,created_at:'2026-10-20',latest_active_version_id:'v1',
  default_readable_version_id:'v1',default_run_ready:false,version_count:2,active_version_count:2,voided_version_count:0,voided:false};
const makeVersion = (id: string, ready: boolean) => ({version_id:id,encounter_id:'e',status:'active',uploaded_by:'u',
  upload_sequence:id==='v1'?1:2,created_at:'2026-10-20',revision:1,processing_status:'success',
  processing:{classification:{status:ready?'published':'pending',has_published:ready}}});
let versionList = [makeVersion('v1',false),makeVersion('v2',true)];
let dispatched = 0;
const apiPath = require.resolve('@/lib/api');
const api = require('@/lib/api');
require.cache[apiPath] = {id:apiPath,filename:apiPath,loaded:true,exports:{...api,
  listPatientRecordEncounters:async(status: string)=>({items:status==='voided'?[]:[record],total:status==='voided'?0:1}),
  listPatientRecordVersions:async()=>({items:versionList,total:versionList.length}),
  listPatientRecordEncounterVersions:async()=>({items:versionList,total:versionList.length}),
  getPatientRecordEncounter:async()=>record,
  listSkills:async()=>[{skill_id:'s',skill_name:'通用检查',runnable_version_id:'sv',runnable_version_label:'v1'}],
  getBatchCheckReadiness:async()=>({ready:true}),
  refreshPatientRecordBeforeRun:async(version_id:string)=>({status:'not_needed',version_id}),
  createBatchCheck:async()=>{dispatched++;return {run_id:'r'};},
}} as never;
const actor = {user_id:'u',role:'member',access_profile:'standard'};
for (const [name,exports] of [
  ['next/navigation',{useRouter:()=>({push:()=>undefined,replace:()=>undefined}),useSearchParams:()=>new URLSearchParams()}],
  ['@/lib/auth-context',{useAuth:()=>({user:actor})}],
  ['@/components/layout/header',{Header:()=>null}],
  ['@/components/layout/main',{Main:({children}:any)=><main>{children}</main>}],
  ['@/components/patient-records/HisSourceList',{HisSourceList:()=>null}],
] as const) {
  const path=require.resolve(name);require.cache[path]={id:path,filename:path,loaded:true,exports} as never;
}
const message='病历分类信息还在整理，完成后再运行';
const {render,screen,waitFor,fireEvent,cleanup}=require('@testing-library/react');
const {BatchCheckLauncher}=require('../skill-run/BatchCheckLauncher');
const {default:Centre}=require('../../app/(reviewer)/patient-records/page');

test('centre disables unreadied default version and enables published version selection',async()=>{
  record.default_run_ready=false;versionList[0]=makeVersion('v1',false);
  render(<Centre/>);
  await waitFor(()=>assert.ok(screen.getByRole('checkbox',{name:'选择病历 合成病历'})));
  assert.equal((screen.getByRole('checkbox',{name:'选择病历 合成病历'}) as HTMLInputElement).disabled,true);
  assert.ok(screen.getByText(message));
  assert.equal((screen.getByRole('button',{name:'批量检查'}) as HTMLButtonElement).disabled,true);
  cleanup();
  record.default_run_ready=true;versionList[0]=makeVersion('v1',true);
  render(<Centre/>);
  await waitFor(()=>assert.equal((screen.getByRole('checkbox',{name:'选择病历 合成病历'}) as HTMLInputElement).disabled,false));
  fireEvent.click(screen.getByRole('checkbox',{name:'选择病历 合成病历'}));
  await waitFor(()=>assert.ok(screen.getByRole('option',{name:'通用检查 · v1'})));
  fireEvent.change(screen.getByLabelText('批量检查能力'),{target:{value:'s'}});
  assert.equal((screen.getByRole('button',{name:'批量检查'}) as HTMLButtonElement).disabled,false);
  cleanup();
});

test('batch preselection and version changes cannot dispatch unreadied facts',async()=>{
  dispatched=0;record.default_run_ready=false;versionList[0]=makeVersion('v1',false);
  sessionStorage.setItem('batch-check-selection:test',JSON.stringify([{encounter_id:'e',version_id:'v1'}]));
  render(<BatchCheckLauncher skillId="s" versionId="sv" selectionKey="test"/>);
  await waitFor(()=>assert.ok(screen.getByText(message)));
  await waitFor(()=>assert.ok(screen.getByRole('option',{name:/^第 2 版/})));
  const submit=screen.getByRole('button',{name:'开始批量检查'}) as HTMLButtonElement;
  assert.equal(submit.disabled,true);fireEvent.click(submit);assert.equal(dispatched,0);
  await waitFor(()=>assert.ok(screen.getByRole('checkbox',{name:'选择 合成病历'})));
  assert.equal((screen.getByRole('checkbox',{name:'选择 合成病历'}) as HTMLInputElement).disabled,true);
  fireEvent.change(screen.getByLabelText('固定版本 e'),{target:{value:'v2'}});
  await waitFor(()=>assert.equal(submit.disabled,false));
  fireEvent.change(screen.getByLabelText('固定版本 e'),{target:{value:'v1'}});
  await waitFor(()=>assert.equal(submit.disabled,true));
  fireEvent.change(screen.getByLabelText('固定版本 e'),{target:{value:'v2'}});
  await waitFor(()=>assert.equal(submit.disabled,false));
  fireEvent.click(submit);await waitFor(()=>assert.equal(dispatched,1));
  cleanup();sessionStorage.clear();
});

test('readiness API code keeps the same Chinese explanation',()=>{
  const {patientRecordError}=require('@/lib/patient-records');
  assert.equal(patientRecordError({status:409,error_code:'PATIENT_RECORD_FACTS_NOT_READY',detail:message}),message);
});
