from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _admin_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="admin-1",
        role="admin",
        display_name="Admin",
        auth_method="test",
    )


class ExternalSkillFacadeAdminRuntimeTests(unittest.TestCase):
    def _run_row(self, *, status: str = "running", internal_ref: str = '{"kind":"general_run","run_id":"general-1"}'):
        return {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "tenant_name": "Tenant",
            "api_key_id": "key-1",
            "key_prefix": "esk_prefix",
            "exposure_id": "exp-1",
            "external_skill_id": "general_json_skill.v1",
            "adapter_kind": "general_json_skill",
            "skill_id": "skill-1",
            "skill_version_id": "ver-1",
            "mode": "sandbox",
            "status": status,
            "result_json": '{"internal":"hidden"}',
            "error_json": None,
            "internal_run_ref_json": internal_ref,
            "adapter_trace_json": "{}",
            "request_fingerprint_json": "{}",
            "worker_id": "worker-1",
            "worker_claimed_at": "claim",
            "worker_heartbeat_at": "heartbeat",
            "worker_attempts": 1,
            "cancel_requested_at": None,
            "cancel_reason": None,
            "created_at": "created",
            "started_at": "started",
            "completed_at": None,
            "facade_user_id": "external_facade:tenant-1",
        }

    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_all")
    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_one")
    def test_inspect_returns_safe_summary_without_raw_request_or_result(self, mock_fetch_one, mock_fetch_all):
        from app.services.external_skill_facade_admin_runtime_service import inspect_external_skill_run

        mock_fetch_one.side_effect = [
            self._run_row(),
            {
                "run_id": "general-1",
                "user_id": "external_facade:tenant-1",
                "status": "running",
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "created_at": "created",
                "started_at": "started",
                "ended_at": None,
                "cancel_requested_at": None,
                "error_text": None,
                "output_file_id": None,
                "output_file_name": None,
            },
        ]
        mock_fetch_all.return_value = [
            {
                "artifact_id": "artifact-1",
                "client_file_id": "case",
                "original_name": "case.pdf",
                "storage_key": "runs/tenant-1/ext/artifact-1",
                "content_type": "application/pdf",
                "sha256": "abc",
                "size_bytes": 12,
                "created_at": "created",
            }
        ]

        result = inspect_external_skill_run(MagicMock(), "11111111-1111-1111-1111-111111111111")

        self.assertEqual(result["run"]["external_run_id"], "11111111-1111-1111-1111-111111111111")
        self.assertTrue(result["run"]["result_present"])
        for internal_key in {
            "request_json",
            "result_json",
            "adapter_trace_json",
            "request_fingerprint_json",
        }:
            self.assertNotIn(internal_key, result["run"])
        self.assertEqual(result["internal"]["kind"], "general_run")
        self.assertEqual(result["artifacts"][0]["storage_key"], "runs/tenant-1/ext/artifact-1")

    @patch("app.services.external_skill_facade_admin_runtime_service.inspect_external_skill_run")
    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_one")
    @patch("app.services.external_skill_facade_admin_runtime_service._fetch_external_run")
    def test_admin_fail_marks_nonterminal_run_failed(self, mock_fetch_run, mock_fetch_one, mock_inspect):
        from app.services.external_skill_facade_admin_runtime_service import admin_mark_external_run_failed

        mock_fetch_run.return_value = self._run_row(status="running")
        mock_fetch_one.return_value = {"external_run_id": "11111111-1111-1111-1111-111111111111"}
        mock_inspect.return_value = {"run": {"status": "failed"}}

        result = admin_mark_external_run_failed(
            MagicMock(),
            "11111111-1111-1111-1111-111111111111",
            reason="operator repair",
            actor_user_id="admin-1",
        )

        self.assertEqual(result["run"]["status"], "failed")
        sql = mock_fetch_one.call_args.args[1]
        params = mock_fetch_one.call_args.args[2]
        self.assertIn("UPDATE external_skill_runs", sql)
        self.assertIn("ADMIN_MARKED_FAILED", params[0])
        self.assertIn("operator repair", params[0])

    @patch("app.services.external_skill_facade_admin_runtime_service.inspect_external_skill_run")
    @patch("app.services.external_skill_facade_admin_runtime_service.execute")
    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_one")
    @patch("app.services.external_skill_facade_admin_runtime_service._external_reverse_exists", return_value=False)
    @patch("app.services.external_skill_facade_admin_runtime_service._fetch_external_run")
    def test_admin_retry_resets_failed_run_without_internal_refs(
        self,
        mock_fetch_run,
        _mock_reverse,
        mock_fetch_one,
        mock_execute,
        mock_inspect,
    ):
        from app.services.external_skill_facade_admin_runtime_service import admin_retry_external_run

        mock_fetch_run.return_value = self._run_row(status="failed", internal_ref="")
        mock_fetch_one.return_value = {"external_run_id": "11111111-1111-1111-1111-111111111111"}
        mock_inspect.return_value = {"run": {"status": "accepted"}}

        result = admin_retry_external_run(
            MagicMock(),
            "11111111-1111-1111-1111-111111111111",
            actor_user_id="admin-1",
        )

        self.assertEqual(result["run"]["status"], "accepted")
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("SET status = 'accepted'", sql)
        self.assertIn("worker_attempts = 0", sql)
        self.assertIn("DELETE FROM external_idempotency_keys", mock_execute.call_args.args[1])

    @patch("app.services.external_skill_facade_admin_runtime_service._external_reverse_exists", return_value=True)
    @patch("app.services.external_skill_facade_admin_runtime_service._fetch_external_run")
    def test_admin_retry_rejects_run_with_reverse_link(self, mock_fetch_run, _mock_reverse):
        from app.services.external_skill_facade_admin_runtime_service import (
            ExternalFacadeAdminError,
            admin_retry_external_run,
        )

        mock_fetch_run.return_value = self._run_row(status="failed", internal_ref="")

        with self.assertRaises(ExternalFacadeAdminError) as ctx:
            admin_retry_external_run(
                MagicMock(),
                "11111111-1111-1111-1111-111111111111",
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("reverse link", ctx.exception.message)

    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_all")
    def test_artifact_janitor_dry_run_and_delete(self, mock_fetch_all):
        from app.services.external_skill_facade_admin_runtime_service import cleanup_external_artifact_orphans

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            known = root / "runs" / "tenant-1" / "run-1" / "known"
            orphan = root / "runs" / "tenant-1" / "run-1" / "orphan"
            part = root / "runs" / "tenant-1" / "run-1" / "upload.part"
            for path in (known, orphan, part):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
                os.utime(path, (time.time() - 48 * 60 * 60, time.time() - 48 * 60 * 60))

            mock_fetch_all.return_value = [{"storage_key": "runs/tenant-1/run-1/known"}]
            with patch("app.services.external_skill_facade_admin_runtime_service._external_artifact_root", return_value=root):
                dry = cleanup_external_artifact_orphans(MagicMock(), dry_run=True)
                live = cleanup_external_artifact_orphans(MagicMock(), dry_run=False)

            self.assertEqual(dry["candidate_count"], 2)
            self.assertEqual(dry["deleted_count"], 0)
            self.assertTrue(known.exists())
            self.assertFalse(orphan.exists())
            self.assertFalse(part.exists())
        self.assertEqual(live["deleted_count"], 2)

    @patch("app.services.external_skill_facade_admin_runtime_service.fetch_all")
    def test_list_external_skill_runs_filters_and_omits_raw_payloads(self, mock_fetch_all):
        from app.services.external_skill_facade_admin_runtime_service import list_external_skill_runs

        mock_fetch_all.return_value = [
            {
                **self._run_row(status="failed", internal_ref='{"kind":"review_run","run_id":"review-1"}'),
                "result_json": '{"secret":"hidden"}',
            }
        ]

        result = list_external_skill_runs(
            MagicMock(),
            tenant_id="tenant-1",
            status="failed",
            limit=25,
        )

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["limit"], 25)
        self.assertEqual(result["runs"][0]["external_run_id"], "11111111-1111-1111-1111-111111111111")
        self.assertTrue(result["runs"][0]["result_present"])
        self.assertEqual(result["runs"][0]["internal_run_ref"]["kind"], "review_run")
        self.assertNotIn("result_json", result["runs"][0])
        self.assertNotIn("request_json", result["runs"][0])
        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertIn("FROM external_skill_runs r", sql)
        self.assertIn("LEFT JOIN external_api_keys", sql)
        self.assertIn("LEFT JOIN external_skill_exposures", sql)
        self.assertIn("r.tenant_id = %s", sql)
        self.assertIn("r.status = %s", sql)
        self.assertEqual(params, ("tenant-1", "failed", 25))


class ExternalSkillFacadeAdminApiTests(unittest.TestCase):
    def test_inspect_endpoint_rejects_non_uuid_before_lookup(self):
        from fastapi import HTTPException

        from app.api.v1.external_admin import inspect_external_skill_run_endpoint

        with self.assertRaises(HTTPException) as ctx:
            inspect_external_skill_run_endpoint("not-a-uuid", conn=MagicMock(), _current_user=_admin_user())

        self.assertEqual(ctx.exception.status_code, 404)

    @patch("app.api.v1.external_admin.inspect_external_skill_run")
    def test_inspect_endpoint_uses_dedicated_admin_path_handler(self, mock_inspect):
        from app.api.v1.external_admin import inspect_external_skill_run_endpoint

        mock_inspect.return_value = {"run": {"external_run_id": "11111111-1111-1111-1111-111111111111"}}

        result = inspect_external_skill_run_endpoint(
            "11111111-1111-1111-1111-111111111111",
            conn=MagicMock(),
            _current_user=_admin_user(),
        )

        self.assertEqual(result["run"]["external_run_id"], "11111111-1111-1111-1111-111111111111")
        mock_inspect.assert_called_once()

    def test_retry_endpoint_requires_explicit_confirm(self):
        from fastapi import HTTPException
        from pydantic import ValidationError

        from app.api.v1.external_admin import AdminRetryExternalRunRequest, retry_external_skill_run_endpoint

        with self.assertRaises(ValidationError):
            AdminRetryExternalRunRequest()

        with self.assertRaises(HTTPException) as ctx:
            retry_external_skill_run_endpoint(
                "11111111-1111-1111-1111-111111111111",
                AdminRetryExternalRunRequest(confirm=False),
                conn=MagicMock(),
                current_user=_admin_user(),
            )

        self.assertEqual(ctx.exception.status_code, 400)

    @patch("app.api.v1.external_admin.list_external_skill_runs")
    def test_list_runs_endpoint_uses_admin_runtime_service(self, mock_list):
        from app.api.v1.external_admin import list_external_skill_runs_endpoint

        mock_list.return_value = {"runs": [], "count": 0, "limit": 50}

        result = list_external_skill_runs_endpoint(
            tenant_id="tenant-1",
            status="failed",
            limit=10,
            conn=MagicMock(),
            _current_user=_admin_user(),
        )

        self.assertEqual(result["count"], 0)
        mock_list.assert_called_once()
        kwargs = mock_list.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], "tenant-1")
        self.assertEqual(kwargs["status"], "failed")
        self.assertEqual(kwargs["limit"], 10)


if __name__ == "__main__":
    unittest.main()
