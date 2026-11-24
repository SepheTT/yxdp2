import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {CheckItem,CheckItemsReportValue} from './CheckItemsReport';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
globalThis.fetch=async()=>{throw Error('Unexpected network/model in result DOM test');};
const {render,screen,fireEvent,cleanup,within}=require('@testing-library/react') as typeof import('@testing-library/react');
const {CheckItemsReport}=require('./CheckItemsReport') as typeof import('./CheckItemsReport');
const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
afterEach(cleanup);
const list=()=>screen.getByRole('navigation',{name:'需要处理的项'});
const detail=()=>screen.getByRole('article',{name:'单条详情'});
function pick(name:string){fireEvent.click(within(list()).getByRole('button',{name:new RegExp(name)}));}
function notes(){fireEvent.click(screen.getByRole('button',{name:/更多说明/}));}
function value(items:CheckItem[]):CheckItemsReportValue{return {...report('success'),items,completion:{...report('success').completion,expected_pairs:items.length,uncompleted_pairs:items.filter(i=>i.adoption_status!=='adopted'||!['completed','host_completed'].includes(i.execution_status||'')).length}};}
function merged(){const v=value(['issue','manual_required','no_concern','not_applicable'].flatMap(c=>[1,2,3,4].map(i=>({...item(i,c as Parameters<typeof item>[1]),object_name:'合成名称',check_id:c,check_label:`方面${c}`}))));
  v.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases={有问题:'issue',待人工:'manual_required',未见问题:'no_concern'};
  v.items.forEach(i=>{i.raw_answer=null;i.reason=`记录${i.object_id}的${i.check_id}理由`;i.basis.forEach(b=>b.quote=`原文${i.object_id}的${i.check_id}`);});
  v.coverage_snapshot!.objects=[1,2,3,4].map(i=>({object_id:`object-${i}`,members:[{sources:[{source_date:`2026-05-${20+i}`}]}]}));return v;}

test('headline counts pending as issue plus manual and shows the composition',()=>{
  render(<CheckItemsReport report={merged()}/>);
  assert.ok(screen.getByRole('heading',{name:'需要处理 8 项'}));assert.ok(screen.getByText('需要处理 8'));assert.ok(screen.getByText('无需处理 8'));
  assert.ok(screen.getByText('共检查 16 项（4 条记录 × 4 个方面）'));assert.ok(screen.getByRole('button',{name:'只看有问题 4 项'}));
  assert.equal(screen.queryByText('结果需人工复核'),null);assert.equal(document.querySelectorAll('.b2-counts,.b2-filters,.b2-result-item,.b2-general').length,0);
});
test('F4 partial: outer success cannot erase unfinished pairs; normal has a count and no item detail',()=>{
  render(<CheckItemsReport report={report('partial')}/>);
  assert.ok(screen.getByText('另有 3 项未完成，不算正常'));assert.equal(within(list()).getAllByRole('button').length,5);
  assert.equal(within(list()).queryByText('记录1'),null);assert.ok(screen.getByText('共检查 6 项（6 条记录 × 1 个方面）'));
  pick('记录4');assert.ok(within(detail()).getByText('资料太多，超出一次能处理的量'));
  pick('记录5');assert.ok(within(detail()).getByText('病程整理未完成'));
  pick('记录6');assert.ok(within(detail()).getByText('尚未形成可用的检查结果'));
});
test('unfinished-only report is amber and never shows the all-clear headline',()=>{
  render(<CheckItemsReport report={report('not_completed')}/>);
  assert.ok(screen.getByRole('heading',{name:'本次检查没有完成'}).classList.contains('pr-amber'));
  assert.equal(screen.queryByText('未见需要处理的问题'),null);assert.ok(screen.getByText('未完成的项不算正常'));
  assert.ok(within(detail()).getByText('这不是需人工的判断结论，也不计为正常。'));
});
test('partly unfinished with no findings also stays amber and inProgress says checking',()=>{
  const v=value([item(1,'no_concern'),item(2,'not_checked')]);const view=render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByRole('heading',{name:'有 1 项未完成'}));view.rerender(<CheckItemsReport report={v} inProgress/>);
  assert.ok(screen.getByRole('heading',{name:'正在检查'}));assert.equal(screen.queryByText('未见需要处理的问题'),null);
});
test('all-clear report shows the empty state with counts and no list',()=>{
  render(<CheckItemsReport report={value([item(1,'no_concern'),item(2,'not_applicable'),item(3,'not_applicable'),item(4,'not_applicable')])}/>);
  assert.ok(screen.getByText('未见需要处理的问题'));assert.ok(screen.getByText('这份记录没有需要处理的项目'));
  assert.ok(screen.getByText('共检查 4 项：未见问题 1 · 不涉及 3'));assert.equal(screen.queryByRole('navigation',{name:'需要处理的项'}),null);
  assert.ok(screen.getByText('检查已完成'));
});
test('clicking a bar segment filters the list and the chip clears it',()=>{
  render(<CheckItemsReport report={merged()}/>);fireEvent.click(screen.getByRole('button',{name:'只看待人工 4 项'}));
  assert.equal(within(list()).queryByText('方面issue'),null);assert.ok(within(list()).getByText('方面manual_required'));
  assert.equal(within(list()).queryByText('其余 8 项无需处理'),null);assert.ok(screen.getByText('只看：待人工'));
  fireEvent.click(screen.getByRole('button',{name:'清除筛选'}));assert.ok(within(list()).getByText('方面issue'));assert.ok(within(list()).getByText('其余 8 项无需处理'));
  fireEvent.click(screen.getByRole('button',{name:'只看有问题 4 项'}));fireEvent.click(screen.getByRole('button',{name:'只看有问题 4 项'}));assert.ok(within(list()).getByText('方面manual_required'));
});
test('merged row shows record count and switches records in the detail',()=>{
  render(<CheckItemsReport report={merged()}/>);assert.equal(within(list()).getAllByRole('button').length,2);
  assert.match(list().textContent||'',/4 条记录/);assert.ok(within(detail()).getByText('记录object-1的有问题理由'));
  fireEvent.click(within(detail()).getByRole('button',{name:'05-22'}));assert.ok(within(detail()).getByText('记录object-2的有问题理由'));
  assert.equal(within(detail()).queryByText('记录object-1的有问题理由'),null);assert.ok(within(list()).getByText('05-21 至 05-24'));
  for(const category of ['issue','manual_required']){
    pick(`方面${category}`);
    for(const n of [1,2,3,4]){fireEvent.click(within(detail()).getByRole('button',{name:`05-${20+n}`}));
      assert.ok(within(detail()).getByText(`记录object-${n}的${({issue:'有问题',manual_required:'待人工'} as Record<string,string>)[category]}理由`));assert.ok(within(detail()).getByText(`原文object-${n}的${category}`));}
  }
});
test("detail shows the item's own object quote or the missing-quote warning",()=>{
  const v=value([{...item(1,'issue'),object_name:'同名',reason:'理由甲'},{...item(2,'issue'),object_name:'同名',reason:'理由乙'}]);
  v.items[0].basis[0].quote='第一条自己的原文';v.items[1].basis=[];
  render(<CheckItemsReport report={v}/>);assert.ok(within(detail()).getByText('第一条自己的原文'));
  fireEvent.click(within(detail()).getByRole('button',{name:'记录 2'}));assert.ok(within(detail()).getByText('这条结论没有引用被检查记录本身的原文，请打开病历核对。'));
  assert.equal(within(detail()).queryByText('第一条自己的原文'),null);
});
test('empty recommendation renders no suggestion block',()=>{
  render(<CheckItemsReport report={value([{...item(1,'issue'),recommendation:''}])}/>);assert.equal(within(detail()).queryByRole('heading',{name:'建议'}),null);
});
test('detail replaces another object handle in reasons and recommendations without changing saved text',()=>{
  const handle='rs_28f73e2fdcbe44a115c991a0ad96181f';
  const v=value([{...item(1,'issue'),reason:`同${handle}，需核对相关记载。`,recommendation:'请对照rs_28f73e…核对。'},
    {...item(2,'no_concern'),object_id:handle,object_name:'另一条记录'}]);
  v.coverage_snapshot!.objects=[{object_id:handle,members:[{sources:[{source_date:'2026-05-21'}]}]}];
  const before=structuredClone(v),view=render(<CheckItemsReport report={v}/>);
  assert.ok(within(detail()).getByText('同另一条记录（05-21），需核对相关记载。'));
  assert.ok(within(detail()).getByText('请对照另一条记录（05-21）核对。'));
  assert.doesNotMatch(view.container.textContent||'',/rs_28f73e/);assert.deepEqual(v,before);
});
test('unadopted raw reasons also replace handles while source quotations retain them',()=>{
  const handle='rs_ba124abf1234567890abcdef12345678';
  const i={...item(1,'issue'),adoption_status:'rejected' as const,gap_reasons:['source_ref_unknown_or_unsent'],raw_answer:{reason:`同${handle}，保留原回答。`}};
  i.basis[0].quote=`原文中的${handle}不改。`;
  const v=value([i,{...item(2,'no_concern'),object_id:handle,object_name:'另一条记录'}]);
  render(<CheckItemsReport report={v}/>);
  assert.ok(within(detail()).getByText('同另一条记录，保留原回答。').closest('details'));
  assert.ok(within(detail()).getByText(`原文中的${handle}不改。`));
});
test('only other-record sources get an open-original link among additional evidence',()=>{
  const i=item(1,'issue');i.basis.push(...(['background','reference_original','local_rule_original','calculation'] as const).map((role,n)=>({...i.basis[0],source_ref:`other-${n}`,role,document_name:`资料${n}`,quote:`依据${n}`,excerpt:`依据${n}`})));
  render(<CheckItemsReport report={value([i])}/>);const evidence=within(detail()).getByRole('region',{name:'依据原文（4）'});
  assert.equal(within(evidence).getAllByRole('link',{name:/打开原文/}).length,1);
  for(const role of ['其他记录','依据资料','作者规则','计算说明'])assert.ok(within(evidence).getByText(role));
  assert.ok(within(evidence).getByText('资料1 · 第 1 页'));assert.equal(screen.queryByText('原文出处（1）'),null);assert.equal(screen.queryByRole('dialog'),null);
});
test('HIS evidence shows a human field label while preserving the original source',()=>{
  const i=item(1,'issue');
  const excerpt='"diagnosis": "合成诊断"';
  i.basis.push({...i.basis[0], role:'background', source_ref:'summary', quote:excerpt, excerpt});
  i.basis.push({...i.basis[0], role:'reference_original', source_ref:'guide', quote:excerpt, excerpt});
  const report=value([i]), saved=structuredClone(report);
  render(<CheckItemsReport report={report}/>);
  const evidence=within(detail()).getByRole('region',{name:'依据原文（2）'});
  assert.ok(within(evidence).getByText('诊断：合成诊断'));
  assert.ok(within(evidence).getByText(excerpt));
  assert.equal(within(evidence).getAllByRole('link',{name:/打开原文/}).length,1);
  assert.deepEqual(report,saved);
});
test('arrow keys move selection only when focus is inside the report',()=>{
  const view=render(<CheckItemsReport report={report('partial')}/>);const outside=document.createElement('input');document.body.append(outside);outside.focus();
  fireEvent.keyDown(outside,{key:'ArrowDown'});assert.ok(within(detail()).getByText('记录2'));outside.remove();
  const root=view.getByTestId('packet-check-items-report');root.focus();fireEvent.keyDown(root,{key:'ArrowDown'});assert.ok(within(detail()).getByText('记录3'));
  fireEvent.keyDown(root,{key:'ArrowUp'});assert.ok(within(detail()).getByText('记录2'));
});
test('keeps the selected row across a report refresh',()=>{
  const v=report('partial');const view=render(<CheckItemsReport report={v}/>);pick('记录3');
  const next=structuredClone(v);next.items[2].reason='刷新后的当前理由';view.rerender(<CheckItemsReport report={next}/>);
  assert.ok(within(detail()).getByText('刷新后的当前理由'));assert.ok(within(detail()).getByText('记录3'));
});
test('repeated arrow navigation keeps focus inside after leaving a detail control',()=>{
  const view=render(<CheckItemsReport report={report('partial')}/>);const next=within(detail()).getByRole('button',{name:'下一条 ↓'});next.focus();
  fireEvent.keyDown(next,{key:'ArrowDown'});assert.ok(within(detail()).getByText('记录3'));
  assert.equal(document.activeElement,view.getByTestId('packet-check-items-report'));
  fireEvent.keyDown(document.activeElement!,{key:'ArrowDown'});assert.ok(within(detail()).getByText('记录4'));
});
test('shows corresponding author words when the label is ambiguous',()=>{
  const v=report('success');v.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases['另一问题词']='issue';v.items[1].raw_answer={label:'issue'};
  render(<CheckItemsReport report={v}/>);assert.ok(within(detail()).getByText('作者对应词：需处理、另一问题词；本次未选明具体用词'));
  assert.ok(within(detail()).getByRole('heading',{name:'为什么有问题'}));
});
test('manual conclusions without an author word use the plain fallback heading',()=>{
  const v=value([item(1,'manual_required')]);v.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases={};
  render(<CheckItemsReport report={v}/>);assert.ok(within(detail()).getByRole('heading',{name:'为什么需要人工核对'}));
});
test('F4 general judgement on hidden normal items stays in the notes, never on unfinished/scope items',()=>{
  const v=report('partial');for(const i of [v.items[0],v.items[3]]){i.policy_notice='notice';i.policy_applied=true;}
  render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('方面甲 按通用标准判断'));notes();
  assert.ok(screen.getByText('有 1 项按通用标准判断。'));assert.equal(screen.queryByText('仅对实际采用通用标准的已完成项标注。'),null);
  assert.equal(within(detail()).queryByText(/判断标准：通用标准/),null);
});
test('D26 result notes join aspect labels without changing the underlying report',()=>{
  const labels=['核对指标一。','核对 U.S.。','核对字段分隔符是否为;','核对指标、日期、'];
  const v=value(labels.map((check_label,i)=>({
    ...item(i+1,'no_concern'),check_label,policy_notice:'通用标准',policy_applied:true,
    preparation_warnings:[{code:'narrative_proposals_discarded',notice:'整理提醒原文',discarded_count:0,discarded:[]}],
  })));
  const before=structuredClone(v);
  const joined='核对指标一、核对 U.S.、核对字段分隔符是否为;、核对指标、日期';
  render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByText(joined+' 按通用标准判断'));
  notes();
  assert.ok(screen.getByText('有 4 项按通用标准判断。'));
  assert.ok(screen.getByText('涉及方面：'+joined+'。'));
  assert.ok(screen.getByText('涉及方面：'+joined+'。请结合原文核对。'));
  assert.deepEqual(v,before);
});
test('reason prose shows readable evidence names and author words instead of internal numbers and codes (three object kinds)',()=>{
  for(const kind of ['合成用药','合成收费项','合成检验']){
    const it={...item(1,'issue'),object_name:kind,reason:'见E0002与E0009，故选manual_required。',recommendation:'请核对E0002。'} as CheckItem;
    it.basis=[...it.basis,{source_ref:'bg',excerpt:'背景片段',quote:'背景片段',wire_ref:'E0002',role:'background'}];
    const v=value([it]),before=structuredClone(v);render(<CheckItemsReport report={v}/>);
    assert.ok(within(detail()).getByText('见依据原文第1条与其他材料，故选待核。'));assert.ok(within(detail()).getByText('请核对依据原文第1条。'));
    assert.equal(within(detail()).queryByText(/E0002|E0009|manual_required/),null);assert.deepEqual(v,before);cleanup();
  }
});
test('the unadopted original answer is shown with the same readable replacement',()=>{
  const it={...item(1,'not_checked'),origin:'model',reason:'依据E0002判为issue。'} as CheckItem;
  it.basis=[{source_ref:'bg',excerpt:'背景片段',quote:'背景片段',wire_ref:'E0002',role:'background'}];
  render(<CheckItemsReport report={value([it])}/>);fireEvent.click(within(detail()).getByText('原回答（未采用）'));
  assert.ok(within(detail()).getByText('依据依据原文第1条判为需处理。'));
});
test('general policy is a single small line for the selected completed item',()=>{
  const v=value([item(1,'issue')]);v.items[0].policy_applied=true;v.items[0].policy_notice='notice';render(<CheckItemsReport report={v}/>);
  assert.ok(within(detail()).getByText('判断标准：通用标准（未设定本院“方面甲”的标准）'));
});
test('general policy notice requires that adopted citations used neither an author rule nor a bound reference (three object kinds)',()=>{
  const modes:[string,string|undefined,boolean][]=[];
  for(const kind of ['合成用药','合成收费项','合成检验'])for(const [mode,shown] of [['mixed',false],['authored_rule',false],['bound_reference',false],['model_general',true]] as [string,boolean][])modes.push([`${kind}${mode}`,mode,shown]);
  modes.push(['旧结果无字段',undefined,true]);
  const v=value(modes.map(([label,mode],i)=>{const it={...item(i+1,'issue'),object_name:label,check_label:label,policy_applied:true,policy_notice:'notice'} as CheckItem;if(mode)(it as CheckItem&{basis_mode?:string}).basis_mode=mode;return it;}));
  render(<CheckItemsReport report={v}/>);
  for(const [label,,shown] of modes){pick(label);assert.equal(!!within(detail()).queryByText(`判断标准：通用标准（未设定本院“${label}”的标准）`),shown,label);}
  notes();assert.ok(screen.getByText('有 4 项按通用标准判断。'));
  assert.ok(screen.getByText('涉及方面：合成用药model_general、合成收费项model_general、合成检验model_general、旧结果无字段。'));
});
test('F4 preparation warnings deduplicate identities and retain hidden normal warnings',()=>{
  const v=report('success');const warning={code:'narrative_proposals_discarded',notice:'保留整理提醒原文。',discarded_count:2,discarded:[{segment_id:'segment-a',proposal_index:1},{segment_id:'segment-a',proposal_index:2}]};
  v.items.forEach(i=>i.preparation_warnings=[warning]);render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('有整理提醒'));notes();
  assert.ok(screen.getByText('有 2 条要点未找到对应原文，请结合原文核对。'));assert.equal(screen.queryByText(/整理时有 2 条要点/),null);
  assert.ok(screen.getByText('保留整理提醒原文。'));
});
test('F4 authoritative unique rejected count is not summed from per-item counts',()=>{
  const v=report('success');v.preparation_coverage={narrative:{counts:{rejected:3}}};render(<CheckItemsReport report={v}/>);notes();assert.ok(screen.getByText('有 3 条要点未找到对应原文，请结合原文核对。'));
});
test('F4 accepted manual stays completed and warnings do not change its category',()=>{
  const v=report('success');v.items[2].evidence_warnings=[{code:'literal_claim_unverified'}];render(<CheckItemsReport report={v}/>);pick('记录3');
  assert.ok(within(detail()).getByRole('heading',{name:'为什么待核'}));assert.ok(within(detail()).getByText('有些说法没能在原文中找到对应文字，请结合原文核对。'));
  assert.equal(within(detail()).queryByText('尚未形成可用的检查结果'),null);
});
test('F4 rejected answer is unfinished and keeps its unadopted raw reason',()=>{
  const i={...item(1,'issue'),adoption_status:'rejected' as const,gap_reasons:['source_ref_unknown_or_unsent'],raw_answer:{reason:'原回答理由'}};
  render(<CheckItemsReport report={value([i])}/>);assert.ok(within(detail()).getByRole('heading',{name:'回答引用的出处未找到，未采用'}));
  assert.ok(within(detail()).getByText('原回答（未采用）'));assert.ok(within(detail()).getByText('原回答理由').closest('details'));
  assert.equal(within(detail()).queryByRole('heading',{name:'建议'}),null);assert.ok(within(detail()).getByRole('region',{name:'依据原文（1）'}));
});
test('packet details show reader reasons and exclude the archived analysis',()=>{
  const raw={reason:'未采用的公开理由',analysis:'仅供留档的分析甲'};
  const completed={...item(1,'issue'),reason:'采用的公开理由',raw_answer:raw};
  const rejected={...item(2,'issue'),adoption_status:'rejected' as const,
    gap_reasons:['source_ref_unknown_or_unsent'],raw_answer:{...raw,analysis:'仅供留档的分析乙'}};
  const view=render(<CheckItemsReport report={value([completed,rejected])}/>);
  pick('记录1');
  assert.ok(within(detail()).getByText('采用的公开理由'));
  assert.doesNotMatch(view.container.textContent||'',/仅供留档的分析/);
  pick('记录2');
  assert.ok(within(detail()).getByText('未采用的公开理由').closest('details'));
  assert.doesNotMatch(view.container.textContent||'',/仅供留档的分析/);
});
test('F4 zero and all host/model exclusions retain distinct non-normal messages',()=>{
  const view=render(<CheckItemsReport report={report('zero')}/>);assert.ok(screen.getByText('本次没有符合所选范围的记录'));assert.ok(screen.getByText(/没有符合的记录，不等于全部正常/));
  const excluded=report('excluded');view.rerender(<CheckItemsReport report={excluded}/>);assert.ok(screen.getByText('按已确认范围，本次没有需要继续检查的项目'));assert.ok(screen.getByText('这些记录按已确认范围不需继续检查；不等于它们全部正常。'));
  excluded.items.forEach(i=>{i.origin='model';i.execution_status='completed';});view.rerender(<CheckItemsReport report={structuredClone(excluded)}/>);
  assert.ok(screen.getByText('这些记录按已确认范围不需继续检查；不等于它们全部正常。'));assert.equal(screen.queryByText('这份记录没有需要处理的项目'),null);
});
test('F4 a filter that loses its rows is empty, never an all-clear claim',()=>{
  const v=report('partial');const view=render(<CheckItemsReport report={v}/>);fireEvent.click(screen.getByRole('button',{name:'只看需处理 1 项'}));
  view.rerender(<CheckItemsReport report={report('not_completed')}/>);assert.ok(screen.getByText('这一类暂时没有结果'));assert.equal(screen.queryByText('未见需要处理的问题'),null);
  fireEvent.click(screen.getByRole('button',{name:'清除筛选'}));assert.equal(within(list()).getAllByRole('button').length,2);
});
test('F4 zero columns never fabricates a narrative preparation failure',()=>{
  const v=report('partial');v.coverage_snapshot!.packet_v2!.fact_preparation={columns:[]};render(<CheckItemsReport report={v}/>);pick('记录5');
  assert.equal(screen.queryByText('病程整理未完成'),null);assert.ok(within(detail()).getByText('必需材料没有读全'));
});
test('F4 unverified quotation stays visible without a verification highlight and warnings attach by ref',()=>{
  const i=item(1,'issue');i.basis[0].wire_ref='E1';i.evidence_warnings=[{code:'literal_quote_unverified',ref:'E1'},{code:'evidence_bound_to_other_check',ref:'E1'},{code:'basis_extra_fields_ignored'}];
  render(<CheckItemsReport report={value([i])}/>);const quote=within(detail()).getByRole('region',{name:'本条引用的记录原文'});
  assert.equal(quote.querySelector('mark'),null);assert.equal(within(quote).queryByText('这段引用文字尚未与原文对应，请打开原文核对。'),null);
  assert.ok(within(quote).getByText('这段引文没能在原文中逐字找到，请打开原文核对。'));assert.ok(within(quote).getByText('这段依据原本用于其他方面的判断，请结合原文核对。'));
});
test('record excerpts render headings and field lists with the original verification state',()=>{
  const i=item(1,'issue');
  i.basis[0].quote='# 合成项目\n\n- 项目名称：甲项\n- [原字段](https://example.invalid)\n\n![图名](https://example.invalid/image.png)';
  const view=render(<CheckItemsReport report={value([i])}/>);
  const quote=()=>within(detail()).getByRole('region',{name:'本条引用的记录原文'});
  assert.ok(within(quote()).getByRole('heading',{name:'合成项目'}));
  assert.ok(within(quote()).getByRole('list'));
  assert.equal(within(quote()).queryByRole('link',{name:'原字段'}),null);
  assert.equal(within(quote()).queryByRole('img'),null);
  assert.ok(quote().querySelector('mark, [data-highlighted-excerpt]'));
  i.basis[0].wire_ref='E1';
  i.evidence_warnings=[{code:'literal_quote_unverified',ref:'E1'}];
  view.rerender(<CheckItemsReport report={value([i])}/>);
  assert.ok(within(quote()).getByRole('heading',{name:'合成项目'}));
  assert.equal(quote().querySelector('mark, [data-highlighted-excerpt]'),null);
  assert.ok(within(quote()).getByText(/没能在原文中逐字找到/));
});
test('R2 notes retain both background tables and actual delivery counts',()=>{
  const v=report('success');v.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:1,unread_count:0,all_retained_fallback:false,candidates:[{row_id:'b1',name:'合成记录甲',source:'合成来源',time:['2026-01-01'],reason:'按要求参考',referenced:true,unread:false},{row_id:'b2',name:'合成记录乙',source:'合成来源',time:[],reason:'与本次要求无关',referenced:false,unread:false}]}};
  render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('参考了 2 条其他记录'));notes();assert.ok(screen.getByText('本次参考了 2 条其他记录，另有 1 条没用上。'));
  assert.ok(within(screen.getByRole('region',{name:'本次没用上'})).getByText('合成记录乙'));assert.ok(within(screen.getByRole('region',{name:'本次参考'})).getByText('合成记录甲'));
});
test('R2 all-retained fallback and unread warning remain visible while notes are closed',()=>{
  const v=report('success');v.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:0,unread_count:0,all_retained_fallback:true,candidates:[]}};
  const view=render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('这次没能完成挑选，其他记录已全部参考'));v.preparation_coverage.background_delivery!.unread_count=3;view.rerender(<CheckItemsReport report={structuredClone(v)}/>);
  const warning=screen.getByText('还有 3 条其他记录没看完，相关判断未完成');assert.equal(warning.closest('details'),null);assert.ok(warning.classList.contains('pr-amber'));
  assert.equal(screen.queryByText('这次没能完成挑选，其他记录已全部参考'),null);assert.equal(screen.queryByRole('heading',{name:'参考的记录'}),null);
});
test('many unfinished records stay accessible by name and reason without dropping findings',()=>{
  const items=Array.from({length:40},(_,n)=>({...item(n+1,'not_checked'),gap_reasons:['packet_single_object_capacity_blocked']}));items.push({...item(41,'not_checked'),gap_reasons:['time_cap']},item(42,'issue'),item(43,'manual_required'));
  render(<CheckItemsReport report={value(items)}/>);assert.equal(within(list()).getAllByRole('button').length,43);pick('记录40');assert.ok(within(detail()).getByText('资料太多，超出一次能处理的量'));
  pick('记录41');assert.ok(within(detail()).getByText('检查时间已用完'));assert.ok(within(detail()).getByText('这不是需人工的判断结论，也不计为正常。'));
});
test('no internal words appear in platform-owned presentation',()=>{
  const view=render(<CheckItemsReport report={report('partial')}/>);notes();assert.doesNotMatch(view.container.textContent||'',/rs_|object_id|check_id|按范围无需检查|未定院内口径/);
});
test('the same presentation handles medication, charging and examination names supplied by data',()=>{
  for(const [name,aspect] of [['合成用药项目','剂量频次'],['合成收费项目','收费数量'],['合成检验项目','检查频次']]){
    const v=value([{...item(1,'issue'),object_name:name,check_label:aspect},{...item(2,'issue'),object_name:name,check_label:aspect},{...item(3,'no_concern'),object_name:name,check_label:'另一检查方面'}]);
    render(<CheckItemsReport report={v}/>);assert.equal(within(list()).getAllByRole('button').length,1);assert.ok(within(list()).getByText(name));
    assert.ok(within(detail()).getByRole('heading',{name:aspect}));assert.ok(within(list()).getByText('其余 1 项无需处理'));assert.ok(within(detail()).getByRole('button',{name:'记录 2'}));cleanup();
  }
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

test('已检用药按日期分开，并按方面打开已存理由与出处', () => {
  const rows = [
    {...item(1, 'no_concern'), object_name:'合成药', check_id:'indication', check_label:'使用目的', reason:'目的理由甲'},
    {...item(1, 'not_applicable'), object_name:'合成药', check_id:'duration', check_label:'疗程', reason:'疗程理由乙', basis:[]},
    {...item(2, 'no_concern'), object_name:'合成药', check_id:'indication', check_label:'使用目的', reason:'目的理由丙'},
  ];
  rows[0].basis[0].quote = '第一条使用目的原文';
  const v = value(rows);
  v.coverage_snapshot!.objects = [1,2].map(i => ({object_id:`object-${i}`, members:[
    {data_type:'MEDICATION',sources:[{source_date:`2026-05-2${i}`}]},
  ]}));
  render(<CheckItemsReport report={v}/>);
  const summary = screen.getByText(/本次检查了哪些用药/);
  assert.equal(summary.closest('details')?.open, false);
  fireEvent.click(summary);
  assert.equal(summary.closest('details')?.querySelectorAll('tbody tr').length, 2);
  fireEvent.click(screen.getByLabelText('查看合成药 2026-05-21 使用目的的原因和出处'));
  assert.ok(within(screen.getByRole('dialog')).getByText('目的理由甲'));
  assert.ok(within(screen.getByRole('dialog')).getByText('第一条使用目的原文'));
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:'关闭'}));
  fireEvent.click(screen.getByLabelText('查看合成药 2026-05-21 疗程的原因和出处'));
  assert.ok(within(screen.getByRole('dialog')).getByText('疗程理由乙'));
  assert.ok(within(screen.getByRole('dialog')).getByText('该项无已存出处。'));
  assert.equal(within(screen.getByRole('dialog')).queryByText('第一条使用目的原文'),null);
});
