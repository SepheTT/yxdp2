import copy, unittest
from unittest.mock import Mock
from tests.support.his_facts import snapshot,detail
from app.services import patient_record_his_mapping as h, patient_record_facts as f
from app.services.patient_record_his_structured import temporary_duplicates


def row(source,typ,body,raw=None,id='clinical'):
    return dict(id=id,mcid='info',data_source=source,data_type=typ,data_content=body,data_json=raw or {},visit_date='2026-01-01')


def extract(*rows):
    frozen=snapshot(*rows,mode='full');frozen['mapping_version']=h.MAPPING_VERSION
    works=f.build_work(frozen);call=Mock(side_effect=AssertionError('no model'))
    results=[f.advance(w,{},'v',{},call) for w in works];call.assert_not_called()
    for work,result in zip(works,results):f.revalidate_result(work,result)
    return [fact for result in results for fact in result['facts']],works,results


class StructuredFactsTests(unittest.TestCase):
    def test_cover_diagnoses_allergy_wrapped_surgery_and_literal_sources(self):
        body='主要诊断：合成诊断 D12.3\n其他诊断：合成其他 有\n\n合成伴病 有\n药物过敏：有 过敏药物：合成药 死亡患者尸检：-\n手术及操作名称\n2026-01-02 合成半切除 3级 择期 医师 助手 II/甲 静吸复合 麻醉师\n# 成形术 手术\n'
        facts,_,_=extract(row('CASE_COVER','BASIC_INFO',body))
        diagnoses=[x for x in facts if x['dimension']=='diagnosis']
        self.assertEqual(len(diagnoses),3);self.assertEqual(diagnoses[0]['fields']['code'],'D12.3')
        allergy=next(x for x in facts if x['fields']['name']=='药物过敏');self.assertEqual(allergy['his_metadata']['allergen'],'合成药')
        procedure=next(x for x in facts if x['dimension']=='procedure')
        self.assertEqual(procedure['fields']['name'],'合成半切除成形术');self.assertEqual(procedure['his_metadata']['incision_class'],'II')
        for fact in facts:
            for source in fact['sources']:
                for bindings in source['field_sources'].values():
                    for b in bindings:self.assertEqual(body[b['detail_start']:b['detail_end']],b['excerpt'])

    def test_missing_not_normal_and_no_sampling_time_guess(self):
        body='## 检验项目: 合成检验\n- 检验结果: 3.4 mg/L [high]\n- 参考范围: ≤3\n- 检验时间: 2026-01-01 08:00:00\n- 报告时间: 2026-01-01 09:00:00'
        raw=dict(item_name='合成检验',item_value='3.4',item_unit='mg/L',reference_range='≤3',abnormal_flag='high',test_time='2026-01-01 08:00:00',report_time='2026-01-01 09:00:00')
        facts,_,_=extract(row('LABORATORY_REPORT','LAB_ITEM',body,raw),row('CASE_COVER','BASIC_INFO','药物过敏：-\n',id='cover'))
        lab=next(x for x in facts if x['dimension']=='lab_result')
        self.assertEqual(lab['fields']['abnormal_flag'],'high');self.assertNotIn('sampling_time',lab['fields'])
        self.assertEqual(lab['missing_fields']['sampling_time'],'missing');self.assertEqual(lab['his_metadata']['test_time'],raw['test_time'])
        allergy=next(x for x in facts if x['fields']['name']=='药物过敏');self.assertEqual(allergy['fields']['value'],'缺')
        self.assertIn('value',allergy['missing_fields'])

    def test_numeric_summary_and_original_narrative_without_inferred_unit(self):
        facts,_,_=extract(row('SUMMARY','CASE_INFO','{"weight": 29, "height": null, "age": 8}',dict(weight=29,height=None,age=8)),row('COURSE_RECORD','COURSE_INFO','合成术后记录\n体重：29kg\n',id='course'))
        summary_weight=next(x for x in facts if x['dimension']=='vital_sign' and x['fields']['value']=='29' and 'unit' not in x['fields'])
        self.assertIn('unit',summary_weight['missing_fields'])
        self.assertTrue(any(x['fields'].get('unit')=='kg' for x in facts))
        self.assertTrue(any(x['his_metadata'].get('narrative_only') for x in facts))
        height=next(x for x in facts if x['fields']['name']=='身高');self.assertEqual(height['fields']['value'],'缺')

    def test_orders_clock_unit_and_only_temporary_exact_export_duplicates(self):
        rows=[detail('a',source='TEMPORARY_ORDER'),detail('b',source='TEMPORARY_ORDER'),detail('c'),detail('d'),detail('v',typ='V_MEDICATION')]
        facts,works,_=extract(*rows)
        duplicates=temporary_duplicates([w['detail'] for w in works]);self.assertEqual(duplicates,{'b':'a'})
        order=facts[0];self.assertEqual(order['fields']['unit'],'mg');self.assertEqual(order['fields']['start_time'],'2026-01-02');self.assertIn('start_time_clock',order['missing_fields'])
        altered=copy.deepcopy(works[1]['detail']);altered['data_json']['order_id']='distinct'
        self.assertEqual(temporary_duplicates([works[0]['detail'],altered]),{})

    def test_source_conflicts_do_not_promote_json_fields(self):
        body='## 检验项目: 合成检验\n- 检验结果: 9 mg/L'
        facts,_,results=extract(row('LABORATORY_REPORT','LAB_ITEM',body,dict(item_name='合成检验',item_value='3.4',item_unit='mg/L')))
        self.assertEqual(len(facts),1);self.assertEqual(facts[0]['fields']['result'],'缺')
        self.assertEqual(facts[0]['missing_fields']['result'],'source_unbound')
        self.assertEqual(facts[0]['his_metadata']['unbound_fields']['result'],'3.4')
        self.assertEqual(facts[0]['quality'],'needs_review')

    def test_json_only_order_value_is_preserved_and_not_called_missing(self):
        d=detail(source='TEMPORARY_ORDER')
        d['data_content']=d['data_content'].replace('- 给药频次: 每日一次','')
        facts,_,_=extract(d)
        self.assertNotIn('frequency',facts[0]['fields'])
        self.assertEqual(facts[0]['missing_fields']['frequency'],'source_unbound')
        self.assertEqual(facts[0]['his_metadata']['unbound_fields']['frequency'],'每日一次')

    def test_lab_primary_title_is_bound_when_raw_alias_repeats_the_name(self):
        facts,_,_=extract(row('LABORATORY_REPORT','LAB_ITEM','## 检验项目: 合成检验 (★合成检验)\n- 检验结果: 3 mg/L',dict(item_name='合成检验',item_name_raw='★合成检验',item_value='3',item_unit='mg/L')))
        self.assertEqual(len(facts),1)
        self.assertEqual(facts[0]['fields']['name'],'合成检验')
        binding=facts[0]['sources'][0]['field_sources']['name'][0]
        self.assertEqual(binding['detail_start'],len('## 检验项目: '))

    def test_lab_missing_result_survives_as_explicit_missing_item(self):
        facts,_,_=extract(row('LABORATORY_REPORT','LAB_ITEM','## 检验项目: 合成检验\n- 检验结果: -',dict(item_name='合成检验',item_value=None)))
        self.assertEqual(len(facts),1);self.assertEqual(facts[0]['fields']['result'],'缺')
        self.assertEqual(facts[0]['missing_fields']['result'],'missing')
        self.assertNotIn('result',facts[0]['sources'][0]['field_spans'])

    def test_lab_primary_result_and_unit_survive_repeated_original_annotation(self):
        body='## 检验项目: 合成检验\n- 检验结果: 3 mg/L (原始: 3 mg/L)\n- 参考范围: 男：0--4 女：0--3'
        facts,_,_=extract(row('LABORATORY_REPORT','LAB_ITEM',body,dict(item_name='合成检验',item_value='3',item_unit='mg/L',reference_range='男：0--4 女：0--3')))
        self.assertEqual(facts[0]['fields']['result'],'3');self.assertEqual(facts[0]['fields']['unit'],'mg/L')
        self.assertEqual(facts[0]['fields']['reference_range'],'男：0--4 女：0--3')

    def test_legacy_snapshot_keeps_model_deferred_contract(self):
        frozen=snapshot(row('COURSE_RECORD','COURSE_INFO','合成叙述'))
        work=f.build_work(frozen)[0];self.assertEqual(work['kind'],'his_deferred')
        result=f.advance(work,{},'v',{},Mock(side_effect=AssertionError()))
        self.assertEqual(result['outcomes'][0]['reason_code'],'NARRATIVE_DEFERRED')
