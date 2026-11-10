import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
globalThis.fetch=async()=>{throw Error('Unexpected network/model in result DOM test');};
const {render,screen,fireEvent,cleanup,within}=require('@testing-library/react') as typeof import('@testing-library/react');
const {CheckItemsReport}=require('./CheckItemsReport') as typeof import('./CheckItemsReport');
const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
afterEach(cleanup);
test('F4 partial: outer success cannot erase unfinished pairs; normal has a count and no item detail',()=>{
  render(<CheckItemsReport report={report('partial')}/>);
  assert.ok(screen.getByText('已完成的 3 项照常保留；未完成的 3 项不计为正常，不能把本次结果当作全部检查完成。'));
  assert.ok(screen.getByText('1 项未完成：资料太多，超出一次能处理的量'));assert.ok(screen.getByText('1 项未完成：病程整理未完成'));assert.ok(screen.getByText('1 项未完成：尚未形成可用的检查结果'));
  assert.equal(document.querySelectorAll('article').length,5);assert.equal(screen.queryByText('记录1 · 方面甲 · 符合'),null);
  assert.equal(screen.getByLabelText('结果数量').querySelector('[data-category="manual_required"] strong')?.textContent,'1');
  assert.equal(screen.getByLabelText('结果数量').querySelector('[data-category="not_checked"] strong')?.textContent,'3');
});
test('F4 all unfinished stays not completed; technical failures never become author manual words',()=>{
  render(<CheckItemsReport report={report('not_completed')}/>);
  assert.ok(screen.getByText('本次检查尚未完成'));assert.equal(screen.getByLabelText('结果数量').querySelector('[data-category="manual_required"] strong')?.textContent,'0');
  assert.equal(screen.getAllByText(/这不是“需人工”的判断结论，也不计为正常。/).length,1);
});
test('F4 general judgement on hidden normal items stays in the top notice, never on unfinished/scope items',()=>{
  const value=report('partial');for(const i of [value.items[0],value.items[3]]){i.policy_notice='runtime notice';i.policy_applied=true;}
  render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('有 1 项使用通用判断（未定院内口径）。'));
  assert.ok(screen.getByText('其中包括只计数量的正常项；提醒在这里保留。'));assert.equal(screen.queryByText('此项按通用判断（未定院内口径）'),null);
});
test('F4 preparation warnings deduplicate proposal identities across objects, columns and hidden normal',()=>{
  const value=report('success');const warning={code:'narrative_proposals_discarded',notice:'保留整理提醒原文。',discarded_count:2,discarded:[{segment_id:'segment-a',proposal_index:1},{segment_id:'segment-a',proposal_index:2}]};
  value.items[0].preparation_warnings=[warning];value.items[1].preparation_warnings=[warning];value.items[2].preparation_warnings=[warning];
  render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('整理提醒：有 2 条要点找不回原文，已丢弃。'));
  assert.ok(screen.getByText('整理时有 2 条要点无法对应到原文，已忽略。这不代表原文没有相关记载。'));
});
test('F4 authoritative run unique rejected count is not summed from per-item counts',()=>{
  const value=report('success');value.preparation_coverage={narrative:{counts:{rejected:3}}};
  render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('整理提醒：有 3 条要点找不回原文，已丢弃。'));
});
test('F4 accepted model manual is completed, evidence warnings are nonblocking and do not change its class',()=>{
  const value=report('success');value.items[2].evidence_warnings=[{code:'literal_claim_unverified'}];render(<CheckItemsReport report={value}/>);
  assert.ok(screen.getByText('本次检查已完成，有需要处理的结果'));fireEvent.click(screen.getByRole('button',{name:'需人工 1'}));assert.equal(document.querySelectorAll('article').length,1);
  assert.ok(screen.getByText('记录3 · 方面甲 · 待核'));assert.ok(screen.getByText('部分说明还需结合原文核对。',{selector:'summary'}));
});
test('F4 raw answer wins only when matching frozen author alias; ambiguous canonical label is not assigned a random author word',()=>{
  const value=report('success');value.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases['另一问题词']='issue';value.items[1].raw_answer={label:'issue'};
  render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('记录2 · 方面甲 · 有问题'));assert.ok(screen.getByText('作者对应词：需处理、另一问题词；本次未选明具体用词'));
});
test('F4 rejected answer cannot appear as a completed issue even if execution completed',()=>{
  const value=report('not_completed');value.items[0]={...item(1,'issue'),adoption_status:'rejected',gap_reasons:['source_ref_unknown_or_unsent']};render(<CheckItemsReport report={value}/>);
  assert.equal(screen.getByLabelText('结果数量').querySelector('[data-category="issue"] strong')?.textContent,'0');assert.ok(screen.getByText('1 项未完成：回答引用的出处未找到，未采用'));
});
test('F4 zero objects and all host-scope exclusions have distinct messages, never all normal',()=>{
  const view=render(<CheckItemsReport report={report('zero')}/>);assert.ok(screen.getByText('本次没有符合所选范围的记录'));assert.ok(screen.getByText(/没有符合的记录，不等于全部正常/));
  view.rerender(<CheckItemsReport report={report('excluded')}/>);assert.ok(screen.getByText('按已确认范围，本次没有需要继续检查的项目'));assert.ok(screen.getByText('这些记录按已确认范围不需继续检查；不等于它们全部正常。'));
});
test('F4 empty filter is a filter empty state, not a successful all-clear claim',()=>{
  render(<CheckItemsReport report={report('not_completed')}/>);fireEvent.click(screen.getByRole('button',{name:'有问题 0'}));assert.ok(screen.getByText('这一类暂时没有结果'));assert.ok(screen.getByText('可以切换其他类别查看；正常项只在上方计数。'));
});
test('F4 zero columns never fabricates a narrative preparation failure',()=>{
  const value=report('partial');value.coverage_snapshot!.packet_v2!.fact_preparation={columns:[]};render(<CheckItemsReport report={value}/>);
  assert.equal(screen.queryByText(/项未完成：病程整理未完成/),null);assert.ok(screen.getByText('1 项未完成：必需材料没有读全'));
});
test('F4 evidence dialog distinguishes actual roles and retains original quote/location',()=>{
  render(<CheckItemsReport report={report('success')}/>);fireEvent.click(screen.getAllByRole('button',{name:'查看出处'})[0]);const dialog=screen.getByRole('dialog');
  assert.ok(within(dialog).getByText('原文类别：当前对象'));assert.ok(within(dialog).getByText('原始记录里的可核对片段。',{selector:'mark'}));
  assert.ok(within(dialog).getByText('这段原文属于当前检查的这条记录。'));assert.equal(within(dialog).queryByText('原文类别：依据资料'),null);
});

test('F4 a model-adopted range exclusion is distinct from host exclusion but neither is normal or unfinished',()=>{
  const value=report('excluded');for(const i of value.items){i.origin='model';i.execution_status='completed';}value.completion.host_pairs=0;value.completion.model_pairs=2;
  render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('按已确认范围，本次没有需要继续检查的项目'));assert.ok(screen.getByText('按范围无需检查 2 项 · 正常结果只计数量'));
});
test('F4 a nonblocking unverified quotation stays visible with its warning and is not highlighted as verified source text',()=>{
  const value=report('success');value.items[1].basis[0].wire_ref='E1';value.items[1].evidence_warnings=[{code:'literal_quote_unverified',ref:'E1'}];
  render(<CheckItemsReport report={value}/>);fireEvent.click(screen.getAllByRole('button',{name:'查看出处'})[0]);const dialog=screen.getByRole('dialog');assert.ok(within(dialog).getByText('这段引用文字尚未与原文对应，请打开原文核对。'));assert.equal(dialog.querySelector('mark'),null);
});

test('R2 result reports actual background deliveries and the two record lists',()=>{
  const value=report('success');value.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:1,unread_count:0,all_retained_fallback:false,
    candidates:[{row_id:'b1',name:'合成记录甲',source:'合成来源',time:['2026-01-01'],reason:'按要求参考',referenced:true,unread:false},
      {row_id:'b2',name:'合成记录乙',source:'合成来源',time:[],reason:'与本次要求无关',referenced:false,unread:false}]}};
  render(<CheckItemsReport report={value}/>);
  assert.ok(screen.getByText('背景按你的要求参考了 2 条，另有 1 条没用上。'));
  assert.ok(screen.getByText('查看这些记录'));assert.ok(screen.getByRole('heading',{name:'本次参考'}));
  assert.ok(within(screen.getByRole('region',{name:'本次没用上'})).getByText('合成记录乙'));
});

test('R2 unresolved all-retained and genuinely unread backgrounds have the approved minimal text',()=>{
  const value=report('success');value.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:0,unread_count:0,all_retained_fallback:true,candidates:[]}};
  const view=render(<CheckItemsReport report={value}/>);assert.ok(screen.getByText('这次没能完成挑选，背景记录已全部参考。'));
  value.preparation_coverage.background_delivery!.unread_count=3;view.rerender(<CheckItemsReport report={value}/>);
  assert.ok(screen.getByText('还有 3 条背景记录没看完，相关判断未完成。'));
  assert.equal(screen.queryByText('这次没能完成挑选，背景记录已全部参考。'),null);
});

test('same unfinished cause becomes one expandable card; distinct causes and accepted findings stay separate',()=>{
  const value=report('not_completed');value.items=Array.from({length:40},(_,index)=>({...item(index+1,'not_checked'),gap_reasons:['packet_single_object_capacity_blocked']}));
  value.items.push({...item(41,'not_checked'),gap_reasons:['time_cap']},item(42,'issue'),item(43,'manual_required'));
  value.completion={...value.completion,expected_pairs:43,resolved_pairs:2,uncompleted_pairs:41};
  render(<CheckItemsReport report={value}/>);
  assert.equal(document.querySelectorAll('article[data-category="not_checked"]').length,2);
  assert.equal(document.querySelectorAll('article[data-category="issue"]').length,1);
  assert.equal(document.querySelectorAll('article[data-category="manual_required"]').length,1);
  const heading=screen.getByRole('heading',{name:'40 项未完成：资料太多，超出一次能处理的量'});
  const card=heading.closest('article')!,details=card.querySelector('details')!;
  assert.equal(details.open,false);fireEvent.click(within(card).getByText('查看受影响的对象与方面（40 项）'));
  // jsdom does not implement the native summary toggle; all rows remain available to a real browser.
  assert.equal(card.querySelectorAll('tbody tr').length,40);
  assert.match(card.textContent||'',/缩小参考资料或背景记录的范围后重新生成版本/);
  assert.match(card.textContent||'',/这不是“需人工”的判断结论，也不计为正常/);
});

test('generic check reports also group unfinished items and retain the original answer inside details',()=>{
  const value=report('not_completed');delete value.evidence_policy;delete value.coverage_snapshot?.packet_v2;
  value.items=value.items.map(i=>({...i,origin:'model',gap_reasons:['object_or_evidence_role_mismatch'],reason:'原回答的说明留在详情中'}));
  value.items[1].gap_reasons.push('invalid_basis_claim');
  render(<CheckItemsReport report={value} showDiagnostics={false}/>);
  assert.equal(document.querySelectorAll('article').length,1);
  assert.ok(screen.getByRole('heading',{name:'2 项未完成：回答引用的原文与本条不符，未采用'}));
  assert.equal(document.querySelectorAll('details tbody tr').length,2);
  assert.ok(screen.getByText(/回答的出处说明不完整，未采用/).closest('details'));
  assert.doesNotMatch(screen.getByRole('heading',{name:/2 项未完成/}).textContent||'',/模型|token|JSON|manifest|v2|_mismatch/);
  assert.equal(screen.getAllByText('原回答的说明留在详情中').every(node=>!!node.closest('details')),true);
});
