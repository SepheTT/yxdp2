"""v7 synthetic clinical, exact-definition and concurrent search regressions."""
from tests.support import test_env  # noqa: F401
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.ppi_review_content import clinical_policy_facts, load_content
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services import general_workflow_v2_executors as ex, general_workflow_v2_service as v2
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from tests.unit import test_ppi_clinical_policy as fixtures
from tests.unit.test_ppi_gastritis_retrieval import CLAUSE, DOC


class PPIv7Tests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClinicalPolicyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.p = self.fixture.f.prescription
        self.p['fields']['age'] = '40岁'
        self.fixture.partner('维生素C片')

    def facts(self, diagnosis):
        self.fixture.diagnosis(diagnosis)
        return clinical_policy_facts(self.p, 'v7')

    def indication(self, deliveries=None):
        kw = {} if deliveries is None else {'deliveries': deliveries}
        result = self.fixture.f.run_contract(content_version='v7', **kw)
        return next(c for c in result['checks'] if c['check_key'] == 'indication')

    def test_all_uncertainty_markers_use_confirmed_gastritis_and_acute_course(self):
        self.fixture.evidence(CLAUSE, DOC, 8)
        for marker in load_content('v7')['institution_policy']['diagnosis_syntax']['uncertainty_markers']:
            with self.subTest(marker=marker):
                f = self.facts('慢性胃炎（' + marker + '）')
                self.assertEqual(f['disease_diagnoses'], ['慢性胃炎'])
                self.assertEqual(f['excluded_diagnoses'], [])
                self.assertEqual(f['duration_policy']['classification'], 'chronic')
                self.assertEqual(self.indication()['verdict'], '合理')
                self.assertNotIn('uncertain_diagnosis_excluded', f['triggered_rules'])
                self.assertEqual(self.facts(marker + '急性胃炎')['duration_policy']['classification'], 'acute')
        self.assertEqual(self.facts('不能排除慢性胃炎')['disease_diagnoses'], ['慢性胃炎'])
        self.assertEqual(self.facts('不除外胃溃疡')['disease_diagnoses'], ['胃溃疡'])
        self.assertEqual(self.facts('否认慢性胃炎')['disease_diagnoses'], [])
        self.assertEqual(self.facts('无症状慢性胃炎')['excluded_diagnoses'], [])
        self.facts('慢性胃炎可疑')
        self.assertEqual(self.indication(deliveries=())['verdict'], '需人工')

    def test_symptoms_cannot_be_promoted_to_fd_and_unknown_disease_stays_open(self):
        for symptom in ('腹痛', '上腹痛', '腹胀', '恶心', '呕吐', '腹泻', '消化不良症状', '腹痛？'):
            with self.subTest(symptom=symptom):
                f = self.facts(symptom)
                self.assertEqual(f['disease_diagnoses'], [])
                self.assertTrue(f['symptom_diagnoses'])
                self.assertEqual(f['required_verdict'], '不合理')
                self.fixture.indication().update(verdict='合理', reason='功能性消化不良（以上腹痛为主要症状）')
                self.assertEqual(self.indication()['verdict'], '不合理')
                self.assertEqual(self.indication(deliveries=())['verdict'], '需人工')
        for d in ('功能性消化不良', '未分类疾病', '腹痛；胃溃疡？'):
            f = self.facts(d)
            self.assertIsNone(f['required_verdict'])
            self.assertTrue(f['disease_diagnoses'])
        self.assertEqual(self.facts('消化不良性疾病')['symptom_diagnoses'], [])
        self.facts('腹痛')
        self.fixture.partner('阿司匹林肠溶片')
        self.assertIsNone(clinical_policy_facts(self.p, 'v7')['required_verdict'])

    def test_only_ppi_scope_and_co_medications_remain_visible(self):
        self.facts('慢性胃炎疑似')
        c = load_content('v7')
        for check in c['checks']:
            self.assertIn('不评价其他药物方案', check['instruction'])
        d = fixed_definition([DOC], content_version='v7')
        prompt = d['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template']
        self.assertIn('抗菌药数量', prompt)
        self.assertIn('症状不等于功能性消化不良诊断', prompt)
        self.assertNotIn('uncertain_diagnosis_excluded', prompt)
        material = json.loads(clinical_item(self.p, content_version='v7')['judgement'])
        self.assertEqual(len(material['medications']), len(self.p['medications']))

    def test_exact_hash_only_concurrency_is_configurable_and_legacy_stays_exact(self):
        for count in (1, 6, 9, 60):
            d = fixed_definition([DOC], content_version='v7', max_concurrency=count)
            self.assertEqual(definition_content_version(d), 'v7')
            self.assertNotEqual(v2.validate_general_workflow_v2_definition(workflow_definition=d)[0], 'error')
            changed = deepcopy(d)
            changed['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template'] += 'tampered'
            self.assertIsNone(definition_content_version(changed))
            self.assertEqual(v2.validate_general_workflow_v2_definition(workflow_definition=changed)[0], 'error')
        for count in (True, 0, 61, '6'):
            with self.assertRaises(ValueError): fixed_definition([DOC], content_version='v7', max_concurrency=count)
        for version in ('v1','v2','v3','v4','v5','v6'):
            d = fixed_definition([DOC], content_version=version)
            self.assertEqual(definition_content_version(d), version)
            d['nodes'][2]['config']['max_concurrency'] = 6
            self.assertIsNone(definition_content_version(d))
            self.assertEqual(v2.validate_general_workflow_v2_definition(workflow_definition=d)[0], 'error')
        from app.services.general_workflow_v2_registry import MAX_ITERATION_CONCURRENCY
        self.assertEqual(MAX_ITERATION_CONCURRENCY, 4)

    def test_base_registry_concurrent_idempotent_mint_and_distinct_refs(self):
        registry = HostReceiptRegistry(request_id='synthetic', run_id='synthetic')
        barrier = threading.Barrier(8)
        def mint(i):
            barrier.wait(5)
            return registry.mint(document_id=DOC, document_name='合成指南', usage='formal_evidence',
                runtime_owner='workflow', chunk_id='shared' if i < 4 else str(i), page_no=8,
                parse_run_id='p', projection_id='x', excerpt='合成依据')
        with ThreadPoolExecutor(max_workers=8) as pool: receipts = list(pool.map(mint, range(8)))
        self.assertEqual(len({r.source_ref for r in receipts}), 5)
        self.assertEqual(len(registry.receipts), 5)
        self.assertTrue(all(registry.get(r.source_ref).chunk_id == r.chunk_id for r in receipts))

    def retrieval(self, failing=None):
        from app.services import general_task_service as tasks
        definition = fixed_definition([DOC], content_version='v7')
        node = definition['nodes'][2]['config']['body']['nodes'][1]
        ctx = SimpleNamespace(parent_run_id='synthetic-run', parent_skill_id='s', user_id='u', is_admin=False,
            run_purpose='production_review', registry=self.fixture.f.registry,
            table_definition=definition, table_item={'item_key':self.p['item_key'], 'frozen_input_json':json.dumps(self.p)},
            table_cost={}, table_stop=threading.Event(), check_budget=lambda: None,
            manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':[DOC]}}})
        barrier = threading.Barrier(4)
        finished = [threading.Event() for _ in range(4)]
        connections, threads, order = [], [], []
        @contextmanager
        def connect():
            conn = object(); connections.append(conn); yield conn
        ctx.conn_factory = connect
        def build(conn, *args, **kwargs):
            def search(data, **kw):
                threads.append(threading.get_ident()); barrier.wait(5)
                if failing: raise failing
                i = int(data['query'])
                if i < 3: self.assertTrue(finished[i+1].wait(5))
                receipt = ctx.registry.mint(document_id=DOC, document_name='合成指南', usage='formal_evidence',
                    runtime_owner='workflow', chunk_id='search-'+str(i), page_no=8,
                    parse_run_id='synthetic-parse', projection_id='synthetic-projection', excerpt='合成'+str(i),
                    origin_run_id=ctx.parent_run_id)
                order.append(data['query'])
                finished[i].set()
                return json.dumps({'results': [dict(source_ref=receipt.source_ref, content='合成'+str(i), page_no=8)]})
            return [], {'search_skill_kb': search}, []
        with patch.object(tasks, '_build_skill_runtime_tools', side_effect=build), \
             patch('app.services.ppi_review_workflow.retrieval_query_groups', return_value=[(str(i),1) for i in range(4)]), \
             patch('app.services.ppi_io_control.retrieve_policy_evidence', return_value=[]):
            result = ex.exec_knowledge_retrieval(ctx, node, ex.ValueResolver({'query':{'text':ex.RuntimeValue('query')}}))
        self.assertEqual(len(set(threads)), 4)
        self.assertEqual(len(set(connections)), 4)
        self.assertEqual(result.trace['query_count'], 4)
        if not failing:
            self.assertEqual(order,['3','2','1','0'])
            self.assertEqual([p['excerpt'] for p in ctx.table_guideline_passages],['合成'+str(i) for i in range(4)])
        return result

    def test_searches_overlap_with_private_connections_and_local_failures(self):
        self.retrieval()
        self.retrieval(RuntimeError('synthetic-error'))
        self.retrieval(ex.NodeFailure('workflow_retrieval_unavailable'))

    def test_search_does_not_swallow_cancel_or_quota(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        for exc in (ex.RunCancelled(), ProviderQuotaExhausted('Arrearage',400)):
            with self.assertRaises(type(exc)): self.retrieval(exc)


if __name__ == '__main__': unittest.main()
