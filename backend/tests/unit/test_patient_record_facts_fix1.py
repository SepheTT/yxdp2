"""Offline regression for compact fact receipts and adaptive extraction."""
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch
import httpx

from app.llm.client import LLMClient, _task_max_tokens
from app.services import patient_record_facts as facts
from app.services.patient_record_fact_schema import Extraction
from tests.unit.test_patient_record_facts import META, snapshot, unit
from tests.unit import test_patient_record_facts_replay as replay


def two_units():
    return facts.build_work(snapshot([{**unit(), 'unit_id': 'a'},
                                      {**unit('诊断：胸膜炎'), 'unit_id': 'b'}]))[0]


def no_fact(context):
    return {'facts': [], 'no_fact': [x['ref'] for x in context['units']],
            'needs_review': [], 'failed': []}, META


class CompactExtractionTests(unittest.TestCase):
    def test_short_refs_restore_sources_and_keep_input_compact(self):
        work = two_units()
        def recorded(task, context, *_):
            self.assertEqual([x['ref'] for x in context['units']], ['u1', 'u2'])
            self.assertFalse(any('atom_id' in x or 'unit_id' in x or 'page_no' in x or 'row_no' in x
                                 for x in context['units']))
            return {'facts': [{'ref': 'u1', 'dimension': 'diagnosis',
                               'fields': {'name': '肺炎'}}], 'no_fact': ['u2'],
                    'needs_review': [], 'failed': []}, META
        result = facts.advance(work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(result['facts'][0]['source']['unit_id'], 'a')
        self.assertEqual(result['facts'][0]['source']['page_no'], 1)
        self.assertEqual(facts.coverage([work], [result])['accounted'], 2)

    def test_missing_duplicate_forged_and_field_outside_excerpt(self):
        work = two_units()
        cases = [
            ({'facts': [], 'no_fact': ['u1'], 'needs_review': [], 'failed': []}, 'COVERAGE_MISSING'),
            # Unknown refs carry no source and are ignored; the unit left unanswered is missing.
            ({'facts': [], 'no_fact': ['u1', 'u9'], 'needs_review': [], 'failed': []}, 'COVERAGE_MISSING'),
            # A contradiction fails only the contradicted unit.
            ({'facts': [], 'no_fact': ['u1', 'u2'], 'needs_review': ['u1'], 'failed': []}, 'COVERAGE_INVALID'),
            ({'facts': [{'ref': 'u1', 'dimension': 'diagnosis',
                         'fields': {'name': '胸膜炎'}}], 'no_fact': ['u2'],
              'needs_review': [], 'failed': []}, 'FIELD_NOT_IN_EXCERPT'),
        ]
        for payload, code in cases:
            with self.subTest(code=code):
                calls=[]
                def recorded(task,context,*_):
                    calls.append([u['text'] for u in context['units']])
                    # F7 now asks the missing unit once. Keep this regression
                    # about persistent omissions, including unknown source refs.
                    if len(calls)>1:
                        return {'facts':[],'no_fact':[],'needs_review':[],'failed':[]},META
                    return payload,META
                result = facts.advance(work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
                if code=='COVERAGE_MISSING':
                    self.assertEqual(calls,[['诊断：肺炎','诊断：胸膜炎'],['诊断：胸膜炎']])
                self.assertIn(code, [o['reason_code'] for o in result['outcomes']])
        # Repeating a ref inside one list is harmless.
        result = facts.advance(work, {}, 'v', {}, lambda *_: ({'facts': [], 'no_fact': ['u1', 'u1', 'u2'],
                                                               'needs_review': [], 'failed': []}, META),_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual([(o['status'], o['reason_code']) for o in result['outcomes']], [('no_fact', None)] * 2)

    def test_length_finish_reason_splits_and_preserves_manifest(self):
        work = two_units(); before = json.dumps(work, sort_keys=True); calls = []
        def recorded(task, context, *_):
            calls.append([x['ref'] for x in context['units']])
            if len(context['units']) == 2:
                return ({'facts': [], 'no_fact': [], 'needs_review': [], 'failed': []},
                        {**META, 'finish_reason': 'length'})
            return no_fact(context)
        result = facts.advance(work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual([len(x) for x in calls], [2, 1, 1])
        self.assertEqual([o['status'] for o in result['outcomes']], ['no_fact', 'no_fact'])
        self.assertEqual(json.dumps(work, sort_keys=True), before)
        self.assertEqual(facts.coverage([work], [result])['accounted'], 2)

    def test_unparseable_arguments_split_and_single_leaf_fails(self):
        work = two_units(); calls = []
        def recorded(task, context, *_):
            calls.append(len(context['units']))
            if len(context['units']) == 2 or context['units'][0]['text'] == '诊断：肺炎':
                raise json.JSONDecodeError('No JSON object found', '{', 0)
            return no_fact(context)
        result = facts.advance(work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual(calls, [2, 1, 1])
        self.assertEqual([(o['status'], o['reason_code']) for o in result['outcomes']],
                         [('failed', 'MODEL_OUTPUT_TRUNCATED'), ('no_fact', None)])
        self.assertEqual(facts.coverage([work], [result])['accounted'], 2)

    def test_token_cap_without_finish_reason_splits(self):
        work = two_units(); sizes = []
        def recorded(task, context, *_):
            sizes.append(len(context['units']))
            if len(context['units']) == 2:
                return ({'facts': [], 'no_fact': [], 'needs_review': [], 'failed': []},
                        {**META, 'completion_tokens': 8000, 'max_tokens': 8000})
            return no_fact(context)
        result = facts.advance(work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual(sizes, [2, 1, 1])
        self.assertEqual(result['status'], 'complete')

    def test_task_budgets_are_explicit(self):
        for task in (facts.FACT_EXTRACT_TASK, facts.FACT_MAP_TASK):
            self.assertNotEqual(_task_max_tokens(task, 2000), 2000)
            self.assertEqual(_task_max_tokens(task, 2000), _task_max_tokens(task, 500))


class TransportTruncationTests(unittest.TestCase):
    def test_response_length_token_cap_and_unparseable_tool_arguments(self):
        client = LLMClient()
        try:
            for reason, tokens, arguments in [('length', 50, '{}'), (None, 8000, '{}'),
                                               (None, 10, '{')]:
                with self.subTest(reason=reason, tokens=tokens, arguments=arguments):
                    body = {'choices': [{'finish_reason': reason, 'message': {'tool_calls': [
                        {'function': {'name': 'submit_structured_result', 'arguments': arguments}}]}}],
                        'usage': {'completion_tokens': tokens}}
                    response = httpx.Response(200, json=body,
                        request=httpx.Request('POST', 'https://example.invalid/v1/chat/completions'))
                    with patch.object(client._http, 'post', return_value=response), \
                         patch.object(client, '_record_attempt_audit'):
                        with self.assertRaisesRegex(ValueError, 'MODEL_OUTPUT_TRUNCATED'):
                            client._remote_response(task_name=facts.FACT_EXTRACT_TASK, context={},
                                output_model=Extraction, response_json_schema=Extraction.model_json_schema(),
                                system_prompt='', task_prompt='', template_prompt='', allowed_tools=[],
                                model_override='qwen3.8-27b', source_context={'source_kind':'test','source_id':'offline'})
            body = {'choices': [{'finish_reason': 'stop', 'message': {'tool_calls': [
                {'function': {'name': 'submit_structured_result', 'arguments': '{'}}]}}],
                'usage': {'completion_tokens': 10}}
            response = httpx.Response(200, json=body,
                request=httpx.Request('POST', 'https://example.invalid/v1/chat/completions'))
            with patch.object(client._http, 'post', return_value=response), \
                 patch.object(client, '_record_attempt_audit'):
                with self.assertRaisesRegex(ValueError, 'FACT_STEP_FAILED'):
                    client._remote_response(task_name=facts.FACT_EXTRACT_TASK, context={},
                        output_model=Extraction, response_json_schema=Extraction.model_json_schema(),
                        system_prompt='', task_prompt='', template_prompt='', allowed_tools=[],
                        model_override='qwen3.8-27b', source_context={'source_kind':'test','source_id':'offline'})
        finally:
            client._http.close()


class ParallelDiagnosisReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        replay.FactReplayTests.setUpClass()
        cls.work = next(w for w in facts.build_work(replay.FactReplayTests.snapshots[2])
                        if w['kind'] == 'table' and w['header'] ==
                        ['出院诊断', '出院诊断', '疾病编码', '入院病情',
                         '出院诊断', '出院诊断', '疾病编码', '入院病情'])

    def test_two_series_create_two_facts_per_regular_row(self):
        mapping = {'series': [
            {'dimension': 'diagnosis', 'columns': {'name': 1}},
            {'dimension': 'diagnosis', 'columns': {'name': 5}}],
            'ignored_columns': [0, 2, 3, 4, 6, 7]}
        def recorded(task, context, *_):
            return (mapping, META) if task == facts.FACT_MAP_TASK else no_fact(context)
        result = facts.advance(self.work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        first = [x for x in result['facts'] if x['source']['row_no'] == 1 and x['dimension']=='diagnosis']
        self.assertEqual([x['fields']['name'] for x in first],
                         ['肺恶性肿瘤(cTxNxM1c IVB期)', '心包积液'])
        self.assertEqual([x['quality'] for x in first], ['needs_review', 'needs_review'])

    def test_nonadjacent_mapping_falls_back_and_cache_reuses_invalid(self):
        mapping = {'series': [{'dimension': 'diagnosis', 'columns': {'name': [0, 4]}}],
                   'ignored_columns': [1, 2, 3, 5, 6, 7]}
        cache = {}; tasks = []
        def recorded(task, context, *_):
            tasks.append(task)
            if task == facts.FACT_MAP_TASK:
                return mapping, META
            return {'facts': [{'ref': x['ref'], 'dimension': 'diagnosis',
                               'fields': {'name': '心包积液'}} for x in context['units']
                              if '心包积液' in x['text']],
                    'no_fact': [x['ref'] for x in context['units'] if '心包积液' not in x['text']],
                    'needs_review': [], 'failed': []}, META
        with patch('app.services.patient_record_fact_table_rules.literal_mapping',return_value=None):
            result = facts.advance(self.work, cache, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertNotEqual(result['status'], 'failed')
        self.assertEqual(tasks.count(facts.FACT_MAP_TASK), 1)
        self.assertEqual(result['facts'][0]['quality'], 'needs_review')
        self.assertTrue(any(o['reason_code'] == 'TABLE_MAPPING_INVALID' for o in result['outcomes']))
        with patch('app.services.patient_record_fact_table_rules.literal_mapping',return_value=None):
            facts.advance(self.work, cache, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual(tasks.count(facts.FACT_MAP_TASK), 1)

    def test_truncated_table_map_extracts_units_without_changing_work(self):
        calls = []
        def recorded(task, context, *_):
            calls.append(task)
            if task == facts.FACT_MAP_TASK:
                return ({'series': []}, {**META, 'finish_reason': 'length'})
            return no_fact(context)
        with patch('app.services.patient_record_fact_table_rules.literal_mapping',return_value=None):
            result = facts.advance(self.work, {}, 'v', {}, recorded,_task=facts.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'], 'complete')
        self.assertIn(facts.FACT_EXTRACT_TASK, calls)
        self.assertTrue(any(o['reason_code'] == 'MODEL_OUTPUT_TRUNCATED' for o in result['outcomes']))


if __name__ == '__main__':
    unittest.main()
