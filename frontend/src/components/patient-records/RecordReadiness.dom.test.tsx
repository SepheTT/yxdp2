import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://127.0.0.1/'});
for (const name of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver',
  'Event','CustomEvent','DocumentFragment','NodeFilter','HTMLInputElement','HTMLSelectElement']) {
  Object.defineProperty(globalThis,name,{value:name==='window'?dom.window:(dom.window as any)[name],configurable:true});
}
Object.assign(globalThis,{self:dom.window,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),React,
  requestAnimationFrame:(callback:FrameRequestCallback)=>setTimeout(()=>callback(0),0),cancelAnimationFrame:clearTimeout,
  sessionStorage:dom.window.sessionStorage,localStorage:dom.window.localStorage});
const record = {encounter_id:'e',uploaded_by:'u',display_summary:'合成病历',identifier_summary:[{identifier_type:'medical_record_no',raw_value:'SYN-1'}],revision:1,
  hospital:null,source:null,encounter_time:null,created_at:'2026-10-20',latest_active_version_id:'v1',
  default_readable_version_id:'v1',default_run_ready:false,version_count:2,active_version_count:2,voided_version_count:0,voided:false};
const makeVersion = (id: string, ready: boolean) => ({version_id:id,encounter_id:'e',status:'active',uploaded_by:'u',
  upload_sequence:id==='v1'?1:2,created_at:'2026-10-20',revision:1,processing_status:'success',
  processing:{classification:{status:ready?'published':'pending',has_published:ready,run_ready:ready}}});
let versionList = [makeVersion('v1',false),makeVersion('v2',true)];
let dispatched = 0;
const apiPath = require.resolve('@/lib/api');
const api = require('@/lib/api');
require.cache[apiPath] = {id:apiPath,filename:apiPath,loaded:true,exports:{...api,
  listPatientRecordEncounters:async(status: string)=>({items:status==='voided'?[]:[record],total:status==='voided'?0:1}),
  listPatientRecordVersions:async()=>({items:versionList,total:versionList.length}),
  listPatientRecordEncounterVersions:async()=>({items:versionList,total:versionList.length}),
  getPatientRecordEncounter:async()=>record,
  listSkills:async()=>[{skill_id:'s',skill_name:'通用检查',runnable_version_id:'sv',runnable_version_label:'package-technical',runnable_version_number:1}],
  getSkillRunConfigV2:async()=>({skill_id:'s',skill_name:'通用检查',skill_scope:'general',selected_version_id:'sv',can_run:true,skill_config_json:{},input_schema:{fields:[{key:'record',type:'encounter',required:true}]}}),
  getSkillRunsMaintenanceStatus:async()=>null,
  listRunnableEncounters:async()=>({items:[record],total:1,selectable_count:record.default_run_ready?1:0,returned_count:1}),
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
const {UnifiedSkillRunPage}=require('../skill-run/UnifiedSkillRunPage');
const {default:Centre}=require('../../app/(reviewer)/patient-records/page');

test('centre disables unreadied default version and enables published version selection',async()=>{
  record.default_run_ready=false;versionList[0]=makeVersion('v1',false);
  render(<Centre/>);
  await waitFor(()=>assert.ok(screen.getByRole('checkbox',{name:'选择病历 病案号 SYN-1'})));
  assert.equal((screen.getByRole('checkbox',{name:'选择病历 病案号 SYN-1'}) as HTMLInputElement).disabled,true);
  assert.ok(screen.getByText(message));
  assert.equal((screen.getByRole('button',{name:'批量检查'}) as HTMLButtonElement).disabled,true);
  cleanup();
  record.default_run_ready=true;versionList[0]=makeVersion('v1',true);
  render(<Centre/>);
  await waitFor(()=>assert.equal((screen.getByRole('checkbox',{name:'选择病历 病案号 SYN-1'}) as HTMLInputElement).disabled,false));
  fireEvent.click(screen.getByRole('checkbox',{name:'选择病历 病案号 SYN-1'}));
  await waitFor(()=>assert.ok(screen.getByRole('option',{name:'通用检查 · 第 1 版'})));
  fireEvent.change(screen.getByLabelText('选择已发布的能力'),{target:{value:'s'}});
  assert.equal((screen.getByRole('button',{name:'批量检查'}) as HTMLButtonElement).disabled,false);
  cleanup();
});

test('batch preselection cannot dispatch unreadied facts',async()=>{
  dispatched=0;record.default_run_ready=false;versionList[0]=makeVersion('v1',false);
  sessionStorage.setItem('batch-check-selection:test',JSON.stringify([{encounter_id:'e',version_id:'v1'}]));
  render(<UnifiedSkillRunPage skillId="s" versionId="sv" batchSelectionKey="test"/>);
  await waitFor(()=>assert.match(document.body.textContent || '',/预选病历暂不可运行/));
  const submit=screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement;
  assert.equal(submit.disabled,true);fireEvent.click(submit);assert.equal(dispatched,0);
  cleanup();sessionStorage.clear();
  record.default_run_ready=true;versionList[0]=makeVersion('v1',true);
  sessionStorage.setItem('batch-check-selection:test',JSON.stringify([{encounter_id:'e',version_id:'v1'}]));
  render(<UnifiedSkillRunPage skillId="s" versionId="sv" batchSelectionKey="test"/>);
  await waitFor(()=>assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,false));
  assert.match(document.body.textContent || '',/已选 1 份病历/);
  cleanup();sessionStorage.clear();
});

test('readiness API error without stage data uses the shared generic explanation',()=>{
  const {patientRecordError}=require('@/lib/patient-records');
  assert.equal(patientRecordError({status:409,error_code:'PATIENT_RECORD_FACTS_NOT_READY',detail:message}),'病历还在整理，完成后可运行');
});

test('trial picker uses the shared search and versions, and only confirms a ready version',async()=>{
  const {EncounterSelector}=require('../skill-run/EncounterSelector');
  const pending={...makeVersion('v1',false),processing:{classification:{status:'paused',has_published:false,run_ready:false}}};
  versionList=[pending];record.default_run_ready=false;
  render(<Centre/>);
  await waitFor(()=>assert.ok(screen.getByText('文书目录还在整理，完成后可运行')));
  assert.equal(screen.queryByText(message),null);
  cleanup();
  const changes: unknown[]=[];
  render(<EncounterSelector skillId="s" onChange={(v:unknown)=>changes.push(v)}/>);
  fireEvent.click(screen.getByRole('button',{name:'选择病历'}));
  assert.equal((screen.getByRole('searchbox',{name:'搜索病历'}) as HTMLInputElement).placeholder,'病案号或就诊号');
  assert.ok(screen.getByRole('columnheader',{name:'就诊概要'}));
  fireEvent.click(await screen.findByRole('button',{name:'选择病案号 SYN-1的版本'}));
  assert.equal((await screen.findByRole('button',{name:'选择此版'}) as HTMLButtonElement).disabled,true);
  assert.equal(changes.length,0);
  cleanup();
  versionList=[{...pending,processing:{classification:{...pending.processing.classification,run_ready:true}}}];
  record.default_run_ready=true;
  render(<EncounterSelector skillId="s" onChange={(v:unknown)=>changes.push(v)}/>);
  fireEvent.click(screen.getByRole('button',{name:'选择病历'}));
  fireEvent.click(await screen.findByRole('checkbox',{name:'选择病案号 SYN-1'}));
  assert.equal(changes.length,0);
  fireEvent.click(screen.getByRole('button',{name:'确定（1 份）'}));
  assert.deepEqual(changes,[{encounter_id:'e',version_id:'v1'}]);
  assert.equal(screen.queryByText('文书目录还在整理，完成后可运行'),null);
  cleanup();
});
