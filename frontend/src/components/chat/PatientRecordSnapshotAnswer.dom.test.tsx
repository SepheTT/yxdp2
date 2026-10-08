import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,React,IS_REACT_ACT_ENVIRONMENT:true}))Object.defineProperty(globalThis,key,{value,writable:true,configurable:true});
async function main(){
 const {render,screen,fireEvent,cleanup}=await import('@testing-library/react');
 const {PatientRecordAnswer}=await import('./PatientRecordAnswer');
 const source={source_ref:'s',version_id:'old',qa_run_id:'q',page_no:null,excerpt:'合成原文',citation:'S1',locator:{kind:'snapshot_detail' as const,version_id:'old',parse_run_id:'p',snapshot_sha256:'a',manifest_sha256:'b',record_document_id:'doc',detail_id:'d',unit_id:'u',segment_index:0,field:'data_content' as const,start:0,end:4,detail_start:0,detail_end:4}};
 const result:import('@/lib/patient-record-chat').PatientRecordResult={qa_run_id:'q',version_id:'old',binding_revision:1,status:'complete',engine:'source_qa',answer_body:'记录 [S1]',citations:[source],source_kind:'mda_medcase',source_metadata:{read_at:'2026-01-01',notice:'静态快照；业务截至未知'}};
 let clicked:unknown;render(<PatientRecordAnswer result={result} onPage={s=>clicked=s}/>);
 assert.match(document.body.textContent||'',/业务截至未知/);assert.doesNotMatch(document.body.textContent||'',/第 null 页/);
 fireEvent.click(screen.getByRole('button',{name:/看原文/}));assert.deepEqual(clicked,source);cleanup();
 console.log('PatientRecordAnswer typed locator and notice: passed (1 scenario)');
}
main().catch(e=>{console.error(e);process.exitCode=1});
