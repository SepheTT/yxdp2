import assert from 'node:assert/strict';
import React from 'react';
// @ts-expect-error this workspace does not include react-dom/server declarations
import { renderToStaticMarkup } from 'react-dom/server';
import { PatientRecordResultCard } from './PatientRecordResultCard';
import { nextPatientRecordOperation, parsePatientRecordStream, sendPatientRecordOperation, type PatientRecordResult } from '../../lib/patient-record-chat';
Object.assign(globalThis, { React });
const result: PatientRecordResult = { tool:'patient_record_search', qa_run_id:'r', version_id:'v',
  binding_revision:1, total:601, match_count:700, next_cursor:100, status:'partial',
  unsearched_pages:[{page_no:3,error:'failed'}], items:[{keyword:'药', source:{source_ref:'s',version_id:'v',page_no:2,excerpt:'某药'}}] };
const html=renderToStaticMarkup(<PatientRecordResultCard result={result} onRead={()=>{}} onPage={()=>{}} onNext={()=>{}} />);
assert.match(html,/601 条合并片段/); assert.match(html,/700 次命中/); assert.match(html,/未搜索/); assert.match(html,/第 2 页/); assert.match(html,/继续/);
const next=nextPatientRecordOperation(result,{tool:'patient_record_search',binding_revision:1,keywords:['药']});
assert.equal(next?.cursor,100); assert.equal(next?.qa_run_id,'r'); assert.deepEqual(next?.keywords,['药']);
const read=nextPatientRecordOperation({...result,tool:'patient_record_read_original',continuation:'s',next_cursor:null},
  {tool:'patient_record_read_original',binding_revision:1,page_no:2});
assert.equal(read?.continuation,'s'); assert.equal(read?.qa_run_id,'r');
assert.equal(parsePatientRecordStream('2:'+JSON.stringify([{type:'patient_record_result',message_id:'m',result}])+'\nd:{}\n').message_id,'m');
assert.throws(()=>parsePatientRecordStream('d:{}\n'));
const original:PatientRecordResult={tool:'patient_record_read_original',qa_run_id:'r',version_id:'v',binding_revision:1,
  items:[{text:'第一段',quality:'较可靠',notice:'请核对原页。',source:{source_ref:'a',version_id:'v',page_no:22,excerpt:'第一段'}},
         {text:'第二段',quality:'较可靠',notice:'请核对原页。',source:{source_ref:'b',version_id:'v',page_no:22,excerpt:'第二段'}}]};
const originalHtml=renderToStaticMarkup(<PatientRecordResultCard result={original} onRead={()=>{}} onPage={()=>{}} onNext={()=>{}} />);
assert.equal((originalHtml.match(/质量：较可靠/g)||[]).length,1);
assert.equal((originalHtml.match(/请核对原页。/g)||[]).length,1);
assert.equal((originalHtml.match(/读原文/g)||[]).length,2);
assert.equal((originalHtml.match(/<pre/g)||[]).length,0);
const overviewHtml=renderToStaticMarkup(<PatientRecordResultCard result={{...original,tool:'patient_record_overview',items:[],
  page_count:3,low_confidence_pages:[2],needs_review_pages:[3]}} onRead={()=>{}} onPage={()=>{}} onNext={()=>{}} />);
assert.match(overviewHtml,/低可信度页：第 2 页；需核对页：第 3 页/);
const mergedHtml=renderToStaticMarkup(<PatientRecordResultCard result={{...result,items:[{...result.items![0],
  sources:[{source_ref:'s1',version_id:'v',page_no:22,excerpt:'某药'},
           {source_ref:'s2',version_id:'v',page_no:22,excerpt:'某药'}]}]}} onRead={()=>{}} onPage={()=>{}} onNext={()=>{}} />);
assert.equal((mergedHtml.match(/读原文/g)||[]).length,2);
console.log('PatientRecordChat: passed');
const scanHtml=renderToStaticMarkup(<PatientRecordResultCard result={{...result,items:[{
  fields:{name:'扫描事实'},sources:[{source_ref:'ocr',version_id:'v',page_no:1,excerpt:'扫描事实',recognition:'ocr',scan_origin:true},
    {source_ref:'native',version_id:'v',page_no:1,excerpt:'电子事实'}],recognition:'ocr',scan_origin:true,notice:'扫描识别，关键内容请看原件'}]}}
  onRead={()=>{}} onPage={()=>{}} onNext={()=>{}} />);
assert.match(scanHtml,/扫描识别，关键内容请看原件/);
assert.equal((scanHtml.match(/扫描识别，关键内容请看原件/g)||[]).length>=1,true);

const snapshotHtml=renderToStaticMarkup(<PatientRecordResultCard result={{...original,source_kind:'mda_medcase',items:[{text:'快照原文',source:{source_ref:'snapshot',version_id:'v',page_no:null,excerpt:'快照原文',locator:{kind:'snapshot_detail',version_id:'v',parse_run_id:'p',snapshot_sha256:'a',manifest_sha256:'b',record_document_id:'doc',detail_id:'d',unit_id:'u',segment_index:0,field:'data_content',start:0,end:4,detail_start:0,detail_end:4}}}]}} onRead={()=>{}} onPage={()=>{}} onNext={()=>{}}/>);
assert.match(snapshotHtml,/院内明细/);assert.match(snapshotHtml,/看原文/);assert.doesNotMatch(snapshotHtml,/第.*(?:null|0).*页/);

const savedFetch = globalThis.fetch;
globalThis.fetch = async () => new Response(JSON.stringify({detail:{error:'HIS_SOURCE_UPDATED',
  message:'院内数据有更新，新版本准备中，完成后再运行。'}}), {status:409});
void assert.rejects(sendPatientRecordOperation('synthetic','合成问题',undefined,{
  revision:1,focus:[],clientMessageId:'synthetic',onProgress:()=>{},
}), /院内数据有更新，新版本准备中，完成后再运行/)
  .then(()=>console.log('PatientRecordChat structured refresh gate error: passed'))
  .catch(error=>{console.error(error);process.exitCode=1;})
  .finally(()=>{globalThis.fetch=savedFetch;});
