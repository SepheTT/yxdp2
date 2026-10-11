from __future__ import annotations

import hashlib
import os
import sys
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.v1.skill_platform import SkillPlatformCreateDraftRequest, create_skill_platform_draft
from app.core.config import get_settings
from app.core.database import (
    dumps_json,
    execute,
    fetch_one,
    get_conn,
    init_db,
    loads_json,
    utc_now_iso,
)
from app.core.storage import (
    STORAGE_BACKEND_LOCAL,
    STORAGE_STATUS_AVAILABLE,
    build_file_storage_key,
    get_storage,
)
from app.graph.profile_router import run_engine_workflow
from app.schemas.auth import CurrentUser
from app.services.ppi_rule_asset_bootstrap import bootstrap_ppi_rule_assets
from app.services.report_export_service import render_table_batch_report_markdown
from app.services.review_service import _build_workflow_state, _resolve_selected_skill_snapshots
from tests.support.pg_temp_schema import clear_runtime_caches, set_up_temp_pg_schema, tear_down_temp_pg_schema


_PPI_PRODUCT_ID = "clinical_table_batch_review"
_PPI_PACKAGE_ID = "canonical-ppi-table-batch-package"
_REVIEW_TYPE = "ppi_medication_review"


class SkillPlatformTableBatchRunSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        cls._orig_pg_schema = os.environ.get("PG_SCHEMA")
        cls.addClassCleanup(cls._restore_runtime_env)
        os.environ["LLM_MOCK_MODE"] = "true"
        # The workflow requires published DB rule cards as well as package files.
        # A private schema prevents other suites' seeds from masking missing fixtures.
        cls.addClassCleanup(tear_down_temp_pg_schema, cls)
        set_up_temp_pg_schema(cls, prefix="ppi_table_smoke")
        os.environ["PG_SCHEMA"] = cls.schema
        clear_runtime_caches()
        # Retrieval tables follow PG_SCHEMA; create them inside the private schema too.
        init_db()

    @classmethod
    def _restore_runtime_env(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        if cls._orig_pg_schema is None:
            os.environ.pop("PG_SCHEMA", None)
        else:
            os.environ["PG_SCHEMA"] = cls._orig_pg_schema
        clear_runtime_caches()

    @contextmanager
    def _default_runtime_env(self):
        keys = (
            "FEATURE_PRODUCT_REGISTRY_V1",
            "FEATURE_PRODUCT_REGISTRY_LLM_INTENT",
            "FEATURE_CLINICAL_TABLE_BATCH",
            "FILE_RESOLVER_MODE",
        )
        saved = {key: os.environ.pop(key) for key in keys if key in os.environ}
        os.environ["FILE_RESOLVER_MODE"] = "legacy"
        with patch("app.core.config._load_env_file"):
            get_settings.cache_clear()
            try:
                yield
            finally:
                for key in keys:
                    os.environ.pop(key, None)
                os.environ.update(saved)
                get_settings.cache_clear()

    def _current_user(self) -> CurrentUser:
        return CurrentUser(
            user_id="pr38-table-batch-run-smoke-user",
            role="admin",
            display_name="PR38 Table Batch Run Smoke",
            auth_method="debug",
            department="pharmacy",
        )

    def _confirmation_answers(self) -> dict[str, Any]:
        return {
            "table_sheet_name": "处方点评工作表",
            "table_column_mapping": {
                "patient_id": "序号",
                "medications.raw_name": "通用名称",
                "medications.dose": "单次剂量",
                "medications.frequency": "频次",
                "diagnoses": "诊断",
            },
        }

    def _write_five_dimension_workbook(self, path: Path) -> None:
        wb = Workbook()
        ws = wb.active
        ws.title = "处方点评工作表"
        ws.append(["序号", "患者姓名", "年龄", "通用名称", "单次剂量", "频次", "给药途径", "诊断"])
        ws.append(["p-indication", "张三", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "头痛"])
        ws.append(["p-selection", "李四", "45岁", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流；肝功能不全"])
        ws.append(["p-dose", "王五", "45岁", "泮托拉唑钠肠溶片", "100mg", "qd", "口服", "胃食管反流"])
        ws.append(["p-duplicate", "赵六", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
        ws.append(["p-duplicate", "赵六", "45岁", "艾司奥美拉唑片", "20mg", "qd", "口服", "胃食管反流"])
        ws.append(["p-ddi", "钱七", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
        ws.append(["p-ddi", "钱七", "45岁", "华法林片", "2.5mg", "qd", "口服", "房颤"])
        ws.append(["p-ok", "孙八", "45岁", "兰索拉唑肠溶片", "20mg", "qd", "口服", "胃食管反流"])
        wb.save(path)

    def _reset_local_canonical_package_status(self, conn: Any) -> None:
        # The smoke is re-runnable on developer DBs where a prior manual test may
        # have left the canonical row in a non-compatible import state.
        execute(
            conn,
            """
            UPDATE skill_packages
               SET import_status = 'staged',
                   compatibility_status = 'compatible'
             WHERE package_id = %s
            """,
            (_PPI_PACKAGE_ID,),
        )

    def _create_package_backed_draft(self, conn: Any, user: CurrentUser) -> tuple[str, str]:
        response = create_skill_platform_draft(
            SkillPlatformCreateDraftRequest(
                intent="PPI 表格批量点评",
                hint={"product_id": _PPI_PRODUCT_ID},
                confirmation_answers=self._confirmation_answers(),
            ),
            conn=conn,
            current_user=user,
        )
        data = response["data"]
        return str(data["skill_id"]), str(data["skill_version_id"])

    def _insert_reference_kb_binding(self, conn: Any, *, skill_id: str, user_id: str) -> str:
        doc_id = f"kb-pr38-{uuid.uuid4().hex}"
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, version_label, source_file_id,
              upload_status, parse_status, index_status, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable, kb_tier
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                doc_id,
                "PR38 table-batch smoke reference",
                "guideline",
                "test",
                None,
                "success",
                "success",
                "success",
                now,
                "user",
                user_id,
                "test",
                True,
                "user",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (f"skb-pr38-{uuid.uuid4().hex}", skill_id, doc_id, "skill", True, 0, "reference", now),
        )
        return doc_id

    def _persist_workbook_file(self, conn: Any, workbook_path: Path, *, user_id: str) -> tuple[str, str]:
        file_id = f"file-pr38-{uuid.uuid4().hex}"
        storage_key = build_file_storage_key("test-table-batch-runs", file_id, workbook_path.name)
        payload = workbook_path.read_bytes()
        sha256 = hashlib.sha256(payload).hexdigest()
        storage = get_storage()
        storage.save(storage_key, payload)
        stored_path = str(storage.local_path(storage_key))
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO files(
              file_id, original_name, stored_path, file_sha256, file_size_bytes,
              uploaded_by, created_at, storage_backend, storage_key, storage_status,
              storage_last_checked_at, visibility_scope, owner_user_id, source_channel, lifecycle_status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                file_id,
                workbook_path.name,
                stored_path,
                sha256,
                len(payload),
                user_id,
                now,
                STORAGE_BACKEND_LOCAL,
                storage_key,
                STORAGE_STATUS_AVAILABLE,
                now,
                "user",
                user_id,
                "test",
                "active",
            ),
        )
        return file_id, storage_key

    def _insert_review_run(
        self,
        conn: Any,
        *,
        skill_id: str,
        file_id: str,
        user_id: str,
        reference_doc_id: str,
    ) -> str:
        run_id = f"run-pr38-{uuid.uuid4().hex}"
        case_id = f"case-pr38-{uuid.uuid4().hex}"
        now = utc_now_iso()
        selected_snapshots = _resolve_selected_skill_snapshots(conn, [skill_id], force_v1=True)
        runtime_options = {
            "_user_id": user_id,
            "_accessible_kb_doc_ids": [reference_doc_id],
            "selected_skill_ids": [skill_id],
            "strict_mode": True,
            "allow_case_only": True,
            "allow_insufficient_judgement": True,
            "skill_run_context": {
                "source": "skill_runs",
                "primary_skill_id": skill_id,
                "kb_scope": {"doc_ids": [reference_doc_id]},
                "data_source_scope": {"source": "uploaded_table"},
            },
        }
        execute(
            conn,
            """
            INSERT INTO review_cases(
              case_id, case_name, patient_id_masked, source_type,
              patient_context_json, case_status, case_version, owner_user_id, department_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                case_id,
                "PR38 table-batch run smoke",
                "TABLE-BATCH-SMOKE",
                "table_upload",
                dumps_json({"source": "pr38_smoke"}),
                "active",
                1,
                user_id,
                "pharmacy",
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (f"case-file-pr38-{uuid.uuid4().hex}", case_id, file_id, 0, now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(
              run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
              runner_scope, primary_skill_id, status, final_outcome, runtime_options_json,
              engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
              department_id, approval_status, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                case_id,
                dumps_json([_REVIEW_TYPE]),
                dumps_json([skill_id]),
                dumps_json(selected_snapshots),
                "case",
                skill_id,
                "running",
                "normal",
                dumps_json(runtime_options),
                "medical_strict",
                1,
                user_id,
                "user",
                "pharmacy",
                "none",
                now,
            ),
        )
        return run_id

    def _json(self, value: Any, default: Any) -> Any:
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            return loads_json(value, default)
        return default

    def test_package_backed_ppi_table_batch_draft_executes_real_workflow(self) -> None:
        user = self._current_user()
        storage_key = ""
        with self._default_runtime_env(), get_conn() as conn:
            try:
                # No reference chunks are seeded: this smoke still expects
                # needs_evidence, while exercising the real rule-asset gate.
                bootstrap_ppi_rule_assets(conn, owner_user_id=user.user_id)
                self._reset_local_canonical_package_status(conn)
                skill_id, version_id = self._create_package_backed_draft(conn, user)
                reference_doc_id = self._insert_reference_kb_binding(conn, skill_id=skill_id, user_id=user.user_id)

                tmp_path = Path(get_storage().local_path(
                    build_file_storage_key("test-table-batch-inputs", f"source-{uuid.uuid4().hex}", "ppi.xlsx")
                ))
                tmp_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    self._write_five_dimension_workbook(tmp_path)
                    file_id, storage_key = self._persist_workbook_file(conn, tmp_path, user_id=user.user_id)
                finally:
                    tmp_path.unlink(missing_ok=True)

                run_id = self._insert_review_run(
                    conn,
                    skill_id=skill_id,
                    file_id=file_id,
                    user_id=user.user_id,
                    reference_doc_id=reference_doc_id,
                )
                state = _build_workflow_state(conn, run_id)

                final_state = run_engine_workflow("medical_strict", conn, state)

                self.assertEqual(final_state["status"], "success", final_state.get("errors"))
                self.assertEqual(final_state["runtime_adapter"], "clinical_table_batch")
                self.assertEqual(final_state["product_id"], _PPI_PRODUCT_ID)
                self.assertEqual(final_state["expanded_table_sheet"]["source_file_id"], file_id)
                self.assertEqual(final_state["expanded_table_sheet"]["sheets"][0]["name"], "处方点评工作表")
                self.assertEqual(len(final_state["table_patient_facts"]), 6)
                self.assertEqual({finding["patient_id"] for finding in final_state["findings"]}, {
                    "p-indication",
                    "p-selection",
                    "p-dose",
                    "p-duplicate",
                    "p-ddi",
                })

                run = fetch_one(
                    conn,
                    """
                    SELECT status, result_schema_version, analysis_result_json
                      FROM review_runs
                     WHERE run_id = %s
                    """,
                    (run_id,),
                )
                self.assertIsNotNone(run)
                assert run is not None
                self.assertEqual(run["status"], "success")
                self.assertEqual(run["result_schema_version"], "table_batch_report_v2")
                analysis = self._json(run["analysis_result_json"], {})
                report = analysis["table_batch_report"]

                self.assertEqual(report["schema_version"], "v2")
                self.assertEqual(report["product_id"], _PPI_PRODUCT_ID)
                self.assertEqual(report["runtime_adapter"], "clinical_table_batch")
                self.assertEqual(report["summary"]["total_patients"], 6)
                self.assertEqual(report["summary"]["total_prescriptions"], 8)
                expected_groups = {
                    "indication_missing",
                    "drug_selection_review",
                    "duplicate_medication",
                    "dose_out_of_range",
                    "ddi_pair_hit",
                }
                for group in expected_groups:
                    self.assertEqual(report["summary"]["rules_triggered"][group], 1, group)
                self.assertEqual(report["summary"]["rules_triggered"]["drug_class_categorized"], 8)
                self.assertTrue(report["human_facing_views"]["full_machine_readable_preserved"])
                issue_only = report["human_facing_views"]["issue_only_table"]
                self.assertEqual({row["patient_id"] for row in issue_only}, {
                    "p-indication",
                    "p-selection",
                    "p-dose",
                    "p-duplicate",
                    "p-ddi",
                })
                self.assertNotIn("p-ok", {row["patient_id"] for row in issue_only})

                hits_by_patient = {patient["patient_id"]: patient["rule_hits"] for patient in report["patients"]}
                for patient_id, group in (
                    ("p-indication", "indication_missing"),
                    ("p-selection", "drug_selection_review"),
                    ("p-dose", "dose_out_of_range"),
                    ("p-duplicate", "duplicate_medication"),
                    ("p-ddi", "ddi_pair_hit"),
                ):
                    hits = hits_by_patient[patient_id][group]
                    self.assertEqual(len(hits), 1, (patient_id, group))
                    evidence = hits[0]["evidence"]["table_cell_evidences"]
                    self.assertTrue(evidence, (patient_id, group))
                    self.assertEqual(hits[0]["evidence_status"], "needs_evidence")
                    if group == "ddi_pair_hit":
                        self.assertIsInstance(hits[0]["clinical_action"], dict)
                        self.assertTrue(hits[0]["clinical_action"].get("management"))
                        self.assertTrue(hits[0]["clinical_action"].get("monitoring"))
                    else:
                        self.assertIsNone(hits[0]["clinical_action"])
                        self.assertIsInstance(hits[0]["recommendation"], dict)
                        self.assertTrue(hits[0]["recommendation"].get("text"))

                version = fetch_one(
                    conn,
                    """
                    SELECT package_id, method_version, method_compile_hash, authoring_bundle_json
                      FROM skill_versions
                     WHERE skill_version_id = %s
                    """,
                    (version_id,),
                )
                self.assertIsNotNone(version)
                assert version is not None
                authoring_bundle = self._json(version["authoring_bundle_json"], {})
                self.assertEqual(version["package_id"], _PPI_PACKAGE_ID)
                self.assertEqual(authoring_bundle["package_id"], _PPI_PACKAGE_ID)
                self.assertEqual(authoring_bundle["method_compile_hash"], version["method_compile_hash"])
                self.assertTrue(str(authoring_bundle["package_hash"]).startswith("sha256:"))

                shared_safe = render_table_batch_report_markdown(report, shared_safe=True)
                self.assertIn("共享视图", shared_safe)
                for forbidden in ("张三", "李四", "王五", "奥美拉唑", "处方点评工作表", file_id, run_id):
                    self.assertNotIn(forbidden, shared_safe)
            finally:
                conn.rollback()
                if storage_key:
                    get_storage().delete(storage_key)


if __name__ == "__main__":
    unittest.main()
