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
        f = frozen(); f.pop('model_view_policy'); f.pop('self_contained_policy')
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
