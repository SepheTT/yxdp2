"""Form source selection uses the existing read-only catalog and version owner."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_assembler as assembler
from app.services import authoring_form_compile_service as compile
from app.services.skill_brief import digest
from tests.unit import test_authoring_form_compile_pg as compile_pg

OPERATION = dict(connection_id='material_source', operation_id='fetch_material')


def connection():
    return dict(connection_id='material_source', display_name='资料系统', operations=[dict(
        operation_id='fetch_material', display_name='获取资料', status='active', effect='read',
        method='GET', path='/materials', request_fields=[], response_format='json',
        response_fields=[], sample_response={})])


class FormExternalOperationTests(unittest.TestCase):
    def catalog(self):
        entries = [dict(id='input.' + kind, version=1, selectable=True, bindings=[dict(
            id='input.' + kind + ':fields', availability={'available': True},
            selectable_as=['input_schema.fields'])]) for kind in ('text', 'file', 'encounter')]
        source = connection()
        source['operations'][0]['selectable'] = True
        return dict(catalog_revision='form-operation-test', entries=entries,
                    templates=[dict(id='check_one_record', variant='general_record_check', selectable=True,
                                    catalog_entry_ref=dict(id='template.check_one_record', version=1, variant='general_record_check'))],
                    nodes=[dict(type=kind, selectable=True) for kind in
                           ('start_input', 'table_prepare', 'iteration', 'skill', 'table_review_result', 'output')],
                    operations={'connections': [source]})

    def form(self, processing='material', **extra):
        return AuthoringFormInput(name='资料处理', purpose='整理资料', input='指定资料编号', output='说明出处',
                                  processing=processing, **extra)

    def test_absent_operation_preserves_saved_json_and_hash(self):
        form = self.form()
        saved = dict(mode='ability', name='资料处理', purpose='整理资料', input='指定资料编号', checks='',
                     steps='', output='说明出处', basis='', notes='', assets=[], basis_file_ids=[],
                     processing='material', record_variant='general_record_check', asset_operations=[])
        self.assertTrue(form.model_dump() == saved, 'authoring_form: saved JSON')
        self.assertTrue(digest(form.model_dump()) == digest(saved), 'authoring_form: saved hash')
        self.assertTrue(AuthoringFormInput(**saved, operation=None).model_dump() == saved)
        self.assertNotIn('external_operations', assembler.assemble_form_candidate(form, checks=[], bundle_files=[dict(path='README.md', content='# 使用说明')], resources=[])['skill_spec'])
        self.assertEqual(assembler.form_choices(form)['source'], 'runtime')

    def test_all_processing_types_bind_read_operation_without_changing_input_contract(self):
        catalog = self.catalog()
        for processing in ('material', 'table', 'encounter'):
            with self.subTest(processing=processing):
                form = self.form(processing, operation=OPERATION, checks='核对资料')
                checks = [dict(check_id='check_1', label='核对', instruction='核对资料', source_quote='核对资料', no_concern_basis_roles=['object_original'])]
                errors, _, brief, candidate = compile.deterministic_form_checks(form, catalog, [], bundle=[], asset_errors=[], checks=checks)
                self.assertFalse(bool(errors), 'authoring_form: operation selection')
                self.assertTrue(candidate['skill_spec']['external_operations'] == [OPERATION])
                self.assertEqual(brief['choices']['source'], 'operation')
                self.assertTrue(candidate['skill_spec']['input_schema'] == assembler.form_input_schema(self.form(processing)))

    def test_missing_disabled_and_write_operations_block_all_processing_types(self):
        for processing in ('material', 'table', 'encounter'):
            for state in ('missing', 'disabled', 'write'):
                with self.subTest(processing=processing, state=state):
                    catalog = self.catalog()
                    if state == 'missing':
                        catalog['operations']['connections'] = []
                    else:
                        operation = catalog['operations']['connections'][0]['operations'][0]
                        operation['selectable' if state == 'disabled' else 'effect'] = False if state == 'disabled' else 'write'
                    errors, _, _, candidate = compile.deterministic_form_checks(self.form(processing, operation=OPERATION), catalog, [], bundle=[], asset_errors=[], checks=[])
                    selected = next(e for e in errors if e['code'] == 'form_operation_unavailable')
                    self.assertTrue(selected['field_keys'] == ['operation'])
                    self.assertIn('重新选择', selected['message_template'])
                    self.assertIsNone(candidate)

    def test_his_requirement_points_to_form_and_selected_operation_needs_no_binding_notice(self):
        catalog = self.catalog()
        form = self.form(steps='自动从HIS获取病历')
        errors, notices = compile.operation_requirements(form, catalog)
        self.assertFalse(bool(errors))
        self.assertIn('资料从哪来', ''.join(notices))
        self.assertNotIn('专业模式', ''.join(notices))
        form.operation = AuthoringFormInput(operation=OPERATION).operation
        errors, notices = compile.operation_requirements(form, catalog)
        self.assertFalse(bool(errors or notices))
        errors, _ = compile.operation_requirements(self.form(steps='自动从HIS获取病历'), {'operations': {'connections': []}})
        self.assertEqual(errors[0]['code'], 'form_his_unavailable')


class FormExternalOperationPGTests(unittest.TestCase):
    setUpClass = classmethod(compile_pg.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(compile_pg.FormCompilePGTests.tearDownClass.__func__)
    connection = compile_pg.FormCompilePGTests.connection
    setUp = compile_pg.FormCompilePGTests.setUp
    create = compile_pg.FormCompilePGTests.create
    prepare = compile_pg.FormCompilePGTests.prepare
    generate = compile_pg.FormCompilePGTests.generate
    row = compile_pg.FormCompilePGTests.row

    def add_source(self):
        from app.services.managed_external_connection_service import create_connection
        from uuid import uuid4
        self.operation = dict(OPERATION, connection_id='materials_' + uuid4().hex)
        source = dict(connection(), connection_id=self.operation['connection_id'])
        with self.connection() as conn:
            create_connection(conn, {**source, 'base_url': 'https://example.invalid', 'auth_type': 'none'}, actor=self.user)
            # Fixture readiness only; no external call or running application data.
            conn.execute("UPDATE managed_external_connections SET last_check_status='success', last_checked_revision=config_revision WHERE connection_id=%s", (self.operation['connection_id'],))
            conn.commit()

    def test_prepare_generate_registers_operation_on_exact_version_for_all_processing_types(self):
        self.add_source()
        from app.services import skill_service
        real_register = skill_service.set_version_external_operations
        for processing in ('material', 'table', 'encounter'):
            with self.subTest(processing=processing):
                draft = self.create(processing, operation=self.operation)
                prepared = self.prepare(draft)
                self.assertFalse(bool(prepared['issues']), 'authoring_form: prepare issues')
                with patch.object(skill_service, 'set_version_external_operations', wraps=real_register) as registered:
                    result = self.generate(draft, prepared)
                self.assertEqual(registered.call_count, 1)
                self.assertTrue(registered.call_args.kwargs['bindings'] == [self.operation])
                self.assertEqual(registered.call_args.kwargs['version_id'], result['version_id'])
                config = json.loads(self.row(result)['skill_config_json'])
                self.assertTrue(config['external_operations'] == [self.operation], 'skill_config: external_operations')
                self.assertTrue(self.generate(draft, prepared) == result)

    def test_prepare_rechecks_missing_or_disabled_operation(self):
        self.add_source()
        for processing in ('material', 'table', 'encounter'):
            for state in ('missing', 'disabled'):
                with self.subTest(processing=processing, state=state):
                    operation = dict(self.operation, operation_id='unknown') if state == 'missing' else self.operation
                    with self.connection() as conn:
                        conn.execute('UPDATE managed_external_connections SET status=%s WHERE connection_id=%s',
                                     ('inactive' if state == 'disabled' else 'active', self.operation['connection_id']))
                        conn.commit()
                    prepared = self.prepare(self.create(processing, operation=operation))
                    self.assertIn('form_operation_unavailable', [e['code'] for e in prepared['issues']])
                    self.assertIsNone(prepared['candidate'])

    def test_unselected_form_keeps_empty_version_operations(self):
        for processing in ('material', 'table', 'encounter'):
            with self.subTest(processing=processing):
                draft = self.create(processing)
                self.assertNotIn('operation', draft['form'])
                prepared = self.prepare(draft)
                self.assertFalse(bool(prepared['issues']), 'authoring_form: prepare issues')
                result = self.generate(draft, prepared)
                config = json.loads(self.row(result)['skill_config_json'])
                self.assertTrue(config['external_operations'] == [], 'skill_config: external_operations')
