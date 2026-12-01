import assert from 'node:assert/strict';
import {test} from 'node:test';
import type {CheckItem, CheckItemsReportValue} from './CheckItemsReport';
import {item, report} from '../skill-studio/authoring-v3/bridge-fixtures.test-support';
import {buildPacketResultModel, objectDates, objectHandleLabels, replaceObjectHandles, evidenceWarningText, reportSummary, displayProse, evidenceRefLabels} from './packet-result-model';
import {packetLabel} from './packet-result-presentation';

function value(items: CheckItem[]): CheckItemsReportValue {
  return {...report('success'), items, completion: {...report('success').completion, expected_pairs: items.length, uncompleted_pairs: undefined}};
}
const handleA = 'rs_28f73e2fdcbe44a115c991a0ad96181f';
const handleB = 'rs_ba124abf1234567890abcdef12345678';
function handleReport(): CheckItemsReportValue {
  const v = value([{...item(1,'issue'),object_id:handleA,object_name:'合成记录甲'},
    {...item(2,'no_concern'),object_id:handleB,object_name:'合成记录乙'}]);
  v.coverage_snapshot!.objects = [handleA,handleB].map(object_id => ({object_id,name:'快照名称',members:[{sources:[{source_date:'2026-05-21'}]}]}));
  return v;
}
test('complete object handles use item names and frozen dates without changing the report', () => {
  const v=handleReport(),before=structuredClone(v),labels=objectHandleLabels(v);
  assert.equal(replaceObjectHandles(`同${handleA}，请核对。`,labels),'同合成记录甲（05-21），请核对。');
  assert.deepEqual(v,before);
});
test('reader presentation keeps names, labels and filtered advice outside the saved items', () => {
  const ledger = value([{...item(1, 'issue'), recommendation: '有问题'}]);
  const before = structuredClone(ledger);
  const report = {...ledger, packet_presentation: {
    labels: {issue: '需要处理', manual_required: '需人工核对', not_checked: '未完成',
      no_concern: '未见问题', not_applicable: '不适用', out_of_scope: '范围外'},
    object_names: {'object-1': '合成项目'}, recommendations: [''],
  }};
  const model = buildPacketResultModel(report);
  assert.equal(model.entries[0].object.name, '合成项目');
  assert.equal(model.entries[0].recommendation, '');
  assert.equal(packetLabel(report, 'issue'), '需要处理');
  assert.deepEqual(ledger, before);
});
test('unique truncated prefixes remove both kinds of ellipsis', () => {
  const labels=objectHandleLabels(handleReport());
  for(const suffix of ['...','…']) assert.equal(replaceObjectHandles(`同rs_28f73e${suffix}。`,labels),'同合成记录甲（05-21）。');
  assert.equal(replaceObjectHandles('rs_28f73e',labels),'合成记录甲（05-21）');
  assert.equal(replaceObjectHandles('rs_28f73…',labels),'rs_28f73…');
});
test('ambiguous prefixes retain their original text even when their labels match', () => {
  const labels=new Map([[handleA,'同名记录'],['rs_28f73eabcdefabcdefabcdefabcdefab','同名记录']]);
  for(const suffix of ['','...','…']) assert.equal(replaceObjectHandles(`同rs_28f73e${suffix}`,labels),`同rs_28f73e${suffix}`);
  assert.equal(replaceObjectHandles(handleA,labels),'同名记录');
});
test('unknown handles and prefixes retain their original text', () => {
  const text='rs_abcdef1234567890，rs_ffffff...，rs_eeeeee…';
  assert.equal(replaceObjectHandles(text,objectHandleLabels(handleReport())),text);
  assert.equal(replaceObjectHandles(text,new Map()),text);
});
test('objects without a date use only their name and fall back to the snapshot name', () => {
  const v=handleReport();v.items[0].object_name=' ';
  v.coverage_snapshot!.objects=[{object_id:handleA,name:'快照记录甲'},{object_id:'rs_abcdef123456',name:'仅在快照中的记录'}];
  assert.deepEqual([...objectHandleLabels(v)],[[handleA,'快照记录甲'],[handleB,'合成记录乙'],['rs_abcdef123456','仅在快照中的记录']]);
});
test('material handles such as E0029 and all other text stay unchanged', () => {
  const text='依据 E0029、第 2 页及 E0001，保留标点和换行。\n下一行';
  assert.equal(replaceObjectHandles(text,objectHandleLabels(handleReport())),text);
});
test('multiple complete and abbreviated handles are replaced independently', () => {
  assert.equal(replaceObjectHandles(`${handleA}、rs_ba124a...；rs_28f73e…，E0029；rs_ffffff…`,objectHandleLabels(handleReport())),
    '合成记录甲（05-21）、合成记录乙（05-21）；合成记录甲（05-21），E0029；rs_ffffff…');
});

type Basis = CheckItem['basis'][number];
function cited(index:number,kind:string,category:Parameters<typeof item>[1]='issue'):CheckItem{
  const src=(wire:string,role:Basis['role'],extra:Partial<Basis>={}):Basis=>({source_ref:`${kind}-${wire}`,excerpt:'片段',quote:'片段',wire_ref:wire,role,...extra});
  return {...item(index,category),object_name:`${kind}${index}`,basis:[src('E0010','object_original'),src('E0020','background'),src('E0030','local_rule_original',{rule_id:'rule_a'}),
    src('E0040','reference_original',{document_name:'合成指南'}),src('E0050','reference_original'),src('E0060','calculation')]};
}
function proseReport(items:CheckItem[],aliases:Record<string,string>={需处理:'issue',符合:'no_concern',待核:'manual_required'}):CheckItemsReportValue{
  const v=value(items);v.coverage_snapshot!.packet_v2!.answer_contract!.label_aliases=aliases as never;return v;
}
test('evidence numbers in prose become what the reader can find, per adopted citation role (three object kinds)', () => {
  for(const kind of ['合成用药','合成收费项','合成检验']){
    const it=cited(1,kind),v=proseReport([it]),before=structuredClone(v);
    assert.deepEqual([...evidenceRefLabels(it)],[['E0010','本条记录原文'],['E0020','依据原文第1条'],['E0030','作者规则'],['E0040','依据资料《合成指南》'],['E0050','依据原文第4条'],['E0060','依据原文第5条']]);
    const text='见E0010与E0020；根据规则E0030、E0040、E0050和E0060；另见E0999及E0087-E0138、E0001～E0003；E00100不是本页编号。';
    assert.equal(displayProse(text,it,v,objectHandleLabels(v)),
      '见本条记录原文与依据原文第1条；根据规则作者规则、依据资料《合成指南》、依据原文第4条和依据原文第5条；（出处待核对）及（出处待核对）、（出处待核对）；（出处待核对）不是本页编号。');
    assert.deepEqual(v,before);
  }
});
test('unfinished items number every citation because the detail lists them all', () => {
  const it=cited(1,'合成用药','not_checked');it.basis=cited(1,'合成用药').basis;
  assert.equal(evidenceRefLabels(it).get('E0020'),'依据原文第2条');assert.equal(evidenceRefLabels(it).get('E0010'),'本条记录原文');
});
test('label codes become the unique author word, otherwise the platform word, never inside other words', () => {
  const it=cited(1,'合成检验'),v=proseReport([it],{需处理:'issue',另一问题词:'issue',符合:'no_concern',待核:'manual_required'});
  v.display = {shown:['issue','manual_required','not_checked'], counts:['no_concern','not_applicable','out_of_scope'], labels:{manual_required:'待核', no_concern:'符合'}};
  assert.equal(displayProse('故选manual_required；非issue而是no_concern；not_applicable/out_of_scope/not_checked；my_issue_x不变。',it,v,new Map()),
    '故选待核；非有问题而是符合；不适用/范围外/未完成；my_issue_x不变。');
});
test('object handles keep their existing replacement and empty prose stays empty', () => {
  const v=handleReport(),it=v.items[0];
  assert.equal(displayProse(`同${handleA}，见E0029。`,it,v,objectHandleLabels(v)),'同合成记录甲（05-21），（出处待核对）。');
  assert.equal(displayProse('',it,v,new Map()),'');
});



test('rule handles named in prose but not cited read as the skill rule, never as a joined material name', () => {
  // Walkthrough 11-30 (F5): "依据规则E0172及E0173判定" showed "依据规则其他材料及其他材料判定".
  const v=handleReport(),it=v.items[0];
  assert.equal(displayProse('信息不足，依据规则E0172及E0173判定为需人工。',it,v,new Map()),'信息不足，依据技能规则（此条依据未核实）判定为需人工。');
  assert.equal(displayProse('根据规则E0175，一次性记录不计。',it,v,new Map()),'根据技能规则（此条依据未核实），一次性记录不计。');
  assert.equal(displayProse('见E0029。',it,v,new Map()),'（出处待核对）。');
});

test('group keys use display advice, split aspects and preserve original indices',()=>{
  const a={...item(1,'issue'),object_name:'同名',recommendation:'对照E0002。'};
  a.basis=[...a.basis,{...a.basis[0],role:'background',wire_ref:'E0002'}];
  const v=value([item(9,'no_concern'),a,{...a,object_id:'object-2',recommendation:'对照依据原文第1条。'},
    {...a,object_id:'object-3',check_id:'different-aspect'},{...a,object_id:'object-4',recommendation:'另一建议'}]);
  const m=buildPacketResultModel(v);
  assert.deepEqual(m.issues.map(group=>group.items.map(row=>row.itemIndex)),[[1,2],[3],[4]]);
});

test('reasons and recommendations use short references while the source labels retain clean titles',()=>{
  const a={...item(1,'issue'),reason:'根据背景资料E0002（合成摘要），请核对。',recommendation:'对照E0002、E0003、E0004。'};
  a.basis=[...a.basis,{...a.basis[0],role:'background',wire_ref:'E0002',document_name:undefined,quote:'# 7.合成标题\n另一行'},
    {...a.basis[0],role:'reference_original',wire_ref:'E0003',document_name:'合成 · 指引'},
    {...a.basis[0],role:'local_rule_original',wire_ref:'E0004'}];
  const m=buildPacketResultModel(value([a]));
  assert.equal(m.entries[0].reason,'根据背景资料第1条（合成摘要），请核对。');
  assert.equal(m.entries[0].recommendation,'对照依据原文第1条、依据资料《合成 · 指引》、本院规则原文。');
  assert.equal(m.entries[0].sourceLabels[1],'依据原文第1条 · 7.合成标题');
});
test('the table adapter gets the object’s own sorted unique original rows and retains one object',()=>{
  const a=item(1,'issue');
  const rows=[19,12,19].map(row=>({...a.basis[0],row}));
  const v=value([{...a,basis:[...rows,{...rows[0],role:'reference_original',row:3}]}]);
  v.table_review_contract='frozen_table_items_v1';
  v.table_ref={file_id:'t',sheet:'表',row_indices:[3,12,19,99],source_type:'spreadsheet'};
  delete v.evidence_policy;delete v.coverage_snapshot!.packet_v2;
  const m=buildPacketResultModel(v);
  assert.equal(m.issues[0].items[0].itemIndex,0);
  assert.deepEqual(m.objects.map(row=>row.label),['原表第 12、19 行']);
  v.items[0].basis=[];
  assert.deepEqual(buildPacketResultModel(v).objects.map(row=>row.label),['记录 1']);
});

test('frozen table labels work for medicines, charges and tests without changing the issue set',()=>{
  for (const [field,name] of [['药品名称','合成药名'],['收费项目','合成收费'],['检验项目','合成指标']]) {
    const saved = item(1,'issue');
    const reason = item(2,'manual_required');
    const fixture = value([
      {...saved,object_name:'对象 1',basis:[{...saved.basis[0],row:3,fields:{[field]:name}}]},
      {...reason,object_id:saved.object_id,object_name:'对象 1',check_id:'other',check_label:'需继续核对的方面'},
    ]);
    fixture.table_review_contract='frozen_table_items_v1';
    fixture.table_ref={file_id:'t',sheet:'合成表',row_indices:[3],source_type:'spreadsheet'};
    const model=buildPacketResultModel(fixture);
    assert.equal(model.objects[0].name,name);
    assert.deepEqual(reportSummary(fixture,model).tableIssueTypes,[saved.check_label]);
  }
});
test('exam times and frozen target exclusions do not come from citation dates',()=>{
  const v=value([{...item(1,'no_concern'),object_name:'血钾'},{...item(2,'issue'),object_name:'血钾'}]);
  v.coverage_snapshot!.object_ids=['object-1','object-2','object-3'];
  v.coverage_snapshot!.objects=[{object_id:'object-1',members:[{raw_fields:{sampling_time:'2026-06-02T08:10:00'}}]},
    {object_id:'object-2',members:[{raw_fields:{sampling_time:'2026-06-02 14:20'}}]}];
  v.preparation_coverage={target_selection:{decisions:[{object_id:'object-3',state:'excluded'}]}};
  assert.deepEqual(buildPacketResultModel(v).objects.map(row=>row.label),['06-02 08:10','06-02 14:20']);
  assert.deepEqual([...objectDates(v)],[]);
});
test('an evidence warning links the reader back to the original without naming a domain',()=>{
  assert.match(evidenceWarningText('object_original_basis_missing') || '',/打开原文核对/);
  assert.equal(evidenceWarningText('basis_extra_fields_ignored'),null);
});
test('missing grid pairs override a saved complete headline',()=>{
  const v=value([item(1,'no_concern')]);
  v.coverage_snapshot!.check_ids=['check-a','second'];
  const m=buildPacketResultModel(v);
  assert.equal(m.unfinishedCount,1);
  assert.equal(reportSummary(v,m).heading,'检查未完成');
});

test('a later frozen member with a full period outranks an earlier date-only member', () => {
  const v = value([item(1, 'issue')]);
  v.coverage_snapshot!.objects = [{object_id:'object-1', members:[
    {raw_fields:{visit_date:'2026-11-01', data_source:'TEMPORARY_ORDER'}},
    {raw_fields:{order_start_date:'2026-11-03', order_end_date:'2026-11-05', data_source:'LONGTERM_ORDER'}},
  ]}];
  assert.equal(buildPacketResultModel(v).objects[0].label, '长期 11-03 → 11-05');
});

test('aggregated references keep the original ordinals even with another number between excerpts', () => {
  const row = item(1, 'issue');
  row.reason = '见 E0002 和 E0003';
  const source = {...row.basis[0], source_ref:'same-doc', role:'reference_original' as const, document_name:'合成资料（2）'};
  row.basis = [
    {...source, wire_ref:'E0002', quote:'首段'},
    {...source, wire_ref:'E0003', quote:'另一编号'},
    {...source, wire_ref:'E0002', quote:'尾段'},
  ];
  const [entry] = buildPacketResultModel(value([row])).entries;
  assert.equal(entry.reason, '见 依据资料《合成资料（2）》（1、3） 和 依据资料《合成资料（2）》（2）');
  assert.deepEqual(entry.sourceLabels, [
    '依据资料《合成资料（2）》（1）', '依据资料《合成资料（2）》（2）', '依据资料《合成资料（2）》（3）',
  ]);
});
