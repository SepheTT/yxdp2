"""Regression for the packet-v2 launch and first record input sharing a read session."""
from tests.support import test_env  # noqa: F401

from contextvars import copy_context
import json
from unittest.mock import patch

from fastapi import HTTPException

from app.services import general_task_service as tasks
from app.services import patient_record_bound_snapshot as bound
from app.services import patient_record_run_context as contexts
from app.services import patient_record_snapshots as snapshots
from app.services.per_check_packet_contract import digest
from tests.support.his_snapshot import SnapshotPGBase
from tests.support.packet_v2 import frozen, version
from tests.unit.test_his_snapshot_runtime_pg import RuntimePG as Fixture


class _StopAfterEnumeration(BaseException):
    pass


class BoundSnapshotLaunchTests(SnapshotPGBase):
    read, freeze, confirm = Fixture.read, Fixture.freeze, Fixture.confirm
    record, bound = Fixture.record, Fixture.bound

    def test_launch_and_source_enumeration_share_one_full_validation(self):
        _, record_version, encounter_id = self.record('合成原文😀。')
        run_id = self.source_only_run()
        skill = dict(version(), runtime_adapter='deep_agent')
        packet = frozen(skill)
        packet['run_id'] = run_id
        packet['snapshot_hash'] = digest({key: value for key, value in packet.items() if key != 'snapshot_hash'})
        options = {'_packet_execution': packet}
        material = dict(plan=skill['skill_config']['material_plan'], template=None,
            record_reading_contract=skill['skill_config']['record_reading_contract'],
            input_schema=skill['input_schema'])
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (json.dumps(options), run_id))
            contexts.bind_run(conn, run_id, encounter_id, record_version['version_id'])
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                (json.dumps({'_material_plan_snapshot': material}), run_id))

        original_load = snapshots.load_snapshot
        original_enumerate = snapshots.bound_source_rows
        sessions, copied_contexts = [], []

        def load(conn, record_version):
            sessions.append(bound.active())
            return original_load(conn, record_version)

        def enumerate_rows(*args, **kwargs):
            original_enumerate(*args, **kwargs)
            copied_contexts.append(copy_context())
            raise _StopAfterEnumeration

        with self.connection() as conn, \
                patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'), \
                patch('app.services.general_run_lifecycle_service._update_heartbeat_sync'), \
                patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('model forbidden')), \
                patch.object(snapshots, 'load_snapshot', side_effect=load), \
                patch.object(snapshots, 'bound_source_rows', side_effect=enumerate_rows):
            with self.assertRaises(_StopAfterEnumeration):
                tasks._execute_deep_agent(run_id, skill, '', None, conn=conn,
                    runtime_options=options, run_user_id=self.owner)

        self.assertEqual(len(sessions), 1)
        self.assertIsNotNone(sessions[0])
        self.assertTrue(sessions[0].closed)
        self.assertIsNone(bound.active())
        with self.assertRaisesRegex(ValueError, 'SESSION_CLOSED'):
            copied_contexts[0].run(bound.active)

    def test_seeded_binding_still_requires_live_actor_and_row_revision(self):
        _, record_version, encounter_id = self.record('合成原文😀。')
        run_id, _ = self.bound(record_version, encounter_id, source_only=True)
        with self.connection() as conn, patch.object(snapshots, 'load_snapshot') as load:
            with bound.launch_reading_session(conn, run_id):
                conn.execute('UPDATE users SET is_active=false WHERE user_id=%s', (self.owner,))
                with self.assertRaises(HTTPException) as error:
                    contexts.start_run_context(conn, run_id)
                self.assertEqual(error.exception.detail, 'PATIENT_RECORD_ACTOR_INACTIVE')
                conn.rollback()
            with bound.launch_reading_session(conn, run_id):
                conn.execute('UPDATE encounter_run_bindings SET context_json=context_json WHERE run_id=%s', (run_id,))
                with self.assertRaisesRegex(ValueError, 'PATIENT_RECORD_SCOPE_CHANGED'):
                    contexts.start_run_context(conn, run_id)
                conn.rollback()
            load.assert_not_called()
