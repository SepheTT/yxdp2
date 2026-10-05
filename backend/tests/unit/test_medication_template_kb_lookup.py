"""Synthetic authoring, bound-KB dispatch, delivery and editor budget contracts."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.schemas.general_authoring import GeneralAuthoringModelDraft
from app.services import general_authoring_session_service as sessions, skill_service as skills
from app.services.material_blocks.templates import INPUT, REPORT, TEMPLATES, normalize_material_config
from app.services.tool_runtime import search_skill_kb_tool as kb_tool
from tests.unit import test_patient_record_material_blocks as runtime_fixture
from tests.unit import test_general_authoring_material_templates as creation_fixture
from tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle

# Keep the real resolver available while the shared PG startup fixture patches it.
resolve_bound_doc_ids = kb_tool._resolve_bound_doc_ids


class MedicationTemplateTests(unittest.TestCase):
    def test_authoring_fills_omitted_flag_but_stored_plan_and_explicit_false_survive(self):
        candidate = creation_fixture.template_draft()
        candidate['skill_spec']['material_plan'].pop('medication_kb_lookup')
        candidate['skill_spec']['material_plan']['blocks'].pop()  # Legacy six-block draft.
        spec = candidate['skill_spec']
        stored = dict(template=spec['template'], material_plan=spec['material_plan'])
        before = deepcopy(stored)
        self.assertNotIn('medication_kb_lookup', normalize_material_config(stored, INPUT)['material_plan'])
        self.assertEqual(stored, before)
        parsed = GeneralAuthoringModelDraft.model_validate({k: v for k, v in candidate.items()
            if k not in ('draft_id', 'request_id', 'resources')})
        self.assertTrue(parsed.skill_spec.material_plan['medication_kb_lookup'])
        self.assertEqual(parsed.skill_spec.material_plan['blocks'][-1]['params']['queries'], [candidate['description'][:300]])
        self.assertEqual(sessions.validate_skill_candidate(candidate), [])
        self.assertTrue(candidate['skill_spec']['material_plan']['medication_kb_lookup'])
        candidate['skill_spec']['material_plan']['medication_kb_lookup'] = False
        self.assertEqual(sessions.validate_skill_candidate(candidate), [])
        self.assertFalse(candidate['skill_spec']['material_plan']['medication_kb_lookup'])
        self.assertNotIn('medication_kb_lookup', TEMPLATES[1].default_plan())

    def test_explicit_topic_queries_survive_authoring_and_optional_focus_field_is_not_required(self):
        candidate = creation_fixture.template_draft()
        candidate['skill_spec']['material_plan']['blocks'][-1]['params']['queries'] = ['手术 抗菌药 预防 时机']
        self.assertEqual(sessions.validate_skill_candidate(candidate), [])
        self.assertEqual(candidate['skill_spec']['material_plan']['blocks'][-1]['params']['queries'], ['手术 抗菌药 预防 时机'])
        candidate['skill_spec']['material_plan']['blocks'].pop()
        for block in candidate['skill_spec']['material_plan']['blocks']:
            if block['block'] == 'record.key_labs':
                block['params'].pop('focus', None)
        candidate['skill_spec']['input_schema']['fields'] = [deepcopy(INPUT['fields'][0])]
        self.assertEqual(sessions.validate_skill_candidate(candidate), [])
        self.assertNotIn('focus_ref', candidate['skill_spec']['material_plan']['blocks'][-1]['params'])

    def runtime(self):
        fixture = runtime_fixture.RuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.meta['skill_config_json']['template'] = TEMPLATES[0].reference()
        fixture.meta['skill_config_json']['material_plan']['medication_kb_lookup'] = True
        topic = deepcopy(TEMPLATES[0].default_plan()['blocks'][-1])
        topic['params']['queries'] = ['围手术期 抗菌药 预防 给药时机 疗程']
        fixture.meta['skill_config_json']['material_plan']['blocks'].append(topic)
        return fixture

    def test_host_search_does_not_depend_on_model_topic_selection(self):
        fixture = self.runtime()
        model = Mock(return_value=fixture.response())
        result, steps = fixture.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(model.call_count, 1)
        self.assertEqual(fixture.calls.count('search_skill_kb'), 2)
        self.assertEqual(steps[-1]['host_kb_queries'], 1)
        self.assertEqual(steps[-1]['kb_queries'], 1)

    def test_unbound_kb_never_dispatches_search_and_still_reports(self):
        fixture = self.runtime()
        fixture.tools.executors.pop('search_skill_kb')
        model = Mock(return_value=fixture.response())
        result, steps = fixture.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(model.call_count, 1)
        self.assertNotIn('search_skill_kb', fixture.calls)
        self.assertEqual(steps[-1]['host_kb_queries'], 0)
        self.assertIn('lookup_unavailable', str(result['output_object']['gaps']))

    def test_topic_search_permission_failure_is_not_downgraded_to_missing_evidence(self):
        fixture = self.runtime()
        dispatch = fixture.dispatch
        fixture.dispatch = lambda name, args: (dict(ok=False, error_code='permission_denied')
            if name == 'search_skill_kb' else dispatch(name, args))
        model = Mock(return_value=fixture.response())
        with self.assertRaisesRegex(ValueError, 'MATERIAL_DISPATCH_REJECTED:search_skill_kb:permission_denied'):
            fixture.run_agent(model)
        model.assert_not_called()

    def test_editor_projection_uses_runtime_defaults_and_lowered_limits_without_mutating_version(self):
        for config, seconds in ((dict(template=TEMPLATES[0].reference()), 900),
                (dict(template=TEMPLATES[0].reference(), material_plan={**TEMPLATES[0].default_plan(),
                    'limits': dict(max_run_seconds=300, max_model_attempts_total=7)}), 300)):
            row = dict(skill_config_json=json.dumps(config), input_schema_json=json.dumps(INPUT),
                output_schema_json=json.dumps(REPORT), rule_templates_json='[]', risk_mapping_rules_json='[]',
                compiled_dsl_json='{}', validation_messages_json='[]', runtime_mode='deep_agent',
                execution_protocol='tool_runtime_v1', skill_scope='general', execution_profile='general_flexible',
                agent_policy_json='{"max_steps":10,"timeout_seconds":120}')
            before = deepcopy(row)
            hydrated = skills._hydrate_version(row)
            self.assertEqual(hydrated['material_runtime_limits']['max_run_seconds'], seconds)
            self.assertEqual(hydrated['material_runtime_limits']['max_model_attempts_total'], 12 if seconds == 900 else 7)
            self.assertEqual(row, before)
        row['output_schema_json'] = '{}'
        self.assertIsNone(skills._hydrate_version(row)['material_runtime_limits'])


class BoundKbPG(unittest.TestCase):
    setUpClass = classmethod(creation_fixture.CreationPG.setUpClass.__func__)
    tearDownClass = classmethod(creation_fixture.CreationPG.tearDownClass.__func__)
    setUp = creation_fixture.CreationPG.setUp
    connection = creation_fixture.CreationPG.connection
    readable = creation_fixture.CreationPG.readable
    upload = creation_fixture.CreationPG.upload
    encounter = creation_fixture.CreationPG.encounter
    client = creation_fixture.CreationPG.client

    def test_applied_template_bound_documents_host_drug_and_theme_search_reach_report(self):
        from app.services import general_authoring_service as authoring
        fixture = runtime_fixture.RuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with self.connection() as conn, patch.object(skills, '_run_deep_agent_preflight', return_value=('ready', None)):
            candidate = creation_fixture.template_draft()
            candidate['description'] = '围手术期 抗菌药 预防 给药时机 疗程'
            parsed = GeneralAuthoringModelDraft.model_validate({k: v for k, v in candidate.items()
                if k not in ('draft_id', 'request_id', 'resources')})
            candidate['skill_spec'] = parsed.skill_spec.model_dump()
            created = authoring._apply_deep_agent_skill(conn, draft=candidate,
                user_id=self.owner, is_admin=True)
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (created['version_id'],)).fetchone()
            self.assertTrue(json.loads(row['skill_config_json'])['material_plan']['medication_kb_lookup'])
            self.assertIn('search_skill_kb', json.loads(row['tool_runtime_tools_json'])['enabled_tools'])
            self.assertEqual(skills._hydrate_version(row)['material_runtime_limits']['max_run_seconds'], 900)
            for doc_id, bound, enabled in (('synthetic-guideline', True, True), ('synthetic-disabled', True, False),
                    ('synthetic-unbound', False, True)):
                conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','fixture')", (doc_id,))
                conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,upload_status,parse_status,index_status,
                    is_searchable,kb_tier,created_at) VALUES(%s,'合成围手术期指南','guideline','success','success','success',TRUE,'system','fixture')""", (doc_id,))
                if bound:
                    conn.execute("""INSERT INTO skill_kb_bindings(binding_id,skill_id,doc_id,binding_scope,enabled,binding_role,created_at)
                        VALUES(%s,%s,%s,'skill',%s,'reference','fixture')""", (doc_id, created['skill_id'], doc_id, enabled))
            minted = []
            def mint(hit):
                receipt = fixture.registry.mint(document_id=hit['doc_id'], document_name=hit['doc_title'],
                    chunk_id=hit['chunk_id'], page_no=hit['page_no'], parse_run_id='synthetic-parse',
                    projection_id='synthetic-projection', excerpt=hit['text'], runtime_owner='tool_runtime',
                    usage='citation', origin_run_id='run', channel='search_skill_kb')
                minted.append(receipt)
                return receipt.source_ref
            queries = []
            def retrieval(_conn, **kw):
                self.assertIs(_conn, conn)
                self.assertEqual(kw['requested_scope'].requested_doc_ids, ('synthetic-guideline',))
                self.assertEqual(kw['authorization_context'].actor_user_id, self.owner)
                queries.append(kw['query'])
                theme = '围手术期' in kw['query']
                return _gateway_bundle([dict(doc_id='synthetic-guideline', doc_title='合成围手术期指南',
                    chunk_id='theme' if theme else 'drug', page_no=2 if theme else 1,
                    text='围手术期预防需核对给药时机及疗程。' if theme else '阿司匹林应核对用法用量。')])
            with patch.object(kb_tool, '_resolve_bound_doc_ids', side_effect=resolve_bound_doc_ids), \
                    patch('app.services.document_retrieval_gateway.search', side_effect=retrieval):
                builder = kb_tool.build_search_skill_kb_runtime_tool(conn, skill_id=created['skill_id'],
                    user_id=self.owner, is_admin=True, kb_scope=None, linearrag_trace=[], receipt_minter=mint)
                self.assertIsNotNone(builder)
                fixture.tools.executors['search_skill_kb'] = builder.build_executor(
                    SimpleNamespace(run_id='run', audit_source_context={}), SimpleNamespace(kb_search_audit=[]))
                # Other patient materials are synthetic; the saved template plan
                # is exercised with its medication block to keep the fixture tiny.
                fixture.meta['skill_config_json'] = json.loads(row['skill_config_json'])
                fixture.meta['skill_config_json']['material_plan']['blocks'] = [dict(key='medications',
                    block='record.medications', version=1, params={}),
                    deepcopy(fixture.meta['skill_config_json']['material_plan']['blocks'][-1])]
                observed = []
                def model(messages, tools, **kw):
                    self.assertFalse(tools)
                    observed.append(messages)
                    self.assertIn('围手术期预防需核对给药时机及疗程', json.dumps(messages, ensure_ascii=False))
                    report = deepcopy(fixture.draft)
                    report['facts'] = [dict(fact_id='m_m1')]
                    report['issues'] = [dict(problem='请核对 {fact:m_m1}', trigger='{fact:m_m1}',
                        reasoning='依据 {basis:'+minted[0].source_ref+'}', recommendation='药师核对',
                        fact_ids=['m_m1'], basis_refs=[dict(source_ref=minted[0].source_ref)])]
                    return fixture.response(report)
                result, steps = fixture.run_agent(model)
            self.assertEqual(result['status'], 'success', result['audit'])
            self.assertEqual(len(queries), 2)
            self.assertIn('围手术期', queries[0])
            self.assertIn('阿司匹林', queries[1])
            self.assertEqual(len(observed), 1)
            self.assertEqual(steps[-1]['host_kb_queries'], 1)
            self.assertEqual(steps[-1]['kb_queries'], 1)
            self.assertEqual(steps[-1]['supplement_rounds'], 0)
            self.assertEqual(result['output_object']['issues'][0]['basis_status'], 'source_verified')
            self.assertIn(minted[0].source_ref, next(s for s in reversed(steps)
                if s['step'] == 'material_model_delivery')['basis_refs'])
