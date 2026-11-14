"""Synthetic terminal persistence, scheduling and child deadlines; zero DB/model I/O."""
from tests.support import test_env  # noqa: F401
import asyncio
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import psycopg
from app.core.database import dumps_json, loads_json
from app.services import packet_result_recovery_service as recovery
from app.services import patient_record_job_process as boundary
from app.services import general_run_persistence as persistence
from tests.unit import test_packet_v2_terminal_readback as fixture


class Rows:
    def __init__(self, rows): self.rows = rows
    def fetchall(self): return self.rows
    def fetchone(self): return self.rows[0] if self.rows else None


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.TerminalReadbackTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.parent = self.fixture.parent
        self.run_id = self.parent['run_id']
        self.connections = []
        self.source_writes = []
        self.events = self.enterContext(patch.object(recovery, 'append_general_run_event'))
        self.enterContext(patch.object(recovery.psycopg, 'connect', side_effect=AssertionError('real DB connection')))
        self.enterContext(patch.object(recovery, '_connection', side_effect=self.connection))
        self.enterContext(patch.object(recovery, 'fetch_one', side_effect=lambda *a, **k:deepcopy(self.parent)))
        self.enterContext(patch('app.services.workflow_v2_iteration_store.executor_lock', return_value=nullcontext(True)))
        async def inline(target, args, **kwargs):
            self.child_kwargs = kwargs
            try: target(*args)
            except SystemExit as exc:
                error = RuntimeError('synthetic child exit')
                error.exitcode = exc.code
                raise error
        self.child = self.enterContext(patch.object(boundary, 'run_child', side_effect=inline))
        self.enterContext(patch.object(persistence, 'fetch_all', side_effect=lambda conn, sql, params:conn.execute(sql, params).fetchall()))

    @contextmanager
    def connection(self, **kwargs):
        before = deepcopy(self.parent)
        conn = SimpleNamespace(commit=MagicMock(), execute=self.sql)
        self.connections.append(conn)
        try: yield conn
        except BaseException:
            self.parent.clear(); self.parent.update(before)
            raise

    def sql(self, sql, params=()):
        options = loads_json(self.parent['options_json'], {})
        if sql.startswith('SELECT run_id,'):
            return Rows([deepcopy(self.parent)])
        if sql.startswith('UPDATE general_runs SET completion_state='):
            self.parent.update(completion_state=params[0], limit_codes=params[1], completion_summary_json=params[2])
            return Rows([])
        if sql.startswith('UPDATE general_runs SET options_json='):
            eligible = self.parent['status'] in ('failed','cancelled') and not self.parent.get('output') and not self.parent.get('output_object_json')
            if not eligible or (params[3] is not None and (options.get(recovery.KEY) or {}).get('attempt_id') != params[3]):
                return Rows([])
            options[params[0]] = loads_json(params[1], {})
            self.parent['options_json'] = dumps_json(options)
            return Rows([dict(run_id=self.run_id)])
        if sql.startswith('UPDATE general_runs SET output='):
            self.source_writes.append((sql, params))
            if self.parent.get('output') or self.parent.get('output_object_json') or self.parent['status'] != params[7]:
                return Rows([])
            if self.parent['inputs_json'] != params[8] or (options.get(recovery.KEY) or {}).get('attempt_id') != params[11]:
                return Rows([])
            self.parent.update(output=params[0], output_object_json=params[1], agent_trace_json=params[2], trace_json=params[3])
            options[params[4]] = loads_json(params[5], {})
            self.parent['options_json'] = dumps_json(options)
            return Rows([dict(run_id=self.run_id, _completion_run_id=self.run_id)])
        self.fail('unexpected synthetic SQL: '+sql[:80])

    def recover(self, **kwargs):
        return recovery.recover_terminal_packet_result(self.run_id, **kwargs)

    def test_saves_once_with_new_connection_same_transaction_completion_and_original_terminal(self):
        self.parent.update(ended_at='2026-11-14T00:00:01Z', error_text='stream_error')
        ledger_before = deepcopy(self.fixture.ledger)
        result = self.recover()
        self.assertEqual((result['state'], result['checked'], result['uncompleted']), ('saved',10,5))
        self.assertEqual(len(self.connections), 2)
        self.assertIsNot(self.connections[0], self.connections[1])
        self.assertEqual((self.parent['status'],self.parent['error_text'],self.parent['ended_at']),
            ('failed','stream_error','2026-11-14T00:00:01Z'))
        summary = loads_json(self.parent['completion_summary_json'], {})
        self.assertEqual(summary['state'], 'incomplete')
        self.assertFalse(summary['can_claim_clear'])
        self.assertEqual(self.fixture.ledger, ledger_before)
        self.assertNotIn('SET status', self.source_writes[0][0])
        self.assertLess(self.child_kwargs['deadline_monotonic'], time.monotonic()+370)
        before = deepcopy(self.parent)
        self.assertEqual(self.recover()['state'], 'skipped')
        self.assertEqual(self.parent, before)
        self.assertEqual(len(self.source_writes), 1)

    def test_cancelled_saves_partial_without_changing_status(self):
        self.parent['status'] = 'cancelled'
        self.assertEqual(self.recover()['state'], 'saved')
        self.assertEqual(self.parent['status'], 'cancelled')

    def test_success_running_nonpacket_or_existing_output_never_start_child(self):
        before = deepcopy(self.parent)
        for changes in (dict(status='success'), dict(status='running'), dict(output='existing'),
                dict(output_object_json='{}'), dict(options_json='{}')):
            self.parent.clear(); self.parent.update(before); self.parent.update(changes)
            original = deepcopy(self.parent)
            self.assertEqual(self.recover()['state'], 'skipped')
            self.assertEqual(self.parent, original)
        self.child.assert_not_called()

    def test_second_orphan_attempt_and_explicit_failed_retry_execute(self):
        original = deepcopy(self.parent)
        for marker, retry in ((dict(state='running', attempts=1), False), (dict(state='failed', attempts=2), True)):
            self.parent.clear(); self.parent.update(original)
            options = loads_json(self.parent['options_json'], {})
            options[recovery.KEY] = marker
            self.parent['options_json'] = dumps_json(options)
            result = self.recover(retry_failed=retry)
            self.assertEqual(result['state'], 'saved')
            self.assertEqual(loads_json(self.parent['options_json'], {})[recovery.KEY]['attempts'], marker['attempts']+1)

    def test_timeout_verification_and_non_database_failure_stop_automatic_retry(self):
        original = deepcopy(self.parent)
        for mode in ('timeout','verification','crash'):
            self.parent.clear(); self.parent.update(original)
            if mode == 'verification':
                context = patch('app.services.per_check_packet_service.project_terminal_v2_result', side_effect=lambda conn,row:row)
            else:
                context = patch.object(boundary, 'run_child', side_effect=TimeoutError() if mode == 'timeout' else RuntimeError('synthetic'))
            with context:
                self.assertEqual(self.recover()['state'], 'failed')
            self.assertFalse(self.parent.get('output_object_json'))
            self.assertEqual(self.recover()['state'], 'skipped')

    def test_child_database_unavailable_is_pending_and_retryable(self):
        error = RuntimeError('synthetic'); error.exitcode = 75
        with patch.object(boundary, 'run_child', side_effect=error):
            result = self.recover()
        self.assertEqual((result['state'], result['reason']), ('pending','database_unavailable'))
        self.assertEqual(self.recover()['state'], 'saved')

    def test_deadline_expiring_after_validation_rolls_back_without_source_write(self):
        options = loads_json(self.parent['options_json'], {})
        options[recovery.KEY] = dict(state='running', attempt_id='attempt', attempts=1)
        self.parent['options_json'] = dumps_json(options)
        with self.assertRaises(SystemExit) as raised:
            recovery._persist_child(self.run_id, 'attempt', time.monotonic()-1)
        self.assertEqual(raised.exception.code, 124)
        self.assertFalse(self.parent.get('output_object_json'))
        self.assertEqual(self.source_writes, [])

    def test_concurrent_existing_result_is_not_overwritten(self):
        from app.services import per_check_packet_service as packets
        original = packets.project_terminal_v2_result
        def concurrent(conn, row):
            result = original(conn,row)
            self.parent.update(output='concurrent saved answer', output_object_json='{}')
            return result
        with patch.object(packets, 'project_terminal_v2_result', side_effect=concurrent):
            self.recover()
        self.assertEqual(self.parent['output'], 'concurrent saved answer')
        self.assertEqual(self.parent['output_object_json'], '{}')

    def test_scheduler_is_in_memory_only_deduplicated_and_uses_existing_executor(self):
        from app.services import general_task_service as tasks
        with patch.object(tasks, '_EXECUTOR') as executor, patch.object(recovery, '_connection', side_effect=AssertionError('scheduler acquired DB')):
            self.assertTrue(recovery.schedule_terminal_packet_recovery(self.run_id, row=self.parent))
            self.assertFalse(recovery.schedule_terminal_packet_recovery(self.run_id, row=self.parent))
            self.parent['status'] = 'success'
            self.assertFalse(recovery.schedule_terminal_packet_recovery('other', row=self.parent))
        job = executor.submit.call_args.args[0]
        with patch.object(recovery, 'recover_terminal_packet_result') as recover: job()
        recover.assert_called_once_with(self.run_id)
        self.assertNotIn(self.run_id, recovery._scheduled)

    def test_three_domain_objects_persist_through_identical_generic_path(self):
        for domain_type,label in (('MEDICATION','合成用药'),('CHARGE','合成收费'),('LABORATORY','合成检验')):
            case = fixture.TerminalReadbackTests(); case.domain_type=domain_type; case.domain_label=label
            try:
                case.setUp()
                self.parent = case.parent
                self.assertEqual(self.recover()['state'], 'saved')
                report = loads_json(self.parent['output_object_json'], {})
                self.assertTrue(all(item['object_name'] == label for item in report['items']))
                self.assertEqual(report['completion']['model_pairs'], 10)
            finally: case.doCleanups()

    def test_closed_stream_connection_does_not_skip_independent_failure_writer(self):
        from app.services import skill_run_service as stream
        connection = SimpleNamespace(rollback=MagicMock(side_effect=psycopg.OperationalError('closed')))
        with patch.object(stream, '_update_run_failed') as failure, \
                patch.object(stream.logger,'exception'), patch.object(stream.logger,'warning'), \
                patch.object(recovery,'schedule_terminal_packet_recovery') as schedule:
            with self.assertRaises(psycopg.OperationalError):
                stream._finish_streamed_execution(self.run_id,self.fixture.v,'tool_runtime_v1',
                    lambda:(_ for _ in ()).throw(psycopg.OperationalError('synthetic disconnect')),conn=connection)
        failure.assert_called_once()
        schedule.assert_called_once_with(self.run_id)

    def test_mid_dispatch_disconnect_through_stream_closeout_background_save_and_fast_get(self):
        from app.services import skill_run_service as stream, general_task_service as tasks
        from app.services import per_check_packet_service as packets
        from app.services.tool_loop_budget import ToolLoopBudget
        self.parent.update(status='running', started_at='2026-11-14T00:00:00+00:00')
        options = loads_json(self.parent['options_json'], {})
        options['_packet_parent_started_at'] = self.parent['started_at']
        self.parent['options_json'] = dumps_json(options)
        self.fixture.ledger[1].update(status='pending', attempt=0, attempts_json='[]')
        connection = SimpleNamespace(rollback=MagicMock(side_effect=psycopg.OperationalError('closed')))
        def execute():
            return packets._run_v2(self.fixture.host, self.fixture.v,
                budget=ToolLoopBudget(SimpleNamespace()), call_model=lambda *a,**k:self.fail('model called'),
                kwargs={},original_input=loads_json(self.parent['inputs_json'],{}),progress=lambda **k:None)
        with patch('app.services.runtime_limits.freeze_packet_pool'), \
                patch('app.services.packet_v2_transport.check_stop'), \
                patch.object(packets,'dispatch_items',side_effect=psycopg.OperationalError('synthetic midrun disconnect')), \
                patch.object(stream,'_update_run_failed',side_effect=lambda *a,**k:self.parent.update(status='failed')) as failure, \
                patch.object(stream.logger,'exception'), patch.object(stream.logger,'warning'), \
                patch.object(tasks,'_EXECUTOR') as executor:
            with self.assertRaises(psycopg.OperationalError):
                stream._finish_streamed_execution(self.run_id,self.fixture.v,'tool_runtime_v1',execute,conn=connection)
        failure.assert_called_once()
        self.assertFalse(self.parent.get('output_object_json'))
        executor.submit.assert_called_once()
        executor.submit.call_args.args[0]()  # The existing executor's queued work.
        self.assertEqual(loads_json(self.parent['output_object_json'],{})['completion']['model_pairs'],9)
        with patch.object(tasks,'fetch_one',return_value=self.parent), \
                patch.object(tasks,'list_general_run_events',return_value=[]), \
                patch.object(packets,'project_terminal_v2_result',side_effect=AssertionError('GET reconstructed')), \
                patch.object(recovery,'_connection',side_effect=AssertionError('GET acquired extra connection')):
            detail=tasks.get_general_task(self.fixture.conn,self.run_id)
        self.assertEqual(detail['status'],'failed')
        self.assertEqual(detail['output_object']['completion']['uncompleted_pairs'],6)
        self.assertEqual(detail['result_completion']['state'],'incomplete')
        self.assertFalse(detail['result_completion']['can_claim_clear'])

    def test_janitor_dispatches_pending_before_no_stale_rows_early_return(self):
        from app.services import general_task_service as tasks
        with patch.object(recovery,'schedule_pending_packet_recoveries') as scan, \
                patch.object(tasks,'fetch_all',return_value=[]):
            self.assertEqual(tasks.janitor_cleanup_stale_general_runs(conn=object()),0)
        scan.assert_called_once()


class ChildDeadlineTests(unittest.TestCase):
    def test_absolute_deadline_counts_spawn_and_reaps_terminate_resistant_child(self):
        child = MagicMock()
        child.is_alive.side_effect = [True,True,True,False]
        clock = [0]
        child.start.side_effect = lambda:clock.__setitem__(0,20)
        # Preflight allows start, spawn consumes all execution allowance.
        with patch.object(boundary.multiprocessing,'get_context') as context, \
                patch.object(boundary,'time',SimpleNamespace(monotonic=lambda:clock[0])):
            context.return_value.Process.return_value=child
            with self.assertRaises(TimeoutError):
                asyncio.run(boundary.run_child(lambda:None,(),seconds=360,deadline_monotonic=25))
        child.terminate.assert_called_once(); child.kill.assert_called_once()
        self.assertEqual(child.join.call_count,2)
        self.assertTrue(all(call.kwargs['timeout'] <= 5 for call in child.join.call_args_list))
        child.close.assert_called_once()

    def test_expired_absolute_budget_never_spawns(self):
        with patch.object(boundary.multiprocessing,'get_context') as context, self.assertRaises(TimeoutError):
            asyncio.run(boundary.run_child(lambda:None,(),seconds=360,deadline_monotonic=time.monotonic()))
        context.assert_not_called()

    def test_existing_default_timeout_still_terminates_kills_joins_and_closes(self):
        child=MagicMock(); child.is_alive.side_effect=[True,True,True,False]
        with patch.object(boundary.multiprocessing,'get_context') as context:
            context.return_value.Process.return_value=child
            with self.assertRaises(TimeoutError): asyncio.run(boundary.run_child(lambda:None,(),seconds=0))
        child.terminate.assert_called_once(); child.kill.assert_called_once()
        self.assertEqual([call.kwargs['timeout'] for call in child.join.call_args_list],[5,5])
        child.close.assert_called_once()
