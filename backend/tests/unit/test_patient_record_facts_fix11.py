"""Electronic source regressions: sanitized clinical excerpts, no model or DB."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import META


def atom(text, i=0):
    return dict(atom_id=f'a{i}',unit_id=f'u{i}',page_no=1,row_no=None,start=0,end=len(text),text=text,
                document_id='doc',document_type='病程记录',quality={},method='text_layer',coordinates={},table_id=None)


def candidate(a, dimension, fields):
    return dict(atom_id=a['atom_id'],unit_id=a['unit_id'],page_no=1,row_no=None,
                dimension=dimension,fields=fields,excerpt=a['text'],field_spans={k:v for k,v in fields.items() if v in a['text']})


class Fix11Tests(unittest.TestCase):
    def check(self,text,dim,fields,expected):
        a=atom(text);fact=f.validate_fact(candidate(a,dim,fields),a)
        self.assertEqual(fact['fields'].get('assertion'),expected)
        self.assertEqual(fact['quality'],'needs_review')
        self.assertEqual(f.revalidate_stored_fact(fact,{'a0':a})['fact_id'],fact['fact_id'])
        self.assertTrue(any(expected in s['field_spans'].get('assertion','') for s in fact['sources']))
        return fact

    def test_real_pcia_is_not_administered(self):
        self.check('术后镇痛：不用PCIA','medication_order',{'name':'PCIA'},'不用')

    def test_real_negated_exclusion_cannot_lose_bu(self):
        self.check('考虑为感染性肉芽肿性炎，不排除猫抓病。','diagnosis',{'name':'猫抓病','assertion':'排除'},'不排除')

    def test_negated_diagnosis_name_retains_prefix(self):
        self.check('不支持血肿。','diagnosis',{'name':'血肿'},'不支持')

    def test_real_differential_conclusion_on_following_line(self):
        aa=[atom('2.脑性瘫痪：简称脑瘫，是指出生前或出生后脑发育早期，',0),
            atom('多种原因导致的非进行性脑损伤。',1),atom('该患儿目前临床表现与之不符，暂排除。',2)]
        fact=f.validate_fact(candidate(aa[0],'diagnosis',{'name':'脑性瘫痪'}),aa[0],{a['atom_id']:a for a in aa})
        self.assertEqual(fact['fields'].get('assertion'),'暂排除')
        f.revalidate_stored_fact(fact,{a['atom_id']:a for a in aa})

    def test_polarity_and_action_markers(self):
        for marker in ['不','无','未','否认','拒绝','不用','停用','疑似','可能','考虑','不能排除','暂不考虑','不考虑','未排除','不能否认','建议排除','无需','计划使用','拟行']:
            with self.subTest(marker=marker):
                dim='medication_order' if marker in ['拒绝','不用','停用','计划使用'] else 'diagnosis'
                self.check(marker+'测试项目',dim,{'name':'测试项目'},marker)

    def test_plan_procedure_is_not_performed(self):
        self.check('拟施手术：颈淋巴结切除术','procedure',{'name':'颈淋巴结切除术'},'拟施手术')

    def test_lexical_negative_and_unrelated_clause_do_not_negate(self):
        for text,name in [('无症状血栓','无症状血栓'),('心功能不全','心功能不全'),('不稳定型心绞痛','不稳定型心绞痛'),('否认肺炎，诊断血肿','血肿'),('不排除猫抓病，诊断淋巴结炎','淋巴结炎')]:
            a=atom(text);fact=f.validate_fact(candidate(a,'diagnosis',{'name':name}),a)
            self.assertNotIn('assertion',fact['fields'])
            self.assertEqual(fact['quality'],'confirmed')

    def test_claimed_assertion_from_other_clause_is_rejected(self):
        a=atom('排除肺炎，不排除猫抓病。')
        fact=f.validate_fact(candidate(a,'diagnosis',{'name':'猫抓病','assertion':'排除'}),a)
        self.assertEqual(fact['fields']['assertion'],'不排除')

    def test_differential_does_not_cross_next_numbered_item(self):
        aa=[atom('1.肺炎：已确诊。'),atom('2.血肿：可排除。',1)]
        fact=f.validate_fact(candidate(aa[0],'diagnosis',{'name':'肺炎'}),aa[0],{a['atom_id']:a for a in aa})
        self.assertNotIn('assertion',fact['fields'])

    def test_repeated_conflicting_mentions_are_not_confirmed(self):
        a=atom('考虑肺炎。复查排除肺炎。')
        fact=f.validate_fact(candidate(a,'diagnosis',{'name':'肺炎'}),a)
        self.assertEqual(fact['quality'],'needs_review')


    def test_differential_no_fact_line_becomes_literal_evidence(self):
        aa=[atom('2.脑性瘫痪：简称脑瘫。'),atom('该患儿临床表现与之不符，暂排除。',1)]
        def call(*args):
            return {'facts':[{'ref':'u1','dimension':'diagnosis','fields':{'name':'脑性瘫痪'}}], 'no_fact':['u2'],'needs_review':[],'failed':[]},META
        result=f.advance({'kind':'text','work_index':0,'atoms':aa},{},'v',{},call,_task=f.FACT_GROUPS[0][0])
        self.assertEqual(len(result['facts']),1)
        self.assertEqual(result['facts'][0]['fields']['assertion'],'暂排除')
        f.revalidate_stored_fact(result['facts'][0],{a['atom_id']:a for a in aa})

    def test_failed_assertion_source_never_promoted(self):
        aa=[atom('2.脑性瘫痪：简称脑瘫。'),atom('该患儿临床表现与之不符，暂排除。',1)]
        def call(*args):
            return {'facts':[{'ref':'u1','dimension':'diagnosis','fields':{'name':'脑性瘫痪'}}], 'no_fact':[],'needs_review':[],'failed':['u2']},META
        result=f.advance({'kind':'text','work_index':0,'atoms':aa},{},'v',{},call,_task=f.FACT_GROUPS[0][0])
        self.assertFalse(result['facts'])

    def test_model_name_and_assertion_cannot_borrow_another_clause(self):
        a=atom('否认肺炎。血肿明确。')
        fact=f.validate_fact(candidate(a,'diagnosis',{'name':'血肿','assertion':'否认'}),a)
        self.assertEqual(fact['quality'],'needs_review')

    def test_table_procedure_plan_does_not_negate_actual_drug(self):
        a=atom('拟施手术：肿物切除术\n麻前用药：咪达唑仑 0.05mg/kg')
        a['row_no']=0
        c=candidate(a,'medication_order',{'name':'咪达唑仑'});c['row_no']=0
        fact=f.validate_fact(c,a)
        self.assertNotIn('assertion',fact['fields'])

    def test_lab_windows_never_cross_document_or_page(self):
        snap=self.snapshot();snap['units'][1]['page_no']=2
        work=f.build_work(snap)
        for w in work:
            for a in w['atoms']:
                self.assertTrue(all(u['page_no']==a['page_no'] for u in a.get('joined_sources',[])))

    def test_tampered_joined_lab_value_rejected(self):
        work=f.build_work(self.snapshot());a=work[0]['atoms'][0]
        with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'):
            f.validate_fact(candidate(a,'lab_result',{'name':'红细胞压积(HCT)','result':'999'}),a)

    def test_real_plan_scope_over_physical_lines(self):
        aa=[atom('患儿入院后需完善检查。'),atom('给予综合康复治疗。',1),atom('维生素AD滴剂补充维生素D。',2)]
        fact=f.validate_fact(candidate(aa[2],'medication_order',{'name':'维生素AD滴剂'}),aa[2],{a['atom_id']:a for a in aa})
        self.assertEqual(fact['fields'].get('assertion'),'入院后需')
        self.assertEqual(fact['quality'],'needs_review')

    def test_actual_medication_after_plan_is_not_reclassified(self):
        aa=[atom('诊疗计划：完善检查。'),atom('目前口服左乙拉西坦。',1)]
        fact=f.validate_fact(candidate(aa[1],'medication_order',{'name':'左乙拉西坦'}),aa[1],{a['atom_id']:a for a in aa})
        self.assertNotIn('assertion',fact['fields'])

    def test_report_missing_uncertainty_cannot_be_confirmed(self):
        a=atom('超声：血流信号不明显，考虑血栓形成可能。')
        fact=f.validate_fact(candidate(a,'exam_report',{'name':'超声','findings':'血流信号不明显'}),a)
        self.assertEqual(fact['quality'],'needs_review')

    def test_same_line_prevention_label_governs_list(self):
        self.check('预防措施如下：保证液体及热卡供应，低脂饮食；','medication_order',{'name':'低脂饮食'},'预防措施如下')

    def test_assertion_guard_does_not_launder_invalid_excerpt(self):
        a=atom('不用PCIA');c=candidate(a,'medication_order',{'name':'PCIA'})
        c['excerpt']='伪造的摘录'
        with self.assertRaisesRegex(ValueError,'EXCERPT_NOT_SUBSTRING'):f.validate_fact(c,a)

    def test_malformed_name_remains_candidate_schema_failure(self):
        a=atom('不用PCIA');c=candidate(a,'medication_order',{'name':'PCIA'});c['fields']['name']=123
        with self.assertRaisesRegex(ValueError,'FACT_SCHEMA_INVALID'):f.validate_fact(c,a)

    def snapshot(self):
        # s4 p012 source lines; dates deidentified, no patient identifiers.
        texts=['辅助检查：2020年01月07日血常规:白细胞计数(WBC):18.49×109/L，血红蛋白(HBG):141g/L，红',
               '细胞压积(HCT):40.6%，血小板计数(PLT):462×109/L，中性粒细胞',
               '计数:11.07×109/L，嗜酸性粒细胞计数:0.15×109/L，淋巴细胞计数(LY):6.38×109/L。']
        units=[dict(unit_id=f'u{i}',page_no=1,unit_type='paragraph',full_text=t,source={'method':'text_layer'},quality={},coordinates={'bbox':[10,10+i*12,500,20+i*12]}) for i,t in enumerate(texts)]
        return {'documents':[{'document_id':'doc','document_type':'出院记录','unit_ids':[u['unit_id'] for u in units],'start_page':1,'end_page':1}], 'units':units}

    def test_real_cross_line_lab_field_and_physical_sources(self):
        work=f.build_work(self.snapshot())
        aa=[a for w in work for a in w['atoms']]
        a=next((a for a in aa if '红\n细胞压积' in a['text']),None)
        self.assertIsNotNone(a,'physical lines must form a bounded narrative window')
        fields={'name':'红\n细胞压积(HCT)','result':'40.6','unit':'%'}
        fact=f.validate_fact(candidate(a,'lab_result',fields),a)
        self.assertGreaterEqual(len(fact['sources']),2)
        f.revalidate_stored_fact(fact,{a['atom_id']:a})
        self.assertEqual(fact['fields']['result'],'40.6')

    def test_lab_window_never_recombines_into_large_batch(self):
        snap=self.snapshot();units=snap['units']
        snap['units']=[{**u,'unit_id':f"u{j}-{i}",'coordinates':{'bbox':[10,10+(j*3+i)*12,500,20+(j*3+i)*12]}} for j in range(12) for i,u in enumerate(units)]
        snap['documents'][0]['unit_ids']=[u['unit_id'] for u in snap['units']]
        jobs=f.build_work(snap)
        self.assertGreater(len(jobs),1)
        for w in jobs:self.assertLessEqual(sum(len(a['text']) for a in w['atoms']),800)
