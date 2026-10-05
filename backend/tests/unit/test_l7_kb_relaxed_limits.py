"""Measured limits and synthetic delivery regressions; no real model calls."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from unittest.mock import patch

from app.services.material_blocks.run_budget import LIMITS, RunBudget, estimate_tokens
from app.services.material_blocks.runtime import select_materials, first_messages
from app.services.material_blocks.assembly import DeliverySet
from tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle


def packet(block, items, originals=()):
    return dict(block_id=block, items=items, originals=list(originals),
        coverage=dict(expected_count=len(items), delivered_count=len(items), pending_count=0),
        gaps=[], source_refs=[], delivery=dict(material_id=block, payload_hash='0'*64, chars=0))


def weight_material():
    text = '体重29kg'
    source = dict(source_ref='weight-original', start=0, end=len(text))
    return packet('record.basics', [dict(fact_id='weight', dimension='other', fields=dict(name='体重', value='29kg'),
        record_refs=[dict(source_ref=source['source_ref'], subrange=dict(start=0, end=len(text)))])],
        [dict(text=text, source=source)])


class RelaxedLimitsTests(unittest.TestCase):
    def test_measured_limits_leave_call_caps_unchanged(self):
        for key, value in dict(max_prompt_tokens=48000, max_total_prompt_tokens=360000,
                              max_run_seconds=900, stop_supplement_seconds=720,
                              max_outer_model_attempts=5, max_model_attempts_total=12,
                              max_qa_model_attempts=6, max_kb_queries_total=3,
                              max_supplement_rounds=2, max_supplement_calls=4).items():
            self.assertEqual(LIMITS[key], value, key)
        from app.services.deep_agent_tool_runtime_service import _PATIENT_RECORD_REPORT_MAX_TOKENS
        self.assertEqual(_PATIENT_RECORD_REPORT_MAX_TOKENS, 16384)

    def test_weight_original_survives_optional_expansion_in_any_declaration_order(self):
        optional = packet('record.original_pages', [dict(text='可选扩展' * 1800)])
        for materials in ([optional, weight_material()], [weight_material(), optional]):
            with self.subTest(order=[m['block_id'] for m in materials]):
                selected = select_materials(materials, 'p', 'u', [], RunBudget(dict(max_prompt_tokens=2400)))
                delivery = DeliverySet({})
                delivery.activate(selected)
                self.assertIn('weight', delivery.facts)
                self.assertTrue(delivery.allows('weight-original', 0, len('体重29kg')))
                self.assertIn('体重29kg', str(first_messages('p', 'u', selected)))

    def test_unavoidable_weight_omission_is_a_named_gap_and_never_a_receipt(self):
        weight = weight_material()
        weight['originals'][0]['text'] += '原文' * 4000
        selected = select_materials([weight], 'p', 'u', [], RunBudget(dict(max_prompt_tokens=1600)))
        self.assertTrue(any(g.get('field') == '体重' and g.get('code') == 'required_fact_not_delivered'
                            for g in selected[0]['gaps']))
        delivery = DeliverySet({}); delivery.activate(selected)
        self.assertNotIn('weight', delivery.facts)
        self.assertFalse(delivery.allows('weight-original', 0, 6))

    def test_skipped_repeat_of_a_delivered_field_is_not_a_missing_fact(self):
        # L7 2026-10-05: age was delivered once, a later repeat did not fit and
        # was reported as "必需事实未交付：年龄"; the model then checked nothing.
        from app.services.material_blocks.assembly import drop_satisfied_required_gaps
        material = weight_material()
        material['gaps'] = [dict(code='required_fact_not_delivered', field='体重', fact_id='weight-2', detail='block_budget'),
                            dict(code='required_fact_not_delivered', field='性别', fact_id='sex', detail='block_budget')]
        drop_satisfied_required_gaps(material)
        self.assertEqual([g['field'] for g in material['gaps']], ['性别'])

    def test_declared_required_labs_survive_optional_material(self):
        lab = weight_material()
        lab.update(block_id='record.key_labs', required_fact_ids=['weight'])
        lab['items'][0]['fields']['name'] = '肌酐'
        optional = packet('record.original_pages', [dict(text='可选扩展'*1800)])
        selected = select_materials([optional, lab], 'p', 'u', [], RunBudget(dict(max_prompt_tokens=2400)))
        self.assertEqual(selected[1]['items'][0]['fields']['name'], '肌酐')
        self.assertTrue(selected[1]['originals'])

    def test_patient_chat_recovery_waits_for_900_seconds(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from app.api.v1 import chat
        pending = dict(tool_call_id='call', created_at='2026-10-05T00:00:00Z')
        run = dict(run_id='run', status='running', patient_record_bound=True,
                   created_at='2026-10-05T00:00:01Z', options_json='{"chat_session_id":"session"}')
        session = dict(session_id='session', user_id='owner', session_type='pinned_skill', pinned_skill_id='skill')
        with patch.object(chat, 'fetch_all', side_effect=[[pending], [run]]), \
             patch.object(chat, 'fetch_one', return_value=dict(skill_name='病历检查')), \
             patch.object(chat, 'get_settings', return_value=SimpleNamespace(llm_timeout_seconds=90, sandbox_timeout_seconds=120)), \
             patch.object(chat, '_compute_run_idle_seconds', return_value=899), \
             patch.object(chat, 'execute') as write:
            self.assertEqual(chat._recover_pinned_skill_pending_tool_results(MagicMock(), session), 0)
            write.assert_not_called()

    def test_shared_kb_returns_whole_chunk_and_mints_only_delivered_prefix(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
        for text in ('前文' * 650 + '末尾剂量29mg', '前' * 4000 + '未交付剂量97mg'):
            with self.subTest(chars=len(text)):
                hit = dict(doc_id='doc', doc_title='指南', page_no=1, chunk_id='chunk', text=text)
                minted = []
                def minter(served):
                    minted.append(copy.deepcopy(served)); return 'kb-ref'
                with patch('app.services.document_retrieval_gateway.search', return_value=_gateway_bundle([hit])):
                    result = build_search_skill_kb_payload_executor(object(), skill_id='skill',
                        bound_doc_ids=['doc'], linearrag_trace=[], receipt_minter=minter, actor_user_id='user')({'query':'剂量', '_runtime_general_run_id':'run'})['results'][0]
                if len(text) <= 4000:
                    self.assertEqual(result['content'], text)
                else:
                    self.assertTrue(result['content'].endswith('（已截断）'))
                    self.assertNotIn('97mg', result['content'])
                self.assertEqual(minted[0]['text'], text[:4000])
                self.assertEqual(hit['text'], text)  # identity source stays immutable

    def test_l7_topic_block_and_evidence_token_use_served_raw_text(self):
        from app.services.tool_runtime.kb_delivery import render_chunk
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.material_blocks.registry import BLOCKS
        from app.services.material_blocks.assembly import Preparation
        raw = '已交付' * 500 + '末尾剂量29mg'
        hit = dict(source_ref='kb', **render_chunk(raw))
        material = BLOCKS['knowledge.topic_search'].executor(
            Preparation(lambda *a:dict(ok=True, results=[hit]), RunBudget(), DeliverySet({})),
            BLOCKS['knowledge.topic_search'], dict(queries=['剂量']), BLOCKS['knowledge.topic_search'].max_chars)
        self.assertEqual(material['items'][0]['content'], raw)
        clipped = dict(source_ref='kb', **render_chunk('前'*4000+'未交付97mg'))
        delivery = DeliverySet({}); delivery.receive('search_skill_kb', dict(results=[clipped]))
        self.assertEqual(delivery.kb_content['kb'], '前'*4000)
        token = EvidenceTokenLedger(run_id='run').mint_search_result(tool_name='search_skill_kb', query='剂量', result_index=0, result=clipped)
        self.assertEqual(token.quote_text, '前'*4000)

    def test_ppi_quote_beyond_800_is_accepted_but_unserved_tail_and_notice_are_rejected(self):
        from tests.unit.test_ppi_review_s1s2 import ReviewContractTests
        from app.services.table_review_result_contract import bind_guideline_delivery
        from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text
        case = ReviewContractTests(); case.setUp(); self.addCleanup(case.doCleanups)
        raw = '前文'*650+'已交付剂量29mg'+'后'*3000+'未交付剂量97mg'
        rendered = render_chunk(raw)
        receipt = case.registry.mint(document_id='synthetic-guideline', document_name='合成指南',
            usage='formal_evidence', runtime_owner='workflow', chunk_id='long', page_no=7,
            parse_run_id='synthetic-parse', projection_id='synthetic-projection',
            excerpt=delivered_text(rendered), origin_run_id='synthetic-run')
        case.delivery = bind_guideline_delivery(registry=case.registry, run_id='synthetic-run',
            item_key=case.prescription['item_key'], source_ref=receipt.source_ref,
            delivered_text=delivered_text(rendered), allowed_document_ids=case.allowed)
        for quote, valid in [('已交付剂量29mg', True), ('未交付剂量97mg', False), ('（已截断）', False)]:
            for check in case.model['checks']:
                check['basis'] = [dict(source_ref=receipt.source_ref, quote=quote)]
            result = case.run_contract()
            self.assertEqual(result['verdict'], '合理' if valid else '需人工', quote)

    def test_l7_numeric_audit_accepts_delivered_tail_and_blocks_unserved_numbers(self):
        from tests.unit.test_patient_record_result_contract import PatientRecordResultContracts
        from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text
        from app.services import patient_record_result_contract as gate
        case = PatientRecordResultContracts(); case.setUp(); self.addCleanup(case.doCleanups)
        raw = '前文'*650+'剂量29mg。'+'后'*3000+'剂量97mg。'
        hit = render_chunk(raw)
        receipt = case.registry.mint(document_id='kb', document_name='指南', chunk_id='long', page_no=2,
            parse_run_id='kp', projection_id='proj', excerpt=delivered_text(hit), runtime_owner='tool_runtime',
            usage='citation', origin_run_id='run', channel='search_skill_kb')
        delivery = DeliverySet(case.context)
        delivery.receive('original', case.source)
        delivery.receive('search_skill_kb', dict(results=[dict(source_ref=receipt.source_ref, **hit)]))
        for number, verified in [('29mg', True), ('97mg', False)]:
            draft = copy.deepcopy(case.report)
            draft['issues'][0].update(reasoning='剂量'+number+' {basis:'+receipt.source_ref+'}',
                basis_refs=[dict(source_ref=receipt.source_ref)])
            result = gate.validate_report(None, 'run', draft, case.registry, model_delivery=delivery)
            issue = result['output_object']['issues'][0]
            self.assertEqual(issue['prose_check'], 'matched' if verified else 'unreferenced_mentions')
            self.assertEqual(issue['record_evidence_status'], 'verified' if verified else 'partial')
            self.assertNotIn('97mg', issue['basis_refs'][0]['excerpt'])


if __name__ == '__main__':
    unittest.main()
