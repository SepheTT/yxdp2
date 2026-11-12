"""Offline fact contracts. Fixed structured responses, never model/OCR requests."""
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from app.services.patient_record_fact_schema import FactCandidate

META = {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}

def unit(text='诊断：肺炎', **kw):
    return dict(unit_id='u',page_no=1,order_index=0,unit_type='paragraph',full_text=text,
                source={'method':'text_layer'},quality={'page_grade':'较可靠'},coordinates={},**kw)

def snapshot(units):
    return {'units':units,'documents':[{'document_id':'s:0','document_type':'入院记录',
            'unit_ids':[u['unit_id'] for u in units],'start_page':1,'end_page':200}], 'failed_pages':[]}

def candidate(atom, **kw):
    return dict(atom_id=atom['atom_id'],unit_id=atom['unit_id'],page_no=atom['page_no'],
                row_no=atom['row_no'],dimension='diagnosis',excerpt='诊断：肺炎',
                fields={'name':'肺炎'},field_spans={'name':'肺炎'},**kw)

def no_fact(context):
    return {'facts': [], 'no_fact': [a['ref'] for a in context['units']],
            'needs_review': [], 'failed': []}, META

class FactsTests(unittest.TestCase):
    def test_gate_and_stable_id(self):
        a=f.build_work(snapshot([unit()]))[0]['atoms'][0]
        c=candidate(a)
        x=f.validate_fact(c,a); self.assertEqual(x['fact_id'],f.validate_fact(c,a)['fact_id'])
        for key,value,code in [('excerpt','肺部感染','EXCERPT_NOT_SUBSTRING'),
                               ('unit_id','forged','SOURCE_MEMBERSHIP_INVALID'),('page_no',9,'SOURCE_MEMBERSHIP_INVALID')]:
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,code): f.validate_fact({**c,key:value},a)
        with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'):
            f.validate_fact({**c,'fields':{'name':'肺癌'},'field_spans':{'name':'肺癌'}},a)
        with self.assertRaisesRegex(ValueError,'NORMALIZATION_INVALID'):
            f.validate_fact({**c,'normalized':{'name':'other'}},a)

    def test_explicit_coverage_and_empty_response(self):
        work=f.build_work(snapshot([unit()]))[0]
        empty=lambda *args: ({'facts':[],'no_fact':[],'needs_review':[],'failed':[]},META)
        out=f.advance(work,{},'v',{},empty,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(out['outcomes'][0]['status'],'failed')
        self.assertEqual(out['outcomes'][0]['reason_code'],'COVERAGE_MISSING')
        explicit=lambda *args: ({'facts':[],'no_fact':['u1'],'needs_review':[],'failed':[]},META)
        self.assertEqual(f.advance(work,{},'v',{},explicit,_task=f.FACT_EXTRACT_TASK)['outcomes'][0]['status'],'no_fact')

    def test_low_quality_and_defect(self):
        for method,grade,defect in [('ocr','低可信度',False),('ocr','需核对',False),('text_layer','较可靠',True)]:
            u=unit(); u['source']['method']=method; u['quality']['page_grade']=grade; u['structure_defect']=defect
            a=f.build_work(snapshot([u]))[0]['atoms'][0]
            self.assertEqual(f.validate_fact(candidate(a),a)['quality'],'needs_review')

    def test_windows_exact_partition(self):
        u=unit('a'*(f.TEXT_CHARS*3+17))
        jobs=f.build_work(snapshot([u])); atoms=[a for w in jobs for a in w['atoms']]
        self.assertEqual(''.join(a['text'] for a in atoms),u['full_text'])
        self.assertEqual(len(set(a['atom_id'] for a in atoms)),len(atoms))
        rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in
              [['项目','结果','单位']]+[['钠',str(n),'mmol/L'] for n in range(1200)]]
        u=unit(); u.update(unit_type='table',table_rows=rows,full_text='\n'.join(' '.join(c['text'] for c in r) for r in rows))
        jobs=f.build_work(snapshot([u])); atoms=[a for w in jobs for a in w['atoms']]
        self.assertEqual([a['row_no'] for a in atoms],list(range(1201)))
        self.assertTrue(all(w.get('header') for w in jobs))

    def test_rule_cells_and_single_mapping(self):
        rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in
              [['项目','结果','单位'],['钠','001.20','mmol/L'],['钠','<2','mmol/L']]]
        u=unit(); u.update(unit_type='table',table_rows=rows,full_text='项目 结果 单位\n钠 001.20 mmol/L\n钠 <2 mmol/L')
        jobs=f.build_work(snapshot([u])); calls=[]; cache={}
        def recorded(task,*args):
            calls.append(task)
            return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1,'unit':2}}]},META
        results=[f.advance(w,cache,'v',{},recorded,_task=f.FACT_EXTRACT_TASK) for w in jobs]
        facts=[x for r in results for x in r['facts']]
        self.assertEqual(len(calls),1)
        self.assertEqual([x['fields']['result'] for x in facts],['001.20','<2'])
        self.assertEqual(facts[0]['normalized']['result'],'1.20')
        self.assertNotIn('result',facts[1]['normalized'])
        self.assertEqual(facts[0]['fields']['unit'],'mmol/L')

    def test_mock_and_fallback_fail_whole_work(self):
        work=f.build_work(snapshot([unit()]))[0]
        for meta in ({'llm_mode':'mock'}, {**META,'fallback_used':True}, {**META,'schema_fallback':True}):
            out=f.advance(work,{},'v',{},lambda *args: ({'outcomes':[],'facts':[]},meta),_task=f.FACT_EXTRACT_TASK)
            self.assertEqual(out['status'],'failed'); self.assertEqual(out['facts'],[])
            # A provider fallback is transient: retry before recording a permanent gap.
            self.assertTrue(out['retryable'])
        # Configuration problems must stop the whole generation instead of publishing gaps.
        # call_model raises MODEL_MOCK_REJECTED before any request when mock mode is on.
        def mock_mode(*args): raise ValueError('MODEL_MOCK_REJECTED')
        with self.assertRaises(ValueError) as caught:
            f.advance(work,{},'v',{},mock_mode,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(str(caught.exception),'MODEL_MOCK_REJECTED')

    def test_transient_call_error_is_retryable_but_gate_failure_is_not(self):
        work=f.build_work(snapshot([unit()]))[0]
        def timeout(*args): raise TimeoutError('provider timeout')
        out=f.advance(work,{},'v',{},timeout,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(out['status'],'failed'); self.assertTrue(out['retryable'])
        atom=work['atoms'][0]
        bad={'ref':'u1','dimension':'diagnosis','fields':{'name':'肺癌'}}
        out=f.advance(work,{},'v',{},lambda *args: ({'facts':[bad],'no_fact':[],'needs_review':[],'failed':[]},META),_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(out['status'],'failed'); self.assertFalse(out.get('retryable'))

class AdditionalFactsTests(unittest.TestCase):
    def table(self,lines):
        u=unit(); u.update(unit_type='table',table_rows=[[{'text':c,'col_span':1,'row_span':1} for c in r] for r in lines],
                          full_text='\n'.join(' '.join(r) for r in lines))
        return f.build_work(snapshot([u]))

    def test_pasted_reports_split_and_do_not_borrow_values(self):
        jobs=self.table([['项目','结果','单位'],['报告编号：A 报告时间：2024-01-01'],['钠','1.2','mmol/L'],
                        ['报告编号：B 报告时间：2024-01-02'],['钠','3.4','mmol/L']])
        def recorded(task,context,*args):
            if task==f.FACT_MAP_TASK: return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1,'unit':2}}]},META
            return no_fact(context)
        result=f.advance(jobs[0],{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'],'complete',result['outcomes'])
        self.assertEqual([x['fields']['report_id'] for x in result['facts']],['A','B'])
        self.assertNotEqual(result['facts'][0]['report_group'],result['facts'][1]['report_group'])
        a=jobs[0]['atoms'][4]
        c=dict(atom_id=a['atom_id'],unit_id='u',page_no=1,row_no=4,dimension='lab_result',
               excerpt=a['source_text'],fields={'name':'钠','result':'1.2'},field_spans={'name':'钠','result':'1.2'})
        with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'): f.validate_fact(c,a)

    def test_wide_vitals_header_constants_and_unclear_combination(self):
        jobs=self.table([['时间','体温','心率'],['2024-01-02','37.0','80']])
        recorded=lambda *args: ({'series':[{'dimension':'vital_sign','columns':{'time':0,'value':1},'constants':{'name':'体温'}},
                                          {'dimension':'vital_sign','columns':{'time':0,'value':2},'constants':{'name':'心率'}}]},META)
        result=f.advance(jobs[0],{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual([x['fields']['value'] for x in result['facts']],['37.0','80'])
        self.assertEqual(result['facts'][0]['time_precision']['time'],'date')
        jobs=self.table([['医嘱','组合'],['药A','┐'],['药B','┘'],['药C','┐']])
        recorded=lambda *args: ({'series':[{'dimension':'medication_order','columns':{'name':0,'combination':1}}]},META)
        result=f.advance(jobs[0],{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['facts'][0]['combination_group'],result['facts'][1]['combination_group'])
        self.assertTrue(result['facts'][2]['combination_unclear'])
        self.assertEqual(result['facts'][2]['quality'],'needs_review')

    def test_dates_unknown_do_not_fill_and_schema_rejects_execution(self):
        normalized,precision=f.normalize({'time':'01-02 12:30','report_time':'2024-01','date':'2024-02-29','value':'未测'})
        self.assertNotIn('time',normalized); self.assertNotIn('value',normalized)
        self.assertEqual(precision,{'time':'unknown','report_time':'month','date':'date'})
        a=f.build_work(snapshot([unit('药A 已执行')]))[0]['atoms'][0]
        c=candidate(a); c.update(dimension='medication_order',excerpt=a['text'],fields={'name':'药A','execution_status':'已执行'},field_spans={'name':'药A','execution_status':'已执行'})
        with self.assertRaisesRegex(ValueError,'FACT_SCHEMA_INVALID'): f.validate_fact(c,a)

class ModelRouteTests(unittest.TestCase):
    def test_fact_tasks_always_disable_thinking_without_settings_lookup(self):
        from app.services.system_settings_service import get_effective_qwen36_thinking_mode
        from unittest.mock import patch
        with patch('app.services.system_settings_service.get_conn',side_effect=AssertionError('must not use defaults')):
            for task in (f.FACT_MAP_TASK,f.FACT_EXTRACT_TASK):
                self.assertEqual(get_effective_qwen36_thinking_mode(settings=None,task_name=task),('disabled','patient_record_required'))

class CompleteCoverageTests(unittest.TestCase):
    def test_unmapped_column_is_not_silently_ignored(self):
        work=AdditionalFactsTests().table([['项目','结果','备注'],['钠','1.2','另有诊断']])[0]
        def recorded(task,context,*args):
            if task==f.FACT_MAP_TASK: return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1}}]},META
            return no_fact(context)
        result=f.advance(work,{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['outcomes'][1]['reason_code'],'TABLE_MAPPING_INVALID')

    def test_rule_numbers_survive_semantic_supplement_and_header_span(self):
        work=AdditionalFactsTests().table([['项目','结果','护理观察'],['钠','001.20','诊断：肺炎']])[0]
        def recorded(task,context,*args):
            if task==f.FACT_MAP_TASK:
                return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1}}],'semantic_columns':[2]},META
            a=context['units'][0]
            self.assertEqual(a['text'],'诊断：肺炎')
            c={'ref':a['ref'],'dimension':'diagnosis','fields':{'name':'肺炎'}}
            return {'facts':[c],'no_fact':[],'needs_review':[],'failed':[]},META
        result=f.advance(work,{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'],'complete',result['outcomes'])
        self.assertEqual([x['dimension'] for x in result['facts']],['lab_result','diagnosis'])
        self.assertEqual(result['facts'][0]['fields']['result'],'001.20')

    def test_supplement_outside_semantic_columns_drops_only_that_fact(self):
        work=AdditionalFactsTests().table([['项目','结果','护理观察'],['钠','001.20','诊断：肺炎']])[0]
        def recorded(task,context,*args):
            if task==f.FACT_MAP_TASK:
                return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1}}],'semantic_columns':[2]},META
            a=context['units'][0]
            # The supplement copies a number from a rule column: reject it, keep the rule fact.
            c={'ref':a['ref'],'dimension':'lab_result','fields':{'name':'钠','result':'001.20'}}
            return {'facts':[c],'no_fact':[],'needs_review':[],'failed':[]},META
        result=f.advance(work,{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual([x['fields'].get('result') for x in result['facts']],['001.20'])
        row=[o for o in result['outcomes'] if o['row_no']==1][0]
        self.assertEqual(row['status'],'needs_review')

    def test_missing_and_duplicate_final_receipts_fail_publication_coverage(self):
        work=f.build_work(snapshot([unit()]))
        with self.assertRaisesRegex(ValueError,'COVERAGE_INVALID'): f.coverage(work,[{'outcomes':[]}])
        a=work[0]['atoms'][0]
        o={k:a[k] for k in ('atom_id','unit_id','page_no','row_no')}; o['status']='no_fact'
        with self.assertRaisesRegex(ValueError,'COVERAGE_INVALID'): f.coverage(work,[{'outcomes':[o,o]}])

class ReportFooterTests(unittest.TestCase):
    def test_report_footer_time_is_bound_to_preceding_rows(self):
        work=AdditionalFactsTests().table([['项目','结果','单位'],['报告编号：A'],['钠','1.2','mmol/L'],['报告时间：2024-01-01']])[0]
        def recorded(task,context,*args):
            if task==f.FACT_MAP_TASK: return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1,'unit':2}}]},META
            return no_fact(context)
        result=f.advance(work,{},'v',{},recorded,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['facts'][0]['fields']['report_time'],'2024-01-01')

class HeaderSafetyTests(unittest.TestCase):
    def test_labeled_diagnosis_values_are_not_discarded_as_a_header(self):
        work=AdditionalFactsTests().table([['出院诊断：肺炎','疾病编码：J18']])[0]
        self.assertEqual(work['kind'],'text')
        self.assertFalse(work['atoms'][0]['header_no_fact'])


class RealRunFindingsTests(unittest.TestCase):
    """Patterns seen in the first real qwen3.8-27b run (2026-09-27)."""

    def run_extract(self, units, response):
        work=f.build_work(snapshot(units))[0]
        out=f.advance(work,{},'v',{},lambda task,context,*args: (response(context),META),_task=f.FACT_EXTRACT_TASK)
        return out, {a['unit_id']:a for a in work['atoms']}

    def test_basic_info_label_from_separate_block_is_confirmed(self):
        # Electronic forms keep the label and value in separate text blocks.
        units=[{**unit('病案号'),'unit_id':'label'},{**unit('590905'),'unit_id':'value','order_index':1}]
        out,_=self.run_extract(units,lambda c: {'facts':[{'ref':'u2','dimension':'basic_info',
            'fields':{'name':'病案号','value':'590905'}}],'no_fact':['u1'],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertEqual(out['facts'][0]['quality'],'confirmed')

    def test_model_chosen_basic_info_label_keeps_value_but_needs_review(self):
        out,_=self.run_extract([unit('山东省住院病案首页')],lambda c: {'facts':[{'ref':'u1','dimension':'basic_info',
            'fields':{'name':'病案类型','value':'山东省住院病案首页'}}],
            'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertEqual(out['facts'][0]['quality'],'needs_review')

    def test_label_leniency_never_applies_to_values_or_numeric_labels(self):
        for fields in ({'name':'病案号','value':'590906'},{'name':'编号590905','value':'590905'}):
            out,_=self.run_extract([unit('590905')],lambda c,fields=fields: {'facts':[{'ref':'u1','dimension':'basic_info',
                'fields':fields}],'no_fact':[],'needs_review':[],'failed':[]})
            self.assertEqual(out['status'],'failed'); self.assertEqual(out['facts'],[])
        out,_=self.run_extract([unit('血红蛋白 102')],lambda c: {'facts':[{'ref':'u1','dimension':'lab_result',
            'fields':{'name':'血红蛋白浓度','result':'102'}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'failed')

    def test_diagnosis_category_is_a_classification_not_a_transcription(self):
        def reply(category):
            return lambda c: {'facts':[{'ref':'u1','dimension':'diagnosis',
                'fields':{'name':'右侧肺炎','code':'J18.900','category':category}}],'no_fact':[],'needs_review':[],'failed':[]}
        out,_=self.run_extract([unit('右侧肺炎 J18.900 2')],reply('出院诊断'))
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertEqual(out['facts'][0]['fields']['category'],'出院'); self.assertEqual(out['facts'][0]['quality'],'confirmed')
        # "2" is an admission-condition code, not a category: keep the diagnosis, drop the bad label, ask for review.
        out,_=self.run_extract([unit('右侧肺炎 J18.900 2')],reply('2'))
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertNotIn('category',out['facts'][0]['fields']); self.assertEqual(out['facts'][0]['quality'],'needs_review')

    def test_contradictory_ref_fails_alone_not_the_whole_call(self):
        units=[{**unit('诊断：肺炎'),'unit_id':'a'},{**unit('签名'),'unit_id':'b','order_index':1},
               {**unit('签名2'),'unit_id':'c','order_index':2}]
        out,by_unit=self.run_extract(units,lambda c: {'facts':[{'ref':'u1','dimension':'diagnosis',
            'fields':{'name':'肺炎'}},{'ref':'u9','dimension':'diagnosis','fields':{'name':'x'}}],
            'no_fact':['u1','u2','u3','u3'],'needs_review':[],'failed':[]})
        status={o['unit_id']:(o['status'],o['reason_code']) for o in out['outcomes']}
        self.assertEqual(status['a'],('failed','COVERAGE_INVALID'))
        self.assertEqual(status['b'],('no_fact',None)); self.assertEqual(status['c'],('no_fact',None))
        self.assertEqual(out['facts'],[])

    def test_one_invalid_fact_does_not_discard_the_units_verified_facts(self):
        out,_=self.run_extract([unit('联系人:翟春晖 编码员:')],lambda c: {'facts':[
            {'ref':'u1','dimension':'basic_info','fields':{'name':'联系人','value':'翟春晖'}},
            {'ref':'u1','dimension':'basic_info','fields':{'name':'编码员','value':'王五'}}],
            'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(len(out['facts']),1); self.assertEqual(out['facts'][0]['fields']['value'],'翟春晖')
        self.assertEqual(out['facts'][0]['quality'],'needs_review')
        self.assertEqual([(o['status'],o['reason_code']) for o in out['outcomes']],[('needs_review','FIELD_NOT_IN_EXCERPT')])

    def test_all_invalid_facts_still_fail_the_unit(self):
        out,_=self.run_extract([unit('诊断：肺炎')],lambda c: {'facts':[{'ref':'u1','dimension':'diagnosis',
            'fields':{'name':'肺癌'}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual([(o['status'],o['reason_code']) for o in out['outcomes']],[('failed','FIELD_NOT_IN_EXCERPT')])

    def test_diagnosis_assertion_outside_the_list_is_dropped_for_review(self):
        out,_=self.run_extract([unit('病理诊断:小细胞癌')],lambda c: {'facts':[{'ref':'u1','dimension':'diagnosis',
            'fields':{'name':'小细胞癌','assertion':'病理诊断'}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertNotIn('assertion',out['facts'][0]['fields']); self.assertEqual(out['facts'][0]['quality'],'needs_review')

    def test_malformed_output_splits_like_truncation(self):
        units=[{**unit('诊断：肺炎'),'unit_id':'a'},{**unit('签名'),'unit_id':'b','order_index':1}]
        calls=[]
        def reply(c):
            calls.append(len(c['units']))
            if len(c['units'])>1: return {'facts':'[{"ref": "u1", "dimension": "diagnosis"}, {"ref"','no_fact':[],'needs_review':[],'failed':[]}
            return {'facts':[],'no_fact':[c['units'][0]['ref']],'needs_review':[],'failed':[]}
        out,_=self.run_extract(units,reply)
        self.assertEqual(calls,[2,1,1]); self.assertEqual(out['status'],'complete',out['outcomes'])

    def test_section_heading_names_come_from_nearby_lines(self):
        units=[{**unit('超声：'),'unit_id':'h'},{**unit('探及蜂窝样无回声'),'unit_id':'b','order_index':1}]
        out,_=self.run_extract(units,lambda c: {'facts':[{'ref':'u2','dimension':'exam_report',
            'fields':{'name':'超声','findings':'探及蜂窝样无回声'}}],'no_fact':['u1'],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes']); self.assertEqual(out['facts'][0]['quality'],'confirmed')

    def test_unverifiable_secondary_field_is_dropped_but_core_field_is_not(self):
        out,_=self.run_extract([unit('给予卢比替定化疗')],lambda c: {'facts':[{'ref':'u1','dimension':'medication_order',
            'fields':{'name':'卢比替定','start_time':'2024-02-09'}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes'])
        self.assertEqual(out['facts'][0]['fields'],{'name':'卢比替定'}); self.assertEqual(out['facts'][0]['quality'],'needs_review')
        out,_=self.run_extract([unit('给予卢比替定化疗')],lambda c: {'facts':[{'ref':'u1','dimension':'medication_order',
            'fields':{'name':'曲拉西利'}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'failed')

    def test_empty_placeholder_is_no_fact_not_a_failure(self):
        out,_=self.run_extract([unit('姓名：')],lambda c: {'facts':[{'ref':'u1','dimension':'basic_info',
            'fields':{'name':'姓名','value':''}}],'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual([(o['status'],o['reason_code']) for o in out['outcomes']],[('no_fact',None)])

    def test_model_nulls_do_not_crash_enrichment(self):
        # Real run: semantic lab facts arrive with explicit null fields.
        out,_=self.run_extract([unit('钠 1.2 mmol/L')],lambda c: {'facts':[{'ref':'u1','dimension':'lab_result',
            'fields':{'name':'钠','result':'1.2','unit':None,'reference_range':None}}],
            'no_fact':[],'needs_review':[],'failed':[]})
        self.assertEqual(out['status'],'complete',out['outcomes']); self.assertEqual(out['facts'][0]['fields']['result'],'1.2')

    def test_order_sheet_classification_constant_and_duplicate_series(self):
        # Real s1 long-term order sheet header; 长期 comes from the document type, not the header.
        header=['起始 日期',' 时间',' 医嘱内容',' 医师\n签名',' 护士\n签名','停止 日期',' 时间',' 医师\n签名',' 护士\n签名']
        series={'dimension':'medication_order','columns':{'name':2,'start_time':[0,1],'stop_time':[5,6]},'constants':{'order_type':'长期'}}
        mapping={'series':[series,series],'ignored_columns':[],'semantic_columns':[3,4,7,8]}
        self.assertTrue(f._mapping_valid({**mapping,'series':[series]},header))
        bad={**series,'constants':{'order_type':'主要药物'}}
        self.assertFalse(f._mapping_valid({**mapping,'series':[bad]},header))
        rows=[[c.strip() for c in header],['2026-02-24','11:39','普通饮食','甲','乙','2026-02-26','11:15','甲','乙']]
        work=AdditionalFactsTests().table(rows)[0]
        out=f.advance(work,{},'v',{},lambda task,context,*a: (mapping,META) if task==f.FACT_MAP_TASK else
                      ({'facts':[],'no_fact':[u['ref'] for u in context['units']],'needs_review':[],'failed':[]},META),_task=f.FACT_EXTRACT_TASK)
        orders=[x for x in out['facts'] if x['dimension']=='medication_order']
        self.assertEqual(len(orders),1,out['outcomes'])
        self.assertEqual(orders[0]['fields']['order_type'],'长期'); self.assertEqual(orders[0]['quality'],'confirmed')


class VocabularyS3Facts(unittest.TestCase):
    def test_multiple_written_frequencies_do_not_grant_final_token_semantics(self):
        from tests.support.vocabulary_s3 import orders, replay
        work, results, rows = replay(orders([['09:00', '甲药 bid qd']]))
        fact = rows[0]
        self.assertEqual(fact['fields']['frequency'], 'qd')
        self.assertEqual(fact['terminology']['frequency']['status'], 'ambiguous')
        self.assertIsNone(fact['terminology']['frequency']['timing'])
        self.assertTrue(any(c['raw_text'] == '甲药 bid qd' for c in fact['raw_cells']))
        self.assertEqual(f.coverage(work, results)['uncovered'], 0)
        atoms = {a['atom_id']: a for w in work for a in w['atoms']}
        self.assertEqual(f.revalidate_stored_fact(fact, atoms), fact)

    def test_new_terms_keep_physical_spans_and_revalidate_host_semantics(self):
        from tests.support.vocabulary_s3 import orders, replay
        work, results, rows = replay(orders())
        self.assertEqual(len(rows), 1)
        fact = rows[0]; atoms = {a['atom_id']: a for w in work for a in w['atoms']}
        self.assertEqual(fact['fields'], {'name': '甲药', 'dose': '20', 'unit': 'mg', 'frequency': '每日两次', 'route': 'ivgtt', 'start_time': '09:00', 'order_type': '临时'})
        self.assertEqual(fact['terminology']['frequency']['concept_id'], 'bid')
        self.assertEqual(fact['terminology']['route']['concept_id'], 'iv_drip')
        self.assertTrue(any(c['raw_text'] == '甲药 20mg 每日两次 ivgtt' and c['column'] == 1 for c in fact['raw_cells']))
        self.assertEqual(f.coverage(work, results)['uncovered'], 0)
        self.assertEqual(f.revalidate_stored_fact(fact, atoms), fact)
        forged = copy.deepcopy(fact); forged['terminology']['frequency']['timing']['count'] = '999'
        self.assertEqual(f.revalidate_stored_fact(forged, atoms)['terminology']['frequency']['timing']['count'], '2')
        for key, value in [('unit_id', 'forged'), ('excerpt', '不存在的证据')]:
            forged = copy.deepcopy(fact); forged['source'][key] = value
            with self.assertRaises(ValueError): f.revalidate_stored_fact(forged, atoms)

    def test_unknown_raw_cell_survives_destructive_route_split(self):
        from tests.support.vocabulary_s3 import orders, replay
        s = orders(); s['units'][0]['table_ref']['raw_structure']['rows'] = [
            ['起始年月日时分','医嘱内容','医嘱内容','医师签名','护士签名','停止年月日时分','医师签名','护士签名'],
            ['09:00','甲药 20mg','bid 神秘余文 ivgtt','','','','','']]
        work, results, rows = replay(s)
        self.assertEqual(len(rows), 1)
        fact = rows[0]
        self.assertEqual(fact['fields']['route'], 'bid 神秘余文 ivgtt')
        self.assertEqual(fact['terminology']['route']['status'], 'unknown')
        self.assertEqual(fact['terminology']['frequency']['status'], 'unknown')
        self.assertTrue(any(c['raw_text'] == 'bid 神秘余文 ivgtt' and c['column'] == 2 for c in fact['raw_cells']))
        self.assertEqual(f.coverage(work, results)['uncovered'], 0)

    def test_model_cannot_supply_terminology_or_normalized_concept(self):
        from tests.support.vocabulary_s3 import orders, replay
        work, _, rows = replay(orders())
        fact = rows[0]; atom = next(a for w in work for a in w['atoms'] if a['atom_id'] == fact['atom_id'])
        c = {k: fact[k] for k in ('dimension', 'fields', 'normalized', 'field_columns')}
        c.update({k: fact['source'][k] for k in ('atom_id', 'unit_id', 'page_no', 'row_no', 'excerpt', 'field_spans')})
        with self.assertRaisesRegex(ValueError, 'FACT_SCHEMA_INVALID'):
            f.validate_fact({**c, 'terminology': fact['terminology']}, atom)
        with self.assertRaisesRegex(ValueError, 'NORMALIZATION_INVALID'):
            f.validate_fact({**c, 'normalized': {'route': 'iv_drip'}}, atom)

    def test_cross_cell_written_fragments_cannot_mint_semantic_match(self):
        from tests.support.vocabulary_s3 import orders
        s=orders();s['units'][0]['table_ref']['raw_structure']['rows']=[
            ['年月日时分','医嘱内容','医师签名','护士签名'],['09:00','甲药','iv','drip']]
        work=f.build_work(s);atom=next(a for w in work for a in w['atoms'] if a['row_no']==1)
        c=dict(atom_id=atom['atom_id'],unit_id=atom['unit_id'],page_no=atom['page_no'],row_no=1,
            dimension='medication_order',fields={'name':'甲药','route':'iv drip'},
            excerpt=atom['text'],field_spans={'name':'甲药','route':'iv drip'})
        fact=f.validate_fact(c,atom)
        self.assertEqual(fact['terminology']['route']['status'],'unknown')
        self.assertEqual(fact['terminology']['route']['reason'],'term_not_in_single_source_cell')
