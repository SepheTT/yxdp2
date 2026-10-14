"""Original middle-retest failure shapes, with offline authority boundaries."""
from tests.support.node_test_result import assert_node_tests_passed
import asyncio
import copy
import json
import subprocess
from pathlib import Path
import unittest
import uuid
from types import SimpleNamespace
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

from app.schemas.skill_runs import SkillRunCreateRequest
from app.schemas.reviews import CreateReviewRequest, RuntimeOptions
from app.services import review_service, skill_run_router_service as router
from app.services import document_retrieval_gateway as gateway
from app.services import case_runner_resource_service as resources
from app.core.database import get_conn
from app.services import source_qa_service as qa
from app.services import source_qa_contract as contract
from app.services import document_source_limited_explanation_service as explanation
from app.services import llm_registry_service as registry
from app.services import authoring_model_governance as governance
from app.services import general_authoring_session_service as authoring


class ReviewScopeFreezeTests(unittest.TestCase):
    def freeze(self, request, readable=('a', 'b')):
        payload = SkillRunCreateRequest(skill_id='skill', **request)
        options = router._build_case_runtime_options(payload)
        review_service._freeze_review_kb_scope(MagicMock(), options, list(readable))
        self.assertNotIn('kb_scope', options['skill_run_context'])
        self.assertNotIn('kb_scope', options)
        with patch.object(gateway, 'fetch_one', return_value={'run_state': {
                'owner_user_id': 'u', 'runtime_options_json': options}}):
            pins, version = gateway._resolve_run_constraints(MagicMock(),
                gateway.AuthorizationContext(kind='review_run', actor_user_id='u', persisted_run_id='run'),
                actor_user_id='u', is_admin=False)
        self.assertEqual(pins, set(options['_accessible_kb_doc_ids']))
        self.assertIsNone(version)
        return options

    def test_omitted_scope_freezes_readable_ids_once(self):
        self.assertEqual(self.freeze({})['_accessible_kb_doc_ids'], ['a', 'b'])
        self.assertEqual(self.freeze({'kb_scope': {}})['_accessible_kb_doc_ids'], ['a', 'b'])

    def test_explicit_empty_is_empty_and_resource_consumer_does_not_expand(self):
        options = self.freeze({'kb_scope': {'doc_ids': []}})
        self.assertEqual(options['_accessible_kb_doc_ids'], [])
        with patch.object(resources, 'fetch_all', return_value=[{'doc_id':'a', 'folder_id':'f'}]):
            scope, _ = resources._resolve_reference_scope(MagicMock(), skill_id='skill', runtime_context=options)
        self.assertEqual(scope['doc_ids'], [])

    def test_requested_docs_are_intersected_not_granted(self):
        self.assertEqual(self.freeze({'kb_scope': {'doc_ids':['a', 'denied']}})['_accessible_kb_doc_ids'], ['a'])

    def test_collection_is_resolved_at_creation_and_acl_intersected(self):
        with patch.object(review_service, 'fetch_all', return_value=[{'doc_id':'b'}, {'doc_id':'denied'}]) as fetch:
            result = self.freeze({'kb_scope': {'collection_ids':['folder']}})
        self.assertEqual(result['_accessible_kb_doc_ids'], ['b'])
        self.assertEqual(fetch.call_args.args[2], (['folder'],))

    def test_no_readable_documents_stays_empty(self):
        self.assertEqual(self.freeze({}, readable=())['_accessible_kb_doc_ids'], [])

    def test_actual_async_review_creation_persists_only_effective_snapshot(self):
        for request, expected in (({}, ['a','b']), ({'kb_scope':{'doc_ids':[]}}, []),
                                  ({'kb_scope':{'doc_ids':['a','denied']}}, ['a'])):
            payload = SkillRunCreateRequest(skill_id='skill', **request)
            review = CreateReviewRequest(case_name='Synthetic', patient_id_masked='offline', file_ids=[],
                skill_ids=['skill'], runtime_options=RuntimeOptions(**router._build_case_runtime_options(payload)))
            with self.subTest(request=request), ExitStack() as stack:
                patches = {
                    '_resolve_review_input':(['offline'], ['skill']),
                    '_resolve_selected_skill_snapshots':[], '_load_files':[],
                    '_validate_review_launch_input':None, '_apply_engine_routing':'medical_strict',
                    '_assert_kb_bindings_ready':None, '_ensure_review_case':('case',1),
                    '_append_review_terminal_event':None,
                }
                for name, value in patches.items():
                    stack.enter_context(patch.object(review_service,name,return_value=value))
                saved = stack.enter_context(patch.object(review_service,'execute'))
                queued = stack.enter_context(patch.object(review_service,'_enqueue_review_workflow_job',new_callable=AsyncMock))
                stack.enter_context(patch('app.services.library_access_service.resolve_readable_doc_ids',return_value=['a','b']))
                stack.enter_context(patch('app.services.auth_service.get_user_by_id',return_value={'role':'member'}))
                stack.enter_context(patch('app.services.system_settings_service.get_kb_default_pdf_parse_strategy',return_value='pymupdf'))
                _, status = review_service.create_review_async(MagicMock(), review, user_id='u')
                self.assertEqual(status,'queued'); queued.assert_awaited_once()
                persisted = json.loads(saved.call_args.args[2][9])
                self.assertEqual(persisted['_accessible_kb_doc_ids'], expected)
                self.assertNotIn('kb_scope', persisted['skill_run_context'])

    def test_original_175_doc_default_does_not_create_conflicting_empty_scope(self):
        docs = ['offline-doc-'+str(index) for index in range(175)]
        self.assertEqual(self.freeze({}, readable=docs)['_accessible_kb_doc_ids'], docs)

    def test_frozen_scope_cannot_bypass_current_acl_or_later_expand(self):
        # Only B remains authorized; C was readable later but was never frozen.
        with patch.object(gateway, 'fetch_one', side_effect=[
             {'user_id':'u','role':'member','is_active':True}, {'run_state': {
                'owner_user_id':'u','runtime_options_json':{'_accessible_kb_doc_ids':['a','b']}}}]), \
             patch.object(gateway,'resolve_readable_doc_ids',return_value=['b','c']), \
             patch.object(gateway,'filter_default_doc_ids',side_effect=lambda conn, ids, **kw:(ids,[])), \
             patch.object(gateway,'persisted_history_doc_ids',return_value=[]), \
             patch.object(gateway,'resolve_document_version_scope',return_value=gateway.DocumentVersionScope()) as resolved:
            gateway.resolve_retrieval_scope(MagicMock(), gateway.AuthorizationContext(
                kind='review_run',actor_user_id='u',persisted_run_id='run'), gateway.RequestedScope(all_readable=True))
        self.assertEqual(resolved.call_args.args[1], ['b'])

    def test_existing_persisted_conflict_still_fails_closed(self):
        with patch.object(gateway, 'fetch_one', return_value={'run_state': {
            'owner_user_id':'u', 'runtime_options_json': {'skill_run_context':{'kb_scope':{'doc_ids':[]}},
                                                       '_accessible_kb_doc_ids':['a']}}}):
            with self.assertRaisesRegex(gateway.DocumentRetrievalGatewayError, 'persisted_run_scope_conflict'):
                gateway._resolve_run_constraints(MagicMock(), gateway.AuthorizationContext(
                    kind='review_run', actor_user_id='u', persisted_run_id='run'), actor_user_id='u', is_admin=False)


class RecognitionPolicyContractTests(unittest.TestCase):
    def authority(self, recognition=True):
        return {'documents':[{'document_ref':'d', 'document_title':'蓝星资料'}],
            'units':[{'unit_ref':'s1', 'document_ref':'d', 'source_type':'paragraph',
                      'text':'储存温度10–20℃', 'page_no':1,
                      **({'evidence_recognition':{'origin':'program_recognized','human_review':'unknown'}} if recognition else {})}]}

    def test_plain_text_recognition_binds_exact_global_policy(self):
        authority = self.authority(); before = copy.deepcopy(authority)
        view, binding = explanation.evidence_model_view(authority, system_prompt='核查\n\n'+explanation.POLICY)
        self.assertEqual(authority, before)
        self.assertNotIn('structural_ref', view['units'][0])
        self.assertEqual(view['units'][0]['evidence_recognition'], authority['units'][0]['evidence_recognition'])
        self.assertNotIn('recognition_policy', view['units'][0])
        self.assertEqual(binding['global_policy_hash'], explanation._object_hash(explanation.POLICY))
        self.assertEqual(binding['global_policy_utf8_bytes'], len(explanation.POLICY.encode()))
        self.assertEqual(binding['global_policy_location'], 'system_prompt_suffix')

    def test_plain_text_requires_exact_once_suffix(self):
        for suffix in ('', explanation.POLICY+'changed', explanation.POLICY+'\n\n'+explanation.POLICY):
            with self.subTest(suffix=suffix[:20]), self.assertRaisesRegex(ValueError, 'model_view_policy_invalid'):
                explanation.evidence_model_view(self.authority(), system_prompt='核查\n\n'+suffix)

    def test_node_consumer_contract_for_table_paragraph_and_heading(self):
        # Include both ends in offline_manifest, using the built tracked runtime.
        root = Path(__file__).resolve().parents[3]
        completed = subprocess.run(['node', '--test', '--test-name-pattern=deduplicated',
            'dist/test/isolated-review-context.test.js'], cwd=root/'agent-runtime',
            capture_output=True, text=True, timeout=30)
        assert_node_tests_passed(self, completed, expected_names=tuple(
            'deduplicated '+kind+' review binds the single global policy without losing recognition status'
            for kind in ('table_row', 'paragraph', 'heading')
        ))

    def test_without_recognition_has_no_policy_binding(self):
        _, binding = explanation.evidence_model_view(self.authority(False), system_prompt='核查')
        self.assertIsNone(binding['global_policy_hash'])
        self.assertIsNone(binding['global_policy_location'])
        self.assertEqual(binding['global_policy_utf8_bytes'], 0)


class SelfContainedCompletenessTests(unittest.TestCase):
    def parse(self, value, *, allowed=True, complete=True, sources=None):
        return contract.parse_answer(json.dumps(value), sources or {}, transport_complete=complete,
                                     allow_self_contained=allowed)

    def test_original_followup_without_completeness_is_host_completed(self):
        result = self.parse({'kind':'answer','body':'刚才的结果是5，乘以2等于10。','basis':'self_contained'})
        self.assertEqual(result['completeness'], 'answered')
        self.assertEqual(result['source_ids'], [])

    def test_followup_generation_loop_publishes_without_correction_call(self):
        frozen = contract.freeze(question='再乘2', actor='u', session_id='s', context={},
            history=[{'role':'user','content':'2加3'}, {'role':'assistant','content':'5'}], scope={})
        finished = MagicMock()
        async def stream(*args, **kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            self.assertEqual(payload['history_for_understanding_only'], frozen['history'])
            yield SimpleNamespace(type='text', data=json.dumps(
                {'kind':'answer','body':'刚才的结果是5，乘以2等于10。','basis':'self_contained'}))
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason':'stop'})
        target = SimpleNamespace(model_name='qwen3.8-27b', qwen36_thinking_mode='off',
            api_base='https://unused.invalid', task_name='default_agent_turn_v1', resolved=None)
        with patch.object(qa, 'get_conn', return_value=MagicMock()), patch.object(qa, 'revalidate'), \
             patch('app.llm.chat_stream.stream_chat_completion_to_target', side_effect=stream) as outbound:
            result = asyncio.run(qa.execute_source_qa(frozen, turn_id='t', token='x', runtime_run_id='r',
                checkpoint_fn=MagicMock(), finish_fn=finished, resolve_target=lambda **kw: target))
        self.assertTrue(result['completed'])
        self.assertEqual(outbound.call_count, 1)
        self.assertEqual(finished.call_args.args[2]['completeness'], 'answered')
        self.assertEqual(finished.call_args.args[2]['source_ids'], [])

    def test_original_shape_remains_policy_and_transport_gated(self):
        value = {'kind':'answer','body':'10','basis':'self_contained'}
        for kwargs in ({'allowed':False}, {'complete':False}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError): self.parse(value, **kwargs)

    def test_document_answer_still_requires_completeness_and_citations(self):
        for value in ({'kind':'answer','body':'资料[S1]'}, {'kind':'answer','body':'资料','completeness':'answered'}):
            with self.subTest(value=value), self.assertRaises(ValueError): self.parse(value, sources={'S1':{}})
        self.assertEqual(self.parse({'kind':'answer','body':'资料[S1]','completeness':'answered'}, sources={'S1':{}})['source_ids'], ['S1'])

    def test_self_contained_cannot_smuggle_citation_fields_or_invalid_completeness(self):
        base = {'kind':'answer','body':'10','basis':'self_contained'}
        for value in ({**base,'extra':True}, {**base,'body':'10[S1]'}, {**base,'completeness':None}):
            with self.subTest(value=value), self.assertRaises(ValueError): self.parse(value, sources={'S1':{}})


class QualifiedRouteSeedTests(unittest.TestCase):
    def test_missing_route_prefers_qualified_model_over_unqualified_default(self):
        with patch.object(registry, 'fetch_one', side_effect=[None, {'model_id':'qualified'}]) as fetch, \
             patch.object(registry, 'fetch_all', return_value=[{'model_id':'default'}, {'model_id':'qualified'}]), \
             patch.object(governance, 'authoring_model_is_qualified', side_effect=[False, True]) as qualifies, \
             patch.object(registry, '_require_active_model') as active, \
             patch.object(registry, '_bump_config_version', return_value=12), patch.object(registry, '_after_config_write'):
            result = registry.ensure_general_authoring_task_route(MagicMock())
        self.assertEqual(result['model_id'], 'qualified')
        self.assertTrue(result['changed'])
        self.assertEqual(qualifies.call_count, 2)
        self.assertEqual(active.call_args.args[1], 'qualified')
        self.assertEqual(fetch.call_args.args[2][1], 'qualified')

    def test_fallback_logs_need_for_qualification_without_fabricating_it(self):
        with patch.object(registry, 'fetch_one', side_effect=[None, {'model_id':'default','capabilities':['chat']}, {'model_id':'default'}]), \
             patch.object(registry, 'fetch_all', return_value=[]), patch.object(registry, '_require_active_model'), \
             patch.object(registry, '_bump_config_version', return_value=12), patch.object(registry, '_after_config_write'), \
             self.assertLogs(registry.logger, level='WARNING') as logs:
            self.assertEqual(registry.ensure_general_authoring_task_route(MagicMock())['model_id'], 'default')
        self.assertIn('需先完成资格评测', '\n'.join(logs.output))

    def test_unqualified_readiness_explains_required_action(self):
        with patch.object(authoring, '_resolve_route', return_value=MagicMock()), \
             patch.object(authoring, 'route_is_qualified', return_value=False):
            result = authoring.authoring_readiness(MagicMock(), store=MagicMock())
        self.assertFalse(result['authoring_ready'])
        self.assertEqual(result['reason_code'], 'authoring_model_unqualified')
        self.assertIn('需先完成资格评测', result['message'])


class QualifiedRouteSeedPGTests(unittest.TestCase):
    def seed_models(self, conn):
        conn.execute("DELETE FROM llm_task_routing WHERE task_name=%s", (registry.GENERAL_CAPABILITY_AUTHORING_ROUTE,))
        conn.execute("UPDATE llm_model_registry SET status='disabled', is_default_chat=false")
        prefix = 'retest-' + uuid.uuid4().hex
        provider = prefix + '-provider'
        conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,provider_type,api_base,
            api_key_cipher,api_key_kid,status) VALUES(%s,%s,'Offline','openai_compatible','https://unused.invalid',
            'offline-not-a-key','offline','enabled')""", (provider, provider))
        models = {key:prefix+'-'+key for key in ('default','incomplete','qualified','disabled')}
        for key, model in models.items():
            conn.execute("""INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,
                capabilities,status,is_default_chat,sort_order) VALUES(%s,%s,%s,%s,'Offline','["chat"]',%s,%s,%s)""",
                (model, provider, model, key+'-offline', 'disabled' if key=='disabled' else 'enabled', key=='default',
                 5 if key=='qualified' else 0))
        version = registry._write_config_snapshot(conn)
        return provider, models, version

    def health(self, conn, provider, model, version, *, passed=True, missing=(), date='2026-10-08'):
        cases = [{'suite':governance.QUALIFICATION_SUITE, 'case':case, 'passed':True}
                 for case in sorted(governance.QUALIFICATION_CASES-set(missing))]
        conn.execute("""INSERT INTO llm_capability_health(health_id,provider_id,model_id,config_version,
            gate_phase,passed,case_results,created_at) VALUES(%s,%s,%s,%s,'manual',%s,%s::jsonb,%s)""",
            (uuid.uuid4().hex,provider,model,version,passed,json.dumps(cases),date))

    def test_latest_failed_incomplete_disabled_are_skipped_and_route_preserved(self):
        with get_conn() as conn:
            provider, models, version = self.seed_models(conn)
            self.health(conn, provider, models['default'], version, date='2026-10-01')
            self.health(conn, provider, models['default'], version, passed=False)
            self.health(conn, provider, models['incomplete'], version, missing=('workflow_v2_build',))
            self.health(conn, provider, models['disabled'], version)
            self.health(conn, provider, models['qualified'], version)
            count = conn.execute('SELECT count(*) FROM llm_capability_health').fetchone()['count']
            result = registry.ensure_general_authoring_task_route(conn)
            self.assertEqual(result['model_id'], models['qualified'])
            self.assertTrue(result['changed'])
            # Qualifications survive the route-only config-version bump.
            self.assertTrue(governance.authoring_model_is_qualified(conn, models['qualified']))
            conn.execute("UPDATE llm_model_registry SET model_name='changed' WHERE model_id=%s", (models['qualified'],))
            self.assertFalse(governance.authoring_model_is_qualified(conn, models['qualified']))
            self.assertEqual(registry.ensure_general_authoring_task_route(conn),
                             {'changed':False, 'model_id':models['qualified']})
            self.assertEqual(conn.execute('SELECT count(*) FROM llm_capability_health').fetchone()['count'], count)
            conn.rollback()

    def test_stale_configuration_or_no_passed_latest_record_falls_back(self):
        with get_conn() as conn:
            provider, models, version = self.seed_models(conn)
            self.health(conn, provider, models['qualified'], version)
            conn.execute("UPDATE llm_model_registry SET model_name='changed' WHERE model_id=%s", (models['qualified'],))
            with self.assertLogs(registry.logger, level='WARNING') as logs:
                result = registry.ensure_general_authoring_task_route(conn)
            self.assertEqual(result['model_id'], models['default'])
            self.assertIn('需先完成资格评测', '\n'.join(logs.output))
            self.assertFalse(governance.authoring_model_is_qualified(conn, models['default']))
            conn.rollback()
