"""M3 contracts: deterministic semantic double, real M2 replay, no remote calls."""
from tests.support import test_env  # noqa: F401
import copy
import json
import re
import unittest
from unittest.mock import patch
from dataclasses import asdict
from pydantic import ValidationError

from app.services import patient_record_structure as s
from app.services.patient_record_processing import content_units
from tests.unit import test_patient_record_pages as page_tests


def unit(uid, text, page=1, kind='paragraph'):
    return dict(unit_id=str(uid), full_text=text, page_no=page, order_index=int(uid),
                unit_type=kind, content={'type':'title' if len(text)<24 else 'text'},
                coordinates={}, source={'collection':'blocks','method':'ocr'},
                quality={}, usage_restrictions=[])


def semantic_double(task, context, schema, version_id, policy):
    """Uses only local title/layout/continuation signals, no sample IDs or page answers."""
    if task == s.TYPE_TASK:
        text=' '.join(u['text'] for u in context['units'])
        category='护理记录' if any(t in text for t in ('护理记录','护理措施','护士签名')) else '未识别'
        return {'document_type':category}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
    units = {u['unit_id']:u for u in context['units']}
    result = []
    for c in context['candidates']:
        current = units[c['unit_id']]
        prior = [u for u in context['units'] if u['index'] < current['index']]
        text = re.sub(r'\s+', '', current['text'])
        nursing = any('护理' in u['text'] or '护士签名' in u['text'] for u in prior)
        if ('护理' in text or '护士签名' in text) and nursing:
            decision = 'continue'
        elif ('护理措施' in text or '护士签名' in text) and not nursing:
            decision = 'new'
        elif 'continuation' in c['signals']:
            decision = 'continue'
        elif 'heading' in c['signals']:
            decision = 'new'
        elif 'page_start' in c['signals']:
            decision = 'continue' if nursing else 'uncertain'
        else:
            decision = 'continue'
        result.append({'unit_id':c['unit_id'], 'decision':decision})
    return {'decisions':result}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}


def segment(units):
    state = s.initial_state(units, {})
    while not state.get('complete'):
        state = s.advance(state, units, 'test', {}, semantic_double)
    return state


class StructureTests(unittest.TestCase):
    def test_ocr_title_merged_with_ward_identity_still_starts_order_document(self):
        for title,category in [('长期医嘱单','医嘱单（长期）'),('临时医嘱单','医嘱单（临时）'),('护理记录单','护理记录')]:
            for suffix in [' 病区:某护理单元\n000123', ' 科室：某科 姓名：某人', ' 住院号：123']:
                with self.subTest(title=title,suffix=suffix):
                    u=unit(1,title+suffix)
                    self.assertEqual(s.title_text(u),title)
                    self.assertEqual(s.rule_type([u]),category)
        # Narrative mentions cannot become titles or override a true scale.
        self.assertEqual(s.title_text(unit(1,'建议核对长期医嘱单 病区：某区')),'')
        self.assertEqual(s.rule_type([unit(1,'跌倒风险评估表')]),'评估量表')
        # A ward/department word in a real title is not an identity suffix.
        for title in ('病区护理记录单','科室护理记录单'):
            self.assertEqual(s.title_text(unit(1,title)),title)
            self.assertEqual(s.rule_type([unit(1,title)]),'护理记录')

    def test_unknown_between_known_and_same_page_reports(self):
        units = [unit(0,'入院记录'),unit(1,'正文'*30),unit(2,'未知表单'),unit(3,'内容'*30),
                 unit(4,'出院记录'),unit(5,'正文'*30)]
        result = segment(units)
        self.assertEqual([n['document_type'] for n in result['nodes']],['入院记录','未识别','出院记录'])
        self.assertEqual(result['coverage']['uncovered'],0)
        reports = segment([unit(0,'检验报告'),unit(1,'结果'*30),unit(2,'检验报告'),unit(3,'结果'*30)])
        self.assertEqual(len(reports['nodes']),2)

    def test_nursing_continuation_does_not_swallow_next_form(self):
        result=segment([unit(0,'护理记录'),unit(1,'护理措施 护士签名 '*12),
                        unit(2,'护理记录',2),unit(3,'护理措施 护士签名 '*12,2),
                        unit(4,'费用清单',3),unit(5,'项目 数量 金额 '*12,3)])
        self.assertEqual([n['document_type'] for n in result['nodes']],['护理记录','费用清单'])
        self.assertEqual(result['nodes'][0]['end_page'],2)

    def test_uncertain_is_independent_and_types_cannot_change_boundaries(self):
        units = [unit(0,'入院记录'),unit(1,'正文'*30),unit(2,'未知表单',2),unit(3,'内容'*30,2)]
        state=s.initial_state(units,{})
        def uncertain(task,context,*args):
            if task==s.BOUNDARY_TASK:
                return {'decisions':[{'unit_id':c['unit_id'],'decision':'uncertain'} for c in context['candidates']]}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
            return semantic_double(task,context,*args)
        while not state.get('complete'): state=s.advance(state,units,'test',{},uncertain)
        self.assertEqual(len(state['nodes']),2)
        self.assertEqual(state['nodes'][1]['boundary_status'],'待核对')
        self.assertEqual(state['nodes'][1]['start_unit_id'],'2')

    def test_sparse_windows_overlap_context_and_resume(self):
        units = [unit(i,'独立报告单' if i%5==0 else '内容'*30,page=i//5+1) for i in range(95)]
        state = s.initial_state(units,{})
        judged=[]
        def call(task,context,*args):
            if task==s.BOUNDARY_TASK:
                self.assertLessEqual(len(context['units']),8*(2*s.OVERLAP+1))
                for c in context['candidates']:
                    i=next(u['index'] for u in context['units'] if u['unit_id']==c['unit_id'])
                    indices={u['index'] for u in context['units']}
                    self.assertTrue(set(range(max(0,i-s.OVERLAP),min(len(units),i+s.OVERLAP+1)))<=indices)
                    judged.append(c['unit_id'])
            return semantic_double(task,context,*args)
        state=s.advance(state,units,'test',{},call)
        checkpoint=json.loads(json.dumps(state))
        while not checkpoint.get('complete'): checkpoint=s.advance(checkpoint,units,'test',{},call)
        self.assertEqual(len(judged),18)
        self.assertEqual(len(set(judged)),18)
        self.assertEqual(checkpoint,segment(units))
        self.assertEqual(checkpoint['coverage']['covered'],95)

    def test_reject_model_mock_fallback_and_wrong_model(self):
        for meta in ({'llm_mode':'mock'}, {'llm_mode':'remote_exact','remote_error':'bad'},
                     {'llm_mode':'remote_exact','model_name':'other'},
                     {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b','tool_calls':[{'name':'schema_fallback'}]}):
            with self.assertRaises(ValueError): s.validate_meta(meta)

    def test_type_spelling_normalized_before_list_check(self):
        for raw,expected in (('告知書','告知书'),(' 醫囑單(長期) ','医嘱单（长期）'),('未識別','未识别')):
            self.assertEqual(s.DocumentType.model_validate({'document_type':raw}).document_type,expected)
        with self.assertRaises(ValidationError): s.DocumentType.model_validate({'document_type':'清单外类型'})
        units=[unit(0,'未知表单'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2)]
        calls=[]
        def model(task,context,*args):
            if task!=s.TYPE_TASK: return semantic_double(task,context,*args)
            calls.append(task)
            return {'document_type':'告知書'}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},model)
        self.assertEqual(len(calls),1)
        self.assertEqual((state['nodes'][0]['document_type'],state['nodes'][0]['type_status']),('告知书','确定'))
        self.assertEqual(state['type_invalid_outputs'],[])

    def test_type_schema_and_single_retry(self):
        self.assertEqual(s.DocumentType.model_json_schema()['properties']['document_type']['enum'],list(s.TYPES))
        units=[unit(0,'未知表单'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2)]
        calls=[]
        def model(task,context,*args):
            if task!=s.TYPE_TASK: return semantic_double(task,context,*args)
            calls.append(task)
            return {'document_type':'清单外类型' if len(calls)==1 else '其他文书'}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},model)
        self.assertEqual(len(calls),2)
        self.assertEqual([n['document_type'] for n in state['nodes']],['其他文书','入院记录'])
        self.assertEqual(state['nodes'][0]['type_status'],'确定')
        self.assertEqual(state['nodes'][0]['type_source'],'model')
        self.assertEqual(state['type_invalid_outputs'],[{'document_index':0,'raw_type':'清单外类型'}])

    def test_type_double_invalid_degrades_without_losing_other_documents(self):
        units=[unit(0,'未知表单'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2)]
        calls=[]
        def model(task,context,*args):
            if task!=s.TYPE_TASK: return semantic_double(task,context,*args)
            calls.append(task)
            return {'document_type':'超出类型清单'*10}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},model)
        self.assertEqual(len(calls),2)
        self.assertEqual([n['document_type'] for n in state['nodes']],['未识别','入院记录'])
        self.assertEqual((state['nodes'][0]['type_source'],state['nodes'][0]['type_status']),('model_degraded','待核对'))
        self.assertEqual(len(state['type_invalid_outputs']),2)
        self.assertTrue(all(len(item['raw_type'])==40 for item in state['type_invalid_outputs']))
        self.assertTrue(state['complete'])

    def test_type_validation_error_from_model_degrades(self):
        units=[unit(0,'未知表单'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2)]
        calls=[]
        def model(task,context,*args):
            if task!=s.TYPE_TASK: return semantic_double(task,context,*args)
            calls.append(task)
            s.DocumentType.model_validate({'document_type':'模型原值'})
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},model)
        self.assertEqual(len(calls),2)
        self.assertEqual(state['nodes'][0]['document_type'],'未识别')
        self.assertEqual(state['nodes'][0]['type_status'],'待核对')
        self.assertEqual(state['nodes'][1]['document_type'],'入院记录')
        self.assertEqual(state['type_invalid_outputs'],[{'document_index':0,'raw_type':'模型原值'}]*2)

    def test_old_state_without_degrade_keys_resumes_at_type_stage(self):
        units=[unit(0,'未知表单'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2)]
        def model(task,context,*args):
            if task!=s.TYPE_TASK: return semantic_double(task,context,*args)
            return {'document_type':'清单外类型'}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
        state=s.initial_state(units,{})
        while state['nodes'] is None: state=s.advance(state,units,'test',{},model)
        for key in ('boundary_degraded_count','type_invalid_outputs'): state.pop(key)
        while not state.get('complete'): state=s.advance(state,units,'test',{},model)
        self.assertEqual(state['ruleset'],s.RULESET)
        self.assertEqual(state['nodes'][0]['document_type'],'未识别')
        self.assertEqual(len(state['type_invalid_outputs']),2)

    def test_boundary_missing_extra_duplicate_degrade(self):
        units=[unit(0,'病案首页'),unit(1,'正文'*30),unit(2,'入院记录',2),unit(3,'正文'*30,2),
               unit(4,'出院记录',3),unit(5,'正文'*30,3)]
        for kind in ('missing','extra','duplicate'):
            with self.subTest(kind=kind):
                calls=[]
                def model(task,context,*args):
                    if task!=s.BOUNDARY_TASK: return semantic_double(task,context,*args)
                    calls.append(task)
                    ids=[c['unit_id'] for c in context['candidates']]
                    decisions=[{'unit_id':uid,'decision':'new'} for uid in ids]
                    if kind=='missing': decisions=decisions[1:]
                    if kind=='extra': decisions.append({'unit_id':'unknown','decision':'new'})
                    if kind=='duplicate': decisions.insert(1,{'unit_id':ids[0],'decision':'continue'})
                    return {'decisions':decisions}, {'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
                state=s.initial_state(units,{})
                while not state.get('complete'): state=s.advance(state,units,'test',{},model)
                self.assertEqual(len(calls),2)
                self.assertEqual(state['boundary_degraded_count'],1)
                self.assertEqual(state['decisions']['2'],'uncertain' if kind=='missing' else 'new')
                self.assertNotIn('unknown',state['decisions'])
                self.assertEqual(len(state['nodes']),3)
                self.assertEqual(state['nodes'][1]['boundary_status'],'待核对' if kind=='missing' else '确定')
                self.assertTrue(state['complete'])

    def test_local_role_consistency_still_fatal(self):
        units=[unit(0,'入院记录'),unit(1,'正文'*30)]
        state=s.initial_state(units,{'0':{'role':'page_header','page_no':1}})
        with self.assertRaisesRegex(ValueError,'STRUCTURE_ROLE_INVALID'):
            while not state.get('complete'): state=s.advance(state,units,'test',{},semantic_double)

    def test_coverage_rejects_overlap_gap_and_wrong_order(self):
        units=[unit(0,'入院记录'),unit(1,'正文'*30),unit(2,'出院记录')]
        result=segment(units)
        for change in ('gap','overlap','order'):
            nodes=copy.deepcopy(result['nodes'])
            if change=='gap': nodes[0]['unit_ids'].pop()
            if change=='overlap': nodes[1]['unit_ids'].insert(0,'1')
            if change=='order': nodes.reverse()
            with self.assertRaises(ValueError): s.validate_coverage(units,{},nodes)

    def test_heading_rules_do_not_classify_narrative_and_page_one_is_not_continuation(self):
        body=unit(0,'患者需签署麻醉知情同意书')
        body['content']['type']='paragraph'
        self.assertIsNone(s.rule_type([body]))
        self.assertNotIn('continuation',s.signals([unit(0,'第 1 页')],0))
        self.assertIn('continuation',s.signals([unit(0,'第 2 页')],0))

    def test_missing_route_fails_closed(self):
        from app.services import patient_record_models as m
        from app.services import llm_registry_service as registry
        with patch.object(m,'fetch_one',return_value=None), patch.object(registry,'fetch_all',return_value=[]), \
                patch.object(registry,'seed_task_route_if_missing') as seed:
            with self.assertRaisesRegex(ValueError,'PATIENT_RECORD_DEFAULT_CHAT_MODEL_NOT_REGISTERED'):
                m.ensure_patient_record_task_routes(object())
            seed.assert_not_called()


class RealReplayStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        page_tests.PatientRecordPagesTests.setUpClass()
        cls.samples=page_tests.PatientRecordPagesTests.results

    def test_all_real_content_covered_once_in_order(self):
        for number, result in self.samples.items():
            with self.subTest(sample=number):
                units,roles=s.reading_input([(asdict(p),content_units(p)) for p in result.pages])
                state=s.initial_state(units,roles)
                while not state.get('complete'):
                    state=s.advance(state,units,'replay',{},semantic_double)
                self.assertEqual(state['coverage']['uncovered'],0)
                self.assertEqual(state['coverage']['overlaps'],0)
                self.assertEqual(state['coverage']['covered'],len(units))

    def test_real_nursing_56_through_114(self):
        result=self.samples[3]
        units,roles=s.reading_input([(asdict(p),content_units(p)) for p in result.pages if 56<=p.page_no<=114])
        state=s.initial_state(units,roles)
        while not state.get('complete'): state=s.advance(state,units,'replay',{},semantic_double)
        # Physical p56 is titled 住院病人体温记录单; do not swallow it into nursing.
        nursing=[n for n in state['nodes'] if n['document_type']=='护理记录']
        self.assertEqual(len(nursing),1)
        self.assertEqual((nursing[0]['start_page'],nursing[0]['end_page']),(57,114))
        self.assertEqual(state['nodes'][0]['document_type'],'体温单')
