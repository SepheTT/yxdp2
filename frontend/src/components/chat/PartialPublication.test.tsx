import React from 'react';
import assert from 'node:assert/strict';
// @ts-expect-error no server declarations in this workspace
import {renderToStaticMarkup} from 'react-dom/server';
import {PatientRecordAnswer} from './PatientRecordAnswer';
import {PublicationNotice, SegmentPublicationNotice} from './PublicationNotice';
Object.assign(globalThis,{React});
const issues=[{segment_id:'segment-2',verdict:'conflict',reason:'与原文相反',missing_evidence:'缺少支持该结论的依据'}];
const result=JSON.parse(JSON.stringify({engine:'source_qa',qa_run_id:'r',version_id:'v',binding_revision:1,
  publication_outcome:'published_with_notice',publication_issues:issues,answer_body:'第一段\n\n第二段',
  answer_segments:[{segment_id:'segment-1',text:'第一段'},{segment_id:'segment-2',text:'第二段'}]}));
const html=renderToStaticMarkup(<PatientRecordAnswer result={result} onPage={()=>{}}/>);
assert.ok(html.includes('部分内容未经核实'));
assert.ok(html.includes('与原文相反'));
assert.ok(html.includes('缺少支持该结论的依据'));
assert.ok(html.includes('<p>第二段</p>'));
assert.ok(html.includes('与原文矛盾：与原文相反'));
assert.ok(!html.includes('data-segment-notice="segment-1"'));
const unsupported=[{segment_id:'segment-2',verdict:'unsupported',reason:'仅见于备注栏',missing_evidence:'麻醉记录'}];
const localHtml=renderToStaticMarkup(<PatientRecordAnswer result={{...result,publication_issues:unsupported}} onPage={()=>{}}/>);
assert.match(localHtml, /第二段[\s\S]*data-segment-notice="segment-2"[\s\S]*未核实[\s\S]*仅见于备注栏/);
const chat=renderToStaticMarkup(<><PublicationNotice outcome="published_with_notice" issues={issues}/><p>第二段</p><SegmentPublicationNotice segmentId="segment-2" issues={issues}/></>);
assert.ok(chat.includes('部分内容未经核实')&&chat.includes('与原文相反'));
assert.equal(renderToStaticMarkup(<PublicationNotice outcome="verified" issues={[]}/>),'');
console.log('PartialPublication: passed');
