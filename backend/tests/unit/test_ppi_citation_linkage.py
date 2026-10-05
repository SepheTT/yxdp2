"""Offline replay of the real retrieval -> judge -> result path, synthetic text only.

The cancelled run returned five hits per item but zero deliveries. Unlike the
older fixtures, this test uses the production receipt minter (no hand-filled
origin_run_id). Retrieval/ACL boundaries and the model are replaced, not minting,
prompt rendering, or result validation.
"""
import json
import unittest
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services import general_workflow_v2_executors as ex
from app.services import general_task_service as tasks
from app.services import document_retrieval_gateway as gateway
from app.services.ppi_review_workflow import clinical_item, fixed_definition
from tests.unit import test_ppi_review_s1s2 as fixture


class CitationLinkageTests(unittest.TestCase):
    def setUp(self):
        f = fixture.ReviewContractTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.prescription, self.model = f.prescription, f.model
        self.text = '合成指南已交付依据。'
        self.hit = dict(doc_id='synthetic-guideline', doc_title='合成指南',
                        source_chunk_id='synthetic-chunk', page_no=7, text=self.text,
                        exact_evidence_scope={'retrieval_tier': 'canonical',
                            'doc_id': 'synthetic-guideline',
                            'active_parse_run_id': 'synthetic-parse',
                            'active_projection_id': 'synthetic-projection'})
        self.nodes = fixed_definition(['synthetic-guideline'])['nodes'][2]['config']['body']['nodes']
        connection = Mock()
        connection.execute.return_value.fetchone.return_value = None
        self.ctx = SimpleNamespace(parent_skill_id='synthetic-skill', parent_run_id='synthetic-run',
            user_id='synthetic-user', is_admin=True, run_purpose='studio_eval',
            registry=ex.WorkflowReceiptRegistry(request_id='synthetic-turn', run_id='synthetic-run'),
            conn_factory=lambda: nullcontext(connection),
            manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': ['synthetic-guideline']}}},
            table_item={'item_key': self.prescription['item_key'],
                        'frozen_input_json': json.dumps(self.prescription)},
            table_cost={}, table_guideline_refs=frozenset(), table_deliveries=())
        self.resolver = ex.ValueResolver({'query': {'text': ex.RuntimeValue(clinical_item(self.prescription)['query'])}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.prescription))})

    def retrieve(self, hits=None, bundles=None):
        bundle = SimpleNamespace(candidates=hits or [self.hit], receipt={'retrieval_status': 'complete'},
                                 trace={'provider': {}}, limitations=[])
        with patch('app.services.data_table_service.list_skill_data_tables', return_value=[]), \
             patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids', return_value=['synthetic-guideline']), \
             patch.object(tasks, 'fetch_all', return_value=[]), \
             patch.object(gateway, 'search', **({'side_effect': bundles} if bundles else {'return_value': bundle})):
            result = ex.exec_knowledge_retrieval(self.ctx, self.nodes[1], self.resolver)
        self.resolver.outputs['guidelines'] = result.outputs
        return result

    def judge(self, source='[G1]', quote=None):
        model = deepcopy(self.model)
        for check in model['checks']:
            check['basis'] = [{'source_ref': source, 'quote': quote or self.text}]
        model['checks'][0]['verdict'] = '不合理'
        raw = json.dumps({'item_key': model['item_key'], 'checks_json': json.dumps(model['checks'], ensure_ascii=False)}, ensure_ascii=False)
        self.ctx.llm_invoke = Mock(return_value=raw)
        judged = ex.exec_llm(self.ctx, self.nodes[2], self.resolver)
        self.resolver.outputs['judge'] = judged.outputs
        result = ex.exec_table_review_result(self.ctx, self.nodes[3], self.resolver).outputs['object'].value
        return result, self.ctx.llm_invoke.call_args.kwargs['user_message'], judged

    def test_real_minter_binds_origin_and_numbered_passage_without_catalog_duplication(self):
        got = self.retrieve()
        receipt = self.ctx.registry.get(next(iter(got.outputs['text'].refs)))
        self.assertEqual(receipt.origin_run_id, 'synthetic-run')
        result, prompt, judged = self.judge()
        self.assertEqual(len(self.ctx.table_deliveries), 1)
        self.assertEqual(result['verdict'], '不合理')
        self.assertEqual(result['checks'][0]['basis'][0]['source_ref'], receipt.source_ref)
        self.assertIn('[G1]', prompt)
        self.assertEqual(prompt.count(self.text), 1)
        self.assertNotIn('output_preview', judged.trace)

    def test_wrong_quote_unknown_number_and_previous_item_source_are_rejected(self):
        self.retrieve()
        for source, quote in [('[G99]', self.text), ('[G1]', '合成未交付尾段'),
                              ('src1-olditem', self.text)]:
            with self.subTest(source=source):
                result, _, _ = self.judge(source, quote)
                self.assertEqual(result['checks'][0]['verdict'], '需人工')
                self.assertIn('basis_not_delivered_this_item', result['checks'][0]['gap_reasons'])

    def test_same_registry_previous_item_receipt_not_given_to_this_judge(self):
        got = self.retrieve()
        old = next(iter(got.outputs['text'].refs))
        self.ctx.table_item = {**self.ctx.table_item, 'item_key': 'second-item'}
        self.prescription['item_key'] = 'second-item'
        self.model['item_key'] = 'second-item'
        self.resolver.iteration_vars['item'] = ex.RuntimeValue(clinical_item(self.prescription))
        self.retrieve([{**self.hit, 'source_chunk_id': 'second-chunk', 'text': '合成另一段依据。'}])
        result, _, _ = self.judge(old)
        self.assertEqual(result['checks'][0]['verdict'], '需人工')

    def test_registry_keeps_explicit_wrong_origin_invalid(self):
        bad = self.ctx.registry.mint(document_id='synthetic-guideline', document_name='合成指南',
            usage='citation', runtime_owner='workflow', chunk_id='bad-origin', page_no=7,
            parse_run_id='synthetic-parse', projection_id='synthetic-projection',
            excerpt=self.text, origin_run_id='another-run')
        self.assertEqual(bad.origin_run_id, 'another-run')
        from app.services.table_review_result_contract import bind_guideline_delivery, TableReviewProtocolError
        with self.assertRaises(TableReviewProtocolError):
            bind_guideline_delivery(registry=self.ctx.registry, run_id='synthetic-run',
                item_key=self.prescription['item_key'], source_ref=bad.source_ref,
                delivered_text=self.text, allowed_document_ids=frozenset({'synthetic-guideline'}))

    def test_model_is_not_given_catalog_tail_outside_retrieval_payload(self):
        long_hit = {**self.hit, 'text': '字' * 4000 + '合成未交付尾段'}
        self.retrieve([long_hit])
        result, prompt, _ = self.judge('[G1]', '合成未交付尾段')
        self.assertNotIn('合成未交付尾段', prompt)
        self.assertEqual(result['checks'][0]['verdict'], '需人工')

    def test_real_five_hit_shape_all_origins_and_delivery_labels_survive(self):
        hits = [{**self.hit, 'source_chunk_id': f'synthetic-{i}', 'text': f'合成第{i}段依据。'}
                for i in range(5)]
        self.retrieve(hits)
        result, prompt, _ = self.judge('[G3]', '合成第2段依据。')
        self.assertEqual(result['checks'][0]['verdict'], '不合理')
        self.assertEqual(len(self.ctx.table_deliveries), 4)
        for i in range(1, 5):
            self.assertIn(f'[G{i}]', prompt)
        self.assertEqual({d.run_id for d in self.ctx.table_deliveries}, {'synthetic-run'})

    def test_whole_passage_budget_excludes_discarded_receipts(self):
        with patch.object(ex, 'MAX_RETRIEVAL_TEXT_CHARS', 150):
            self.retrieve([{**self.hit, 'source_chunk_id': f'synthetic-{i}'} for i in range(5)])
        self.assertEqual(len(self.ctx.table_guideline_passages), 1)
        result, prompt, _ = self.judge('[G2]')
        self.assertNotIn('[G2]"', prompt.split('处方初评宿主契约')[0])
        self.assertEqual(result['checks'][0]['verdict'], '需人工')

    def test_medication_ids_do_not_substitute_for_all_drug_name_facts(self):
        self.retrieve()
        drug_ref = self.prescription['medications'][-1]['cell_refs']['raw_name']['ref_id']
        check = next(c for c in self.model['checks'] if c['check_key'] == 'ddi_other')
        check['fact_refs'] = [r for r in check['fact_refs'] if r['ref_id'] != drug_ref]
        result, prompt, _ = self.judge()
        checked = next(c for c in result['checks'] if c['check_key'] == 'ddi_other')
        self.assertIn('same_prescription_drug_facts_not_bound', checked['gap_reasons'])
        self.assertIn('适用的溶媒须用fact_refs覆盖同处方全部药名', prompt)

    def test_queries_separate_ppi_core_from_co_medications_and_dispensing(self):
        from app.services.ppi_review_workflow import supplementary_queries
        item = clinical_item(self.prescription)
        supplements = supplementary_queries(self.prescription)
        self.assertNotIn('相互作用', item['query'])
        self.assertIn('相互作用', supplements[0])
        self.assertIn('急诊处方', supplements[1])
        self.assertEqual(len(supplements), 2)

    def test_twelve_passage_budget_reserves_dispensing_evidence(self):
        bundles = []
        for group in range(4):
            hits = [{**self.hit, 'source_chunk_id': f'group-{group}-{i}',
                     'text': f'合成分组{group}第{i}段依据。'} for i in range(5)]
            bundles.append(SimpleNamespace(candidates=hits, receipt={'retrieval_status': 'complete'},
                                           trace={'provider': {}}, limitations=[]))
        self.retrieve(bundles=bundles)
        result, prompt, _ = self.judge('[G12]', '合成分组3第2段依据。')
        self.assertEqual(result['checks'][0]['verdict'], '不合理')
        self.assertEqual(len(self.ctx.table_deliveries), 12)
        self.assertNotIn('合成分组1第3段依据。', prompt)
        self.assertNotIn('合成分组3第3段依据。', prompt)


if __name__ == '__main__':
    unittest.main()


class PartialRetrievalFailureTests(CitationLinkageTests):
    """Run 9: one failing query group failed whole prescriptions (5/60)."""

    def _bundles(self, failing):
        bundles = []
        for group in range(4):
            if group in failing:
                bundles.append(RuntimeError('synthetic retrieval outage'))
                continue
            hits = [{**self.hit, 'source_chunk_id': f'g{group}-{i}', 'text': f'合成分组{group}第{i}段。'} for i in range(2)]
            bundles.append(SimpleNamespace(candidates=hits, receipt={'retrieval_status': 'complete'},
                                           trace={'provider': {}}, limitations=[]))
        return bundles

    def test_one_failed_query_group_keeps_the_other_passages(self):
        with self.assertLogs(ex.logger, level='WARNING') as logs:
            result = self.retrieve(bundles=self._bundles({1}))
        self.assertGreater(len(result.outputs['hits'].value), 0)
        self.assertIn('1/4 query groups failed', ''.join(logs.output))

    def test_all_query_groups_failing_still_fails_the_item(self):
        with self.assertRaises(ex.NodeFailure):
            self.retrieve(bundles=self._bundles({0, 1, 2, 3}))
