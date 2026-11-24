import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
import type { DecisionResult, DecisionRules } from './types';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/', pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const) Object.defineProperty(globalThis,key,{value:dom.window[key], configurable:true});
Object.assign(globalThis,{React, IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
Object.defineProperty(globalThis,'PointerEvent',{value:dom.window.MouseEvent, configurable:true});
dom.window.HTMLElement.prototype.scrollIntoView=()=>{};
const a = require('../../../../backend/tests/fixtures/decision_rules/a_drug_selection.json') as DecisionRules;
const b = require('../../../../backend/tests/fixtures/decision_rules/b_record_quality.json') as DecisionRules;
const calls: unknown[][]=[];
let reviewed=false;
let failReview=false;
let batchDecision: DecisionResult | null=null;
const walkthrough = require('./__fixtures__/decision-result-walkthrough.json');
const realDecision = () => structuredClone(walkthrough.decision) as DecisionResult;
const actual=require('@/lib/api');const id=require.resolve('@/lib/api');
require.cache[id]={id,filename:id,loaded:true,exports:{...actual,
  getResultViewItems:async (_:string,q: {display?:string;display_bucket?:string;problem?:string})=>{calls.push(['list',q]);return batch(q);},
  getResultView:async()=>({source:'legacy'}),
  markDecisionReview:async (_:string,index:number,stage:string)=>{calls.push(['review',index,stage]);if(failReview) throw Error('failed');if(stage==='complete') reviewed=true;return {reviewed};},
  downloadResultView:async (_:string,q:unknown)=>{calls.push(['export',q]);return new Blob(['fixture']);},
}} as never;
const exp=require.resolve('@/lib/artifact-export');require.cache[exp]={id:exp,filename:exp,loaded:true,exports:{...require('@/lib/artifact-export'),downloadBlob:()=>{}}} as never;
const {render,screen,fireEvent,cleanup,act,within}=require('@testing-library/react');
const {sectionsWordHtml}=require('@/components/result-view/AuthorResult');
const {DecisionResultView}=require('./DecisionResultView');const {DecisionRulesView}=require('./DecisionRulesView');const {DecisionBatchResults}=require('./DecisionBatchResults');
const {inputDependencies,calculationText,conditionText}=require('./presentation');
function decision(rules=a):DecisionResult {
  return {schema_version:'decision_result/v1',rules,completed:true,conclusion:{id:'weak',label:'弱推荐',reasons:[]},calculations:{efficacy_score:20,economy_score:2,total:62},checks:{},trace:[{step:'selected',node_id:'conclusion',row_id:'a_weak',result:'weak'},{step:'default',id:'economy',status:'absent',result:'low',basis:{author_text:'缺资料按最低档计分'}}],source_catalog:{doc:[{document_name:'说明书',page_no:6,excerpt:'合成临床试验原文'}]},accepted_facts:{efficacy:{status:'value',value:'high',sources:[{source_ref:'doc'}]}},supplementary_output:'## 后续建议\n补充内容不参与评分'};
}
function batch(q: {display?:string;display_bucket?:string;problem?:string}={}) {
  const d=batchDecision ? structuredClone(batchDecision) : decision(b);
  if(!batchDecision){d.conclusion={id:'a',label:'甲级',reasons:[]};d.checks={copy_check:{hit:true,hit_count:2,unknown_count:0}};}
  const rows=[{bucket:'problem',summary:batchDecision?'甲级；原因尚未分类 1 项':'甲级；复制雷同',item_index:0,label:'住院号 0418',display:'甲级',state:'done',child_run_id:'child',decision:d,reviewed,reasons:batchDecision ? d.conclusion.reasons : [],view:null}, {bucket:'manual',summary:'待人工判断',item_index:1,label:'住院号 0533',display:'待人工判断',state:'manual_required',child_run_id:'manual',decision:{...d,conclusion:{id:'manual',label:'待人工判断',reasons:['查房时间两处记录不一致']}},reviewed:false,reasons:['查房时间两处记录不一致'],view:null},{bucket:'not_finished',summary:'没查完：运行未完成',item_index:2,label:'住院号 0611',display:'未完成',state:'not_checked',child_run_id:null,reviewed:false,reasons:['运行未完成'],view:null}];
  const picked=rows.filter(r=>(!q.display || r.display===q.display)&&(!q.problem || r.item_index===0));
  const counts=Object.fromEntries(picked.map(r=>[r.bucket,1]));
  const filtered=picked.filter(r=>!q.display_bucket || r.bucket===q.display_bucket)
    .map(r=>({...r,display_bucket:r.bucket,...(!batchDecision && r.item_index===0 ? {representative_issue:'主要问题：住院号 0418·复制雷同'} : {})}));
  return {run_id:'batch',rows:filtered,total:3,filtered:filtered.length,offset:0,counts,display_counts:counts,display_total:picked.length,shape:null,unfinished:false,decision_projection:{total:3,completed:2,manual:1,unfinished:1,conclusions:{a:{label:'甲级',count:1}},checks:{copy_check:{label:'复制雷同',records:1,occurrences:2,unknown_records:0}}}};
}
afterEach(()=>{cleanup();calls.length=0;reviewed=false;failReview=false;batchDecision=null;});
test('certain result, concrete reason, missing-data notice and clickable source panel',()=>{
  render(<DecisionResultView decision={decision()} objectLabel="托莱西单抗"/>);
  assert.ok(screen.getByRole('heading',{name:'弱推荐'}));assert.match(screen.getByLabelText('本次评价结论').textContent,/总分 62分/);
  assert.match(screen.getByLabelText('本次评价结论').textContent,/本次未找到依据.*按评分标准/);
  fireEvent.click(screen.getAllByRole('button',{name:'说明书 第6页'})[0]);assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('合成临床试验原文'));
  assert.equal((screen.getByText('计算明细').closest('details') as HTMLDetailsElement).open,false);
  assert.equal((screen.getByText('补充评价说明（不参与评分）').closest('details') as HTMLDetailsElement).open,false);
});
test('manual result never wears a definite grade; confirmed part and missing item stay visible',()=>{
  const d=decision();d.conclusion={id:'manual',label:'强推荐',reasons:['替代药资料还没核清']};
  render(<DecisionResultView decision={d}/>);const card=screen.getByLabelText('本次评价结论');
  assert.ok(within(card).getByRole('heading',{name:'待人工判断'}));assert.doesNotMatch(card.textContent,/强推荐/);assert.match(card.textContent,/已确认部分.*总分 62分/);assert.match(card.textContent,/还需核对.*原因尚未分类/);
});
test('human override comes first with system original retained',()=>{
  const view={conclusion:{value:'不选用',edit:{reason:'人工核对确认',at:'now'}},fields:[],refs:{}};
  render(<DecisionResultView decision={decision()} view={view as never}/>);
  const card=screen.getByLabelText('本次评价结论');assert.ok(within(card).getByRole('heading',{name:'不选用'}));assert.match(card.textContent,/系统计算原值：弱推荐/);
});
test('quality checks show time endpoints, duration, standard and collapsed normal items',()=>{
  const d=decision(b);d.checks=Object.fromEntries(b.checks.map(n=>[n.id,{hit:false,hit_count:0,unknown_count:0}]));d.checks.first_late={hit:true,hit_count:1,unknown_count:0};
  d.trace=[{step:'elapsed',id:'first_hours',operands:['2026-10-01 01:00','2026-10-01 10:00'],result:9}];
  render(<DecisionResultView decision={d}/>);assert.match(screen.getByLabelText('首次病程耗时').textContent,/起点（入院时间）：2026.*终点（首次病程完成时间）：2026.*相隔：9 小时.*标准要求/);
  const normal=screen.getByText('已检查，未发现问题 3 项（可展开抽查）').closest('details');assert.equal(normal.open,false);fireEvent.click(normal.querySelector('summary'));assert.equal(normal.open,true);
});
test('readonly rule view supports search and chapter filtering',()=>{
  render(<DecisionRulesView rules={a}/>);fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:'经济性'}});assert.match(screen.getByLabelText('评分规则').textContent,/经济性/);assert.equal(screen.queryByRole('heading',{name:'有效性得分'}),null);
  fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:''}});fireEvent.change(screen.getByLabelText('按标准章节筛选'),{target:{value:'六项评分'}});assert.match(screen.getByLabelText('评分规则').textContent,/经济性/);
});
test('batch counts, filters, export and explicit persistent review',async()=>{
  await act(async()=>{render(<DecisionBatchResults runId="batch" canReview/>);});
  assert.equal(screen.getAllByRole('group',{name:'按结果筛选'}).length,1);
  assert.ok(screen.getByText('主要问题：住院号 0418·复制雷同'));
  assert.equal(screen.getAllByText('未核对').length,3);assert.equal(calls.some(c=>c[0]==='review'),false);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'需人工 1'})));assert.equal(screen.getAllByText('未核对').length,1);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出筛选明细'})));assert.deepEqual(calls.find(c=>c[0]==='export')?.[1],{display:'',display_bucket:'manual',problem:''});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'全部 3'})));
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'1 份'})));assert.ok(screen.getByRole('button',{name:'住院号 0418'}));
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'住院号 0418'}).closest('tr')!.children[1]));assert.ok(calls.some(c=>c[0]==='review'&&c[2]==='opened'));assert.equal(reviewed,false);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'核对完成'})));assert.equal(reviewed,true);assert.ok(screen.getAllByText('已核对').length>=1);
});
test('failed review write remains unchecked',async()=>{
  await act(async()=>render(<DecisionBatchResults runId="batch" canReview/>));
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'住院号 0418'})));failReview=true;
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'核对完成'})));assert.equal(reviewed,false);assert.ok(screen.getByText('核对状态保存失败，请重试'));
});

test('rule Word export retains host numbers, human override and cited supplement',()=>{
  const d=decision();const view={decision:d,conclusion:{value:'不选用',edit:{reason:'人工改判'}},fields:[],supplementary_sections:[{title:'建议',text:'补充说明',key:'s',sources:[]}]} as never;
  const html=sectionsWordHtml(view);assert.match(html,/<h1>不选用<\/h1>/);assert.match(html,/系统原结论：弱推荐/);assert.match(html,/62/);assert.match(html,/补充评价说明（不参与评分）/);assert.match(html,/说明书 第6页：合成临床试验原文/);
});

test('unfinished result does not publish a calculated grade as a final conclusion',()=>{
  const d=decision();d.completed=false;render(<DecisionResultView decision={d}/>);
  const card=screen.getByLabelText('本次评价结论');assert.ok(within(card).getByRole('heading',{name:'未完成'}));assert.doesNotMatch(card.textContent,/弱推荐/);
});

test('equal scoring options display the selected condition and numeric references keep source dependencies',()=>{
  const r=structuredClone(a);r.inputs[0].options=[{id:'trial',label:'临床试验',value:2},{id:'experience',label:'人用经验',value:2}];
  r.calculations=[{id:'score',label:'证据得分',op:'sum',terms:[{ref:`${r.inputs[0].id}.value`}],max:2}];
  const d=decision(r);d.calculations={score:2};d.accepted_facts={[r.inputs[0].id]:{status:'value',value:'experience',sources:[{source_ref:'doc'}]}};
  d.trace=[];
  render(<DecisionResultView decision={d}/>);
  assert.ok(within(screen.getByRole('table',{name:'各章小计与总分'})).getByText(`${r.inputs[0].label}：人用经验`));
  assert.deepEqual(inputDependencies(r.calculations[0],r),[r.inputs[0].id]);
  assert.match(calculationText(r.calculations[0],r),new RegExp(`${r.inputs[0].label}得分`));
  assert.match(conditionText({op:'eq',left:{ref:r.inputs[0].id},right:{literal:'experience'}},r),/人用经验/);
});

test('ratio scores show saved actual operands, clipping and both cited inputs',()=>{
  const r=require('../../../../backend/tests/fixtures/decision_rules/economy_ratio.json') as DecisionRules;
  const d=decision(r);d.calculations={economy_score:3};d.trace=[{step:'ratio',id:'economy_score',numerator:200,denominator:100,scale:3,raw_result:6,clipped_result:3,result:3}];
  d.accepted_facts={lowest_cost:{status:'value',value:200,sources:[{source_ref:'low'}]},drug_cost:{status:'value',value:100,sources:[{source_ref:'drug'}]}};
  d.source_catalog={low:[{document_name:'最低费用原文',excerpt:'同周期费用200元'}],drug:[{document_name:'评价费用原文',excerpt:'同周期费用100元'}]};
  render(<DecisionResultView decision={d}/>);
  assert.ok(screen.getByText('3 / 3'));
  const how=screen.getByText('计算明细').closest('details');fireEvent.click(how.querySelector('summary'));
  assert.match(how.textContent,/最低治疗费用 ÷ 评价药品治疗费用 × 3，最高 3 分/);
  assert.match(how.textContent,/本次代入：200 ÷ 100 × 3；计算值 6；截取后 3；最终 3 分/);
  fireEvent.click(within(screen.getByRole('table',{name:'各章小计与总分'})).getByRole('button',{name:'最低费用原文'}));assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('同周期费用200元'));
  fireEvent.click(within(screen.getByRole('table',{name:'各章小计与总分'})).getByRole('button',{name:'评价费用原文'}));assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('同周期费用100元'));
});
test('ratio unknown reasons appear in how-it-was-calculated without a fabricated score',()=>{
  const r=require('../../../../backend/tests/fixtures/decision_rules/economy_ratio.json') as DecisionRules;
  const d=decision(r);d.conclusion={id:'manual',label:'待人工判断',reasons:['经济性得分：分母为 0']};d.calculations={economy_score:null};
  d.calculation_details={economy_score:{status:'unknown',reasons:['经济性得分：分母为 0']}};
  d.trace=[{step:'ratio',id:'economy_score',numerator:100,denominator:0,scale:3,raw_result:null,clipped_result:null,result:null,reasons:['经济性得分：分母为 0']}];
  render(<DecisionResultView decision={d}/>);
  assert.ok(screen.getByText('待人工判断 / 3'));
  const how=screen.getByText('计算明细').closest('details');assert.match(how.textContent,/100 ÷ 0 × 3.*最终 待人工判断 分.*分母为 0/);
});


test('how-it-was-calculated shows the saved selected branch and score including unknown propagation',()=>{
  const r=require('../../../../backend/tests/fixtures/decision_rules/select_branch_score.json') as DecisionRules;
  const d=decision(r);d.calculations={route_score:4,total:11};
  d.trace=[{step:'selected',node_id:'route_score',id:'route_score',row_id:'iv_row',selected_ref:'iv_score',result:4,reasons:[]}];
  const mounted=render(<DecisionResultView decision={d}/>);
  const how=screen.getByText('计算明细').closest('details');
  assert.match(how.textContent,/本次：使用途径为静脉时，取 药剂学与使用方法\(静脉\)得分；取到 4 分/);
  assert.doesNotMatch(how.textContent,/\[object Object\]|NaN/);
  mounted.unmount();d.calculations={route_score:null,total:null};d.trace[0]={...d.trace[0],result:null,reasons:['静脉组资料不足']};
  render(<DecisionResultView decision={d}/>);
  assert.match(screen.getByText('计算明细').closest('details').textContent,/取到 待人工判断 分；静脉组资料不足/);
});


test('only structural summaries stay expanded; intermediate reasons and sources remain accessible',()=>{
  const r=structuredClone(a);
  r.calculations=[
    {id:'raw',label:'费用原式',op:'ratio',numerator:{ref:'efficacy'},denominator:{literal:1},group:'费用章'},
    {id:'effective',label:'有效比例',op:'select',rows:[{id:'take',label:'采用',value:{ref:'raw'}}],group:'费用章'},
    {id:'subtotal',label:'费用章小计',op:'sum',terms:[{ref:'effective'}],group:'费用章'},
    {id:'bounded',label:'有标称满分的项目',op:'select',rows:[],max:5},
    {id:'total',label:'总分',op:'sum',terms:[{ref:'subtotal'}]},
  ];
  const d=decision(r);d.calculations={raw:null,effective:null,subtotal:null,bounded:3,total:null};
  d.conclusion={id:'manual',label:'待人工判断',reasons:['费用需核对']};
  d.calculation_details={raw:{status:'unknown',reasons:['费用原文存在冲突']}};
  render(<DecisionResultView decision={d}/>);
  const table=screen.getByRole('table',{name:'各章小计与总分'});
  assert.ok(within(table).getByText('费用章小计'));assert.ok(within(table).getByText('总分'));
  assert.ok(within(table).getByText('有标称满分的项目'));
  assert.equal(within(table).queryByText('费用原式'),null);assert.equal(within(table).queryByText('有效比例'),null);
  const details=screen.getByText('计算明细').closest('details');assert.equal(details.open,false);
  assert.match(details.textContent,/费用原式.*有效比例/);
  const warning=screen.getByRole('region',{name:'计算待人工原因'});
  assert.match(warning.textContent,/计算条件尚未核清/);assert.equal(warning.closest('details'),null);
  fireEvent.click(within(warning).getByRole('button',{name:'说明书 第6页'}));
  assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('合成临床试验原文'));
  fireEvent.click(details.querySelector('summary'));assert.equal(details.open,true);
});

test('batch detail uses the same collapsed calculation view',async()=>{
  await act(async()=>render(<DecisionBatchResults runId="batch"/>));
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'住院号 0418'})));
  assert.equal(screen.getByText('计算明细').closest('details').open,false);
});

function assertWalkthroughResult() {
  const warning=screen.getByRole('region',{name:'计算待人工原因'});
  assert.equal(within(warning).getAllByRole('listitem').length,24);
  assert.equal(warning.querySelectorAll('[data-warning-key^="fact:"]').length,23);
  const packaging=warning.querySelector('[data-warning-key="fact:packaging:"]')!;
  assert.match(packaging.textContent!,/规格与包装.*影响：药学特性、表内暂算总分/);
  const top=screen.getByLabelText('本次评价结论').textContent!;
  assert.match(top,/还需核对.*项/);
  assert.doesNotMatch(top,/原文看不清/);
  assert.match(warning.textContent!,/是否有有效黑框警告/);
  assert.doesNotMatch(warning.textContent!,/中成药注册审评|静脉注射剂型|特殊输液器|避光输注/);
  assert.doesNotMatch(top,/中成药注册审评|静脉注射剂型|特殊输液器|避光输注/);
  const inactive=screen.getByLabelText('本次不适用的评分项') as HTMLDetailsElement;
  assert.equal(inactive.open,false);assert.equal(inactive.querySelectorAll('li').length,4);
  assert.match(inactive.textContent!,/中成药三结合证据小计：不适用/);
  assert.match(inactive.textContent!,/静脉药剂学与使用方法小计：不适用/);
  assert.doesNotMatch(inactive.textContent!,/待人工判断|原文看不清/);
  const table=screen.getByRole('table',{name:'各章小计与总分'});
  assert.equal(within(table).queryByText('中成药三结合证据小计'),null);
  assert.equal(within(table).queryByText('静脉药剂学与使用方法小计'),null);
  return warning;
}

test('real walkthrough groups missing facts, keeps their source, and collapses only unselected branches',()=>{
  render(<DecisionResultView decision={realDecision()}/>);
  const warning=assertWalkthroughResult();
  const pregnancy=warning.querySelector('[data-warning-key="fact:pregnancy:"]')!;
  fireEvent.click(within(pregnancy).getAllByRole('button')[0]);
  assert.match(screen.getByRole('complementary',{name:'出处'}).textContent!,/脱敏原文/);
  const missing=warning.querySelector('[data-warning-key="fact:same_min_cost:"]')!;
  fireEvent.click(within(missing).getByRole('button',{name:'查看原文'}));
  assert.match(screen.getByRole('complementary',{name:'出处'}).textContent!,/本项未提供可定位的原文出处/);
  const inactive=screen.getByLabelText('本次不适用的评分项') as HTMLDetailsElement;
  fireEvent.click(inactive.querySelector('summary')!);assert.equal(inactive.open,true);
});

test('real walkthrough batch detail uses the same deduplication and applicability rules',async()=>{
  batchDecision=realDecision();
  await act(async()=>render(<DecisionBatchResults runId="batch"/>));
  const row=screen.getByRole('button',{name:'住院号 0418'}).closest('tr')!;
  assert.match(row.textContent!,/原因尚未分类.*项/);
  assert.doesNotMatch(row.textContent!,/中成药注册审评|静脉注射剂型|特殊输液器|避光输注/);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'住院号 0418'})));
  assertWalkthroughResult();
});

test('uncertain selection keeps branch facts requiring manual review; fact actions target the fact once',()=>{
  const d=realDecision();d.trace=d.trace.filter(t=>t.step!=='selected');
  d.accepted_facts.route={status:'incomplete'};d.accepted_facts.drug_class={status:'incomplete'};
  const problems:string[]=[];
  render(<DecisionResultView decision={d} onProblem={(id:string)=>problems.push(id)}/>);
  assert.equal(screen.queryByLabelText('本次不适用的评分项'),null);
  const warning=screen.getByRole('region',{name:'计算待人工原因'});
  assert.equal(warning.querySelectorAll('[data-warning-key="fact:tcm_trial:"]').length,1);
  assert.equal(warning.querySelectorAll('[data-warning-key="fact:iv_form:"]').length,1);
  const pregnancy=warning.querySelector('[data-warning-key="fact:pregnancy:"]')!;
  fireEvent.click(within(pregnancy).getByRole('button',{name:'查看原文'}));
  assert.match(screen.getByRole('complementary',{name:'出处'}).textContent!,/脱敏原文/);
  fireEvent.click(within(pregnancy).getByRole('button',{name:'有问题'}));assert.deepEqual(problems,['pregnancy']);
});


function publicText(element: HTMLElement): string {
  const copy=element.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('details:not([open])').forEach(detail=>{
    const summary=detail.querySelector('summary')?.cloneNode(true);detail.replaceChildren(...(summary?[summary]:[]));
  });
  return copy.textContent || '';
}
for (const name of ['128f7824','632ffc69']) test(`PR5 ${name}: user-facing screen hides author prose and shows item scores and evidence`,()=>{
  const d=structuredClone(require(`./__fixtures__/${name}.json`).decision) as DecisionResult;
  render(<DecisionResultView decision={d}/>);
  const visible=publicText(screen.getByTestId('decision-result'));
  assert.doesNotMatch(visible,/U\d{2}|Q\d{2}|author-answers|提交 incomplete|作者第二轮口径/);
  const warning=screen.getByRole('region',{name:'计算待人工原因'});
  assert.doesNotMatch(warning.textContent!,/原文看不清|U\d{2}|Q\d{2}|author-answers/);
  assert.match(warning.textContent!,/提交或引用需修正.*事实格式或引用尚未通过核对/);
  const table=screen.getByLabelText('逐项得分表');
  assert.match(table.textContent!,/实际档位.*得分.*上限.*事实原文与标准依据/);
  assert.ok(table.querySelector('[data-score-kind="item"] [data-score-value="5"]'));
  assert.ok(table.querySelector('[data-score-value=""]'));
  assert.doesNotMatch(table.textContent!,/费用原式计算值/);
  assert.match(table.textContent!,/证据不足.*非已确认事实/);
  assert.doesNotMatch(visible,/暂得100分/);
  const audit=screen.getByText('作者核对记录与技术说明').closest('details')!;
  assert.equal(audit.open,false);assert.match(audit.textContent!,/U09|Q04/);
});

test('PR5 author standards remain readable and technical instructions remain intact in a closed disclosure',()=>{
  const r=structuredClone(a);r.inputs[0].basis={quote:'标准 U01 的原文需要保留',author_text:'Q04：内部口径'};
  r.inputs[0].instruction='U01 input/private.md：提交 incomplete';
  render(<DecisionRulesView rules={r}/>);
  const article=screen.getByText('标准依据：标准 U01 的原文需要保留').closest('article')!;
  const disclosure=within(article).getByText('作者口径与技术采集说明').closest('details')!;
  assert.equal(disclosure.open,false);
  assert.match(publicText(article),/标准 U01 的原文需要保留/);
  assert.doesNotMatch(publicText(article),/Q04|private.md|提交 incomplete/);
  fireEvent.click(disclosure.querySelector('summary')!);
  assert.match(publicText(article),/Q04.*U01 input\/private.md：提交 incomplete/);
});

test('PR2 applicability excludes a gap and preserves its host-provided reason for inspection',()=>{
  const d=realDecision();
  d.input_audit=[{input_id:'packaging',reported:null,accepted:{status:'incomplete'},applicability:'not_applicable',applicability_reason:'本次范围已排除'}];
  render(<DecisionResultView decision={d}/>);
  const warning=screen.getByRole('region',{name:'计算待人工原因'});
  assert.equal(warning.querySelector('[data-warning-key="fact:packaging:"]'),null);
  const inactive=screen.getByLabelText('本次不适用的评分项');assert.match(inactive.textContent!,/本次范围已排除/);
});
