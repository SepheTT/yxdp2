"""s4 delivery/report regression: real KB receipts/SQL, synthetic patient text."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.common_result_exit_service import submit_result
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT
from app.services.patient_record_qa_evidence import digest
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration
from tests.unit import test_record_skill_kb_delivery as kb_fixtures


class RecordKBCitedRefs(unittest.TestCase):
    def setUp(self):
        kb_fixtures.RecordSkillKBDelivery.setUp(self)
        text = ('合成病历：年龄6岁，体重20kg；2026-02-25行淋巴结活检术。'
                '头孢噻肟医嘱持续至2026-02-28；无感染或升级用药指征记录，'
                '未见实际给药时刻记录，儿童剂量待核对。')
        self.source.update(excerpt=text, end=len(text), unit_length=len(text), content_hash=digest(text))
    make = kb_fixtures.RecordSkillKBDelivery.make
    dispatch = kb_fixtures.RecordSkillKBDelivery.dispatch
    empty_report = kb_fixtures.RecordSkillKBDelivery.empty_report
    sent_tool = kb_fixtures.RecordSkillKBDelivery.sent_tool

    def fixture(self):
        reader, text = kb_fixtures.RecordSkillKBDelivery.fixture(self)
        reader.conn.execute('CREATE TABLE general_runs(run_id text, inputs_json jsonb)')
        return reader, text

    def hits(self, count=10, text=None):
        text = text or ('合成指南原文；围手术期用药时机、疗程及儿童剂量须核对。' * 200)
        hits = [dict(doc_id='guide', doc_title='合成围手术期指南', chunk_id=f'chunk-{n}',
            page_no=n+1, text=text, retrieval_score=.9, exact_evidence_scope=dict(doc_id='guide',
            retrieval_tier='canonical', active_parse_run_id='parse', active_projection_id='proj'))
            for n in range(count)]
        self.stack.enter_context(patch('app.services.document_retrieval_gateway.search',
            return_value=SimpleNamespace(candidates=tuple(hits), trace={},
                receipt=dict(retrieval_status='complete'), limitations=())))

    def draft(self, reader, refs):
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
        reader.input_sent([message])
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='f', dimension='medication', record_refs=[dict(source_ref='record')])]
        draft['issues'] = [dict(problem='三代头孢噻肟升级指征待核对', trigger='用药至2026-02-28',
            reasoning='疗程超过24h，给药时机及儿童剂量需审核', recommendation='请药师核对',
            fact_ids=['f'], basis_refs=[dict(source_ref=r) for r in refs])]
        return draft

    def test_s4_five_guidelines_plus_six_misfiled_record_refs_keep_issue(self):
        reader, _ = self.fixture()
        for n in range(5):
            ref = f'record-original-{n}'
            self.sources[ref] = dict(self.source, source_ref=ref, unit_id=f'unit-{n}')
        self.hits(15, '合成指南：预防用药不超过24h，儿童剂量需按体重核对。')
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '围手术期', 'top_k': 15})
        reader.input_sent([message])
        refs = [h['source_ref'] for h in payload['results'][:5]]
        raw = self.draft(reader, refs + ['record', *[f'record-original-{n}' for n in range(5)]])
        raw['notes'] = [dict(text=t) for t in ('三代头孢噻肟升级指征待核对',
            '用药至2026-02-28，疗程远超24h', '实际给药时机未记录', '儿童剂量需按体重审核')]
        result = reader.finish(raw)
        report = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(report['issues']), 1)
        issue = report['issues'][0]
        self.assertEqual([r['source_ref'] for r in issue['basis_refs']], refs)
        self.assertEqual(issue['basis_status'], 'unverified')
        self.assertEqual(issue['record_evidence_status'], 'partial')
        self.assertEqual(len(issue['basis_rejections']), 6)
        self.assertTrue(all(ref in reader.delivery.ranges for ref in
            ['record', *[f'record-original-{n}' for n in range(5)]]))
        self.assertEqual(len(report['summary_notes']), 4)
        self.assertEqual(len(result['audit']['rejections']), 6)  # no duplicate whole-issue rejection
        self.assertEqual(raw['issues'][0]['basis_refs'][-1]['source_ref'], 'record-original-4')
        result = submit_result(result, run_id='run')
        self.assertEqual(issue['evidence_floor_verdict'], '需人工')
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertIn('依据未核实', result['output'])
        self.assertEqual(sum(len(g.get('removed_basis_refs', [])) for g in report['gaps']), 6)

    def test_all_invalid_basis_keeps_fact_supported_issue_without_verified_source(self):
        reader, _ = self.fixture()
        raw = self.draft(reader, ['unknown', 'record'])
        raw['issues'][0]['reasoning'] = '按 {basis:unknown} 核对疗程'
        result = reader.finish(raw)
        issue = result['output_object']['issues'][0]
        self.assertEqual(issue['basis_refs'], [])
        self.assertEqual(issue['basis_status'], 'unverified')
        self.assertNotIn('{basis:unknown}', issue['reasoning'])
        self.assertIn('依据未核实', issue['reasoning'])
        self.assertEqual(submit_result(result, run_id='run')['verification_status'], 'needs_manual')

    def test_removed_issue_preserves_content_and_chinese_reason_in_gaps(self):
        reader, _ = self.fixture()
        raw = self.draft(reader, [])
        raw['issues'][0]['fact_ids'] = ['unread']
        result = reader.finish(raw)
        report = result['output_object']
        self.assertEqual(report['issues'], [])
        gap = next(g for g in report['gaps'] if 'removed_issue' in g)
        self.assertEqual(gap['removed_issue'], raw['issues'][0])
        self.assertIn('病历事实未通过核对', gap['detail'])
        self.assertIn('三代头孢噻肟', result['output'])

    def test_ten_long_hits_share_budget_with_exact_text_and_no_hidden_tail(self):
        reader, _ = self.fixture()
        self.hits()
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '围手术期', 'top_k': 10})
        self.assertEqual(len(payload['results']), 10)
        self.assertEqual(payload['content_char_budget'], 24000)
        self.assertTrue(all(len(h['content']) > 2000 for h in payload['results']))
        self.assertNotIn(payload['results'][0]['source_ref'], reader.delivery.kb_content)
        reader.input_sent([message])
        for hit in payload['results']:
            ref, reason = gate._delivered_basis(None, 'run', self.registry,
                dict(source_ref=hit['source_ref']), reader.delivery)
            self.assertIsNone(reason)
            self.assertEqual(ref['excerpt'], hit['content'][:hit['delivered_end']])
            self.assertNotIn('（已截断）', ref['excerpt'])

    def test_empty_content_does_not_expose_citable_id(self):
        reader, _ = self.fixture()
        self.hits(1, '   ')
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '空段落'})
        self.assertEqual(payload['results'], [])
        reader.input_sent([message])
        self.assertEqual(reader.delivery.kb_content, {})

    def test_tight_input_compacts_delivered_patient_before_guidelines(self):
        reader, _ = self.fixture()
        self.source.update(excerpt='合成病历事实；' * 3000, end=24000, unit_length=24000)
        _, old = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
        reader.input_sent([old])
        self.hits(10, '合成指南：须核对疗程。' * 100)
        payload, fresh = self.sent_tool(reader, 'search_skill_kb', {'query': '疗程', 'top_k': 10})
        original_kb = copy.deepcopy(fresh)
        messages = [old, fresh]
        reader.loop_budget.max_input = 10000
        reader.compact_history(messages, [], {})
        self.assertEqual(messages[1], original_kb)
        self.assertLess(estimate_tokens(reader.loop_budget.payload(messages, [], {})), 10000)
        reader.input_sent(messages)
        self.assertEqual(len(reader.delivery.kb_content), 10)

    def test_unsent_overflow_is_bounded_and_only_actual_prefix_is_accepted(self):
        reader, _ = self.fixture()
        self.hits()
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '疗程', 'top_k': 10})
        reader.loop_budget.max_input = 3500
        messages = [dict(role='system', content='固定提示' * 100), message]
        reader.compact_history(messages, [], {})
        self.assertLessEqual(estimate_tokens(reader.loop_budget.payload(messages, [], {})), 3500)
        shown = json.loads(messages[1]['content'])
        self.assertEqual(len(shown['results']), 10)
        reader.input_sent(messages)
        self.assertEqual(len(reader.delivery.kb_content), 10)
        for hit in shown['results']:
            ref, reason = gate._delivered_basis(None, 'run', self.registry,
                dict(source_ref=hit['source_ref']), reader.delivery)
            self.assertIsNone(reason)
            self.assertEqual(ref['excerpt'], hit['content'][:hit['delivered_end']])

    def test_registered_but_unread_or_foreign_source_never_qualifies(self):
        reader, _ = self.fixture()
        payload, _ = self.sent_tool(reader, 'search_skill_kb', {'query': '指南'})
        ref = payload['results'][0]['source_ref']
        raw = self.draft(reader, [ref, 'src1-foreign'])
        result = reader.finish(raw)
        issue = result['output_object']['issues'][0]
        self.assertEqual(issue['basis_refs'], [])
        self.assertEqual(issue['basis_status'], 'unverified')
        self.assertEqual([r['reason_code'] for r in issue['basis_rejections']],
            ['basis_not_delivered_to_model', 'basis_not_returned_this_run'])

    def test_default_knowledge_block_delivers_originals_then_reuses_same_receipts(self):
        seed, _ = self.fixture()
        self.hits(3, '合成指南原文：必须核对时机、疗程和剂量。')
        version = dict(input_schema=INPUT, material_inputs={}, skill_config_json=dict(
            record_reading_contract=CONTRACT, material_plan=plan([
                declaration('knowledge.topic_search', dict(queries=['围手术期用药'], top_k=3))])))
        reader = RecordSkillInput(conn=seed.conn, run_id='run', context=self.context,
            version=version, tool_set=seed.tool_set, registry=self.registry,
            loop_budget=seed.loop_budget, prompt='system', user_input='check')
        knowledge = next(m for m in reader.materials if m['block_id']=='knowledge.topic_search')
        refs = [h['source_ref'] for h in knowledge['items']]
        self.assertEqual(len(refs), 3)
        for item in knowledge['items']:
            self.assertTrue(item['content'].strip())
            self.assertEqual(gate._delivered_basis(None, 'run', self.registry,
                dict(source_ref=item['source_ref']), reader.delivery)[1], 'basis_not_delivered_to_model')
        reader.input_sent([reader.message()])
        payload, message = self.sent_tool(reader, 'search_skill_kb', dict(query='用药时机', top_k=3))
        self.assertEqual([h['source_ref'] for h in payload['results']], refs)
        reader.input_sent([message])
        raw = self.draft(reader, refs)
        result = reader.finish(raw)
        self.assertEqual(result['output_object']['issues'][0]['basis_status'], 'source_verified')
        self.assertEqual(result['audit']['rejections'], [])

    def test_finalizer_delivers_bounded_new_results_with_receipts(self):
        reader, _ = self.fixture()
        self.hits()
        _, message = self.sent_tool(reader, 'search_skill_kb', dict(query='指南', top_k=10))
        reader.loop_budget.max_input = 3500
        seen = []
        def model(messages, tools, **kwargs):
            seen.extend(copy.deepcopy(messages))
            return dict(content=json.dumps(self.empty_report()), finish_reason='stop')
        final = reader.loop_budget.finalize([message], call_model=model, kwargs={}, reason='input_cap')
        self.assertNotIn('failure', final['audit'])
        self.assertEqual(final['audit']['compressed_results'], 0)
        self.assertEqual(len(reader.delivery.kb_content), 10)
        self.assertLessEqual(estimate_tokens(reader.loop_budget.payload(seen, [], {})), 3500)

    def test_compacted_old_kb_keeps_all_previously_delivered_text(self):
        reader, _ = self.fixture()
        self.hits()
        _, message = self.sent_tool(reader, 'search_skill_kb', dict(query='指南', top_k=10))
        reader.input_sent([message])
        original_delivery = copy.deepcopy(reader.delivery.kb_content)
        reader.loop_budget.max_input = 3500
        messages = [message]
        reader.compact_history(messages, [], {})
        reader.input_sent(messages)
        self.assertEqual(reader.delivery.kb_content, original_delivery)

    def test_malformed_issue_prose_is_local_and_preserves_its_content_in_gaps(self):
        reader, _ = self.fixture()
        raw = self.draft(reader, [])
        raw['issues'].append(dict(raw['issues'][0], problem=None))
        result = reader.finish(raw)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['issues']), 1)
        gap = next(g for g in result['output_object']['gaps'] if 'removed_issue' in g)
        self.assertEqual(gap['removed_issue'], raw['issues'][1])
        self.assertIn('问题正文或引用写法不对', gap['detail'])
