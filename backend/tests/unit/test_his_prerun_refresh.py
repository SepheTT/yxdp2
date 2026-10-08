"""Synthetic launch timing and transaction boundaries; no private fixtures."""
from tests.support import test_env  # noqa
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import unittest
from fastapi import HTTPException
from app.services import patient_record_prerun_refresh as refresh


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.version = dict(version_id='old', uploaded_by='owner', source_kind='mda_medcase',
            source_metadata_json={'source': dict(inst_id='synthetic', source_record_key='synthetic',
                source_read_completed_at=(self.now - timedelta(minutes=11)).isoformat())})
        self.user = SimpleNamespace(user_id='owner', role='member')
        self.conn = self.enterContext(patch.object(refresh, 'get_conn', return_value=MagicMock()))
        self.latest = self.enterContext(patch.object(refresh, 'fetch_one', return_value=None))
        self.read = self.enterContext(patch.object(refresh.snapshots, 'import_snapshot',
                                                 return_value={'version_id': 'old'}))

    def test_threshold_strictly_over_ten_minutes_and_invalid_timestamp(self):
        self.assertFalse(refresh.expired(self.now - timedelta(minutes=10), self.now))
        self.assertTrue(refresh.expired(self.now - timedelta(minutes=10, microseconds=1), self.now))
        self.assertTrue(refresh.expired('invalid', self.now))

    def test_recent_read_operation_avoids_refresh_even_with_old_frozen_timestamp(self):
        self.latest.return_value = dict(version_id='old', read_at=self.now.isoformat())
        self.assertEqual(refresh.refresh(self.version, self.user)['status'], 'fresh')
        self.read.assert_not_called()

    def test_old_unchanged_reuses_existing_import_path(self):
        result = refresh.before_launch(self.version, self.user)
        self.assertEqual(result['status'], 'refreshed')
        self.assertEqual(result['version_id'], 'old')
        self.assertEqual(self.read.call_args.args[1:3], ('owner', 'synthetic'))

    def test_changed_version_stops_launch(self):
        self.read.return_value = {'version_id': 'new'}
        with self.assertRaises(HTTPException) as caught:
            refresh.before_launch(self.version, self.user)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail['new_version_id'], 'new')

    def test_repeat_after_change_still_stops_without_another_read(self):
        self.latest.return_value = dict(version_id='new', read_at=self.now.isoformat())
        with self.assertRaises(HTTPException): refresh.before_launch(self.version, self.user)
        self.read.assert_not_called()

    def test_read_failure_falls_back_without_exception_text(self):
        self.read.side_effect = RuntimeError('private source error')
        result = refresh.before_launch(self.version, self.user)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['read_at'], self.version['source_metadata_json']['source']['source_read_completed_at'])
        self.assertNotIn('private', str(result))

    def test_pdf_does_not_open_connection(self):
        self.assertEqual(refresh.before_launch({'version_id': 'pdf', 'source_kind': 'pdf'}, self.user)['status'], 'not_needed')
        self.conn.assert_not_called()

    def test_admin_and_viewer_never_import_for_another_owner(self):
        for user in (SimpleNamespace(user_id='admin', role='admin'), SimpleNamespace(user_id='owner', role='viewer')):
            self.assertEqual(refresh.before_launch(self.version, user)['status'], 'failed')
        self.conn.assert_not_called()
        self.read.assert_not_called()

    def test_resource_launch_gate_and_frozen_children_skip_refresh(self):
        from app.services import patient_record_skill_input as inputs
        with patch.object(inputs.contexts, 'load_user', return_value=self.user), patch.object(
                inputs.contexts, 'authorized_version', return_value=(self.version, {})), patch.object(
                refresh, 'before_launch') as gate:
            inputs.refresh_resource(None, dict(encounter_id='e', version_id='old'), 'owner')
            gate.assert_called_once_with(self.version, self.user)
            gate.reset_mock()
            inputs.refresh_resource(None, dict(encounter_id='e', version_id='old'), 'owner', refresh_source=False)
            gate.assert_not_called()

    def test_skill_and_workflow_launches_enforce_refresh_before_model_or_persistence(self):
        from app.services import patient_record_skill_input as inputs
        resource = dict(encounter_id='e', version_id='old')
        changed = HTTPException(409, 'HIS_SOURCE_UPDATED')
        with patch.object(inputs.contexts, 'load_user', return_value=self.user), patch.object(
                inputs.contexts, 'authorized_version', return_value=(self.version, {})), patch.object(
                refresh, 'before_launch', side_effect=changed) as gate, patch(
                'app.services.launch_contract_service.validate_encounter_launch_contract'), patch(
                'app.services.patient_record_models.resolve_skill_run_model', side_effect=AssertionError('model route forbidden')):
            skill = dict(runtime_mode='deep_agent', input_schema={'fields':[
                dict(key='record', type='encounter', required=True)]})
            with self.assertRaises(HTTPException):
                inputs.parse_input(None, skill, {'record': resource}, user_id='owner')
            gate.assert_called_once()
            gate.reset_mock()
            workflow = dict(runtime_mode='workflow', compiled_dsl={'format':'general_workflow_v2'})
            with patch('app.services.general_workflow_v2_service.workflow_v2_start_fields', return_value=[
                    dict(key='records', type='list<encounter>', required=True)]), patch(
                    'app.services.patient_record_versions.resolve', side_effect=lambda c,e:e), patch.object(
                    inputs, 'fetch_one', return_value={'source_kind': 'mda_medcase'}) as source_kind:
                with self.assertRaises(HTTPException):
                    inputs.parse_input(None, workflow, {'records':[resource]}, user_id='owner')
                gate.assert_called_once()
                gate.reset_mock()
                inputs.parse_input(None, workflow, {'records':[resource]}, user_id='owner', refresh_source=False)
                gate.assert_not_called()
                for kind in ({'source_kind':'pdf'}, None):
                    source_kind.return_value = kind
                    with patch.object(inputs.contexts, 'authorized_version', side_effect=AssertionError('PDF admission changed')):
                        self.assertEqual(inputs.parse_input(None, workflow, {'records':[resource]}, user_id='owner'),
                                         ({'records':[resource]}, None))
                    gate.assert_not_called()
