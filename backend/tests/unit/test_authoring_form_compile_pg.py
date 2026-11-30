"""Real isolated PG/Redis + formal create/submit/apply; checks model is a stub."""
from tests.support import test_env  # noqa: F401
from tests.support.shape_gate import lift_shape_gate

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import redis

from app.core.config import get_settings
from app.schemas.authoring_form import parse_form, AuthoringFormInput
from app.services import authoring_form_service as forms
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as apply_owner
from app.services import authoring_model_governance as governance
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftConflict
from tests.unit import test_patient_record_api as pg


REAL_RUN_TURN = sessions.run_turn
REAL_SHAPE_GATE = compile.shape_gate_errors


class FormCompilePGTests(unittest.TestCase):
    setUpClass = classmethod(pg.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg.PatientRecordApiTests.connection

    def setUp(self):
        lift_shape_gate(self)
        self.user = 'form-compile-' + uuid4().hex
        self.store = GeneralAuthoringDraftStore(redis.Redis.from_url(os.environ['REDIS_URL'], decode_responses=True))
        self.settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True,
                                deep_agent_tool_runtime_enabled=True)
        for owner in ('app.core.config', 'app.services.runtime_capability_catalog_service'):
            self.enterContext(patch(owner + '.get_settings', return_value=self.settings))
        self.route = SimpleNamespace(provider_id='offline-provider', model_id='offline-model', model_name='offline-model',
                                    api_base='https://example.invalid/v1', api_base_fingerprint='offline', config_version=1)
        self.enterContext(patch.object(sessions, '_resolve_route', return_value=self.route))
        self.enterContext(patch.object(sessions, '_assert_route_stable', return_value=self.route))
        self.enterContext(patch.object(sessions, 'route_is_available', return_value=True))
        self.enterContext(patch.object(governance, 'qualification_model_configuration_fingerprint', return_value='offline-config'))
        for owner in (sessions, apply_owner):
            self.enterContext(patch.object(owner, '_runtime_model_ready', return_value=True))
        self.enterContext(patch.object(sessions, 'run_turn', side_effect=AssertionError('form never runs a generation turn')))
        self.model = MagicMock()
        self.model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [dict(label='年龄', instruction='核对年龄', source_quote='核对年龄')]}, {})
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','admin','test','test')", (self.user, self.user))

    def create(self, processing='material', **fields):
        form = AuthoringFormInput(name='用户能力', purpose='  用途\r\n', input='输入\r\n ', output=' 输出；\r\n ',
                                 processing=processing, checks='核对年龄' if processing == 'table' else '', **fields)
        return FormCompilePGTests.create_input(self, form)

    def create_input(self, form):
        with self.connection() as conn:
            # Retired independent entries keep their shared compile path as workflow children.
            if form.processing not in ('table', 'document', 'material'):
                return forms.create_form(conn, create_request_id=str(uuid4()), form=form, user_id=self.user, is_admin=True)
            # Old flows are read-only stored data now; their pending child stays editable.
            from tests.unit.legacy_workflow_fixture import pending_child
            return pending_child(conn, owner=self.user, form=form)[0]

    def prepare(self, draft, **kwargs):
        with self.connection() as conn:
            return compile.prepare_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                                        user_id=self.user, is_admin=True, llm_client=self.model, **kwargs)

    def generate(self, draft, prepared, **kwargs):
        with self.connection() as conn:
            return compile.generate_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                user_id=self.user, is_admin=True, store=self.store, prepared_hash=prepared['prepared_hash'],
                checks_review_hash=prepared['checks_review_hash'], **kwargs)

    def row(self, result):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()

    def test_legacy_json_without_mode_uses_original_ability_chain(self):
        # Moved from the retired workflow-form module: mode-less ability JSON compiles on the ability chain.
        form = self.create_input(parse_form(dict(name='旧能力', purpose='用途', input='输入', output='输出')))
        with self.connection() as conn:
            conn.execute("UPDATE authoring_form_drafts SET form_json=form_json-'mode' WHERE form_draft_id=%s", (form['form_draft_id'],))
        prepared = self.prepare(form); result = self.generate(form, prepared)
        self.assertEqual(self.row(result)['runtime_mode'], 'deep_agent')
        with self.connection() as conn:
            self.assertEqual(forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)['form']['mode'], 'ability')

    def test_record_focus_label_persists_through_compile_and_reopen(self):
        draft = self.create('encounter', focus_scope_label='医保疑点')
        prepared = self.prepare(draft)
        result = self.generate(draft, prepared)
        version = self.row(result)
        schema = version['input_schema_json']
        if isinstance(schema, str):
            schema = json.loads(schema)
        self.assertEqual(schema['fields'][1],
            dict(key='focus_scope', label='医保疑点', type='textarea', required=False))
        from app.services.encounter_batch_workflow import fixed_batch_definition
        start = fixed_batch_definition(version)['nodes'][0]['config']['fields']
        self.assertEqual(start[1]['label'], '医保疑点')
        from app.services.capability_library_service import form_version_source
        with self.connection() as conn:
            args = dict(skill_id=result['skill_id'], version=version, user_id=self.user, is_admin=True)
            source = form_version_source(version)
            self.assertTrue(forms.can_restore_saved_form_version(conn, source=source, **args))
            self.assertFalse(forms.can_restore_saved_form_version(
                conn, source={**source, 'source_revision': 999}, **args))
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
        self.assertEqual(reopened['form']['focus_scope_label'], '医保疑点')

    def test_batch_report_create_publish_reopen_roundtrip(self):
        draft = self.create('table', batch_report={'requirement': '按科室和结论统计'})
        prepared = self.prepare(draft)
        result = self.generate(draft, prepared)
        row = self.row(result)
        expected = {'requirement': '按科室和结论统计'}
        self.assertEqual(json.loads(row['output_schema_json'])['batch_report'], expected)
        with self.connection() as conn:
            from app.services.skill_service import publish_version
            publish_version(conn, result['skill_id'], result['version_id'], None, user_id=self.user, is_admin=True)
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
        self.assertEqual(reopened['form']['batch_report'], expected)
        self.assertTrue(self.row(result)['is_published'])

    def test_material_generate_apply_and_repeat(self):
        with self.connection() as conn, self.assertRaisesRegex(forms.AuthoringFormError, 'legacy_authoring_read_only'):
            forms.create_form(conn, create_request_id=str(uuid4()), form=AuthoringFormInput(purpose='用途'),
                              user_id=self.user, is_admin=True)
        draft = self.create()
        prepared = self.prepare(draft)
        self.assertFalse(prepared['issues'], prepared)
        self.assertIn(compile.NO_BASIS_NOTICE, prepared['notices'])
        result = self.generate(draft, prepared)
        self.assertIn(compile.NO_BASIS_NOTICE, result['notices'])
        self.assertEqual(self.generate(draft, prepared), result)
        row = self.row(result)
        self.assertFalse(row['is_published'])
        self.assertEqual(row['logic_notes'], prepared['preview']['body'])
        self.assertEqual((Path(row['bundle_root_path']) / 'SKILL.md').read_bytes(), prepared['preview']['skill_md'].encode())
        self.assertEqual(json.loads(row['output_schema_json'])['result_contract']['kind'], 'text')
        self.assertFalse(json.loads(row['input_schema_json'])['fields'][0]['required'])
        self.model.call_structured_exact.assert_not_called()
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s', (result['skill_id'],)).fetchone()['n'], 1)

    def test_confirmed_shape_is_carried_through_prepare_and_generate(self):
        from app.schemas.author_shape import AuthorShape
        from app.services.authoring_assist_service import confirm_form_shape
        shape = AuthorShape.model_validate(dict(kind='row', conclusion=dict(label='结论', options=['合理', '不合理']),
                                                fields=[dict(key='f1', label='存在问题', type='cited_text')]))
        draft = self.create(author_shape=shape)
        with self.connection() as conn:
            draft = confirm_form_shape(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                shape=shape.model_dump(), user_id=self.user, is_admin=True)
        with patch.object(compile, 'shape_gate_errors', REAL_SHAPE_GATE):
            prepared = self.prepare(draft)
            self.assertFalse(prepared['issues'], prepared)
            result = self.generate(draft, prepared)
        self.assertEqual(json.loads(self.row(result)['output_schema_json'])['author_shape'], shape.model_dump())
        plain = self.create()
        self.assertNotIn('author_shape', json.loads(self.row(self.generate(plain, self.prepare(plain)))['output_schema_json']))

    def test_reference_tool_selection_survives_prepare_edit_generate_and_save(self):
        draft = self.create('table')
        prepared = self.prepare(draft, no_concern_requires_tools={'check_1': ['check_drug_interactions', 'check_drug_interactions']})
        self.assertEqual(prepared['checks'][0]['no_concern_requires_tools'], ['check_drug_interactions'])
        prepared = self.prepare(draft, no_concern_reference_check_ids=['check_1'])
        self.assertEqual(prepared['checks'][0]['no_concern_requires_tools'], ['check_drug_interactions'])
        prepared = self.prepare(draft, no_concern_requires_tools={'check_1': []})
        self.assertNotIn('no_concern_requires_tools', prepared['checks'][0])
        prepared = self.prepare(draft, no_concern_requires_tools={'check_1': ['read_drug_label']})
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(draft, prepared)
        contract = json.loads(self.row(result)['output_schema_json'])['result_contract']
        self.assertEqual(contract['checks'][0]['no_concern_requires_tools'], ['read_drug_label'])

    def test_author_rule_original_survives_create_and_regeneration_without_rewriting_old_version(self):
        from app.services.skill_rule_basis_service import AUTHOR_CHECKS_PATH, SKILL_RULE_BASIS, validate_rule_declaration
        draft = self.create('table')
        first = self.generate(draft, self.prepare(draft))
        first_row = self.row(first)
        first_path = Path(first_row['bundle_root_path']) / AUTHOR_CHECKS_PATH
        self.assertEqual(first_path.read_text(), '核对年龄')
        form = AuthoringFormInput(**draft['form'])
        form.checks = '核对数量'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=self.user)
        self.model.call_structured_exact.return_value = ({'turn_type':'checks', 'checks':[
            dict(label='数量', instruction='核对数量', source_quote='核对数量')]}, {})
        prepared = self.prepare(updated)
        self.assertFalse(prepared['issues'], prepared)
        second = self.generate(updated, prepared)
        second_row = self.row(second)
        self.assertNotEqual(first['version_id'], second['version_id'])
        self.assertEqual(first_path.read_text(), '核对年龄')
        self.assertEqual((Path(second_row['bundle_root_path']) / AUTHOR_CHECKS_PATH).read_text(), '核对数量')
        for row, text in ((first_row, '核对年龄'), (second_row, '核对数量')):
            self.assertEqual(json.loads(row['output_schema_json'])['result_contract']['skill_rule_basis'], SKILL_RULE_BASIS)
            self.assertEqual(validate_rule_declaration(row)[0]['text'], text)

    def test_table_contract_and_publish_materializes_existing_batch_owner(self):
        draft = self.create('table')
        columns = [{'label': '单号', 'required': True}, {'label': '附注', 'required': False}]
        form = AuthoringFormInput.model_validate({**draft['form'], 'table_columns': columns})
        with self.connection() as conn:
            draft = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=self.user, is_admin=True)
        self.assertEqual(draft['form']['table_columns'], columns)
        prepared = self.prepare(draft, no_concern_reference_check_ids=['check_1'])
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(draft, prepared)
        row = self.row(result)
        contract = json.loads(row['output_schema_json'])['result_contract']
        self.assertEqual((contract['kind'], contract['schema_version'], contract['object_collection']),
                         ('table_review_report', 'check_items/v1', 'table_objects'))
        self.assertEqual(contract['checks'][0]['no_concern_basis_roles'], ['object_original', 'reference_original'])
        self.assertEqual(json.loads(row['skill_config_json'])['table_review_contract'], 'frozen_table_items_v1')
        self.assertIn('table_batch_intent', json.loads(row['authoring_meta_json']))
        self.assertEqual(json.loads(row['input_schema_json'])['table_columns'], columns)
        # Publish only inside the isolated test schema through the unchanged gate.
        from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
        with self.connection() as conn:
            from app.services.skill_service import publish_version
            publish_version(conn, result['skill_id'], result['version_id'], None, user_id=self.user, is_admin=True)
            entry = materialize_table_batch_after_publish(conn, skill_id=result['skill_id'], version_id=result['version_id'])
            self.assertEqual(materialize_table_batch_after_publish(conn, skill_id=result['skill_id'], version_id=result['version_id']), entry)
            batch = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (entry['skill_version_id'],)).fetchone()
            self.assertEqual(batch['runtime_mode'], 'workflow')
            # The platform's own first shell around a published single version follows it.
            self.assertTrue(batch['is_published'])
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
            self.assertEqual(reopened['form']['table_columns'], columns)
            from app.services.skill_run_service import _table_declared_columns
            self.assertEqual(_table_declared_columns(conn, batch, 'table', None), columns)

    def test_reorganize_keeps_final_choices_by_exact_quote_across_revisions(self):
        suggestion = dict(label='年龄', instruction='核对年龄', source_quote='核对年龄',
            no_concern_requires_tools=['read_drug_label'],
            no_concern_basis_roles=['object_original', 'reference_original'])
        self.model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [suggestion]}, {})
        draft = self.create('table')
        prepared = self.prepare(draft)
        check_id = prepared['checks'][0]['check_id']
        canceled = self.prepare(draft, no_concern_requires_tools={check_id: []}, no_concern_reference_check_ids=[])
        retried = self.prepare(draft, retry_checks=True)
        self.assertNotIn('no_concern_requires_tools', retried['checks'][0])
        self.assertEqual(retried['checks'][0]['no_concern_basis_roles'], ['object_original'])
        self.assertEqual(retried['checks_review_hash'], canceled['checks_review_hash'])
        # Editing another item creates a new source revision. IDs/order may change;
        # Only the exact retained source is a match. The new item must have its
        # own uniquely locatable quote rather than a repeated age quote.
        changed = dict(suggestion, label='新增项', source_quote='核对姓名', instruction='新的核对要求')
        form = AuthoringFormInput(**draft['form'])
        form.checks = '核对年龄\n核对姓名'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0,
                form=form, user_id=self.user)
        self.model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [changed, suggestion]}, {})
        retried = self.prepare(updated, retry_checks=True)
        self.assertEqual(retried['checks'][0]['no_concern_requires_tools'], ['read_drug_label'])
        self.assertEqual(retried['checks'][0]['no_concern_basis_roles'], ['object_original', 'reference_original'])
        self.assertNotIn('no_concern_requires_tools', retried['checks'][1])
        self.assertEqual(retried['checks'][1]['no_concern_basis_roles'], ['object_original'])

    def test_table_revision_follows_through_formal_publish_and_retires_old_batch(self):
        from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
        from app.services.skill_service import publish_version
        draft = self.create('table')
        first = self.generate(draft, self.prepare(draft))
        with self.connection() as conn:
            warnings = publish_version(conn, first['skill_id'], first['version_id'], None, user_id=self.user, is_admin=True)
            self.assertNotIn('批量入口新版本需测试后发布', warnings)
            entry = materialize_table_batch_after_publish(conn, skill_id=first['skill_id'], version_id=first['version_id'])
            # The first shell is the platform's own, so it is the published baseline the revision follows.
            self.assertTrue(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',
                                         (entry['skill_version_id'],)).fetchone()['is_published'])
        form = AuthoringFormInput(**draft['form'])
        form.notes = '更新单张说明'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0,
                form=form, user_id=self.user)
        revised = self.generate(updated, self.prepare(updated))
        with self.connection() as conn:
            warnings = publish_version(conn, revised['skill_id'], revised['version_id'], None, user_id=self.user, is_admin=True)
            self.assertNotIn('批量入口新版本需测试后发布', warnings)
            follow = materialize_table_batch_after_publish(conn, skill_id=revised['skill_id'], version_id=revised['version_id'])
            self.assertEqual(follow['skill_id'], entry['skill_id'])
            batch = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (follow['skill_version_id'],)).fetchone()
            old = conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s', (entry['skill_version_id'],)).fetchone()
        self.assertTrue(batch['is_published'])
        self.assertFalse(old['is_published'])
        self.assertEqual(batch['release_note'], f"跟随单张版本 {revised['version_id']} 自动发布（替换批量版本 {entry['skill_version_id']}）")
        self.assertNotIn('needs_test_publish', json.loads(self.row(revised)['authoring_meta_json'])['table_batch_entry'])
        judge = json.loads(batch['compiled_dsl_json'])['nodes'][2]['config']['body']['nodes'][1]
        self.assertEqual(judge['config']['skill_version_id'], revised['version_id'])

    @patch.dict(os.environ, {'CHECK_RUNNER_AUTHORING': '1'})
    def test_scoped_table_contract_and_publish_materializes_existing_batch_owner(self):
        draft = self.create('table')
        prepared = self.prepare(draft, no_concern_reference_check_ids=['check_1'])
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(draft, prepared)
        row = self.row(result)
        contract = json.loads(row['output_schema_json'])['result_contract']
        self.assertEqual((contract['schema_version'], contract['kind']), ('check_runner/v1', 'check_runner_report'))
        self.assertTrue(contract['checks'][0]['no_concern_requires_basis'])
        config = json.loads(row['skill_config_json'])
        self.assertEqual(config['check_runner'], {'version': 1})
        self.assertNotIn('table_review_contract', config)
        self.assertIn('table_batch_intent', json.loads(row['authoring_meta_json']))
        from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
        with self.connection() as conn:
            from app.services.skill_service import publish_version
            publish_version(conn, result['skill_id'], result['version_id'], None, user_id=self.user, is_admin=True)
            entry = materialize_table_batch_after_publish(conn, skill_id=result['skill_id'], version_id=result['version_id'])
            self.assertEqual(materialize_table_batch_after_publish(conn, skill_id=result['skill_id'], version_id=result['version_id']), entry)
            batch = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (entry['skill_version_id'],)).fetchone()
            self.assertEqual(batch['runtime_mode'], 'workflow')
            # The platform's own first shell around a published single version follows it.
            self.assertTrue(batch['is_published'])

    def test_encounter_uses_existing_template_and_report(self):
        draft = self.create('encounter')
        prepared = self.prepare(draft)
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(draft, prepared)
        row = self.row(result)
        self.assertEqual(json.loads(row['input_schema_json'])['fields'][0]['type'], 'encounter')
        self.assertEqual(json.loads(row['output_schema_json'])['result_contract']['kind'], 'patient_record_report')
        self.assertEqual(json.loads(row['skill_config_json'])['template']['variant'], 'general_record_check')

    def test_selection_switch_invalidates_prepared_checks_and_original_guard(self):
        draft = self.create('table')
        old = self.prepare(draft)
        form = AuthoringFormInput(**draft['form'])
        form.processing = 'material'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
            self.generate(draft, old)
        self.assertNotIn('generation', updated)
        prepared = self.prepare(updated)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_review_required'):
            self.generate(updated, old)
        result = self.generate(updated, prepared)
        self.assertEqual(json.loads(self.row(result)['output_schema_json'])['result_contract']['kind'], 'text')

    def test_pg_commit_then_response_failure_and_redis_expiry_return_same_version(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(self.store, 'finish_session_apply', side_effect=RuntimeError('response lost')):
            with self.assertRaisesRegex(RuntimeError, 'response lost'):
                self.generate(draft, prepared)
        with self.connection() as conn:
            row = forms._owned(conn, draft['form_draft_id'], self.user)
            anchor = compile._generation(row, 0)
            before = compile._existing(conn, anchor, user_id=self.user, is_admin=True)
        self.assertIsNotNone(before)
        self.store._redis().delete(self.store.session_key(anchor['session_id']))
        recovered = self.generate(draft, prepared)
        self.assertEqual({k: recovered[k] for k in ('skill_id', 'version_id')}, before)
        self.assertEqual(self.generate(draft, prepared), recovered)

    def test_redis_expiry_before_apply_restores_stable_identity(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(sessions, 'apply_session', side_effect=RuntimeError('before apply')):
            with self.assertRaisesRegex(RuntimeError, 'before apply'):
                self.generate(draft, prepared)
        with self.connection() as conn:
            anchor = compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)
        self.store._redis().delete(self.store.session_key(anchor['session_id']))
        result = self.generate(draft, prepared)
        self.assertEqual(json.loads(self.row(result)['authoring_meta_json'])['general_authoring_session_id'], anchor['session_id'])

    def test_same_revision_competition_has_one_generation_skill_and_version(self):
        draft = self.create()
        prepared = self.prepare(draft)
        barrier = Barrier(2)
        def generate(_):
            barrier.wait()
            try:
                return self.generate(draft, prepared)
            except DraftConflict as exc:
                self.assertIn(str(exc), {'turn_in_progress', 'apply_in_progress', 'revision_conflict'})
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(generate, range(2)))
        result = self.generate(draft, prepared)
        for other in filter(None, results):
            self.assertEqual(other, result)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skills WHERE owner_user_id=%s', (self.user,)).fetchone()['n'], 1)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s', (result['skill_id'],)).fetchone()['n'], 1)

    def test_revise_uses_exact_unpublished_base_and_keeps_old_bundle(self):
        draft = self.create()
        old = self.prepare(draft)
        first = self.generate(draft, old)
        original = self.row(first)
        bytes_before = (Path(original['bundle_root_path']) / 'SKILL.md').read_bytes()
        form = AuthoringFormInput(**draft['form'])
        form.notes = '改稿\r\n '
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        prepared = self.prepare(updated)
        revised = self.generate(updated, prepared)
        self.assertEqual(revised['skill_id'], first['skill_id'])
        self.assertNotEqual(revised['version_id'], first['version_id'])
        self.assertEqual((Path(original['bundle_root_path']) / 'SKILL.md').read_bytes(), bytes_before)
        self.assertEqual(self.row(first)['logic_notes'], old['preview']['body'])
        self.assertEqual(self.row(revised)['logic_notes'], prepared['preview']['body'])
        self.assertEqual(self.generate(updated, prepared), revised)

    def asset(self, name, data):
        from hashlib import sha256
        file_id = str(uuid4())
        path = get_settings().uploads_dir / ('form-' + file_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        with self.connection() as conn:
            conn.execute('''INSERT INTO files(file_id,original_name,stored_path,created_at,owner_user_id,
                visibility_scope,source_channel,lifecycle_status,storage_backend,storage_key,file_sha256,file_size_bytes)
                VALUES(%s,%s,%s,'test',%s,'user','library_upload','active','local',%s,%s,%s)''',
                (file_id, name, str(path), self.user, str(path.relative_to(Path(get_settings().storage_root))), sha256(data).hexdigest(), len(data)))
        return file_id

    def test_text_and_binary_files_are_exact_and_directory_dependencies_are_available(self):
        from app.schemas.authoring_form import FormAsset
        text = b'  \xe4\xb8\xad\xe6\x96\x87\r\n\r\n  '
        fid = self.asset('source.md', text)
        binary = self.asset('template.xlsx', b'PK\x03\x04binary')
        draft = self.create(assets=[FormAsset(file_id=fid, role='reference'), FormAsset(file_id=binary, role='template')])
        prepared = self.prepare(draft)
        self.assertEqual(prepared['preview']['bundle_files'][0]['content'].encode(), text)
        self.assertEqual(prepared['external_assets'], [])
        self.assertTrue(any(f['source_file_id'] == binary for f in prepared['bundle_assets']['files'] if 'source_file_id' in f))
        result = self.generate(draft, prepared)
        root = Path(self.row(result)['bundle_root_path'])
        self.assertEqual((root / 'references/source.md').read_bytes(), text)
        self.assertEqual((root / 'assets/templates/template.xlsx').read_bytes(), b'PK\x03\x04binary')
        self.assertEqual(json.loads(self.row(result)['authoring_meta_json'])['form_source']['external_assets'], [])
        blocked = self.create(assets=[FormAsset(file_id=binary, role='template')], notes='读取 assets/templates/template.xlsx')
        projection = self.prepare(blocked)
        self.assertEqual(projection['issues'], [])
        self.assertIsNotNone(projection['candidate'])

    def test_checks_failure_is_not_fake_success_raw_only_and_retry(self):
        self.model.call_structured_exact.side_effect = ValueError('offline failed')
        draft = self.create('table')
        prepared = self.prepare(draft)
        self.assertEqual(prepared['checks_status'], 'failed')
        self.assertEqual(prepared['checks'], [])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_platform_issues') as caught:
            self.generate(draft, prepared, review_mode='raw_only')
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail['issues'][0]['code'], 'form_table_checks_required')
        self.model.call_structured_exact.side_effect = None
        recovered = self.prepare(draft, retry_checks=True)
        self.assertEqual(recovered['checks_status'], 'organized')
        self.generate(draft, recovered)
        raw = self.create_input(AuthoringFormInput(name='原文核对',
            purpose='用途', input='输入', output='输出', checks='核对年龄'))
        self.model.call_structured_exact.side_effect = ValueError('offline failed')
        prepared = self.prepare(raw)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_review_required'):
            self.generate(raw, prepared)
        result = self.generate(raw, prepared, review_mode='raw_only')
        self.assertEqual(json.loads(self.row(result)['authoring_meta_json'])['form_source']['checks_source'], 'raw_only')
        self.assertIn('核对年龄', self.row(result)['logic_notes'])

    def test_an_unchanged_checklist_is_not_organized_again_so_its_confirmation_holds(self):
        created = self.create()
        form = AuthoringFormInput(**created['form'])
        form.checks = '核对年龄'
        with self.connection() as conn:
            draft = forms.update_form(conn, form_draft_id=created['form_draft_id'], expected_revision=created['revision'], form=form, user_id=self.user)
        first = self.prepare(draft)
        calls = self.model.call_structured_exact.call_count
        form.purpose = '换了用途的说法'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], form=form, user_id=self.user)
        again = self.prepare(updated)
        self.assertEqual(self.model.call_structured_exact.call_count, calls)
        self.assertEqual((again['checks'], again['checks_review_hash']), (first['checks'], first['checks_review_hash']))
        form.checks = '核对年龄和体重'
        with self.connection() as conn:
            changed = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=updated['revision'], form=form, user_id=self.user)
        self.prepare(changed)
        self.assertGreater(self.model.call_structured_exact.call_count, calls)

    def test_a_table_checklist_is_reused_too_while_the_checker_does_not_scope_it(self):
        created = self.create('table')
        form = AuthoringFormInput(**created['form'])
        form.checks = '核对年龄'
        with self.connection() as conn:
            draft = forms.update_form(conn, form_draft_id=created['form_draft_id'], expected_revision=created['revision'], form=form, user_id=self.user)
        first = self.prepare(draft)
        self.assertEqual(first['checks_status'], 'organized')
        calls = self.model.call_structured_exact.call_count
        form.purpose = '换了用途的说法'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], form=form, user_id=self.user)
        again = self.prepare(updated)
        self.assertEqual(self.model.call_structured_exact.call_count, calls)
        self.assertEqual(again['checks_review_hash'], first['checks_review_hash'])

    def test_prepared_catalog_drift_and_live_resource_acl_are_rechecked(self):
        draft = self.create()
        prepared = self.prepare(draft)
        real_catalog = sessions._brief_catalog
        def changed(*args, **kwargs):
            catalog = real_catalog(*args, **kwargs)
            catalog['catalog_revision'] = 'changed'
            return catalog
        with patch.object(sessions, '_brief_catalog', side_effect=changed):
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_catalog_changed'):
                self.generate(draft, prepared)
        with patch.object(forms, 'validate_file_references', side_effect=forms.AuthoringFormError('form_file_not_accessible')):
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_file_not_accessible'):
                self.generate(draft, prepared)
        # Unknown catalog never becomes a claim that a capability does not exist.
        with patch.object(sessions, '_brief_catalog', side_effect=RuntimeError('offline unavailable')):
            projection = self.prepare(draft)
            self.assertEqual(projection['issues'][0]['code'], 'form_catalog_unavailable')

    def test_live_file_bytes_change_requires_new_prepare(self):
        from app.schemas.authoring_form import FormAsset
        fid = self.asset('sample.txt', b'old\r\n ')
        draft = self.create(assets=[FormAsset(file_id=fid, role='input_sample')])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            row = conn.execute('SELECT stored_path FROM files WHERE file_id=%s', (fid,)).fetchone()
        Path(row['stored_path']).write_bytes(b'changed')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_source_changed'):
            self.generate(draft, prepared)

    def test_same_revision_prepare_reserves_one_identity(self):
        draft = self.create()
        barrier = Barrier(2)
        def prepare(_):
            barrier.wait()
            return self.prepare(draft)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(prepare, range(2)))
        self.assertEqual(values[0]['prepared_hash'], values[1]['prepared_hash'])
        with self.connection() as conn:
            data = forms._owned(conn, draft['form_draft_id'], self.user)['generation_json']['generations']
        self.assertEqual(len(data), 1)
        result = self.generate(draft, values[0])
        self.assertEqual(json.loads(self.row(result)['authoring_meta_json'])['general_authoring_session_id'], data[0]['session_id'])

    def test_saving_while_apply_is_inflight_keeps_old_anchor_and_new_revision_invalid(self):
        draft = self.create()
        prepared = self.prepare(draft)
        original_apply = sessions.apply_session
        updated = None
        def save_before_apply(conn, **kwargs):
            nonlocal updated
            form = AuthoringFormInput(**draft['form'])
            form.notes = 'new revision'
            with self.connection() as other:
                updated = forms.update_form(other, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
            return original_apply(conn, **kwargs)
        with patch.object(sessions, 'apply_session', side_effect=save_before_apply):
            result = self.generate(draft, prepared)
        with self.connection() as conn:
            saved = forms._owned(conn, draft['form_draft_id'], self.user)
            self.assertEqual(saved['revision'], 1)
            self.assertEqual(saved['state'], 'editing')
            self.assertEqual(compile._generation(saved, 0)['apply_result'], result)
            self.assertIsNone(compile._generation(saved, 1))
        next_prepared = self.prepare(updated)
        second = self.generate(updated, next_prepared)
        self.assertEqual(second['skill_id'], result['skill_id'])

    def test_three_golden_prepare_apply_package_and_model_input_match(self):
        from app.services.general_task_service import _build_system_prompt
        root = Path(__file__).parents[1] / 'fixtures/authoring_form'
        for fixture_path in sorted(root.glob('golden-*.json')):
            fixture = json.loads(fixture_path.read_text())
            with self.subTest(fixture=fixture_path.name):
                draft = self.create_input(AuthoringFormInput(**fixture['form']))
                # Nonempty fixture checks still go through the quote-validating helper.
                self.model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [dict(label='检查',
                    instruction=fixture['form']['checks'], source_quote=fixture['form']['checks'])]}, {})
                prepared = self.prepare(draft)
                self.assertEqual(prepared['preview']['body'], fixture['body'])
                result = self.generate(draft, prepared)
                row = self.row(result)
                self.assertEqual(row['logic_notes'], fixture['body'])
                self.assertTrue(_build_system_prompt(row).startswith(fixture['body'] + '\n\n'))
                self.assertEqual((Path(row['bundle_root_path']) / 'SKILL.md').read_bytes(), prepared['preview']['skill_md'].encode())

    def test_workspace_initial_version_keeps_original_bytes_and_freezes_source(self):
        from app.services import authoring_workspace_service as workspace
        from app.services.authoring_form_assembler import serialize_form_skill_md
        from app.services.general_task_service import _build_system_prompt
        source_text = '  \r\n先写第一节。\n第二节逐项展开。\n  '
        editing = AuthoringFormInput(processing='encounter', name='报告样例',
            authoring_entry={'original_text': source_text, 'route': 'encounter'})
        sections = [dict(title='第一节', source_quotes=['先写第一节。']),
                    dict(title='第二节', source_quotes=['第二节逐项展开。'])]
        material = dict(adapter_key='record-writing', material_id=str(uuid4()), material_revision=str(uuid4()),
                        source_revision=str(uuid4()))
        first_key = str(uuid4())
        with self.connection() as conn, patch.object(workspace.ADAPTERS['record-writing'], 'resolve_material',
                side_effect=lambda _conn, value, **_: value):
            root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key='record-writing',
                form=editing, user_id=self.user, is_admin=True)
            root_id = root['form_draft_id']
            saved = workspace.update_workspace(conn, root_id=root_id, user_id=self.user, is_admin=True,
                expected_workspace_revision=0, shape={'sections': sections}, materials={'primary': material})
            self.assertEqual(saved['workspace']['workspace_revision'], 1)
            args = dict(root_id=root_id, user_id=self.user, is_admin=True, request_key=first_key,
                        expected_workspace_revision=1, purpose='initial')
            attempt = workspace.reserve_attempt(conn, **args)
            self.assertEqual(workspace.reserve_attempt(conn, **args), attempt)
            self.assertEqual(forms.list_forms(conn, user_id=self.user)['total'], 1)
            self.assertEqual(forms.get_form(conn, form_draft_id=root_id, user_id=self.user,
                is_admin=True)['workspace']['attempts'][0]['status'], 'pending')
            applied = workspace._prepare_version(conn, root_id, first_key, attempt, user_id=self.user, is_admin=True)
            version = self.row(applied)
            self.assertEqual(version['logic_notes'], source_text)
            self.assertIn(source_text, _build_system_prompt(version))
            self.assertEqual((Path(version['bundle_root_path']) / 'SKILL.md').read_bytes(),
                serialize_form_skill_md('报告样例', source_text).encode('utf-8'))
            self.assertEqual(json.loads(version['skill_config_json'])['writing_section_requirements'],
                {'section_1': '先写第一节。', 'section_2': '第二节逐项展开。'})
            from tests.unit.test_record_writing import engine, original
            from app.services.material_blocks import record_writing
            record = original('合成材料。')
            host = engine([record])
            host.version = version
            host.shape = record_writing.declaration(version)
            host.prompt = _build_system_prompt(version)
            host.batches = [host.batch(host.originals, set())]
            requirements = host.requirements()
            key = host.shape.sections[0].key
            direct = json.loads(host.generation_messages(key)[1]['content'])
            materials = [original('合成材料。' * 900, str(index), f'ref{index}') for index in range(3)]
            packed = engine(materials)
            packed.version, packed.shape, packed.prompt = version, host.shape, host.prompt
            packed.generation_mode, packed.section_requirements = 'sections', requirements
            packed.context['source_kind'] = 'mda_medcase'
            packed.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
            packed.originals = []
            packed.budget.max_input = 4500
            packed.prepare()
            window = json.loads(packed.draft_messages(packed.draft_batches[0])[1]['content'])
            packed.draft_windows = [{'status': 'processed', 'drafts': {
                key: [{'text': '合成材料。[S1]', 'refs': ['S1']}]}}]
            combined = json.loads(packed.generation_messages(key,
                batch=packed.section_batches(packed.shape.sections[0])[0])[1]['content'])
            for body in (direct, window, combined):
                self.assertIn(source_text, body['task_context'])
                self.assertTrue(body['materials'])
            self.assertEqual({row['key']: row['requirement'] for row in window['sections']}, requirements)
            for body in (direct, combined):
                self.assertEqual([(row['key'], row['requirement']) for row in body['sections']],
                                 [(key, requirements[key])])
            from app.api.v1 import skill_test
            from unittest.mock import AsyncMock
            import asyncio
            actor = SimpleNamespace(user_id=self.user, is_admin=True)
            captured = AsyncMock(return_value='stream')
            with patch.object(skill_test, 'start_saved_version_preview', captured):
                response, run_id = asyncio.run(workspace.start_attempt(conn, root_id=root_id, actor=actor,
                    request_key=first_key, expected_workspace_revision=1, purpose='initial'))
            self.assertEqual((response, run_id), ('stream', attempt['run_id']))
            self.assertEqual(captured.call_args.args[1:3], (applied['skill_id'], applied['version_id']))
            self.assertEqual(captured.call_args.args[3].inputs, {
                'encounter': {'encounter_id': material['material_id'], 'version_id': material['material_revision']}})
            self.assertEqual(captured.call_args.kwargs['expected_material_revision'], material['source_revision'])
            self.assertNotIn('workspace', forms._project(forms._owned(conn, root_id, self.user))['assist'])
            internal = forms._owned(conn, attempt['source_draft_id'], self.user)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_source_read_only'):
                forms.archive_form(conn, form_draft_id=attempt['source_draft_id'],
                                   expected_revision=internal['revision'], user_id=self.user)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_source_read_only'):
                forms.update_form(conn, form_draft_id=attempt['source_draft_id'], expected_revision=internal['revision'],
                                  form=editing, user_id=self.user)
            self.assertEqual(forms._owned(conn, attempt['source_draft_id'], self.user)['revision'], internal['revision'])

    def test_binary_baseline_is_inherited_in_an_independent_new_version(self):
        from app.schemas.authoring_form import FormAsset
        fid = self.asset('binary.xlsx', b'PK\x03\x04')
        draft = self.create(assets=[FormAsset(file_id=fid, role='output_sample')])
        first = self.generate(draft, self.prepare(draft))
        form = AuthoringFormInput(**draft['form'])
        form.notes = '改稿'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        second = self.generate(updated, self.prepare(updated))
        self.assertNotEqual(first['version_id'], second['version_id'])
        self.assertEqual((Path(self.row(second)['bundle_root_path']) / 'assets/samples/output/binary.xlsx').read_bytes(), b'PK\x03\x04')
        self.assertFalse(self.row(first)['is_published'])

    def test_partial_workspace_revision_can_verify_same_saved_version_on_a_new_material(self):
        import asyncio
        from fastapi import HTTPException
        from unittest.mock import AsyncMock
        from app.api.v1 import skill_test
        from app.services import authoring_workspace_service as workspace
        from app.services import patient_record_publish_service as publish
        from app.services.check_result_completion import derive
        from app.services.material_blocks import record_writing
        from tests.unit import test_record_writing_deterministic as synthetic
        from tests.unit.test_record_writing import record_resolver

        adapter = workspace.ADAPTERS['record-writing']
        before, after = '按原文逐项说明。', '按原文逐项说明并分列。'
        form = AuthoringFormInput(processing='encounter', name='报告样例',
            authoring_entry={'original_text': before, 'route': 'encounter'})
        a, b = [dict(adapter_key='record-writing', material_id=str(uuid4()),
            material_revision=str(uuid4()), source_revision=str(uuid4())) for _ in range(2)]
        owner = dict(user_id=self.user, is_admin=True)
        actor = SimpleNamespace(**owner)
        previews, revoked = {}, set()

        def preview(_conn, run_id, **kwargs):
            if run_id in revoked:
                raise HTTPException(404)
            return previews[run_id]

        def resolve(_conn, value, **kwargs):
            if value['material_id'] in revoked:
                raise HTTPException(404)
            return value

        with self.connection() as conn, patch.object(adapter, 'resolve_material', side_effect=resolve), \
                patch.object(skill_test, '_project_saved_version_preview', side_effect=preview), \
                patch.object(adapter, 'assess_review', side_effect=lambda _c, _s, _v, rid:
                    previews[rid]['result_completion']['state'] == 'complete'), \
                patch.object(skill_test, 'start_saved_version_preview', new_callable=AsyncMock) as launch:
            root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key='record-writing',
                form=form, **owner)['form_draft_id']

            def read():
                return forms.get_form(conn, form_draft_id=root, **owner)['workspace']

            def update(**fields):
                return workspace.update_workspace(conn, root_id=root, expected_workspace_revision=read()['workspace_revision'],
                    **owner, **fields)['workspace']

            def request(purpose, base=None):
                return dict(root_id=root, request_key=str(uuid4()), expected_workspace_revision=read()['workspace_revision'],
                    purpose=purpose, **(dict(base_run_id=base['run_id'], base_version_id=base['version_id']) if base else {}))

            def launch_run(args):
                _, run_id = asyncio.run(workspace.start_attempt(conn, actor=actor, **args))
                _, persisted, _ = workspace._owned(conn, root, self.user)
                attempt = persisted['attempts'][args['request_key']]
                self.assertEqual(attempt['run_id'], run_id)
                return attempt

            def store(attempt, *, claim='合成原文。[S1]', status='success', partial=True):
                version = self.row(attempt)
                host = synthetic.host('合成原文。')
                host.version, host.shape = version, record_writing.declaration(version)
                synthetic.generated(host, synthetic.body(host, claim))
                with record_resolver(host):
                    host.audit_prose()
                report = synthetic.result(host)['output_object']
                if partial:
                    report['record_writing']['status'] = 'partial'
                completion = derive(report, version=version, status=status)
                self.assertEqual(completion['state'], 'incomplete' if partial else 'complete')
                snapshot = {'output_schema_json': version['output_schema_json']}
                conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,
                    run_purpose,status,created_at,output_object_json,skill_version_snapshot_json)
                    VALUES(%s,%s,%s,%s,'fixture','studio_eval',%s,'fixture',%s,%s)
                    ON CONFLICT(run_id) DO UPDATE SET output_object_json=excluded.output_object_json,status=excluded.status''',
                    (attempt['run_id'], attempt['skill_id'], attempt['version_id'], self.user, status,
                     json.dumps(report), json.dumps(snapshot)))
                conn.commit()
                previews[attempt['run_id']] = dict(status=status, run_id=attempt['run_id'],
                    skill_version_id=attempt['version_id'], result_completion=completion, result_view={'sections': [
                        {'key': 'section_1', 'text': '合成原文。', 'sources': ['s']}], 'refs': {'s': {}}})

            update(shape={'sections': [dict(title='第一节', source_quotes=[before])]}, materials={'primary': a})
            first = launch_run(request('initial'))
            for claim in ('**合成原文** [S1]', '本节未生成。', '无效出处。[S9]'):
                with self.subTest(claim=claim):
                    store(first, claim=claim)
                    self.assertFalse(read()['attempts'][0].get('can_revise'))
            store(first)
            revoked.add(first['run_id'])
            self.assertFalse(read()['attempts'][0].get('can_revise'))
            revoked.clear()
            first_state = read()
            self.assertTrue(first_state['attempts'][0]['can_revise'])
            self.assertIsNone(first_state['current'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_review_target_changed'):
                update(review_run_id=first['run_id'])
            with self.assertRaisesRegex(ValueError, 'workspace_review_target_changed'):
                publish.approve_encounter_trial(conn, skill_id=first['skill_id'], version_id=first['version_id'],
                    run_id=first['run_id'], user_id=self.user)
            conn.rollback()
            for forbidden in ('secondary', 'repeat', 'material'):
                with self.subTest(purpose=forbidden), self.assertRaises(forms.AuthoringFormError):
                    workspace.reserve_attempt(conn, **request(forbidden, first), **owner)
                conn.rollback()

            first_id = first['run_id']
            unit = first_state['views'][first_id]['units'][0]
            mark = dict(mark_id=str(uuid4()), run_id=first_id, unit_id=unit['unit_id'],
                unit_digest=unit['unit_digest'], text='分列')
            update(feedback_run_id=first_id, marks=[mark])
            with patch('app.services.authoring_assist_service._call', return_value=(None, TimeoutError())):
                revision = read()['workspace_revision']
                with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_diagnosis_unavailable'):
                    workspace.diagnose_feedback(conn, root_id=root, expected_workspace_revision=revision,
                        run_id=first_id, mark_ids=[mark['mark_id']], **owner)
                self.assertEqual(read()['workspace_revision'], revision)
                self.assertEqual(read()['feedback'][first_id]['changes'], [])
            raw_response = {'choices': [{'message': {'content': '合成诊断返回'}}]}
            def diagnose_stub(db, **kwargs):
                from app.services.llm_registry_service import record_llm_call
                record_llm_call(db, source_kind='sandbox', source_id=kwargs['audit_source_id'],
                    user_id=self.user, run_id=first_id, logical_call_id='synthetic-diagnosis',
                    generation_params={'workspace_diagnosis_response': raw_response})
                db.commit()
                return [dict(mark_id=mark['mark_id'], before=before, after=after)]

            with patch('app.services.authoring_trial_diagnose_service.diagnose_workspace',
                    side_effect=diagnose_stub):
                workspace.diagnose_feedback(conn, root_id=root, expected_workspace_revision=read()['workspace_revision'],
                    run_id=first_id, mark_ids=[mark['mark_id']], **owner)
            self.assertEqual(read()['feedback'][first_id]['diagnoses'], [
                dict(mark_ids=[mark['mark_id']], base_version_id=first['version_id'],
                     logical_call_id='synthetic-diagnosis', raw_response=raw_response)])
            revoked.add(first_id)
            self.assertEqual(read()['feedback'][first_id], {'unavailable': True})
            revoked.remove(first_id)
            original_feedback = update(feedback_run_id=first_id,
                choices=[dict(mark_id=mark['mark_id'], choice='apply')])['feedback'][first_id]

            v2 = launch_run(request('revision', first))
            self.assertEqual(v2['skill_id'], first['skill_id'])
            self.assertNotEqual(v2['version_id'], first['version_id'])
            self.assertEqual(self.row(v2)['logic_notes'], after)
            self.assertEqual(v2['material'], a)
            store(v2)
            self.assertIsNone(read()['current'])
            update(materials={'primary': b})
            material_args = request('material', v2)
            revoked.add(b['material_id'])
            with self.assertRaises(HTTPException):
                launch_run(material_args)
            conn.rollback()
            revoked.clear()
            with patch.object(workspace, '_prepare_version', side_effect=AssertionError('saved version only')):
                failed = launch_run(material_args)
                store(failed, status='failed')
                n = launch.call_count
                self.assertEqual(launch_run(material_args), failed)
                self.assertEqual(launch.call_count, n)
                failed_state = read()
                self.assertIsNone(failed_state['current'])
                self.assertIsNone(failed_state['review_target'])
                eligible = {item['run_id'] for item in failed_state['attempts'] if item.get('can_revise')}
                self.assertEqual(eligible, {v2['run_id'], first_id})
                self.assertEqual(failed_state['feedback'][first_id], original_feedback)
                swapped = launch_run(request('material', v2))
                for field in ('version_id', 'skill_id', 'source_draft_id', 'reference_readiness', 'shape'):
                    self.assertEqual(swapped[field], v2[field])
                self.assertEqual(launch.call_args.kwargs['expected_material_revision'], b['source_revision'])
                self.assertEqual(launch.call_args.args[3].inputs['encounter'], {
                    'encounter_id': b['material_id'], 'version_id': b['material_revision']})
                self.assertIsNone(read()['current'])
                # Even a complete receipt from a superseded request must leave current unset.
                store(failed, partial=False)
                self.assertIsNone(read()['current'])
                store(swapped, partial=False)
            self.assertEqual(read()['current'], {'version_id': v2['version_id'], 'run_id': swapped['run_id']})
            self.assertEqual(self.row(swapped)['logic_notes'], after)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_review_target_changed'):
                update(review_run_id=v2['run_id'])
            conn.rollback()
            self.assertEqual(update(review_run_id=swapped['run_id'])['review_target'], read()['current'])

    def test_failed_apply_can_be_reprepared_or_corrected_in_new_revision(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(sessions, 'apply_session', side_effect=RuntimeError('preflight failure')):
            with self.assertRaises(RuntimeError):
                self.generate(draft, prepared)
        again = self.prepare(draft)
        self.assertEqual(again['prepared_hash'], prepared['prepared_hash'])
        result = self.generate(draft, again)
        self.assertFalse(self.row(result)['is_published'])
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(sessions, 'create_session', side_effect=sessions.AuthoringError('route_unavailable')):
            with self.assertRaises(sessions.AuthoringError):
                self.generate(draft, prepared)
        form = AuthoringFormInput(**draft['form'])
        form.notes = '纠正后再生成'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        self.generate(updated, self.prepare(updated))

    def test_form_only_confirmation_and_source_guard_at_formal_owner(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(sessions, 'apply_session', side_effect=RuntimeError('pause before apply')):
            with self.assertRaises(RuntimeError):
                self.generate(draft, prepared)
        with self.connection() as conn:
            anchor = compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)
            state = self.store.get_session(user_id=self.user, session_id=anchor['session_id'])
            forged = deepcopy(state['current_valid_snapshot'])
            forged['skill_spec']['system_prompt'] += 'AI追加'
            with self.assertRaises(sessions.AuthoringError) as caught:
                sessions.submit_candidate(conn, session_id=anchor['session_id'], expected_revision=state['revision'],
                    candidate=forged, user_id=self.user, is_admin=True, store=self.store)
            self.assertIn('form_source_changed', caught.exception.detail)
            with self.assertRaisesRegex(sessions.AuthoringError, 'form_manual_only'):
                REAL_RUN_TURN(conn, session_id=anchor['session_id'], expected_revision=state['revision'],
                    turn_id=uuid4().hex, message='改写正文', user_id=self.user, is_admin=True, store=self.store)
            self.store._session_update(user_id=self.user, session_id=anchor['session_id'], mutate=lambda current: {
                **current, 'form_source': {**current['form_source'], 'confirmed': False}})
            with self.assertRaisesRegex(DraftConflict, 'form_review_required'):
                self.store.acquire_session_apply(user_id=self.user, session_id=anchor['session_id'],
                    expected_revision=state['revision'], apply_request_id=anchor['apply_request_id'])

    def test_generate_api_owner_and_server_fields_are_not_writable(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        def connection():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = connection
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'admin', 'test', 'test', 'standard')
        client = TestClient(app)
        draft = self.create()
        path = '/api/v1/general-authoring/forms/' + draft['form_draft_id']
        prepared_response = client.post(path + '/prepare', json={'expected_revision': 0})
        self.assertEqual(prepared_response.status_code, 200, prepared_response.text)
        prepared = prepared_response.json()['data']
        payload = dict(expected_revision=0, prepared_hash=prepared['prepared_hash'], checks_review_hash=prepared['checks_review_hash'])
        self.assertEqual(client.post(path + '/generate', json={**payload, 'session_id': 'forged'}).status_code, 422)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('other', 'admin', 'test', 'test', 'standard')
        self.assertEqual(client.post(path + '/prepare', json={'expected_revision': 0}).status_code, 404)
        self.assertEqual(client.post(path + '/generate', json=payload).status_code, 404)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'admin', 'test', 'test', 'standard')
        applied = client.post(path + '/generate', json=payload)
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertIn('version_id', applied.json()['data'])
        recovered = client.get(path).json()['data']
        self.assertEqual(recovered['generation']['apply_result'], applied.json()['data'])
        self.assertNotIn('session_id', recovered['generation'])

    def test_actual_library_acl_and_basis_ready_rechecked_after_prepare(self):
        from app.schemas.authoring_form import FormAsset
        fid = self.asset('input.txt', b'input')
        draft = self.create(assets=[FormAsset(file_id=fid, role='input_sample')])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (fid,))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_file_not_accessible'):
            self.generate(draft, prepared)
        fid = self.asset('formal.md', '依据'.encode())
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,'formal','guideline','library_upload',%s,'pending',false,'test','success','pending')''', (str(uuid4()), fid, self.user))
        draft = self.create(basis_file_ids=[fid])
        prepared = self.prepare(draft)
        self.assertEqual(prepared['issues'], [])
        self.assertTrue(any('formal.md' in n and '索引' in n for n in prepared['notices']))
        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET index_status='success',is_searchable=true WHERE source_file_id=%s", (fid,))
        prepared = self.prepare(draft)
        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET index_status='pending',is_searchable=false WHERE source_file_id=%s", (fid,))
        # Inventory freshness is still re-confirmed, but unreadable references
        # are a notice in the refreshed preparation, never a binding rejection.
        prepared = self.prepare(draft)
        self.assertTrue(any('索引' in n for n in prepared['notices']))
        result = self.generate(draft, prepared)
        self.assertTrue(result['version_id'])

    def test_table_revise_with_basis_files_keeps_bindings_and_regenerates(self):
        fid = self.asset('guide.md', b'guideline')
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,'formal','guideline','library_upload',%s,'success',true,'test','success','success')''', (str(uuid4()), fid, self.user))
        draft = self.create('table', basis_file_ids=[fid])
        first = self.generate(draft, self.prepare(draft))
        form = AuthoringFormInput(**draft['form'])
        form.notes = '试做后补充的说明'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        revised = self.generate(updated, self.prepare(updated))
        self.assertEqual(revised['skill_id'], first['skill_id'])
        self.assertNotEqual(revised['version_id'], first['version_id'])
        with self.connection() as conn:
            bound = conn.execute('''SELECT d.source_file_id FROM skill_kb_bindings b JOIN kb_documents d ON d.doc_id=b.doc_id
                WHERE b.skill_id=%s AND b.enabled''', (first['skill_id'],)).fetchall()
        self.assertEqual([r['source_file_id'] for r in bound], [fid])

    def switch_basis_after_first_generation(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        fid = self.asset('guide.md', b'guideline')
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,'formal','guideline','library_upload',%s,'success',true,'test','success','success')''', (str(uuid4()), fid, self.user))
            form = AuthoringFormInput(**draft['form'])
            form.basis_file_ids = [fid]
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        return first, updated, fid

    def test_a_skill_never_released_takes_the_basis_added_during_trials(self):
        first, updated, fid = self.switch_basis_after_first_generation()
        revised = self.generate(updated, self.prepare(updated))
        self.assertEqual(revised['skill_id'], first['skill_id'])
        with self.connection() as conn:
            self.assertEqual(forms.bound_basis_file_ids(conn, first['skill_id']), [fid])

    def test_rejected_publish_attempt_does_not_freeze_unreleased_bindings(self):
        first, updated, fid = self.switch_basis_after_first_generation()
        with self.connection() as conn:
            conn.execute('''INSERT INTO publish_attempt_audit(attempt_id,skill_id,skill_version_id,caller,decision,ts)
                VALUES(%s,%s,%s,'test','rejected',NOW())''',(str(uuid4()),first['skill_id'],first['version_id']))
        self.generate(updated,self.prepare(updated))
        with self.connection() as conn:
            self.assertEqual(forms.bound_basis_file_ids(conn,first['skill_id']),[fid])

    def test_a_document_bound_for_another_use_does_not_pass_for_the_basis(self):
        from app.services.file_binding_service import create_file_binding
        first, updated, fid = self.switch_basis_after_first_generation()
        prepared = self.prepare(updated)
        with self.connection() as conn:
            create_file_binding(conn, skill_id=first['skill_id'], file_id=fid, user_id=self.user, is_admin=True, binding_role='sample')
            conn.commit()
        with self.assertRaisesRegex(forms.AuthoringFormError, 'basis_bound_with_other_role'):
            self.generate(updated, prepared)

    def test_a_released_skill_stages_basis_without_changing_live_bindings(self):
        first, updated, _ = self.switch_basis_after_first_generation()
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (first['version_id'],))
        revised = self.generate(updated, self.prepare(updated))
        self.assertEqual(revised['skill_id'], first['skill_id'])
        from app.services.skill_reference_scope_service import candidate
        self.assertEqual([m['file_id'] for m in candidate(self.row(revised))['members']], updated['form']['basis_file_ids'])
        with self.connection() as conn:
            self.assertEqual(forms.bound_basis_file_ids(conn, first['skill_id']), [])

    def test_professional_binary_in_exact_baseline_is_frozen_and_drift_is_refused(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        root = Path(self.row(first)['bundle_root_path'])
        form = AuthoringFormInput(**draft['form'])
        form.notes = '纯文本改稿'
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        binary_path = root / 'professional.xlsx'
        binary_path.write_bytes(b'PK\x03\x04')
        self.assertTrue(any(f['path'] == 'professional.xlsx' for f in self.prepare(updated)['bundle_assets']['files']))
        binary_path.unlink()  # This test owns only this fixture file.
        prepared = self.prepare(updated)
        binary_path.write_bytes(b'PK\x03\x04')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_source_changed'):
            self.generate(updated, prepared)
        self.assertEqual(binary_path.read_bytes(), b'PK\x03\x04')

    def test_binary_path_negation_and_explanatory_mention_are_not_dependencies(self):
        from app.schemas.authoring_form import FormAsset
        fid = self.asset('template.xlsx', b'PK\x03\x04')
        for notes in ('不要读取 assets/templates/template.xlsx', '说明：assets/templates/template.xlsx 尚未进目录'):
            draft = self.create(assets=[FormAsset(file_id=fid, role='template')], notes=notes)
            prepared = self.prepare(draft)
            self.assertEqual(prepared['issues'], [])

    def test_document_prepare_generate_reload_and_revise_derive_exact_section_entry(self):
        from app.services import document_section_organize as sections
        fid = self.asset('document.md', '原文条目'.encode())
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,'document','guideline','library_upload',%s,'success',true,'test','success','success')''',
                (str(uuid4()), fid, self.user))
            f = AuthoringFormInput(name='文档整理', purpose='逐段摘录', input='下方绑定文档',
                output='栏目：条目、内容、出处。', processing='document', basis_file_ids=[fid])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'legacy_authoring_read_only'):
                forms.create_form(conn, create_request_id=str(uuid4()), form=f, user_id=self.user, is_admin=True)
        draft = self.create_input(f)
        prepared = self.prepare(draft)
        self.assertFalse(prepared['issues'])
        first = self.generate(draft, prepared)
        entry = first['document_batch_entry']
        self.assertEqual((first['editor_kind'], entry['editor_kind']), ('form', 'workflow_v2'))
        child = self.row(first)
        self.assertEqual(json.loads(child['authoring_meta_json'])['document_batch_intent']['columns'], ['条目', '内容', '出处'])
        self.assertTrue((Path(child['bundle_root_path']) / 'SKILL.md').read_bytes() == prepared['preview']['skill_md'].encode(), 'SKILL.md: system_prompt')
        parent = self.row(entry)
        graph = json.loads(parent['compiled_dsl_json'])
        self.assertTrue(sections.qualified_definition(graph))
        ref = graph['nodes'][2]['config']['body']['nodes'][0]['config']
        self.assertEqual(ref['skill_version_id'], first['version_id'])
        self.assertFalse(parent['is_published'])
        self.assertFalse(child['is_published'])
        self.assertEqual(self.generate(draft, prepared), first)
        with self.connection() as conn:
            restored = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
            self.assertEqual(restored['generation']['apply_result']['document_batch_entry'], entry)
            f.notes = '保留条目原文'
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=f, user_id=self.user)
        second = self.generate(updated, self.prepare(updated))
        self.assertEqual(second['skill_id'], first['skill_id'])
        self.assertNotEqual(second['version_id'], first['version_id'])
        # A revise gives the same entry workflow a new version, not another workflow.
        self.assertEqual(second['document_batch_entry']['skill_id'], entry['skill_id'])
        self.assertEqual(second['document_batch_entry']['editor_kind'], 'workflow_v2')
        self.assertEqual(second['editor_kind'], 'form')
        self.assertNotEqual(second['document_batch_entry']['version_id'], entry['version_id'])
        graph = json.loads(self.row(second['document_batch_entry'])['compiled_dsl_json'])
        self.assertEqual(graph['nodes'][2]['config']['body']['nodes'][0]['config']['skill_version_id'], second['version_id'])
        self.model.call_structured_exact.assert_not_called()
