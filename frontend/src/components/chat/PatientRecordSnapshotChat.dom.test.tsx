import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>',{url:'http://127.0.0.1/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,Event:dom.window.Event,localStorage:dom.window.localStorage,sessionStorage:dom.window.sessionStorage}))Object.defineProperty(globalThis,key,{value,writable:true,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const base={kind:'snapshot_detail',version_id:'historical',parse_run_id:'p',snapshot_sha256:'a',manifest_sha256:'b',record_document_id:'doc',detail_id:'one',unit_id:'u1',segment_index:0,field:'data_content',start:0,end:4,detail_start:20,detail_end:24};
const source={source_ref:'s',version_id:'historical',qa_run_id:'q',page_no:null,excerpt:'甲药\n乙药',citation:'S1',start:0,end:9,locators:[{...base,unit_start:0,unit_end:4,chunk_start:0,chunk_end:4},{...base,detail_id:'two',unit_id:'u2',detail_start:30,detail_end:34,unit_start:0,unit_end:4,chunk_start:5,chunk_end:9}]};
const path=require.resolve('@/lib/patient-record-chat');let reads=0;
require.cache[path]={id:path,filename:path,loaded:true,exports:{...require(path),getPatientRecordBinding:async()=>({session_id:'s',revision:1,encounter_id:'e',version_id:'historical',latest_version_id:'historical',upload_sequence:1,status:'active',source_kind:'mda_medcase'}),getPatientRecordMessages:async()=>({items:[{message_id:'m',role:'assistant',content:'',result:{kind:'patient_record_qa',engine:'source_qa',status:'complete',qa_run_id:'q',version_id:'historical',binding_revision:1,answer_body:'合成答案 [S1]',citations:[source]}}]}),getPatientRecordSource:async()=>{reads++;return source;}}} as NodeModule;
const nav=require.resolve('next/navigation');require.cache[nav]={id:nav,filename:nav,loaded:true,exports:{useRouter:()=>({push:()=>{}})}} as NodeModule;
let refreshStatus:'fresh'|'updated'|'failed'='fresh';let sends=0;
(require.cache[path]!.exports as Record<string,unknown>).sendPatientRecordOperation=async()=>{sends++;};
const api=require.resolve('@/lib/api');require.cache[api]={id:api,filename:api,loaded:true,exports:{...require(api),
 refreshPatientRecordBeforeRun:async(version_id:string)=>({status:refreshStatus,version_id,read_at:'2026-10-01T03:04:00Z',...(refreshStatus==='updated'?{new_version_id:'new'}:{})}),
 patientRecordPageImage:async()=>{throw new Error('PDF image requested for snapshot')}}} as NodeModule;
async function main(){
 const {render,screen,fireEvent,waitFor,cleanup}=await import('@testing-library/react');const {PatientRecordChat}=await import('./PatientRecordChat');
 render(<PatientRecordChat sessionId="s"/>);await screen.findByRole('button',{name:/看原文/});
 fireEvent.click(screen.getByRole('button',{name:/看原文/}));await waitFor(()=>assert.equal(document.querySelectorAll('a[href*="detail="]').length,2));
 assert.equal(reads,1);const links=Array.from(document.querySelectorAll('a[href*="detail="]')).map(a=>a.getAttribute('href'));
 assert.ok(links.every(h=>h?.includes('version=historical')&&!h.includes('page=')));assert.ok(links.some(h=>h?.includes('detail=two')&&h.includes('start=30')));
 assert.doesNotMatch(document.body.textContent||'',/第 null 页/);
 for(const status of ['updated','failed'] as const){
  refreshStatus=status;
  fireEvent.change(screen.getByLabelText('病历问题'),{target:{value:'合成问题'}});
  fireEvent.click(screen.getByRole('button',{name:'发送'}));
  await waitFor(()=>assert.match(document.body.textContent||'',status==='updated'?/院内数据有更新/:/未能刷新院内数据，本次使用 .*月.*日.*时.*分读取的版本/));
  await waitFor(()=>assert.equal((screen.getByRole('button',{name:'发送'}) as HTMLButtonElement).disabled,false));
  if(status==='updated'){assert.equal(sends,0);assert.equal(screen.getByRole('link',{name:'查看新版本准备进度与确认'}).getAttribute('href'),'/patient-records/uploads/new');}
  else assert.equal(sends,1);
 }
 cleanup();console.log('PatientRecordChat historical originals and prerun changed/fallback: passed (3 scenarios)');
}
main().catch(e=>{console.error(e);process.exitCode=1});
