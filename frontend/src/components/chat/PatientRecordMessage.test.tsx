import React from 'react';
import assert from 'node:assert/strict';
// @ts-expect-error this workspace does not include react-dom/server declarations
import { renderToStaticMarkup } from 'react-dom/server';
import { PatientRecordMessage } from './PatientRecordMessage';
Object.assign(globalThis,{React});

const message={message_id:'m',role:'assistant',content:'**唯一答案** [S1]',result:{kind:'patient_record_qa' as const,
  engine:'source_qa' as const,qa_run_id:'r',version_id:'v',binding_revision:1,status:'complete',answer_body:'**唯一答案** [S1]',
  answer_segments:[{segment_id:'segment-1',text:'**唯一答案** [S1]'}],facts:[],citations:[]}};
const html=renderToStaticMarkup(<PatientRecordMessage message={message} onPage={()=>{}} onRead={()=>{}} onNext={()=>{}}/>);
assert.equal((html.match(/唯一答案/g)||[]).length,1);
assert.match(html,/<strong>唯一答案<\/strong>/);
const plain=renderToStaticMarkup(<PatientRecordMessage message={{...message,role:'user',content:'用户提问',result:null}} onPage={()=>{}} onRead={()=>{}} onNext={()=>{}}/>);
assert.match(plain,/你：用户提问/);
const failed=renderToStaticMarkup(<PatientRecordMessage message={{...message,content:'本次问答失败',
  result:{...message.result,status:'failed',answer_body:'',answer_segments:[]}}} onPage={()=>{}} onRead={()=>{}} onNext={()=>{}}/>);
assert.match(failed,/未完成.*这次没能完成回答/);
assert.doesNotMatch(failed,/本次问答失败/);
console.log('PatientRecordMessage: passed');
