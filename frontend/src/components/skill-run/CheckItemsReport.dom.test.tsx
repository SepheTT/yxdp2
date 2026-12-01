import assert from 'node:assert/strict';
import React from 'react';
// @ts-expect-error server declarations unavailable
import {renderToStaticMarkup} from 'react-dom/server';
import {CheckItemsReport, type CheckItemsReportValue} from './CheckItemsReport';
import {PatientRecordReport, type PatientRecordReportValue} from './PatientRecordReport';
import {citationTargets} from '@/lib/patient-record-location';
import type {SnapshotLocator} from '@/lib/api';
Object.assign(globalThis,{React});
const base:SnapshotLocator={kind:'snapshot_detail',version_id:'frozen-v',parse_run_id:'p',snapshot_sha256:'a',manifest_sha256:'b',record_document_id:'doc',detail_id:'one',unit_id:'u1',segment_index:0,field:'data_content',start:0,end:4,detail_start:20,detail_end:24};
const source={source_ref:'s',excerpt:'甲😀\n乙',page_no:null,unit_id:'internal',source_kind:'mda_medcase',start:0,end:9,locators:[{...base,unit_start:0,unit_end:4,chunk_start:0,chunk_end:4},{...base,detail_id:'two',unit_id:'u2',detail_start:30,detail_end:34,unit_start:0,unit_end:4,chunk_start:5,chunk_end:9}]};
const targets=citationTargets({...source,start:5,end:9});assert.equal(targets.length,1);assert.equal(targets[0].detail,'two');assert.equal(targets[0].start,30);
const report:CheckItemsReportValue={schema_version:'check_items/v1',encounter_ref:{encounter_id:'e',version_id:'latest'},clinical_review_status:'pending',completion:{status:'partial',expected_pairs:1,addressed_pairs:1,resolved_pairs:0,model_submitted_pairs:1,host_missing_pairs:0,stop_reason:null,counts:{}},items:[{object_id:'o',check_id:'c',object_name:'合成药物',check_label:'合成检查',conclusion_code:'manual_required',conclusion:'需复核',reason:'缺规范',recommendation:'补资料',basis:[{...source,quote:source.excerpt,role:'object_original'}],basis_status:{object_original:'verified',reference_original:'not_found'},evidence_floor_verdict:'blocked',gap_reasons:['缺规范'],review_reasons:['缺规范'],clinical_review_status:'pending'}]};
const html=renderToStaticMarkup(<CheckItemsReport report={report}/>);
assert.match(html,/部分检查项的出处需要核对，请查看对应项。/);
assert.match(html,/>需人工核对<\/button>/);
assert.match(html,/本条原文/);
assert.doesNotMatch(html,/已核实|已核对依据/);
assert.match(html,/1 项需人工核对/);assert.match(html,/院内明细/);assert.match(html,/version=frozen-v/);assert.match(html,/detail=one/);assert.match(html,/detail=two/);assert.doesNotMatch(html,/page=null|第.*null.*页|version=latest/);
const old=renderToStaticMarkup(<CheckItemsReport report={{...report,items:[{...report.items[0],basis:[{source_ref:'pdf',excerpt:'旧PDF',quote:'旧PDF',role:'object_original',page_no:22,unit_id:'pdf-u'}]}]}}/>);
assert.match(old,/page=22/);assert.match(old,/第 22 页/);
const legacy={encounter_ref:report.encounter_ref,record_evidence_status:'verified',basis_status:'missing',clinical_review_status:'pending',facts:[{fact_id:'f',dimension:'medication',assertion:'合成事实',raw_fields:{},record_refs:[source],record_evidence_status:'verified',basis_status:'missing',clinical_review_status:'pending'}],issues:[],gaps:[],summary_notes:[],ledger:[],ledger_status:'not_applicable'} as PatientRecordReportValue;
const facts=renderToStaticMarkup(<PatientRecordReport report={legacy}/>);assert.match(facts,/detail=two/);assert.doesNotMatch(facts,/page=null/);
console.log('CheckItemsReport and PatientRecordReport typed originals: passed (4 scenarios)');

for (const [code,label] of Object.entries({input_cap:'资料太多，超出一次能处理的量',cumulative_input_cap:'本次检查已达到使用限额',time_cap:'本次检查时间已用完'})) {
 const stopped=renderToStaticMarkup(<CheckItemsReport report={{...report,completion:{...report.completion,stop_reason:code}}}/>);
 assert.match(stopped,/1 项需人工核对/);assert.ok(stopped.includes(label));
}
const tableStopped=renderToStaticMarkup(<CheckItemsReport report={{...report,table_review_contract:'frozen_table_items_v1',table_ref:{sheet:'合成表',row_indices:[2]},completion:{...report.completion,status:'complete',host_missing_pairs:0,stop_reason:'cumulative_input_cap'}} as CheckItemsReportValue}/>);
assert.ok(tableStopped.includes('本次检查已达到使用限额（各项结论已全部提交）'));
console.log('Completion DOM: three budget stop reasons passed');

const excluded:CheckItemsReportValue={...report,overall_verdict:'本技能无范围内对象',completion:{...report.completion,status:'complete',resolved_pairs:1,model_submitted_pairs:0,host_scope_pairs:1,scope_checked_pairs:1,assessed_pairs:0},object_scope:{mode:'scope_first/v1',excluded_objects:1,decisions:[{object_id:'o',decision:'out_of_scope',scope_quote:'明确排除家具',reason:'属于家具',check_ids:['c'],items:[{...report.items[0],origin:'host_scope',basis:report.items[0].basis}]}]}};
const scopeHtml=renderToStaticMarkup(<CheckItemsReport report={excluded}/>);
assert.match(scopeHtml,/范围核对汇总/);assert.match(scopeHtml,/范围外对象 1 个/);assert.match(scopeHtml,/本技能无范围内对象/);assert.match(scopeHtml,/范围已核对 1 项/);assert.match(scopeHtml,/检查已执行 0 项/);assert.doesNotMatch(scopeHtml,/用户范围条款|覆盖检查项/);assert.doesNotMatch(scopeHtml,/总体结论：合理/);
console.log('Scope-first exclusion list, separate counters and all-excluded label passed');

const ruleReport:CheckItemsReportValue={...report,coverage_snapshot:{local_rule_snapshot:{}},items:[{...report.items[0],basis_status:{object_original:'verified',reference_original:'not_found',local_rule_original:'verified'},basis:[...report.items[0].basis,{source_ref:'rule-r',excerpt:'测试用本院规定',quote:'测试用本院规定',role:'local_rule_original',rule_id:'TEST-R1',skill_version_id:'rule-version'},{source_ref:'guide-r',excerpt:'合成指南',quote:'合成指南',document_name:'合成指南',role:'reference_original',page_no:4}]}]};
const ruleHtml=renderToStaticMarkup(<CheckItemsReport report={ruleReport}/>);
assert.match(ruleHtml,/本院规则原文/);assert.match(ruleHtml,/依据资料《合成指南》/);assert.doesNotMatch(ruleHtml,/指南·说明书原文/);assert.match(ruleHtml,/本条原文/);
assert.doesNotMatch(ruleHtml,/TEST-R1|rule-version/);assert.match(ruleHtml,/本院规则引文：引文已核对/);
const ruleStart=ruleHtml.indexOf('本院规则引文：引文已核对');
const ruleBlock=ruleHtml.slice(ruleStart,ruleHtml.indexOf('</section>',ruleStart));
assert.doesNotMatch(ruleBlock,/第.*页|page=|查看补充原文|下载原文件/);
assert.match(ruleBlock,/测试用本院规定/);
console.log('Local rule source roles, exact excerpts and no fabricated PDF location passed');

const skillRuleReport:CheckItemsReportValue={...ruleReport,table_review_contract:'frozen_table_items_v1',
 table_ref:{file_id:'synthetic',sheet:'明细表',row_indices:[2],source_type:'spreadsheet'},items:ruleReport.items.map(item=>({...item,
  basis:item.basis.map(b=>b.role==='local_rule_original'?{...b,rule_origin:'skill_check',document_name:'作者检查项',quote:'同一项目不能重复收费。'}:b)}))};
const skillRuleHtml=renderToStaticMarkup(<CheckItemsReport report={skillRuleReport}/>);
assert.match(skillRuleHtml,/技能规则原文/);assert.match(skillRuleHtml,/技能规则引文：引文已核对/);
assert.doesNotMatch(skillRuleHtml,/TEST-R1|rule-version/);assert.match(skillRuleHtml,/同一项目不能重复收费/);
assert.doesNotMatch(skillRuleHtml,/本院规则原文|本院规则引文/);
console.log('Table author rules retain their own label and verbatim source: passed');

for (const marker of ['author_check_quote/v1', 'author_check_quote/v2']) {
 const markedReport: CheckItemsReportValue = {...ruleReport,
  coverage_snapshot: {local_rule_snapshot: {skill_rule_basis: marker}}};
 const markedHtml = renderToStaticMarkup(<CheckItemsReport report={markedReport}/>);
 assert.match(markedHtml, /技能规则引文：引文已核对/);
 assert.doesNotMatch(markedHtml, /本院规则引文/);
}
const unknownRuleHtml = renderToStaticMarkup(<CheckItemsReport report={{...ruleReport,
 coverage_snapshot: {local_rule_snapshot: {skill_rule_basis: 'author_check_quote/v999'}}}}/>);
assert.match(unknownRuleHtml, /本院规则引文：引文已核对/);
assert.doesNotMatch(unknownRuleHtml, /技能规则引文/);
console.log('Only supported v1/v2 author-check markers receive the skill-rule citation label: passed');

// Rendering filters presentation only; the persisted coverage denominator stays complete.
const mixed: CheckItemsReportValue = {...report, completion: {...report.completion, expected_pairs:6,
 counts:{issue:1,manual_required:1,not_checked:1,no_concern:1,not_applicable:1,out_of_scope:1}},
 items: (['no_concern','not_applicable','out_of_scope','not_checked','manual_required','issue'] as const).map(code =>
 ({...report.items[0],check_id:code,object_id:code,object_name:`对象_${code}`,conclusion_code:code}))};
const mixedHtml=renderToStaticMarkup(<PatientRecordReport report={mixed}/>);
for (const code of ['no_concern','not_applicable','out_of_scope']) assert.ok(mixedHtml.includes(`对象_${code}`));
assert.match(mixedHtml,/本次检查的对象/);
assert.match(mixedHtml,/1 项需人工核对/);
assert.match(mixedHtml,/class="[^"]*text-muted-foreground" aria-label="对象_no_concern[^"]*未见问题/);
assert.doesNotMatch(mixedHtml,/全部已检查/);
assert.equal(mixed.items.length,6);assert.equal(mixed.completion.expected_pairs,6);
console.log('CheckItemsReport coverage and quiet status cells preserved: passed');

const unfinishedReference=renderToStaticMarkup(<CheckItemsReport report={{...report,items:[{...report.items[0],origin:'model',conclusion_code:'not_checked',gap_reasons:['invalid_basis_claim'],basis:[{...source,quote:source.excerpt,role:'reference_original'}]}]}}/>);
assert.match(unfinishedReference,/甲😀/);
assert.doesNotMatch(unfinishedReference,/href="[^"]*patient-records/,'reference material must not acquire a link to the current record when unfinished cards merge');
console.log('Grouped unfinished references retain quotes without inventing current-record links: passed');

const groupedRule=renderToStaticMarkup(<CheckItemsReport report={{...ruleReport,items:[{...ruleReport.items[0],conclusion_code:'not_checked',gap_reasons:['invalid_basis_claim']}]}}/>);
assert.match(groupedRule,/本院规则原文/);assert.doesNotMatch(groupedRule,/TEST-R1|rule-version/);
assert.match(groupedRule,/测试用本院规定/);assert.match(groupedRule,/依据资料《合成指南》/);
console.log('Grouped unfinished sources reuse original role labels and verbatim excerpts: passed');

const supplemental=renderToStaticMarkup(<CheckItemsReport report={{...report,items:[{...report.items[0],
  proposed_conclusion:'待核合成判断',basis:[{...report.items[0].basis[0],channel:'supplement_table',general_run_id:'run-synthetic'}]}]}}/>);
assert.match(supplemental,/待核原判断.*待核合成判断/);
assert.match(supplemental,/查看补充原文/);
assert.match(supplemental,/下载原文件/);
