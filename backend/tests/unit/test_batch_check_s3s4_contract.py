"""Clock-injected batch control checks; no PG/model/OCR/network."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import batch_check_service as batch, general_workflow_v2_runtime as runtime
from app.services.encounter_batch_workflow import fixed_batch_definition
from app.services.general_workflow_v2_executors import NodeFailure
from tests.support.workflow_v2_graphs import workflow_v2_harness, run


def child():
    return {'skill_id': 'child', 'skill_version_id': 'pin', 'runtime_mode': 'deep_agent',
            'runtime_status': 'ready', 'input_schema_json': json.dumps({'fields': [
                {'key': 'record', 'type': 'encounter', 'required': True}, {'key': 'focus', 'type': 'text'}]})}


def graph():
    definition = fixed_batch_definition(child())
    definition['frozen_dependencies'] = {'schema_version': 1, 'skills': {'check_record': {
        'skill_id': 'child', 'skill_version_id': 'pin', 'content_hash': 'hash', 'published_at_freeze': True,
        'runtime_mode': 'deep_agent', 'external_write_capable': False, 'external_bindings': [],
        'input_schema': json.loads(child()['input_schema_json']), 'output_schema': {},
    }}, 'knowledge_scopes': {}, 'external_operations': {}, 'model_routes': {}}
    return definition


class BatchControlContracts(unittest.TestCase):
    def test_only_exact_serial_composition_is_eligible(self):
        definition = graph()
        with patch.object(batch, 'fetch_one', return_value=child()):
            self.assertIsNotNone(batch.fixed_batch_child(MagicMock(), definition))
            mutations = [
                lambda d: d['nodes'][1]['config'].update(max_concurrency=2),
                lambda d: d['nodes'][1]['config']['body']['nodes'][0]['error_policy'].update(max_attempts=2),
                lambda d: d['nodes'][2]['config']['fields'][0].update(key='other'),
                lambda d: d['frozen_dependencies']['skills']['check_record'].update(external_write_capable=True),
                lambda d: d['frozen_dependencies']['skills']['check_record'].pop('content_hash'),
                lambda d: d['nodes'][1]['config']['body']['nodes'][0]['config'].update(skill_version_id='new'),
            ]
            for mutation in mutations:
                changed = copy.deepcopy(definition); mutation(changed)
                self.assertIsNone(batch.fixed_batch_child(MagicMock(), changed))

    def test_fifty_fake_children_cross_600_seconds_without_parent_model_calls_or_refs(self):
        now = [0.0]
        resources = [{'encounter_id': f'e{i}', 'version_id': f'v{i}'} for i in range(50)]
        def iterate(ctx, **kwargs):
            rows = []
            for i in range(50):
                now[0] += 20
                ctx.check_budget()
                rows.append({'status': 'success', 'child_run_id': f'child{i}'})
            return rows
        with workflow_v2_harness() as harness, patch.object(batch, 'freeze_batch_if_eligible',
                return_value={'budget_seconds': batch.batch_budget(50)}), \
                patch.object(batch, 'execute_iteration', side_effect=iterate), \
                patch.object(runtime.time, 'monotonic', side_effect=lambda: now[0]), \
                patch('app.services.general_task_service._call_llm_raw') as model:
            result = run(harness, graph(), run_purpose='production_review',
                         workflow_inputs={'encounters': resources, 'focus': ''})
        self.assertEqual(now[0], 1000)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['reports']), 50)
        self.assertEqual(result['output_object']['batch_status'], 'all_succeeded')
        self.assertNotIn('knowledge_grounding', result)
        model.assert_not_called()

    def test_ordinary_run_still_exhausts_600_second_budget(self):
        state = SimpleNamespace(ctx=SimpleNamespace(deadline=600))
        with patch.object(runtime.time, 'monotonic', return_value=601):
            with self.assertRaises(NodeFailure) as error: runtime._make_budget_check(state)()
        self.assertEqual(error.exception.code, 'workflow_run_budget_exceeded')
        self.assertEqual(runtime.MAX_RUN_SECONDS, 600)
        self.assertEqual(batch.batch_budget(50), 15850)
        self.assertEqual(batch.batch_budget(100), 31100)
        for value in (0, batch.BATCH_OBJECT_MAX + 1, -1):
            with self.assertRaises(ValueError): batch.batch_budget(value)

    def test_janitor_exemption_requires_recent_heartbeat_and_finite_deadline(self):
        now = datetime.now(timezone.utc)
        row = {'status': 'running', 'started_at': (now - timedelta(hours=2.1)).isoformat(),
               'last_heartbeat_at': now, 'inputs_json': json.dumps({'_batch_check': {
                   'kind': 'encounter_batch_v1', 'inputs': {'encounters': [{}] * 50}, 'budget_seconds': 15600}})}
        self.assertTrue(batch.active_long_batch(row, now))
        for changes in ({'last_heartbeat_at': now - timedelta(seconds=61)},
                        {'started_at': (now - timedelta(hours=5)).isoformat()},
                        {'status': 'queued'}, {'inputs_json': '{}'}):
            self.assertFalse(batch.active_long_batch({**row, **changes}, now))
        marker = json.loads(row['inputs_json']); marker['_batch_check']['budget_seconds'] = 999999
        self.assertFalse(batch.active_long_batch({**row, 'inputs_json': json.dumps(marker)}, now))

    def test_child_store_failure_is_control_failure_even_if_terminal_was_saved(self):
        from psycopg import OperationalError
        future = MagicMock()
        future.result.side_effect = OperationalError('failed terminal store')
        with patch.object(batch, 'child_row', return_value={'status': 'failed'}):
            with self.assertRaises(OperationalError): batch.wait_child(MagicMock(), MagicMock(), 'child', future)

    def test_batch_checkpoint_commit_failure_is_not_swallowed(self):
        from psycopg import OperationalError
        state = SimpleNamespace(conn=MagicMock(), run_id='parent', batch_check_active=True)
        state.conn.commit.side_effect = OperationalError('checkpoint commit failed')
        with patch.object(runtime, '_trace_payload', return_value={}), patch.object(runtime, 'execute'):
            with self.assertRaises(NodeFailure) as error: runtime._checkpoint(state)
        self.assertEqual(error.exception.code, 'workflow_batch_store_failed')

    def test_parent_preparation_consumes_the_same_finite_budget_as_janitor(self):
        start = datetime.now(timezone.utc) - timedelta(seconds=700)
        with patch.object(batch, 'fetch_one', return_value={'started_at': start.isoformat()}):
            remaining = batch.remaining_parent_budget(MagicMock(), 'parent', 15600)
        self.assertLessEqual(remaining, 14900)
        self.assertGreater(remaining, 14890)
