"""Encounter adapter + real KB tool/receipts/type SQL/delivery/report gate.

Only recall and patient-record storage are fixture transports; no model call.
"""
from tests.support import test_env  # noqa: F401
import json
import os
import uuid
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool
from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
from app.services.material_blocks.label_sections import LabelReader
from app.services import patient_record_result_contract as gate
from tests.unit import test_record_skill_input as record_fixtures


class RecordSkillKBDelivery(unittest.TestCase):
    setUp = record_fixtures.RecordSkillInputTests.setUp
    make = record_fixtures.RecordSkillInputTests.make
    dispatch = record_fixtures.RecordSkillInputTests.dispatch
    empty_report = record_fixtures.RecordSkillInputTests.empty_report
    sent_tool = record_fixtures.RecordSkillInputTests.sent_tool

    def fixture(self, *, doc_type='guideline', text='切皮前应核对预防用药时机。', max_input=48000):
        conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(conn.close)
        schema = 'recordkb_' + uuid.uuid4().hex
        conn.execute(f'CREATE SCHEMA {schema}')
        conn.execute(f'SET search_path TO {schema}')
        conn.execute('''CREATE TABLE kb_documents(doc_id text, doc_type text,
            identity_card_json jsonb, identity_card_draft_json jsonb)''')
        conn.execute('CREATE TABLE skill_kb_bindings(skill_id text,doc_id text,enabled boolean)')
        # Non-label cards may carry a drug topic; that is not product authority.
        conn.execute("INSERT INTO kb_documents VALUES('guide',%s,%s,NULL)",
                     (doc_type, json.dumps({'product': {'generic_name': '抗菌药'}})))
        conn.execute("INSERT INTO skill_kb_bindings VALUES('record-skill','guide',true)")
        bound = [r['doc_id'] for r in conn.execute('''SELECT d.doc_id FROM kb_documents d
            JOIN skill_kb_bindings b USING(doc_id) WHERE b.skill_id='record-skill' AND b.enabled''')]
        reader = self.make()
        reader.conn = conn
        reader.loop_budget.max_input = max_input
        hit = dict(doc_id='guide', doc_title='围手术期指南', chunk_id='guide-chunk', page_no=2,
                   text=text, retrieval_score=.9, exact_evidence_scope=dict(doc_id='guide',
                   retrieval_tier='canonical', active_parse_run_id='parse', active_projection_id='proj'))
        bundle = SimpleNamespace(candidates=(hit,), trace=dict(candidate_count=1,
            context_token_budget=0, provider=dict(provider='hybrid')),
            receipt=dict(retrieval_status='complete'), limitations=())
        self.stack.enter_context(patch('app.services.document_retrieval_gateway.search', return_value=bundle))
        builder = build_search_skill_kb_runtime_tool(conn, skill_id='record-skill', user_id='owner',
            is_admin=False, kb_scope=None, bound_doc_ids=bound, linearrag_trace=[],
            receipt_minter=_build_generic_kb_receipt_minter(self.registry))
        reader.tool_set.executors['search_skill_kb'] = builder.build_executor(
            SimpleNamespace(run_id='run', audit_source_context={}), SimpleNamespace(kb_search_audit=[]))
        return reader, text

    def test_encounter_bound_guideline_and_consensus_reach_basis_refs(self):
        for kind in ('guideline', 'consensus'):
            with self.subTest(kind=kind):
                reader, text = self.fixture(doc_type=kind)
                payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '切皮前'})
                self.assertEqual(payload['total'], 1)
                self.assertEqual(len(payload['results']), 1)
                item = payload['results'][0]
                self.assertNotIn('doc_id', item)  # Actual generic tool wire shape.
                self.assertEqual(item['content'], text)
                ref = item['source_ref']
                self.assertEqual(self.registry.get(ref).document_id, 'guide')
                self.assertNotIn(ref, reader.delivery.kb_content)
                claim = {'source_ref': ref}
                self.assertEqual(gate._delivered_basis(None, 'run', self.registry, claim, reader.delivery)[1],
                                 'basis_not_delivered_to_model')
                reader.input_sent([message])
                resolved, reason = gate._delivered_basis(None, 'run', self.registry, claim, reader.delivery)
                self.assertIsNone(reason)
                self.assertEqual(resolved['excerpt'], text)
                record, record_message = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
                reader.input_sent([record_message])
                draft = self.empty_report()
                draft['facts'] = [dict(fact_id='f', dimension='medication', record_refs=[{'source_ref': 'record'}])]
                draft['issues'] = [dict(problem='核对 {fact:f}', trigger='{fact:f}',
                    reasoning='参照 {basis:' + ref + '}', recommendation='请药师审核',
                    fact_ids=['f'], basis_refs=[claim])]
                # Patient storage is a fixture; KB identity/type SQL above is real.
                result = gate.validate_report(None, 'run', draft, self.registry, model_delivery=reader.delivery)
                self.assertEqual(result['status'], 'success', result['audit'])
                self.assertEqual(result['output_object']['basis_status'], 'source_verified')

    def test_drug_label_stays_behind_exact_product_reader(self):
        reader, _ = self.fixture(doc_type='drug_label')
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '切皮前'})
        self.assertEqual(payload['results'], [])
        self.assertEqual(payload['total'], 0)
        reader.input_sent([message])
        self.assertEqual(reader.delivery.kb_content, {})

    def test_low_budget_delivers_exact_prefix_and_discloses_truncation(self):
        reader, text = self.fixture(text='切皮前应核对预防用药时机。' * 1000, max_input=1200)
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '切皮前'})
        self.assertTrue(payload['results'])
        self.assertIn('kb_content_truncated', payload['limitations'])
        item = payload['results'][0]
        self.assertTrue(item['truncated'])
        self.assertGreater(item['delivered_end'], 0)
        self.assertLessEqual(item['delivered_end'], 600)
        reader.input_sent([message])
        ref = item['source_ref']
        resolved, reason = gate._delivered_basis(None, 'run', self.registry, {'source_ref':ref}, reader.delivery)
        self.assertIsNone(reason)
        self.assertEqual(resolved['excerpt'], text[:item['delivered_end']])
        self.assertNotIn('已截断', reader.delivery.kb_content[ref])

    def test_foreign_or_unknown_receipt_cannot_bypass_label_gate_with_doc_id(self):
        reader, _ = self.fixture(doc_type='drug_label')
        payload = reader.dispatch('search_skill_kb', {'query': '切皮前'}).payload
        receipt = self.registry.receipts[-1]
        # Model-facing doc_id must not replace the host's label identity.
        hits = [dict(doc_id='guide', source_ref=receipt.source_ref, content='原文'),
                dict(doc_id='guide', source_ref='foreign-ref', content='原文')]
        self.assertEqual(LabelReader(reader.conn, 'run', 'owner', self.registry).general_references(hits), [])
