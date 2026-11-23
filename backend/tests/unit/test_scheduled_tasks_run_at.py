"""One-shot scheduling: durable consumption, restart/misfire and API contract."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
SVC = 'app.services.scheduled_task_service'


class RunAtTests(unittest.TestCase):
    def test_api_accepts_one_shot_timestamp(self):
        from app.api.v1.scheduled_tasks import CreateTaskRequest, UpdateTaskRequest
        for schema in (CreateTaskRequest, UpdateTaskRequest):
            request = schema(task_name='一次', skill_id='s', trigger_type='run_at',
                             run_at='2099-01-01T08:00:00+08:00')
            self.assertEqual(request.run_at, '2099-01-01T08:00:00+08:00')

    def test_timestamp_requires_timezone_and_future(self):
        from app.services.scheduled_task_service import validate_run_at
        self.assertEqual(validate_run_at('2099-01-01T08:00:00+08:00'),
                         '2099-01-01T00:00:00+00:00')
        for value in (None, '', 'invalid', '2099-01-01T08:00', '2020-01-01T00:00:00Z'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_run_at(value)

    @patch(f'{SVC}._check_task_config', return_value=None)
    @patch(f'{SVC}._publish_crud_event')
    @patch(f'{SVC}.get_scheduled_task_raw', return_value={})
    @patch(f'{SVC}.execute')
    @patch(f'{SVC}.fetch_one', return_value={'cnt': 0})
    def test_create_persists_run_at_and_next_time(self, _fetch, execute, _raw, _pub, _config):
        from app.services.scheduled_task_service import create_scheduled_task
        create_scheduled_task(MagicMock(), 'u', task_name='一次', skill_id='s',
                              trigger_type='run_at', run_at='2099-01-01T08:00:00+08:00')
        self.assertIn('run_at', execute.call_args.args[1])
        self.assertIn('2099-01-01T00:00:00+00:00', execute.call_args.args[2])

    @patch(f'{SVC}.execute')
    @patch(f'{SVC}.fetch_one')
    def test_one_shot_cannot_overlap_or_run_after_completion(self, fetch, execute):
        from app.services.scheduled_task_service import _try_acquire_lease
        for extra in ({'current_run_id': 'held'}, {'completed_at': 'done'}, {'is_active': False}):
            fetch.return_value = dict(task_id='t', trigger_type='run_at', overlap_policy='allow', **extra)
            self.assertFalse(_try_acquire_lease(MagicMock(), 't', 'new'))
        execute.assert_not_called()

    @patch(f'{SVC}.execute')
    @patch(f'{SVC}.fetch_one')
    def test_old_callback_does_not_consume_changed_plan(self, fetch, execute):
        from app.services.scheduled_task_service import _try_acquire_lease
        fetch.return_value = dict(task_id='t', trigger_type='run_at', run_at='future',
                                  overlap_policy='skip', current_run_id=None, is_active=True)
        # Old periodic callback, or a callback from before this one-shot was moved.
        self.assertFalse(_try_acquire_lease(MagicMock(), 't', 'new', scheduled=True))
        self.assertFalse(_try_acquire_lease(MagicMock(), 't', 'new', scheduled=True, scheduled_run_at='old'))
        execute.assert_not_called()

    @patch(f'{SVC}._require_owner')
    def test_inflight_one_shot_cannot_be_edited(self, owner):
        from app.services.scheduled_task_service import update_scheduled_task
        owner.return_value = dict(task_id='t', trigger_type='run_at', current_run_id='held')
        with self.assertRaises(ValueError):
            update_scheduled_task(MagicMock(), 't', 'u', task_name='new')

    @patch(f'{SVC}._publish_crud_event')
    @patch(f'{SVC}.get_scheduled_task_raw', return_value={})
    @patch(f'{SVC}.execute')
    @patch(f'{SVC}._require_owner')
    def test_new_one_shot_plan_clears_historical_skip(self, owner, execute, _raw, _pub):
        from app.services.scheduled_task_service import update_scheduled_task
        owner.return_value = dict(task_id='t', user_id='u', trigger_type='interval',
            interval_seconds=3600, is_active=True, last_skip_reason='maintenance_window', last_skip_at='old')
        update_scheduled_task(MagicMock(), 't', 'u', trigger_type='run_at', run_at='2099-01-01T08:00:00+08:00')
        sql, values = execute.call_args.args[1:]
        columns = [assignment.strip().split(' = ')[0] for assignment in sql.split('SET ')[1].split(' WHERE')[0].split(',')]
        updates = dict(zip(columns, values))
        self.assertIsNone(updates['last_skip_reason'])
        self.assertIsNone(updates['last_skip_at'])

    @patch(f'{SVC}.execute')
    @patch(f'{SVC}.fetch_one')
    def test_manual_once_is_allowed_but_scheduled_callback_needs_matching_date(self, fetch, execute):
        from app.services.scheduled_task_service import _try_acquire_lease
        fetch.return_value = dict(task_id='t', trigger_type='run_at', run_at='future',
            overlap_policy='skip', current_run_id=None, is_active=True)
        self.assertTrue(_try_acquire_lease(MagicMock(), 't', 'manual'))
        self.assertTrue(_try_acquire_lease(MagicMock(), 't', 'scheduled', scheduled=True, scheduled_run_at='future'))

    @patch('app.services.scheduled_task_service.get_scheduled_task_raw')
    @patch('app.scheduled_worker.get_conn')
    @patch('app.scheduled_worker._run_skill')
    def test_stale_retry_never_executes_completed_or_replaced_lease(self, run, get_conn, get_task):
        from app.scheduled_worker import _execute_sync
        get_conn.return_value.__enter__.return_value = MagicMock()
        for extra in ({'completed_at': 'done'}, {'current_run_id': 'new-run'}):
            get_task.return_value = dict(task_id='t', trigger_type='run_at', is_active=True, **extra)
            _execute_sync('t', 'old-run', 1)
        run.assert_not_called()

    @patch(f'{SVC}.release_lease')
    @patch('app.scheduled_worker._update_run_failed')
    @patch('app.scheduled_worker.execute')
    @patch('app.services.scheduled_task_service.get_scheduled_task_raw')
    @patch('app.scheduled_worker.get_conn')
    @patch('app.scheduled_worker._run_skill')
    def test_paused_once_retry_finishes_instead_of_releasing_for_a_second_run(self, run, get_conn, get_task, execute, failed, release):
        from app.scheduled_worker import _execute_sync
        conn = MagicMock()
        get_conn.return_value.__enter__.return_value = conn
        failed.return_value = True
        get_task.return_value = dict(task_id='t', trigger_type='run_at', is_active=False, current_run_id='run')
        _execute_sync('t', 'run', 1)
        failed.assert_called_once_with(conn, 'run', '任务已暂停，后续重试已停止', commit=False, queued_only=True)
        release.assert_called_once_with(conn, 't', 'run', 'failed')
        run.assert_not_called()
        execute.assert_not_called()

    @patch(f'{SVC}.release_lease')
    @patch('app.scheduled_worker._update_run_failed')
    @patch('app.scheduled_worker.execute')
    @patch('app.services.scheduled_task_service.get_scheduled_task_raw')
    @patch('app.scheduled_worker.get_conn')
    def test_paused_first_queue_attempt_does_not_consume_once(self, get_conn, get_task, execute, failed, release):
        from app.scheduled_worker import _execute_sync
        get_conn.return_value.__enter__.return_value = MagicMock()
        get_task.return_value = dict(task_id='t', trigger_type='run_at', is_active=False, current_run_id='run')
        _execute_sync('t', 'run', 0)
        failed.assert_not_called()
        release.assert_not_called()
        self.assertIn('current_run_id = NULL', execute.call_args.args[1])

    @patch(f'{SVC}._require_owner')
    def test_completed_one_shot_cannot_be_resumed_or_manually_repeated(self, owner):
        from app.services.scheduled_task_service import resume_task, trigger_task, update_scheduled_task
        owner.return_value = dict(task_id='t', trigger_type='run_at', completed_at='done')
        for operation in (resume_task, trigger_task, update_scheduled_task):
            with self.subTest(operation=operation.__name__), self.assertRaises(ValueError):
                operation(MagicMock(), 't', 'u')

    @patch(f'{SVC}.execute')
    def test_terminal_release_consumes_once_with_lease_fence(self, execute):
        from app.services.scheduled_task_service import release_lease
        release_lease(MagicMock(), 't', 'run', 'success')
        sql, params = execute.call_args.args[1:]
        self.assertIn('completed_at', sql)
        self.assertIn('is_active', sql)
        self.assertIn('next_run_at', sql)
        self.assertIn('current_run_id = %s', sql.split('WHERE')[1])
        self.assertEqual(params[-1], 'run')

    @patch('app.scheduler_main._update_next_run_at')
    def test_registers_date_trigger_and_never_rebuilds_inflight_once(self, _next):
        from app.scheduler_main import _register_job
        scheduler = MagicMock()
        task = dict(task_id='t', trigger_type='run_at', run_at='2099-01-01T00:00:00+00:00')
        _register_job(scheduler, task)
        trigger = scheduler.add_job.call_args.kwargs['trigger']
        self.assertIsNone(trigger.get_next_fire_time(trigger.run_date, trigger.run_date))
        scheduler.reset_mock()
        _register_job(scheduler, dict(task, current_run_id='held'))
        _register_job(scheduler, dict(task, completed_at='done'))
        scheduler.add_job.assert_not_called()

    @patch('app.scheduler_main._mark_once_missed')
    def test_restart_does_not_catch_up_past_one_shot(self, missed):
        from app.scheduler_main import _register_job
        scheduler = MagicMock()
        run_at = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        _register_job(scheduler, dict(task_id='t', trigger_type='run_at', run_at=run_at))
        scheduler.add_job.assert_not_called()
        missed.assert_called_once_with('t', run_at)

    @patch('app.scheduler_main._mark_once_missed')
    @patch('app.scheduler_main._update_next_run_at')
    def test_removed_date_job_missed_event_is_recorded(self, _next, missed):
        from apscheduler.events import EVENT_JOB_MISSED, JobExecutionEvent
        from app.scheduler_main import _setup_job_listener
        scheduler = MagicMock()
        scheduler.get_job.return_value = None
        _setup_job_listener(scheduler)
        listener = scheduler.add_listener.call_args.args[0]
        scheduled = datetime(2099, 1, 1, tzinfo=timezone.utc)
        listener(JobExecutionEvent(EVENT_JOB_MISSED, 'scheduled_t', 'default', scheduled))
        missed.assert_called_once_with('t', scheduled.isoformat())


if __name__ == '__main__':
    unittest.main()


class WeekdayPresetTests(unittest.TestCase):

    def test_preset_dates_match_preview_and_scheduler_registration(self):
        from datetime import datetime, timezone
        from unittest.mock import MagicMock, patch
        from app.scheduler_main import _register_job
        from app.services.scheduled_task_service import preview_cron

        base = datetime(2026, 11, 20, 1, tzinfo=timezone.utc)  # 周五 09:00 北京时间
        for rule, expected in (("0 8 * * mon", [23, 30]), ("0 8 * * mon-fri", [23, 24])):
            with self.subTest(rule=rule), patch("datetime.datetime", wraps=datetime) as clock:
                clock.now.return_value = base
                preview = preview_cron(rule)["next_runs"]
                scheduler = MagicMock()
                scheduler.get_job.return_value = None
                _register_job(scheduler, {
                    "task_id": "calendar-test", "trigger_type": "cron", "cron_expression": rule,
                    "timezone": "Asia/Shanghai",
                })
                trigger = scheduler.add_job.call_args.kwargs["trigger"]
                first = trigger.get_next_fire_time(None, base)
                second = trigger.get_next_fire_time(first, first)
                self.assertEqual([first.day, second.day], expected)
                self.assertEqual(preview[:2], [value.isoformat() for value in (first, second)])
