"""Unit tests for scheduled task service."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_SVC = "app.services.scheduled_task_service"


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


class TestConfigErrorDetection(unittest.TestCase):

    @patch(f"{_SVC}.fetch_one")
    def test_skill_missing(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.return_value = None  # skill not found
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "skill_missing")

    @patch(f"{_SVC}.fetch_one")
    def test_skill_unpublished(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.side_effect = [
            {"skill_id": "s1", "status": "draft"},  # skill exists but not published
        ]
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "skill_missing")

    @patch(f"{_SVC}.fetch_one")
    def test_version_unavailable(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.side_effect = [
            {"skill_id": "s1", "status": "published"},  # skill ok
            None,  # no published version
        ]
        result = _check_task_config(MagicMock(), {"skill_id": "s1"})
        self.assertEqual(result, "version_unavailable")

    @patch(f"{_SVC}.fetch_one")
    def test_runtime_not_ready(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.side_effect = [
            {"skill_id": "s1", "status": "published"},  # skill
            {"installed_version_id": None, "pin_version": False},  # install
            {"runtime_mode": "deep_agent", "runtime_status": "pending"},  # version
        ]
        result = _check_task_config(MagicMock(), {"skill_id": "s1", "user_id": "u1"})
        self.assertEqual(result, "runtime_not_ready")

    @patch(f"{_SVC}.fetch_one")
    def test_healthy(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.side_effect = [
            {"skill_id": "s1", "status": "published"},
            {"installed_version_id": None, "pin_version": False},
            {"runtime_mode": "default", "runtime_status": None},
        ]
        result = _check_task_config(MagicMock(), {"skill_id": "s1", "user_id": "u1"})
        self.assertIsNone(result)

    @patch(f"{_SVC}.fetch_one")
    def test_deep_agent_ready(self, mock_fetch):
        from app.services.scheduled_task_service import _check_task_config
        mock_fetch.side_effect = [
            {"skill_id": "s1", "status": "published"},
            {"installed_version_id": None, "pin_version": False},
            {"runtime_mode": "deep_agent", "runtime_status": "ready"},
        ]
        result = _check_task_config(MagicMock(), {"skill_id": "s1", "user_id": "u1"})
        self.assertIsNone(result)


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
    def test_acquire_lease_skip_when_running(self, mock_fetch, mock_exec):
        from app.services.scheduled_task_service import _try_acquire_lease
        mock_conn = MagicMock()
        mock_fetch.side_effect = [
            {"task_id": "t1", "overlap_policy": "skip", "current_run_id": "old-run"},
            {"status": "running"},  # previous run still active
        ]
        result = _try_acquire_lease(mock_conn, "t1", "run-2")
        self.assertFalse(result)
        mock_exec.assert_not_called()

    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    def test_acquire_lease_reuse_after_completed(self, mock_fetch, mock_exec):
        from app.services.scheduled_task_service import _try_acquire_lease
        mock_conn = MagicMock()
        mock_fetch.side_effect = [
            {"task_id": "t1", "overlap_policy": "skip", "current_run_id": "old-run"},
            {"status": "success"},  # previous run completed
        ]
        result = _try_acquire_lease(mock_conn, "t1", "run-3")
        self.assertTrue(result)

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


if __name__ == "__main__":
    unittest.main()
