from __future__ import annotations

import inspect
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


class GeneralFileSkillCreateRunTests(unittest.TestCase):
    def _ctx(self):
        from app.services.external_skill_facade_service import ExternalAuthContext

        return ExternalAuthContext(
            api_key_id="key-1",
            tenant_id="tenant-1",
            allowed_modes=["production", "sandbox"],
            scopes=[],
        )

    def _general_file_exposure(self, allowed_content_types: list[str] | None = None):
        allowed = allowed_content_types or ["application/pdf"]
        return {
            "exposure_id": "exp-file-1",
            "tenant_id": "tenant-1",
            "external_skill_id": "insurance_appeal.v1",
            "display_name": "Insurance Appeal",
            "skill_id": "skill-1",
            "skill_version_id": "ver-1",
            "adapter_kind": "general_file_skill",
            "input_schema_json": "{}",
            "output_schema_json": "{}",
            "file_policy_json": json.dumps({"max_files": 5, "allowed_content_types": allowed}),
            "runtime_options_json": "{}",
        }

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_general_file_skill_accepts_one_to_five_pdf_artifacts(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import ExternalFilePayload, create_external_run

        mock_fetch_one.side_effect = [None, self._general_file_exposure()]
        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "app.services.external_skill_facade_service.get_settings",
            return_value=SimpleNamespace(
                external_artifact_root=Path(tmpdir),
                external_facade_global_active_run_limit=0,
                external_facade_active_freshness_minutes=30,
            ),
        ):
            response = create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-file-task",
                envelope={
                    "external_skill_id": "insurance_appeal.v1",
                    "input": {"text": "请生成医保申诉材料"},
                    "options": {"mode": "production"},
                },
                files=[
                    ExternalFilePayload("case-1", "case-1.pdf", "application/pdf", b"%PDF-1\nbody"),
                    ExternalFilePayload("case-2", "case-2.pdf", "application/pdf", b"%PDF-2\nbody"),
                ],
            )

            self.assertEqual(response["status"], "accepted")
            artifact_inserts = [
                call
                for call in mock_execute.call_args_list
                if "INSERT INTO external_run_artifacts" in call.args[1]
            ]
            self.assertEqual(len(artifact_inserts), 2)
            self.assertEqual(len([path for path in Path(tmpdir).rglob("*") if path.is_file()]), 2)

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_general_file_skill_accepts_non_pdf_when_file_policy_allows_it(self, mock_fetch_one, mock_execute):
        from app.services.external_skill_facade_service import ExternalFilePayload, create_external_run

        mock_fetch_one.side_effect = [
            None,
            self._general_file_exposure(allowed_content_types=["application/vnd.sqlite3", "text/plain"]),
        ]
        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "app.services.external_skill_facade_service.get_settings",
            return_value=SimpleNamespace(
                external_artifact_root=Path(tmpdir),
                external_facade_global_active_run_limit=0,
                external_facade_active_freshness_minutes=30,
            ),
        ):
            response = create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-sqlite-task",
                envelope={
                    "external_skill_id": "insurance_appeal.v1",
                    "input": {"text": "违规通知：一次性耗材收费数量不符"},
                    "options": {"mode": "production"},
                },
                files=[
                    ExternalFilePayload("enc-db", "ENC-001.sqlite", "application/vnd.sqlite3", b"SQLite format 3\x00"),
                    ExternalFilePayload("notice", "notice.txt", "text/plain", b"notice text"),
                ],
            )

            self.assertEqual(response["status"], "accepted")
            artifact_inserts = [
                call
                for call in mock_execute.call_args_list
                if "INSERT INTO external_run_artifacts" in call.args[1]
            ]
            self.assertEqual(len(artifact_inserts), 2)

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_general_file_skill_rejects_more_than_five_files_before_staging(self, mock_fetch_one):
        from app.services.external_skill_facade_service import (
            ExternalFacadeError,
            ExternalFilePayload,
            create_external_run,
        )

        mock_fetch_one.side_effect = [None, self._general_file_exposure()]
        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-six-files",
                envelope={"external_skill_id": "insurance_appeal.v1", "input": {}, "options": {}},
                files=[
                    ExternalFilePayload(f"case-{index}", f"case-{index}.pdf", "application/pdf", b"%PDF")
                    for index in range(6)
                ],
            )

        self.assertEqual(ctx.exception.code, "REQUEST_VALIDATION_FAILED")
        self.assertIn("at most 5", ctx.exception.message)

    @patch("app.services.external_skill_facade_service.get_settings")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_global_active_cap_uses_fresh_external_runs(self, mock_fetch_one, mock_settings):
        from app.services.external_skill_facade_service import ExternalFacadeError, _enforce_global_active_run_cap

        mock_settings.return_value = SimpleNamespace(
            external_facade_global_active_run_limit=2,
            external_facade_active_freshness_minutes=15,
        )
        mock_fetch_one.return_value = {"active_count": 2}

        with self.assertRaises(ExternalFacadeError) as ctx:
            _enforce_global_active_run_cap(MagicMock())

        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(ctx.exception.code, "EXTERNAL_CAPACITY_EXCEEDED")
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("status IN ('accepted', 'running')", sql)
        self.assertIn("COALESCE(worker_heartbeat_at, started_at, created_at)", sql)
        self.assertIn("interval '1 minute'", sql)

    @patch("app.services.external_skill_facade_service.get_settings")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_global_active_cap_allows_under_limit_and_zero_limit(self, mock_fetch_one, mock_settings):
        from app.services.external_skill_facade_service import _enforce_global_active_run_cap

        mock_settings.return_value = SimpleNamespace(
            external_facade_global_active_run_limit=2,
            external_facade_active_freshness_minutes=15,
        )
        mock_fetch_one.return_value = {"active_count": 1}
        _enforce_global_active_run_cap(MagicMock())
        self.assertEqual(mock_fetch_one.call_count, 1)

        mock_fetch_one.reset_mock()
        mock_settings.return_value = SimpleNamespace(
            external_facade_global_active_run_limit=0,
            external_facade_active_freshness_minutes=15,
        )
        _enforce_global_active_run_cap(MagicMock())
        mock_fetch_one.assert_not_called()

    @patch("app.services.external_skill_facade_service.get_settings")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_global_active_cap_stale_rows_outside_window_do_not_block(self, mock_fetch_one, mock_settings):
        from app.services.external_skill_facade_service import _enforce_global_active_run_cap

        mock_settings.return_value = SimpleNamespace(
            external_facade_global_active_run_limit=2,
            external_facade_active_freshness_minutes=15,
        )
        mock_fetch_one.return_value = {"active_count": 0}

        _enforce_global_active_run_cap(MagicMock())

        self.assertEqual(mock_fetch_one.call_args.args[2], (15,))
        self.assertIn("> now() - (%s * interval '1 minute')", mock_fetch_one.call_args.args[1])

    def test_general_file_skill_cancel_guarantee_matches_readiness_contract(self):
        from app.services.external_skill_facade_service import _cancel_guarantee

        self.assertEqual(_cancel_guarantee("general_file_skill")["running_compute"], "none")


class GeneralFileSkillAdapterTests(unittest.TestCase):
    def _run_row(self):
        return {
            "external_run_id": "ext-1",
            "tenant_id": "tenant-1",
            "facade_user_id": "external_facade:tenant-1",
            "exposure_id": "exp-file-1",
            "skill_id": "skill-1",
            "skill_version_id": "ver-1",
            "request_json": json.dumps(
                {
                    "input": {"text": "请根据病历生成医保申诉"},
                    "options": {"tone": "formal"},
                }
            ),
            "runtime_options_json": "{}",
        }

    def _artifact(self, artifact_id: str = "artifact-1") -> dict:
        return {"artifact_id": artifact_id, "content_type": "application/pdf", "storage_key": f"runs/{artifact_id}.pdf"}

    @patch("app.services.general_task_service.submit_external_general_file_task")
    @patch("app.external.adapters._import_external_artifact_as_file")
    def test_submit_imports_files_and_calls_single_general_helper(self, mock_import, mock_submit):
        from app.external.adapters import GeneralFileSkillAdapter

        mock_import.side_effect = [
            {"file_id": "file-1", "stored_path": "/tmp/file-1.pdf"},
            {"file_id": "file-2", "stored_path": "/tmp/file-2.pdf"},
        ]
        mock_submit.return_value = {"kind": "general_run", "run_id": "general-run-1"}

        ref = GeneralFileSkillAdapter().submit_or_run(
            MagicMock(),
            self._run_row(),
            [
                {"artifact_id": "artifact-1", "content_type": "application/vnd.sqlite3", "storage_key": "runs/a.sqlite"},
                {"artifact_id": "artifact-2", "content_type": "text/plain", "storage_key": "runs/b.txt"},
            ],
        )

        self.assertEqual(ref.kind, "general_run")
        self.assertEqual(ref.run_id, "general-run-1")
        self.assertEqual(mock_import.call_count, 2)
        helper_kwargs = mock_submit.call_args.kwargs
        self.assertNotIn("runtime_origin", helper_kwargs)
        self.assertEqual(helper_kwargs["external_run_id"], "ext-1")
        self.assertEqual(helper_kwargs["skill_version_id"], "ver-1")
        self.assertEqual(helper_kwargs["imported_file_ids"], ["file-1", "file-2"])
        self.assertEqual(helper_kwargs["request_options"], {"tone": "formal"})

    @patch("app.services.general_task_service.submit_external_general_file_task")
    @patch("app.external.adapters._import_external_artifact_as_file")
    def test_submit_cleans_imported_files_when_general_helper_fails(self, mock_import, mock_submit):
        from app.external.adapters import GeneralFileSkillAdapter

        with tempfile.TemporaryDirectory() as tmpdir:
            imported_path = Path(tmpdir) / "copied.pdf"
            imported_path.write_bytes(b"%PDF-1")
            mock_import.return_value = {"file_id": "file-1", "stored_path": str(imported_path)}
            mock_submit.side_effect = RuntimeError("helper failed")

            with self.assertRaises(RuntimeError):
                GeneralFileSkillAdapter().submit_or_run(
                    MagicMock(),
                    self._run_row(),
                    [self._artifact()],
                )

            self.assertFalse(imported_path.exists())

    @patch("app.external.adapters._import_external_artifact_as_file")
    def test_submit_cleans_files_imported_before_partial_import_failure(self, mock_import):
        from app.external.adapters import GeneralFileSkillAdapter

        with tempfile.TemporaryDirectory() as tmpdir:
            first_path = Path(tmpdir) / "first.pdf"
            second_path = Path(tmpdir) / "second.pdf"
            first_path.write_bytes(b"%PDF-1")
            second_path.write_bytes(b"%PDF-2")
            mock_import.side_effect = [
                {"file_id": "file-1", "stored_path": str(first_path)},
                {"file_id": "file-2", "stored_path": str(second_path)},
                RuntimeError("third import failed"),
            ]
            conn = MagicMock()

            with self.assertRaises(RuntimeError):
                GeneralFileSkillAdapter().submit_or_run(
                    conn,
                    self._run_row(),
                    [self._artifact("a"), self._artifact("b"), self._artifact("c")],
                )

            self.assertFalse(first_path.exists())
            self.assertFalse(second_path.exists())
            update_sql = "\n".join(call.args[0] for call in conn.execute.call_args_list)
            self.assertIn("UPDATE files", update_sql)
            self.assertIn("source_channel = 'external_facade'", update_sql)

    @patch("app.services.general_task_service.submit_external_general_file_task")
    @patch("app.external.adapters._import_external_artifact_as_file")
    def test_submit_strips_hostile_request_options_before_general_helper(self, mock_import, mock_submit):
        from app.external.adapters import GeneralFileSkillAdapter

        run_row = self._run_row()
        run_row["request_json"] = json.dumps(
            {
                "input": {"input_text": "hello"},
                "options": {
                    "tone": "formal",
                    "selected_skill_ids": ["skill-evil"],
                    "kb_doc_ids": ["doc-evil"],
                    "launch_contract_overrides": {"x": 1},
                    "kb_scope": {"doc_ids": ["doc-1"]},
                    "runtime_origin": "internal",
                    "_internal_key": "secret",
                },
            }
        )
        mock_import.return_value = {"file_id": "file-1", "stored_path": "/tmp/file-1.pdf"}
        mock_submit.return_value = {"kind": "general_run", "run_id": "general-run-1"}

        GeneralFileSkillAdapter().submit_or_run(MagicMock(), run_row, [self._artifact()])

        self.assertEqual(mock_submit.call_args.kwargs["request_options"], {"tone": "formal"})

    @patch("app.external.adapters.fetch_one")
    @patch("app.external.adapters.require_local_path")
    def test_reusable_imported_artifact_uses_storage_resolver(self, mock_require_local_path, mock_fetch_one):
        from app.external.adapters import _reusable_imported_artifact_file

        with tempfile.TemporaryDirectory() as tmpdir:
            imported_path = Path(tmpdir) / "imported.pdf"
            imported_path.write_bytes(b"%PDF-1")
            mock_require_local_path.return_value = imported_path
            mock_fetch_one.return_value = {
                "file_id": "file-1",
                "original_name": "imported.pdf",
                "stored_path": "/legacy/storage/uploads/imported.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/file-1.pdf",
                "source_channel": "external_facade",
                "lifecycle_status": "active",
            }

            reusable = _reusable_imported_artifact_file(
                MagicMock(),
                self._run_row(),
                {"artifact_id": "artifact-1", "imported_file_id": "file-1"},
            )

        self.assertEqual(reusable["file_id"], "file-1")
        mock_require_local_path.assert_called_once_with(mock_fetch_one.return_value)

    def test_external_general_file_helper_strips_runtime_origin_option(self):
        from app.services.general_task_service import _sanitize_external_general_file_options

        self.assertEqual(
            _sanitize_external_general_file_options(
                {"tone": "formal", "runtime_origin": "internal", "_secret": True}
            ),
            {"tone": "formal"},
        )

    @patch("app.external.adapters.fetch_one")
    def test_general_result_projection_strips_internal_ids(self, mock_fetch_one):
        from app.external.adapters import GeneralJsonSkillAdapter

        mock_fetch_one.return_value = {
            "status": "success",
            "output": "",
            "output_object_json": json.dumps(
                {
                    "answer": "ok",
                    "general_run_id": "general-run-1",
                    "nested": {"file_id": "file-1", "visible": True},
                    "items": [{"name": "kept", "storage_key": "uploads/private.pdf"}],
                }
            ),
            "ended_at": "done-at",
        }

        result = GeneralJsonSkillAdapter().sync_status(
            MagicMock(),
            {"internal_run_ref_json": json.dumps({"kind": "general_run", "run_id": "general-run-1"})},
        )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["answer"], "ok")
        self.assertNotIn("general_run_id", result.result_json)
        self.assertEqual(result.result_json["nested"], {"visible": True})
        self.assertEqual(result.result_json["items"], [{"name": "kept"}])


class ExternalFacadeGeneralRuntimeFileResolverTests(unittest.TestCase):
    def _run_row(self, **overrides):
        row = {
            "run_id": "general-run-1",
            "external_run_id": "ext-1",
            "runtime_origin": "external_facade",
            "input_files_json": json.dumps(["file-1"]),
            "user_id": "external_facade:tenant-1",
        }
        row.update(overrides)
        return row

    @patch("app.services.general_task_service.require_local_path", return_value="/tmp/file-1.pdf")
    @patch("app.services.general_task_service.fetch_all")
    @patch("app.services.general_task_service.fetch_one")
    def test_external_resolver_requires_reverse_link_origin_owner_and_frozen_file_ids(
        self,
        mock_fetch_one,
        mock_fetch_all,
        _mock_require_local_path,
    ):
        from app.services.general_task_service import _resolve_external_facade_runtime_files_with_warnings

        mock_fetch_one.return_value = self._run_row()
        mock_fetch_all.return_value = [
            {
                "file_id": "file-1",
                "stored_path": "/tmp/file-1.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/private.pdf",
                "original_name": "case.pdf",
            }
        ]

        rows, warnings = _resolve_external_facade_runtime_files_with_warnings(
            MagicMock(),
            run_id="general-run-1",
            external_run_id="ext-1",
            file_ids=["file-1"],
            user_id="external_facade:tenant-1",
        )

        self.assertEqual(warnings, [])
        self.assertEqual(rows[0]["file_id"], "file-1")
        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("source_channel = 'external_facade'", sql)
        self.assertIn("owner_user_id = %s", sql)

        with self.assertRaisesRegex(ValueError, "not part of this run"):
            _resolve_external_facade_runtime_files_with_warnings(
                MagicMock(),
                run_id="general-run-1",
                external_run_id="ext-1",
                file_ids=["file-2"],
                user_id="external_facade:tenant-1",
            )

    @patch("app.services.general_task_service.fetch_all")
    @patch("app.services.general_task_service.fetch_one")
    def test_external_resolver_fail_closed_negative_paths(self, mock_fetch_one, mock_fetch_all):
        from app.services.general_task_service import _resolve_external_facade_runtime_files_with_warnings

        cases = [
            (None, "external facade general run not found"),
            (self._run_row(external_run_id="other-ext"), "reverse link mismatch"),
            (self._run_row(runtime_origin="internal"), "runtime origin mismatch"),
            (self._run_row(user_id="someone-else"), "owner mismatch"),
        ]
        for row, message in cases:
            with self.subTest(message=message):
                mock_fetch_one.return_value = row
                mock_fetch_all.reset_mock()
                with self.assertRaisesRegex(ValueError, message):
                    _resolve_external_facade_runtime_files_with_warnings(
                        MagicMock(),
                        run_id="general-run-1",
                        external_run_id="ext-1",
                        file_ids=["file-1"],
                        user_id="external_facade:tenant-1",
                    )
                mock_fetch_all.assert_not_called()

    @patch("app.services.general_task_service.fetch_all")
    @patch("app.services.general_task_service.fetch_one")
    def test_external_resolver_fails_when_file_row_not_external_facade_visible(
        self,
        mock_fetch_one,
        mock_fetch_all,
    ):
        from app.services.general_task_service import _resolve_external_facade_runtime_files_with_warnings

        mock_fetch_one.return_value = self._run_row()
        mock_fetch_all.return_value = []

        with self.assertRaisesRegex(ValueError, "was not found or is not visible"):
            _resolve_external_facade_runtime_files_with_warnings(
                MagicMock(),
                run_id="general-run-1",
                external_run_id="ext-1",
                file_ids=["file-1"],
                user_id="external_facade:tenant-1",
            )

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("source_channel = 'external_facade'", sql)
        self.assertIn("lifecycle_status = 'active'", sql)

    @patch("app.services.general_task_service.require_local_path", return_value="/tmp/internal.pdf")
    @patch("app.services.general_task_service.fetch_all")
    def test_internal_runtime_resolver_still_excludes_external_facade_files(
        self,
        mock_fetch_all,
        _mock_require_local_path,
    ):
        from app.services.general_task_service import _resolve_runtime_files_with_warnings

        mock_fetch_all.return_value = [
            {
                "file_id": "file-1",
                "stored_path": "/tmp/internal.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/internal.pdf",
                "original_name": "internal.pdf",
            }
        ]

        rows, warnings = _resolve_runtime_files_with_warnings(
            MagicMock(),
            ["file-1"],
            "user-1",
            is_admin=False,
        )

        self.assertEqual(warnings, [])
        self.assertEqual(rows[0]["file_id"], "file-1")
        self.assertIn("COALESCE(source_channel, '') <> 'external_facade'", mock_fetch_all.call_args.args[1])

    def test_public_create_general_task_does_not_expose_runtime_origin(self):
        from app.services import general_task_service as service

        self.assertNotIn("runtime_origin", inspect.signature(service.create_general_task).parameters)
        helper_source = inspect.getsource(service.submit_external_general_file_task)
        insert_source = inspect.getsource(service._insert_general_run)
        self.assertIn("runtime_origin=_EXTERNAL_FACADE_RUNTIME_ORIGIN", helper_source)
        self.assertIn("runtime_origin", insert_source)

    def test_production_code_has_single_external_facade_runtime_origin_write_site(self):
        app_root = Path(__file__).resolve().parents[2] / "app"
        matches: list[str] = []
        for path in app_root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "runtime_origin=_EXTERNAL_FACADE_RUNTIME_ORIGIN" in text:
                matches.append(str(path.relative_to(app_root)))

        self.assertEqual(matches, ["services/general_task_service.py"])
