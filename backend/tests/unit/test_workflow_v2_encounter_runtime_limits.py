"""Encounter child dispatch persists inherited limits before execution, without PG."""
from tests.support import test_env  # noqa: F401
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from app.services import general_workflow_v2_executors as executors


class EncounterRuntimeLimits(unittest.TestCase):
    def test_limits_are_saved_and_committed_before_child_execution(self):
        self.exercise()

    def test_inherited_limits_keep_bound_record_text_sizing(self):
        self.exercise(record_chars=176165)

    def exercise(self, record_chars=None):
        for limit_owner in ('skill_runtime_limits', 'user_table_limits'):
            with self.subTest(limit_owner=limit_owner):
                conn = MagicMock()
                ctx = SimpleNamespace(
                    manifest={'skills': {'call': {'skill_id': 'child', 'skill_version_id': 'v'}}},
                    check_budget=lambda: None, user_id='u', is_admin=False,
                    parent_skill_id='parent', parent_run_id='parent-run', safe_mode=True,
                    deadline=time.monotonic()+90, table_item_deadline=time.monotonic()+30,
                    user_table_item=None, document_section_definition=None, run_purpose='production',
                    user_table_limits={}, skill_runtime_limits={},
                    conn_factory=lambda: conn, evidence_version={},
                )
                conn.__enter__.return_value = conn
                inherited = {'max_llm_calls': 7, 'max_tool_calls': 11}
                if record_chars is not None:
                    from app.services.runtime_limits import derive_budget
                    inherited.update(derive_budget(dict(S=60000,O=16384,capacity_source='fixture'),
                        route='record', checks=[]))
                setattr(ctx, limit_owner, {'call': inherited})
                version = {'skill_version_id': 'v', 'input_schema_json': json.dumps({'fields': [
                    {'key': 'record', 'type': 'encounter', 'required': True}]})}
                saved_snapshot = {'skill_version_id': 'v', 'preserved': {'exact': True}}
                if record_chars is not None:
                    saved_snapshot['_runtime_limits'] = dict(record_text_chars=record_chars,
                        record_text_parse_run_id='bound-parse', record_text_version_id='bound-version',
                        record_text_chars_source='document_content_units.full_text',
                        record_text_chars_unavailable_reason=None)
                def execute_child(_conn, run_id):
                    conn.commit.assert_called_once()
                    sql, params = conn.execute.call_args.args
                    self.assertIn('UPDATE general_runs SET skill_version_snapshot_json', sql)
                    self.assertEqual(params[1], 'child-run')
                    snapshot = json.loads(params[0])
                    self.assertEqual(snapshot['preserved'], {'exact': True})
                    self.assertEqual(snapshot['_runtime_limits']['max_llm_calls'], 7)
                    self.assertEqual(snapshot['_runtime_limits']['max_tool_calls'], 11)
                    if record_chars is not None:
                        budget = snapshot['_runtime_limits']
                        self.assertEqual(budget['C'], 704660)
                        self.assertEqual(budget['record_text_parse_run_id'], 'bound-parse')
                        for key in ('S','O','T','item_seconds','calls_per_check'):
                            self.assertEqual(budget[key], inherited[key])
                    from datetime import datetime, timezone
                    remaining = (datetime.fromisoformat(snapshot['_runtime_limits']['parent_deadline_at']) - datetime.now(timezone.utc)).total_seconds()
                    self.assertGreater(remaining, 0)
                    self.assertLessEqual(remaining, 30)
                    return {'run_id': run_id, 'status': 'success'}
                with patch('app.services.general_workflow_service._accessible_frozen_child', return_value=version), \
                     patch('app.services.encounter_skill_run_launch.create_child', return_value={'run_id': 'child-run'}), \
                     patch('app.services.encounter_skill_run_launch.execute_child', side_effect=execute_child) as run, \
                     patch.object(executors, 'fetch_one', return_value={'skill_version_snapshot_json': json.dumps(saved_snapshot)}), \
                     patch.object(executors, '_ChildCancelForwarder'), \
                     patch.object(executors, '_assert_child_writes_confirmed'):
                    result = executors.exec_skill(ctx, {'id': 'call', 'config': {'skill_id': 'child'}}, MagicMock())
                run.assert_called_once_with(conn, 'child-run')
                self.assertEqual(result.trace['child_run_id'], 'child-run')
