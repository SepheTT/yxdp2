from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


class ExternalSkillFacadeAuthTests(unittest.TestCase):
    def test_generate_external_api_key_returns_prefix_and_hash(self):
        from app.services.external_skill_facade_admin_service import (
            generate_external_api_key,
            hash_external_api_key,
        )

        plain_key, key_prefix, key_hash = generate_external_api_key()

        self.assertTrue(plain_key.startswith("esk_"))
        self.assertEqual(key_prefix, plain_key[:16])
        self.assertEqual(key_hash, hash_external_api_key(plain_key))
        self.assertNotEqual(key_hash, plain_key)

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_auth_hashes_key_and_rejects_suspended_tenant(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import ExternalFacadeError, authenticate_external_api_key

        raw_key = "esk_test_key"
        mock_fetch_one.return_value = {
            "api_key_id": "key-1",
            "tenant_id": "tenant-1",
            "key_status": "active",
            "tenant_status": "suspended",
            "allowed_modes_json": '["sandbox"]',
            "scopes_json": "[]",
        }

        with self.assertRaises(ExternalFacadeError) as ctx:
            authenticate_external_api_key(MagicMock(), raw_key)

        self.assertEqual(ctx.exception.code, "TENANT_SUSPENDED")
        self.assertEqual(
            mock_fetch_one.call_args.args[2][0],
            hashlib.sha256(raw_key.encode("utf-8")).hexdigest(),
        )
        mock_execute.assert_not_called()

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_auth_returns_context_and_updates_last_used_at(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import authenticate_external_api_key

        mock_fetch_one.return_value = {
            "api_key_id": "key-1",
            "tenant_id": "tenant-1",
            "key_status": "active",
            "tenant_status": "active",
            "allowed_modes_json": '["sandbox"]',
            "scopes_json": '["runs:create"]',
        }

        ctx = authenticate_external_api_key(MagicMock(), "esk_live")

        self.assertEqual(ctx.api_key_id, "key-1")
        self.assertEqual(ctx.allowed_modes, ["sandbox"])
        self.assertEqual(ctx.scopes, ["runs:create"])
        self.assertIn("last_used_at", mock_execute.call_args.args[1])


class ExternalSkillFacadeCreateRunTests(unittest.TestCase):
    def _ctx(self):
        from app.services.external_skill_facade_service import ExternalAuthContext

        return ExternalAuthContext(
            api_key_id="key-1",
            tenant_id="tenant-1",
            allowed_modes=["production", "sandbox"],
            scopes=[],
        )

    def _general_exposure(self):
        return {
            "exposure_id": "exp-1",
            "tenant_id": "tenant-1",
            "external_skill_id": "general_json_skill.v1",
            "display_name": "General",
            "skill_id": "skill-1",
            "skill_version_id": "ver-1",
            "adapter_kind": "general_json_skill",
            "input_schema_json": "{}",
            "output_schema_json": "{}",
            "file_policy_json": "{}",
            "runtime_options_json": "{}",
        }

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_create_json_run_writes_accepted_run_and_idempotency(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import create_external_run

        mock_fetch_one.side_effect = [None, self._general_exposure(), {"active_count": 0}]

        response = create_external_run(
            MagicMock(),
            self._ctx(),
            idempotency_key="idem-1",
            envelope={
                "external_skill_id": "general_json_skill.v1",
                "input": {"question": "hello"},
                "options": {"mode": "sandbox"},
            },
        )

        self.assertEqual(response["status"], "accepted")
        self.assertFalse(response["idempotent_replay"])
        sql_text = "\n".join(call.args[1] for call in mock_execute.call_args_list)
        self.assertIn("pg_advisory_xact_lock", sql_text)
        self.assertIn("INSERT INTO external_skill_runs", sql_text)
        self.assertIn("INSERT INTO external_idempotency_keys", sql_text)

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_idempotency_replay_and_cross_skill_conflict(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import ExternalFacadeError, create_external_run

        mock_fetch_one.return_value = {
            "external_skill_id": "general_json_skill.v1",
            "response_json": json.dumps(
                {
                    "external_run_id": "11111111-1111-1111-1111-111111111111",
                    "external_skill_id": "general_json_skill.v1",
                    "status": "accepted",
                    "idempotent_replay": False,
                    "created_at": "now",
                }
            ),
        }
        replay = create_external_run(
            MagicMock(),
            self._ctx(),
            idempotency_key="idem-1",
            envelope={"external_skill_id": "general_json_skill.v1", "input": {}, "options": {}},
        )
        self.assertTrue(replay["idempotent_replay"])

        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-1",
                envelope={"external_skill_id": "case_review_pdf.v1", "input": {}, "options": {}},
            )
        self.assertEqual(ctx.exception.code, "CONFLICT_SKILL_MISMATCH")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_mode_enforcement(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import ExternalAuthContext, ExternalFacadeError, create_external_run

        mock_fetch_one.side_effect = [None, self._general_exposure()]
        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                ExternalAuthContext("key-1", "tenant-1", ["sandbox"], []),
                idempotency_key="idem-1",
                envelope={
                    "external_skill_id": "general_json_skill.v1",
                    "input": {},
                    "options": {"mode": "production"},
                },
            )
        self.assertEqual(ctx.exception.code, "MODE_NOT_ALLOWED")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_pdf_artifact_uses_server_generated_storage_key(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import ExternalFilePayload, create_external_run

        exposure = self._general_exposure()
        exposure.update(
            {
                "external_skill_id": "case_review_pdf.v1",
                "adapter_kind": "case_review_pdf",
                "file_policy_json": '{"max_files":1,"allowed_content_types":["application/pdf"]}',
            }
        )
        mock_fetch_one.side_effect = [None, exposure, {"active_count": 0}]

        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "app.services.external_skill_facade_service.get_settings",
            return_value=SimpleNamespace(external_artifact_root=Path(tmpdir)),
        ):
            response = create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-file",
                envelope={
                    "external_skill_id": "case_review_pdf.v1",
                    "input": {},
                    "options": {"mode": "production"},
                },
                files=[
                    ExternalFilePayload(
                        client_file_id="../client/path.pdf",
                        original_name="../../case.pdf",
                        content_type="application/pdf",
                        data=b"%PDF-1.4\nbody",
                    )
                ],
            )

            self.assertEqual(response["status"], "accepted")
            artifact_insert = [
                call
                for call in mock_execute.call_args_list
                if "INSERT INTO external_run_artifacts" in call.args[1]
            ][0]
            storage_key = artifact_insert.args[2][5]
            self.assertTrue(storage_key.startswith(f"runs/{self._ctx().tenant_id}/"))
            self.assertNotIn("..", storage_key)
            self.assertTrue((Path(tmpdir) / storage_key).is_file())

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_case_review_pdf_rejects_multiple_files_before_staging(self, mock_fetch_one):
        from app.services.external_skill_facade_service import ExternalFacadeError, ExternalFilePayload, create_external_run

        exposure = self._general_exposure()
        exposure.update(
            {
                "external_skill_id": "case_review_pdf.v1",
                "adapter_kind": "case_review_pdf",
                "file_policy_json": '{"allowed_content_types":["application/pdf"]}',
            }
        )
        mock_fetch_one.side_effect = [None, exposure, {"active_count": 0}]

        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-many-files",
                envelope={
                    "external_skill_id": "case_review_pdf.v1",
                    "input": {},
                    "options": {"mode": "production"},
                },
                files=[
                    ExternalFilePayload("file-1", "case-1.pdf", "application/pdf", b"%PDF-1"),
                    ExternalFilePayload("file-2", "case-2.pdf", "application/pdf", b"%PDF-2"),
                ],
            )

        self.assertEqual(ctx.exception.code, "REQUEST_VALIDATION_FAILED")
        self.assertIn("exactly one PDF", ctx.exception.message)

    @patch("app.services.external_skill_facade_service.fetch_all")
    def test_list_skills_prefers_tenant_specific_exposure_order(self, mock_fetch_all):
        from app.services.external_skill_facade_service import list_external_skills

        tenant_row = self._general_exposure()
        tenant_row["display_name"] = "Tenant General"
        global_row = dict(tenant_row)
        global_row["tenant_id"] = None
        global_row["display_name"] = "Global General"
        mock_fetch_all.return_value = [tenant_row, global_row]

        response = list_external_skills(MagicMock(), self._ctx())

        self.assertEqual(len(response["skills"]), 1)
        self.assertEqual(response["skills"][0]["display_name"], "Tenant General")
        self.assertIn("CASE WHEN tenant_id = %s THEN 0 ELSE 1 END", mock_fetch_all.call_args.args[1])

    @patch("app.services.external_skill_facade_service.fetch_all")
    def test_list_skills_projects_case_review_actionable_output_schema(self, mock_fetch_all):
        from app.services.external_skill_facade_service import list_external_skills

        row = self._general_exposure()
        row.update(
            {
                "external_skill_id": "chart_qc_0516.v1",
                "display_name": "病历质控0516",
                "adapter_kind": "case_review_pdf",
                "output_schema_json": '{"schema_version":"external-output/v1","result_shape":"case_review_report"}',
            }
        )
        mock_fetch_all.return_value = [row]

        response = list_external_skills(MagicMock(), self._ctx())

        output_schema = response["skills"][0]["output_schema"]
        self.assertEqual(output_schema["default_projection"], "actionable_findings")
        self.assertFalse(output_schema["includes_markdown"])
        self.assertIn("insufficient", output_schema["finding_filter"])

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_default_max_file_size_is_enforced(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import (
            ExternalFacadeError,
            ExternalFilePayload,
            create_external_run,
        )

        exposure = self._general_exposure()
        exposure.update(
            {
                "external_skill_id": "case_review_pdf.v1",
                "adapter_kind": "case_review_pdf",
                "file_policy_json": '{"max_files":1,"allowed_content_types":["application/pdf"]}',
            }
        )
        mock_fetch_one.side_effect = [None, exposure]

        with patch("app.services.external_skill_facade_service.DEFAULT_MAX_FILE_SIZE_BYTES", 8):
            with self.assertRaises(ExternalFacadeError) as ctx:
                create_external_run(
                    MagicMock(),
                    self._ctx(),
                    idempotency_key="idem-large",
                    envelope={
                        "external_skill_id": "case_review_pdf.v1",
                        "input": {},
                        "options": {"mode": "production"},
                    },
                    files=[
                        ExternalFilePayload(
                            client_file_id="case",
                            original_name="case.pdf",
                            content_type="application/pdf",
                            data=b"%PDF-1.4\nbody",
                        )
                    ],
                )

        self.assertEqual(ctx.exception.code, "REQUEST_VALIDATION_FAILED")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_invalid_numeric_file_policy_uses_defaults(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import create_external_run

        exposure = self._general_exposure()
        exposure["file_policy_json"] = '{"max_files":"bad","max_file_size_bytes":"also_bad"}'
        mock_fetch_one.side_effect = [None, exposure, {"active_count": 0}]

        response = create_external_run(
            MagicMock(),
            self._ctx(),
            idempotency_key="idem-policy",
            envelope={"external_skill_id": "general_json_skill.v1", "input": {}, "options": {}},
        )

        self.assertEqual(response["status"], "accepted")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_artifact_file_is_cleaned_when_artifact_insert_fails(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import (
            ExternalFilePayload,
            create_external_run,
        )

        exposure = self._general_exposure()
        exposure.update(
            {
                "external_skill_id": "case_review_pdf.v1",
                "adapter_kind": "case_review_pdf",
                "file_policy_json": '{"max_files":1,"allowed_content_types":["application/pdf"]}',
            }
        )
        mock_fetch_one.side_effect = [None, exposure]

        def execute_side_effect(_conn, query, _params=()):
            if "INSERT INTO external_run_artifacts" in query:
                raise RuntimeError("insert failed")
            return None

        mock_execute.side_effect = execute_side_effect
        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "app.services.external_skill_facade_service.get_settings",
            return_value=SimpleNamespace(external_artifact_root=Path(tmpdir)),
        ):
            with self.assertRaises(RuntimeError):
                create_external_run(
                    MagicMock(),
                    self._ctx(),
                    idempotency_key="idem-cleanup",
                    envelope={
                        "external_skill_id": "case_review_pdf.v1",
                        "input": {},
                        "options": {"mode": "production"},
                    },
                    files=[
                        ExternalFilePayload(
                            client_file_id="case",
                            original_name="case.pdf",
                            content_type="application/pdf",
                            data=b"%PDF-1.4\nbody",
                        )
                    ],
                )
            self.assertEqual([path for path in Path(tmpdir).rglob("*") if path.is_file()], [])


class ExternalSkillFacadeReadCancelTests(unittest.TestCase):
    def _ctx(self):
        from app.services.external_skill_facade_service import ExternalAuthContext

        return ExternalAuthContext("key-1", "tenant-1", ["production"], [])

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_accepted_cancel_writes_completed_at(self, mock_fetch_one):
        from app.services.external_skill_facade_service import cancel_external_run

        run_id = "11111111-1111-1111-1111-111111111111"
        mock_fetch_one.side_effect = [
            {
                "external_run_id": run_id,
                "tenant_id": "tenant-1",
                "external_skill_id": "general_json_skill.v1",
                "status": "accepted",
                "result_json": None,
                "error_json": None,
                "created_at": "created",
                "started_at": None,
                "completed_at": None,
                "cancel_requested_at": None,
                "mode": "production",
                "adapter_kind": "general_json_skill",
            },
            {
                "status": "cancelled",
                "cancel_requested_at": "cancelled-at",
                "completed_at": "completed-at",
            },
        ]

        response = cancel_external_run(MagicMock(), self._ctx(), run_id)

        self.assertEqual(response["status"], "cancelled")
        self.assertEqual(response["completed_at"], "completed-at")
        update_sql = mock_fetch_one.call_args_list[1].args[1]
        self.assertIn("RETURNING status, cancel_requested_at, completed_at", update_sql)

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_accepted_cancel_cas_miss_reloads_current_state(self, mock_fetch_one):
        from app.services.external_skill_facade_service import cancel_external_run

        run_id = "11111111-1111-1111-1111-111111111111"
        mock_fetch_one.side_effect = [
            {
                "external_run_id": run_id,
                "tenant_id": "tenant-1",
                "external_skill_id": "general_json_skill.v1",
                "status": "accepted",
                "result_json": None,
                "error_json": None,
                "created_at": "created",
                "started_at": None,
                "completed_at": None,
                "cancel_requested_at": None,
                "mode": "production",
                "adapter_kind": "general_json_skill",
            },
            None,
            {
                "external_run_id": run_id,
                "tenant_id": "tenant-1",
                "external_skill_id": "general_json_skill.v1",
                "status": "running",
                "result_json": None,
                "error_json": None,
                "created_at": "created",
                "started_at": "started",
                "completed_at": None,
                "cancel_requested_at": None,
                "mode": "production",
                "adapter_kind": "general_json_skill",
            },
        ]

        response = cancel_external_run(MagicMock(), self._ctx(), run_id)

        self.assertEqual(response["status"], "running")
        self.assertIsNone(response["completed_at"])

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_missing_run_returns_public_not_found(self, mock_fetch_one):
        from app.services.external_skill_facade_service import ExternalFacadeError, get_external_run

        run_id = "11111111-1111-1111-1111-111111111111"
        mock_fetch_one.return_value = None

        with self.assertRaises(ExternalFacadeError) as ctx:
            get_external_run(MagicMock(), self._ctx(), run_id)

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.code, "RUN_NOT_FOUND")

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_terminal_cancel_noop_returns_result_fields(self, mock_fetch_one):
        from app.services.external_skill_facade_service import cancel_external_run

        run_id = "11111111-1111-1111-1111-111111111111"
        mock_fetch_one.return_value = {
            "external_run_id": run_id,
            "tenant_id": "tenant-1",
            "external_skill_id": "general_json_skill.v1",
            "status": "succeeded",
            "result_json": '{"ok":true}',
            "error_json": None,
            "created_at": "created",
            "started_at": None,
            "completed_at": "done",
            "cancel_requested_at": None,
            "mode": "production",
            "adapter_kind": "general_json_skill",
        }

        response = cancel_external_run(MagicMock(), self._ctx(), run_id)

        self.assertEqual(response["status"], "succeeded")
        self.assertEqual(response["result"], {"ok": True})
        self.assertEqual(response["completed_at"], "done")

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_invalid_run_uuid_fails_before_lookup(self, mock_fetch_one):
        from app.services.external_skill_facade_service import ExternalFacadeError, get_external_run

        with self.assertRaises(ExternalFacadeError) as ctx:
            get_external_run(MagicMock(), self._ctx(), "not-a-uuid")
        self.assertEqual(ctx.exception.code, "REQUEST_VALIDATION_FAILED")
        mock_fetch_one.assert_not_called()


class ExternalSkillFacadeRouteTests(unittest.TestCase):
    def _client(self):
        from app.api.deps import get_db
        from app.api.v1.external import require_external_auth, router
        from app.services.external_skill_facade_service import ExternalAuthContext

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: MagicMock()
        app.dependency_overrides[require_external_auth] = lambda: ExternalAuthContext(
            "key-1", "tenant-1", ["production"], []
        )
        return TestClient(app, raise_server_exceptions=False)

    def test_missing_idempotency_key_returns_validation_error(self):
        client = self._client()
        resp = client.post(
            "/external/skill-runs",
            json={"external_skill_id": "general_json_skill.v1", "input": {}, "options": {}},
            headers={"Authorization": "Bearer esk_test"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"]["error"], "REQUEST_VALIDATION_FAILED")

    @patch("app.api.v1.external.create_external_run")
    def test_oversized_request_is_rejected_before_service_call(self, mock_create_run):
        client = self._client()
        with patch("app.api.v1.external.MAX_TOTAL_REQUEST_BYTES", 10):
            resp = client.post(
                "/external/skill-runs",
                json={"external_skill_id": "general_json_skill.v1", "input": {"q": "too long"}, "options": {}},
                headers={"Authorization": "Bearer esk_test", "Idempotency-Key": "idem-1"},
            )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"]["error"], "REQUEST_VALIDATION_FAILED")
        mock_create_run.assert_not_called()

    @patch("app.api.v1.external.create_external_run")
    def test_streaming_request_without_content_length_reaches_service(self, mock_create_run):
        mock_create_run.return_value = {"external_run_id": "run-1", "status": "accepted"}
        client = self._client()

        def body():
            yield b'{"external_skill_id":"general_json_skill.v1","input":{},"options":{}}'

        resp = client.post(
            "/external/skill-runs",
            content=body(),
            headers={
                "Authorization": "Bearer esk_test",
                "Content-Type": "application/json",
                "Idempotency-Key": "idem-stream",
            },
        )

        self.assertEqual(resp.status_code, 200)
        mock_create_run.assert_called_once()

    def test_invalid_uuid_route_validation(self):
        client = self._client()
        resp = client.get("/external/skill-runs/not-a-uuid", headers={"Authorization": "Bearer esk_test"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"]["error"], "REQUEST_VALIDATION_FAILED")

    @patch("app.api.v1.external.list_external_skills", return_value={"skills": []})
    def test_list_skills_route(self, _mock_list):
        client = self._client()
        resp = client.get("/external/skills", headers={"Authorization": "Bearer esk_test"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"skills": []})


if __name__ == "__main__":
    unittest.main()
