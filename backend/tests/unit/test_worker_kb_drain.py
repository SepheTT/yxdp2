from __future__ import annotations

import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

if "arq" not in sys.modules:
    sys.modules["arq"] = types.ModuleType("arq")
if not hasattr(sys.modules["arq"], "cron"):
    sys.modules["arq"].cron = lambda *args, **kwargs: {"args": args, "kwargs": kwargs}  # type: ignore[attr-defined]
if "arq.connections" not in sys.modules:
    connections = types.ModuleType("arq.connections")

    class RedisSettings:  # pragma: no cover - simple import stub
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        @classmethod
        def from_dsn(cls, dsn: str):
            return cls(dsn=dsn)

    connections.RedisSettings = RedisSettings  # type: ignore[attr-defined]
    sys.modules["arq.connections"] = connections

if "arq.constants" not in sys.modules:
    constants = types.ModuleType("arq.constants")
    constants.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
    sys.modules["arq.constants"] = constants


class TestLegacyKbDrainHandler(unittest.IsolatedAsyncioTestCase):
    @patch("app.kb_worker.index_kb_document", new_callable=AsyncMock)
    async def test_index_kb_document_accepts_legacy_payload_with_stored_path(self, mock_new_index):
        from app.worker import index_kb_document

        mock_new_index.return_value = {"doc_id": "doc-1", "status": "success"}

        result = await index_kb_document({}, "doc-1", stored_path="/old/storage/uploads/a.pdf")

        self.assertEqual(result["doc_id"], "doc-1")
        mock_new_index.assert_awaited_once_with({}, "doc-1")

    @patch("app.kb_worker.index_kb_document", new_callable=AsyncMock)
    async def test_index_kb_document_accepts_new_payload_without_legacy_fields(self, mock_new_index):
        from app.worker import index_kb_document

        mock_new_index.return_value = {"doc_id": "doc-2", "status": "success"}

        result = await index_kb_document({}, "doc-2")

        self.assertEqual(result["doc_id"], "doc-2")
        mock_new_index.assert_awaited_once_with({}, "doc-2")

    @patch("app.kb_worker.index_kb_document", new_callable=AsyncMock)
    async def test_index_kb_document_forwards_canonical_request_id(self, mock_new_index):
        from app.worker import index_kb_document

        mock_new_index.return_value = {"doc_id": "doc-3", "status": "success"}

        result = await index_kb_document({}, "doc-3", "dir_request_3")

        self.assertEqual(result["doc_id"], "doc-3")
        mock_new_index.assert_awaited_once_with({}, "doc-3", "dir_request_3")


class TestContentDeploymentReconcileSweep(unittest.IsolatedAsyncioTestCase):
    @patch("app.services.content_deployment_service.reconcile_content_deployment")
    @patch("app.worker.fetch_all")
    @patch("app.worker.get_conn")
    async def test_expired_indexing_leases_are_reconciled_with_persisted_owner(
        self,
        mock_get_conn,
        mock_fetch_all,
        mock_reconcile,
    ):
        from app.worker import reconcile_pending_content_deployments_job

        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_fetch_all.return_value = [
            {
                "import_id": "deployment-1",
                "status": "indexing",
                "job_generation": 4,
                "job_id": "content-reconcile:deployment-1:4",
            }
        ]
        mock_reconcile.return_value = {"status": "validation_required"}

        result = await reconcile_pending_content_deployments_job({"job_id": "cron-job"})

        self.assertEqual(
            result,
            {
                "processed": [
                    {"deployment_id": "deployment-1", "status": "validation_required"}
                ],
                "count": 1,
            },
        )
        mock_reconcile.assert_called_once_with(
            conn,
            "deployment-1",
            generation=4,
            owner_token="content-reconcile:deployment-1:4",
        )
        conn.commit.assert_called_once_with()

    @patch("app.services.content_deployment_service.recover_stale_installing_content_deployment")
    @patch("app.services.content_deployment_service.reconcile_content_deployment")
    @patch("app.worker.fetch_all")
    @patch("app.worker.get_conn")
    async def test_expired_installing_lease_is_failed_by_existing_worker(
        self,
        mock_get_conn,
        mock_fetch_all,
        mock_reconcile,
        mock_recover,
    ):
        from app.worker import reconcile_pending_content_deployments_job

        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_fetch_all.return_value = [
            {
                "import_id": "deployment-2",
                "status": "installing",
                "job_generation": 2,
                "job_id": "content-install:deployment-2:2",
            }
        ]
        mock_recover.return_value = {"status": "install_failed"}

        result = await reconcile_pending_content_deployments_job({"job_id": "cron-job"})

        self.assertEqual(result["processed"][0]["status"], "install_failed")
        mock_recover.assert_called_once_with(
            conn,
            "deployment-2",
            generation=2,
            owner_token="content-install:deployment-2:2",
        )
        mock_reconcile.assert_not_called()
        conn.commit.assert_called_once_with()


class TestReviewWorkerReaper(unittest.IsolatedAsyncioTestCase):
    @patch("app.worker.start_http_server")
    @patch("app.worker.asyncio.create_task")
    @patch("app.worker._run_nl_authoring_ops_scan_once", return_value={"skipped": True})
    @patch("app.worker._run_sandbox_resource_janitor_once", return_value={"docker_available": True, "removed": 0, "failed": 0})
    @patch("app.worker._run_cancelled_broadcast_reconcile_once", return_value=0)
    @patch("app.worker._run_review_reaper_once", return_value=0)
    @patch("app.worker.get_settings")
    async def test_review_worker_startup_exposes_metrics_server(
        self,
        mock_get_settings,
        _mock_reaper_once,
        _mock_reconcile_once,
        _mock_sandbox_janitor_once,
        _mock_ops_scan_once,
        mock_create_task,
        mock_start_http_server,
    ):
        from app.worker import _review_worker_startup

        ctx = {}
        reaper_task = AsyncMock()
        mock_create_task.return_value = reaper_task
        mock_get_settings.return_value.worker_metrics_port = 8011
        mock_get_settings.return_value.review_run_reaper_interval_seconds = 60
        mock_get_settings.return_value.review_run_stale_running_minutes = 40
        mock_get_settings.return_value.review_run_stale_enqueue_minutes = 5

        with patch("app.worker._WORKER_METRICS_SERVER_STARTED", False):
            await _review_worker_startup(ctx)

        mock_start_http_server.assert_called_once_with(8011)
        for call in mock_create_task.call_args_list:
            call.args[0].close()

    @patch("app.worker.janitor_cleanup_stale_review_runs")
    @patch("app.worker.get_settings")
    async def test_run_review_reaper_once_uses_configured_thresholds(self, mock_get_settings, mock_janitor):
        from app.worker import _run_review_reaper_once

        mock_get_settings.return_value.review_run_stale_running_minutes = 55
        mock_get_settings.return_value.review_run_stale_enqueue_minutes = 7
        mock_janitor.return_value = 3

        cleaned = _run_review_reaper_once()

        self.assertEqual(cleaned, 3)
        mock_janitor.assert_called_once_with(max_age_minutes=55, max_enqueue_minutes=7)

    @patch("app.worker.asyncio.create_task")
    @patch("app.worker._run_nl_authoring_ops_scan_once", return_value={"skipped": True})
    @patch("app.worker._run_sandbox_resource_janitor_once", return_value={"docker_available": True, "removed": 0, "failed": 0})
    @patch("app.worker._run_cancelled_broadcast_reconcile_once", return_value=0)
    @patch("app.worker._run_review_reaper_once", return_value=2)
    async def test_review_worker_startup_runs_janitor_and_starts_reaper(
        self,
        _mock_reaper_once,
        mock_reconcile_once,
        mock_sandbox_janitor_once,
        mock_ops_scan_once,
        mock_create_task,
    ):
        from app.worker import _review_worker_startup

        ctx = {}
        reaper_task = AsyncMock()
        sandbox_task = AsyncMock()
        ops_task = AsyncMock()
        mock_create_task.side_effect = [reaper_task, sandbox_task, ops_task]

        await _review_worker_startup(ctx)

        self.assertIs(ctx["review_reaper_task"], reaper_task)
        self.assertIs(ctx["sandbox_resource_janitor_task"], sandbox_task)
        self.assertIs(ctx["nl_authoring_ops_task"], ops_task)
        mock_reconcile_once.assert_called_once()
        mock_sandbox_janitor_once.assert_called_once()
        mock_ops_scan_once.assert_called_once()
        self.assertEqual(mock_create_task.call_count, 3)
        for call in mock_create_task.call_args_list:
            call.args[0].close()

    async def test_review_worker_shutdown_cancels_reaper_task(self):
        from app.worker import _review_worker_shutdown

        class _DummyTask:
            def __init__(self) -> None:
                self.cancel = MagicMock()

            def __await__(self):
                async def _done():
                    return None

                return _done().__await__()

        reaper_task = _DummyTask()
        sandbox_task = _DummyTask()
        ops_task = _DummyTask()
        ctx = {
            "review_reaper_task": reaper_task,
            "sandbox_resource_janitor_task": sandbox_task,
            "nl_authoring_ops_task": ops_task,
        }

        await _review_worker_shutdown(ctx)

        reaper_task.cancel.assert_called_once()
        sandbox_task.cancel.assert_called_once()
        ops_task.cancel.assert_called_once()

    @patch("app.worker.logger")
    @patch("app.worker._emit_worker_metric")
    @patch("app.worker._run_cancelled_broadcast_reconcile_once", return_value=0)
    @patch("app.worker._run_review_reaper_once", return_value=1)
    @patch("app.worker.get_settings")
    async def test_review_reaper_loop_processes_runs_once_per_tick(
        self,
        mock_get_settings,
        mock_reaper_once,
        mock_reconcile_once,
        mock_emit_metric,
        mock_logger,
    ):
        from app.worker import _review_reaper_loop

        mock_get_settings.return_value.review_run_reaper_interval_seconds = 5
        ctx = {}

        with patch("app.worker.asyncio.sleep", side_effect=[None, asyncio.CancelledError()]), \
             patch("app.worker.asyncio.get_running_loop") as mock_get_loop:
            loop = MagicMock()
            loop.run_in_executor = AsyncMock(return_value=1)
            mock_get_loop.return_value = loop

            with self.assertRaises(asyncio.CancelledError):
                await _review_reaper_loop(ctx)

        self.assertEqual(loop.run_in_executor.await_count, 2)
        second_call = loop.run_in_executor.await_args_list[1]
        self.assertIs(second_call.args[1], mock_reconcile_once)
        mock_emit_metric.assert_any_call("reaper.convergence_count", 1, run_scope="case")
        mock_logger.info.assert_called()

    @patch("app.worker._emit_worker_metric")
    @patch("app.worker.append_review_run_event")
    @patch("app.worker.list_runs_missing_cancelled_broadcast")
    @patch("app.worker.get_conn")
    async def test_cancelled_broadcast_reconcile_acks_once(
        self,
        mock_get_conn,
        mock_list_missing,
        mock_append_event,
        mock_emit_metric,
    ):
        from app.worker import _run_cancelled_broadcast_reconcile_once

        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_get_conn.return_value.__exit__.return_value = False
        mock_list_missing.side_effect = [
            [{"run_id": "run-1", "ended_at": "2026-04-16T00:00:00Z"}],
            [],
        ]

        first = _run_cancelled_broadcast_reconcile_once()
        second = _run_cancelled_broadcast_reconcile_once()

        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        mock_append_event.assert_called_once()
        self.assertEqual(mock_append_event.call_args.kwargs["event_type"], "cancelled_broadcast_loss_acked")
        conn.commit.assert_called_once()
        mock_emit_metric.assert_called_once_with("sse.loss.incident", 1, run_scope="case")

    @patch("app.services.review_run_event_service.fetch_all", return_value=[])
    async def test_list_missing_cancelled_broadcast_excludes_acked_runs(self, mock_fetch_all):
        from app.services.review_run_event_service import list_runs_missing_cancelled_broadcast

        result = list_runs_missing_cancelled_broadcast(MagicMock())

        self.assertEqual(result, [])
        params = mock_fetch_all.call_args.args[2]
        self.assertEqual(params[3], "cancelled_broadcast")
        self.assertEqual(params[4], "cancelled_broadcast_loss_acked")
