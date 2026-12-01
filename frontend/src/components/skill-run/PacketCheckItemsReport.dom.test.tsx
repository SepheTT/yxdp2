import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {CheckItem,CheckItemsReportValue} from './CheckItemsReport';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','localStorage','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
globalThis.fetch=async()=>{throw Error('Unexpected network/model in result DOM test');};
const {render,screen,fireEvent,cleanup,within,waitFor}=require('@testing-library/react') as typeof import('@testing-library/react');
const {CheckItemsReport}=require('./CheckItemsReport') as typeof import('./CheckItemsReport');
const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
afterEach(cleanup);
const matrix = () => within(screen.getByRole('table',{name:'本次检查的对象'}));
const detail = () => within(screen.getByRole('complementary',{name:'原文'}));
const pick = (name: RegExp) => fireEvent.click(matrix().getByRole('button',{name}));
const notes = () => fireEvent.click(screen.getByRole('button',{name:/更多说明/}));
function value(items: CheckItem[]): CheckItemsReportValue {
  const fixture = report('success');
  const incomplete = items.filter(i => i.adoption_status !== 'adopted').length;
  return {...fixture, items, completion: {...fixture.completion, expected_pairs:items.length,
    resolved_pairs:items.length - incomplete, uncompleted_pairs:incomplete, host_missing_pairs:0}};
}

test('workspace trial keeps a normal result with an incomplete reference openable', () => {
  const {checkingWorkspaceUi} = require('@/components/skill-studio/authoring-v3/checking-workspace-ui') as
    typeof import('@/components/skill-studio/authoring-v3/checking-workspace-ui');
  const {detail: savedTrial} = require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as
    typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const trial = savedTrial('success');
  const normal = [item(1, 'no_concern'), item(2, 'no_concern')];
  const result = value(normal);
  const notice = '参考章节乙未取得，需要核对。';
  const href = '/library?file_id=reference&reference_source=1';
  result.preparation_coverage = {reference_lookups: [{id: 'lookup', adapter: 'synthetic', check_ids: ['check-a'], sections: ['章节甲', '章节乙'],
    identities: [{state: 'found', object_ids: [normal[0].object_id],
      sections_missing: ['章节乙'], notice, review_entry: {label: '核对参考资料', href}}]}]};
  render(<>{checkingWorkspaceUi.renderResult({...trial, workspace_result: result})}</>);
  assert.ok(screen.getByText('未见问题 2 项'));
  assert.equal(matrix().queryByRole('rowheader', {name: '记录2'}), null);
  pick(/记录1.*未见问题.*参考资料待核对/);
  assert.ok(detail().getByText(notice));
  assert.equal(detail().getByRole('link', {name: '核对参考资料'}).getAttribute('href'), href);
  assert.ok(detail().getByText(normal[0].reason));
});

test('opens the verified operand excerpt from the calculation result', () => {
  const row = item(1, 'issue');
  row.basis = [{...row.basis[0], role:'calculation', wire_ref:'E0099', quote:'',
    calculation_result:{items:{dose:{value:'2', unit:'mg'}}},
    calculation_witnesses:[{source_ref:'operand', quote:'0.5', source_kind:'mda_medcase', start:2, end:5,
      locator:{kind:'snapshot_detail', version_id:'v', parse_run_id:'p', detail_id:'d', unit_id:'u',
        detail_start:10, detail_end:18, segment_index:1, snapshot_sha256:'s', manifest_sha256:'m',
        record_document_id:'doc', field:'data_content', start:0, end:8}}]}];
  const report = {...value([row]), encounter_ref:{encounter_id:'e', version_id:'v'}};
  render(<CheckItemsReport report={report}/>);
  fireEvent.click(screen.getByRole('button',{name:'计算结果'}));
  assert.match(detail().getByText(/合计 2/).textContent || '', /2 mg/);
  assert.ok(detail().getByText('0.5'));
  assert.ok(detail().getByRole('link',{name:'打开原文'}).getAttribute('href')?.includes('start=12&end=15'));
});

test('opens both dated member originals from the host segment and dose', () => {
  const first = '/patient-records/e?version=v&parse=p&detail=d1&unit=u1';
  const second = '/patient-records/e?version=v&parse=p&detail=d2&unit=u2';
  const day = '2026-01-01';
  const v = value([item(1, 'no_concern')]);
  v.calculation_segments = {objects:[{object_id:'s', name:'合成分段', member_count:2, member_urls:[first, second],
    outputs:[{step_id:'segments', value:{dates:[day], occurrences_by_date:{[day]:2},
      daily_member_indices:{[day]:[0,1]}}, gaps:[]},
    {step_id:'dose-by-day', value:{items:{dose:{value:'1', unit:'mg', by_day:{[day]:'1'}}},
      daily_member_indices:{[day]:[0,1]}}, gaps:[]}]}]};
  render(<CheckItemsReport report={v}/>);
  for (const title of ['逐日记录（1 天）', '逐日计算']) {
    const section = screen.getByText(title).closest('details')!;
    assert.deepEqual(within(section).getAllByRole('link', {hidden:true}).map(link => link.getAttribute('href')),
      [first, second]);
  }
});

test('lists unconfirmed original rows separately from the check matrix and totals', () => {
  const v = value([item(1, 'no_concern')]);
  v.coverage_snapshot!.objects = [
    {object_id:'object-1', name:'已确认甲'},
    {object_id:'object-2', name:'待核乙', members:[{raw_fields:{content:'待核原行一'}},{raw_fields:{content:'待核原行二'}}]},
    {object_id:'object-3', name:'范围外丙'},
  ];
  v.preparation_coverage = {target_selection:{schema_version:'target-selection/v2',decisions:[
    {object_id:'object-1',state:'included'}, {object_id:'object-2',state:'unknown',reason:'类别资料不足。'},
    {object_id:'object-3',state:'excluded'},
  ]}};
  render(<CheckItemsReport report={v}/>);
  assert.equal(matrix().queryByText(/待核乙|范围外丙/), null);
  assert.ok(screen.getByText(/1 个对象，1 个方面/));
  assert.ok(screen.getByRole('heading',{name:'已检查项中未见问题'}));
  const scope = within(screen.getByRole('region',{name:'范围未能确认'}));
  assert.equal(scope.getAllByRole('listitem').length, 2);
  assert.ok(scope.getByText('待核原行一'));
  assert.ok(scope.getByText('待核原行二'));
  assert.equal(scope.getAllByText('类别资料不足。').length,2);
  assert.ok(scope.getByText(/请人工核对/));
});

test('older scope receipts retain their checked rows and explain the historical scope', () => {
  const v = value([item(1, 'no_concern')]);
  v.preparation_coverage = {target_selection:{schema_version:'target-selection/v1',counts:{candidate:1,included:0,excluded:0,unknown:1},
    decisions:[{object_id:'object-1',state:'unknown'}]}};
  render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByText(/采用当时的检查范围口径/));
  assert.ok(matrix().getByRole('row', {name:/未见/}));
  assert.equal(screen.queryByRole('region',{name:'范围未能确认'}),null);
});

test('groups the headline, preserves each record reason and binds both sources to their original items', () => {
  const v = value([1,2].map(n => ({...item(n,'issue'), object_name:'同名记录', recommendation:'核对材料',
    reason:`原因 ${n} 见 E0002`, basis:[{...item(n,'issue').basis[0],quote:`逐字摘录 ${n}`},
      {...item(n,'issue').basis[0],wire_ref:'E0002',role:'background',source_ref:`ref-${n}`,document_name:`资料 ${n}`,quote:`参考片段 ${n}`}]})));
  const saved = structuredClone(v);
  render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByRole('heading',{name:'发现 1 个问题（涉及 2 条记录）'}));
  const findings = within(screen.getByRole('region',{name:'存在问题'}));
  assert.equal(findings.getAllByRole('listitem').length,1);
  assert.ok(findings.getByText(/原因 1 见 依据原文第1条/));
  assert.ok(findings.getByText(/原因 2 见 依据原文第1条/));
  assert.equal(matrix().getAllByRole('button',{name:/有问题/}).length,2);
  fireEvent.click(findings.getByRole('button',{name:'依据原文第1条 · 资料 2'}));
  const source = detail().getByText('参考片段 2').closest('section');
  assert.equal(source?.dataset.sourceSelected,'true');
  assert.ok(within(source!).getByRole('link',{name:'打开原文'}));
  assert.equal(detail().queryByText(/原因 2 见 依据原文第1条/), null);
  assert.equal(detail().queryByText('参考片段 1'),null);
  assert.deepEqual(v,saved);
});

test('real frozen fields label same-day objects; a quiet cell can be read without a second list', () => {
  const v=value([1,2].flatMap(n=>[
    {...item(n,'issue'),object_name:'合成名称'},
    {...item(n,n===1?'not_applicable':'no_concern'),object_name:'合成名称',check_id:'second',check_label:'另一方面',reason:`正常理由 ${n}`},
  ]));
  v.coverage_snapshot!.objects=[
    {object_id:'object-1',members:[{raw_fields:{data_source:'LONGTERM_ORDER',order_start_date:'2025-12-11',order_end_date:'2025-12-24'}}]},
    {object_id:'object-2',members:[{raw_fields:{data_source:'TEMPORARY_ORDER',execution_date:'2025-12-11'}}]},
  ];
  render(<CheckItemsReport report={v}/>);
  assert.ok(matrix().getByRole('rowheader',{name:/长期 12-11 → 12-24/}));
  const normal = matrix().getByRole('button',{name:/临时 12-11.*未见问题/});
  assert.doesNotMatch(normal.className,/bg-/);
  assert.doesNotMatch(matrix().getByRole('button',{name:/不适用|范围外/}).className,/bg-/);
  assert.match(matrix().getAllByRole('button',{name:/有问题/})[0].className,/bg-danger/);
  fireEvent.click(normal);
  assert.ok(detail().getByText('正常理由 2'));
  assert.equal(screen.queryByRole('dialog'),null);
  assert.equal(screen.queryByText(/本次检查了哪些|下一条/),null);
});

test('zero objects, all excluded and missing cells never claim all clear', () => {
  const gap = value([item(1,'no_concern')]);
  gap.coverage_snapshot!.check_ids=['check-a','missing'];
  for (const [fixture, title] of [[report('zero'),'未找到符合条件的对象'],[report('excluded'),'本次检查均不涉及'],[gap,'检查未完成']] as const) {
    const view=render(<CheckItemsReport report={fixture}/>);
    assert.ok(view.getByRole('heading',{name:title}));
    assert.equal(view.queryByRole('heading',{name:'未发现问题'}),null);
    assert.doesNotMatch(view.container.textContent || '',/全部已检查/);
    if (fixture===gap) assert.ok(matrix().getByText('没有结果'));
    cleanup();
  }
});
test('outer success does not hide unfinished entries or publish rejected replies', () => {
  const v=report('partial');
  v.items[4].raw_answer={reason:'可能有问题 E0009'};
  const quote='# 药品信息\n- 药品名称: 合成样品\n- 剂量: 40mg\n- 限值： > 5\n- 备注: **原样** &lt;';
  v.items[4].basis=[{...v.items[0].basis[0],quote}];
  const view=render(<CheckItemsReport report={v}/>);
  assert.match(view.container.textContent||'',/3 项未完成/);
  assert.equal(within(screen.getByRole('region',{name:'未完成的检查'})).getAllByRole('listitem').length,3);
  pick(/记录5.*未完成/);
  assert.ok(screen.getByText('病程整理未完成'));
  assert.ok(detail().getByText('相关病程还没有整理完成，这一项暂时没有结果。'));
  assert.ok(detail().getByText('可能有问题 （出处待核对）').closest('details'));
  const excerpt=within(detail().getByRole('heading',{name:'药品信息'}).closest('blockquote')!);
  assert.deepEqual(excerpt.getAllByRole('listitem').map(line=>line.textContent),
    ['药品名称: 合成样品','剂量: 40mg','限值： > 5','备注: **原样** &lt;']);
  assert.equal(v.items[4].basis[0].quote,quote);
  assert.equal(screen.queryByText(/查看原始摘录/),null);
});
test('originals format headings and lists while keeping comparison signs and literal prose', () => {
  const entry=item(1,'issue');
  entry.basis=[{...entry.basis[0],source_ref:'table_synthetic',quote:'# 注意\n> 5\n- 5\n- 没有键和值\n**原字**'}];
  const view=render(<CheckItemsReport report={value([entry])}/>);
  const excerpt=within(view.getByRole('complementary',{name:'原文'}).querySelector('blockquote')!);
  assert.ok(excerpt.getByRole('heading',{name:'注意'}));
  assert.equal(excerpt.getByRole('listitem').textContent,'没有键和值\n**原字**');
  assert.ok(excerpt.getByText(/> 5 - 5/));
});
test('a frozen HIS field is labeled and read as record evidence without masking a true reference gap', () => {
  const check=item(1,'issue');
  const quote='"diagnosis": "合成诊断"';
  const record={...check.basis[0],role:'background' as const,wire_ref:'E0001',document_name:'',quote,
    locator:{kind:'snapshot_detail' as const,version_id:'record-a',detail_id:'d',unit_id:'u',parse_run_id:'parse-a',
      snapshot_sha256:'a'.repeat(64),manifest_sha256:'b'.repeat(64),record_document_id:'d',segment_index:0,
      field:'data_content' as const,start:0,end:quote.length,detail_start:0,detail_end:quote.length}};
  check.basis=[record];
  check.basis_status.reference_original='not_found';
  check.evidence_warnings=[{code:'reference_original_basis_missing'}];
  const page=render(<CheckItemsReport report={value([check])}/>);
  const findings=within(screen.getByRole('region',{name:'存在问题'}));
  fireEvent.click(findings.getByRole('button',{name:'病历原文第1条 · 诊断'}));
  assert.ok(detail().getByText('诊断：合成诊断'));
  assert.ok(detail().getByText(/没有引用依据资料或作者规则的原文/));
  assert.equal(detail().queryByText(/"diagnosis"/),null);
  assert.equal(findings.queryByRole('button',{name:/依据原文第1条/}),null);

  check.basis=[{...record,role:'reference_original',document_name:'合成依据'}];
  page.rerender(<CheckItemsReport report={value([check])}/>);
  assert.ok(findings.getByRole('button',{name:'依据资料《合成依据》'}));
});
test('50×6 table keeps findings and incomplete rows in view and can expand the rest',()=>{
  const v=value(Array.from({length:50},(_,n)=>Array.from({length:6},(_,aspect)=>({
    ...item(n+1,n===0&&aspect===0?'not_checked':n===1&&aspect===0?'issue':'no_concern'),
    check_id:`aspect-${aspect}`,check_label:`检查方面${aspect+1}`,
  }))).flat());
  render(<CheckItemsReport report={v}/>);
  assert.equal(matrix().getAllByRole('row').length,3);
  fireEvent.click(screen.getByRole('button',{name:'展开其余 48 个对象'}));
  assert.equal(matrix().getAllByRole('button').length,300);
});
test('author words and soft evidence warnings do not change manual or issue category', () => {
  const v=value([{...item(1,'manual_required'),evidence_warnings:[{code:'literal_claim_unverified'}]},
    {...item(2,'issue'),basis:[]}]);
  v.display = {shown:['issue','manual_required','not_checked'], counts:['no_concern','not_applicable','out_of_scope'],
    labels:{manual_required:'待核'}};
  render(<CheckItemsReport report={v}/>);
  assert.ok(detail().getByText(/没有引用被检查记录本身的原文/));
  pick(/记录1.*待核/);
  assert.ok(detail().getByText('待核'));
  assert.ok(detail().getByText('有些说法没能在原文中找到对应文字，请结合原文核对。'));
});
test('the issue detail omits a recommendation that only repeats the conclusion', () => {
  render(<CheckItemsReport report={value([{...item(1,'issue'), recommendation:'有问题。'}])}/>);
  assert.ok(detail().getByText('有问题'));
  assert.equal(detail().queryByText('建议'), null);
});
test('the old default manual label uses the shared status in the matrix and the original panel', () => {
  const v = value([{...item(1, 'manual_required'), conclusion: '待人工', raw_answer: {label: 'manual_required'}}]);
  v.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases = {'待人工': 'manual_required'};
  const saved = structuredClone(v);
  render(<CheckItemsReport report={v}/>);
  pick(/记录1.*需人工/);
  assert.ok(detail().getByText('需人工核对'));
  assert.equal(detail().queryByText('待人工'), null);
  assert.deepEqual(v, saved);
});
test('reference gaps appear once at the report top and remain attached to the affected item', () => {
  const v=value([1,2].map(n=>({...item(n,'issue'),policy_applied:true,policy_notice:'通用标准',
    basis_status:{object_original:'verified',reference_original:'not_found'},
    evidence_warnings:[{code:'reference_original_basis_missing'}]})));
  render(<CheckItemsReport report={v}/>);
  assert.equal(screen.getAllByText('部分检查项的出处需要核对，请查看对应项。').length, 1);
  assert.equal(screen.queryByText('判断标准'), null);
  pick(/记录1.*有问题/);
  assert.ok(detail().getByText(/没有引用依据资料/));
});
test('D26 joins aspect names while leaving frozen records untouched', () => {
  const labels=['核对指标一。','核对 U.S.。','核对字段分隔符是否为;','核对指标、日期、'];
  const v=value(labels.map((check_label,i)=>({...item(i+1,'no_concern'),check_id:`check-${i}`,check_label,
    preparation_warnings:[{code:'narrative_proposals_discarded',notice:'整理提醒原文',discarded_count:0,discarded:[]}]})));
  const saved=structuredClone(v);
  render(<CheckItemsReport report={v}/>);
  notes();
  assert.ok(screen.getByText('涉及方面：核对指标一、核对 U.S.、核对字段分隔符是否为;、核对指标、日期。请结合原文核对。'));
  assert.deepEqual(v,saved);
});
test('F4 preparation warnings deduplicate identities and retain hidden normal warnings',()=>{
  const v=report('success');const warning={code:'narrative_proposals_discarded',notice:'保留整理提醒原文。',discarded_count:2,discarded:[{segment_id:'segment-a',proposal_index:1},{segment_id:'segment-a',proposal_index:2}]};
  v.items.forEach(i=>i.preparation_warnings=[warning]);render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('有整理提醒'));notes();
  assert.ok(screen.getByText('有 2 条要点的原文或归属无法核实，未列入结果，无法据此判断原文没有相关记载。'));assert.equal(screen.queryByText(/整理时有 2 条要点/),null);
  assert.ok(screen.getByText('保留整理提醒原文。'));
});
test('F4 authoritative unique rejected count is not summed from per-item counts',()=>{
  const v=report('success');v.preparation_coverage={narrative:{counts:{rejected:3}}};render(<CheckItemsReport report={v}/>);notes();assert.ok(screen.getByText('有 3 条要点的原文或归属无法核实，未列入结果，无法据此判断原文没有相关记载。'));
});

test('discarded preparation notices stay visible when authoritatively counted or saved as text only',()=>{
 const original='整理时有 2 条要点找不回原文或归属无效，已丢弃；不能据此认定原文没有相关记载。';
 for (const count of [undefined,0,3]) {
   const v=report('success');
   if (count !== undefined) v.preparation_coverage={narrative:{counts:{rejected:count}}};
   const warning={code:'narrative_proposals_discarded',notice:original+'相关关系有缺口，仅保留可核对的片段。'};
   v.items.forEach(i=>i.preparation_warnings=[warning]);
   const page=render(<CheckItemsReport report={v}/>);
   assert.ok(screen.getByText('有整理提醒'));
   notes();
   const shown=count || 2;
   assert.equal(screen.getAllByText(`有 ${shown} 条要点的原文或归属无法核实，未列入结果，无法据此判断原文没有相关记载。`).length,1);
   assert.equal(screen.queryByText(/整理时有 2 条要点/),null);
   assert.ok(screen.getByText('相关关系有缺口，仅保留可核对的片段。'));
   page.unmount();
 }
 const countOnly=report('success');
 countOnly.items[0].preparation_warnings=[{code:'narrative_proposals_discarded',discarded_count:2}];
 render(<CheckItemsReport report={countOnly}/>);
 notes();
 assert.ok(screen.getByText('有 2 条要点的原文或归属无法核实，未列入结果，无法据此判断原文没有相关记载。'));
});
test('R2 notes retain both background tables and actual delivery counts',()=>{
  const v=report('success');v.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:1,unread_count:0,all_retained_fallback:false,candidates:[{row_id:'b1',name:'合成记录甲',source:'合成来源',time:['2026-01-01'],reason:'按要求参考',referenced:true,unread:false},{row_id:'b2',name:'合成记录乙',source:'合成来源',time:[],reason:'与本次要求无关',referenced:false,unread:false}]}};
  render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('参考了 2 条其他记录'));notes();assert.ok(screen.getByText('本次参考了 2 条其他记录，另有 1 条没用上。'));
  assert.ok(within(screen.getByRole('region',{name:'本次没用上'})).getByText('合成记录乙'));assert.ok(within(screen.getByRole('region',{name:'本次参考'})).getByText('合成记录甲'));
});
test('R2 all-retained fallback and unread warning remain visible while notes are closed',()=>{
  const v=report('success');v.preparation_coverage={background_delivery:{referenced_count:2,not_used_count:0,unread_count:0,all_retained_fallback:true,candidates:[]}};
  const view=render(<CheckItemsReport report={v}/>);assert.ok(screen.getByText('这次没能完成挑选，其他记录已全部参考'));v.preparation_coverage.background_delivery!.unread_count=3;view.rerender(<CheckItemsReport report={structuredClone(v)}/>);
  const warning=screen.getByText('还有 3 条其他记录没看完，相关判断未完成');assert.equal(warning.closest('details'),null);assert.ok(warning.classList.contains('text-warning-fg'));
  assert.equal(screen.queryByText('这次没能完成挑选，其他记录已全部参考'),null);assert.equal(screen.queryByRole('heading',{name:'参考的记录'}),null);
});

test('object and array reasons on rejected answers leave the report and unfinished reason readable', () => {
  const v = value([
    {...item(1, 'issue'), reason: '已完成的问题仍可查看'},
    {...item(2, 'not_checked'), origin: 'model', reason: '', raw_answer: {reason: {problem: '不得显示的原值'}},
      format_errors: ['answer_structure_incomplete']},
    {...item(3, 'not_checked'), origin: 'model', reason: '', raw_answer: {reason: ['不得显示的原值']},
      format_errors: ['answer_structure_incomplete']},
  ]);
  const view = render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByRole('heading', {name:'发现 1 个问题'}));
  assert.ok(within(screen.getByRole('region', {name:'存在问题'})).getByText(/已完成的问题仍可查看/));
  for (const name of [/记录2.*未完成/, /记录3.*未完成/]) {
    pick(name);
    assert.ok(screen.getByText('2 项未完成 · 回答内容不完整，未采用'));
    assert.ok(detail().getByText(/请核对涉及的原文后重试/));
    assert.equal(detail().queryByText('原回答（未采用）'), null);
  }
  assert.doesNotMatch(view.container.textContent || '', /不得显示的原值|\[object Object\]/);
});

test('six known causes are counted once, an unknown cause stays independent, and safe original reasoning is available', () => {
  const fixture = value([
    ...Array.from({length: 6}, (_, n) => ({...item(n+1,'not_checked'), gap_reasons:['input_cap'],
      raw_answer: {reason: `第 ${n+1} 项的原理由`}})),
    {...item(7,'not_checked'), gap_reasons: ['new_unknown_code']},
    {...item(8,'not_checked'), adoption_status:'rejected',
      hard_failures:['cross_object_reference'], rejected_citations:[{code:'cross_object_reference'}],
      raw_answer:{reason:'其他对象的硬拦原文'}, proposed_conclusion:'硬拦结论'},
  ]);
  fixture.completion.stop_reason = 'input_cap';
  const page = render(<CheckItemsReport report={fixture}/>);
  assert.equal(screen.getAllByText(/资料太多，超出一次能处理的量/).length, 1);
  assert.ok(screen.getByText('6 项未完成 · 资料太多，超出一次能处理的量'));
  assert.ok(screen.getByText('尚未形成可用的检查结果'));
  pick(/记录6.*未完成/);
  const original = detail().getByText('原回答（未采用）').closest('details')!;
  fireEvent.click(original.querySelector('summary')!);
  assert.ok(within(original).getByText('第 6 项的原理由'));
  pick(/记录8.*未完成/);
  assert.ok(screen.getByText('回答引用了其他对象的原文，未采用'));
  assert.doesNotMatch(page.container.textContent || '', /硬拦原文|硬拦结论/);
});

test('an unfinished table says the shared capacity cause once and keeps each unfinished item marked', () => {
  const fixture = value([
    ...Array.from({length: 6}, (_, n) => ({...item(n+1,'not_checked'), gap_reasons:['budget_exhausted']})),
    {...item(7,'not_checked'), format_errors:['answer_structure_incomplete']},
    {...item(8,'manual_required'), reason:'【需人工】请对照合成材料。'},
  ]);
  fixture.table_review_contract = 'frozen_table_items_v1';
  fixture.completion.stop_reason = 'input_cap';
  const cause = '资料太多，部分内容没查完，请人工核对。';
  fixture.result_completion = {
    state:'incomplete', label:'未完成', coverage_known:true, expected:8, checked:1, manual_count:1,
    issue_count:0, pending:[], manual:[], stop_reasons:[], can_claim_clear:false,
    reader_attention:[{text:cause, sources:['runtime_limits','stop_reasons'], group:'coverage'}],
    runtime_limits:{message:'单次输入放不下本次所需内容', visibility_version:1, hits:[], frozen_ref:null},
  };
  const view = render(<CheckItemsReport report={fixture} headerStatus="没跑完"/>);
  assert.equal(view.getAllByText(cause).length, 1);
  assert.doesNotMatch(view.container.textContent || '', /单次输入放不下|本次检查已达到使用限额|本次还有内容需要核对/);
  assert.equal(view.queryByRole('region',{name:'未完成的检查'}),null);
  assert.equal(matrix().getAllByRole('button',{name:/未完成$/}).length,7);
  assert.ok(view.getByText('请对照合成材料。'));
  assert.doesNotMatch(view.container.textContent || '',/【需人工】/);
  assert.equal(fixture.items[7].reason,'【需人工】请对照合成材料。');
  pick(/记录7.*未完成/);
  assert.ok(detail().getByText('回答内容不完整，未采用'));
  pick(/记录1.*未完成/);
  assert.ok(detail().getByText('未完成'));
  view.rerender(<CheckItemsReport report={fixture} headerStatus="没跑完" capacityReasonInAuthor/>);
  assert.equal(view.queryByText(cause), null);
  assert.equal(matrix().getAllByRole('button',{name:/未完成$/}).length,7);
});

test('manual items retain concrete reasons and the marker when the only text is generic', () => {
  const fixture = value([
    {...item(1,'manual_required'), review_reasons:['该项分析仍需人工核查。']},
    {...item(2,'manual_required'), review_reasons:['该项分析仍需人工核查','缺少金额明细']},
  ]);
  delete fixture.evidence_policy;
  delete fixture.coverage_snapshot!.packet_v2;
  const view = render(<CheckItemsReport report={fixture}/>);
  const manual = within(view.getByRole('region',{name:'需人工核对'}));
  assert.equal(manual.getAllByRole('button',{name:'需人工核对'}).length, 2);
  assert.equal(manual.getAllByText('转人工原因').length, 1);
  assert.ok(manual.getByText(/缺少金额明细/));
  assert.doesNotMatch(view.container.textContent || '', /该项分析仍需人工核查/);
});

for (const [kind, heading, text] of [
  ['row', '报告说明', '本次报告的说明'],
  ['row', '理由', ''],
  ['sections', '核验记录', '本次报告的说明'],
] as const) test(`author ${kind} verification flags reach both headings and the local reason for ${heading}`, () => {
  const RunResultRenderer = require('./RunResultRenderer').RunResultRenderer as typeof import('./RunResultRenderer').RunResultRenderer;
  const reason = '部分内容未能找到对应的已核实原文，请人工核对。';
  const result = value([item(1, 'no_concern')]);
  const completion: NonNullable<CheckItemsReportValue['result_completion']> = {
    reader_attention:[], state:'complete', label:'全部已检查', coverage_known:true, expected:1, checked:1,
    manual_count:0, issue_count:0, pending:[], manual:[], stop_reasons:[], can_claim_clear:true,
  };
  result.result_completion = completion;
  const view = {
    schema:'result_view/v1', source:'author', kind, show:'problems_only', revision:0, stale_edits:[], editable:false,
    state:'manual_required', state_label:'需人工', organized:true, reasons:[reason], notes:[], refs:{},
    attention:[{text:reason, sources:['reasons'], group:'manual'}],
    fields:kind === 'row' ? [{key:'notes', label:heading, type:'cited_text', value:text, options:[],
      multi:false, sources:[], unverified:true}, {key:'optional', label:'空的已核对说明', type:'cited_text', value:'', options:[],
      multi:false, sources:[], unverified:false}] : [],
    sections:kind === 'sections' ? [{key:'notes', title:heading, text, cited:true, sources:[], unverified:true}] : [],
    conclusion:{label:'结果', options:[], value:null, display:'需人工'},
  } satisfies import('@/lib/api').AuthorResultView;
  render(<RunResultRenderer detail={{run_id:'author-b', status:'success', runner_scope:'general', events:[],
    result_completion:completion, result_view:view,
    analysis_result:{output_object:result}}} />);
  const author = within(screen.getByTestId('author-result'));
  const disclosure = screen.getByTestId('original-record') as HTMLDetailsElement;
  disclosure.open = true;
  const original = within(disclosure);
  assert.ok(author.getByRole('heading', {name:'已检查项中未见问题，部分内容未核实'}));
  assert.ok(original.getByRole('heading', {name:'已检查项中未见问题，报告中有内容未核实'}));
  const link = original.getByRole('link', {name:'查看报告中未核实的内容'});
  const target = document.getElementById(link.getAttribute('href')!.slice(1));
  assert.match(target?.textContent || '', /待核/);
  assert.equal(target?.closest('section')?.querySelector('h3')?.textContent, heading);
  assert.equal(author.queryByText('空的已核对说明'), null);
  assert.equal(screen.getAllByText(reason).length, 1);
});

test('standalone packet explains its own structured quotation warning', () => {
  const checked = item(1, 'no_concern');
  const result = value([{...checked, evidence_warnings:[{code:'literal_quote_unverified'}]}]);
  render(<CheckItemsReport report={result} />);
  assert.ok(screen.getByRole('heading', {name:'已检查项中未见问题'}));
  assert.ok(screen.getByText('部分检查项的出处需要核对，请查看对应项。'));
  pick(/记录1.*未见问题/);
  assert.ok(detail().getByText('这段引文没能在原文中逐字找到，请打开原文核对。'));
  assert.equal(screen.queryByRole('link', {name:'查看报告中未核实的内容'}), null);
});

test('a run without an author view shows coverage and reference gaps alongside other manual findings', () => {
  const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
  const coverage = '还有一类资料尚未确认是否需要检查。';
  const reference = '部分检查项的出处需要核对，请查看对应项。';
  const manual = '补充资料冲突，请人工核对。';
  const report = value([{...item(1, 'issue'), evidence_warnings:[{code:'literal_quote_unverified'}]},
    {...item(2, 'manual_required'), reason:manual}]);
  const result_completion: NonNullable<CheckItemsReportValue['result_completion']> = {
    state:'coverage_unknown', label:'覆盖范围待核对', scope_note:coverage, coverage_known:false, expected:null,
    checked:2, manual_count:1, issue_count:1, pending:[], manual:[{label:'记录2', reason:manual, next_step:'核对原文'}],
    stop_reasons:[], can_claim_clear:false,
  };
  const page = render(<RunResultRenderer detail={{run_id:'standalone', status:'success', runner_scope:'general', events:[],
    result_completion, analysis_result:{output_object:report}}} />);
  assert.equal(page.queryByTestId('author-result'),null);
  assert.equal(page.queryByTestId('original-record'),null);
  const summary = screen.getByRole('heading',{name:/发现 1 个问题/}).closest('section')!;
  const coverageLine = within(summary).getByText(coverage);
  const referenceLine = within(summary).getByText(reference);
  assert.equal(coverageLine.tagName,'P');
  assert.equal(referenceLine.tagName,'P');
  assert.notEqual(coverageLine,referenceLine);
  assert.equal(screen.getAllByText(reference).length,1);
  assert.ok(within(screen.getByRole('region',{name:'需人工核对'})).getByText(new RegExp(manual)));
  fireEvent.click(within(screen.getByRole('region',{name:'存在问题'})).getByRole('button',{name:'出处待核'}));
  assert.ok(detail().getByText('这段引文没能在原文中逐字找到，请打开原文核对。'));
});

test('table headline, author issue types and cells use the same published issue set', () => {
  const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
  const issue = item(1,'issue');
  const object = {...issue,object_name:'对象 1'};
  const fixture = value([
    {...object, check_label:'给药途径', basis:[{...issue.basis[0],row:3,fields:{药品名称:'合成药品'}}]},
    {...object, check_id:'indication',check_label:'适应证审查', conclusion_code:'manual_required',
      basis:[{...issue.basis[0],row:3}], review_reasons:['部分引用未通过本次交付原文核对']},
  ]);
  fixture.evidence_policy=undefined;
  fixture.coverage_snapshot=undefined;
  fixture.table_ref={file_id:'合成文件',sheet:'结果',row_indices:[3],source_type:'spreadsheet'};
  fixture.table_review_contract='frozen_table_items_v1';
  const view = {
    schema:'result_view/v1',source:'author',kind:'row',show:'problems_only',revision:0,stale_edits:[],editable:false,
    state:'done',state_label:'',conclusion:null,organized:true,reasons:[],notes:[],refs:{},sections:[],
    fields:[{key:'types',label:'问题类型',type:'choice',value:['适应证','给药途径'],options:['适应证','给药途径'],multi:true,sources:[],unverified:false}],
  } satisfies import('@/lib/api').AuthorResultView;
  const page=render(<RunResultRenderer detail={{run_id:'table-issue',status:'success',runner_scope:'general',
    events:[],result_view:view,analysis_result:{output_object:fixture}}}/>);
  const author=within(page.getByTestId('author-result'));
  assert.ok(author.getByRole('heading',{name:/发现 1 个问题/}));
  const types=within(author.getByRole('heading',{name:'问题类型'}).closest('section')!);
  assert.ok(types.getByText('给药途径'));
  assert.equal(types.queryByText('适应证'),null);
  const original=page.getByTestId('original-record') as HTMLDetailsElement;
  original.open=true;
  const table=within(original).getByRole('table',{name:'本次检查的对象'});
  assert.ok(within(table).getByRole('rowheader',{name:/合成药品.*原表第 3 行/}));
  assert.ok(within(table).getByRole('button',{name:/给药途径.*有问题/}));
  assert.ok(within(table).getByRole('button',{name:/适应证审查.*需人工/}));
  assert.ok(within(original).getByText('部分引用没能对照原文核实'));
  assert.doesNotMatch(original.textContent || '',/对象 1|本次交付原文/);
  fixture.items[0].basis[0].fields=undefined;
  page.rerender(<RunResultRenderer detail={{run_id:'table-issue',status:'success',runner_scope:'general',
    events:[],result_view:view,analysis_result:{output_object:{...fixture}}}}/>);
  assert.ok(within(table).getByRole('rowheader',{name:/第 3 行/}));
});

test('a prefixed repeated-tool stop is replaced only by its own coverage reminder or known completion', () => {
  const reason = '停止原因：工具和参数连续重复，已停止继续读取';
  const reminder = '部分内容没查完，请人工核对。';
  const report = value([item(1, 'no_concern')]);
  const completion: NonNullable<CheckItemsReportValue['result_completion']> = {
    state:'coverage_unknown', label:'', coverage_known:false, expected:null, checked:1, pending:[], manual:[],
    manual_count:0, issue_count:0, stop_reasons:[], can_claim_clear:false,
    runtime_limits:{message:reason, visibility_version:1, hits:[], frozen_ref:null},
  };
  const result = (patch: Partial<typeof completion>) =>
    <CheckItemsReport report={{...report, result_completion:{...completion,...patch}}} />;
  const page = render(result({reader_attention:[{text:'另有材料需要核对。', sources:['coverage_gap']}]}));
  assert.ok(screen.getByText(reason));
  page.rerender(result({reader_attention:[{text:reminder, sources:['runtime_limits']}]}));
  assert.equal(screen.queryByText(reason),null);
  assert.equal(screen.getAllByText(reminder).length,1);
  page.rerender(result({state:'complete', coverage_known:true}));
  assert.equal(screen.queryByText(reason),null);
  page.rerender(result({state:'complete', coverage_known:true, pending:[{label:'待查材料',reason:'未取到',next_step:'请核对原文'}]}));
  assert.ok(screen.getByText(reason));
});

test('author and original headings distinguish all clear from a reference or scope gap', () => {
  const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
  const view = {
    schema:'result_view/v1', source:'author', kind:'row', show:'problems_only', revision:0, stale_edits:[], editable:false,
    state:'done', state_label:'', organized:true, reasons:[], notes:[], refs:{}, fields:[], sections:[],
    conclusion:{label:'结论', options:[], value:'未发现问题', display:'未发现问题'},
  } satisfies import('@/lib/api').AuthorResultView;
  const scopeNote = '还有一类资料尚未确认是否需要检查。';
  for (const scenario of ['clear', 'reference', 'scope', 'both'] as const) {
    const checked = item(1, 'no_concern');
    const hasReferenceGap = scenario === 'reference' || scenario === 'both';
    if (hasReferenceGap) checked.evidence_warnings = [{code:'literal_quote_unverified'}];
    const report = value([checked]);
    const hasScopeGap = scenario === 'scope' || scenario === 'both';
    const completion: NonNullable<CheckItemsReportValue['result_completion']> = {
      state:hasScopeGap ? 'coverage_unknown' : 'complete', label:hasScopeGap ? '覆盖范围待核对' : '已完成',
      coverage_known:!hasScopeGap, expected:hasScopeGap ? null : 1, checked:1, manual_count:0, issue_count:0,
      pending:[], manual:[], stop_reasons:[], can_claim_clear:!hasScopeGap,
      scope_note:hasScopeGap ? scopeNote : null,
    };
    const manual = '补充资料冲突，请人工核对。';
    const evidence = '部分检查项的出处需要核对，请查看对应项。';
    const viewWithAttention = scenario === 'both' ? {...view,
      attention:[{text:manual, group:'manual' as const, sources:['notes']}]} : view;
    const page = render(<RunResultRenderer detail={{run_id:'author-scope', status:'success', runner_scope:'general', events:[],
      result_completion:completion, result_view:viewWithAttention, analysis_result:{output_object:report}}} />);
    const original = page.getByTestId('original-record') as HTMLDetailsElement;
    original.open = true;
    for (const [index, area] of [within(page.getByTestId('author-result')), within(original)].entries()) {
      const clear = scenario === 'clear';
      assert.ok(area.getByRole('heading', {name:clear ? '未见问题' : '已检查项中未见问题'}));
      assert.ok(!area.queryByRole('heading', {name:clear ? '已检查项中未见问题' : '未见问题'}));
      assert.equal(area.queryAllByText(evidence).length,
        hasReferenceGap && index === 0 ? 1 : 0);
      assert.equal(area.queryAllByText(scopeNote).length, hasScopeGap ? 1 : 0);
      if (scenario === 'both' && index === 0) {
        assert.equal(area.getByText(scopeNote).closest('details'), null);
        assert.equal(area.getByText(evidence).closest('details'), null);
        assert.ok(area.getByText(manual).closest('details'));
      }
    }
    page.unmount();
  }
});

test('table findings use frozen rows and criteria and open the verified physical cells on demand', async () => {
  const table = {file_id:'table', file_hash:'verified-frozen-hash', sheet:'结果', row_indices:[12,13], source_type:'spreadsheet'};
  const checked = item(1,'issue');
  const fixture = value([{...checked, check_label:'频次一致性', reason:'两次记录的频次不一致',
    recommendation:'核对原表', basis: [
      {...checked.basis[0], table_ref:table, row:12, column_name:'column_B', cell_ref:'c1', quote:'每日1次'},
      {...checked.basis[0], table_ref:table, row:13, column_name:'column_A', cell_ref:'c4', quote:'每日2次'},
    ],
  }]);
  fixture.coverage_snapshot = undefined;
  fixture.table_review_contract = 'frozen_table_items_v1';
  fixture.table_ref = table;
  const requests: string[] = [];
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    requests.push(String(url));
    return Response.json({source_table:{
      file_id:'table', file_hash:'verified-frozen-hash', sheet:'结果', header_rows:[1],
      columns:[{column:'A', field:'column_B', levels:[{text:'频次', anchor:'A1'}]},
        {column:'B', field:'column_A', levels:[{text:'频次', anchor:'B1'}]}],
      rows:[{row:12,reference_text:'column_B：每日1次；column_A：',cells:[
        {column:'A',coordinate:'A12',anchor:'A12',text:'每日1次',value:'每日1次',cell_ref:'c1'},
        {column:'B',coordinate:'B12',anchor:'B12',text:'',value:'',cell_ref:'c2'}]},
      {row:13,reference_text:'column_B：0；column_A：每日2次',cells:[
        {column:'A',coordinate:'A13',anchor:'A13',text:'0',value:'0',cell_ref:'c3'},
        {column:'B',coordinate:'B13',anchor:'B13',text:'每日2次',value:'每日2次',cell_ref:'c4'}]}],
    }});
  };
  try {
    render(<CheckItemsReport report={fixture} tableSource={{runId:'parent-run', itemIndex:4}}/>);
    const findings = within(screen.getByRole('region',{name:'存在问题'}));
    assert.ok(findings.getByRole('heading',{name:'第 12 至 13 行 · 频次一致性'}));
    assert.equal(screen.getAllByText('两次记录的频次不一致').length, 1);
    assert.equal(detail().queryByText('核对原表'), null);
    assert.deepEqual(requests, []);
    fireEvent.click(findings.getByRole('button',{name:'本条原文（2）'}));
    assert.deepEqual(requests, []);
    const selected = detail().getByText('每日2次').closest('section')!;
    fireEvent.click(within(selected).getByRole('button',{name:'查看原行'}));
    const original = await detail().findByRole('table',{name:'表格原行'});
    assert.deepEqual(requests.map(url => new URL(url).pathname + new URL(url).search),
      ['/api/v1/skill-runs/parent-run/table-review/items/4?include_source=true']);
    assert.deepEqual(Array.from(original.querySelectorAll('td.bg-yellow-200'), cell => cell.textContent), ['每日1次','每日2次']);
    assert.deepEqual(Array.from(original.querySelectorAll('td'), cell => cell.textContent), ['每日1次','','0','每日2次']);
  } finally {
    globalThis.fetch = previousFetch;
  }
});

test('a PDF original link gets a unit only when the current quote and position are verified', async () => {
  const row = item(1, 'issue');
  const basis: CheckItem['basis'][number] = {...row.basis[0], source_kind:'pdf', representation:'table_text', unit_id:'table-7',
    page_no:7, row_no:1, version_id:'record-a', parse_run_id:'frozen-parse', quote:'样本'};
  const cells = (header: boolean, ...values: string[]) => values.map(text => ({text, header, row_span:1, col_span:1}));
  const fetch = globalThis.fetch;
  const requests: URL[] = [];
  globalThis.fetch = async input => {
    requests.push(new URL(String(input)));
    return Response.json({version_id:'record-a', parse_run_id:'frozen-parse',
      page:{page_no:7, parse_run_id:'frozen-parse'}, units:[{
        unit_id:'table-7', page_no:7, raw_table_text:'项目 数值\n样本 0',
        table_rows:[cells(true, '项目', '数值'), cells(false, '样本', '0')],
      }]});
  };
  try {
    const pageLink = '/patient-records/encounter-a?version=record-a&page=7';
    const href = () => detail().getByRole('link', {name:'打开原文'}).getAttribute('href');
    const matched = render(<CheckItemsReport report={value([{...row, basis:[{...basis, start:6, end:8}]}])}/>);
    assert.equal(href(), pageLink);
    assert.equal(requests.length, 0);
    fireEvent.click(detail().getByRole('button', {name:'查看原行'}));
    assert.equal(href(), pageLink);
    const original = await detail().findByRole('table', {name:'第 2 行原文'});
    assert.equal(original.querySelector('mark')?.textContent, '样本');
    assert.equal(href(), pageLink + '&unit=table-7');

    const mismatched = <CheckItemsReport report={value([{...row, basis:[{...basis, start:9, end:10}]}])}/>;
    matched.rerender(mismatched);
    assert.equal(href(), pageLink);
    assert.ok(detail().getByText('这次没有能核对的表头或原句位置。'));
    matched.unmount();

    render(mismatched);
    fireEvent.click(detail().getByRole('button', {name:'查看原行'}));
    await detail().findByText('这次没有能核对的表头或原句位置。');
    const link = detail().getByRole('link', {name:'打开原文'});
    assert.equal(link.getAttribute('href'), pageLink);
    assert.equal(link.closest('section')?.querySelector('mark,.bg-yellow-200'), null);
    assert.equal(requests.length, 2);
    for (const url of requests) {
      assert.match(url.pathname, /\/patient-records\/versions\/record-a\/pages\/7\/content$/);
      assert.equal(url.searchParams.get('parse_run_id'), 'frozen-parse');
    }
  } finally {
    globalThis.fetch = fetch;
  }
});

test('supplemental PDF uses its own endpoint; the actual record link still opens the frozen record page', async () => {
  const row = item(1, 'issue');
  row.basis = [
    {...row.basis[0], unit_id:'record-unit', page_no:7, quote:'合成记录原文'},
    {...row.basis[0], source_ref:'supplement-ref', source_kind:'supplement', channel:'supplemental_patient_data',
      general_run_id:'supplement-run', unit_id:'supplement-unit', page_no:3, quote:'合成补充 PDF 摘录'},
    {...row.basis[0], source_ref:'old-supplement-ref', channel:'supplemental_patient_data',
      general_run_id:'supplement-run', unit_id:'old-supplement-unit', page_no:4, quote:'合成旧补充 PDF 摘录'},
  ];
  const read = globalThis.fetch, originalClick = dom.window.HTMLAnchorElement.prototype.click;
  const requests: string[] = [];
  const downloaded: string[] = [];
  dom.window.HTMLAnchorElement.prototype.click = function () {downloaded.push(this.download);};
  globalThis.fetch = async url => {
    const path = new URL(String(url), 'http://localhost').pathname;
    requests.push(path);
    const prefix = '/skill-runs/supplement-run/supplement-sources/supplement-ref';
    if (path.endsWith(prefix)) return Response.json({excerpt:'从补充接口读取的原文'});
    assert.ok(path.endsWith(prefix + '/download'), path);
    return new Response('synthetic pdf', {headers:{'Content-Disposition':'attachment; filename="synthetic.pdf"'}});
  };
  try {
    render(<CheckItemsReport report={value([row])}/>);
    pick(/记录1.*有问题/);
    const originals = detail().getAllByRole('link', {name:'打开原文'});
    assert.deepEqual(originals.map(link => link.getAttribute('href')), [
      '/patient-records/encounter-a?version=record-a&page=7',
    ]);
    const pdf = detail().getByText('合成补充 PDF 摘录').closest('section')!;
    fireEvent.click(within(pdf).getByRole('button', {name:'查看补充原文'}));
    assert.ok(await within(pdf).findByText('从补充接口读取的原文'));
    fireEvent.click(within(pdf).getByRole('button', {name:'下载原文件'}));
    await waitFor(() => assert.deepEqual(downloaded, ['synthetic.pdf']));
    assert.equal(requests.length, 2);
  } finally {
    globalThis.fetch = read;
    dom.window.HTMLAnchorElement.prototype.click = originalClick;
  }
});

test('legacy report preserves business codes and shows the reason saved for manual review beside the item', () => {
  const manual = {...item(1, 'manual_required'), reason:'检查编码 E1234 的业务条件',
    recommendation:'请复核项目 E4321', review_reasons:['资料未覆盖编码 E1234，需核对原始说明',
      '依据规则E9999需核对']};
  const v = value([manual]);
  delete v.evidence_policy;
  delete v.coverage_snapshot?.packet_v2;
  render(<CheckItemsReport report={v}/>);
  const finding = within(screen.getByRole('region', {name:'需人工核对'}));
  assert.ok(finding.getByText(/检查编码 E1234 的业务条件/));
  assert.ok(finding.getByText(/资料未覆盖编码 E1234，需核对原始说明/));
  assert.ok(finding.getByText('请复核项目 E4321'));
  assert.ok(finding.getByText(/技能规则（此条依据未核实）/));
  assert.equal(detail().queryByText('检查编码 E1234 的业务条件'), null);
  assert.equal(screen.queryByText(/其他材料/), null);
});

test('duplicate source names and rule roles share per-item numbering across prose, chips and excerpts', () => {
  const row = item(1, 'issue');
  row.reason = '对照 E0001、E0002、E0003 和 E0004';
  row.basis_status.local_rule_original = 'verified';
  row.basis = [
    {...row.basis[0], source_ref:'doc-1', wire_ref:'E0001', role:'reference_original', document_name:'合成对照表', quote:'同名资料首段'},
    {...row.basis[0], source_ref:'doc-2', wire_ref:'E0002', role:'reference_original', document_name:'合成对照表', quote:'同名资料次段'},
    {...row.basis[0], source_ref:'rule-1', wire_ref:'E0003', role:'local_rule_original', rule_origin:'skill_check', quote:'技能规则首段'},
    {...row.basis[0], source_ref:'rule-2', wire_ref:'E0004', role:'local_rule_original', rule_origin:'skill_check', quote:'技能规则次段'},
  ];
  render(<CheckItemsReport report={value([row])}/>);
  const findings = within(screen.getByRole('region', {name:'存在问题'}));
  assert.ok(findings.getByText(/对照 依据资料《合成对照表》（1）、依据资料《合成对照表》（2）、技能规则原文（1） 和 技能规则原文（2）/));
  for (const [label, quote] of [['依据资料《合成对照表》（1）', '同名资料首段'], ['依据资料《合成对照表》（2）', '同名资料次段'],
    ['技能规则原文（1）', '技能规则首段'], ['技能规则原文（2）', '技能规则次段']]) {
    fireEvent.click(findings.getByRole('button', {name:label}));
    const source = detail().getByRole('heading', {name:label}).closest('section')!;
    assert.equal(source.dataset.sourceSelected, 'true');
    assert.ok(within(source).getByText(quote));
  }
  assert.equal(screen.queryByText(/指南·说明书原文/), null);
});

test('one reference in prose points to all its excerpts; the second chip selects the quoted excerpt', () => {
  const row = item(1, 'issue');
  row.reason = 'E0002 记载「第二段摘录」';
  const source = {...row.basis[0], source_ref:'same-doc', wire_ref:'E0002', role:'reference_original' as const,
    document_name:'合成资料'};
  row.basis = [{...source, quote:'第一段摘录'}, {...source, quote:'第二段摘录'}];
  render(<CheckItemsReport report={value([row])}/>);
  const findings = within(screen.getByRole('region', {name:'存在问题'}));

  assert.ok(findings.getByText(/依据资料《合成资料》（1、2） 记载「第二段摘录」/));
  assert.ok(findings.getByRole('button', {name:'依据资料《合成资料》（1）'}));
  fireEvent.click(findings.getByRole('button', {name:'依据资料《合成资料》（2）'}));

  assert.equal(detail().queryByText('依据资料《合成资料》（1、2） 记载「第二段摘录」'), null);
  const first = detail().getByRole('heading', {name:'依据资料《合成资料》（1）'}).closest('section')!;
  const second = detail().getByRole('heading', {name:'依据资料《合成资料》（2）'}).closest('section')!;
  assert.equal(first.dataset.sourceSelected, undefined);
  assert.equal(second.dataset.sourceSelected, 'true');
  assert.ok(within(second).getByText('第二段摘录', {selector:'blockquote'}));
  assert.equal(within(second).queryByText('第一段摘录', {selector:'blockquote'}), null);
});
test('walkthrough F7: counted cells say their status and hidden all-clear objects are counted under the table', () => {
  const {PacketCheckItemsReport}=require('./PacketCheckItemsReport') as typeof import('./PacketCheckItemsReport');
  const counted = {...item(3,'not_applicable'), object_id:'object-1', object_name:'记录1', check_id:'check-b', check_label:'方面乙'};
  const quiet = [item(2,'not_applicable'), {...item(4,'no_concern'), object_id:'object-2', object_name:'记录2', check_id:'check-b', check_label:'方面乙'}];
  render(<PacketCheckItemsReport report={value([item(1,'issue'), counted, ...quiet])} readOnly countNormal inProgress={false}/>);
  assert.equal(matrix().getAllByRole('row').length, 2);  // header + the one object with a finding
  assert.ok(matrix().getByText('不适用'));
  assert.equal(matrix().queryByText('—'), null);
  assert.ok(screen.getByText('另有 1 个对象的检查结论已计入汇总。'));
  assert.match(screen.getByText(/检查范围/).parentElement?.textContent || '', /2 个对象/);
});
test('package standards show their entry and section, and an unavailable lookup gives the adapter wording and entry', () => {
  const found = item(1, 'issue');
  found.basis = [...found.basis, {...found.basis[0], role:'reference_original', source_ref:'pkg', wire_ref:'E0002', document_name:'',
    quote:'每组限价 10 元', reference_lookup:{adapter:'charge-catalog', title:'收费目录 · 静脉输液', section:'限价', level_text:'名称一致'}}];
  const blocked = {...item(2, 'not_checked'), gap_reasons:['reference_lookup_unavailable']};
  const report = {...value([found, blocked]), preparation_coverage:{reference_lookups:[{id:'l', adapter:'charge-catalog', check_ids:['check-a'],
    sections:['限价'], identities:[{object_ids:['object-2'], state:'unavailable' as const, sections_missing:['限价'],
      notice:'参考表里没有找到这一项；不能据此认定没有相关规定。', review_entry:{label:'去参考表核对', href:'/synthetic?q=x'}}]}]}};
  render(<CheckItemsReport report={report}/>);
  assert.ok(screen.getAllByRole('button', {name:'收费目录 · 静脉输液 · 限价'}).length);
  pick(/记录2/);
  assert.ok(detail().getByText(/参考表里没有找到这一项/));
  assert.equal(detail().getByRole('link', {name:'去参考表核对'}).getAttribute('href'), '/synthetic?q=x');
  assert.ok(detail().getByText('这一项只用数据包里查到的原文作标准，这次没有查到可用的条目，所以没有判断。'));
});

test('an unsupported record type tells the author to change the standard for that item', () => {
  const reason = '所选记录不能按名称查这个数据包';
  const recommendation = '请在“标准从哪来”中更改这个方面的标准来源。';
  const blocked = {...item(2, 'not_checked'), conclusion:'未判断', reason, recommendation,
    gap_reasons:['reference_lookup_unbound'], basis:[]};
  const report = {...value([blocked]), preparation_coverage:{reference_lookups:[{id:'l', adapter:'synthetic-package',
    check_ids:['check-a'], sections:['标准'], identities:[{object_ids:['object-2'],
      state:'unavailable' as const, sections_missing:['标准'], notice:reason}]}]}};
  render(<CheckItemsReport report={report}/>);
  pick(/记录2/);
  assert.ok(detail().getByText(`未判断：${reason}`));
  assert.ok(detail().getByText(recommendation));
  assert.equal(detail().getAllByText(/所选记录不能按名称查这个数据包/).length, 1);
});

test('a completed lookup without a standard shows manual review and its source link', () => {
  const manual: CheckItem = {...item(2, 'manual_required'), origin:'host_reference', execution_status:'host_completed',
    reason:'没有取得可作标准的参考原文，未判断', recommendation:'请核对记录里的名称及对应的参考资料。',
    gap_reasons:['reference_lookup_unavailable'], basis:[]};
  const report = {...value([item(1, 'issue'), manual]), preparation_coverage:{reference_lookups:[{
    id:'lookup', adapter:'synthetic', check_ids:['check-a'], sections:['标准'], identities:[{object_ids:['object-2'],
      state:'unavailable' as const, sections_missing:['标准'], notice:'参考表里没有找到这一项。',
      review_entry:{label:'去参考表核对', href:'/synthetic?q=x'}}],
  }]}};
  render(<CheckItemsReport report={report}/>);
  assert.ok(screen.getByText('存在问题'));
  assert.ok(screen.getByRole('heading',{name:'需人工核对'}));
  assert.match(screen.getByText(/检查范围/).parentElement?.textContent || '', /全部已检查/);
  pick(/记录2.*需人工/);
  assert.ok(detail().getByText('参考表里没有找到这一项。'));
  assert.equal(detail().getByRole('link', {name:'去参考表核对'}).getAttribute('href'), '/synthetic?q=x');
});

test('a partially delivered lookup shows each missing section and its review link on the matching item', () => {
  const report = {...value([item(1, 'issue'), item(2, 'issue')]), preparation_coverage:{reference_lookups:[{
    id:'l', adapter:'drug-label', check_ids:['check-a'], sections:['适应症', '用法用量', '禁忌'], identities:[{
      object_ids:['object-2'], state:'found' as const, sections_delivered:['适应症'],
      sections_missing:['用法用量', '禁忌'], sections_incomplete:['用法用量'],
      notice:'章节未完整送达：用法用量。未取得章节：禁忌。',
      review_entry:{label:'去说明书库核对', href:'/library?label_action=search&q=synthetic'},
    }],
  }]}};
  render(<CheckItemsReport report={report}/>);
  pick(/记录1/);
  assert.equal(detail().queryByText(/章节未完整送达/), null);
  pick(/记录2/);
  assert.ok(detail().getByText(/章节未完整送达：用法用量。未取得章节：禁忌。/));
  assert.equal(detail().getByRole('link', {name:'去说明书库核对'}).getAttribute('href'), '/library?label_action=search&q=synthetic');
});
