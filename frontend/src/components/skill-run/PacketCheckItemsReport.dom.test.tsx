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
const detail = () => within(screen.getByRole('complementary',{name:'理由与原文'}));
const pick = (name: RegExp) => fireEvent.click(matrix().getByRole('button',{name}));
const notes = () => fireEvent.click(screen.getByRole('button',{name:/更多说明/}));
function value(items: CheckItem[]): CheckItemsReportValue {
  const fixture = report('success');
  const incomplete = items.filter(i => i.adoption_status !== 'adopted').length;
  return {...fixture, items, completion: {...fixture.completion, expected_pairs:items.length,
    resolved_pairs:items.length - incomplete, uncompleted_pairs:incomplete, host_missing_pairs:0}};
}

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
  assert.ok(detail().getByText(/原因 2 见 依据原文第1条/));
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
  assert.doesNotMatch(matrix().getByRole('button',{name:/不涉及/}).className,/bg-/);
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
    if (fixture===gap) assert.ok(matrix().getByText('—'));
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
  assert.ok(detail().getByText('病程整理未完成'));
  assert.ok(detail().getByText('可能有问题 其他材料').closest('details'));
  const excerpt=within(detail().getByRole('heading',{name:'药品信息'}).closest('blockquote')!);
  assert.deepEqual(excerpt.getAllByRole('listitem').map(line=>line.textContent),
    ['药品名称: 合成样品','剂量: 40mg','限值： > 5','备注: **原样** &lt;']);
  assert.equal(v.items[4].basis[0].quote,quote);
  assert.equal(screen.queryByText(/查看原始摘录/),null);
});
test('unstructured originals retain comparison signs and literal Markdown characters', () => {
  const values=['> 5','# 注意\n- 没有键和值\n> 5'];
  for (const quote of values) {
    const entry=item(1,'issue');
    entry.basis=[{...entry.basis[0],source_ref:'table_synthetic',quote}];
    const view=render(<CheckItemsReport report={value([entry])}/>);
    const excerpt=view.getByRole('complementary',{name:'理由与原文'}).querySelector('blockquote');
    assert.equal(excerpt?.textContent,quote);
    assert.equal(excerpt?.querySelector('h1,h2,h3,h4,h5,h6,ul,blockquote'),null);
    view.unmount();
  }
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
  render(<CheckItemsReport report={v}/>);
  assert.ok(detail().getByText(/没有引用被检查记录本身的原文/));
  pick(/记录1.*需人工/);
  assert.ok(detail().getByText('待核'));
  assert.ok(detail().getByText('有些说法没能在原文中找到对应文字，请结合原文核对。'));
});
test('the judgment standard and guideline gap are stated once at the report top', () => {
  const v=value([1,2].map(n=>({...item(n,'issue'),policy_applied:true,policy_notice:'通用标准',
    basis_status:{object_original:'verified',reference_original:'not_found'},
    evidence_warnings:[{code:'reference_original_basis_missing'}]})));
  render(<CheckItemsReport report={v}/>);
  assert.ok(screen.getByText(/通用标准，未引用指南原文/));
  assert.equal(screen.getAllByText('判断标准').length,1);
  assert.equal(detail().queryByText(/没有引用依据资料/),null);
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
  assert.ok(screen.getByText('有 2 条要点未找到对应原文，请结合原文核对。'));assert.equal(screen.queryByText(/整理时有 2 条要点/),null);
  assert.ok(screen.getByText('保留整理提醒原文。'));
});
test('F4 authoritative unique rejected count is not summed from per-item counts',()=>{
  const v=report('success');v.preparation_coverage={narrative:{counts:{rejected:3}}};render(<CheckItemsReport report={v}/>);notes();assert.ok(screen.getByText('有 3 条要点未找到对应原文，请结合原文核对。'));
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
  assert.ok(detail().getByText('已完成的问题仍可查看'));
  for (const name of [/记录2.*未完成/, /记录3.*未完成/]) {
    pick(name);
    assert.ok(detail().getByText('回答内容不完整，未采用', {selector:'p.font-medium'}));
    assert.equal(detail().queryByText('原回答（未采用）'), null);
  }
  assert.doesNotMatch(view.container.textContent || '', /不得显示的原值|\[object Object\]/);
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
    const originals = detail().getAllByRole('link', {name:'打开原文'});
    assert.deepEqual(originals.map(link => link.getAttribute('href')), [
      '/patient-records/encounter-a?version=record-a&page=7&unit=record-unit',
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
    recommendation:'请复核项目 E4321', review_reasons:['资料未覆盖编码 E1234，需核对原始说明']};
  const v = value([manual]);
  delete v.evidence_policy;
  delete v.coverage_snapshot?.packet_v2;
  render(<CheckItemsReport report={v}/>);
  const finding = within(screen.getByRole('region', {name:'需人工确认'}));
  assert.ok(finding.getByText(/检查编码 E1234 的业务条件/));
  assert.ok(finding.getByText(/资料未覆盖编码 E1234，需核对原始说明/));
  assert.ok(finding.getByText('请复核项目 E4321'));
  assert.ok(detail().getByText('检查编码 E1234 的业务条件'));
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

  assert.ok(detail().getByText('依据资料《合成资料》（1、2） 记载「第二段摘录」'));
  const first = detail().getByRole('heading', {name:'依据资料《合成资料》（1）'}).closest('section')!;
  const second = detail().getByRole('heading', {name:'依据资料《合成资料》（2）'}).closest('section')!;
  assert.equal(first.dataset.sourceSelected, undefined);
  assert.equal(second.dataset.sourceSelected, 'true');
  assert.ok(within(second).getByText('第二段摘录', {selector:'blockquote'}));
  assert.equal(within(second).queryByText('第一段摘录', {selector:'blockquote'}), null);
});
