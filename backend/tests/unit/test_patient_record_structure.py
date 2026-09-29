"""M3 contracts: deterministic semantic double, real M2 replay, no remote calls."""
from tests.support import test_env  # noqa: F401
import copy
import json
import re
import unittest
from unittest.mock import patch
from dataclasses import asdict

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
        return {'document_type':category}, {'llm_mode':'remote_exact','model_name':s.MODEL}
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
    return {'decisions':result}, {'llm_mode':'remote_exact','model_name':s.MODEL}


def segment(units):
    state = s.initial_state(units, {})
    while not state.get('complete'):
        state = s.advance(state, units, 'test', {}, semantic_double)
    return state


class StructureTests(unittest.TestCase):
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
                return {'decisions':[{'unit_id':c['unit_id'],'decision':'uncertain'} for c in context['candidates']]}, {'llm_mode':'remote_exact','model_name':s.MODEL}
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

    def test_reject_model_mock_fallback_wrong_model_and_bad_membership(self):
        for meta in ({'llm_mode':'mock'}, {'llm_mode':'remote_exact','remote_error':'bad'},
                     {'llm_mode':'remote_exact','model_name':'other'},
                     {'llm_mode':'remote_exact','model_name':s.MODEL,'tool_calls':[{'name':'schema_fallback'}]}):
            with self.assertRaises(ValueError): s.validate_meta(meta)
        units=[unit(0,'入院记录'),unit(1,'正文'*30),unit(2,'出院记录'),unit(3,'正文'*30)]
        with self.assertRaises(ValueError):
            s.advance(s.initial_state(units,{}),units,'test',{},lambda *a: ({'decisions':[]},{'llm_mode':'remote_exact','model_name':s.MODEL}))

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
        with patch.object(m,'fetch_all',return_value=[]):
            with self.assertRaisesRegex(ValueError,'PATIENT_RECORD_QWEN_NOT_REGISTERED'):
                m.ensure_patient_record_task_routes(object())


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
