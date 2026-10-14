import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>');
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
async function main(){
 const {render,fireEvent,cleanup}=await import('@testing-library/react');
 const {PatientRecordAnswer}=await import('./PatientRecordAnswer');
 const {PublicationNotice,SegmentPublicationNotice,VerificationStatus,VerificationDetails}=await import('./PublicationNotice');
 const issues=[{segment_id:'segment-2',verdict:'unknown',reason:'workset 中没有用药结束记录',missing_evidence:'结束日期'}];
 const view=render(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',qa_run_id:'r',version_id:'v',binding_revision:1,upload_sequence:1,status:'partial',reviews:[{support_assessment:'partial',task_completeness:'not_answered',applicability_boundary:'within_source_scope'}],semantic_review:'partial',publication_outcome:'published_with_notice',publication_issues:issues,uploaded_at:'2026-10-08T17:26:35.759843+00:00',source_kind:'mda_medcase',source_metadata:{read_at:'2026-10-08T17:26:35.747966+00:00'},answer_body:'合成正文 [S1]\n\n疗程尚未明确',answer_segments:[{segment_id:'segment-1',text:'合成正文 [S1]'},{segment_id:'segment-2',text:'疗程尚未明确'}],gaps:[{reason:'读取预算不足，部分原文单元未交付模型',item:'first'},{reason:'读取预算不足，部分原文单元未交付模型',item:'second'}],citations:[{citation:'S1',source_ref:'s',version_id:'v',page_no:1,excerpt:'合成原文'}]}} onPage={()=>{}}/>);
 const details=view.getByTestId('verification-details') as HTMLDetailsElement;
 const body=view.getByText(/合成正文/);
 assert.ok(body.compareDocumentPosition(details)&Node.DOCUMENT_POSITION_FOLLOWING);
 assert.equal(details.open,false);assert.ok(view.getByText(/部分内容未核实（1 处）.*2026-10-09 01:26/));
 assert.doesNotMatch(view.container.textContent||'',/2026-10-08T|workset|not_answered|within_source_scope/);
 assert.equal(view.getAllByText('读取预算不足，部分原文单元未交付模型').length,1);
 // jsdom has no native summary toggle; dispatch the same toggle through open + event.
 fireEvent.click(details.querySelector('summary')!);assert.equal(details.open,true);
 const mark=view.getByText('未核实');const segment=mark.closest('details')!;
 assert.equal(segment.open,false);assert.match(mark.getAttribute('title')||'',/本次已读取资料/);
 fireEvent.click(segment.querySelector('summary')!);assert.match(segment.textContent||'',/结束日期/);
 assert.ok(details.contains(view.getByText(/整体|第 2 段/)));cleanup();
 // Shared presentation used by ordinary document answers retains all review data.
 const ordinary=render(<><VerificationStatus outcome="published_with_notice" issues={issues}/><p>普通资料正文</p><SegmentPublicationNotice segmentId="segment-2" issues={issues}/><VerificationDetails><PublicationNotice outcome="published_with_notice" issues={issues}/></VerificationDetails></>);
 assert.equal((ordinary.getByTestId('verification-details') as HTMLDetailsElement).open,false);
 assert.ok(ordinary.getByText('普通资料正文').compareDocumentPosition(ordinary.getByTestId('verification-details'))&Node.DOCUMENT_POSITION_FOLLOWING);
 cleanup();console.log('Verification layout DOM: patient + shared ordinary answer ordering, collapsed details, markers/reasons, local times and gap dedup passed');
}
main().catch(e=>{console.error(e);process.exitCode=1});
