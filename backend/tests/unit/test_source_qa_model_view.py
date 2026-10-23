import copy
import hashlib
import json
import unittest
from unittest.mock import patch
from app.services import source_qa_service as qa
from app.services.source_qa_model_view import VERSION, compact_payload, compact_source
from app.services.document_evidence_status_service import POLICY
from backend.tests.unit.test_source_qa_supplement_input_capacity import frozen, unit


class ModelViewTests(unittest.TestCase):
    def test_meaning_preserved_and_identity_only_removed_without_mutation(self):
        source = {'unit_ref': 'u', 'citation': 'S1', 'document_title': '指南', 'page_no': 3,
            'locator': 'table:t:row:r', 'text': '原文', 'document_version': {'parse_run_id': 'p'},
            'recognition_policy': POLICY, 'evidence_recognition': {'origin': 'program_recognized',
                'human_review': 'unknown', 'scope': {'cell_ids': ['c']},
                'issue_codes': ['header_binding_unconfirmed'], 'empty_cell_ids': ['c']},
            'table_semantics': {'relation_status': 'unconfirmed', 'display': {
                'target_row': {'row_id': 'r', 'cells': [{'label': '剂量', 'value': '未确认'}]},
                'whole_table_footnotes': ['仅适用于成人']}}}
        saved = copy.deepcopy(source)
        view = compact_source(source)
        for key in ('unit_ref','citation','document_title','page_no','locator','text'):
            self.assertEqual(view[key], source[key])
        self.assertEqual(view['table_semantics']['display']['whole_table_footnotes'], ['仅适用于成人'])
        self.assertEqual(view['table_semantics']['display']['target_row']['cells'], source['table_semantics']['display']['target_row']['cells'])
        self.assertEqual(view['evidence_recognition']['human_review'], 'unknown')
        self.assertEqual(view['evidence_recognition']['empty_cell_count'], 1)
        self.assertEqual(view['evidence_recognition']['issue_codes'], ['header_binding_unconfirmed'])
        self.assertNotIn('document_version', view)
        self.assertNotIn('scope', view['evidence_recognition'])
        self.assertEqual(source, saved)

    def test_policy_exactly_once_in_system_or_payload(self):
        payload = {'sources': [{'recognition_policy': POLICY, 'text':'原文'}] * 3, 'reading_scope': []}
        for system in ('', 'instructions\n' + POLICY):
            view = compact_payload(payload, system)
            self.assertEqual((system + json.dumps(view)).count(POLICY.replace('\n', '\\n')) if not system else system.count(POLICY), 1)
            self.assertTrue(all('recognition_policy' not in s for s in view['sources']))
        with self.assertRaises(ValueError):
            compact_payload({'sources':[{'recognition_policy':'changed'}], 'reading_scope':[]})

    def test_old_frozen_prompt_is_byte_identical_to_baseline_shape(self):
        f = frozen(); f.pop('model_view_policy'); f.pop('self_contained_policy'); f.pop('section_context_policy')
        sources = {}; qa.admit_units(f, sources, [unit(1, '原文')])
        traces = [{'reads':[{'document_id':'d', 'complete':False}]}]
        saved = copy.deepcopy((f, sources, traces))
        payload = {'question':f['question'], 'history_for_understanding_only':f['history'],
            'sources':qa.model_sources(sources, f['version']), 'can_lookup':True,
            'scope':'本次已读资料；未证明全文穷尽', 'reading_scope':[{'reads':traces[0]['reads']}], 'feedback':None}
        expected = [{'role':'system','content':qa.generation_system(f['version'], f.get('operation_notice_policy'),
            f.get('evidence_policy'),f.get('answer_fidelity_policy'),f.get('recognition_policy'))},
            {'role':'user','content':json.dumps(payload,ensure_ascii=False)}]
        actual, size = qa.generation_messages(f,sources,traces,None,True)
        encode = lambda x:json.dumps(x,ensure_ascii=False).encode()
        self.assertEqual(encode(actual), encode(expected))
        self.assertEqual(size, len(encode(expected)))
        self.assertEqual((f,sources,traces), saved)
        with patch('app.services.source_qa_model_view.compact_payload', side_effect=AssertionError('old policy must bypass')):
            qa.generation_messages(f,sources,traces,None,True)

    def test_new_freeze_selects_compact_projection(self):
        f=frozen(); self.assertEqual(f['model_view_policy'], VERSION)
        sources={};qa.admit_units(f,sources,[unit(1,'原文')])
        messages,_=qa.generation_messages(f,sources,[],None,True)
        self.assertNotIn('document_version',json.loads(messages[1]['content'])['sources'][0])


class SectionContextTests(unittest.TestCase):
    def label_unit(self, number, text, parent, order, path):
        value = unit(number, text)
        value.update(semantic_parent_id=parent, child_order_in_parent=order)
        value["source_identity"] = {"chunk": str(number), "section_path_json": path}
        return value

    def test_heading_and_its_text_are_named_and_adjacent(self):
        # 10-22 middle machine: 【药代动力学】 and "本品未进行该项试验……" were
        # both delivered but ranked apart without a section, so the model
        # said only the heading had been read.
        f = frozen(); sources = {}
        qa.admit_units(f, sources, [
            self.label_unit(1, '【药代动力学】', 'pk', 0, ['药代动力学']),
            self.label_unit(2, '主要用于成人治疗胃肠道胀气。', 'ind', 1, ['适应症']),
            self.label_unit(3, '本品未进行该项试验且无可靠参考文献。', 'pk', 1, ['药代动力学'])])
        messages, _ = qa.generation_messages(f, sources, [], None, True)
        shown = json.loads(messages[1]['content'])['sources']
        self.assertEqual([s['text'] for s in shown],
                         ['【药代动力学】', '本品未进行该项试验且无可靠参考文献。', '主要用于成人治疗胃肠道胀气。'])
        # v2 states the section where it changes; the second unit carries it forward.
        self.assertEqual([s.get('section') for s in shown], ['药代动力学', None, '适应症'])
        self.assertIn('未给出的沿用上一条', json.loads(messages[1]['content'])['source_layout'])
        self.assertEqual(sorted(s['citation'] for s in shown), ['S1', 'S2', 'S3'])
        self.assertIn('来源的section', messages[0]['content'])

    def test_frozen_turn_without_policy_keeps_rank_order_and_no_section(self):
        f = frozen(); f.pop('section_context_policy'); sources = {}
        qa.admit_units(f, sources, [self.label_unit(1, '甲', 'a', 1, ['甲']),
                                    self.label_unit(2, '乙', 'b', 0, ['乙']),
                                    self.label_unit(3, '丙', 'a', 0, ['甲'])])
        messages, _ = qa.generation_messages(f, sources, [], None, True)
        shown = json.loads(messages[1]['content'])['sources']
        self.assertEqual([s['text'] for s in shown], ['甲', '乙', '丙'])
        self.assertTrue(all('section' not in s for s in shown))
        self.assertNotIn('来源的section', messages[0]['content'])


class CarryForwardTests(unittest.TestCase):
    def test_repeated_context_is_stated_once_and_handles_dropped(self):
        from app.services.source_qa_model_view import VERSION_V1
        sources = [{'unit_ref': f'u{i}', 'locator': 'l', 'citation': f'S{i}', 'document_title': '说明书', 'section': '禁忌',
                    'evidence_role': 'complete_canonical_unit', 'text': f'第{i}条'} for i in (1, 2)]
        sources.append({**sources[0], 'citation': 'S3', 'document_title': '指南', 'text': '另一份'})
        v2 = compact_payload({'sources': sources, 'reading_scope': []}, version=VERSION)['sources']
        self.assertEqual(['说明书', None, '指南'], [s.get('document_title') for s in v2])
        self.assertEqual(['禁忌', None, None], [s.get('section') for s in v2])
        self.assertTrue(all('unit_ref' not in s and 'locator' not in s for s in v2))
        self.assertEqual(['S1', 'S2', 'S3'], [s['citation'] for s in v2])
        v1 = compact_payload({'sources': sources, 'reading_scope': []}, version=VERSION_V1)
        self.assertEqual(['说明书', '说明书', '指南'], [s['document_title'] for s in v1['sources']])
        self.assertNotIn('source_layout', v1)


class CarryForwardResetTests(unittest.TestCase):
    def test_a_field_that_disappears_is_reset_not_inherited(self):
        sources = [{'citation': 'S1', 'document_title': '甲', 'section': '禁忌', 'text': 'a'},
                   {'citation': 'S2', 'document_title': '乙', 'text': 'b'},
                   {'citation': 'S3', 'document_title': '乙', 'text': 'c'}]
        shown = compact_payload({'sources': sources, 'reading_scope': []}, version=VERSION)['sources']
        self.assertEqual([('甲', '禁忌'), ('乙', None), (None, None)],
                         [(s.get('document_title'), s.get('section')) for s in shown])
        self.assertIn('section', shown[1])
        self.assertNotIn('section', shown[2])


class TableCarryForwardTests(unittest.TestCase):
    def rows(self):
        context = {'context_scope': 'target_row', 'relation_status': 'explicit_row_and_headers_only'}
        def row(i, caption='表1 剂量'):
            return {'citation': f'S{i}', 'text': f'行{i}', 'source_type': 'table_row',
                    'table_semantics': {**context, 'display': {'captions': [caption], 'context_rows': [{'cells': ['人群', '剂量']}],
                                                               'target_row': {'cells': [{'label': '人群', 'value': f'第{i}组'}]}}}}
        return [row(1), row(2), row(3, caption='表2 其他')]

    def test_v3_states_table_context_once_per_run_of_rows(self):
        from app.services.source_qa_model_view import VERSION_V2
        shown = compact_payload({'sources': self.rows(), 'reading_scope': []}, version=VERSION)
        ts = [s['table_semantics'] for s in shown['sources']]
        self.assertIn('captions', ts[0]['display'])
        self.assertEqual({'display': {'target_row': {'cells': [{'label': '人群', 'value': '第2组'}]}}}, ts[1])
        self.assertEqual(['表2 其他'], ts[2]['display']['captions'])
        self.assertIn('表题、表头和关系说明沿用上一行', shown['source_layout'])
        v2 = compact_payload({'sources': self.rows(), 'reading_scope': []}, version=VERSION_V2)
        self.assertTrue(all('captions' in s['table_semantics']['display'] for s in v2['sources']))
        self.assertNotIn('表题', v2['source_layout'])
