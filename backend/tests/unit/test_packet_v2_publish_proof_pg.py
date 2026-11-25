"""Publish proofs use real isolated PG/seals and synthetic transports/audits only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from os import utime
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import dumps_json, loads_json
from app.services import per_check_packet_service as packets, patient_record_publish_service as gate
from app.services.common_result_exit_service import seal_submission
from app.services import workflow_v2_iteration_store as store
from app.services.patient_record_models import SKILL_RUN_TASK
MODEL = 'qwen3.8-27b'
from tests.unit import test_packet_v2_pg as fixtures


class PacketV2PublishProofPG(unittest.TestCase):
    setUpClass = classmethod(fixtures.PacketV2PG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.PacketV2PG.tearDownClass.__func__)
    connection = fixtures.PacketV2PG.connection
    client = fixtures.PacketV2PG.client
    upload = fixtures.PacketV2PG.upload
    encounter = fixtures.PacketV2PG.encounter
    readable = fixtures.PacketV2PG.readable
    install_original = fixtures.PacketV2PG.install_original
    preview = fixtures.PacketV2PG.preview
    create_version = fixtures.PacketV2PG.create_version
    seed = fixtures.PacketV2PG.seed
    read = fixtures.PacketV2PG.read
    freeze = fixtures.PacketV2PG.freeze
    confirm = fixtures.PacketV2PG.confirm
    set_rows = fixtures.PacketV2PG.set_rows
    model = fixtures.PacketV2PG.model
    exercise = fixtures.PacketV2PG.exercise

    def setUp(self):
        fixtures.PacketV2PG.setUp(self)

    def run_fixture(self, *, audits=True):
        self.parent, self.report, self.ledger = self.exercise()
        self.rid = self.parent['run_id']
        self.assertEqual(len(self.ledger), 2)  # One page's audit must never prove another page.
        if audits:
            with self.connection() as conn:
                for page in self.ledger:
                    self.add_audit(conn, page)

    def add_audit(self, conn, page, *, run_id=None):
        route = loads_json(self.parent['options_json'], {})['_packet_execution']['route_identity']
        run_id = run_id or self.rid
        aid = uuid4().hex
        conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,run_id,
            task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
            config_version,status_code,request_hash,generation_params_json)
            VALUES(%s,%s,'general_run',%s,%s,%s,'chat',%s,'synthetic',%s,%s,'synthetic',%s,%s,200,'synthetic',%s::jsonb)''',
            (aid, aid, run_id, run_id, SKILL_RUN_TASK, route['provider_id'], route['api_base_fingerprint'],
             route['model_id'], route['model_name'], route['config_version'], dumps_json(dict(audit_metadata=dict(
                 stage='check_packet_v2', batch_id=page['item_key'], segment_index=page['item_index'])))))

    def proof(self, conn):
        return gate.trial_proof(conn, self.sid, self.version_id, self.rid, lock=False)

    def rejected(self, conn, reason='encounter_trial_real_model_required'):
        with self.assertRaisesRegex(ValueError, '^' + reason + '$'):
            self.proof(conn)

    def save_report(self, conn, report):
        """Re-sign synthetic parent fixtures so the targeted gate is reached."""
        parent = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (self.rid,)).fetchone()
        trace = loads_json(parent['agent_trace_json'], {})
        trace['check_items_snapshot'] = deepcopy(report['coverage_snapshot'])
        trace['evidence_floor'] = deepcopy(report['evidence_floor'])
        result = dict(output=parent['output'], output_object=report, trace=trace)
        seal_submission(result, run_id=self.rid, version=self.version,
            original_input=loads_json(parent['inputs_json'], {}))
        conn.execute('UPDATE general_runs SET output_object_json=%s,trace_json=%s,agent_trace_json=%s WHERE run_id=%s',
            (dumps_json(report), dumps_json(result['trace']), dumps_json(result['trace']), self.rid))

    def test_archived_complete_trial_uses_frozen_route_and_admin_can_approve(self):
        self.run_fixture()
        route = loads_json(self.parent['options_json'], {})['_packet_execution']['route_identity']
        self.assertNotEqual(route['model_name'], MODEL)
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET archived_at=now() WHERE run_id=%s', (self.rid,))
            self.assertTrue(packets.real_trial_audits(conn, self.parent))
            _, proof = self.proof(conn)
            self.assertEqual(proof['record_version_id'], self.vid)
            self.assertEqual(proof['content_hash'], gate.version_fingerprint(self.version))
            ready = gate.encounter_trial_readiness(conn, skill_id=self.sid, version_id=self.version_id,
                version=self.version, role='admin', run_id=self.rid)
            self.assertTrue(ready['trial_valid'])
            self.assertTrue(ready['can_approve'])
            self.assertFalse(ready['approved'])
            gate.approve_encounter_trial(conn, skill_id=self.sid, version_id=self.version_id,
                run_id=self.rid, user_id=self.owner)
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.version_id,)).fetchone()
            self.assertIsNone(gate.encounter_publish_readiness(conn, self.sid, self.version_id, version, lock=False))

    def test_pending_queue_filters_lightweight_candidates_on_postgresql(self):
        self.run_fixture()
        with self.connection() as conn:
            def candidate():
                return next((item for item in gate.pending_encounter_trials(conn)
                             if item['version_id'] == self.version_id), None)

            conn.execute("""INSERT INTO encounter_identifiers(
                identifier_id,encounter_id,identifier_type,raw_value,normalized_value,source,source_version_id,confirmed_by,confirmed_at)
                VALUES(%s,%s,'medical_record_no','123456-2','123456-2','manual',%s,%s,'2999-01-01')""",
                (uuid4().hex, self.eid, self.vid, self.owner))
            trial_date = conn.execute('SELECT created_at FROM general_runs WHERE run_id=%s', (self.rid,)).fetchone()['created_at']
            with patch.object(gate, 'trial_proof', side_effect=AssertionError('queue must not verify the report')):
                item = candidate()
                self.assertEqual(item['run_id'], self.rid)
                self.assertEqual(item['readiness_state'], 'needs_check')
                self.assertEqual(item['trial_created_at'], trial_date)
                self.assertEqual(item['object_display_name'], '病案号 1234***')
                exclusions = [
                    ("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (self.version_id,)),
                    ("UPDATE skills SET status='archived' WHERE skill_id=%s", (self.sid,)),
                    ("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.rid,)),
                    ("UPDATE general_runs SET archived_at=now() WHERE run_id=%s", (self.rid,)),
                    ("UPDATE llm_call_audit SET request_hash='' WHERE run_id=%s", (self.rid,)),
                    ("UPDATE llm_call_audit SET source_id='other' WHERE run_id=%s", (self.rid,)),
                    ("UPDATE skill_versions SET input_schema_json='{}' WHERE skill_version_id=%s", (self.version_id,)),
                ]
                for sql, params in exclusions:
                    with self.subTest(sql=sql), conn.transaction(force_rollback=True):
                        conn.execute(sql, params)
                        self.assertIsNone(candidate())
                with conn.transaction(force_rollback=True):
                    conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,
                        input_text,status,run_purpose,created_at)
                        VALUES(%s,%s,%s,'','failed','studio_eval','2999-01-01')""",
                        (uuid4().hex, self.sid, self.version_id))
                    self.assertIsNone(candidate())

            with conn.transaction(force_rollback=True):
                gate.approve_encounter_trial(conn, skill_id=self.sid, version_id=self.version_id,
                    run_id=self.rid, user_id=self.owner)
                with patch.object(gate, 'trial_proof', side_effect=AssertionError('queue must not verify approval')):
                    self.assertIsNone(candidate())

    def test_pending_queue_lists_new_success_after_approval_of_an_older_trial(self):
        self.run_fixture()
        newer_run = uuid4().hex
        with self.connection() as conn:
            gate.approve_encounter_trial(conn, skill_id=self.sid, version_id=self.version_id,
                run_id=self.rid, user_id=self.owner)
            with patch.object(gate, 'trial_proof', side_effect=AssertionError('queue must stay light')):
                self.assertNotIn(self.rid, [item['run_id'] for item in gate.pending_encounter_trials(conn)])
                conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                    input_text,status,run_purpose,created_at)
                    VALUES(%s,%s,%s,%s,'','success','studio_eval','2999-01-01')""",
                    (newer_run, self.sid, self.version_id, self.owner))
                self.add_audit(conn, self.ledger[0], run_id=newer_run)
                hits = [item['run_id'] for item in gate.pending_encounter_trials(conn)
                        if item['version_id'] == self.version_id]
                self.assertEqual(hits, [newer_run])

    def test_opening_and_approving_a_candidate_still_require_the_complete_proof(self):
        self.run_fixture()
        with self.connection() as conn:
            conn.execute("""DELETE FROM llm_call_audit WHERE run_id=%s
                AND generation_params_json->'audit_metadata'->>'batch_id'=%s""",
                (self.rid, self.ledger[1]['item_key']))
            self.assertIn(self.rid, [item['run_id'] for item in gate.pending_encounter_trials(conn)])
            with patch.object(gate, 'trial_proof', wraps=gate.trial_proof) as proof:
                ready = gate.encounter_trial_readiness(conn, skill_id=self.sid, version_id=self.version_id,
                    version=self.version, role='admin', run_id=self.rid)
                proof.assert_any_call(conn, self.sid, self.version_id, self.rid, lock=False)
                self.assertFalse(ready['trial_valid'])
                self.assertFalse(ready['can_approve'])
                self.assertIn('请重新试跑', ready['message_zh'])
                with self.assertRaisesRegex(ValueError, '^encounter_trial_real_model_required$'):
                    gate.approve_encounter_trial(conn, skill_id=self.sid, version_id=self.version_id,
                        run_id=self.rid, user_id=self.owner)
                proof.assert_called_with(conn, self.sid, self.version_id, self.rid)
            row = conn.execute("SELECT dryrun_approved_at FROM skill_versions WHERE skill_version_id=%s",
                               (self.version_id,)).fetchone()
            self.assertIsNone(row['dryrun_approved_at'])

    def test_pending_queue_uses_trial_parent_with_a_real_child_call(self):
        self.run_fixture()
        child_id = uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                input_text,status,run_purpose,created_at,parent_run_id)
                SELECT %s,skill_id,skill_version_id,user_id,'','success',run_purpose,'2999-01-01',run_id
                FROM general_runs WHERE run_id=%s""", (child_id, self.rid))
            conn.execute('UPDATE llm_call_audit SET run_id=%s, source_id=%s WHERE run_id=%s',
                         (child_id, child_id, self.rid))

            def trial_ids():
                with patch.object(gate, 'trial_proof', side_effect=AssertionError('queue must not verify receipts')):
                    return [item['run_id'] for item in gate.pending_encounter_trials(conn)
                            if item['version_id'] == self.version_id]

            self.assertEqual(trial_ids(), [self.rid])
            conn.execute("UPDATE general_runs SET user_id='system' WHERE run_id=%s", (child_id,))
            self.assertEqual(trial_ids(), [])
            with conn.transaction(force_rollback=True):
                conn.execute('ALTER TABLE general_runs ALTER COLUMN user_id DROP NOT NULL')
                conn.execute('UPDATE general_runs SET user_id=NULL WHERE run_id IN (%s,%s)', (self.rid, child_id))
                self.assertEqual(trial_ids(), [self.rid])

    def test_publish_proof_matches_fully_hydrated_ledger_and_rejects_reference_drift(self):
        from app.services import packet_storage

        self.run_fixture()
        with self.connection() as conn:
            baseline_items = [(row, loads_json(row['frozen_input_json'], {}), loads_json(row['result_json'], {}))
                              for row in store.packet_items(conn, self.rid)]
            with patch.object(store, 'packet_proof_items', return_value=iter(baseline_items)):
                baseline_proof = self.proof(conn)
            self.assertEqual(self.proof(conn), baseline_proof)
            optimized = list(store.packet_proof_items(conn, self.rid))
            self.assertEqual([(r['item_key'], frozen, result) for r, frozen, result in optimized],
                             [(r['item_key'], frozen, result) for r, frozen, result in baseline_items])

            # Even a non-adopted attempt reference remains part of the integrity check.
            row = optimized[0][0]
            history = loads_json(row['attempts_json'], [])
            history.append({packet_storage.REF: dict(root='resource', path=['frozen'], hash='synthetic-drift')})
            conn.execute("""UPDATE workflow_v2_iteration_items SET attempts_json=%s
                WHERE parent_run_id=%s AND item_index=%s AND iteration_node_id='check_packets'""",
                (dumps_json(history), self.rid, row['item_index']))
            self.rejected(conn)

    def test_trial_proof_reuses_one_snapshot_and_report_validation(self):
        from app.services import packet_layered_evidence, patient_record_bound_snapshot, patient_record_runtime_source

        self.run_fixture()
        with self.connection() as conn:
            with patch.object(packet_layered_evidence, 'validate_saved',
                              wraps=packet_layered_evidence.validate_saved) as report_check, \
                 patch.object(patient_record_runtime_source, '_load_material',
                              wraps=patient_record_runtime_source._load_material) as source_check:
                baseline = self.proof(conn)
            self.assertEqual(report_check.call_count, 1)
            self.assertEqual(source_check.call_count, 1)
            self.assertIsNone(patient_record_bound_snapshot.active())
            with patch.object(patient_record_bound_snapshot, 'launch_reading_session', side_effect=ValueError('synthetic')):
                self.assertEqual(self.proof(conn), baseline)

            trace = loads_json(self.parent['trace_json'], {})
            column = 'trace_json' if trace else 'agent_trace_json'
            if not trace:
                trace = loads_json(self.parent[column], {})
            stored = trace.get('agent_trace', trace)
            stored['check_items_snapshot']['run_id'] = 'wrong-synthetic-run'
            conn.execute(f"UPDATE general_runs SET {column}=%s WHERE run_id=%s", (dumps_json(trace), self.rid))
            self.rejected(conn, 'packet_saved_snapshot_mismatch')

    def test_trial_proof_rechecks_the_complete_unit_set_before_reuse(self):
        from app.services import patient_record_bound_snapshot as bound, patient_record_runtime_source as runtime

        self.run_fixture()
        with self.connection() as conn, runtime.full_validation():
            baseline = self.proof(conn)
        with self.connection() as conn, \
             patch.object(runtime, '_load_material', wraps=runtime._load_material) as load, \
             patch.object(bound, 'fetch_all', wraps=bound.fetch_all) as read_units:
            self.assertEqual(self.proof(conn), baseline)
        self.assertEqual(load.call_count, 1)
        checks = [call.args[1] for call in read_units.call_args_list
                  if 'unit_id' in call.args[1] and 'xmin' in call.args[1] and 'document_content_units' in call.args[1]]
        self.assertTrue(checks)
        self.assertTrue(all('ANY' not in sql for sql in checks))

    def test_trial_proof_falls_back_when_unit_content_changes_between_reads(self):
        from fastapi import HTTPException
        from app.services import patient_record_runtime_source as runtime

        self.run_fixture()
        original = store.packet_proof_items

        def proof_items(conn, run_id):
            conn.execute("""UPDATE document_content_units SET content_json=%s
                WHERE (parse_run_id,unit_id) = (
                    SELECT u.parse_run_id,u.unit_id FROM document_content_units u
                    JOIN encounter_versions v ON v.parse_run_id=u.parse_run_id
                    WHERE v.version_id=%s ORDER BY u.order_index,u.unit_id LIMIT 1)""",
                (dumps_json({'synthetic_changed': True}), self.vid))
            yield from original(conn, run_id)

        def proof_error(conn):
            with patch.object(store, 'packet_proof_items', side_effect=proof_items), \
                 self.assertRaises(HTTPException) as raised:
                self.proof(conn)
            return raised.exception.status_code, raised.exception.detail

        with self.connection() as conn:
            with conn.transaction(force_rollback=True), runtime.full_validation():
                original_error = proof_error(conn)
            self.assertEqual(original_error, (409, 'PATIENT_RECORD_NOT_READABLE'))
            with conn.transaction(force_rollback=True):
                self.assertEqual(proof_error(conn), original_error)

    def test_trial_proof_accepts_timestamp_only_change_after_full_fallback(self):
        from app.services import patient_record_runtime_source as runtime

        self.run_fixture()
        original = store.packet_proof_items
        with self.connection() as conn:
            file = conn.execute("""SELECT f.stored_path FROM files f
                JOIN encounter_versions v ON v.file_id=f.file_id WHERE v.version_id=%s""",
                (self.vid,)).fetchone()
            path = Path(file['stored_path'])
            stamp = path.stat()

            def proof_items(conn, run_id):
                utime(path, ns=(stamp.st_atime_ns, path.stat().st_mtime_ns + 1_000_000_000))
                yield from original(conn, run_id)

            try:
                with patch.object(store, 'packet_proof_items', side_effect=proof_items):
                    with runtime.full_validation():
                        baseline = self.proof(conn)
                    with patch.object(runtime, '_load_material', wraps=runtime._load_material) as load:
                        self.assertEqual(self.proof(conn), baseline)
                    self.assertGreaterEqual(load.call_count, 2)
            finally:
                utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    def test_page_shared_hash_is_computed_once_but_checked_on_the_second_page(self):
        from app.services import packet_storage

        self.run_fixture()
        with self.connection() as conn:
            with patch.object(packet_storage, '_shared_hash', wraps=packet_storage._shared_hash) as compute:
                rows = list(store.packet_proof_items(conn, self.rid))
            compute.assert_called_once()
            item = rows[1][0]
            frozen = loads_json(item['frozen_input_json'], {})
            frozen['_packet_shared']['hash'] = 'synthetic-drift'
            conn.execute("""UPDATE workflow_v2_iteration_items SET frozen_input_json=%s
                WHERE parent_run_id=%s AND item_index=%s AND iteration_node_id='check_packets'""",
                (dumps_json(frozen), self.rid, item['item_index']))
            with self.assertRaisesRegex(ValueError, '^packet_shared_input_drift$'):
                list(store.packet_proof_items(conn, self.rid))
            self.rejected(conn)

    def test_every_page_requires_its_own_successful_real_audit(self):
        self.run_fixture(audits=False)
        with self.connection() as conn:
            self.rejected(conn)
            self.add_audit(conn, self.ledger[0])
            self.rejected(conn)
            self.add_audit(conn, self.ledger[1])
            self.proof(conn)

    def test_mixed_host_scope_proofs_keep_the_real_model_page_requirement(self):
        self.set_rows(1)
        self.parent, self.report, self.ledger = self.exercise()
        self.rid = self.parent['run_id']
        self.assertEqual(self.report['completion']['host_pairs'], 2)
        self.assertEqual(self.report['completion']['model_pairs'], 1)
        with self.connection() as conn:
            self.rejected(conn)
            self.add_audit(conn, self.ledger[0])
            self.proof(conn)

    def test_failed_wrong_route_empty_hash_or_wrong_source_audits_fail_closed(self):
        self.run_fixture()
        cases = [('status_code', 500), ('status_code', 199), ('status_code', 300),
            ('error_kind', 'synthetic_error'), ('request_hash', None), ('request_hash', ''), ('request_hash', '   '),
            ('model_name', MODEL), ('model_id', 'other'), ('provider_id', 'other'),
            ('api_base_fingerprint', 'other'), ('config_version', 999), ('task_name', 'other'),
            ('source_kind', 'sandbox'), ('source_id', 'other'), ('run_id', 'other')]
        with self.connection() as conn:
            for column, value in cases:
                with self.subTest(column=column, value=value), conn.transaction(force_rollback=True):
                    conn.execute(f'UPDATE llm_call_audit SET {column}=%s WHERE run_id=%s', (value, self.rid))
                    self.rejected(conn)

    def test_wrong_stage_page_or_segment_cannot_borrow_another_audit(self):
        self.run_fixture()
        with self.connection() as conn:
            for key, value in [('stage', 'check_packet'), ('stage', 'narrative_prepare/v1'),
                    ('batch_id', self.ledger[1]['item_key']), ('segment_index', 99)]:
                with self.subTest(key=key, value=value), conn.transaction(force_rollback=True):
                    metadata = dict(stage='check_packet_v2', batch_id=self.ledger[0]['item_key'], segment_index=0)
                    metadata[key] = value
                    conn.execute('''UPDATE llm_call_audit SET generation_params_json=%s::jsonb
                        WHERE run_id=%s AND generation_params_json->'audit_metadata'->>'batch_id'=%s''',
                        (dumps_json(dict(audit_metadata=metadata)), self.rid, self.ledger[0]['item_key']))
                    self.rejected(conn)

    def test_missing_tampered_or_replayed_page_seal_fails_closed(self):
        self.run_fixture()
        page = self.ledger[0]
        with self.connection() as conn:
            for case in ('missing', 'body', 'delivery', 'attempt', 'input', 'failed', 'profile', 'malformed_result'):
                with self.subTest(case=case), conn.transaction(force_rollback=True):
                    saved = loads_json(page['result_json'], {})
                    resource = loads_json(page['frozen_input_json'], {})
                    if case == 'missing':
                        saved.pop('submission')
                    elif case == 'body':
                        saved['submission']['output_object']['items'][0]['raw_answer']['reason'] = 'changed'
                    elif case == 'delivery':
                        saved['delivery'] = {}
                    elif case == 'input':
                        resource['target_pairs'].pop()
                    elif case == 'attempt':
                        conn.execute('UPDATE workflow_v2_iteration_items SET attempt=attempt+1 WHERE parent_run_id=%s AND item_index=0', (self.rid,))
                    elif case == 'failed':
                        conn.execute("UPDATE workflow_v2_iteration_items SET status='failed' WHERE parent_run_id=%s AND item_index=0", (self.rid,))
                    elif case == 'profile':
                        conn.execute("UPDATE workflow_v2_iteration_items SET profile='per_check_packet/v1' WHERE parent_run_id=%s AND item_index=0", (self.rid,))
                    elif case == 'malformed_result':
                        saved = []
                    conn.execute('UPDATE workflow_v2_iteration_items SET result_json=%s,frozen_input_json=%s WHERE parent_run_id=%s AND item_index=0',
                        (dumps_json(saved), dumps_json(resource), self.rid))
                    self.rejected(conn)

    def test_report_answer_must_match_its_sealed_page(self):
        self.run_fixture()
        report = deepcopy(self.report)
        report['items'][0]['raw_answer']['reason'] = 'changed'
        with self.connection() as conn:
            self.save_report(conn, report)
            self.rejected(conn)

    def test_incomplete_report_cannot_be_a_publish_proof(self):
        self.mode = 'missing'
        self.run_fixture()
        self.assertNotEqual(self.report['completion']['status'], 'complete')
        with self.connection() as conn:
            self.rejected(conn)

    def test_malformed_or_wrong_execution_mode_report_fails_closed(self):
        self.run_fixture()
        with self.connection() as conn:
            for report in ({}, None, dict(self.report, execution_mode='per_check_packet/v1')):
                with self.subTest(mode=(report or {}).get('execution_mode')), conn.transaction(force_rollback=True):
                    conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', (dumps_json(report), self.rid))
                    self.rejected(conn)

    def test_changed_version_or_wrong_version_run_is_rejected(self):
        self.run_fixture()
        with self.connection() as conn:
            with conn.transaction(force_rollback=True):
                conn.execute("UPDATE skill_versions SET logic_notes=logic_notes || 'changed' WHERE skill_version_id=%s", (self.version_id,))
                self.rejected(conn, 'encounter_trial_version_changed')
            with conn.transaction(force_rollback=True):
                conn.execute('UPDATE general_runs SET skill_version_id=%s WHERE run_id=%s', (self.svid, self.rid))
                self.rejected(conn, 'encounter_trial_exact_version_required')

    def test_other_owners_record_binding_and_report_identity_are_rejected(self):
        self.run_fixture()
        with self.connection() as conn:
            with conn.transaction(force_rollback=True):
                conn.execute('UPDATE general_runs SET user_id=%s WHERE run_id=%s', (self.other, self.rid))
                self.rejected(conn, 'encounter_trial_active_record_required')
            report = deepcopy(self.report)
            report['encounter_ref']['version_id'] = 'another-record'
            self.save_report(conn, report)
            self.rejected(conn, 'encounter_trial_report_gate_required')

    def test_source_only_identity_checks_every_frozen_source_field(self):
        self.run_fixture()
        from app.services import patient_record_run_context as context_service
        with self.connection() as conn:
            context, version, run = context_service.start_run_context(conn, self.rid, lock=False)
            for field in ('version_id', 'parse_run_id', 'file_sha256', 'manifest_ref', 'structure_id', 'source_kind', 'object_collection'):
                changed = dict(context, **{field: 'other'})
                with self.subTest(field=field), patch.object(context_service, 'start_run_context', return_value=(changed, version, run)):
                    self.rejected(conn, 'encounter_trial_report_gate_required')


if __name__ == '__main__':
    unittest.main()
