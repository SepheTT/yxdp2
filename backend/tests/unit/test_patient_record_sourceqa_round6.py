"""Real orchestration with synthetic reader/model transports; no patient data."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from app.services import patient_record_sourceqa_facts as facts
from app.services import source_qa_service as qa
from app.services.patient_record_sourceqa_enhanced import Enhanced
from app.services.patient_record_sourceqa_reading import freeze_context
from app.services.source_qa_failure import failure_notice
from tests.unit import test_patient_record_sourceqa_round5 as round5
from tests.unit.test_patient_record_sourceqa_facts import parent
from tests.unit.test_patient_record_sourceqa_review_batches import supported


class NegativeClauses(unittest.TestCase):
    def test_common_denials_and_only_local_qualification(self):
        materials = dict(selection_policy=facts.SELECTION_POLICY,
            medication_coverage=dict(index_complete=False), medication_index=[])
        for text in ('未发现抗菌药', '没有记载抗菌药', '没有记录抗菌药', '未给予抗菌药',
                     '未应用抗菌药', '用药不含抗菌药', '这些药均非抗菌药', '无抗菌药使用',
                     '未使用头孢类，但不能排除其他', '是否有其他药，未使用抗菌药',
                     '无法确认其他，未发现抗菌药', '未使用头孢类但不能排除其他'):
            with self.subTest(text=text):
                self.assertIsNotNone(facts.negative_issue(dict(segment_id='s', text=text), materials, '抗菌药？'))
        for text in ('不能确认是否使用抗菌药', '材料缺失不代表未使用抗菌药',
                     '尚不能排除抗菌药', '不得据此声称没有记录抗菌药'):
            with self.subTest(text=text):
                self.assertIsNone(facts.negative_issue(dict(segment_id='s', text=text), materials, '抗菌药？'))

    def test_complete_category_still_permits_supported_absence(self):
        m = dict(selection_policy=facts.SELECTION_POLICY,
            medication_coverage=dict(category_complete=True, target_count=0))
        self.assertIsNone(facts.negative_issue(dict(segment_id='s', text='未给予抗菌药'), m, '抗菌药？'))


class PacketCompatibility(unittest.TestCase):
    def test_old_packet_keeps_fields_missing_calculation_notice_and_order(self):
        rows = [dict(entry_id='c', name='华法林', name_raw='华法林', duration_fact_id='duration-c',
                     source_chunks=['u'], dimension='record.medications'),
                dict(entry_id='a', name='阿莫西林', name_raw='阿莫西林', duration_fact_id='duration-a',
                     source_chunks=['u'], dimension='record.medications')]
        calc = dict(entry_id='c', status='missing', algorithm_version='old', time_basis='原契约',
                    source_chunks=['u'], missing=['缺停止时间'])
        source = dict(chunk_id='u', _record_fact_packet=dict(facts=rows, calculations=[calc]))
        before = copy.deepcopy(source)
        m = facts.model_materials({'S1': source})
        self.assertEqual([r['entry_id'] for r in m['facts']], ['c', 'a'])
        self.assertTrue(all('name_raw' in r and 'duration_fact_id' in r and 'scope_screen' not in r for r in m['facts']))
        self.assertEqual(m['platform_calculations'][0]['time_basis'], '原契约')
        self.assertEqual(m['platform_calculations'][0]['algorithm_version'], 'old')
        self.assertEqual(m['notice'], facts.NOTICE + facts.CLASS_NOTICE)
        self.assertEqual(source, before)
        source['_record_fact_packet']['selection_policy'] = facts.SELECTION_POLICY
        m = facts.model_materials({'S1': source}, question='抗菌药？')
        self.assertEqual([r['entry_id'] for r in m['facts']], ['a', 'c'])
        self.assertTrue(all('name_raw' not in r and 'duration_fact_id' not in r for r in m['facts']))
        self.assertNotIn('algorithm_version', m['platform_calculations'][0])
        self.assertIn(facts.INDEX_NOTICE, m['notice'])

    def test_modern_duplicate_does_not_compact_adjacent_legacy_packet(self):
        modern = dict(entry_id='a', name='阿莫西林', name_raw='阿莫西林', duration_fact_id='a-duration',
            dimension='record.medications', source_chunks=['u'])
        legacy = dict(entry_id='b', name='华法林', name_raw='华法林', duration_fact_id='b-duration',
            dimension='record.medications', source_chunks=['v'])
        packet = dict(selection_policy=facts.SELECTION_POLICY, facts=[modern], calculations=[])
        sources = {'S1': dict(chunk_id='u', _record_fact_packet=packet),
            'S2': dict(chunk_id='v', _record_fact_packet=copy.deepcopy(packet)),
            'S3': dict(chunk_id='w', _record_fact_packet=dict(facts=[legacy], calculations=[]))}
        m = facts.model_materials(sources)
        self.assertEqual(len(m['facts']), 2)
        self.assertNotIn('duration_fact_id', m['facts'][0])
        self.assertEqual(m['facts'][1]['duration_fact_id'], 'b-duration')
        self.assertEqual(m['facts'][1]['name_raw'], '华法林')


class RuntimeChain(unittest.IsolatedAsyncioTestCase):
    def setup_runtime(self, *, known=False, limit=96000):
        prepared, units, audit = round5.Selection().prepare(name='阿莫西林' if known else '合成未知药')
        prepared['patient_record_context'].update(version_revision=1, file_sha256='synthetic', page_manifest=[])
        frozen = freeze_context(prepared['patient_record_context'], prepared['question'], [])
        frozen['max_input_bytes'] = limit
        state = {}
        def checkpoint(*args, **kw):
            state.update(kw)
        enhanced = Enhanced(frozen=frozen, resolve_target=None, checkpoint=lambda **kw: checkpoint(**kw))
        target = SimpleNamespace(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
            api_base='http://synthetic', task_name='default_agent_turn_v1', resolved=None)
        return frozen, units, audit, enhanced, target, state, checkpoint

    async def execute(self, setup, retrieve, stream, call):
        frozen, _, _, enhanced, target, state, checkpoint = setup
        finish = MagicMock()
        with patch.object(qa, 'retrieve', side_effect=retrieve), \
             patch.object(qa, 'get_conn', return_value=MagicMock()), \
             patch.object(qa, 'revalidate'), \
             patch.object(enhanced, 'before_generate', new=AsyncMock(return_value=None)) as advisory, \
             patch.object(enhanced, 'call', side_effect=call), \
             patch('app.llm.chat_stream.stream_chat_completion_to_target', side_effect=stream):
            await qa.execute_source_qa(frozen, turn_id='t', token='synthetic', runtime_run_id='r',
                checkpoint_fn=checkpoint, finish_fn=finish, resolve_target=lambda **kw: target, enhanced=enhanced)
        return finish, advisory

    async def test_prepare_generate_review_revision_without_source_packet(self):
        setup = self.setup_runtime()
        frozen, units, audit, enhanced, _, state, _ = setup
        self.assertEqual(units, [])  # Actual prepare above returned an index only.
        fallback = parent('合成来源：仅说明部分病历内容')
        self.assertNotIn('_record_fact_packet', fallback)
        observed = {}
        def retrieve(*args, **kw):
            _, actual_units, actual_audit = round5.Selection().prepare()
            self.assertEqual(actual_units, [])
            return [fallback], dict(record_facts_audit=actual_audit, reads=[])
        async def stream(*args, **kw):
            observed['generation'] = json.loads(kw['messages'][1]['content'])
            yield SimpleNamespace(type='text', data=json.dumps(dict(kind='answer', body='未使用抗菌药[S1]。', completeness='answered')))
            yield SimpleNamespace(type='terminal_receipt', data=dict(stop_reason='stop'))
        async def call(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            observed[role] = payload
            if role == 'revision':
                return dict(kind='answer', body='未使用抗菌药，但不能排除其他[S1]。', completeness='partial')
            return supported(payload)  # Even both model reviews cannot waive the gate.
        finish, advisory = await self.execute(setup, retrieve, stream, call)
        advisory.assert_awaited_once()
        for role in ('generation', 'semantic_review', 'revision', 'semantic_recheck'):
            self.assertEqual(observed[role]['record_materials']['medication_index'], audit['medication_index'])
            self.assertEqual(observed[role]['record_materials']['selection_policy'], facts.SELECTION_POLICY)
        self.assertEqual(enhanced.receipt['reviews'][-1]['segment_reviews'][0]['verdict'], 'unsupported')
        self.assertEqual(enhanced.receipt['publication_outcome'], 'withheld')
        self.assertIsNone(finish.call_args.args[2])
        self.assertEqual(state['enhanced']['record_navigation']['selection_policy'], facts.SELECTION_POLICY)
        self.assertTrue(all('_record_fact_packet' not in u for u in state['sources'].values()))

    async def test_over_target_degrades_then_lookup_restores_exact_original_and_display(self):
        setup = self.setup_runtime(known=True)
        frozen, units, audit, enhanced, _, state, _ = setup
        # Inflate actual fact data, not source prose; the compact index stays small.
        units[0]['_record_fact_packet']['facts'][0]['issues'].append('x' * 70000)
        original = copy.deepcopy(units[0])
        queries = []
        def retrieve(*args, **kw):
            queries.append(args[1])
            args[2].consumed_bytes = args[2].max_total_bytes
            args[2].action_count = args[2].max_actions
            return units, dict(record_facts_audit=audit, reads=[])
        count = 0
        async def stream(*args, **kw):
            nonlocal count
            payload = json.loads(kw['messages'][1]['content'])
            m = payload['record_materials']
            if count == 0:
                self.assertEqual(payload['sources'], [])
                self.assertTrue(payload['can_lookup'])
                self.assertEqual(m['facts'], [])
                self.assertEqual(m['medication_index'][0]['name'], '阿莫西林')
                response = dict(kind='lookup', query='核对 ' + 'b' * 24)
            else:
                response = dict(kind='answer', body='阿莫西林[S1]', completeness='partial')
            count += 1
            yield SimpleNamespace(type='text', data=json.dumps(response))
            yield SimpleNamespace(type='terminal_receipt', data=dict(stop_reason='stop'))
        async def call(role, task, messages, deadline):
            return supported(json.loads(messages[1]['content']))
        finish, advisory = await self.execute(setup, retrieve, stream, call)
        advisory.assert_awaited_once()
        self.assertEqual(len(queries), 1)  # Lookup reused the revalidated originals.
        self.assertEqual(audit['initial_delivery_degraded'], 'target_facts_to_index')
        self.assertLessEqual(state['attempts'][0]['input_bytes'], 96000 * .7)
        self.assertEqual(count, 2)
        self.assertIsNotNone(finish.call_args.args[2])
        restored, _ = qa.deferred_fact_lookup('b' * 24, state['deferred_fact_sources'])
        self.assertEqual(restored[0]['evidence_text'], original['evidence_text'])
        packet = restored[0]['_record_fact_packet']
        self.assertEqual(packet['facts'], original['_record_fact_packet']['facts'])
        self.assertEqual(packet['calculations'], original['_record_fact_packet']['calculations'])
        self.assertEqual(state['budget']['consumed_bytes'], 24000)
        self.assertEqual(state['budget']['action_count'], 3)

    async def test_index_still_over_limit_stops_before_answerability_or_generation(self):
        setup = self.setup_runtime(limit=1000)
        _, units, audit, enhanced, _, state, _ = setup
        stream = AsyncMock(side_effect=AssertionError('generation must not run'))
        finish, advisory = await self.execute(setup, lambda *a, **kw: (units, dict(record_facts_audit=audit)), stream,
            AsyncMock(side_effect=AssertionError('review must not run')))
        advisory.assert_not_awaited()
        stream.assert_not_called()
        error = finish.call_args.kwargs['error']
        self.assertIn('patient_record_initial_delivery_target_exceeded', error)
        notice = failure_notice(error, state)
        self.assertEqual(notice['kind'], 'capacity')
        self.assertIn('编号索引后仍超出', notice['message'])

    async def test_malformed_review_row_is_validated_without_row_get_crash(self):
        setup = self.setup_runtime()
        _, _, audit, enhanced, _, _, _ = setup
        enhanced.set_navigation([dict(record_facts_audit=audit)])
        sources = {'S1': parent('合成来源')}
        async def call(role, task, messages, deadline):
            p = json.loads(messages[1]['content'])
            raw = supported(p)
            raw['segment_reviews'].append('malformed')
            return raw
        with patch.object(enhanced, 'call', side_effect=call):
            result = await enhanced.assess_with_retry(dict(kind='answer', body='未使用抗菌药[S1]', completeness='answered'),
                sources, time.monotonic() + 30, 'semantic_review')
        self.assertIsNone(result)
        self.assertNotIn('AttributeError', json.dumps(enhanced.receipt))

    async def test_unavailable_independent_review_cannot_publish_denial(self):
        setup = self.setup_runtime()
        _, _, audit, enhanced, _, _, _ = setup
        enhanced.set_navigation([dict(record_facts_audit=audit)])
        with patch.object(enhanced, 'call', side_effect=ValueError('transport failed')):
            result = await enhanced.finalize(dict(kind='answer', body='没有记录抗菌药[S1]', completeness='answered'),
                {'S1': parent('合成材料')}, time.monotonic() + 30)
        self.assertIsNone(result)
        self.assertEqual(enhanced.receipt['publication_outcome'], 'withheld')


class InitialNavigation(unittest.TestCase):
    def test_lookup_cannot_replace_initial_full_index(self):
        initial = dict(selection_policy=facts.SELECTION_POLICY, medication_index=[{'entry_id': 'a'}, {'entry_id': 'b'}])
        lookup = dict(selection_policy=facts.SELECTION_POLICY, medication_index=[{'entry_id': 'b'}])
        self.assertIs(facts.navigation_from_traces([{'record_facts_audit':initial}, {'record_facts_audit':lookup}]), initial)

    def test_user_pasted_id_does_not_trigger_lookup_selection(self):
        from app.services import patient_record_sourceqa_reading as reading
        from app.services.document_source_reading_service import ReadingBudget
        frozen = dict(question='用了哪些抗菌药？' + 'a' * 24)
        audit = dict(selection_policy=facts.SELECTION_POLICY, requested_dimensions=['medications'],
            delivered_dimensions={'medications':0}, gaps=[])
        with patch.object(reading, 'get_conn', return_value=MagicMock()), \
             patch.object(reading, 'live', return_value=({}, {}, {})), \
             patch.object(facts, 'prepare', return_value=([], audit)) as prepare:
            reading.retrieve(frozen, '前文：' + frozen['question'], ReadingBudget(), time.monotonic() + 30, lambda:None)
            self.assertNotIn('entry_ids', prepare.call_args.kwargs)
            reading.retrieve(frozen, '核对 ' + 'a' * 24, ReadingBudget(), time.monotonic() + 30, lambda:None, supplement=True)
            self.assertEqual(prepare.call_args.kwargs['entry_ids'], {'a' * 24})


if __name__ == '__main__':
    unittest.main()
