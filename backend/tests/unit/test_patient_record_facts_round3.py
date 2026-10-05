"""Hospital-independent fictional sources and unchanged failure semantics."""
from tests.support import test_env  # noqa: F401
import copy
import unittest

from app.services import patient_record_facts as f
from app.services.patient_record_fact_literal_recovery import literal_items, recover
from tests.unit.test_patient_record_facts_round2 import atom, response, result


class Round3Tests(unittest.TestCase):
    def publish(self,r,atoms):
        for fact in r['facts']:
            f.revalidate_stored_fact(fact,{a['atom_id']:a for a in atoms})

    def test_numeric_pairs_preserve_unit_precision_and_old_fact(self):
        aa=[atom('检验：钠: 00140 mmol/L，钾: 4.00 mmol/L',0)]
        answer=response([dict(ref='u1',dimension='lab_result',fields={'name':'钠','result':'00140','unit':'mmol/L'})])
        r=result(aa,answer)
        self.assertEqual([x['fields'] for x in r['facts']],
            [{'name':'钠','result':'00140','unit':'mmol/L'},{'name':'钾','result':'4.00','unit':'mmol/L'}])
        self.assertEqual([x['quality'] for x in r['facts']],['confirmed','needs_review'])
        self.publish(r,aa)

    def test_parenthesized_marker_results_with_spaces_and_fullwidth(self):
        aa=[atom('免疫组化：Marker8 （散在+），Marker12(90%)',0)]
        r=result(aa,response(no_fact=['u1']))
        self.assertEqual([x['fields'] for x in r['facts']],
            [{'name':'Marker8','result':'（散在+）'},{'name':'Marker12','result':'(90%)'}])
        self.assertTrue(all(x['quality']=='needs_review' for x in r['facts']))
        self.publish(r,aa)

    def test_result_delimiters_restored_in_place_not_duplicate(self):
        aa=[atom('免疫组化：Marker8 (散在+)',0)]
        r=result(aa,response([dict(ref='u1',dimension='lab_result',fields={'name':'Marker8','result':'散在+'})]))
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(r['facts'][0]['fields']['result'],'(散在+)')
        self.publish(r,aa)

    def test_existing_different_result_still_fails_evidence(self):
        aa=[atom('免疫组化：Marker8 (散在+)',0)]
        r=result(aa,response([dict(ref='u1',dimension='lab_result',fields={'name':'Marker8','result':'错误值'})]))
        self.assertFalse(r['facts'])
        self.assertEqual(r['outcomes'][0]['status'],'failed')

    def test_administrative_parentheses_and_reference_ranges_are_not_labs(self):
        for text in ('检验报告：采样时间(2020-01-01)，报告编号(12-34)',
                     '检验：参考范围: 4.0，目标值: 6.2，正常值: 3.2',
                     '检验报告：住 院 号:123，病案号:456，打印次数:2',
                     '检验：其他项目：正常；',
                     '入院查体：触痛(-)，浮肿(-)'):
            self.assertFalse([x for x in literal_items(atom(text,0)) if x['dimension']=='lab_result'])

    def test_prospective_values_do_not_become_observations(self):
        for text in ('拟查检验：钾: 4.0 mmol/L','如果体温:38℃则复查',
                     '检验示例：Marker8(+)','建议2020-01-01 CT：随访检查'):
            self.assertFalse(literal_items(atom(text,0)),text)

    def test_shared_predicate_requires_explicit_scope_and_no_exception(self):
        aa=[atom('检验：项目甲、项目乙：阴性。',0)]
        r=result(aa,response(no_fact=['u1']))
        self.assertCountEqual([x['fields']['name'] for x in r['facts']],['项目甲','项目乙'])
        self.publish(r,aa)
        for text in ('检验：项目甲、项目乙分别阴性','检验：项目甲、项目乙均正常，但其中一项需复查',
                     '计划检验：项目甲、项目乙均正常'):
            self.assertFalse([x for x in literal_items(atom(text,0)) if x['dimension']=='lab_result'])

    def test_failed_ambiguous_missing_and_conflicting_refs_remain_unpromoted(self):
        aa=[atom('检验：钠:140 mmol/L',0)];refs={'u1':aa[0]}
        for status in ('failed','needs_review','missing','conflict'):
            data=response()
            if status in ('failed','needs_review'):data[status]=['u1']
            if status=='conflict':
                data['facts']=[dict(ref='u1',dimension='lab_result',fields={'name':'钠','result':'140'},additional_sources=[])]
                data['no_fact']=['u1']
            self.assertEqual(recover(copy.deepcopy(data),refs),data)

        aa=[atom('入院情况：2020-01-01 CT：测试报告明确所见。',0)]
        data=response([dict(ref='u1',dimension='basic_info',fields={'name':'入院情况',
            'value':'2020-01-01 CT：测试报告明确所见。'},additional_sources=[])])
        self.assertEqual(recover(copy.deepcopy(data),{'u1':aa[0]}),data)

    def test_diagnosis_granularity_is_left_to_the_existing_extractor(self):
        for text in ('入院诊断：1.测试病甲2.测试病乙','1.测试病甲：鉴别诊断讨论'):
            self.assertFalse(literal_items(atom(text,0)))

    def test_literal_vitals_do_not_use_institutional_shorthand(self):
        aa=[atom('查体：体温36.80℃，血压100/60mmHg。',0)]
        r=result(aa,response(no_fact=['u1']))
        self.assertEqual([x['fields'] for x in r['facts']],
            [{'name':'体温','value':'36.80','unit':'℃'},{'name':'血压','value':'100/60','unit':'mmHg'}])
        self.publish(r,aa)
        self.assertFalse(literal_items(atom('院内写法ZZT:36.8',0)))

    def test_new_report_cross_line_body_preserves_physical_sources_and_boundary(self):
        aa=[atom('2020-01-01 超声：可见局部低',0),atom('回声。超声提示：测试结论。',1),
            atom('2020-01-02 CT：另份所见。',2)]
        r=result(aa,response(no_fact=['u1','u2','u3']))
        exam=next(x for x in r['facts'] if x['fields']['name']=='超声')
        self.assertEqual(f.ws(exam['fields']['findings']),'可见局部低回声。')
        self.assertEqual(exam['fields']['conclusion'],'测试结论。')
        self.assertEqual([x['unit_id'] for x in exam['sources']],['b0','b1'])
        self.publish(r,aa)
        bad=copy.deepcopy(exam);bad['sources'].reverse()
        with self.assertRaises(ValueError):f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa})

    def test_report_not_spliced_across_document_page_or_report_id(self):
        for changes in ({'page_no':2},{'document_id':'other'},{'text':'报告编号：B 回声。'}):
            aa=[atom('报告编号：A 2020-01-01 超声：可见局部低',0),atom('回声。',1)]
            aa[1].update(changes)
            r=result(aa,response(no_fact=['u1','u2']))
            self.assertFalse(any(f.ws(x['fields'].get('findings',''))=='可见局部低回声。' for x in r['facts']))

    def test_long_lab_name_is_not_silently_capped(self):
        name='测试检验项目'*15
        r=result([atom('检验：'+name+':1.00 mmol/L',0)],response(no_fact=['u1']))
        self.assertEqual(r['facts'][0]['fields']['name'],name)

    def test_out_of_group_and_unknown_table_axes_stay_unchanged(self):
        aa=[atom('检验：钾:4.00 mmol/L',0)]
        data=response(no_fact=['u1'])
        self.assertEqual(recover(copy.deepcopy(data),{'u1':aa[0]},['diagnosis']),data)
        row={**aa[0],'row_no':1,'header_columns':['未知','数值'],'cells':['钾','4.00']}
        self.assertFalse(literal_items(row))


if __name__=='__main__':unittest.main()
