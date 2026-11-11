import React from 'react';
import assert from 'node:assert/strict';
// @ts-expect-error this workspace does not include react-dom/server declarations
import { renderToStaticMarkup } from 'react-dom/server';
import { PatientRecordAnswer } from './PatientRecordAnswer';
import type { PatientRecordResult } from '@/lib/patient-record-chat';
Object.assign(globalThis,{React});
const result:PatientRecordResult={kind:'patient_record_qa',qa_run_id:'r',version_id:'v',binding_revision:1,upload_sequence:2,status:'partial',
  gaps:[{reason:'原页未能搜索',page_no:9}],facts:[{id:'f',text:'不排除肺炎',notice:'扫描识别，关键内容请看原件',sources:[{source_ref:'s',version_id:'v',page_no:3,excerpt:'不排除肺炎'}]}],
  checklist:{counts:{classification:0,original:1,corrected:0},followup_rounds:1,skipped:[],terms:[{term:'肺炎',origins:['system','user'],hits:1,read_refs:['s']}]}};
const html=renderToStaticMarkup(<PatientRecordAnswer result={result} onPage={()=>{}}/>);
assert.ok(html.indexOf('不排除肺炎')<html.indexOf('原页未能搜索'));
assert.ok(html.includes('第 2 版 · 第 3 页 · 看原页'));
assert.ok(html.includes('扫描识别'));
assert.ok(html.includes('系统展开、用户重点'));
assert.ok(html.includes('<details>'));assert.ok(!html.includes('<details open'));
assert.ok(html.includes('分类 0 条，原文补充 1 条'));
const comparisonHtml=renderToStaticMarkup(<PatientRecordAnswer result={{...result,model_name:'deepseek-v4-flash',comparison:true}} onPage={()=>{}}/>);
assert.ok(comparisonHtml.includes('对照测试模型：deepseek-v4-flash'));
assert.ok(!html.includes('对照测试模型'));
const grouped:PatientRecordResult={...result,status:'partial_minor',gaps:[{reason:'08:35 起的长期医嘱：相关页已读取，但核验预算不足，未核实'}],
  facts:[{id:'group',text:'类别：术前；项目：局部肿物',notice:'',sources:[
    {source_ref:'a',version_id:'v',page_no:1,excerpt:'门诊诊断 局部肿物',document_type:'门诊病历'},
    {source_ref:'b',version_id:'v',page_no:11,excerpt:'术前诊断 局部肿物',document_type:'术前小结'}],
    occurrences:[{ids:['a'],sources:[{source_ref:'a',version_id:'v',page_no:1,excerpt:'门诊诊断 局部肿物',document_type:'门诊病历'}]},
      {ids:['b'],sources:[{source_ref:'b',version_id:'v',page_no:11,excerpt:'术前诊断 局部肿物',document_type:'术前小结'}]}]}],
  background:[{id:'bg',text:'手术日期为2026-02-25',notice:'',sources:[{source_ref:'c',version_id:'v',page_no:2,excerpt:'手术日期'}]}],
  other_related:[{id:'other',text:'监测记录待复核',notice:'',sources:[{source_ref:'d',version_id:'v',page_no:3,excerpt:'监测记录待复核'}]}]};
const groupedHtml=renderToStaticMarkup(<PatientRecordAnswer result={grouped} onPage={()=>{}}/>);
assert.ok(groupedHtml.indexOf('局部肿物')<groupedHtml.indexOf('08:35'));
assert.ok(groupedHtml.includes('见于：第 1 页 门诊病历；第 11 页 术前小结'));
assert.ok(groupedHtml.includes('第 2 版 · 第 1 页 · 看原页'));
assert.ok(groupedHtml.includes('第 2 版 · 第 11 页 · 看原页'));
assert.ok(groupedHtml.includes('<summary')&&groupedHtml.includes('背景')&&groupedHtml.includes('其他相关记载'));
assert.ok(!groupedHtml.includes('<details open'));
console.log('PatientRecordAnswer: passed');

const trialHtml=renderToStaticMarkup(<PatientRecordAnswer result={{kind:'patient_record_qa',engine:'source_qa',
  qa_run_id:'r',version_id:'v',binding_revision:1,upload_sequence:2,status:'complete',model_name:'qwen3.8-27b',
  answer_body:'不排除肺炎 [S1]',facts:[],citations:[{citation:'S1',source_ref:'s',version_id:'v',page_no:3,
    excerpt:'原文：不排除肺炎',document_title:'入院记录',notice:'扫描识别，关键内容请看原件'}]}} onPage={()=>{}}/>);
assert.ok(trialHtml.includes('资料问答'));
assert.match(trialHtml,/不排除肺炎 <button[^>]*>\[S1\]<\/button>/);
assert.ok(trialHtml.includes('原文：不排除肺炎'));
assert.ok(trialHtml.includes('扫描识别'));
assert.ok(!trialHtml.includes('未找到足够的'));
console.log('PatientRecordAnswer source QA trial: passed');

assert.ok(trialHtml.includes('入院记录'));

for (const [status,label] of Object.entries({passed:'语义核验通过',revised:'修订后核验通过',rejected:'语义核验未通过',revision_failed:'修订失败',error:'语义核验未完成'})) {
  const enhancedHtml=renderToStaticMarkup(<PatientRecordAnswer result={{...result,engine:'source_qa',facts:[],
    semantic_review:status as PatientRecordResult['semantic_review'],revision_reason:'本次修订说明',
    answerability_runtime_mode:'legacy',answerability_runtime_mode_source:'沿用主系统配置（2026-09-28 核实）',
    steps:[{role:'semantic_review',model:'qwen3.8-27b',thinking:'disabled',thinking_source:'沿用主系统配置（2026-09-28 核实）',elapsed_seconds:1.25}]}} onPage={()=>{}}/>);
  assert.ok(enhancedHtml.includes(label));
  assert.ok(enhancedHtml.includes('本次修订说明'));
  assert.ok(enhancedHtml.includes('关闭'));
  assert.ok(enhancedHtml.includes('1.25'));
  assert.ok(enhancedHtml.includes('沿用主系统配置'));
  assert.ok(!enhancedHtml.includes('未独立语义核查'));
}
console.log('PatientRecordAnswer enhanced: 5 states passed');

const handwritingHtml=renderToStaticMarkup(<PatientRecordAnswer result={{...result,engine:'source_qa',facts:[],
  answer_body:'家属表示接受[S1]\n引用原文含未识别的手写内容',publication_outcome:'verified',
  answer_segments:[{segment_id:'segment-1',text:'家属表示接受[S1]',handwriting_notices:[
    '引用原文含未识别的手写内容：\'我［手写内容未识别——可能改变本句的肯定或否定（例如“拒绝”），以原页为准］接受术后疼痛治疗\'（第 27 页），请核对原页']}],
  citations:[]}} onPage={()=>{}}/>);
assert.ok(handwritingHtml.includes('家属表示接受[S1]'));
assert.ok(handwritingHtml.includes('我［手写内容未识别——可能改变本句的肯定或否定'));
assert.ok(handwritingHtml.indexOf('家属表示接受[S1]')<handwritingHtml.indexOf('我［手写内容未识别'));

// The persisted result is rendered by the same card when history is loaded.
const restored=JSON.parse(JSON.stringify({...result,engine:'source_qa',facts:[],
  publication_outcome:'unverified_with_notice',answer_body:'完整清单[S1]',
  answer_segments:[{segment_id:'segment-1',text:'完整清单[S1]',handwriting_notices:['引用原文含未识别的手写内容']}],
  citations:[{citation:'S1',source_ref:'s',version_id:'v',page_no:3,excerpt:'原文'}]}));
const restoredHtml=renderToStaticMarkup(<PatientRecordAnswer result={restored} onPage={()=>{}}/>);
assert.ok(restoredHtml.includes('尚未确认全部内容都有原文支持，请对照原文与原页。'));
assert.ok(restoredHtml.indexOf('完整清单')<restoredHtml.indexOf('尚未确认全部内容都有原文支持，请对照原文与原页。'));
assert.ok(restoredHtml.includes('data-testid="verification-status"'));
assert.ok(restoredHtml.includes('尚未确认全部内容都有原文支持，请核对原文'));
assert.ok(restoredHtml.includes('看原页'));
assert.ok(restoredHtml.includes('引用原文含未识别的手写内容'));
console.log('PatientRecordAnswer unverified history: passed');

const markdown=JSON.parse(JSON.stringify({...result,engine:'source_qa',facts:[],status:'complete',
  answer_body:'**加粗**\n\n- 第一项\n- 第二项\n\n正文第一行\n正文第二行\n\n列 | 值\n--- | ---\n时间 | 08:00 [S1]',
  citations:[{citation:'S1',source_ref:'s',version_id:'v',page_no:3,excerpt:'原文'}],
  answer_segments:[{segment_id:'segment-1',text:'**加粗**\n\n- 第一项\n- 第二项\n\n正文第一行\n正文第二行\n\n列 | 值\n--- | ---\n时间 | 08:00 [S1]'}]}));
const markdownHtml=renderToStaticMarkup(<PatientRecordAnswer result={markdown} onPage={()=>{}}/>);
assert.match(markdownHtml,/<strong>加粗<\/strong>/);
assert.match(markdownHtml,/<li>第一项<\/li>/);
assert.match(markdownHtml,/<li>第二项<\/li>/);
assert.match(markdownHtml,/<p>正文第一行<br\/>\n正文第二行<\/p>/);
assert.doesNotMatch(markdownHtml,/<div class="prose [^"]*whitespace-pre-wrap/);
assert.match(markdownHtml,/<table>[\s\S]*<td>08:00/);
assert.match(markdownHtml,/<button[^>]*>\[S1\]<\/button>/);

const q10=JSON.parse(JSON.stringify({...result,engine:'source_qa',facts:[],status:'complete',
  publication_outcome:'published_with_notice',publication_issues:[{segment_id:'segment-2',verdict:'unknown',reason:'待查',missing_evidence:'原页'}],
  handwriting_summary:'本答案引用的原文中有 2 处未识别的手写内容（第 27 页），请核对原页',
  answer_body:'第一段[S1]\n\n第二段[S1]\n\n第三段[S1]',
  answer_segments:[{segment_id:'segment-1',text:'第一段[S1]',handwriting_notices:['完整提示 A（第 27 页）','完整提示 B（第 27 页）']},
    {segment_id:'segment-2',text:'第二段[S1]',handwriting_notices:['含手写，见上']},
    {segment_id:'segment-3',text:'第三段[S1]',handwriting_notices:['含手写，见上']}],
  citations:[{citation:'S1',source_ref:'s',version_id:'v',page_no:27,excerpt:'原文'}],
  steps:[{role:'semantic_review',model:'model',thinking:'disabled',elapsed_seconds:1}]}));
const q10Html=renderToStaticMarkup(<PatientRecordAnswer result={q10} onPage={()=>{}}/>);
assert.equal((q10Html.match(/完整提示 A/g)||[]).length,1);
assert.equal((q10Html.match(/完整提示 B/g)||[]).length,1);
assert.equal((q10Html.match(/含手写，见上/g)||[]).length,2);
assert.ok(q10Html.indexOf('第一段')<q10Html.indexOf('核验详情'));
assert.ok(q10Html.indexOf('本答案引用的原文中有 2 处')>q10Html.indexOf('第一段'));
assert.match(q10Html,/<details[^>]*><summary[^>]*>核验详情<\/summary>/);
const historical=JSON.parse(JSON.stringify({...q10,handwriting_summary:undefined,
  answer_segments:q10.answer_segments.map((segment:NonNullable<PatientRecordResult['answer_segments']>[number])=>({...segment,
    handwriting_notices:['完整提示 A（第 27 页）','完整提示 B（第 27 页）']}))}));
const historicalHtml=renderToStaticMarkup(<PatientRecordAnswer result={historical} onPage={()=>{}}/>);
assert.equal((historicalHtml.match(/完整提示 A/g)||[]).length,1);
assert.equal((historicalHtml.match(/完整提示 B/g)||[]).length,1);
assert.equal((historicalHtml.match(/含手写，见上/g)||[]).length,2);
assert.ok(historicalHtml.indexOf('本答案引用的原文中有 2 处')>historicalHtml.indexOf('第一段'));
console.log('PatientRecordAnswer display regressions: passed');
