"""Current generic dependencies survive retirement; legacy executors stay absent."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import terminology_collection as inventory
from app.services.launch_input_validator import LaunchInputValidationError, validate_launch_input_files
from app.services.terminology_vocabulary import load_seed


class PublishedFileContractTests(unittest.TestCase):
    def test_published_contract_is_loaded_without_adapter_inference(self):
        contract = dict(requires_upload=True, accepts_file_types=['xlsx'], max_files_per_run=1)
        with patch('app.services.launch_input_validator.fetch_all', side_effect=[
            [dict(launch_contract_json=contract, runtime_adapter='workflow')],
            [dict(file_id='file', original_name='table.pdf', file_size_bytes=4)],
        ]) as read:
            with self.assertRaises(LaunchInputValidationError) as error:
                validate_launch_input_files(object(), skill_ids=['skill'], file_ids=['file'], enabled=True)
        self.assertEqual(error.exception.detail['error'], 'invalid_file_type')
        self.assertIn('is_published = 1', read.call_args_list[0].args[1])

    def test_every_selected_published_file_contract_is_enforced(self):
        with self.assertRaises(LaunchInputValidationError):
            validate_launch_input_files(object(), enabled=True,
                skill_metas=[dict(launch_contract_json=dict(requires_upload=True, accepts_file_types=[ext]))
                             for ext in ['xlsx', 'csv']],
                file_metas=[dict(file_id='file', original_name='table.xlsx', file_size_bytes=4)])

    def test_retired_adapter_name_cannot_supply_a_missing_file_contract(self):
        result = validate_launch_input_files(object(), enabled=True,
            skill_metas=[dict(runtime_adapter='clinical_table_batch')],
            file_metas=[dict(file_id='file', original_name='table.pdf')])
        self.assertFalse(result.checked)


class FrozenTableInventoryTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(user_id='owner', role='admin', is_admin=True)
        self.marker = dict(kind='user_table_review/v1', item_count=1,
            inputs=dict(file='file', mapping=dict(supply_days_mapping={'frequency': '频次'})))
        self.run = dict(run_id='run', user_id='owner', inputs_json={'_table_review': self.marker})
        self.file = dict(file_id='file', file_sha256='hash', stored_path='/synthetic', owner_user_id='owner')
        self.obj = dict(rows=[dict(row=2, fields={'频次': '院频'})], cell_refs={
            'cell': dict(field='频次', file_id='file', file_hash='hash', sheet='Sheet',
                         anchor='A2', coordinate='A2', raw_text='院频')})
        self.rows = [dict(frozen_input_json=self.obj)]

    def scan(self):
        inv = inventory.Inventory()
        with patch.object(inventory, 'fetch_one', return_value=self.run), \
             patch.object(inventory, '_table_file', return_value=self.file), \
             patch.object(inventory, 'file_hash', return_value='hash'), \
             patch.object(inventory, '_frozen_table_rows', return_value=self.rows), \
             patch.object(inventory.vocabulary, 'current_public', return_value=load_seed()):
            inventory.scan_table(object(), inv, dict(table_run_id='run'), self.user)
        return inv

    def test_current_frozen_object_preserves_unknown_and_physical_cell(self):
        report = self.scan().report()
        self.assertEqual(report['occurrence_count'], 1)
        self.assertEqual(report['recognized_count'], 0)
        self.assertEqual(report['occurrences'][0]['source_ref']['anchor'], 'A2')
        self.assertEqual(report['gap_counts']['table_field_not_mapped'], 1)

    def test_no_semantic_mapping_is_a_gap_and_never_a_recognized_term(self):
        self.marker['inputs']['mapping'] = {}
        report = self.scan().report()
        self.assertEqual(report['occurrence_count'], 0)
        self.assertEqual(report['gap_counts']['table_field_not_mapped'], 2)

    def test_foreign_cell_binding_is_not_an_occurrence(self):
        self.obj['cell_refs']['cell']['file_id'] = 'foreign'
        report = self.scan().report()
        self.assertEqual(report['occurrence_count'], 0)
        self.assertEqual(report['gap_counts']['table_cell_binding_invalid'], 1)

    def test_run_owner_is_checked_before_material_reads(self):
        self.user = SimpleNamespace(user_id='other', is_admin=False)
        with self.assertRaises(HTTPException) as error:
            self.scan()
        self.assertEqual(error.exception.status_code, 404)

    def test_record_rejects_changed_mapping_or_frozen_cell_before_writes(self):
        original = self.scan()
        for change in ['mapping', 'cell']:
            with self.subTest(change=change):
                inv = deepcopy(original)
                # No occurrences are needed to test the pre-write binding gate.
                inv.occurrences.clear()
                run, rows = deepcopy(self.run), deepcopy(self.rows)
                if change == 'mapping':
                    run['inputs_json']['_table_review']['inputs']['mapping'] = {}
                else:
                    rows[0]['frozen_input_json']['cell_refs']['cell']['raw_text'] = 'changed'
                conn = MagicMock()
                with patch.object(inventory, 'actor', return_value=self.user), \
                     patch.object(inventory, 'fetch_one', return_value=run), \
                     patch.object(inventory, '_table_file', return_value=self.file), \
                     patch.object(inventory, 'file_hash', return_value='hash'), \
                     patch.object(inventory, '_frozen_table_rows', return_value=rows):
                    with self.assertRaisesRegex(ValueError, 'inventory_table_drift'):
                        inventory.record(conn, inv, 'owner')
                conn.execute.assert_not_called()


class ExternalBoundaryRetirementTests(unittest.TestCase):
    def test_historical_pdf_contract_has_metadata_but_no_retired_executor(self):
        from app.services.external_interface_profile_service import match_external_interface_profile
        from app.external.adapters import get_adapter
        profile = match_external_interface_profile(dict(capability_type='chart_qc',
            runtime_adapter='clinical_case', execution_profile='medical_strict'))
        self.assertEqual(profile.adapter_kind, 'case_review_pdf')
        self.assertIsNone(get_adapter(profile.adapter_kind))
        for adapter in ['clinical_table_batch', 'clinical_prescription_json']:
            self.assertIsNone(match_external_interface_profile(dict(
                runtime_adapter=adapter, execution_profile='medical_strict')))

    def test_pdf_boundary_options_keep_tenant_skill_pin_and_readable_scope(self):
        from app.services import external_skill_exposure_admin_service as service
        conn = MagicMock()
        user = dict(is_active=True)
        with patch.object(service, 'validate_facade_user', return_value=user), \
             patch('app.services.library_access_service.resolve_readable_doc_ids', return_value=['readable']), \
             patch.object(service, '_load_bound_reference_doc_ids', return_value={'readable'}):
            for options, code in [({'selected_skill_ids': ['foreign']}, 'CASE_REVIEW_SKILL_PIN_INVALID'),
                                  ({'kb_doc_ids': ['foreign']}, 'CASE_REVIEW_KB_DOC_NOT_READABLE')]:
                with self.assertRaises(service.ExternalExposureAdminError) as error:
                    service._validated_runtime_options_for_adapter(conn, adapter_kind='case_review_pdf',
                        tenant_id='tenant', skill_id='skill', runtime_options=options)
                self.assertEqual(error.exception.code, code)
