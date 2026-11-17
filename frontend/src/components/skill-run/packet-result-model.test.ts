import assert from 'node:assert/strict';
import {test} from 'node:test';
import type {CheckItem, CheckItemsReportValue} from './CheckItemsReport';
import {item, report} from '../skill-studio/authoring-v3/bridge-fixtures.test-support';
import {buildPacketResultModel, objectDates, objectHandleLabels, replaceObjectHandles, evidenceWarningText, filterRows, displayProse, evidenceRefLabels} from './packet-result-model';
import {packetLabels} from './packet-result-presentation';

function value(items: CheckItem[]): CheckItemsReportValue {
  return {...report('success'), items, completion: {...report('success').completion, expected_pairs: items.length, uncompleted_pairs: undefined}};
}
test('merges same-name same-check same-category items into one row', () => {
  const items = [1,2,3,4].map(i => ({...item(i,'issue'), object_name:'同名记录'}));
  const m = buildPacketResultModel(value(items));
  assert.equal(m.groups.length,1); assert.equal(m.groups[0].objectCount,4);
  assert.equal(m.groups[0].rows.length,1); assert.deepEqual(m.groups[0].rows[0].records.map(r=>r.item),items);
  assert.equal(m.groups[0].rows[0].key,'同名记录|check-a|issue');
});
test('splits same check with different categories into separate rows', () => {
  const m = buildPacketResultModel(value([item(1,'issue'),item(2,'manual_required')].map(i=>({...i,object_name:'同名记录'}))));
  assert.deepEqual(m.groups[0].rows.map(r=>r.category),['issue','manual_required']);
});
test('orders groups issue-first and rows by category then check order', () => {
  const v=value([item(1,'not_checked'),item(2,'manual_required'),item(3,'issue'),
    {...item(4,'issue'),object_name:'记录3',check_id:'check-b'}, {...item(5,'manual_required'),object_name:'记录3',check_id:'check-b'},item(6,'issue')]);
  v.coverage_snapshot!.check_ids=['check-b','check-a'];
  const m=buildPacketResultModel(v);
  assert.deepEqual(m.groups.map(g=>g.name),['记录3','记录6','记录2','记录1']);
  assert.deepEqual(m.groups[0].rows.map(r=>[r.category,r.checkId]),[['issue','check-b'],['issue','check-a'],['manual_required','check-b']]);
});
test('restCount counts only no_concern and not_applicable', () => {
  const m=buildPacketResultModel(value(['issue','manual_required','not_checked','no_concern','not_applicable'].map((c,i)=>({...item(i,c as Parameters<typeof item>[1]),object_name:'同名记录'}))));
  assert.equal(m.groups[0].restCount,2); assert.equal(m.groups[0].rows.length,3);
});
test('dates come from coverage_snapshot.objects and ignore basis source_date', () => {
  const v=value([item(1,'issue'),item(2,'issue')]); v.items[0].basis[0].source_date='2000-01-01';
  v.coverage_snapshot!.objects=[{object_id:'object-1',members:[{sources:[{source_date:'2026-05-22T12:00:00'},{source_date:null}]},{sources:[{source_date:'2026-05-21'},{source_date:'invalid'}]}]}];
  assert.deepEqual([...objectDates(v)],[['object-1','2026-05-21']]);
  assert.equal(buildPacketResultModel(v).groups[1].rows[0].records[0].date,null);
});
test('tab labels add a sequence number for repeated dates', () => {
  const v=value([1,2,3].map(i=>({...item(i,'issue'),object_name:'同名记录'})));
  v.coverage_snapshot!.objects=[1,2].map(i=>({object_id:`object-${i}`,members:[{sources:[{source_date:'2026-05-21'}]}]}));
  assert.deepEqual(buildPacketResultModel(v).groups[0].rows[0].records.map(r=>r.tabLabel),['05-21','05-21（2）','记录 3']);
});
test('dateRange is single, range, or null', () => {
  const v=value([1,2,3].map(i=>({...item(i,'issue'),object_name:'同名记录'})));
  assert.equal(buildPacketResultModel(v).groups[0].dateRange,null);
  v.coverage_snapshot!.objects=[{object_id:'object-1',members:[{sources:[{source_date:'2026-05-21'}]}]}];
  assert.equal(buildPacketResultModel(v).groups[0].dateRange,'05-21');
  v.coverage_snapshot!.objects.push({object_id:'object-2',members:[{sources:[{source_date:'2026-06-01'}]}]});
  assert.equal(buildPacketResultModel(v).groups[0].dateRange,'05-21 至 06-01');
});
test('groups unnamed objects under one fallback name', () => {
  const m=buildPacketResultModel(value([{...item(1,'issue'),object_name:''},{...item(2,'issue'),object_name:'  '}]));
  assert.equal(m.groups.length,1); assert.equal(m.groups[0].name,'未命名记录'); assert.equal(m.groups[0].objectCount,2);
});
test('counts sum to total and not_checked uses uncompleted_pairs', () => {
  const v=value([item(1,'issue'),item(2,'not_checked')]); v.completion.uncompleted_pairs=3;
  const m=buildPacketResultModel(v); assert.equal(m.counts.not_checked,3); assert.equal(m.total,4);
  assert.equal(Object.values(m.counts).reduce((a,b)=>a+b,0),m.total); assert.equal(m.pending,1);
  v.completion.uncompleted_pairs=undefined; assert.equal(buildPacketResultModel(v).total,2);
  const normal=buildPacketResultModel(value([item(1,'no_concern'),item(2,'not_applicable')]));
  assert.equal(normal.pending,0); assert.deepEqual(filterRows(normal,null),[]);
});
test('coverage dimensions use frozen ids and fall back to unique item ids', () => {
  const v=value([item(1,'issue'),item(2,'issue')]); let m=buildPacketResultModel(v);
  assert.equal(m.objectCount,2); assert.equal(m.checkCount,1);
  v.coverage_snapshot!.object_ids=['a','b','c']; v.coverage_snapshot!.check_ids=['a','b']; m=buildPacketResultModel(v);
  assert.equal(m.objectCount,3); assert.equal(m.checkCount,2);
});
test('a missing object quote does not drop the record or invent evidence', () => {
  const i={...item(1,'issue'),basis:[]}; assert.equal(buildPacketResultModel(value([i])).groups[0].rows[0].records[0].item,i);
});
test('evidenceWarningText hides parse-tolerance codes and falls back for unknown codes', () => {
  assert.equal(evidenceWarningText('basis_extra_fields_ignored'),null);
  assert.equal(evidenceWarningText('packet_duplicate_json_key_ignored'),null);
  assert.equal(evidenceWarningText('unknown'),'有些内容需要结合原文核对。');
  for(const code of ['literal_quote_unverified','quote_missing']) assert.equal(evidenceWarningText(code),'这段引文没能在原文中逐字找到，请打开原文核对。');
  assert.equal(evidenceWarningText('object_original_basis_missing'),'这条结论没有引用被检查记录本身的原文，请打开病历核对。');
});
test('filterRows keeps only the chosen category and drops empty groups', () => {
  const m=buildPacketResultModel(value([item(1,'issue'),item(2,'manual_required')]));
  assert.deepEqual(filterRows(m,'issue').map(g=>g.name),['记录1']); assert.deepEqual(filterRows(m,'not_checked'),[]);
  assert.equal(filterRows(m,null).length,2); assert.equal(m.groups.length,2);
});
test('packetLabels uses the new platform words', () => {
  assert.equal(packetLabels.not_applicable,'不涉及'); assert.equal(packetLabels.no_concern,'未见问题'); assert.equal(packetLabels.manual_required,'需人工核对');
});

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
test('same-name same-date labels share sequence numbers with record tabs', () => {
  const v=handleReport();v.items[1]={...v.items[0],object_id:handleB};
  // A second check of the same object must not consume another sequence number.
  v.items.splice(1,0,{...v.items[0],check_id:'another-check'});
  const labels=objectHandleLabels(v),rows=buildPacketResultModel(v).groups[0].rows;
  assert.equal(labels.get(handleA),'合成记录甲（05-21）');
  assert.equal(labels.get(handleB),'合成记录甲（05-21（2））');
  for(const row of rows) for(const record of row.records) assert.equal(labels.get(record.item.object_id),`合成记录甲（${record.tabLabel}）`);
  v.items[2].conclusion_code='manual_required';v.items[2].normalized_label='manual_required';
  for(const row of buildPacketResultModel(v).groups[0].rows) for(const record of row.records) assert.equal(labels.get(record.item.object_id),`合成记录甲（${record.tabLabel}）`);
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
      '见本条记录原文与依据原文第1条；根据规则作者规则、依据资料《合成指南》、依据原文第4条和依据原文第5条；另见其他材料及多条材料、多条材料；其他材料不是本页编号。');
    assert.deepEqual(v,before);
  }
});
test('unfinished items number every citation because the detail lists them all', () => {
  const it=cited(1,'合成用药','not_checked');it.basis=cited(1,'合成用药').basis;
  assert.equal(evidenceRefLabels(it).get('E0020'),'依据原文第2条');assert.equal(evidenceRefLabels(it).get('E0010'),'本条记录原文');
});
test('label codes become the unique author word, otherwise the platform word, never inside other words', () => {
  const it=cited(1,'合成检验'),v=proseReport([it],{需处理:'issue',另一问题词:'issue',符合:'no_concern',待核:'manual_required'});
  assert.equal(displayProse('故选manual_required；非issue而是no_concern；not_applicable/out_of_scope/not_checked；my_issue_x不变。',it,v,new Map()),
    '故选待核；非有问题而是符合；不涉及/不涉及/未完成；my_issue_x不变。');
});
test('object handles keep their existing replacement and empty prose stays empty', () => {
  const v=handleReport(),it=v.items[0];
  assert.equal(displayProse(`同${handleA}，见E0029。`,it,v,objectHandleLabels(v)),'同合成记录甲（05-21），见其他材料。');
  assert.equal(displayProse('',it,v,new Map()),'');
});


test('target active counts use frozen included plus unknown and preserve zero active objects',()=>{
  const v=value([item(1,'issue'),item(3,'not_checked')]);v.coverage_snapshot!.object_ids=['o1','o2','o3','o4','o5'];
  v.preparation_coverage={target_selection:{counts:{candidate:5,included:1,excluded:3,unknown:1}}};
  assert.equal(buildPacketResultModel(v).objectCount,2);
  v.items=[];v.preparation_coverage.target_selection!.counts={candidate:5,included:0,excluded:5,unknown:0};
  assert.equal(buildPacketResultModel(v).objectCount,0);
});
test('target active counts reject malformed or nonconserving ledgers without using all candidate ids',()=>{
  const v=value([item(1,'issue'),{...item(1,'manual_required'),check_id:'check-b'}]);v.coverage_snapshot!.object_ids=['o1','o2','o3'];
  const base={candidate:3,included:1,excluded:1,unknown:1};
  for(const counts of [undefined,{...base,candidate:'3'},{...base,included:-1},{...base,unknown:0.5},{...base,excluded:Infinity},{...base,candidate:NaN},{...base,candidate:4}]){
    v.preparation_coverage={target_selection:{counts}} as CheckItemsReportValue['preparation_coverage'];assert.equal(buildPacketResultModel(v).objectCount,1);
  }
  v.preparation_coverage=undefined;assert.equal(buildPacketResultModel(v).objectCount,3);
  delete v.coverage_snapshot!.object_ids;assert.equal(buildPacketResultModel(v).objectCount,1);
});
