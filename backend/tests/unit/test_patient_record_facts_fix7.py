"""Real-page regressions for r16; fabricated replies are explicit test inputs."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from tests.support.patient_record_eval_fixture import load
from tests.unit.test_patient_record_facts import META


def empty(task, context, *args):
    if 'units' in context:
        return {'facts': [], 'no_fact': [u['ref'] for u in context['units']], 'needs_review': [], 'failed': []}, META
    return {'series': [], 'ignored_columns': [], 'semantic_columns': []}, META


def run(sample, pages, reply=empty):
    work = f.build_work(load(sample, pages))
    results = [f.advance(w, {}, 'offline', {}, reply) for w in work]
    return work, results, [x for r in results for x in r['facts']]


class Fix7Tests(unittest.TestCase):
    def validate_all(self, work, facts):
        atoms = {a['atom_id']: a for w in work for a in w['atoms']}
        for fact in facts:
            self.assertEqual(fact, f.revalidate_stored_fact(fact, atoms))
        return atoms

    def test_real_electronic_form_values_and_joined_address(self):
        work, _, facts = run('s1', [1])
        values = {(x['fields']['name'], f.ws(x['fields'].get('value', ''))) for x in facts if x['dimension']=='basic_info'}
        for pair in [('性别','2'),('出生地','山东省菏泽市鄄城县'),('籍贯','山东省菏泽市'),
                     ('户口地址','山东省菏泽市'),('入院科别','血管瘤与介入血管外科'),('病房','+40'),('药物过敏','1')]:
            self.assertIn(pair, values)
        atoms = self.validate_all(work, facts)
        address = next(x for x in facts if x['fields']['name']=='出生地')
        self.assertEqual(len(address['sources']), 2)
        for mutation in ['山东省菏泽市虚构县','山东省']:
            bad=copy.deepcopy(address); bad['fields']['value']=mutation
            with self.assertRaises(ValueError): f.revalidate_stored_fact(bad, atoms)

    def test_real_s2_codes_and_no_option_explanation_as_value(self):
        work, _, facts = run('s2', [1,2])
        codes=[x for x in facts if x['dimension']=='basic_info' and x['fields']['name']=='入院病情']
        self.assertEqual(len(codes),16)
        self.assertEqual(len({x['fact_id'] for x in codes}),16)
        self.assertTrue(all(x['fields']['value']=='1' for x in codes))
        values={(x['fields']['name'],x['fields'].get('value')) for x in facts}
        for pair in [('组织机构代码','49509411-6'),('离院方式','5'),('药物过敏','1'),('死亡患者尸检','2')]: self.assertIn(pair,values)
        self.assertNotIn(('入院时间','2024年07月10日15时'),values)
        self.validate_all(work,facts)

    def test_real_reference_flag_is_removed_not_only_copied(self):
        text='\n'.join(u['full_text'] for u in load('s1',[24,25,26,27])['units'])
        self.assertIn('13--33', text)
        fields={'name':'检验','result':'10','reference_range':'↓ 13--33'}
        f.enrich_cells('lab_result',fields)
        self.assertEqual(fields['reference_range'],'13--33')
        self.assertEqual(fields['abnormal_flag'],'↓')
        conflict={'name':'检验','result':'10','reference_range':'↓ 13--33','abnormal_flag':'↑'}
        self.assertTrue(f.enrich_cells('lab_result',conflict))

    def test_real_exam_keeps_full_multiblock_report(self):
        work, _, facts=run('s1',[4])
        exams=[x for x in facts if x['dimension']=='exam_report']
        self.assertEqual(len(exams),2)
        ultrasound=next(x for x in exams if x['fields']['name']=='超声')
        self.assertIn('流速约3.1cm/s',f.ws(ultrasound['fields']['findings']))
        self.assertEqual(f.ws(ultrasound['fields']['conclusion']),'左颌面部及舌体静脉畸形可能（本院）')
        self.assertGreater(len(ultrasound['sources']),5)
        atoms=self.validate_all(work,facts)
        bad=copy.deepcopy(ultrasound); bad['sources'].pop()
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,atoms)

    def test_real_narrative_dates_and_document_time_is_not_inherited(self):
        def reply(task,context,*args):
            result,_=empty(task,context)
            for u in context.get('units',[]):
                if '总蛋白 54.70 g/L' in u['text']:
                    result['facts'].append({'ref':u['ref'],'dimension':'lab_result','fields':{'name':'总蛋白','result':'54.70 g/L'}})
                    result['no_fact'].remove(u['ref'])
                if '患者于2024-07-18 19:00' in u['text']:
                    result['facts'].append({'ref':u['ref'],'dimension':'medication_order','fields':{'name':'尼可刹米注射液'}})
                    result['no_fact'].remove(u['ref'])
            return result,META
        work,_,facts=run('s2',[11],reply)
        lab=next(x for x in facts if x['dimension']=='lab_result')
        drug=next(x for x in facts if x['dimension']=='medication_order')
        self.assertEqual(lab['fields']['report_time'],'2024-07-16')
        self.assertEqual(drug['fields']['start_time'],'2024-07-18 19:00')
        self.validate_all(work,facts)

    def test_real_diagnosis_section_classification(self):
        def reply(task,context,*args):
            data,_=empty(task,context)
            for u in context.get('units',[]):
                if '2. 脑继发恶性肿瘤' in u['text']:
                    data['facts'].append({'ref':u['ref'],'dimension':'diagnosis','fields':{'name':'脑继发恶性肿瘤','category':'其他'}})
                    data['no_fact'].remove(u['ref'])
            return data,META
        work,_,facts=run('s2',[3,6],reply)
        diagnoses=[x for x in facts if x['dimension']=='diagnosis']
        self.assertEqual(len(diagnoses),2)
        self.assertTrue(all(x['fields']['category']=='入院' for x in diagnoses))
        self.validate_all(work,facts)

    def test_real_order_route_frequency_suffix(self):
        snap=load('s1',[28,29]);text='\n'.join(u['full_text'] for u in snap['units'])
        for raw,name,route,freq in [('开喉剑喷雾剂 2 ml 喷口腔 tid','开喉剑喷雾剂','喷口腔','tid'),
                                   ('注射用盐酸平阳霉素 2 mg 瘤体内注射 术中','注射用盐酸平阳霉素','瘤体内注射','术中')]:
            self.assertIn(f.ws(raw),f.ws(text))
            fields={'name':raw};f.enrich_cells('medication_order',fields)
            self.assertEqual((fields['name'],fields.get('route'),fields.get('frequency')),(name,route,freq))

    def test_real_billing_specification_mapping(self):
        work,_,facts=run('s1',[37])
        bills=[x for x in facts if x['dimension']=='billing']
        self.assertGreaterEqual(len(bills),28)
        self.assertTrue(all(x['fields'].get('unit') for x in bills))
        self.validate_all(work,facts)

    def test_real_signature_excluded(self):
        def reply(task,context,*args):
            data,_=empty(task,context)
            for u in context.get('units',[]):
                if '科主任:翟春晖' in u['text']:
                    data['facts'].append({'ref':u['ref'],'dimension':'basic_info','fields':{'name':'科主任','value':'翟春晖'}})
                    data['no_fact'].remove(u['ref'])
            return data,META
        _,results,facts=run('s2',[1],reply)
        self.assertFalse(any(x['fields']['name']=='科主任' for x in facts))
        self.assertTrue(any(x['fields']['name']=='科主任' for r in results for x in r.get('excluded_facts',[])))

    def test_real_single_lab_table_external_metadata(self):
        def reply(task,context,*args):
            if 'header' in context:
                return {'series':[{'dimension':'lab_result','columns':{'name':1,'result':2,'reference_range':3,'unit':4}},
                                  {'dimension':'lab_result','columns':{'name':6,'result':7,'reference_range':8,'unit':9}}],
                        'ignored_columns':[0,5],'semantic_columns':[]},META
            return empty(task,context)
        work,_,facts=run('s3',[39],reply)
        labs=[x for x in facts if x['dimension']=='lab_result']
        self.assertGreater(len(labs),20)
        for fact in labs:
            self.assertEqual(fact['fields'].get('report_id'),'Y0066937')
            self.assertEqual(fact['fields'].get('sampling_time'),'2024-01-09 12:00')
            self.assertEqual(fact['fields'].get('report_time'),'2024-01-10 09:41:49')
        atoms=self.validate_all(work,facts)
        bad=copy.deepcopy(labs[0]);bad['fields']['report_id']='1'
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,atoms)

    def test_narrative_does_not_use_note_time_or_unrelated_date(self):
        from app.services.patient_record_fact_text_rules import enrich_narrative
        snap=load('s2',[11]);unit=next(u for u in snap['units'] if u['full_text']=='2024-07-19 06:57')
        item={'dimension':'medication_order','fields':{'name':'尼可刹米注射液'}}
        enrich_narrative(item,{'text':unit['full_text']+'\n给予尼可刹米注射液','row_no':None})
        self.assertNotIn('start_time',item['fields'])
        item={'dimension':'lab_result','fields':{'name':'白蛋白','result':'26.94'}}
        u=next(u for u in snap['units'] if '总蛋白 54.70' in u['full_text'])
        enrich_narrative(item,{'text':u['full_text'],'row_no':None})
        self.assertNotIn('report_time',item['fields'])  # two mentions, no unique binding

    def test_real_narrative_exam_institution_boundary_and_assertion(self):
        def reply(task,context,*args):
            data,_=empty(task,context)
            for u in context.get('units',[]):
                if u['text'].startswith('2023-05-05 颅脑MR'):
                    data['facts'].append({'ref':u['ref'],'dimension':'exam_report','fields':{'name':'颅脑MR','time':'2023-05-05','findings':'右侧顶叶结节，较前略大'}})
                    data['no_fact'].remove(u['ref'])
            return data,META
        work,_,facts=run('s2',[6],reply)
        exam=next(x for x in facts if x['dimension']=='exam_report')
        self.assertTrue(exam['fields']['findings'].endswith('请必要时结合骨扫描。'))
        self.assertEqual(exam['fields']['report_id'],'7171237')
        self.validate_all(work,facts)
        from app.services.patient_record_fact_text_rules import enrich_narrative
        unit=next(u for u in load('s1',[3])['units'] if '考虑' in u['full_text'] and '血管瘤' in u['full_text'])
        item={'dimension':'diagnosis','fields':{'name':'血管瘤'}}
        enrich_narrative(item,{'text':unit['full_text'],'row_no':None})
        self.assertEqual(item['fields'].get('assertion'),'考虑')

    def test_ambiguous_report_metadata_and_form_legend_not_promoted(self):
        from app.services.patient_record_fact_text_rules import table_report_context, form_fields
        snap=load('s3',[39]);owners={uid:d for d in snap['documents'] for uid in d['unit_ids']}
        conflict=copy.deepcopy(next(u for u in snap['units'] if '单据号:' in u['full_text']))
        owners['extra']=owners[conflict['unit_id']];conflict.update(unit_id='extra',full_text='单据号:Y999999')
        self.assertEqual(table_report_context(snap['units']+[conflict],owners),{})
        self.assertEqual(form_fields('入院途径 1.急诊 2.门诊 3.其他医疗机构转入，转诊医疗机构名称'),[])

    def test_real_numbered_native_lab_rows_recover_core_without_ocr_repair(self):
        work,_,facts=run('s3',[27,31])
        labs=[x for x in facts if x['dimension']=='lab_result']
        self.assertTrue(any(x['fields']['name']=='谷草转氨酶(AST)' and x['fields']['result']=='163.80' for x in labs))
        self.assertTrue(any(x['fields']['name']=='红细胞压积（HCT）' and x['fields']['result']=='29.20' for x in labs))
        for x in labs:
            self.assertEqual(x['quality'],'needs_review')
            # OCR t/1/J are not silently converted to arrows or normal ranges.
            self.assertNotIn(x['fields'].get('abnormal_flag'),('t','1','J'))
        self.validate_all(work,facts)

    def test_real_dense_homepage_labels_and_unselected_legends(self):
        work,_,facts=run('s3',[1])
        values={(x['fields']['name'],x['fields'].get('value')) for x in facts if x['dimension']=='basic_info'}
        self.assertIn(('入院时间','2024年01月02日09时'),values)
        self.assertIn(('入院科别','心血管内科'),values)
        self.validate_all(work,facts)
        _,_,facts=run('s1',[1,2])
        daytime=next(x for x in facts if x['fields']['name']=='是否为日间手术')
        self.assertEqual(daytime['fields']['value'],'否')
        days=[x for x in facts if x['fields']['name']=='实际住院']
        self.assertTrue(not days or f.ws(days[0]['fields']['value'])=='5天')


class VocabularyS3Splitting(unittest.TestCase):
    def test_complete_suffix_both_orders_parameter_frequency_and_glyph(self):
        from app.services.terminology_vocabulary import load_seed
        vocabulary = load_seed()
        for suffix in ('每日两次 ivgtt','ivgtt 每日两次','每 12 小时 ivgtt','ivgtt 每 12 小时','静\n脉滴注 每日2次'):
            with self.subTest(suffix=suffix):
                fields={'name':'甲药 20mg '+suffix}
                f.enrich_cells('medication_order',fields,vocabulary)
                self.assertEqual(fields['name'],'甲药'); self.assertEqual(fields['dose'],'20')
                self.assertIn('route',fields); self.assertIn('frequency',fields)
        fields={'name':'甲药 20mg iv ┘ drip 每日两次'}
        self.assertTrue(f.enrich_cells('medication_order',fields,vocabulary))
        self.assertNotIn('route',fields); self.assertEqual(fields['combination'],'┘')

    def test_conflicting_suffix_and_legacy_do_not_get_new_semantics(self):
        from app.services.terminology_vocabulary import load_seed
        for name in ('甲药 20mg bid prn','甲药 20mg pivot qd','甲药 20mg ivgtt2 每日两次'):
            fields={'name':name}; f.split_order_dose(fields,load_seed())
            self.assertEqual(fields,{'name':name})
        fields={'name':'甲药 20mg 每日两次 ivgtt'}; f.enrich_cells('medication_order',fields)
        self.assertEqual(fields['name'],'甲药 20mg 每日两次 ivgtt')

    def test_parameter_frequency_width_and_wrapping_keep_original_token(self):
        from app.services.terminology_vocabulary import load_seed,match_term
        from app.services.patient_record_terminology import require_single_cell
        vocabulary=load_seed()
        for raw in ('ｑ１０ｈ','每\n日２次','每１０小\n时'):
            fields={'name':'甲药 20mg '+raw+' ivgtt'}
            f.enrich_cells('medication_order',fields,vocabulary)
            self.assertEqual(fields['frequency'],raw)
            self.assertEqual(match_term(fields['frequency'],'frequency',vocabulary)['status'],'matched')
        for term,cell in [('ｑｄ','ｑｄ２'),('bid','bid２'),('ｑｄ','ｘｑｄ')]:
            match=match_term(term,'frequency',vocabulary)
            self.assertEqual(require_single_cell(match,[cell],vocabulary)['status'],'unknown')
