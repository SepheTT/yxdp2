"""r18 serialization parity and literal extraction regressions."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from app.services import patient_record_facts as f
from tests.support.patient_record_eval_fixture import load
from tests.unit.test_patient_record_facts_fix8 import no_fact_call


class Fix9Tests(unittest.TestCase):
    def test_joined_reports_survive_worker_serialization_and_publication(self):
        work=f.build_work(load('s1',[4]))
        outputs=[]
        for serialized in (False,True):
            entries=[]
            for w in work:
                w=json.loads(f.encode(w)) if serialized else copy.deepcopy(w)
                r=f.advance(w,{},'v',{},no_fact_call)
                atoms={a['atom_id']:a for a in w['atoms']}
                for fact in r['facts']:
                    if fact['dimension']=='exam_report':
                        checked=f.revalidate_stored_fact(json.loads(f.encode(fact)),atoms)
                        self.assertEqual(checked['fields'],fact['fields'])
                        entries.append(checked)
            self.assertEqual(len(entries),2)
            outputs.append(entries)
        self.assertEqual(outputs[0],outputs[1])

    def test_joined_sources_still_reject_reordering_and_missing_piece(self):
        for w in f.build_work(load('s1',[4])):
            r=f.advance(w,{},'v',{},no_fact_call)
            atoms={a['atom_id']:a for a in w['atoms']}
            for fact in r['facts']:
                if fact['dimension']!='exam_report':continue
                for sources in (list(reversed(fact['sources'])),fact['sources'][:-1]):
                    tampered=copy.deepcopy(fact);tampered['sources']=sources;tampered['source']=sources[0]
                    with self.assertRaises(ValueError):f.revalidate_stored_fact(tampered,atoms)

    def test_unused_context_ref_cannot_discard_self_contained_lab(self):
        from tests.unit.test_patient_record_facts import unit,snapshot,META
        units=[unit('1 谷丙转氨酶(ALT) 23.80'),unit('检验项目：肝功能')];units[1]['unit_id']='context'
        w=f.build_work(snapshot(units))[0]
        def model(task,context,*args):
            if task!=f.FACT_GROUPS[1][0]:return no_fact_call(task,context)
            return {'facts':[{'ref':'u1','dimension':'lab_result','fields':{'name':'谷丙转氨酶(ALT)','result':'23.80'},'additional_sources':[{'ref':'u2'}]}],
                    'no_fact':['u2'],'needs_review':[],'failed':[]},META
        r=f.advance(w,{},'v',{},model)
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(len(r['facts'][0]['sources']),1)
        self.assertEqual(r['facts'][0]['fields']['result'],'23.80')

    def test_required_context_ref_conflict_still_rejects(self):
        from tests.unit.test_patient_record_facts import unit,snapshot,META
        units=[unit('谷丙转氨酶'),unit('结果 23.80')];units[1]['unit_id']='context'
        w=f.build_work(snapshot(units))[0]
        def model(task,context,*args):
            if task!=f.FACT_GROUPS[1][0]:return no_fact_call(task,context)
            return {'facts':[{'ref':'u1','dimension':'lab_result','fields':{'name':'谷丙转氨酶','result':'23.80'},'additional_sources':[{'ref':'u2'}]}],
                    'no_fact':['u2'],'needs_review':[],'failed':[]},META
        r=f.advance(w,{},'v',{},model)
        self.assertEqual(r['facts'],[])

    def test_ambiguous_ocr_glyph_is_not_a_lab_abnormality_flag(self):
        for glyph in ('t','f','1','J'):
            fields={'name':'项目','result':'23.80','abnormal_flag':glyph}
            self.assertTrue(f.enrich_cells('lab_result',fields))
            self.assertNotIn('abnormal_flag',fields)
            self.assertEqual(fields['result'],'23.80')
        for glyph in ('↑','↓','H','L'):
            fields={'name':'项目','result':'23.80','abnormal_flag':glyph}
            f.enrich_cells('lab_result',fields)
            self.assertEqual(fields['abnormal_flag'],glyph)

    def test_completed_procedure_language_and_negative_plans(self):
        from app.services.patient_record_fact_text_rules import procedure_fields
        found=procedure_fields('2026-01-05来院，全麻下行介入治疗1次，效果可。','入院记录')
        self.assertEqual(found[0]['name'],'介入治疗')
        self.assertEqual(found[0]['date'],'2026-01-05')
        self.assertEqual([x['name'] for x in procedure_fields('予以病理穿刺。后行胸部放疗25次。给予持续导尿促进尿液排出。','病程记录')],
                         ['病理穿刺','胸部放疗','持续导尿'])
        for text in ('拟行介入治疗','建议行胸部放疗','拒绝给予持续导尿','未行病理穿刺','考虑行介入治疗','可行介入治疗'):
            self.assertEqual(procedure_fields(text,'病程记录'),[],text)
        self.assertEqual(procedure_fields('拟行手术名称：头部血管修补术','知情同意书'),[])
        self.assertEqual(procedure_fields('手术名称：头部血管修补术','手术记录')[0]['name'],'头部血管修补术')

    def test_narrative_order_type_requires_an_explicit_label(self):
        from app.services.patient_record_fact_text_rules import enrich_narrative
        atom={'text':'给予地塞米松注射液退热治疗。','document_type':'查房记录','row_no':None}
        item={'dimension':'medication_order','fields':{'name':'地塞米松注射液','order_type':'临时'}}
        enrich_narrative(item,atom)
        self.assertEqual(item['fields']['order_type'],'其他')
        atom['document_type']='医嘱单（临时）';enrich_narrative(item,atom)
        self.assertEqual(item['fields']['order_type'],'临时')

    def test_plus_combination_is_split_with_literal_group_provenance(self):
        from app.services.patient_record_fact_text_rules import repair_items
        atom={'text':'给予顺铂+依托泊苷化疗。','document_type':'入院记录','row_no':None}
        data={'facts':[{'ref':'u1','dimension':'medication_order','fields':{'name':'顺铂+依托泊苷','dose':'6'},'additional_sources':[]}],
              'no_fact':[],'needs_review':[],'failed':[]}
        result=repair_items(data,{'u1':atom},('medication_order',))
        self.assertEqual([x['fields']['name'] for x in result['facts']],['顺铂','依托泊苷'])
        for x in result['facts']:
            self.assertEqual(x['fields']['combination'],'顺铂+依托泊苷')
            self.assertNotIn('dose',x['fields'])
            self.assertTrue(x['uncertain'])

    def test_frontpage_code_boundaries_and_nursing_durations(self):
        from app.services.patient_record_fact_text_rules import form_fields
        values=form_fields('药物过敏:11.无2.有,过敏药物无死亡患者尸检:21.是2.否\n血型:61.A2.B3.O4.AB5.不详6.未查RH:41.阴2.阳3.不详4.未查')
        self.assertIn({'name':'死亡患者尸检','value':'2'},values)
        self.assertIn({'name':'RH','value':'4'},values)
        values=form_fields('护理级别:1.特级护理-天2.I级护理11天3.II级护理2天4.III级护理-天')
        self.assertIn({'name':'I级护理','value':'11天'},values)
        self.assertIn({'name':'II级护理','value':'2天'},values)
        self.assertNotIn({'name':'III级护理','value':'-天'},values)
        self.assertIn({'name':'最高诊断依据','value':'病理'},form_fields('病理号:- 最高诊断依据:病理'))

    def test_chinese_dose_units_split_without_conversion(self):
        for raw,dose,unit in [('0.5毫克','0.5','毫克'),('10毫升','10','毫升'),('2微克','2','微克')]:
            fields={'name':'药物','dose':raw}
            f.enrich_cells('medication_order',fields)
            self.assertEqual(fields,{'name':'药物','dose':dose,'unit':unit})

    def test_procedure_details_require_a_complete_local_sentence(self):
        from app.services.patient_record_fact_text_rules import procedure_fields
        fields=procedure_fields('2026-01-05来院，全麻下行介入治疗1次，','入院记录')[0]
        self.assertEqual(fields,{'name':'介入治疗','date':'2026-01-05'})
        fields=procedure_fields('2026-01-05来院，全麻下行介入治疗1次，效果可。','入院记录')[0]
        self.assertEqual(fields['details'],'全麻下行介入治疗1次，效果可。')
