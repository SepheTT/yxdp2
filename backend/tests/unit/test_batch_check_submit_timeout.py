"""Batch-submit admission regression; private *_test schema, fake refresh/model I/O."""
import sys
from pathlib import Path

# The shared venv is editable against the canonical checkout. Direct invocations
# must select this worktree before importing the isolation fixture or app.
WORKTREE_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WORKTREE_ROOT / 'backend'))
sys.path.insert(0, str(WORKTREE_ROOT))
from tests.support import test_env  # noqa: F401

import json
import os
import time
import unittest
import uuid
from contextlib import ExitStack
from unittest.mock import patch

from app.schemas.skill_runs import BatchCheckCreateRequest
from app.services import batch_check_service as batch
from app.services import general_task_service as tasks
from app.services import patient_record_prerun_refresh as refresh
from app.services import patient_record_skill_input as inputs
from app.services import encounter_skill_run_launch as launch
from app.services import patient_record_runtime_source as runtime_source
from app.services import patient_record_snapshots as snapshots
from app.services import general_workflow_v2_service as v2
from app.services import skill_runtime_policy
from app.services.encounter_batch_workflow import fixed_batch_definition
from tests.unit import test_batch_check_s3s4_pg as fixture
from tests.support import his_snapshot
from tests.unit import test_his_snapshot_reading_pg as his_reading
import app
from concurrent.futures import ThreadPoolExecutor
import threading
from fastapi import HTTPException
from app.services import workflow_v2_iteration_store as store
from app.services import patient_record_run_context as contexts
from app.services import batch_report_service as reports
from app.services.general_run_lifecycle_service import GeneralRunCancelled


class TimedConnection:
    def __init__(self, conn, observe):
        self.conn, self.observe = conn, observe

    def __getattr__(self, key):
        return getattr(self.conn, key)

    def commit(self):
        return self.observe('commit', self.conn.commit)


class BatchSubmitAdmissionPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = fixture.BatchLedgerPG.connection
    def client(self, *args, **kwargs):
        client = fixture.BatchLedgerPG.client(self, *args, **kwargs)
        from app.api.v1.skill_runs import router
        client.app.include_router(router, prefix='/api/v1')
        return client
    upload = fixture.BatchLedgerPG.upload
    encounter = fixture.BatchLedgerPG.encounter
    readable = fixture.BatchLedgerPG.readable
    raw = fixture.BatchLedgerPG.raw
    seed = his_snapshot.SnapshotPGBase.seed
    read_his = his_reading.SnapshotReadingPGTests.read
    freeze_his = his_reading.SnapshotReadingPGTests.freeze
    confirm_his = his_reading.SnapshotReadingPGTests.confirm

    def setUp(self):
        fixture.BatchLedgerPG.setUp(self)
        self.resources = [self.raw()['record']] + [
            dict(zip(('encounter_id', 'version_id'), self.readable())) for _ in range(9)
        ]

    def measure_submission(self, resources, *, emulate_his):
        provenance = dict(app=str(Path(app.__file__).resolve()), batch=str(Path(batch.__file__).resolve()),
            tasks=str(Path(tasks.__file__).resolve()), isolation=str(Path(test_env.__file__).resolve()))
        for filename in provenance.values():
            self.assertTrue(Path(filename).is_relative_to(WORKTREE_ROOT),
                'the test must exercise this worktree, not the shared venv editable checkout')
        stages = {}
        depth = 0

        def observe(key, fn, *args, **kwargs):
            nonlocal depth
            depth += 1
            started = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed = time.perf_counter() - started
                item = stages.setdefault(key, {'calls': 0, 'inclusive_seconds': 0.0, 'depths': []})
                item['calls'] += 1
                item['inclusive_seconds'] += elapsed
                item['depths'].append(depth)
                depth -= 1

        def wrap(key, fn):
            return lambda *args, **kwargs: observe(key, fn, *args, **kwargs)

        real_fetch = inputs.fetch_one

        def kind_probe(conn, sql, params):
            if sql == 'SELECT source_kind FROM encounter_versions WHERE version_id=%s':
                return {'source_kind': 'mda_medcase'}
            return real_fetch(conn, sql, params)

        def fake_refresh(version, user):
            # Explicit injected duration: measures submit's dependency on refresh,
            # never represents actual local HIS import_snapshot latency.
            time.sleep(0.025)
            return {'status': 'fresh', 'version_id': version['version_id']}

        payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid,
            encounters=resources, focus='synthetic admission regression')
        with self.connection() as raw_conn, ExitStack() as stack:
            conn = TimedConnection(raw_conn, observe)
            stack.enter_context(patch.object(tasks, 'resolve_runtime_policy',
                new=skill_runtime_policy.resolve_runtime_policy))
            if emulate_his:
                stack.enter_context(patch.object(inputs, 'fetch_one', side_effect=kind_probe))
            stack.enter_context(patch.object(inputs, 'parse_input', side_effect=wrap('parse_input', inputs.parse_input)))
            stack.enter_context(patch.object(refresh, 'before_launch', side_effect=wrap('refresh', fake_refresh)))
            stack.enter_context(patch.object(refresh.snapshots, 'import_snapshot', side_effect=AssertionError('import forbidden')))
            stack.enter_context(patch.object(batch, 'freeze_batch_if_eligible', side_effect=wrap('freeze', batch.freeze_batch_if_eligible)))
            stack.enter_context(patch.object(launch, 'create_child', side_effect=wrap('create_child', launch.create_child)))
            stack.enter_context(patch.object(runtime_source, 'snapshot_material',
                side_effect=wrap('snapshot_material', runtime_source.snapshot_material)))
            stack.enter_context(patch.object(snapshots, 'load_snapshot',
                side_effect=wrap('load_snapshot', snapshots.load_snapshot)))
            stack.enter_context(patch.object(self.submit, 'submit', side_effect=wrap('submit', lambda *a, **k: None)))
            model = stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=AssertionError('model forbidden')))
            started = time.perf_counter()
            receipt = batch.create_batch(conn, payload, user_id=self.owner)
            elapsed = time.perf_counter() - started
            with self.connection() as observer:
                parent_status = observer.execute('SELECT status FROM general_runs WHERE run_id=%s',
                    (receipt['run_id'],)).fetchone()['status']
                child_count = observer.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s',
                    (receipt['run_id'],)).fetchone()['n']
                binding_count = observer.execute('''SELECT count(*) AS n FROM encounter_run_bindings b
                    JOIN general_runs r ON r.run_id=b.run_id WHERE r.parent_run_id=%s''',
                    (receipt['run_id'],)).fetchone()['n']
            model.assert_not_called()
        report = {
            'kind': 'synthetic_private_test_schema_submit_timing',
            'resource_count': 10,
            'module_provenance': provenance,
            'injected_refresh_delay_seconds_per_call': 0.025,
            'actual_his_latency_claim': False,
            'source_kind_probe': ('synthetic HIS branch; actual resources are isolated PDF fixtures'
                if emulate_his else 'actual mda_medcase synthetic snapshots and artifacts'),
            'overlap': 'inclusive stages overlap: freeze includes create_child; parse_input includes refresh; child parse_input is inside create_child',
            'schema_isolation': 'random private schema in guarded *_test database; existing fixture initializes and drops only this namespace',
            'elapsed_seconds': elapsed,
            'elapsed_without_injected_refresh_seconds': elapsed - stages.get('refresh', {}).get('inclusive_seconds', 0),
            'stages': stages,
            'persisted_child_count_at_receipt': child_count,
            'independently_observed_binding_count': binding_count,
            'independently_observed_parent_status': parent_status,
            'receipt_status': receipt['status'],
            'model_calls': 0,
            'import_snapshot_calls': 0,
        }
        if not emulate_his:
            report['synthetic_shape'] = self.synthetic_his_shape
        if output := os.environ.get('BATCH504_TIMING_OUTPUT'):
            if not emulate_his:
                output = str(Path(output).with_name(Path(output).name.replace('synthetic', 'his-synthetic', 1)))
            Path(output).write_text(json.dumps(report, indent=2) + '\n')
        self.assertEqual(receipt['status'], 'queued')
        self.assertEqual(parent_status, 'queued')
        self.assertEqual(child_count, 0)
        self.assertEqual(binding_count, 0)
        return report

    def test_submission_defers_refresh_until_after_queued_receipt(self):
        report = self.measure_submission(self.resources, emulate_his=True)
        stages = report['stages']
        self.assertEqual(stages.get('refresh', {}).get('calls', 0), 0,
            'submission must not wait for HIS refresh before returning a queued receipt')
        self.assertLess(report['elapsed_without_injected_refresh_seconds'], 5)

    def new_batch(self, *, key=None, focus='', resources=None, user=None):
        values = dict(skill_id=self.sid, skill_version_id=self.svid,
            encounters=resources or self.resources[:2], focus=focus)
        if key:
            values['client_request_id'] = key
        payload = BatchCheckCreateRequest(**values)
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy',
                new=skill_runtime_policy.resolve_runtime_policy):
            return batch.create_batch(conn, payload, user_id=user or self.owner)

    def prepare_parent(self, run_id):
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy', new=skill_runtime_policy.resolve_runtime_policy):
            with store.executor_lock(conn, run_id) as acquired:
                self.assertTrue(acquired)
                batch.prepare_submitted_batch(conn, run_id)

    def original_only_child(self):
        self.version['skill_config_json'] = json.dumps(dict(record_reading_contract='skill_loop_v1',
            material_plan=dict(schema_version='material_plan_v1', ledger_mode='not_applicable',
                blocks=[dict(key='original', block='record.original_pages', version=1, params={})])))
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['skill_config_json'], self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner,
                is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                (json.dumps(self.definition), self.wrapper_id))
            self.wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()

    def his_resources(self):
        self.original_only_child()
        resources = []
        for _ in range(2):
            version = self.freeze_his(self.read_his(self.seed(body='synthetic source')))
            resources.append(dict(encounter_id=self.confirm_his(version['version_id']), version_id=version['version_id']))
        return resources

    def test_original_large_metadata_admission_never_reads_snapshot_or_units(self):
        selected = self.resources
        with self.connection() as conn:
            for index, resource in enumerate(selected):
                conn.execute("UPDATE encounter_versions SET source_kind='mda_medcase' WHERE version_id=%s", (resource['version_id'],))
                conn.execute("UPDATE files SET source_channel='patient_record_snapshot',file_size_bytes=%s WHERE file_id=(SELECT file_id FROM encounter_versions WHERE version_id=%s)", (145225193 if index == 0 else 4751265, resource['version_id']))
                conn.execute("UPDATE document_parse_runs SET parse_strategy='snapshot_transcription/v1',artifact_paths_json=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",
                    (json.dumps({'summary': {'unit_count': 128754 if index == 0 else 4175}}), resource['version_id']))
        with patch.object(runtime_source, 'snapshot_material', side_effect=AssertionError('admission full read forbidden')), \
             patch.object(snapshots, 'load_snapshot', side_effect=AssertionError('admission artifact read forbidden')), \
             patch.object(refresh, 'before_launch', side_effect=AssertionError('admission refresh forbidden')):
            start = time.perf_counter()
            result = self.new_batch(resources=selected)
            elapsed = time.perf_counter() - start
            self.assertLess(elapsed, 5)
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json,status FROM general_runs WHERE run_id=%s', (result['run_id'],)).fetchone()
            marker = json.loads(row['inputs_json'])['_batch_check']
            self.assertEqual(marker['preparation_state'], 'pending')
            self.assertEqual(row['status'], 'queued')
            items = store.items(conn, result['run_id'])
            self.assertEqual(len(items), 10)
            self.assertEqual({i['attempt'] for i in items}, {0})
            self.assertTrue(all(i['child_run_id'] is None for i in items))
        if output := os.environ.get('BATCH504_TIMING_OUTPUT'):
            Path(output).with_name('admission-original-shape-green.json').write_text(json.dumps(dict(
                shape='synthetic metadata matching original maximum, no patient content copied',
                records=10, maximum_original_bytes=145225193, maximum_units=128754,
                elapsed_seconds=elapsed, full_material_reads=0, children=0, ledger_rows=10,
                parent_status='queued', module=str(Path(batch.__file__).resolve())), indent=2) + '\n')

    def test_concurrent_same_key_creates_and_dispatches_one_parent(self):
        key = str(uuid.uuid4())
        barrier = threading.Barrier(2)
        def send(_):
            barrier.wait(timeout=10)
            return self.new_batch(key=key)['run_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(send, range(2)))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(self.submit.submit.call_count, 1)
        with self.assertRaises(HTTPException) as conflict:
            self.new_batch(key=key, focus='different')
        self.assertEqual(conflict.exception.status_code, 409)

    def test_preparation_persists_children_once_before_model_and_resumes(self):
        result = self.new_batch()
        def prepare():
            with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy', new=skill_runtime_policy.resolve_runtime_policy):
                with store.executor_lock(conn, result['run_id']) as acquired:
                    self.assertTrue(acquired)
                    batch.prepare_submitted_batch(conn, result['run_id'])
        with patch.object(refresh, 'before_launch', return_value={'status': 'fresh'}) as source, \
             patch.object(tasks, '_execute_deep_agent', side_effect=AssertionError('model forbidden')) as model:
            prepare()
            with self.connection() as conn:
                first = [i['child_run_id'] for i in store.items(conn, result['run_id'])]
                marker = json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (result['run_id'],)).fetchone()['inputs_json'])['_batch_check']
                self.assertEqual(marker['preparation_state'], 'ready')
            calls = source.call_count
            prepare()
            self.assertEqual(source.call_count, calls)
            model.assert_not_called()
        with self.connection() as conn:
            self.assertEqual([i['child_run_id'] for i in store.items(conn, result['run_id'])], first)

    def test_interrupted_pending_preparation_with_all_children_queued_continues_same_parent(self):
        run_id = self.new_batch()['run_id']
        self.prepare_parent(run_id)
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            inputs = json.loads(row['inputs_json'])
            inputs['_batch_check']['preparation_state'] = 'pending'
            conn.execute("UPDATE general_runs SET inputs_json=%s,status='failed' WHERE run_id=%s", (json.dumps(inputs), run_id))
            original = [item['child_run_id'] for item in store.items(conn, run_id)]
        with self.connection() as conn:
            view = batch.summary(conn, run_id, user_id=self.owner)
            self.assertFalse(any(item.get('retry_available') for item in view['items']))
            self.assertTrue(view['can_continue'])
            resumed = batch.continue_batch(conn, run_id, user_id=self.owner)
            self.assertEqual(resumed['run_id'], run_id)
        self.prepare_parent(run_id)
        with self.connection() as conn:
            self.assertEqual([item['child_run_id'] for item in store.items(conn, run_id)], original)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchone()['n'], 2)

    def test_acl_revocation_is_per_item_and_no_model_runs_during_preparation(self):
        resources = self.resources[:2]
        run_id = self.new_batch(resources=resources)['run_id']
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, resources[-1]['encounter_id']))
        with patch.object(tasks, '_execute_deep_agent', side_effect=AssertionError('preparation cannot call a model')) as model:
            self.prepare_parent(run_id)
            model.assert_not_called()
        with self.connection() as conn:
            items = store.items(conn, run_id)
            self.assertEqual([item['status'] for item in items], ['pending', 'failed'])
            self.assertIsNone(items[-1]['child_run_id'])

    def test_legacy_marker_without_preparation_state_keeps_frozen_children(self):
        with self.connection() as conn:
            batch.freeze_batch_if_eligible(conn, self.parent, self.definition,
                {'encounters': self.resources[:2], 'focus': ''}, user_id=self.owner)
        with self.connection() as conn:
            original = [item['child_run_id'] for item in store.items(conn, self.parent)]
        with patch.object(refresh, 'before_launch', side_effect=AssertionError('legacy batches must not prepare again')):
            self.prepare_parent(self.parent)
        with self.connection() as conn:
            self.assertEqual([item['child_run_id'] for item in store.items(conn, self.parent)], original)

    def test_unready_canonical_export_and_chat_card_do_not_offer_rerun_or_export(self):
        from types import SimpleNamespace
        from app.services.skill_run_card_presentation import present_card
        run_id = self.new_batch()['run_id']
        response = self.client().get('/api/v1/skill-runs/' + run_id + '/result-view/export')
        self.assertEqual(response.status_code, 409)
        with self.connection() as conn:
            projected = batch.summary(conn, run_id, user_id=self.owner)
            with patch('app.services.skill_result_view_service.batch_rows', return_value=([{'bucket': 'not_finished'}], None)):
                card = present_card(conn, {'link_id': 'synthetic'}, dict(run_id=run_id, status='failed',
                    skill_id=self.sid, analysis_result={'batch_check_summary': projected}),
                    current_user=SimpleNamespace(user_id=self.owner, role='member'))
        self.assertFalse(card['can_rerun'])
        self.assertFalse(card['can_export'])

    def test_retention_keeps_host_markers_and_blocks_preparation_replay(self):
        from app.services import run_process_retention as retention
        key = str(uuid.uuid4())
        run_id = self.new_batch(key=key)['run_id']
        with self.connection() as conn, patch.object(reports, 'ensure_batch_report'):
            batch.cancel_batch(conn, run_id, user_id=self.owner)
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            retention._clear_run(conn, row)
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json,process_cleared_at FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertIsNotNone(row['process_cleared_at'])
            self.assertEqual(json.loads(row['inputs_json'])['_batch_submission']['client_request_id'], key)
            self.assertEqual(json.loads(row['inputs_json'])['_batch_check']['preparation_state'], 'pending')
            with self.assertRaises(HTTPException): batch.continue_batch(conn, run_id, user_id=self.owner)
        with self.assertRaises(ValueError): self.prepare_parent(run_id)

    def test_last_source_updated_blocks_every_child_and_all_resume_paths(self):
        resources = self.his_resources()
        run_id = self.new_batch(resources=resources)['run_id']
        updated = HTTPException(409, dict(error='HIS_SOURCE_UPDATED', new_version_id='synthetic-new'))
        with patch.object(refresh, 'before_launch', side_effect=[{'status': 'fresh'}, updated]), \
             patch.object(launch, 'create_child', side_effect=AssertionError('updated source must precede every child')):
            with self.assertRaises(HTTPException): self.prepare_parent(run_id)
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json,status FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(json.loads(row['inputs_json'])['_batch_check']['preparation_state'], 'source_updated')
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (run_id,))
        for janitor in (False, True):
            with self.connection() as conn, self.assertRaises(HTTPException):
                batch.continue_batch(conn, run_id, user_id=self.owner, janitor_claimed=janitor)
        with patch.object(refresh, 'before_launch', side_effect=AssertionError('updated state cannot be refreshed away')):
            with self.assertRaises(HTTPException): self.prepare_parent(run_id)
            from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
            with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'), \
                 patch.object(tasks, '_execute_deep_agent', side_effect=AssertionError('updated batch cannot call any child model')) as model:
                with self.assertRaises(HTTPException):
                    execute_general_workflow_v2(conn, parent_skill_id=self.sid, workflow_definition=self.definition,
                        input_text='', user_id=self.owner, is_admin=False, parent_run_id=run_id,
                        safe_mode=False, runtime_file_ids=[], skill_version_id=self.wrapper_id,
                        version_is_published=True, workflow_inputs={'encounters': resources, 'focus': ''},
                        conn_factory=self.connection)
                model.assert_not_called()
        with self.connection() as conn:
            projected = batch.summary(conn, run_id, user_id=self.owner)
            self.assertFalse(projected['can_continue'])
            self.assertTrue(all(not item['retry_available'] for item in projected['items']))
            from app.services import skill_run_control_service as controls
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            with patch('app.services.skill_run_service.resolve_public_run_target', return_value={'can_run': True, 'version': self.wrapper}):
                with self.assertRaises(ValueError): controls.prepare_rerun(conn, 'general', row, user_id=self.owner, role='member')
            from app.services.batch_check_export_service import export_batch
            with self.assertRaises(HTTPException): export_batch(conn, run_id, user_id=self.owner)

    def test_cancel_after_child_fk_insert_does_not_wait_for_material_read(self):
        run_id = self.new_batch()['run_id']
        real_bind = contexts.bind_run
        observed = []
        def bind(conn, *args, **kwargs):
            # create_child has already inserted the row and parent FK here.
            started = time.perf_counter()
            with self.connection() as observer, patch.object(reports, 'ensure_batch_report'):
                batch.cancel_batch(observer, run_id, user_id=self.owner)
            observed.append(time.perf_counter() - started)
            return real_bind(conn, *args, **kwargs)
        with patch.object(contexts, 'bind_run', side_effect=bind):
            with self.assertRaises(GeneralRunCancelled): self.prepare_parent(run_id)
        self.assertLess(max(observed), 0.8)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['status'], 'cancelled')
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchone()['n'], 0)

    def test_prepare_crash_before_and_after_item_commit_resumes_without_duplicates(self):
        run_id = self.new_batch(resources=self.his_resources())['run_id']
        real_update = store.update
        def crash(conn, item, **kwargs):
            result = real_update(conn, item, **kwargs)
            if item['item_index'] == 1:
                raise RuntimeError('injected item transaction crash')
            return result
        with patch.object(refresh, 'before_launch', return_value={'status': 'fresh'}) as refreshed:
            with patch.object(store, 'update', side_effect=crash):
                with self.assertRaises(RuntimeError): self.prepare_parent(run_id)
            self.assertEqual(refreshed.call_count, 2)
            with self.connection() as conn:
                before = store.items(conn, run_id)
                self.assertIsNotNone(before[0]['child_run_id'])
                self.assertIsNone(before[1]['child_run_id'])
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings b JOIN general_runs r ON r.run_id=b.run_id WHERE r.parent_run_id=%s', (run_id,)).fetchone()['n'], 1)
            self.prepare_parent(run_id)
            self.assertEqual(refreshed.call_count, 2)
        with self.connection() as conn:
            first = store.items(conn, run_id)
            self.assertIsNotNone(first[0]['child_run_id'])
            self.assertIsNotNone(first[1]['child_run_id'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings b JOIN general_runs r ON r.run_id=b.run_id WHERE r.parent_run_id=%s', (run_id,)).fetchone()['n'], 2)
        self.prepare_parent(run_id)
        with self.connection() as conn:
            second = store.items(conn, run_id)
            self.assertEqual(before[0]['child_run_id'], second[0]['child_run_id'])
            self.assertEqual({i['attempt'] for i in second}, {1})
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchone()['n'], 2)

    def test_unready_cancel_never_requests_a_paid_summary_and_retains_submission_key(self):
        key = str(uuid.uuid4())
        run_id = self.new_batch(key=key)['run_id']
        with patch.object(reports, 'get_conn', self.connection), patch.object(reports, 'request_report') as request:
            with self.connection() as conn: batch.cancel_batch(conn, run_id, user_id=self.owner)
            reports.ensure_batch_report(run_id)
            request.assert_not_called()
        with self.connection() as conn:
            row = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(json.loads(row['inputs_json'])['_batch_submission']['client_request_id'], key)
            self.assertFalse(reports._report_terminal(dict(status='cancelled', inputs_json=row['inputs_json'])))

    def test_same_key_is_scoped_to_actor_and_replay_does_not_prepare(self):
        key = str(uuid.uuid4())
        owner = self.new_batch(key=key)
        # Actor idempotency is independent of record ACL: each actor selects
        # its own readable fixture rather than relying on denied admission.
        with patch.object(self, 'owner', self.other):
            resources = [dict(zip(('encounter_id', 'version_id'), self.readable()))]
        other = self.new_batch(key=key, user=self.other, resources=resources)
        self.assertNotEqual(owner['run_id'], other['run_id'])
        with patch.object(batch, 'freeze_batch_if_eligible', side_effect=AssertionError('replay cannot prepare again')):
            self.assertEqual(self.new_batch(key=key)['run_id'], owner['run_id'])
        self.assertEqual(self.submit.submit.call_count, 2)

    def test_full_read_corruption_is_per_item_and_never_executes_before_ready(self):
        resources = self.his_resources()
        run_id = self.new_batch(resources=resources)['run_id']
        with self.connection() as conn:
            # Keep the locator's declared length valid while invalidating the
            # frozen unit hash; the material reader, not SQL constraints, fails.
            conn.execute("UPDATE document_content_units SET full_text='x'||substring(full_text from 2) WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",
                (resources[-1]['version_id'],))
        with patch.object(refresh, 'before_launch', return_value={'status': 'fresh'}), \
             patch.object(tasks, '_execute_deep_agent', side_effect=AssertionError('preparation never calls a model')) as model:
            self.prepare_parent(run_id)
            model.assert_not_called()
        with self.connection() as conn:
            items = store.items(conn, run_id)
            self.assertEqual([i['status'] for i in items], ['pending', 'failed'])
            self.assertIsNotNone(items[0]['child_run_id'])
            self.assertIsNone(items[1]['child_run_id'])
            marker = json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['inputs_json'])['_batch_check']
            self.assertEqual(marker['preparation_state'], 'ready')

    def test_cancel_between_final_hash_check_and_ready_keeps_pending(self):
        run_id = self.new_batch()['run_id']
        real = batch.fixed_batch_child
        calls = []
        def frozen(conn, definition):
            result = real(conn, definition)
            calls.append(True)
            # Initial prepare check then final check; the latter is after the
            # last cooperative cancel probe, before the ready transaction.
            if len(calls) == 2:
                with self.connection() as observer, patch.object(reports, 'ensure_batch_report'):
                    batch.cancel_batch(observer, run_id, user_id=self.owner)
            return result
        with patch.object(batch, 'fixed_batch_child', side_effect=frozen):
            with self.assertRaises(GeneralRunCancelled): self.prepare_parent(run_id)
        with self.connection() as conn:
            row = conn.execute('SELECT status,inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(row['status'], 'cancelled')
            self.assertEqual(json.loads(row['inputs_json'])['_batch_check']['preparation_state'], 'pending')
            original = [item['child_run_id'] for item in store.items(conn, run_id)]
            self.assertTrue(batch.summary(conn, run_id, user_id=self.owner)['can_continue'])
            self.assertEqual(batch.continue_batch(conn, run_id, user_id=self.owner)['run_id'], run_id)
        self.prepare_parent(run_id)
        with self.connection() as conn:
            final = store.items(conn, run_id)
            self.assertEqual([item['child_run_id'] for item in final], original)
            self.assertEqual({item['attempt'] for item in final}, {1})
            row = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(json.loads(row['inputs_json'])['_batch_check']['preparation_state'], 'ready')

    def test_his_hard_case_submission_defers_refresh_within_five_seconds(self):
        self.version['skill_config_json'] = json.dumps(dict(record_reading_contract='skill_loop_v1',
            material_plan=dict(schema_version='material_plan_v1', ledger_mode='not_applicable',
                blocks=[dict(key='original', block='record.original_pages', version=1, params={})])))
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['skill_config_json'], self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner,
                is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                (json.dumps(self.definition), self.wrapper_id))
            self.wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                (self.wrapper_id,)).fetchone()
        counts = [4175] + [404] * 8 + [406]  # 7813 actual units across 10 distinct encounters.
        resources = []
        source_ids = []
        for index, count in enumerate(counts):
            source = self.seed(empty=True)
            source_ids.append(source)
            with self.connection() as conn:
                conn.execute('UPDATE mda_medcase_info SET mc_code=%s WHERE id=%s',
                    ('synthetic-' + str(index), source))
                with conn.cursor() as cursor:
                    with cursor.copy('''COPY mda_medcase_data
                        (id,mcid,data_source,data_type,data_content,data_json) FROM STDIN''') as writer:
                        for item in range(count):
                            narrative = item % 2 == 0
                            body = ('synthetic course ' if narrative else 'synthetic order ') + 's' * 650
                            writer.write_row((uuid.uuid4().hex, source,
                                'COURSE_RECORD' if narrative else 'LONGTERM_ORDER',
                                'COURSE_INFO' if narrative else 'MEDICATION', body,
                                json.dumps({'content': body} if narrative else {'drug_name': 'synthetic', 'dose': '1 mg'})))
            version = self.freeze_his(self.read_his(source))
            encounter_id = self.confirm_his(version['version_id'])
            resources.append(dict(encounter_id=encounter_id, version_id=version['version_id']))
        with self.connection() as conn:
            shape = conn.execute('''SELECT sum(f.file_size_bytes)::bigint AS total_bytes,
                max(f.file_size_bytes) AS max_record_bytes FROM encounter_versions v
                JOIN files f ON f.file_id=v.file_id WHERE v.version_id=ANY(%s)''',
                ([r['version_id'] for r in resources],)).fetchone()
            detail_count = conn.execute('SELECT count(*) AS n FROM mda_medcase_data WHERE mcid=ANY(%s)',
                (source_ids,)).fetchone()['n']
            actual = conn.execute('''SELECT count(u.unit_id) AS units FROM document_content_units u
                JOIN encounter_versions v ON v.parse_run_id=u.parse_run_id WHERE v.version_id=ANY(%s)''',
                ([r['version_id'] for r in resources],)).fetchone()['units']
            directory_count = conn.execute('''SELECT sum(jsonb_array_length(result_json::jsonb->'items'))::bigint AS n
                FROM patient_record_structures WHERE status='complete' AND version_id=ANY(%s)''',
                ([r['version_id'] for r in resources],)).fetchone()['n']
            self.synthetic_his_shape = dict(detail_count=detail_count, unit_count=actual, directory_item_count=directory_count,
                record_count=len(resources), largest_record_units=max(counts),
                original_total_bytes=shape['total_bytes'], original_max_record_bytes=shape['max_record_bytes'],
                source_types=['COURSE_RECORD/COURSE_INFO', 'LONGTERM_ORDER/MEDICATION'])
        self.assertGreaterEqual(shape['max_record_bytes'], 4751265)
        report = self.measure_submission(resources, emulate_his=False)
        self.assertEqual(report['stages'].get('refresh', {}).get('calls', 0), 0,
            'submission must not wait for HIS refresh before returning a queued receipt')
        self.assertLessEqual(report['elapsed_without_injected_refresh_seconds'], 5,
            'keeping synchronous freeze requires the hard synthetic 10-record submission to finish within five seconds')


if __name__ == '__main__':
    unittest.main()
