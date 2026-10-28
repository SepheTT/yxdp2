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
const {conditionText, calculationText, conclusionRuleText, missingText, inputDependencies} = require('./presentation');
const calls: unknown[][]=[];
let reviewed=false;
let failReview=false;
const actual=require('@/lib/api');const id=require.resolve('@/lib/api');
require.cache[id]={id,filename:id,loaded:true,exports:{...actual,
  getResultViewItems:async (_:string,q: {display?:string;problem?:string})=>{calls.push(['list',q]);return batch(q);},
  getResultView:async()=>({source:'legacy'}),
  markDecisionReview:async (_:string,index:number,stage:string)=>{calls.push(['review',index,stage]);if(failReview) throw Error('failed');if(stage==='complete') reviewed=true;return {reviewed};},
  downloadResultView:async (_:string,q:unknown)=>{calls.push(['export',q]);return new Blob(['fixture']);},
}} as never;
const exp=require.resolve('@/lib/artifact-export');require.cache[exp]={id:exp,filename:exp,loaded:true,exports:{...require('@/lib/artifact-export'),downloadBlob:()=>{}}} as never;
const {render,screen,fireEvent,cleanup,act,within}=require('@testing-library/react');
const {sectionsWordHtml}=require('@/components/result-view/AuthorResult');
const {DecisionResultView}=require('./DecisionResultView');const {DecisionRulesView}=require('./DecisionRulesView');const {DecisionBatchResults}=require('./DecisionBatchResults');
function decision(rules=a):DecisionResult {
  return {schema_version:'decision_result/v1',rules,completed:true,conclusion:{id:'weak',label:'弱推荐',reasons:[]},calculations:{efficacy_score:20,economy_score:2,total:62},checks:{},trace:[{step:'selected',node_id:'conclusion',row_id:'a_weak',result:'weak'},{step:'default',id:'economy',status:'absent',result:'low',basis:{author_text:'缺资料按最低档计分'}}],source_catalog:{doc:[{document_name:'说明书',page_no:6,excerpt:'合成临床试验原文'}]},accepted_facts:{efficacy:{status:'value',value:'high',sources:[{source_ref:'doc'}]}},supplementary_output:'## 后续建议\n补充内容不参与评分'};
}
function batch(q: {display?:string;problem?:string}={}) {
  const d=decision(b);d.conclusion={id:'a',label:'甲级',reasons:[]};d.checks={copy_check:{hit:true,hit_count:2,unknown_count:0}};
  const rows=[{item_index:0,label:'住院号 0418',display:'甲级',state:'done',child_run_id:'child',decision:d,reviewed,reasons:[],view:null}, {item_index:1,label:'住院号 0533',display:'待人工判断',state:'manual_required',child_run_id:'manual',decision:{...d,conclusion:{id:'manual',label:'待人工判断',reasons:['查房时间两处记录不一致']}},reviewed:false,reasons:['查房时间两处记录不一致'],view:null},{item_index:2,label:'住院号 0611',display:'未完成',state:'not_checked',child_run_id:null,reviewed:false,reasons:['运行未完成'],view:null}];
  const picked=rows.filter(r=>(!q.display || r.display===q.display)&&(!q.problem || r.item_index===0));
  return {run_id:'batch',rows:picked,total:3,filtered:picked.length,offset:0,counts:{甲级:1,待人工判断:1,未完成:1},shape:null,unfinished:false,decision_projection:{total:3,completed:2,manual:1,unfinished:1,conclusions:{a:{label:'甲级',count:1}},checks:{copy_check:{label:'复制雷同',records:1,occurrences:2,unknown_records:0}}}};
}
afterEach(()=>{cleanup();calls.length=0;reviewed=false;failReview=false;});
test('plain language preserves open/closed bounds, first match, veto and missing defaults',()=>{
  const range={all:[{op:'gte',left:{ref:'total'},right:{literal:60}},{op:'lt',left:{ref:'total'},right:{literal:70}},{op:'eq',left:{ref:'alternative'},right:{literal:false}}]};
  const text=conditionText(range,a);assert.match(text,/60 分及以上/);assert.match(text,/不足 70 分/);
  assert.match(conditionText({op:'lte',left:{literal:60},right:{ref:'total'}},a),/60 分及以上/);
  assert.match(conditionText({op:'lte',left:{ref:'total'},right:{literal:70}},a),/70 分及以下/);
  assert.match(conditionText({op:'gt',left:{ref:'total'},right:{literal:60}},a),/超过 60 分/);
  assert.match(calculationText({...a.calculations[0],mode:'first_match'},a),/首个满足/);
  assert.match(conclusionRuleText(b.conclusion.rows[0],b),/单项否决.*丙级/);
  assert.match(missingText(a.inputs[2]),/按 未见优势 处理/);
  assert.deepEqual(inputDependencies(b.calculations[2],b),['copies']);
});
test('certain result, concrete reason, missing-data notice and clickable source panel',()=>{
  render(<DecisionResultView decision={decision()} objectLabel="托莱西单抗"/>);
  assert.ok(screen.getByRole('heading',{name:'弱推荐'}));assert.match(screen.getByLabelText('本次评价结论').textContent,/总分 62分/);
  assert.match(screen.getByLabelText('本次评价结论').textContent,/本次未找到依据.*按评分标准/);
  fireEvent.click(screen.getAllByRole('button',{name:'说明书 第6页'})[0]);assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('合成临床试验原文'));
  assert.equal((screen.getByText('怎么算的').closest('details') as HTMLDetailsElement).open,false);
  assert.equal((screen.getByText('补充评价说明（不参与评分）').closest('details') as HTMLDetailsElement).open,false);
});
test('manual result never wears a definite grade; confirmed part and missing item stay visible',()=>{
  const d=decision();d.conclusion={id:'manual',label:'强推荐',reasons:['替代药资料还没核清']};
  render(<DecisionResultView decision={d}/>);const card=screen.getByLabelText('本次评价结论');
  assert.ok(within(card).getByRole('heading',{name:'待人工判断'}));assert.doesNotMatch(card.textContent,/强推荐/);assert.match(card.textContent,/已确认部分.*总分 62分/);assert.match(card.textContent,/还需核对.*替代药资料/);
});
test('human override comes first with system original retained',()=>{
  const view={conclusion:{value:'不选用',edit:{reason:'人工核对确认',at:'now'}},fields:[],refs:{}};
  render(<DecisionResultView decision={decision()} view={view as never}/>);
  const card=screen.getByLabelText('本次评价结论');assert.ok(within(card).getByRole('heading',{name:'不选用'}));assert.match(card.textContent,/系统计算原值：弱推荐/);
});
test('quality checks show time endpoints, duration, standard and collapsed normal items',()=>{
  const d=decision(b);d.checks=Object.fromEntries(b.checks.map(n=>[n.id,{hit:false,hit_count:0,unknown_count:0}]));d.checks.first_late={hit:true,hit_count:1,unknown_count:0};
  d.trace=[{step:'elapsed',id:'first_hours',operands:['2026-10-01 01:00','2026-10-01 10:00'],result:9}];
  render(<DecisionResultView decision={d}/>);assert.match(screen.getByLabelText('首次病程耗时').textContent,/起点：2026.*终点：2026.*相隔：9 小时.*标准要求/);
  const normal=screen.getByText('已检查，未发现问题 3 项（可展开抽查）').closest('details');assert.equal(normal.open,false);fireEvent.click(normal.querySelector('summary'));assert.equal(normal.open,true);
});
test('readonly rule view supports search and chapter filtering',()=>{
  render(<DecisionRulesView rules={a}/>);fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:'经济性'}});assert.match(screen.getByLabelText('评分规则').textContent,/经济性/);assert.equal(screen.queryByRole('heading',{name:'有效性得分'}),null);
  fireEvent.change(screen.getByLabelText('搜索规则'),{target:{value:''}});fireEvent.change(screen.getByLabelText('按标准章节筛选'),{target:{value:'六项评分'}});assert.match(screen.getByLabelText('评分规则').textContent,/经济性/);
});
test('batch counts, filters, export and explicit persistent review',async()=>{
  await act(async()=>{render(<DecisionBatchResults runId="batch" canReview/>);});
  assert.ok(screen.getByText('共 3 份：已完成 2 份，其中 1 份待人工判断；未完成 1 份'));
  assert.equal(screen.getAllByText('未核对').length,3);assert.equal(calls.some(c=>c[0]==='review'),false);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'待人工判断 1'})));assert.equal(screen.getAllByText('未核对').length,1);
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'导出当前筛选结果'})));assert.deepEqual(calls.find(c=>c[0]==='export')?.[1],{display:'待人工判断',problem:''});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'1 份'})));assert.ok(screen.getByRole('button',{name:'住院号 0418'}));
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'住院号 0418'})));assert.ok(calls.some(c=>c[0]==='review'&&c[2]==='opened'));assert.equal(reviewed,false);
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
  assert.ok(screen.getByText(`${r.inputs[0].label}：人用经验`));
  assert.deepEqual(inputDependencies(r.calculations[0],r),[r.inputs[0].id]);
  assert.match(calculationText(r.calculations[0],r),new RegExp(`${r.inputs[0].label}得分`));
  assert.match(conditionText({op:'eq',left:{ref:r.inputs[0].id},right:{literal:'experience'}},r),/人用经验/);
});
