from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class GeneralJsonSkillAdapterTests(unittest.TestCase):
    def _run_row(self) -> dict:
        return {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "facade_user_id": "external_facade:tenant-1",
            "skill_id": "skill-1",
            "skill_version_id": "skill-version-1",
            "request_json": json.dumps({"input": {"question": "hello"}, "options": {"mode": "sandbox"}}),
            "runtime_options_json": "{}",
        }

    @patch("app.external.adapters.create_general_task")
    def test_submit_passes_external_run_id_into_general_insert_path(self, mock_create_general_task):
        from app.external.adapters import GeneralJsonSkillAdapter

        mock_create_general_task.return_value = {"run_id": "general-run-1", "status": "queued"}

        ref = GeneralJsonSkillAdapter().submit_or_run(MagicMock(), self._run_row(), [])

        self.assertEqual(ref.kind, "general_run")
        self.assertEqual(ref.run_id, "general-run-1")
        call = mock_create_general_task.call_args
        self.assertEqual(call.kwargs["external_run_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(call.kwargs["skill_version_id"], "skill-version-1")
        self.assertEqual(call.kwargs["user_id"], "external_facade:tenant-1")
        self.assertEqual(call.args[1]["input_text"], "hello")

    @patch("app.external.adapters.create_general_task")
    def test_submit_sanitizes_external_options_before_general_runtime(self, mock_create_general_task):
        from app.external.adapters import GeneralJsonSkillAdapter

        run_row = self._run_row()
        run_row["request_json"] = json.dumps(
            {
                "input": {"question": "hello"},
                "options": {
                    "mode": "sandbox",
                    "client_reference_id": "client-1",
                    "kb_scope": {"doc_ids": ["doc-1"]},
                    "data_source_scope": {"table_ids": ["table-1"]},
                    "rule_scope": {"rule_ids": ["rule-1"]},
                    "skill_run_context": {
                        "kb_scope": {"doc_ids": ["doc-2"]},
                        "data_source_scope": {"table_ids": ["table-2"]},
                        "rule_scope": {"rule_ids": ["rule-2"]},
                    },
                    "safe_mode": True,
                    "_internal": "forbidden",
                    "temperature": 0,
                },
            }
        )
        mock_create_general_task.return_value = {"run_id": "general-run-1", "status": "queued"}

        GeneralJsonSkillAdapter().submit_or_run(MagicMock(), run_row, [])

        self.assertEqual(mock_create_general_task.call_args.args[1]["options"], {"temperature": 0})

    @patch("app.external.adapters.fetch_one")
    def test_sync_maps_general_success_to_external_succeeded(self, mock_fetch_one):
        from app.external.adapters import GeneralJsonSkillAdapter

        mock_fetch_one.return_value = {
            "run_id": "general-run-1",
            "status": "success",
            "output": "done",
            "output_object_json": '{"answer":"done"}',
            "output_file_id": None,
            "output_file_name": None,
            "error_text": None,
            "ended_at": "2026-05-08T00:00:00+00:00",
        }

        result = GeneralJsonSkillAdapter().sync_status(
            MagicMock(),
            {"internal_run_ref_json": '{"kind":"general_run","run_id":"general-run-1"}'},
        )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json, {"answer": "done"})

    @patch("app.external.adapters.fetch_one")
    @patch("app.external.adapters.execute")
    def test_request_cancel_marks_queued_or_running_internal_run_cancelled(self, mock_execute, mock_fetch_one):
        from app.external.adapters import GeneralJsonSkillAdapter

        mock_fetch_one.return_value = {"status": "cancelled"}

        result = GeneralJsonSkillAdapter().request_cancel(
            MagicMock(),
            {"internal_run_ref_json": '{"kind":"general_run","run_id":"general-run-1"}'},
        )

        self.assertTrue(result.cancelled)
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("status IN ('queued', 'running')", sql)
        self.assertIn("SET status = 'cancelled'", sql)
        self.assertIn("cancel_requested_at", mock_execute.call_args.args[1])


class ExternalFacadeWorkerTests(unittest.TestCase):
    def test_claim_uses_skip_locked_and_sets_worker_heartbeat(self):
        from app.external.worker import claim_one_external_run

        with patch("app.external.worker.fetch_one", return_value={"external_run_id": "ext-1"}) as mock_fetch_one, patch(
            "app.external.worker.load_external_run_for_worker",
            return_value={"external_run_id": "ext-1", "adapter_kind": "general_json_skill"},
        ):
            row = claim_one_external_run(MagicMock(), "worker-1")

        self.assertEqual(row["external_run_id"], "ext-1")
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("FOR UPDATE OF r SKIP LOCKED", sql)
        self.assertIn("worker_heartbeat_at", sql)
        self.assertIn("status = 'running'", sql)
        self.assertIn("external_concurrency_limit", sql)
        self.assertIn("active.status = 'running'", sql)

    def test_claim_respects_per_external_skill_concurrency_limit(self):
        from app.external.worker import claim_one_external_run

        with patch("app.external.worker.fetch_one", return_value=None) as mock_fetch_one, patch(
            "app.external.worker.load_external_run_for_worker"
        ) as mock_load:
            row = claim_one_external_run(MagicMock(), "worker-1")

        self.assertIsNone(row)
        mock_load.assert_not_called()
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("max_concurrent_runs", sql)
        self.assertIn("COUNT(1)", sql)

    def test_unknown_adapter_kind_fails_fast(self):
        from app.external.worker import submit_claimed_run

        with patch("app.external.worker._mark_external_failed") as mock_mark_failed:
            submitted = submit_claimed_run(MagicMock(), {"external_run_id": "ext-1", "adapter_kind": "missing"})

        self.assertFalse(submitted)
        self.assertEqual(mock_mark_failed.call_args.args[2], "UNKNOWN_ADAPTER_KIND")

    def test_sync_projects_terminal_adapter_result(self):
        from app.external.adapters import AdapterSyncResult
        from app.external.worker import sync_one_external_run

        adapter = MagicMock()
        adapter.sync_status.return_value = AdapterSyncResult(
            status="succeeded",
            result_json={"answer": "ok"},
            completed_at="2026-05-08T00:00:00+00:00",
        )
        with patch("app.external.worker.get_adapter", return_value=adapter), patch(
            "app.external.worker.fetch_one", return_value={"external_run_id": "ext-1"}
        ) as mock_fetch_one:
            self.assertTrue(sync_one_external_run(MagicMock(), {"external_run_id": "ext-1", "adapter_kind": "general_json_skill"}))

        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("SET status = %s", sql)
        self.assertIn("result_json", sql)
        self.assertEqual(mock_fetch_one.call_args.args[2][0], "succeeded")

    def test_sync_exception_is_retried_not_marked_terminal(self):
        from app.external.worker import sync_one_external_run

        adapter = MagicMock()
        adapter.sync_status.side_effect = RuntimeError("temporary db hiccup")
        with patch("app.external.worker.get_adapter", return_value=adapter), patch(
            "app.external.worker._mark_external_failed"
        ) as mock_mark_failed, patch("app.external.worker.logger.exception") as mock_log_exception:
            result = sync_one_external_run(MagicMock(), {"external_run_id": "ext-1", "adapter_kind": "general_json_skill"})

        self.assertFalse(result)
        mock_mark_failed.assert_not_called()
        mock_log_exception.assert_called_once()

    @patch("app.external.worker.fetch_all")
    def test_stale_running_janitor_marks_external_worker_lost(self, mock_fetch_all):
        from app.external.worker import janitor_cleanup_stale_external_runs

        mock_fetch_all.return_value = [{"external_run_id": "ext-1"}]

        count = janitor_cleanup_stale_external_runs(MagicMock(), stale_after_seconds=10)

        self.assertEqual(count, 1)
        self.assertIn("EXTERNAL_WORKER_LOST", mock_fetch_all.call_args.args[2][0])

    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_startup_reconcile_repairs_forward_reference_from_reverse_link(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [{"external_run_id": "ext-1", "run_id": "general-run-1"}],
            [],
            [],
        ]
        mock_fetch_one.return_value = {"external_run_id": "ext-1"}

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertIn("internal_run_ref_json", mock_fetch_one.call_args.args[1])
        self.assertIn("general-run-1", mock_fetch_one.call_args.args[2][0])

    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_startup_reconcile_marks_reverse_mismatch_inconsistent(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [],
            [
                {
                    "external_run_id": "ext-1",
                    "internal_run_ref_json": '{"kind":"general_run","run_id":"general-run-1"}',
                    "facade_user_id": "external_facade:tenant-1",
                }
            ],
            [],
        ]
        mock_fetch_one.side_effect = [
            {"run_id": "general-run-1", "external_run_id": "other-ext", "user_id": "external_facade:tenant-1"},
            {"external_run_id": "ext-1"},
        ]

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertIn("INCONSISTENT_INTERNAL_REF", mock_fetch_one.call_args.args[2][0])

    @patch("app.external.worker.janitor_cleanup_stale_external_runs", return_value=0)
    @patch("app.external.worker.sync_running_runs", return_value=0)
    @patch("app.external.worker.reconcile_external_run_refs", return_value=1)
    @patch("app.external.worker.claim_one_external_run", return_value=None)
    def test_run_once_periodically_reconciles_forward_reverse_refs(
        self,
        _mock_claim,
        mock_reconcile,
        _mock_sync,
        _mock_janitor,
    ):
        from app.external.worker import run_once

        result = run_once(MagicMock(), worker_id="worker-1", iteration=60, reconcile_every=60)

        self.assertEqual(result["reconciled"], 1)
        mock_reconcile.assert_called_once()

    @patch("app.external.worker.janitor_cleanup_stale_external_runs", return_value=0)
    @patch("app.external.worker.sync_running_runs", return_value=0)
    @patch("app.external.worker.reconcile_external_run_refs", return_value=1)
    @patch("app.external.worker.claim_one_external_run", return_value=None)
    def test_run_once_skips_periodic_reconcile_between_intervals(
        self,
        _mock_claim,
        mock_reconcile,
        _mock_sync,
        _mock_janitor,
    ):
        from app.external.worker import run_once

        result = run_once(MagicMock(), worker_id="worker-1", iteration=30, reconcile_every=60)

        self.assertEqual(result["reconciled"], 0)
        mock_reconcile.assert_not_called()


class ExternalFacadeCancelProjectionTests(unittest.TestCase):
    @patch("app.external.worker.request_adapter_cancel")
    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service._load_run")
    def test_running_cancel_calls_adapter_and_reloads_projected_state(self, mock_load_run, _mock_execute, mock_request_cancel):
        from app.services.external_skill_facade_service import ExternalAuthContext, cancel_external_run

        running = {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "external_skill_id": "general_json_skill.v1",
            "status": "running",
            "adapter_kind": "general_json_skill",
            "result_json": None,
            "error_json": None,
            "created_at": "now",
            "started_at": "now",
            "completed_at": None,
        }
        cancelled = dict(running)
        cancelled.update({"status": "cancelled", "completed_at": "done"})
        mock_load_run.side_effect = [running, cancelled]
        mock_request_cancel.return_value = True

        response = cancel_external_run(
            MagicMock(),
            ExternalAuthContext("key-1", "tenant-1", ["production"], []),
            "11111111-1111-1111-1111-111111111111",
        )

        self.assertEqual(response["status"], "cancelled")
        mock_request_cancel.assert_called_once()

    @patch("app.external.worker.request_adapter_cancel")
    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    @patch("app.services.external_skill_facade_service._load_run")
    def test_accepted_cancel_cas_miss_falls_through_to_running_cancel(
        self,
        mock_load_run,
        mock_fetch_one,
        _mock_execute,
        mock_request_cancel,
    ):
        from app.services.external_skill_facade_service import ExternalAuthContext, cancel_external_run

        accepted = {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "external_skill_id": "general_json_skill.v1",
            "status": "accepted",
            "adapter_kind": "general_json_skill",
            "result_json": None,
            "error_json": None,
            "created_at": "now",
            "started_at": None,
            "completed_at": None,
        }
        running = dict(accepted)
        running.update({"status": "running", "started_at": "now"})
        cancelled = dict(running)
        cancelled.update({"status": "cancelled", "completed_at": "done"})
        mock_load_run.side_effect = [accepted, running, cancelled]
        mock_fetch_one.return_value = None
        mock_request_cancel.return_value = True

        response = cancel_external_run(
            MagicMock(),
            ExternalAuthContext("key-1", "tenant-1", ["production"], []),
            "11111111-1111-1111-1111-111111111111",
        )

        self.assertEqual(response["status"], "cancelled")
        mock_request_cancel.assert_called_once()


class GeneralTaskQueuedCancelGuardTests(unittest.TestCase):
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.append_general_run_event")
    @patch("app.services.general_task_service.execute")
    @patch("app.services.general_task_service.fetch_one")
    def test_create_general_task_uses_explicit_facade_skill_version_pin(
        self,
        mock_fetch_one,
        _mock_execute,
        _mock_append_event,
        mock_executor,
    ):
        from app.services.general_task_service import create_general_task

        mock_fetch_one.side_effect = [
            {"skill_id": "skill-1", "skill_name": "Skill", "status": "published", "execution_profile": "general_flexible"},
            {
                "skill_id": "skill-1",
                "skill_version_id": "facade-version-1",
                "runtime_mode": "default",
                "runtime_adapter": None,
                "execution_protocol": None,
                "clinical_intent": "Do the thing",
                "is_published": 1,
            },
        ]
        mock_executor.submit.return_value = None

        with patch("app.services.general_task_service.fetch_all", return_value=[]):
            create_general_task(
                MagicMock(),
                {"skill_id": "skill-1", "input_text": "hello"},
                user_id="system",
                external_run_id="11111111-1111-1111-1111-111111111111",
                skill_version_id="facade-version-1",
            )

        version_query = next(
            call.args for call in mock_fetch_one.call_args_list
            if "skill_version_id = %s" in call.args[1]
        )
        self.assertIn("skill_version_id = %s", version_query[1])
        self.assertEqual(version_query[2], ("facade-version-1", "skill-1"))
        options_json = _mock_execute.call_args_list[0].args[2][6]
        self.assertNotIn("_facade_external_run_id", options_json)

    def test_run_task_exits_when_queued_to_running_cas_misses(self):
        from app.services.general_task_service import _run_task

        conn = MagicMock()

        class _ConnContext:
            def __enter__(self):
                return conn

            def __exit__(self, exc_type, exc, tb):
                return False

        with patch("app.services.general_task_service.get_conn", return_value=_ConnContext()), patch(
            "app.services.general_task_service.fetch_one", return_value=None
        ) as mock_fetch_one, patch("app.services.general_task_service.append_general_run_event") as mock_append_event:
            _run_task("general-run-1", {"input_text": "hello"}, {"runtime_mode": "default"})

        self.assertIn("status = 'queued'", mock_fetch_one.call_args.args[1])
        mock_append_event.assert_not_called()


if __name__ == "__main__":
    unittest.main()
