from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.database import dumps_json
from app.schemas.auth import CurrentUser


class TableBatchAuthoringReadinessServiceTests(unittest.TestCase):
    def test_figure_warning_does_not_block_table_structure_readiness(self) -> None:
        from app.services.document_ingest_contract import WARNING_FIGURE_STRUCTURE_UNVERIFIED
        from app.services.table_batch_authoring_readiness_service import structure_capability_warnings

        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_all",
            return_value=[{
                "doc_id": "doc-with-figure",
                "availability_state": "ready_with_warnings",
                "ingest_warning_codes_json": dumps_json([WARNING_FIGURE_STRUCTURE_UNVERIFIED]),
            }],
        ):
            self.assertEqual([], structure_capability_warnings(object(), "skill-1"))

    def _fetch_sequence(self, rows):
        state = {"idx": 0}

        def _fetch_one(_conn, _query, _params=None):
            idx = state["idx"]
            state["idx"] += 1
            if idx < len(rows):
                return rows[idx]
            return None

        return _fetch_one

    def _user(self) -> CurrentUser:
        return CurrentUser(
            user_id="user-1",
            role="admin",
            display_name="Reviewer",
            auth_method="debug",
            department="pharmacy",
        )

    def _skill(self) -> dict:
        return {
            "skill_id": "skill-1",
            "execution_profile": "medical_strict",
            "applicable_review_type": "ppi_medication_review",
            "department_id": "pharmacy",
        }

    def _version(self) -> dict:
        return {
            "skill_version_id": "version-1",
            "runtime_adapter": "clinical_table_batch",
            "package_id": "canonical-ppi-table-batch-package",
            "method_compile_hash": "sha256:method",
            "catalog_id": "catalog-1",
            "catalog_version": "1.0.0",
            "catalog_hash": "sha256:catalog",
            "facts_contract_id": "facts-1",
            "report_template_id": "report-1",
        }

    def test_rejects_non_package_backed_version(self) -> None:
        from app.services.table_batch_authoring_readiness_service import run_table_batch_authoring_readiness

        rows = [self._skill(), {"runtime_adapter": "clinical_table_batch", "package_id": ""}]
        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_one",
            side_effect=self._fetch_sequence(rows),
        ):
            with self.assertRaisesRegex(ValueError, "table_batch_package_version_required"):
                run_table_batch_authoring_readiness(object(), skill_id="skill-1", file_id="file-1", user=self._user())

    def test_rejects_missing_test_file(self) -> None:
        from app.services.table_batch_authoring_readiness_service import run_table_batch_authoring_readiness

        rows = [self._skill(), self._version(), None]
        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_one",
            side_effect=self._fetch_sequence(rows),
        ):
            with self.assertRaisesRegex(ValueError, "test_file_not_found"):
                run_table_batch_authoring_readiness(object(), skill_id="skill-1", file_id="file-1", user=self._user())

    def test_rejects_missing_reference_kb(self) -> None:
        from app.services.table_batch_authoring_readiness_service import run_table_batch_authoring_readiness

        rows = [self._skill(), self._version(), {"file_id": "file-1", "file_sha256": "sha256:file"}]
        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_one",
            side_effect=self._fetch_sequence(rows),
        ), patch("app.services.table_batch_authoring_readiness_service.fetch_all", return_value=[]):
            with self.assertRaisesRegex(ValueError, "reference_kb_required"):
                run_table_batch_authoring_readiness(object(), skill_id="skill-1", file_id="file-1", user=self._user())

    def test_success_records_approved_method_dryrun_and_updates_version(self) -> None:
        from app.services.table_batch_authoring_readiness_service import run_table_batch_authoring_readiness

        run_id = "run-table-batch-readiness-runhex"
        report = {
            "schema_version": "v2",
            "summary": {
                "total_patients": 1,
                "total_prescriptions": 2,
                "rules_triggered": {"ddi_pair_hit": 1},
            },
            "human_facing_views": {"issue_only_table": [{"patient_id": "p-1"}]},
        }
        rows = [
            self._skill(),
            self._version(),
            {"file_id": "file-1", "file_sha256": "sha256:file"},
            {
                "result_schema_version": "table_batch_report_v2",
                "analysis_result_json": dumps_json({"table_batch_report": report}),
            },
        ]
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_one",
            side_effect=self._fetch_sequence(rows),
        ), patch(
            "app.services.table_batch_authoring_readiness_service.fetch_all",
            return_value=[{"doc_id": "doc-1"}],
        ), patch(
            "app.services.table_batch_authoring_readiness_service._resolve_selected_skill_snapshots",
            return_value=[{"skill_id": "skill-1", "skill_version_id": "version-1"}],
        ), patch(
            "app.services.table_batch_authoring_readiness_service._build_workflow_state",
            return_value={"run_id": run_id},
        ), patch(
            "app.services.table_batch_authoring_readiness_service.run_engine_workflow",
            return_value={"status": "success"},
        ), patch(
            "app.services.table_batch_authoring_readiness_service.execute",
            side_effect=_record_execute,
        ), patch(
            "app.services.table_batch_authoring_readiness_service.utc_now_iso",
            return_value="2026-05-11T00:00:00+00:00",
        ), patch(
            "app.services.table_batch_authoring_readiness_service.uuid.uuid4",
            side_effect=[
                SimpleNamespace(hex="runhex"),
                SimpleNamespace(hex="casehex"),
                SimpleNamespace(hex="casefilehex"),
            ],
        ):
            result = run_table_batch_authoring_readiness(object(), skill_id="skill-1", file_id="file-1", user=self._user())

        self.assertTrue(result["approved"])
        self.assertEqual(result["run_id"], run_id)
        self.assertTrue(str(result["fixture_set_hash"]).startswith("sha256:"))
        dryrun_insert = next(item for item in executed if "INSERT INTO method_dryrun_runs" in item[0])
        dryrun_params = dryrun_insert[1]
        self.assertEqual(dryrun_params[0], run_id)
        self.assertEqual(dryrun_params[1], "version-1")
        self.assertEqual(dryrun_params[7], "sha256:method")
        self.assertTrue(str(dryrun_params[8]).startswith("sha256:"))
        self.assertEqual(dryrun_params[12], "approved")
        self.assertEqual(dryrun_params[15], "2026-05-11T00:00:00+00:00")
        self.assertEqual(dryrun_params[16], "user-1")
        version_update = next(item for item in executed if item[0].startswith("UPDATE skill_versions SET last_dryrun_run_id"))
        self.assertEqual(version_update[1], (run_id, "2026-05-11T00:00:00+00:00", "version-1"))

    def test_get_report_returns_authoring_dryrun_business_views(self) -> None:
        from app.services.table_batch_authoring_readiness_service import get_table_batch_authoring_readiness_report

        report = {
            "schema_version": "v2",
            "summary": {"total_patients": 10, "total_prescriptions": 19},
            "human_facing_views": {
                "business_summary": {
                    "reviewed_patient_count": 10,
                    "reviewed_prescription_count": 19,
                    "rule_hit_patient_count": 10,
                    "rule_hit_prescription_count": 19,
                },
                "prescription_screening_table": [{"serial_no": "1"}],
                "rule_hit_detail_table": [{"serial_no": "1"}],
            },
        }
        rows = [
            {
                "run_id": "run-1",
                "status": "success",
                "error_text": None,
                "result_schema_version": "table_batch_report_v2",
                "analysis_result_json": dumps_json({"table_batch_report": report}),
                "created_at": "2026-05-11T00:00:00+00:00",
                "ended_at": "2026-05-11T00:00:05+00:00",
            },
            {
                "run_id": "run-1",
                "skill_version_id": "version-1",
                "method_compile_hash": "sha256:method",
                "fixture_set_hash": "sha256:fixture",
                "dryrun_status": "approved",
                "approved_at": "2026-05-11T00:00:06+00:00",
                "approved_by": "user-1",
                "updated_at": "2026-05-11T00:00:06+00:00",
            },
        ]

        with patch(
            "app.services.table_batch_authoring_readiness_service.fetch_one",
            side_effect=self._fetch_sequence(rows),
        ):
            result = get_table_batch_authoring_readiness_report(object(), skill_id="skill-1", run_id="run-1")

        self.assertEqual(result["run_id"], "run-1")
        self.assertEqual(result["result_schema_version"], "table_batch_report_v2")
        self.assertEqual(result["dryrun_status"], "approved")
        self.assertEqual(result["fixture_set_hash"], "sha256:fixture")
        self.assertEqual(result["summary"]["total_patients"], 10)
        self.assertEqual(result["human_facing_views"]["business_summary"]["rule_hit_prescription_count"], 19)

    def test_get_report_rejects_missing_authoring_dryrun(self) -> None:
        from app.services.table_batch_authoring_readiness_service import get_table_batch_authoring_readiness_report

        with patch("app.services.table_batch_authoring_readiness_service.fetch_one", return_value=None):
            with self.assertRaisesRegex(ValueError, "table_batch_dryrun_not_found"):
                get_table_batch_authoring_readiness_report(object(), skill_id="skill-1", run_id="run-missing")

    def test_get_report_rejects_schema_mismatch(self) -> None:
        from app.services.table_batch_authoring_readiness_service import get_table_batch_authoring_readiness_report

        row = {
            "run_id": "run-1",
            "status": "success",
            "error_text": None,
            "result_schema_version": "legacy_report_v1",
            "analysis_result_json": dumps_json({"table_batch_report": {"schema_version": "v2"}}),
            "created_at": "2026-05-11T00:00:00+00:00",
            "ended_at": "2026-05-11T00:00:05+00:00",
        }
        with patch("app.services.table_batch_authoring_readiness_service.fetch_one", return_value=row):
            with self.assertRaisesRegex(ValueError, "table_batch_readiness_report_schema_mismatch"):
                get_table_batch_authoring_readiness_report(object(), skill_id="skill-1", run_id="run-1")

    def test_get_report_rejects_missing_table_batch_report(self) -> None:
        from app.services.table_batch_authoring_readiness_service import get_table_batch_authoring_readiness_report

        row = {
            "run_id": "run-1",
            "status": "success",
            "error_text": None,
            "result_schema_version": "table_batch_report_v2",
            "analysis_result_json": dumps_json({"table_batch_report": {"schema_version": "v1"}}),
            "created_at": "2026-05-11T00:00:00+00:00",
            "ended_at": "2026-05-11T00:00:05+00:00",
        }
        with patch("app.services.table_batch_authoring_readiness_service.fetch_one", return_value=row):
            with self.assertRaisesRegex(ValueError, "table_batch_readiness_report_missing"):
                get_table_batch_authoring_readiness_report(object(), skill_id="skill-1", run_id="run-1")


if __name__ == "__main__":
    unittest.main()
