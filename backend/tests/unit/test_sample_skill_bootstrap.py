from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import close_pool, fetch_one, get_conn, init_db
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.bootstrap import (
    SEED_CHART_QC_REVIEW_TYPE,
    SEED_MEDICATION_ANALYSIS_REVIEW_TYPE,
    SEED_PHARMA_EDUCATION_REVIEW_TYPE,
    SAMPLE_SKILLS,
    ensure_seed_data,
)
from app.services.case_runner_resource_service import resolve_case_skill_resources
from app.services.data_table_service import list_skill_data_tables, query_data_table
from app.services.skill_run_router_service import create_skill_run
from app.services.skill_service import get_skill_detail, list_skills
from app.services.skill_run_service import get_run_config_v2


def _save_env(*keys: str) -> dict[str, str | None]:
    return {key: os.environ.get(key) for key in keys}


def _restore_env(saved: dict[str, str | None]) -> None:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


class SampleSkillBootstrapTests(unittest.TestCase):
    _ENV_KEYS = ("LLM_MOCK_MODE", "STORAGE_ROOT")

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        root = Path(self.tmp_dir.name)

        self._saved_env = _save_env(*self._ENV_KEYS)
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["STORAGE_ROOT"] = str(root / "storage")
        get_settings.cache_clear()

        init_db()
        with get_conn() as conn:
            ensure_seed_data(conn)
            conn.commit()

    def tearDown(self) -> None:
        close_pool()
        _restore_env(self._saved_env)
        get_settings.cache_clear()
        self.tmp_dir.cleanup()

    def _get_skill(self, skill_code: str) -> dict:
        with get_conn() as conn:
            row = fetch_one(conn, "SELECT * FROM skills WHERE skill_code = %s", (skill_code,))
        self.assertIsNotNone(row)
        return row or {}

    def _get_published_version(self, skill_id: str) -> dict:
        with get_conn() as conn:
            row = fetch_one(
                conn,
                """
                SELECT *
                FROM skill_versions
                WHERE skill_id = %s AND is_published = 1
                ORDER BY created_at DESC, skill_version_id DESC
                LIMIT 1
                """,
                (skill_id,),
            )
        self.assertIsNotNone(row)
        return row or {}

    def test_seed_sample_skills_expose_expected_run_config(self) -> None:
        medication_skill = self._get_skill("sample-case-medication-analysis-v1")
        education_skill = self._get_skill("sample-case-pharma-education-v1")
        chart_skill = self._get_skill("sample-case-chart-qc-v1")
        directory_skill = self._get_skill("sample-general-directory-query-v1")

        self.assertEqual(medication_skill["skill_scope"], "case")
        self.assertEqual(medication_skill["capability_type"], "pharma_analysis")
        self.assertEqual(medication_skill["applicable_review_type"], SEED_MEDICATION_ANALYSIS_REVIEW_TYPE)

        self.assertEqual(education_skill["skill_scope"], "case")
        self.assertEqual(education_skill["capability_type"], "pharma_education")
        self.assertEqual(education_skill["applicable_review_type"], SEED_PHARMA_EDUCATION_REVIEW_TYPE)

        self.assertEqual(chart_skill["skill_scope"], "case")
        self.assertEqual(chart_skill["capability_type"], "chart_qc")
        self.assertEqual(chart_skill["applicable_review_type"], SEED_CHART_QC_REVIEW_TYPE)

        self.assertEqual(directory_skill["skill_scope"], "general")
        self.assertEqual(directory_skill["capability_type"], "directory_query")
        self.assertEqual(directory_skill["execution_profile"], "general_flexible")

        with get_conn() as conn:
            medication_config = get_run_config_v2(conn, medication_skill["skill_id"], user_id="member-1", is_admin=False)
            directory_config = get_run_config_v2(conn, directory_skill["skill_id"], user_id="member-1", is_admin=False)

        self.assertIsNotNone(medication_config)
        self.assertIsNotNone(directory_config)
        assert medication_config is not None
        assert directory_config is not None

        self.assertEqual(medication_config["skill_scope"], "case")
        self.assertEqual(
            medication_config["skill_config_json"]["required_case_views"],
            ["patient_facts", "clinical_typing", "missing_critical_info"],
        )
        self.assertEqual(
            medication_config["skill_config_json"]["derived_views"]["optional_views"],
            ["medication_timeline_draft", "risk_event_draft", "clinical_phase_draft"],
        )
        self.assertEqual(medication_config["skill_config_json"]["pipeline_plan_status"], "valid")
        self.assertNotIn(
            "populate_chart_assets",
            [step["step"] for step in medication_config["skill_config_json"]["pipeline_plan"]["steps"]],
        )
        self.assertEqual(medication_config["preferred_entry_shell"], "case_workspace")
        self.assertEqual(medication_config["launch_contract"]["mode"], "job")

        self.assertEqual(directory_config["skill_scope"], "general")
        self.assertTrue(directory_config["skill_config_json"]["run_contract"]["needs_data_source"])
        self.assertFalse(directory_config["skill_config_json"]["run_contract"]["needs_case"])
        self.assertEqual(directory_config["input_schema"]["fields"][0]["key"], "query")
        self.assertEqual(directory_config["preferred_entry_shell"], "chat")

    def test_seed_default_case_skills_backfill_runner_truth_source_fields(self) -> None:
        for skill_code in ("stroke-med-v1", "pneumonia-med-v1", "ppi-med-v1", "abx-med-v1"):
            skill = self._get_skill(skill_code)
            self.assertEqual(skill["skill_scope"], "case")
            self.assertEqual(skill["execution_profile"], "medical_strict")
            self.assertEqual(skill["capability_type"], "medication_analysis")

    def test_seed_case_resources_auto_resolve_for_sample_skills(self) -> None:
        medication_skill = self._get_skill("sample-case-medication-analysis-v1")
        medication_version = self._get_published_version(medication_skill["skill_id"])
        education_skill = self._get_skill("sample-case-pharma-education-v1")
        education_version = self._get_published_version(education_skill["skill_id"])
        chart_skill = self._get_skill("sample-case-chart-qc-v1")
        chart_version = self._get_published_version(chart_skill["skill_id"])

        patient_facts = {
            "chief_complaint": "头晕待查",
            "medications": [{"name": "阿司匹林"}],
        }
        clinical_facts = {
            "clinical_typing": {"summary_type": "general"},
            "missing_critical_info": [],
        }

        with get_conn() as conn:
            medication_resources = resolve_case_skill_resources(
                conn,
                skill_row=medication_skill,
                version_row=medication_version,
                patient_facts=patient_facts,
                clinical_facts=clinical_facts,
                runtime_options={"skill_run_context": {}},
                case_id="case-seed-1",
                case_version=1,
            )
            chart_resources = resolve_case_skill_resources(
                conn,
                skill_row=chart_skill,
                version_row=chart_version,
                patient_facts=patient_facts,
                clinical_facts=clinical_facts,
                runtime_options={"skill_run_context": {}},
                case_id="case-seed-2",
                case_version=1,
            )
            education_resources = resolve_case_skill_resources(
                conn,
                skill_row=education_skill,
                version_row=education_version,
                patient_facts=patient_facts,
                clinical_facts=clinical_facts,
                runtime_options={"skill_run_context": {}},
                case_id="case-seed-3",
                case_version=1,
            )

        self.assertTrue(medication_resources["reference_scope"]["doc_ids"])
        self.assertFalse(
            any(item.get("asset") == "reference_kb" for item in medication_resources["errors"])
        )

        self.assertTrue(chart_resources["reference_scope"]["doc_ids"])
        self.assertTrue(chart_resources["resolved_rule_assets"])
        self.assertFalse(
            any(item.get("asset") in {"reference_kb", "rule_assets"} for item in chart_resources["errors"])
        )
        self.assertTrue(education_resources["reference_scope"]["doc_ids"])
        self.assertFalse(
            any(item.get("asset") == "reference_kb" for item in education_resources["errors"])
        )

    def test_seed_directory_sample_data_table_is_queryable(self) -> None:
        directory_skill = self._get_skill("sample-general-directory-query-v1")

        with get_conn() as conn:
            tables = list_skill_data_tables(conn, directory_skill["skill_id"])
            self.assertTrue(tables)
            table_name = tables[0]["pg_table_name"]
            result = query_data_table(
                conn,
                directory_skill["skill_id"],
                f'SELECT "department", "phone" FROM "{table_name}" WHERE "department" = \'神经内科\'',
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["rows"][0]["phone"], "021-10086")

    def test_seed_case_sample_skills_keep_actionable_rules(self) -> None:
        medication_skill = self._get_skill("sample-case-medication-analysis-v1")
        education_skill = self._get_skill("sample-case-pharma-education-v1")
        chart_skill = self._get_skill("sample-case-chart-qc-v1")
        medication_version = self._get_published_version(medication_skill["skill_id"])
        education_version = self._get_published_version(education_skill["skill_id"])
        chart_version = self._get_published_version(chart_skill["skill_id"])

        medication_dsl = medication_version.get("compiled_dsl_json") or "{}"
        education_dsl = education_version.get("compiled_dsl_json") or "{}"
        chart_dsl = chart_version.get("compiled_dsl_json") or "{}"

        import json

        medication_rules = json.loads(medication_dsl).get("rules", [])
        education_rules = json.loads(education_dsl).get("rules", [])
        chart_rules = json.loads(chart_dsl).get("rules", [])

        self.assertTrue(any(rule.get("emits_finding") is True for rule in medication_rules))
        self.assertTrue(any(rule.get("emits_artifact") is True for rule in education_rules))
        self.assertTrue(any(rule.get("emits_finding") is True for rule in chart_rules))

    def test_seed_sample_skills_route_through_new_skill_runs_entry(self) -> None:
        medication_skill = self._get_skill("sample-case-medication-analysis-v1")
        directory_skill = self._get_skill("sample-general-directory-query-v1")

        with get_conn() as conn:
            with patch(
                "app.services.skill_run_router_service.create_review_queued",
                new_callable=AsyncMock,
                return_value=("run-case-seed", "queued"),
            ) as mock_create_review:
                case_result = asyncio.run(
                    create_skill_run(
                        conn,
                        SkillRunCreateRequest(
                            skill_id=medication_skill["skill_id"],
                            input_files=["file-seed-1"],
                        ),
                        user_id="member-1",
                        is_admin=False,
                        role="member",
                    )
                )

            with patch(
                "app.services.skill_run_router_service.create_general_task",
                return_value={"run_id": "run-general-seed", "status": "queued"},
            ) as mock_create_general_task:
                with patch(
                    "app.services.skill_run_router_service.get_settings",
                    return_value=SimpleNamespace(feature_general_engine=True),
                ):
                    general_result = asyncio.run(
                        create_skill_run(
                            conn,
                            SkillRunCreateRequest(
                                skill_id=directory_skill["skill_id"],
                                general_input={"query": "帮我查神经内科护士站电话"},
                            ),
                            user_id="member-1",
                            is_admin=False,
                            role="member",
                        )
                    )

        self.assertEqual(case_result["runner_scope"], "case")
        review_payload = mock_create_review.call_args.args[1]
        self.assertEqual(review_payload.skill_ids, [medication_skill["skill_id"]])

        self.assertEqual(general_result["runner_scope"], "general")
        general_payload = mock_create_general_task.call_args.args[1]
        self.assertEqual(general_payload["skill_id"], directory_skill["skill_id"])
        self.assertEqual(general_payload["input_text"], "帮我查神经内科护士站电话")

    def test_seed_sample_skills_expose_preferred_entry_shells(self) -> None:
        medication_skill = self._get_skill("sample-case-medication-analysis-v1")
        directory_skill = self._get_skill("sample-general-directory-query-v1")

        with get_conn() as conn:
            medication_detail = get_skill_detail(conn, medication_skill["skill_id"])
            directory_detail = get_skill_detail(conn, directory_skill["skill_id"])
            skill_items = {
                item["skill_code"]: item
                for item in list_skills(conn, user_id="member-1", role="admin")
            }

        assert medication_detail is not None
        assert directory_detail is not None
        self.assertEqual(medication_detail["preferred_entry_shell"], "case_workspace")
        self.assertEqual(directory_detail["preferred_entry_shell"], "chat")
        self.assertEqual(medication_detail["entry_shell_policy"], "case_workspace")
        self.assertEqual(directory_detail["entry_shell_policy"], "chat")
        self.assertEqual(skill_items["sample-case-medication-analysis-v1"]["preferred_entry_shell"], "case_workspace")
        self.assertEqual(skill_items["sample-general-directory-query-v1"]["preferred_entry_shell"], "chat")


class SampleSkillBootstrapDslTests(unittest.TestCase):
    def test_seed_chart_qc_sample_skill_passes_medical_strict_validation(self) -> None:
        from app.skills_runtime.validator import validate_compiled_skill

        chart_skill = next(skill for skill in SAMPLE_SKILLS if skill["skill_code"] == "sample-case-chart-qc-v1")
        chart_dsl = chart_skill["compiled_dsl"]

        result, messages = validate_compiled_skill(
            chart_dsl,
            review_type=SEED_CHART_QC_REVIEW_TYPE,
            execution_profile="medical_strict",
        )

        self.assertEqual(result, "pass", f"unexpected validation messages: {messages}")


if __name__ == "__main__":
    unittest.main()
