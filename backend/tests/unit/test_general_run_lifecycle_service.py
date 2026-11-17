"""Unit tests for general_run_lifecycle_service.

mark_run_terminal: mock DB helpers, verify idempotent semantics.
run_heartbeat: real asyncio loop, mocked UPDATE, verify task is
cancelled cleanly on context exit (including exception paths).
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestMarkRunTerminal(unittest.TestCase):
    def setUp(self):
        from app.services import general_run_lifecycle_service
        self.module = general_run_lifecycle_service
        self.mark = general_run_lifecycle_service.mark_run_terminal

    def _patch_db(self, fetch_one_return):
        """Patch get_conn + fetch_one + append_general_run_event. Returns the mocks."""
        fake_conn = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = fake_conn
        cm.__exit__.return_value = None

        get_conn_patch = patch.object(self.module, "get_conn", return_value=cm)
        fetch_one_patch = patch.object(
            self.module, "fetch_one", return_value=fetch_one_return
        )
        event_patch = patch.object(self.module, "append_general_run_event")

        return get_conn_patch, fetch_one_patch, event_patch, fake_conn

    def test_winner_updates_db_and_appends_event(self):
        """First writer: UPDATE returns row → changed=True → event appended."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p as event_mock:
            changed = self.mark("r1", "failed", error_text="boom")

        self.assertTrue(changed)
        # fetch_one called once with UPDATE ... RETURNING run_id
        self.assertEqual(fetch_one_mock.call_count, 1)
        sql = fetch_one_mock.call_args.args[1]
        self.assertIn("UPDATE general_runs", sql)
        self.assertIn("WHERE run_id = %s AND status = 'running'", sql)
        self.assertIn("RETURNING run_id", sql)
        # Event appended with matching status
        event_mock.assert_called_once()
        kwargs = event_mock.call_args.kwargs
        self.assertEqual(kwargs["event_type"], "run_progress")
        self.assertEqual(kwargs["status"], "failed")
        self.assertEqual(kwargs["detail"], "boom")

    def test_loser_noop(self):
        """Second writer: UPDATE matches 0 rows (already terminal) → changed=False, no event."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db(None)
        with get_conn_p, fetch_one_p, event_p as event_mock:
            changed = self.mark("r1", "failed")
        self.assertFalse(changed)
        event_mock.assert_not_called()

    def test_empty_run_id_returns_false(self):
        """Defensive: empty/None run_id short-circuits without DB call."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "x"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p as event_mock:
            self.assertFalse(self.mark("", "failed"))
            self.assertFalse(self.mark(None, "failed"))  # type: ignore[arg-type]
        fetch_one_mock.assert_not_called()
        event_mock.assert_not_called()

    def test_cancelled_status_uses_chinese_label(self):
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p, event_p as event_mock:
            self.mark("r1", "cancelled", error_text="user_stop")
        kwargs = event_mock.call_args.kwargs
        self.assertEqual(kwargs["status"], "cancelled")
        self.assertEqual(kwargs["label"], "已取消")

    def test_event_append_failure_does_not_mask_winner(self):
        """If event append raises, mark_run_terminal still returns True (DB updated)."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p, event_p as event_mock:
            event_mock.side_effect = RuntimeError("event table locked")
            changed = self.mark("r1", "failed")
        self.assertTrue(changed)  # Winner status preserved; event loss is best-effort

    def test_update_and_event_use_separate_connections(self):
        """The UPDATE and event INSERT must run in separate `with get_conn()`
        blocks (separate transactions). Otherwise a real psycopg error during
        append would leave the txn aborted; the UPDATE's commit would silently
        fail and the terminal state would be lost. This test asserts get_conn
        is entered exactly twice for a winning mark — once per logical txn.
        """
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p as get_conn_mock, fetch_one_p, event_p:
            self.mark("r1", "cancelled", error_text="user_stop")
        # MagicMock with return_value=cm: each get_conn() call returns the
        # same CM. Calling get_conn twice means we entered/exited it twice.
        # Inspect __enter__ rather than the call_count of get_conn itself
        # since the CM is the same instance.
        cm = get_conn_mock.return_value
        self.assertEqual(cm.__enter__.call_count, 2)
        self.assertEqual(cm.__exit__.call_count, 2)

    def test_loser_does_not_open_event_connection(self):
        """If the UPDATE matched zero rows we never even open a connection
        for the event append — keeps the no-op cheap and avoids any chance
        of writing a stale event."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db(None)
        with get_conn_p as get_conn_mock, fetch_one_p, event_p:
            self.mark("r1", "failed")
        cm = get_conn_mock.return_value
        # Only the UPDATE conn was acquired.
        self.assertEqual(cm.__enter__.call_count, 1)

    def test_sql_uses_coalesce_on_ended_at(self):
        """ended_at should use COALESCE — don't clobber if already set."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p:
            self.mark("r1", "failed")
        sql = fetch_one_mock.call_args.args[1]
        self.assertIn("ended_at = COALESCE(ended_at,", sql)


class TestRunHeartbeat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.services import general_run_lifecycle_service
        self.module = general_run_lifecycle_service

    async def test_beat_called_at_least_once(self):
        """Normal path: enter context, sleep past one interval, exit — UPDATE called."""
        calls = []

        def fake_update(run_id):
            calls.append(run_id)

        with patch.object(self.module, "_update_heartbeat_sync", side_effect=fake_update):
            async with self.module.run_heartbeat("r1", interval_s=0.01):
                await asyncio.sleep(0.05)
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(calls[0], "r1")

    async def test_task_cancelled_on_normal_exit(self):
        """After context exits, the heartbeat task is done (cancelled, not leaking)."""
        with patch.object(self.module, "_update_heartbeat_sync"):
            async with self.module.run_heartbeat("r1", interval_s=0.01):
                await asyncio.sleep(0.02)
            # Any remaining tasks in the running loop besides this test?
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            # Give the canceller a tick to finalize
            await asyncio.sleep(0)
            self.assertTrue(all(t.done() for t in pending))

    async def test_task_cancelled_on_exception_exit(self):
        """Exception inside context: finally still cancels heartbeat task."""
        with patch.object(self.module, "_update_heartbeat_sync"):
            with self.assertRaises(RuntimeError):
                async with self.module.run_heartbeat("r1", interval_s=0.01):
                    await asyncio.sleep(0.01)
                    raise RuntimeError("boom")
            # Context-manager finally must have cancelled the beat task
            await asyncio.sleep(0)
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            self.assertTrue(all(t.done() for t in pending))

    async def test_update_exception_does_not_break_loop(self):
        """If a single UPDATE raises, loop logs and continues — not a fatal."""
        call_count = [0]

        def flaky(run_id):
            call_count[0] += 1
            if call_count[0] == 1:
                raise ConnectionError("db blip")

        with patch.object(self.module, "_update_heartbeat_sync", side_effect=flaky):
            async with self.module.run_heartbeat("r1", interval_s=0.01):
                await asyncio.sleep(0.05)
        self.assertGreaterEqual(call_count[0], 2)  # kept going after first failure

    async def test_empty_run_id_yields_without_task(self):
        """Empty run_id is a no-op wrapper — don't spin up a heartbeat task."""
        with patch.object(self.module, "_update_heartbeat_sync") as update_mock:
            async with self.module.run_heartbeat("", interval_s=0.01):
                await asyncio.sleep(0.02)
            update_mock.assert_not_called()


class TestRunHeartbeatSync(unittest.TestCase):
    def setUp(self):
        from app.services import general_run_lifecycle_service
        self.module = general_run_lifecycle_service

    def test_sync_beat_fires_and_stops(self):
        """Thread fires at least once and stops on context exit."""
        import time as _time
        calls = []

        def fake(run_id):
            calls.append(run_id)

        with patch.object(self.module, "_update_heartbeat_sync", side_effect=fake):
            with self.module.run_heartbeat_sync("r1", interval_s=0.01):
                _time.sleep(0.03)
        self.assertGreaterEqual(len(calls), 1)

    def test_sync_empty_run_id_is_noop(self):
        with patch.object(self.module, "_update_heartbeat_sync") as update_mock:
            with self.module.run_heartbeat_sync("", interval_s=0.01):
                pass
            update_mock.assert_not_called()

    def test_sync_exception_does_not_break_loop(self):
        import time as _time
        call_count = [0]

        def flaky(run_id):
            call_count[0] += 1
            if call_count[0] == 1:
                raise ConnectionError("db blip")

        with patch.object(self.module, "_update_heartbeat_sync", side_effect=flaky):
            with self.module.run_heartbeat_sync("r1", interval_s=0.01):
                _time.sleep(0.03)
        self.assertGreaterEqual(call_count[0], 2)


class TestCancelCascade(unittest.TestCase):
    def setUp(self):
        from app.services import general_run_lifecycle_service
        self.module = general_run_lifecycle_service

    def test_request_cancel_cascade_updates_descendants_and_force_closes_labels(self):
        conn = MagicMock()
        rows = [{"run_id": "parent"}, {"run_id": "child"}]

        with patch.object(self.module, "fetch_all", return_value=rows), \
             patch.object(self.module, "request_cancel_intent") as intent_mock, \
             patch.object(self.module, "append_general_run_event") as event_mock, \
             patch.object(
                 self.module,
                 "force_close_labeled_sandboxes",
                 return_value=[
                     {
                         "run_id": "child",
                         "container_id": "container-1",
                         "status": "removed",
                         "reason": "user_cancel",
                     }
                 ],
             ) as close_mock:
            result = self.module.request_cancel_cascade(
                conn,
                "parent",
                reason="user_cancel",
                force_close=True,
            )

        self.assertEqual(result["run_ids"], ["parent", "child"])
        self.assertEqual(intent_mock.call_count, 2)
        intent_mock.assert_any_call(conn, "parent", source="user")
        intent_mock.assert_any_call(conn, "child", source="user")
        close_mock.assert_called_once_with(["parent", "child"], reason="user_cancel")
        self.assertGreaterEqual(event_mock.call_count, 3)

    def test_request_cancel_cascade_can_commit_before_force_close(self):
        conn = MagicMock()
        rows = [{"run_id": "parent"}, {"run_id": "child"}]

        with patch.object(self.module, "fetch_all", return_value=rows), \
             patch.object(self.module, "request_cancel_intent") as intent_mock, \
             patch.object(self.module, "append_general_run_event"), \
             patch.object(self.module, "force_close_labeled_sandboxes") as close_mock:
            result = self.module.request_cancel_cascade(
                conn,
                "parent",
                reason="timeout",
                force_close=False,
            )

        self.assertEqual(result["run_ids"], ["parent", "child"])
        self.assertEqual(result["docker_results"], [])
        self.assertEqual(intent_mock.call_count, 2)
        intent_mock.assert_any_call(conn, "parent", source="unknown")
        intent_mock.assert_any_call(conn, "child", source="unknown")
        close_mock.assert_not_called()

    def test_force_close_labeled_sandboxes_reports_docker_unavailable(self):
        with patch.object(self.module, "_docker_run", side_effect=FileNotFoundError("docker")):
            result = self.module.force_close_labeled_sandboxes(["r1"], reason="timeout")
        self.assertEqual(result[0]["status"], "docker_unavailable")

    def test_force_close_labeled_sandboxes_removes_matching_containers(self):
        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return MagicMock(returncode=0, stdout="c1\nc2\n", stderr="")
            if args[:2] == ["rm", "-f"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            raise AssertionError(args)

        with patch.object(self.module, "_docker_run", side_effect=fake_docker):
            result = self.module.force_close_labeled_sandboxes(["r1"], reason="user_cancel")
        self.assertEqual([item["status"] for item in result], ["removed", "removed"])


if __name__ == "__main__":
    unittest.main()
