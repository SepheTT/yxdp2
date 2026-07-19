from __future__ import annotations

import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.api.v1.features import get_features
from app.api.v1.skill_platform import (
    SkillPlatformCreateDraftRequest,
    SkillPlanDryRunRequest,
    create_skill_platform_draft,
    dry_run_skill_platform_plan,
    list_skill_platform_products,
)
from app.core.config import get_settings
from app.core.database import close_pool, execute, fetch_one, get_conn, init_db, loads_json
from app.schemas.auth import CurrentUser


_PPI_PRODUCT_ID = "clinical_table_batch_review"
_PPI_PACKAGE_ID = "canonical-ppi-table-batch-package"


class SkillPlatformTableBatchBackendSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()
        close_pool()

    @contextmanager
    def _default_product_flags(self):
        keys = (
            "FEATURE_PRODUCT_REGISTRY_V1",
            "FEATURE_PRODUCT_REGISTRY_LLM_INTENT",
            "FEATURE_CLINICAL_TABLE_BATCH",
            "FEATURE_SKILL_MARKET",
            "FEATURE_GENERAL_ENGINE",
        )
        saved = {key: os.environ.pop(key) for key in keys if key in os.environ}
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
            user_id="pr37-table-batch-smoke-user",
            role="admin",
            display_name="PR37 Table Batch Smoke",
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

    def _json(self, value: Any, default: Any) -> Any:
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            return loads_json(value, default)
        return default

    def _reset_local_canonical_package_status(self, conn: Any) -> None:
        # Keep the smoke deterministic on developer DBs that may have a stale
        # canonical package row from earlier manual testing.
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

    def test_default_flags_expose_and_create_package_backed_ppi_table_batch_draft(self) -> None:
        user = self._current_user()
        with self._default_product_flags(), get_conn() as conn:
            try:
                self._reset_local_canonical_package_status(conn)

                features = get_features(conn=conn)
                self.assertTrue(features["product_registry_v1"])
                self.assertTrue(features["clinical_table_batch"])
                self.assertFalse(features["product_registry_llm_intent"])
                self.assertIn("skill_market", features)
                self.assertIn("general_engine", features)
                self.assertFalse(features["skill_market"])
                self.assertFalse(features["general_engine"])

                products_response = list_skill_platform_products(current_user=user)
                products = products_response["data"]["items"]
                ppi_product = next(item for item in products if item["product_id"] == _PPI_PRODUCT_ID)
                self.assertTrue(ppi_product["available"])
                self.assertFalse(ppi_product["coming_soon"])
                self.assertEqual(ppi_product["missing_capabilities"], [])

                with self.assertRaises(HTTPException) as no_hint:
                    dry_run_skill_platform_plan(
                        SkillPlanDryRunRequest(intent="我要做 PPI 表格批量点评"),
                        current_user=user,
                    )
                self.assertEqual(no_hint.exception.status_code, 422)
                self.assertEqual(no_hint.exception.detail["code"], "product_hint_required")

                dry_run_response = dry_run_skill_platform_plan(
                    SkillPlanDryRunRequest(
                        intent="PPI 表格批量点评",
                        hint={"product_id": _PPI_PRODUCT_ID},
                    ),
                    current_user=user,
                )
                plan = dry_run_response["data"]["plan"]
                self.assertEqual(plan["recommendation"]["product_id"], _PPI_PRODUCT_ID)
                self.assertEqual(plan["recommendation"]["runtime_adapter"], "clinical_table_batch")
                self.assertEqual(plan["recommendation"]["review_type"], "ppi_medication_review")
                self.assertEqual(
                    {question["id"] for question in plan["confirmation_questions"]},
                    {"table_sheet_name", "table_column_mapping"},
                )

                draft_response = create_skill_platform_draft(
                    SkillPlatformCreateDraftRequest(
                        intent="PPI 表格批量点评",
                        hint={"product_id": _PPI_PRODUCT_ID},
                        confirmation_answers=self._confirmation_answers(),
                    ),
                    conn=conn,
                    current_user=user,
                )
                draft = draft_response["data"]
                skill_id = draft["skill_id"]
                version_id = draft["skill_version_id"]
                self.assertEqual(draft["plan"]["recommendation"]["product_id"], _PPI_PRODUCT_ID)
                self.assertEqual(draft["plan"]["confirmation_answers"], self._confirmation_answers())

                skill = fetch_one(
                    conn,
                    """
                    SELECT skill_id, skill_name, status, skill_scope, execution_profile,
                           skill_kind, domain_engine, capability_family
                      FROM skills
                     WHERE skill_id = %s
                    """,
                    (skill_id,),
                )
                self.assertIsNotNone(skill)
                assert skill is not None
                self.assertEqual(skill["status"], "draft")
                self.assertEqual(skill["skill_scope"], "case")
                self.assertEqual(skill["execution_profile"], "medical_strict")
                self.assertEqual(skill["skill_kind"], "package")
                self.assertEqual(skill["domain_engine"], "clinical")
                self.assertEqual(skill["capability_family"], "evaluate")

                version = fetch_one(
                    conn,
                    """
                    SELECT skill_version_id, package_id, method_version, method_compile_hash,
                           runtime_adapter, runtime_bundle_json, authoring_bundle_json,
                           facts_contract_json, report_template_json, launch_contract_json,
                           reasoning_schema_json, compiled_dsl_json, is_published
                      FROM skill_versions
                     WHERE skill_version_id = %s
                    """,
                    (version_id,),
                )
                self.assertIsNotNone(version)
                assert version is not None
                self.assertEqual(version["package_id"], _PPI_PACKAGE_ID)
                self.assertEqual(version["method_version"], "ppi-table-batch-method/v1.0.0")
                self.assertTrue(str(version["method_compile_hash"]).startswith("sha256:"))
                self.assertEqual(version["runtime_adapter"], "clinical_table_batch")
                self.assertIn(version["is_published"], (0, False))

                runtime_bundle = self._json(version["runtime_bundle_json"], {})
                authoring_bundle = self._json(version["authoring_bundle_json"], {})
                facts_contract = self._json(version["facts_contract_json"], {})
                report_template = self._json(version["report_template_json"], {})
                launch_contract = self._json(version["launch_contract_json"], {})
                compiled_dsl = self._json(version["compiled_dsl_json"], {})
                self.assertEqual(runtime_bundle["parser_preset"]["sheet_name"], "处方点评工作表")
                self.assertEqual(authoring_bundle["parser_preset"]["sheet_name"], "处方点评工作表")
                self.assertIn("drug_classes", runtime_bundle["clinical_dictionaries"])
                self.assertIn("ddi_catalog", authoring_bundle["clinical_dictionaries"])
                self.assertEqual(authoring_bundle["package_id"], _PPI_PACKAGE_ID)
                self.assertTrue(str(authoring_bundle["package_hash"]).startswith("sha256:"))
                self.assertEqual(authoring_bundle["method_version"], version["method_version"])
                self.assertEqual(authoring_bundle["method_compile_hash"], version["method_compile_hash"])
                self.assertEqual(authoring_bundle["confirmation_answers"], self._confirmation_answers())
                self.assertEqual(facts_contract["contract_id"], "ppi_prescription_facts_v1")
                self.assertEqual(report_template["template_id"], "table_batch_report_v1")
                self.assertEqual(launch_contract["result_surface"], "table_batch_report")
                self.assertEqual(len(compiled_dsl["rules"]), 7)

                package = fetch_one(
                    conn,
                    """
                    SELECT package_id, source_type, source_ref, import_status,
                           compatibility_status, bundle_root_path, manifest_json
                      FROM skill_packages
                     WHERE package_id = %s
                    """,
                    (_PPI_PACKAGE_ID,),
                )
                self.assertIsNotNone(package)
                assert package is not None
                self.assertEqual(package["source_type"], "repo_canonical_method_package")
                self.assertEqual(package["source_ref"], _PPI_PRODUCT_ID)
                self.assertIn(package["import_status"], {"staged", "materialized"})
                self.assertEqual(package["compatibility_status"], "compatible")
                self.assertTrue(str(package["bundle_root_path"]).endswith("chart_platform/method_packages/ppi_table_batch_v1"))
                package_manifest = self._json(package["manifest_json"], {})
                self.assertEqual(package_manifest["schema_version"], "portable-skill-package/v2")
                self.assertEqual(package_manifest["package_hash"], authoring_bundle["package_hash"])
            finally:
                conn.rollback()


if __name__ == "__main__":
    unittest.main()
