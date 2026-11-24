"""Unit tests for scheduled task service."""
import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_SVC = "app.services.scheduled_task_service"


class _ConnCtx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        return False


class TestCronValidation(unittest.TestCase):

    def test_valid_cron(self):
        from app.services.scheduled_task_service import _validate_cron
        _validate_cron("0 8 * * *")  # should not raise

    def test_invalid_cron(self):
        from app.services.scheduled_task_service import _validate_cron
        with self.assertRaises(ValueError):
            _validate_cron("invalid cron")

    def test_cron_preview(self):
        from app.services.scheduled_task_service import preview_cron
        result = preview_cron("0 8 * * *")
        self.assertIn("next_runs", result)
        self.assertEqual(len(result["next_runs"]), 3)


class TestScheduledWorkerSettings(unittest.TestCase):

    @patch("app.services.sandbox_arq_utils.get_arq_redis_settings")
    def test_scheduled_worker_uses_redis_settings_object(self, mock_get_redis_settings):
        fake_settings = object()
        mock_get_redis_settings.return_value = fake_settings

        sys.modules.pop("app.scheduled_worker", None)
        module = importlib.import_module("app.scheduled_worker")

        self.assertIs(module.ScheduledWorkerSettings.redis_settings, fake_settings)


class TestConfigErrorDetection(unittest.TestCase):

    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_skill_missing(self, mock_policy):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"reason": "skill_not_found", "can_run": False}
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "skill_missing")

    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_skill_unpublished(self, mock_policy):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"reason": "not_published", "can_run": False}
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "skill_missing")

    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_skill_drift_requires_repair(self, mock_policy):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"reason": "drift_repair_required", "can_run": False}
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "skill_drift_repair_required")

    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_version_unavailable(self, mock_policy):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"reason": "install_required", "can_run": False}
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "version_unavailable")

    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_runtime_not_ready(self, mock_policy):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"reason": "runtime_not_ready", "can_run": False}
        result = _check_task_config(MagicMock(), {"skill_id": "s1", "user_id": "u1"})
        self.assertEqual(result, "runtime_not_ready")

    @patch(f"{_SVC}.fetch_one", return_value={"visible": 1})
    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_healthy_text_version(self, mock_policy, _visible):
        from app.services.scheduled_task_service import _check_task_config
        mock_policy.return_value = {"can_run": True, "version": {"skill_id": "s1", "runtime_mode": "default"}}
        self.assertIsNone(_check_task_config(MagicMock(), {"skill_id": "s1", "user_id": "u1"}))

    @patch(f"{_SVC}.fetch_one", return_value={"visible": 1})
    @patch(f"{_SVC}.resolve_runtime_policy")
    def test_typed_workflow_checks_the_value_that_the_start_node_receives(self, policy, _visible):
        from app.services.scheduled_task_service import _check_task_config
        workflow = {"format": "general_workflow_v2", "nodes": [{"type": "start_input", "id": "start",
                    "config": {"fields": [{"key": "text", "type": "text", "required": True}]}}]}
        policy.return_value = {"can_run": True, "version": {
            "skill_id": "s1", "runtime_mode": "workflow", "compiled_dsl_json": json.dumps(workflow),
        }}
        for value, expected in [
            ("固定要求", None), ('{"text":"固定要求"}', None), ('{"other":"固定要求"}', "scheduled_input_required"),
            ('{"text":1}', "scheduled_input_invalid"), ("  ", "scheduled_input_required"),
        ]:
            with self.subTest(value=value):
                self.assertEqual(_check_task_config(MagicMock(), {"skill_id": "s1", "input_text": value}), expected)


class TestLeaseManagement(unittest.TestCase):

    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    def test_acquire_lease_success(self, mock_fetch, mock_exec):
        from app.services.scheduled_task_service import _try_acquire_lease
        mock_conn = MagicMock()
        mock_fetch.return_value = {
            "task_id": "t1",
            "overlap_policy": "skip",
            "current_run_id": None,
        }
        result = _try_acquire_lease(mock_conn, "t1", "run-1")
        self.assertTrue(result)
        # Should have written the lease
        mock_exec.assert_called_once()
        args = mock_exec.call_args[0]
        self.assertIn("current_run_id", args[1])
        mock_conn.commit.assert_called_once()

    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    def test_acquire_lease_skip_when_held(self, mock_fetch, mock_exec):
        from app.services.scheduled_task_service import _try_acquire_lease
        mock_conn = MagicMock()
        # current_run_id non-null → skip (regardless of general_runs status)
        mock_fetch.return_value = {
            "task_id": "t1", "overlap_policy": "skip", "current_run_id": "old-run",
        }
        result = _try_acquire_lease(mock_conn, "t1", "run-2")
        self.assertFalse(result)
        mock_exec.assert_not_called()

    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    def test_acquire_lease_allow_policy(self, mock_fetch, mock_exec):
        from app.services.scheduled_task_service import _try_acquire_lease
        mock_conn = MagicMock()
        mock_fetch.return_value = {
            "task_id": "t1",
            "overlap_policy": "allow",
            "current_run_id": "old-run",
        }
        result = _try_acquire_lease(mock_conn, "t1", "run-4")
        self.assertTrue(result)

    @patch(f"{_SVC}.execute")
    def test_release_lease(self, mock_exec):
        from app.services.scheduled_task_service import release_lease
        mock_conn = MagicMock()
        release_lease(mock_conn, "t1", "run-1", "success")
        mock_exec.assert_called_once()
        sql = mock_exec.call_args[0][1]
        self.assertIn("current_run_id = NULL", sql)
        self.assertIn("last_run_id", sql)
        mock_conn.commit.assert_called_once()

    @patch(f"{_SVC}.execute")
    def test_release_lease_failure_increments(self, mock_exec):
        from app.services.scheduled_task_service import release_lease
        mock_conn = MagicMock()
        release_lease(mock_conn, "t1", "run-1", "failed")
        args = mock_exec.call_args[0][2]
        # failed_incr should be 1
        self.assertIn(1, args)


class TestOwnershipCheck(unittest.TestCase):

    @patch(f"{_SVC}.fetch_one")
    def test_require_owner_success(self, mock_fetch):
        from app.services.scheduled_task_service import _require_owner
        mock_fetch.return_value = {"task_id": "t1", "user_id": "user1"}
        result = _require_owner(MagicMock(), "t1", "user1")
        self.assertEqual(result["task_id"], "t1")

    @patch(f"{_SVC}.fetch_one")
    def test_require_owner_not_found(self, mock_fetch):
        from app.services.scheduled_task_service import _require_owner
        mock_fetch.return_value = None
        with self.assertRaises(ValueError):
            _require_owner(MagicMock(), "t1", "user1")

    @patch(f"{_SVC}.fetch_one")
    def test_require_owner_wrong_user(self, mock_fetch):
        from app.services.scheduled_task_service import _require_owner
        mock_fetch.return_value = {"task_id": "t1", "user_id": "user2"}
        with self.assertRaises(PermissionError):
            _require_owner(MagicMock(), "t1", "user1")


class TestSelectableSkills(unittest.TestCase):

    @patch(f"{_SVC}.batch_resolve_runtime_policies")
    @patch(f"{_SVC}.fetch_all")
    def test_shared_catalog_uses_the_resolved_versions_once(self, rows, policy):
        from app.services.scheduled_task_service import list_selectable_skills
        rows.return_value = [{"skill_id": skill, "skill_name": skill} for skill in ("text", "record", "broken")]
        policy.return_value = {
            "text": {"can_run": True, "version": {"skill_version_id": "v-text", "skill_id": "text",
                     "launch_contract_json": {"requires_upload": False, "accepts_file_types": ["pdf"]}}},
            "record": {"can_run": True, "version": {"skill_id": "record", "input_schema_json": {
                       "fields": [{"type": "encounter", "required": False}]}}},
            "broken": {"can_run": False, "reason": "no_published_version"},
        }
        items = list_selectable_skills(MagicMock(), "member")
        self.assertEqual([(i["skill_id"], i["skill_version_id"]) for i in items], [("text", "v-text")])
        self.assertIn("'shared'", rows.call_args.args[1])
        policy.assert_called_once()

    def test_sandbox_settings_support_code_block_but_not_plain_workflow(self):
        from app.services.scheduled_task_service import _supports_sandbox_settings

        self.assertTrue(_supports_sandbox_settings({"runtime_mode": "deep_agent", "execution_protocol": "code_block_v1"}))
        self.assertFalse(_supports_sandbox_settings({"runtime_mode": "workflow", "execution_protocol": "code_block_v1"}))

    def test_input_contract_checks_saved_declarations_and_raw_workflow_start(self):
        from app.services.scheduled_task_service import _scheduled_text_contract
        for fields in ([], [{"type": "unknown", "key": "x", "required": True}],
                       [{"type": "text", "key": "x", "required": True}] * 2):
            workflow = {"format": "general_workflow_v2", "nodes": [
                {"type": "start_input", "id": "start", "config": {"fields": fields}}]}
            self.assertEqual(_scheduled_text_contract({"runtime_mode": "workflow", "compiled_dsl_json": workflow})[0],
                             "scheduled_input_unsupported")
        for version in (
            {"authoring_meta_json": {"table_batch_intent": {"kind": "batch"}}},
            {"authoring_meta_json": {"document_batch_entry": {"kind": "batch"}}},
            {"launch_contract_json": {"requires_upload": True}},
            {"input_schema_json": {"fields": [{"type": "text", "decision_input": "answer"}]}},
        ):
            self.assertEqual(_scheduled_text_contract(version)[0], "scheduled_input_unsupported")
        for fmt, node_type, expected in (("general_workflow_v1", "start_input", (None, True, "text")),
                                         ("workflow_v1", "start", (None, False, None))):
            definition = {"format": fmt, "nodes": [{"type": node_type, "id": "start"}], "frozen_versions": {}}
            self.assertEqual(_scheduled_text_contract({"runtime_mode": "workflow", "compiled_dsl_json": definition}), expected)


class TestCreateValidation(unittest.TestCase):

    @patch(f"{_SVC}._publish_crud_event")
    @patch(f"{_SVC}.get_scheduled_task_raw")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_settings")
    def test_max_tasks_exceeded(self, mock_settings, mock_fetch, mock_exec, mock_get, mock_pub):
        from app.services.scheduled_task_service import create_scheduled_task
        mock_settings.return_value = MagicMock(
            scheduler_max_tasks_per_user=2,
            scheduler_min_interval_seconds=300,
        )
        mock_fetch.return_value = {"cnt": 2}  # already at limit
        mock_conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            create_scheduled_task(mock_conn, "user1", task_name="test", skill_id="s1",
                                  trigger_type="cron", cron_expression="0 8 * * *")
        self.assertIn("最多", str(ctx.exception))

    @patch(f"{_SVC}._publish_crud_event")
    @patch(f"{_SVC}.get_scheduled_task_raw")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_settings")
    def test_interval_too_short(self, mock_settings, mock_fetch, mock_exec, mock_get, mock_pub):
        from app.services.scheduled_task_service import create_scheduled_task
        mock_settings.return_value = MagicMock(
            scheduler_max_tasks_per_user=10,
            scheduler_min_interval_seconds=300,
        )
        mock_fetch.return_value = {"cnt": 0}
        mock_conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            create_scheduled_task(mock_conn, "user1", task_name="test", skill_id="s1",
                                  trigger_type="interval", interval_seconds=60)
        self.assertIn("最小执行间隔", str(ctx.exception))

    def test_missing_cron_expression(self):
        from app.services.scheduled_task_service import create_scheduled_task
        with self.assertRaises(ValueError):
            create_scheduled_task(MagicMock(), "user1", task_name="test", skill_id="s1",
                                  trigger_type="cron", cron_expression=None)


class TestUpdateValidation(unittest.TestCase):

    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_settings")
    def test_update_rejects_trigger_without_required_schedule(self, mock_settings, mock_fetch):
        from app.services.scheduled_task_service import update_scheduled_task
        mock_settings.return_value = MagicMock(scheduler_min_interval_seconds=300)
        mock_fetch.return_value = {
            "task_id": "t1",
            "user_id": "user1",
            "trigger_type": "cron",
            "cron_expression": "0 8 * * *",
            "interval_seconds": None,
        }
        with self.assertRaises(ValueError):
            update_scheduled_task(MagicMock(), "t1", "user1", trigger_type="interval")


class TestRunSkillSync(unittest.TestCase):

    @patch("app.services.general_task_service._execute_default")
    @patch("app.services.general_task_service._build_skill_runtime_tools")
    @patch("app.services.general_task_service._build_file_role_context")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_run_skill_sync_reuses_existing_run_id(
        self, mock_execute, mock_fetch, mock_frc, mock_tools, mock_execute_default
    ):
        from app.services.general_task_service import run_skill_sync

        mock_fetch.return_value = {"run_id": "run-1"}
        mock_frc.return_value = {"system": "", "data": ""}
        mock_tools.return_value = ({}, {}, [])
        mock_execute_default.return_value = {"output": "ok", "trace": [], "artifacts": []}

        conn = MagicMock()
        result = run_skill_sync(
            conn,
            skill_id="skill-1",
            version={"skill_version_id": "ver-1", "runtime_mode": "default"},
            input_text="hello",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            user_id="user-1",
            run_id_override="run-1",
            scheduled_task_id="task-1",
            options_override={"retry_attempt": 1},
        )

        self.assertEqual(result["run_id"], "run-1")
        first_sql = mock_execute.call_args_list[0][0][1]
        self.assertIn("UPDATE general_runs", first_sql)
        self.assertTrue(any("scheduled_task_id" in call[0][1] for call in mock_execute.call_args_list))
        conn.commit.assert_called()


class TestScheduledWorker(unittest.TestCase):

    def test_each_attempt_executes_the_version_that_passed_admission(self):
        from app import scheduled_worker as worker
        from app.services import general_task_service, scheduled_task_service, skill_runtime_policy

        task = {"task_id": "task", "user_id": "owner", "skill_id": "skill", "is_active": True}
        text_versions = [{"skill_id": "skill", "skill_version_id": version, "runtime_mode": "default"}
                         for version in ("text-v1", "text-v2")]
        material = {"skill_id": "skill", "skill_version_id": "material-v3", "runtime_mode": "default",
                    "input_schema_json": {"fields": [{"type": "encounter"}]}}
        connection = MagicMock()
        with (
            patch.object(worker, "get_conn", side_effect=lambda: _ConnCtx(connection)),
            patch.object(scheduled_task_service, "get_scheduled_task_raw",
                         side_effect=[{**task, "current_run_id": f"run-{i}"} for i in (1, 2)]),
            patch.object(scheduled_task_service, "fetch_one", return_value={"visible": 1}),
            patch.object(scheduled_task_service, "resolve_runtime_policy",
                         side_effect=[{"can_run": True, "version": version} for version in text_versions]),
            patch.object(skill_runtime_policy, "resolve_runtime_policy",
                         return_value={"can_run": True, "version": material}),
            patch.object(general_task_service, "run_skill_sync", side_effect=lambda *args, **kwargs: {}) as run,
            patch.object(worker, "_sync_lease_and_stamp"),
            patch.object(scheduled_task_service, "release_lease"),
            patch.object(worker, "_notify_if_needed"),
        ):
            worker._execute_sync("task", "run-1", 0)
            worker._execute_sync("task", "run-2", 0)
        self.assertEqual([call.kwargs["version"]["skill_version_id"] for call in run.call_args_list],
                         ["text-v1", "text-v2"])

    def test_denied_retry_writes_terminal_state_before_releasing_and_notifying(self):
        from app import scheduled_worker as worker
        from app.services import scheduled_task_service as service

        connection = MagicMock()
        actions = MagicMock()
        actions.mark_failed.return_value = True
        task = {"task_id": "task", "user_id": "owner", "skill_id": "skill", "is_active": True,
                "current_run_id": "retry", "trigger_type": "interval"}
        with (
            patch.object(worker, "get_conn", side_effect=lambda: _ConnCtx(connection)),
            patch.object(service, "get_scheduled_task_raw", return_value=task),
            patch.object(service, "resolve_runtime_policy", return_value={"can_run": False, "reason": "archived"}),
            patch.object(worker, "_run_skill") as run,
            patch.object(worker, "_update_run_failed", actions.mark_failed),
            patch.object(service, "release_lease", actions.release_lease),
            patch.object(worker, "_notify_if_needed", actions.notify),
        ):
            worker._execute_sync("task", "retry", 1)
        run.assert_not_called()
        reason = "这个能力已下线，请另选一个能力。"
        self.assertEqual(actions.mock_calls, [
            call.mark_failed(connection, "retry", reason, commit=False, queued_only=True),
            call.release_lease(connection, "task", "retry", "failed"),
            call.notify(task, {"status": "failed", "error": reason}),
        ])

    def test_workflow_text_field_receives_same_value_on_first_and_later_runs(self):
        from app import scheduled_worker as worker
        from app.services import general_task_service, scheduled_task_service, skill_runtime_policy
        from app.services.general_workflow_runtime import _coerce_start_inputs
        from app.services.general_workflow_v2_executors import exec_start_input

        field = {"key": "text", "type": "text", "required": True}
        input_text = '{"text":"固定要求"}'
        for workflow_format, options in (("general_workflow_v1", "data"), ("general_workflow_v2", "config")):
            with self.subTest(workflow_format=workflow_format):
                start = {"type": "start_input", "id": "start", options: {"fields": [field]}}
                version = {
                    "skill_id": "skill", "skill_version_id": "text-v1", "runtime_mode": "workflow",
                    "compiled_dsl_json": {"format": workflow_format, "nodes": [start], "frozen_versions": {}},
                }
                decision = {"can_run": True, "version": version}
                task = {"task_id": "task", "user_id": "owner", "skill_id": "skill", "is_active": True,
                        "input_text": input_text, "current_run_id": "first"}
                connection = MagicMock()
                with (
                    patch.object(worker, "get_conn", side_effect=lambda: _ConnCtx(connection)),
                    patch.object(scheduled_task_service, "get_scheduled_task_raw",
                                 side_effect=[task, {**task, "current_run_id": "second", "last_run_id": "first"}]),
                    patch.object(scheduled_task_service, "fetch_one", return_value={"visible": 1}),
                    patch.object(scheduled_task_service, "resolve_runtime_policy", return_value=decision),
                    patch.object(skill_runtime_policy, "resolve_runtime_policy", return_value=decision),
                    patch.object(worker, "fetch_one", return_value={"output": "上次输出"}),
                    patch.object(general_task_service, "run_skill_sync", side_effect=lambda *args, **kwargs: {}) as run,
                    patch.object(worker, "_sync_lease_and_stamp"),
                    patch.object(scheduled_task_service, "release_lease"),
                    patch.object(worker, "_notify_if_needed"),
                ):
                    worker._execute_sync("task", "first", 0)
                    worker._execute_sync("task", "second", 0)
                actual = [call.kwargs["input_text"] for call in run.call_args_list]
                if options == "data":
                    values = [_coerce_start_inputs([field], input_text=value, workflow_inputs=None,
                                                   runtime_file_ids=[])["text"] for value in actual]
                else:
                    values = [exec_start_input(MagicMock(workflow_inputs=None, input_text=value, runtime_file_ids=[]),
                                               start, MagicMock()).outputs["text"].value for value in actual]
                self.assertEqual(values, ["固定要求", "固定要求"])
                self.assertEqual(actual, [input_text, input_text])

    @patch("app.services.scheduled_task_service.release_lease")
    @patch("app.scheduled_worker.execute")
    @patch("app.scheduled_worker.get_conn")
    @patch("app.services.scheduled_task_service.get_scheduled_task_raw")
    def test_paused_task_clears_lease_without_failure(
        self, mock_get_task, mock_get_conn, mock_execute, mock_release_lease
    ):
        from app.scheduled_worker import _execute_sync

        conn = MagicMock()
        mock_get_conn.side_effect = lambda: _ConnCtx(conn)
        mock_get_task.return_value = {
            "task_id": "task-1",
            "user_id": "user-1",
            "is_active": False,
            "current_run_id": "run-1",
        }

        _execute_sync("task-1", "run-1", 0)

        mock_execute.assert_called_once()
        mock_release_lease.assert_not_called()
        conn.commit.assert_called_once()

    @patch("app.services.scheduled_task_service.release_lease")
    @patch("app.scheduled_worker._notify_if_needed")
    @patch("app.scheduled_worker._enqueue_retry", new_callable=AsyncMock)
    @patch("app.scheduled_worker._update_run_failed")
    @patch("app.scheduled_worker._update_run_retry")
    @patch("app.scheduled_worker._sync_lease_and_stamp")
    @patch("app.scheduled_worker._run_skill", side_effect=ValueError("SERVICE_UNAVAILABLE"))
    @patch("app.scheduled_worker.execute")
    @patch("app.scheduled_worker.get_conn")
    @patch("app.services.scheduled_task_service.resolve_scheduled_task_version")
    @patch("app.services.scheduled_task_service.get_scheduled_task_raw")
    def test_maintenance_window_clears_lease_without_retry_or_failure(
        self,
        mock_get_task,
        mock_resolve_version,
        mock_get_conn,
        mock_execute,
        _mock_run_skill,
        mock_sync,
        mock_update_retry,
        mock_update_failed,
        mock_enqueue_retry,
        mock_notify,
        mock_release_lease,
    ):
        from app.scheduled_worker import _execute_sync

        conn = MagicMock()
        mock_get_conn.side_effect = lambda: _ConnCtx(conn)
        mock_get_task.return_value = {
            "task_id": "task-1",
            "user_id": "user-1",
            "is_active": True,
            "current_run_id": "run-1",
            "max_retries": 1,
            "retry_delay_seconds": 30,
        }
        mock_resolve_version.return_value = ({"skill_version_id": "text-v1"}, None)

        _execute_sync("task-1", "run-1", 0)

        mock_execute.assert_called_once()
        executed_sql = mock_execute.call_args.args[1]
        self.assertIn("last_skip_at", executed_sql)
        self.assertIn("last_skip_reason", executed_sql)
        mock_sync.assert_not_called()
        mock_update_retry.assert_not_called()
        mock_update_failed.assert_not_called()
        mock_enqueue_retry.assert_not_awaited()
        mock_release_lease.assert_not_called()
        mock_notify.assert_not_called()
        conn.commit.assert_called_once()

    @patch("app.services.scheduled_task_service.release_lease")
    @patch("app.scheduled_worker._notify_if_needed")
    @patch("app.scheduled_worker._enqueue_retry", new_callable=AsyncMock)
    @patch("app.scheduled_worker._update_run_retry")
    @patch("app.scheduled_worker._sync_lease_and_stamp")
    @patch("app.scheduled_worker._run_skill")
    @patch("app.scheduled_worker.get_conn")
    @patch("app.services.scheduled_task_service.resolve_scheduled_task_version")
    @patch("app.services.scheduled_task_service.get_scheduled_task_raw")
    def test_retry_marks_same_run_as_queued(
        self,
        mock_get_task,
        mock_resolve_version,
        mock_get_conn,
        mock_run_skill,
        mock_sync,
        mock_update_retry,
        mock_enqueue_retry,
        mock_notify,
        mock_release_lease,
    ):
        from app.scheduled_worker import _execute_sync

        conn = MagicMock()
        mock_get_conn.side_effect = lambda: _ConnCtx(conn)
        mock_get_task.return_value = {
            "task_id": "task-1",
            "user_id": "user-1",
            "is_active": True,
            "current_run_id": "run-1",
            "max_retries": 1,
            "retry_delay_seconds": 30,
        }
        mock_resolve_version.return_value = ({"skill_version_id": "text-v1"}, None)
        mock_run_skill.side_effect = RuntimeError("boom")

        _execute_sync("task-1", "run-1", 0)

        mock_sync.assert_called_once_with(conn, "task-1", "run-1", "run-1")
        mock_update_retry.assert_called_once_with(conn, "run-1", 1, "boom")
        mock_enqueue_retry.assert_awaited_once_with("task-1", "run-1", 1, 30)
        mock_release_lease.assert_not_called()
        mock_notify.assert_not_called()


class TestRetryAttemptParsing(unittest.TestCase):

    def test_parse_retry_from_options(self):
        from app.services.scheduled_task_service import _get_retry_attempt
        run = {"options_json": json.dumps({"retry_attempt": 2})}
        self.assertEqual(_get_retry_attempt(run), 2)

    def test_parse_retry_missing(self):
        from app.services.scheduled_task_service import _get_retry_attempt
        self.assertEqual(_get_retry_attempt({}), 0)
        self.assertEqual(_get_retry_attempt({"options_json": None}), 0)
        self.assertEqual(_get_retry_attempt({"options_json": "invalid"}), 0)


class TestScheduledTaskDetail(unittest.TestCase):

    @patch(f"{_SVC}.fetch_all")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.resolve_scheduled_task_version")
    @patch(f"{_SVC}._require_owner")
    def test_detail_includes_recent_run_runtime_mode(
        self,
        mock_require_owner,
        mock_check_config,
        mock_fetch_one,
        mock_fetch_all,
    ):
        from app.services.scheduled_task_service import get_scheduled_task_detail

        mock_conn = MagicMock()
        mock_require_owner.return_value = {
            "task_id": "task-1",
            "skill_id": "skill-1",
            "user_id": "user-1",
            "last_skip_at": "2026-04-16T10:00:00Z",
            "last_skip_reason": "maintenance_window",
        }
        mock_check_config.return_value = (None, None)
        mock_fetch_one.return_value = {"skill_name": "Workflow Skill"}
        mock_fetch_all.return_value = [
            {
                "run_id": "run-1",
                "status": "success",
                "runtime_mode": "workflow",
                "started_at": "2026-03-30T10:00:00Z",
                "duration_ms": 3200,
                "output": "workflow output",
                "error_text": None,
                "error_stage": None,
                "options_json": json.dumps({"retry_attempt": 1}),
            }
        ]

        result = get_scheduled_task_detail(mock_conn, "task-1", "user-1")

        recent_runs_sql = mock_fetch_all.call_args.args[1]
        recent_runs_params = mock_fetch_all.call_args.args[2]
        self.assertIn("FROM skill_runs_view srv", recent_runs_sql)
        self.assertIn("srv.run_purpose IN ('production_review', 'scheduled_task')", recent_runs_sql)
        self.assertIn("srv.scheduled_task_id = %s", recent_runs_sql)
        self.assertIn("srv.runner_scope = 'general'", recent_runs_sql)
        self.assertIn("gr.external_run_id IS NULL", recent_runs_sql)
        self.assertLess(recent_runs_sql.index("gr.archived_at IS NOT NULL"), recent_runs_sql.index("LIMIT 20"))
        self.assertEqual(recent_runs_params, ("task-1", False))
        self.assertEqual(result["skill_name"], "Workflow Skill")
        self.assertIsNone(result["config_error_reason"])
        self.assertEqual(result["last_skip_reason"], "maintenance_window")
        self.assertEqual(result["last_skip_at"], "2026-04-16T10:00:00Z")
        self.assertEqual(result["recent_runs"][0]["runtime_mode"], "workflow")
        self.assertEqual(result["recent_runs"][0]["output_preview"], "workflow output")
        self.assertEqual(result["recent_runs"][0]["retry_attempt"], 1)


if __name__ == "__main__":
    unittest.main()
