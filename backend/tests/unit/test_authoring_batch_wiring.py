"""Offline wiring proof: real fixed graph, host coverage and exact child inventory."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch, MagicMock
from types import SimpleNamespace
import json

from tests.unit.test_skill_brief import catalog, choices
from app.services import skill_brief as brief
from app.services.encounter_batch_workflow import fixed_batch_definition
from app.services.general_workflow_v2_service import compute_execution_definition_hash


def child():
    return dict(skill_id='child', skill_version_id='v1', runtime_mode='deep_agent', logic_notes='不得估算\n核对依据',
                input_schema={'fields': [{'key': 'record', 'type': 'encounter', 'required': True},
                                         {'key': 'focus_scope', 'type': 'textarea'}]})


def batch_catalog():
    cat = catalog()
    cat['nodes'] += [dict(type=t, selectable=True) for t in ('start_input', 'iteration', 'skill', 'output')]
    c = child()
    cat['batch_children'] = [dict(c, display_name='Synthetic', execution_prompt=c['logic_notes'],
        prompt_hash=brief.digest(c['logic_notes']), content_hash='fingerprint',
        definition_hash=compute_execution_definition_hash(fixed_batch_definition(c)))]
    return cat


def batch_brief():
    ch = choices(); ch.update(object='batch', source='records', result='report',
                             batch_child={'skill_id': 'child', 'skill_version_id': 'v1'})
    b = brief.make_brief('不得估算\n核对依据', ch, batch_catalog())
    b['confirmation'] = dict(content_hash=b['content_hash'], brief_revision=b['revision'])
    return b


def candidate():
    return dict(object_type='workflow', workflow_spec=dict(format='general_workflow_v2', workflow_definition=fixed_batch_definition(child())))


class BatchWiringContract(TestCase):
    def test_batch_copies_child_focus_label_with_default_and_legacy_type_mapping(self):
        for key in ('focus_scope', 'focus'):
            for kind in ('text', 'string', 'textarea'):
                for name, expected in (('医保疑点', '医保疑点'), ('', '关注范围'), (None, '关注范围')):
                    with self.subTest(key=key, kind=kind, name=name):
                        item = child()
                        item['input_schema']['fields'][1] = dict(key=key, type=kind, label=name)
                        graph = fixed_batch_definition(item)
                        self.assertEqual(graph['nodes'][0]['config']['fields'][1],
                            dict(key='focus', label=expected, type='text', required=False))
                        mapping = graph['nodes'][1]['config']['body']['nodes'][0]['config']['input_mapping']
                        self.assertEqual(mapping[key]['output_key'], 'focus')

    def test_batch_routes_to_workflow_without_multiple_steps_and_report_surface(self):
        b = batch_brief()
        self.assertEqual(b['route']['object_type'], 'workflow')
        self.assertFalse(b['platform_gaps'])
        self.assertEqual(b['route']['batch_proof']['surface'], 'encounter_batch_summary_v1')
        self.assertEqual(brief.choice_errors(b, candidate()), [])
        start = candidate()['workflow_spec']['workflow_definition']['nodes'][0]
        self.assertEqual(start['config']['fields'][0]['type'], 'list<encounter>')

    def test_no_child_explains_gap_without_a_single_or_ppi_candidate(self):
        cat = batch_catalog(); cat['batch_children'] = []
        b = brief.make_brief('不得估算', batch_brief()['choices'], cat)
        self.assertIn('单份、试跑', str(b['platform_gaps']))
        self.assertNotIn('batch_proof', b['route'])
        with self.assertRaisesRegex(ValueError, 'brief_coverage_invalid'):
            brief.bind_requirements(candidate(), b)

    def test_patient_table_import_stays_a_gap(self):
        ch = batch_brief()['choices']; ch['source'] = 'runtime'
        b = brief.make_brief('不得估算', ch, batch_catalog())
        self.assertIn('不能从患者表自动导入', str(b['platform_gaps']))
        self.assertNotIn('batch_proof', b['route'])

    def test_only_child_true_prompt_covers_requirements_not_name_or_focus(self):
        cat = batch_catalog(); cat['batch_children'][0]['display_name'] = '新增检查项'
        b = brief.make_brief('新增检查项', batch_brief()['choices'], cat)
        self.assertIn('增加或改变单份的专业判断', str(b['platform_gaps']))
        c = brief.bind_requirements(candidate(), batch_brief())
        self.assertFalse(brief.executable_prompts(c))
        coverage = brief.coverage_for({'brief': batch_brief()}, c)
        self.assertEqual(coverage['structural_check'], 'passed')
        self.assertEqual(coverage['semantic_review_state'], 'needs_human')
        self.assertEqual(coverage['items'][0]['executable_targets'][0]['skill_version_id'], 'v1')

    def test_exact_dependency_drift_and_ppi_misuse_are_rejected(self):
        c = candidate()
        c['workflow_spec']['workflow_definition']['nodes'][1]['config']['body']['nodes'][0]['config']['skill_version_id'] = 'v2'
        self.assertTrue(brief.choice_errors(batch_brief(), c))
        # A table channel/foreign graph cannot satisfy the fixed encounter proof.
        c['workflow_spec']['workflow_definition'] = {'format': 'general_workflow_v2', 'nodes': [], 'edges': [], 'profile': 'ppi_table_review/v1'}
        self.assertTrue(brief.choice_errors(batch_brief(), c))

    def test_child_manifest_cannot_borrow_coverage(self):
        c = candidate(); graph = c['workflow_spec']['workflow_definition']
        graph['frozen_dependencies'] = {'skills': {'check_record': dict(skill_id='other', skill_version_id='v1', content_hash='fingerprint', published_at_freeze=True)}}
        self.assertEqual(brief.coverage_for({'brief': batch_brief()}, c)['structural_check'], 'blocked')

    def test_focus_maps_to_actual_child_field_and_legacy_focus_stays_valid(self):
        mapping = fixed_batch_definition(child())['nodes'][1]['config']['body']['nodes'][0]['config']['input_mapping']
        self.assertEqual(mapping['focus_scope']['output_key'], 'focus')
        old = child(); old['input_schema']['fields'][1]['key'] = 'focus'
        self.assertIn('focus', fixed_batch_definition(old)['nodes'][1]['config']['body']['nodes'][0]['config']['input_mapping'])

    def test_build_revalidates_fingerprint_without_model_or_publication(self):
        with patch('app.services.encounter_skill_run_launch.eligible_child', return_value=child()), \
             patch('app.services.patient_record_publish_service.version_fingerprint', return_value='fingerprint'), \
             patch('app.core.database.fetch_one', return_value={'skill_name': 'Synthetic'}):
            c = brief.build_batch_candidate(None, brief=batch_brief(), user_id='u')
            self.assertEqual(brief.choice_errors(batch_brief(), c), [])
            self.assertEqual(c['display_name'], 'Synthetic·病历批量')
        with patch('app.services.encounter_skill_run_launch.eligible_child', return_value=child()), \
             patch('app.services.patient_record_publish_service.version_fingerprint', return_value='drift'), \
             self.assertRaisesRegex(ValueError, 'version_drift'):
            brief.build_batch_candidate(None, brief=batch_brief(), user_id='u')


from tests.unit import test_batch_check_s3s4_pg as pg_fixture


class BatchAuthoringPG(TestCase):
    setUpClass = classmethod(pg_fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(pg_fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = pg_fixture.BatchLedgerPG.connection
    client = pg_fixture.BatchLedgerPG.client
    upload = pg_fixture.BatchLedgerPG.upload
    encounter = pg_fixture.BatchLedgerPG.encounter
    readable = pg_fixture.BatchLedgerPG.readable
    raw = pg_fixture.BatchLedgerPG.raw
    rows = pg_fixture.BatchLedgerPG.rows
    saved_report = pg_fixture.BatchLedgerPG.saved_report

    def setUp(self):
        pg_fixture.BatchLedgerPG.setUp(self)
        self.requirements = '不得估算\n核对依据'
        with self.connection() as conn:
            import uuid
            wrapper_skill = str(uuid.uuid4())
            conn.execute('''INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                VALUES(%s,'synthetic wrapper',%s,'general','general','general_flexible','general','published',%s,'system','fixture','fixture')''',
                (wrapper_skill, wrapper_skill, self.owner))
            conn.execute('UPDATE skill_versions SET skill_id=%s WHERE skill_version_id=%s', (wrapper_skill, self.wrapper_id))
            conn.execute('UPDATE skill_versions SET logic_notes=%s,input_schema_json=%s WHERE skill_version_id=%s',
                         (self.requirements, json.dumps({'fields': [{'key': 'record', 'type': 'encounter', 'required': True},
                                                                {'key': 'focus_scope', 'type': 'textarea'}]}), self.svid))
            self.version.update(conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.svid,)).fetchone())
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
        from dataclasses import replace
        from app.core.config import get_settings
        self.settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True)
        for target in ('app.services.runtime_capability_catalog_service.get_settings', 'app.core.config.get_settings'):
            patched = patch(target, return_value=self.settings); patched.start(); self.addCleanup(patched.stop)

    def live_catalog(self, conn):
        from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
        return brief.add_batch_inventory(conn, build_runtime_capability_catalog(conn, user_id=self.owner), user_id=self.owner)

    def choices(self):
        ch = choices(); ch.update(object='batch', source='records', result='report',
                                 batch_child={'skill_id': self.sid, 'skill_version_id': self.svid})
        return ch

    def test_confirmed_session_creates_real_compilable_fixed_candidate_without_model(self):
        from tests.unit.test_general_authoring_session import _store
        from app.services.general_authoring_session_service import create_session, confirm_brief
        for description in ('对选中的多份住院病历逐份运行所选单份检查，最后汇总每份问题数、各类问题出现份数、哪些需药师优先复核', ''):
            with self.subTest(description=description):
                store = _store()
                with self.connection() as conn, patch('app.services.general_authoring_session_service._resolve_route', return_value=MagicMock()), \
                     patch('app.services.general_authoring_session_service.route_is_qualified', return_value=True), \
                     patch('app.services.general_authoring_session_service.route_provenance', return_value={'model_id': 'offline-route'}), \
                     patch('app.services.general_authoring_session_service._runtime_model_ready', return_value=True), \
                     patch('app.services.general_authoring_session_service._run_workflow_v2_turn') as model:
                    session = create_session(conn, payload=dict(request_id='req_batch_test', object_type='workflow', operation='create',
                        description=description, brief_choices=self.choices(), resources=[], collections=[]),
                        user_id=self.owner, is_admin=True, store=store)
                    self.assertEqual(session['brief']['route']['object_type'], 'workflow')
                    self.assertFalse(session['brief']['platform_gaps'])
                    self.assertEqual(session['brief']['inherited_requirements']['text'], self.requirements)
                    result = confirm_brief(conn, session_id=session['session_id'], payload=dict(expected_revision=0,
                        expected_brief_revision=1, content_hash=session['brief']['content_hash'], turn_id='turn_batch_test'),
                        user_id=self.owner, is_admin=True, store=store)
                    model.assert_not_called()
                self.assertEqual(result['revision'], 1, result)
                self.assertEqual(result['coverage']['structural_check'], 'passed')
                self.assertEqual(result['coverage']['items'][0]['status'], 'retained')
                self.assertEqual(result['coverage']['items'][0]['executable_targets'][0]['quote'], self.requirements)
                if description:
                    self.assertTrue(any(i['status'] == 'unsupported' and not i['executable_targets'] for i in result['coverage']['items']))
                else:
                    self.assertEqual(len(result['coverage']['items']), 1)
                self.assertEqual(result['validation']['blocking'], [])
                from app.services.general_workflow_v2_service import compile_workflow_v2_for_version
                with self.connection() as conn:
                    status, _, graph = compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                        workflow_definition=result['current']['workflow_spec']['workflow_definition'],
                        user_id=self.owner, is_admin=True, freeze_dependencies=True)
                    self.assertEqual(status, 'pass')
                    self.assertEqual(graph['frozen_dependencies']['skills']['check_record']['skill_version_id'], self.svid)

    def test_live_prompt_drift_revocation_and_legacy_source_are_not_covered(self):
        with self.connection() as conn:
            b = brief.make_brief(self.requirements, self.choices(), self.live_catalog(conn))
            self.assertFalse(b['platform_gaps'])
            conn.execute('UPDATE skill_versions SET logic_notes=%s WHERE skill_version_id=%s', ('changed', self.svid)); conn.commit()
            changed = brief.make_brief(self.requirements, self.choices(), self.live_catalog(conn))
            # The fresh brief inherits the fresh prompt; prior confirmation must drift.
            self.assertTrue(brief.route_errors(b, changed))
            self.assertNotEqual(b['content_hash'], changed['content_hash'])
            self.assertNotEqual(b['route']['batch_proof']['prompt_hash'], changed['route']['batch_proof']['prompt_hash'])
            conn.execute("UPDATE skill_versions SET logic_notes=NULL WHERE skill_version_id=%s", (self.svid,)); conn.commit()
            self.assertNotIn(self.svid, [c['skill_version_id'] for c in self.live_catalog(conn)['batch_children']])
            conn.execute('UPDATE users SET is_active=false WHERE user_id=%s', (self.owner,)); conn.commit()
            self.assertEqual(self.live_catalog(conn)['batch_children'], [])

    def test_focus_delivery_through_real_freeze_and_saved_child_input(self):
        from app.services import general_workflow_v2_service as v2, batch_check_service as batch
        with self.connection() as conn:
            _, _, graph = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner, is_admin=True, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(graph), self.wrapper_id)); conn.commit()
            self.assertIsNotNone(batch.fixed_batch_child(conn, graph))
            offered = brief.options_from_catalog(self.live_catalog(conn))
            selected = next(c for c in offered['batch_children'] if c['skill_version_id'] == self.svid)
            self.assertEqual(selected['wrapper']['skill_version_id'], self.wrapper_id)
            self.assertNotIn('execution_prompt', selected)
            batch.freeze_batch_if_eligible(conn, self.parent, graph,
                {'encounters': [self.raw()['record']], 'focus': 'synthetic focus'}, user_id=self.owner)
        rid = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            self.assertEqual(json.loads(row['inputs_json'])['general_input']['focus_scope'], 'synthetic focus')
        from app.services import general_task_service as tasks
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as runtime:
            batch.execute_iteration(self.ctx)
        self.assertEqual(runtime.call_count, 1)
        self.assertIn('synthetic focus', runtime.call_args.args[2])


class BatchInventoryContract(TestCase):
    def test_catalog_does_not_hide_the_21st_child_and_uses_exact_encounter_pins(self):
        from app.services.general_workflow_v2_service import build_workflow_v2_skill_catalog
        rows = [dict(skill_id=f'child{i}', skill_name=f'Synthetic{i}', skill_version_id=f'v{i}',
                     input_schema_json=json.dumps({'fields': [{'key': 'record', 'type': 'encounter'}]})) for i in range(25)]
        def resolve(**kwargs):
            return dict(skill_version_id=kwargs['skill_version_id'], input_schema={'fields': []})
        with patch('app.services.general_workflow_v2_service.fetch_all', return_value=rows), \
             patch('app.services.general_workflow_v2_service.DbDependencyResolver') as resolver:
            resolver.return_value.resolve_skill.side_effect = resolve
            result = build_workflow_v2_skill_catalog(None, user_id='u', is_admin=True)
        self.assertEqual(len(result), 25)
        self.assertEqual(result[-1]['version_id'], 'v24')
        self.assertEqual(resolver.return_value.resolve_skill.call_args.kwargs['skill_version_id'], 'v24')

    def test_one_unreadable_child_bundle_does_not_break_other_inventory(self):
        from fastapi import HTTPException
        records = [dict(skill_id='bad', skill_version_id='bad-v1', display_name='Bad'),
                   dict(skill_id='good', skill_version_id='good-v1', display_name='Good')]
        def eligible(_conn, **kwargs):
            return dict(child(), skill_id=kwargs['skill_id'], skill_version_id=kwargs['version_id'])
        def fingerprint(version):
            if version['skill_id'] == 'bad': raise ValueError('encounter_trial_bundle_unavailable')
            return 'good-hash'
        with patch('app.core.database.fetch_all', return_value=records), \
             patch('app.services.encounter_skill_run_launch.eligible_child', side_effect=eligible), \
             patch('app.services.patient_record_publish_service.version_fingerprint', side_effect=fingerprint), \
             patch('app.services.batch_check_service.available_wrapper', side_effect=HTTPException(409, 'missing')):
            cat = brief.add_batch_inventory(object(), batch_catalog(), user_id='u')
        self.assertEqual([c['skill_id'] for c in cat['batch_children']], ['good'])

    def test_resource_catalog_skips_unreadable_asset_without_hiding_valid_assets(self):
        from app.services.general_workflow_v2_service import build_workflow_v2_skill_catalog
        rows = [dict(skill_id='bad', skill_name='Bad'), dict(skill_id='good', skill_name='Good')]
        with patch('app.services.general_workflow_v2_service.fetch_all', return_value=rows), \
             patch('app.services.general_workflow_v2_service.DbDependencyResolver') as resolver:
            resolver.return_value.resolve_skill.side_effect = [ValueError('encounter_trial_bundle_unavailable'),
                dict(skill_version_id='good-v1', input_schema={'fields': []})]
            result = build_workflow_v2_skill_catalog(None, user_id='u', is_admin=True)
        self.assertEqual([c['skill_id'] for c in result], ['good'])
