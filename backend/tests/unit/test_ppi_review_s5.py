"""Synthetic S5 entry, workbook and live export ACL tests; no model calls."""
from tests.support import test_env  # noqa: F401
import asyncio
from copy import deepcopy
import json
import tempfile
import unittest
from pathlib import Path
from io import BytesIO
from unittest.mock import patch
from types import SimpleNamespace
from fastapi import HTTPException
from openpyxl import load_workbook
from app.services import table_review_entry_service as entry, table_review_export_service as export
from app.services.table_review_projection import project
from app.services import table_review_service as table
from tests.unit.test_ppi_review_s1s2 import workbook, MAPPING
from app.services.table_prescription_material import prepare_table_prescriptions
from tests.unit import test_table_review_pg as ledger_fixture


def rows_fixture():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'synthetic.xlsx'
        workbook(path, (1,) * 6)
        material = prepare_table_prescriptions(path, file_id='fixture', sheet='synthetic',
            header_rows=[1], data_start_row=2, column_mapping=MAPPING)
    rows = []
    for i, p in enumerate(material['prescriptions']):
        p['fields'].update(department='=synthetic', doctor_id='00123', prescription_id=f'000{i}')
        status = ['合理', '不合理', '需人工', 'technical_failures', 'pending', 'skipped'][i]
        result = None
        if i < 3:
            checks = [{'check_key': key, 'issue_type': 'dose', 'verdict': status, 'assessability': 'checked',
                'reason': ' @synthetic', 'recommendation': '\t=unsafe', 'gap_reasons': ['+gap'],
                'basis': [{'document_name': '合成指南', 'document_id': 'synthetic-doc', 'page_no': 7,
                          'source_ref': 'synthetic-ref', 'quote': '合成原文'}]} for key in ['dose', 'frequency']]
            result = {'verdict': status, 'checks': checks, 'execution_status': 'succeeded'}
        if i == 5:
            p['ppi_medication_ids'] = []; p['medications'][0]['drug_identity']['class'] = 'other'
            result = {'verdict': None, 'checks': [], 'execution_status': 'skipped_no_ppi'}
        rows.append({'profile': 'ppi_table_review/v1', 'item_index': i, 'item_key': p['item_key'],
            'status': 'success' if result else 'failed' if i == 3 else 'pending', 'error_code': '-failure' if i == 3 else None,
            'attempt': 1, 'frozen_input_json': json.dumps(p), 'result_json': json.dumps({'result': result}) if result else None,
            'cost_json': json.dumps({'logical_calls': 1, 'http_attempts': 1, 'prompt_tokens': 10, 'completion_tokens': 2, 'duration_ms': 40}), 'attempts_json': '[]'})
    return rows


class ProjectionWorkbookTests(unittest.TestCase):
    def test_totals_groups_dedup_numbers_text_citations_and_every_state(self):
        projection = project(rows_fixture()); c = projection['counts']
        self.assertEqual(c['total'], 6)
        self.assertEqual(c['total'], c['skipped'] + c['ppi_prescriptions'])
        self.assertEqual(c['ppi_prescriptions'], sum(c[k] for k in ['合理', '不合理', '需人工', 'technical_failures', 'pending']))
        self.assertEqual([c[k] for k in ['合理', '不合理', '需人工', 'technical_failures', 'pending', 'skipped']], [1]*6)
        self.assertEqual(projection['by_issue_type'][0]['prescriptions'], 2)
        self.assertEqual(projection['by_doctor'][0]['label'], '00123')
        book = load_workbook(BytesIO(export.workbook_bytes(projection)), data_only=False)
        for name in ['逐处方', '药品明细', '检查明细']: self.assertEqual(book[name].max_row, 7)
        self.assertEqual(book['逐处方']['B2'].value, '0000')
        self.assertEqual(book['逐处方']['D2'].value, '00123')
        self.assertEqual(book['逐处方']['H2'].data_type, 'n')
        self.assertEqual(book['统计']['C2'].value, c['total'])
        self.assertEqual(book['逐处方']['C2'].value, "'=synthetic")
        self.assertEqual(book['检查明细']['F2'].value, "' @synthetic")
        self.assertEqual(book['检查明细']['G2'].value, "'\t=unsafe")
        self.assertIn('合成指南 第7页 [synthetic-doc]', book['检查明细']['I2'].value)
        for sheet in book:
            for row in sheet:
                for cell in row:
                    self.assertNotEqual(cell.data_type, 'f')
                    if isinstance(cell.value, str): self.assertEqual(cell.data_type, 's')
        book.close()

    def test_formula_characters_and_controls_all_text_surfaces(self):
        for value in ['=1+1', '+SUM(A1)', '-1+1', '@cmd', '  =1', '\tfoo', '\rfoo', '\nfoo']:
            rows = rows_fixture(); p = json.loads(rows[0]['frozen_input_json'])
            p['fields'].update(prescription_id=value, department=value, doctor_id=value, diagnoses=value)
            p['medications'][0]['fields']['raw_name'] = value
            rows[0]['frozen_input_json'] = json.dumps(p)
            book = load_workbook(BytesIO(export.workbook_bytes(project(rows))))
            for address in ['B2', 'C2', 'D2', 'E2']:
                self.assertEqual(book['逐处方'][address].value, "'" + value)
                self.assertEqual(book['逐处方'][address].data_type, 's')
            self.assertEqual(book['药品明细']['D2'].value, "'" + value)
            book.close()

    def test_no_ppi_is_counted_before_dispatch_but_resume_still_available(self):
        rows = rows_fixture(); rows[5].update(result_json=None, status='pending')
        projection = project(rows)
        self.assertEqual(projection['counts']['skipped'], 1)
        self.assertEqual(projection['counts']['total'], projection['counts']['ppi_prescriptions'] + projection['counts']['skipped'])
        self.assertTrue(projection['unfinished'])

    def test_non_ppi_technical_failure_is_not_hidden_as_skipped(self):
        rows = rows_fixture(); rows[5].update(result_json=None, status='failed', error_code='synthetic-structure-failure')
        projection = project(rows); c = projection['counts']
        self.assertEqual(c['technical_failures'], 2)
        self.assertEqual(c['ppi_technical_failures'], 1)
        self.assertEqual(projection['items'][5]['status'], 'technical_failures')
        self.assertEqual(c['total'], c['ppi_prescriptions'] + c['non_ppi_prescriptions'])
        self.assertEqual(c['ppi_prescriptions'], sum(c[k] for k in ['合理', '不合理', '需人工', 'ppi_technical_failures', 'pending']))

    def test_saved_result_wins_lost_ledger_status(self):
        rows = rows_fixture(); rows[0]['status'] = 'running'
        self.assertEqual(project(rows)['counts']['合理'], 1)


class EntryTests(unittest.TestCase):
    def test_two_headers_mapping_preview_complete_prescriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.xlsx'; workbook(path, (2, 3), two_headers=True)
            inspection = entry.inspect_table(path)
            self.assertEqual(inspection['mapping']['header_rows'], [2, 3])
            self.assertEqual(inspection['mapping']['column_mapping'], MAPPING)
            with patch.object(table, 'read_material', side_effect=lambda conn, inputs, uid:
                    prepare_table_prescriptions(path, file_id=inputs['file'], **json.loads(inputs['mapping']))):
                result = entry.preview(None, file_id='fixture', mapping=inspection['mapping'], user_id='owner')
            self.assertTrue(result['ready']); self.assertEqual(result['counts']['drug_lines'], 5)
            self.assertEqual(len(result['samples'][1]['medications']), 3)

    def test_duplicate_header_not_guessed_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.csv'; path.write_text('处方号,药名,数量,数量\n001,synthetic,1,1\n')
            result = entry.inspect_table(path)
            self.assertNotIn('medications.quantity', result['mapping']['column_mapping'])
            self.assertEqual(result['mapping']['sheet'], 'CSV')

    def test_exact_asset_and_publish_acl_required(self):
        from app.services import skill_run_service as service
        from app.services.ppi_review_workflow import fixed_definition
        target = {'can_run': True, 'version': {'compiled_dsl_json': json.dumps(fixed_definition(['synthetic']))}}
        with patch.object(service, 'resolve_public_run_target', return_value=target) as resolver:
            entry.require_workflow(None, 's', 'pin', 'u', False)
            self.assertEqual(resolver.call_args.kwargs['version_id'], 'pin')
            target['version']['compiled_dsl_json'] = '{}'
            with self.assertRaises(HTTPException): entry.require_workflow(None, 's', 'pin', 'u', False)
            target.update(can_run=False, block_reason='not_published')
            with self.assertRaises(HTTPException): entry.require_workflow(None, 's', 'pin', 'u', False)

    def test_publish_proof_compares_ppi_target_and_rejects_drift(self):
        from app.services import general_workflow_v2_service as v2
        from app.services.ppi_review_workflow import fixed_definition
        definition = fixed_definition(['synthetic'])
        definition['frozen_dependencies'] = {}
        hashes = v2.workflow_v2_hashes(definition)
        snapshot = {'mode': 'mock', 'task_name': 'ppi_table_review_v1'}
        proof = {**hashes, 'test_scope': 'full_workflow', 'resolved_model_snapshot': snapshot}
        saved = {'run_id': 'r', 'user_id': 'u', 'created_at': 'fixture', 'ended_at': 'fixture',
                 'skill_version_snapshot_json': json.dumps({'workflow_v2_proof': proof})}
        with patch.object(table, 'resolve_model', return_value=(None, snapshot)) as resolve, \
             patch.object(v2, 'resolve_workflow_v2_model', side_effect=AssertionError('wrong route')), \
             patch.object(v2, 'fetch_all', return_value=[saved]), \
             patch('app.services.managed_external_operation_executor.executed_workflow_write_nodes', return_value=set()), \
             patch.object(v2, 'executed_workflow_skill_nodes', return_value={}):
            matched = v2.match_workflow_v2_proof_runs(None, skill_id='s', version_id='pin', workflow_definition=definition, owner_user_id='u')
            self.assertEqual(matched['matched_runs'], ['r'])
            old = deepcopy(definition)
            old['nodes'][2]['config']['body']['nodes'][2]['config']['generation']['max_tokens'] = 8192
            old_proof = {**proof, **v2.workflow_v2_hashes(old)}
            saved['skill_version_snapshot_json'] = json.dumps({'workflow_v2_proof': old_proof})
            self.assertEqual(v2.match_workflow_v2_proof_runs(None, skill_id='s', version_id='pin', workflow_definition=definition, owner_user_id='u')['matched_runs'], [])
            saved['skill_version_snapshot_json'] = json.dumps({'workflow_v2_proof': proof})
            resolve.return_value = (None, {'mode': 'live', 'model_id': 'changed'})
            self.assertEqual(v2.match_workflow_v2_proof_runs(None, skill_id='s', version_id='pin', workflow_definition=definition, owner_user_id='u')['matched_runs'], [])

    def test_start_pins_public_version_and_forwards_confirmed_hash_to_runtime(self):
        from unittest.mock import AsyncMock
        from app.api.v1.skill_runs import start_table_review_endpoint, TableReviewStartRequest
        payload = TableReviewStartRequest(skill_id='s', skill_version_id='pin', file_id='f', mapping={'sheet': 'synthetic'}, material_hash='expected')
        user = SimpleNamespace(user_id='u', role='member')
        with patch.object(entry, 'require_workflow', return_value={'version': {'compiled_dsl_json': '{}'}}), patch.object(entry, 'preview', return_value={'ready': True, 'material_hash': 'expected'}), \
             patch('app.api.v1.skill_runs.create_skill_run', new_callable=AsyncMock, return_value={'run_id': 'r'}) as create:
            asyncio.run(start_table_review_endpoint(payload, None, user))
            request = create.call_args.args[1]
            self.assertEqual(request.skill_version_id, 'pin')
            self.assertEqual(request.general_input['file'], 'f')
            self.assertEqual(request.runtime_options.options['table_material_hash'], 'expected')

    def test_start_revalidates_preview_before_create(self):
        from app.api.v1.skill_runs import start_table_review_endpoint, TableReviewStartRequest
        payload = TableReviewStartRequest(skill_id='s', skill_version_id='pin', file_id='f', mapping={}, material_hash='expected')
        user = SimpleNamespace(user_id='u', role='member')
        with patch.object(entry, 'require_workflow', return_value={'version': {'compiled_dsl_json': '{}'}}), patch.object(entry, 'preview', return_value={'ready': True, 'material_hash': 'changed'}), \
             patch('app.api.v1.skill_runs.create_skill_run') as create:
            with self.assertRaises(HTTPException): asyncio.run(start_table_review_endpoint(payload, None, user))
            create.assert_not_called()


class ExportACLPGTests(unittest.TestCase):
    setUpClass = classmethod(ledger_fixture.TableLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(ledger_fixture.TableLedgerPG.tearDownClass.__func__)
    connection = ledger_fixture.TableLedgerPG.connection
    setUp = ledger_fixture.TableLedgerPG.setUp

    def test_admin_import_creates_only_private_unpublished_validated_draft(self):
        import importlib.util
        import os
        from app.core.config import get_settings
        from app.services.ppi_review_workflow import qualified_definition
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('ppi_import_s5', root / 'scripts/import_ppi_review_workflow.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with self.connection() as conn:
            with self.assertRaises(ValueError): module.import_draft(conn, user_id=self.owner, doc_ids=['synthetic'], skill_code='new-synthetic')
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
            doc_id, file_id = 'doc-'+self.sid, 'file-'+self.sid
            conn.execute("INSERT INTO files(file_id,original_name,file_sha256,file_size_bytes,owner_user_id,storage_key,created_at) VALUES(%s,'synthetic-guideline.pdf','synthetic',1,%s,'synthetic-key','fixture')", (file_id, self.owner))
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','fixture')", (doc_id,))
            conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,index_status,is_searchable,active_parse_run_id,created_at)
                VALUES(%s,'合成指南','guideline',%s,'success','success','success',true,'synthetic-parse','fixture')""", (doc_id, file_id))
            with patch.dict(os.environ, {'FEATURE_GENERAL_ENGINE': 'true', 'FEATURE_GENERAL_WORKFLOW_V2': 'true'}):
                get_settings.cache_clear()
                try:
                    result = module.import_draft(conn, user_id=self.owner, doc_ids=[doc_id], skill_code='new-'+self.sid)
                finally: get_settings.cache_clear()
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (result['skill_id'],)).fetchone()
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['skill_version_id'],)).fetchone()
            self.assertEqual((skill['status'], skill['visibility_scope'], version['is_published']), ('draft', 'user', 0))
            definition = json.loads(version['compiled_dsl_json'])
            self.assertTrue(qualified_definition(definition))
            from app.services.ppi_review_workflow import definition_content_version
            self.assertEqual(definition_content_version(definition), 'v7')
            self.assertEqual(version['version_label'], 'ppi-v7-20261005')
            self.assertEqual(definition['nodes'][2]['config']['max_concurrency'], 6)
            judge = definition['nodes'][2]['config']['body']['nodes'][2]
            self.assertEqual(judge['config']['generation']['max_tokens'], 16384)
            self.assertEqual(version['validation_result'], 'pass')
            self.assertFalse(result['published'])
            self.assertIn('/skill-studio/flow/', result['editor_url'])

    def test_freeze_rejects_file_changed_after_confirmed_preview(self):
        from app.services.general_workflow_v2_executors import NodeFailure
        self.ctx.runtime_options = {'table_material_hash': 'changed'}
        with self.assertRaises(NodeFailure) as exc: table.freeze(self.ctx, self.material)
        self.assertEqual(exc.exception.code, 'workflow_table_preview_drift')

    def test_wrong_owner_revoked_file_guideline_cannot_export(self):
        with self.connection() as conn:
            with self.assertRaises(HTTPException) as exc: export.export_table(conn, self.parent, user_id=self.other)
            self.assertEqual(exc.exception.status_code, 403)
            with patch.object(table, 'read_material', side_effect=HTTPException(403, 'file revoked')):
                with self.assertRaises(HTTPException): export.export_table(conn, self.parent, user_id=self.owner)
            with patch('app.services.general_workflow_v2_service.DbDependencyResolver._readable_document', side_effect=HTTPException(403, 'source revoked')):
                with self.assertRaises(HTTPException): export.export_table(conn, self.parent, user_id=self.owner)

    def test_export_refresh_from_separate_connection_same_projection(self):
        with patch('app.services.general_workflow_v2_service.DbDependencyResolver._readable_document', return_value={}):
            with self.connection() as conn: first = table.summary(conn, self.parent, user_id=self.owner)
            with self.connection() as conn:
                second = table.summary(conn, self.parent, user_id=self.owner)
                book = load_workbook(BytesIO(export.export_table(conn, self.parent, user_id=self.owner)))
            self.assertEqual(first, second); self.assertEqual(first['counts']['total'], 3)
            self.assertEqual(book['逐处方'].max_row, 4); book.close()


if __name__ == '__main__': unittest.main()
