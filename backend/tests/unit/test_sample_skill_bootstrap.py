from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.support.pg_temp_schema import clear_runtime_caches, set_up_temp_pg_schema, tear_down_temp_pg_schema

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import close_pool, dumps_json, execute, fetch_all, fetch_one, get_conn, init_db, loads_json, utc_now_iso
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.bootstrap import (
    SEED_CHART_QC_REVIEW_TYPE,
    SEED_MEDICATION_ANALYSIS_REVIEW_TYPE,
    SEED_PPI_REFERENCE_CHUNK_ID,
    SEED_PPI_REFERENCE_DOC_ID,
    SEED_PHARMA_EDUCATION_REVIEW_TYPE,
    SAMPLE_SKILLS,
    _ensure_sample_skill,
    ensure_seed_data,
)
from app.services.case_runner_resource_service import resolve_case_skill_resources
from app.services.data_table_service import list_skill_data_tables, query_data_table
from app.services.ppi_rule_asset_bootstrap import PPI_RULE_COLLECTION_ID, load_ppi_rule_asset_specs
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

    @classmethod
    def setUpClass(cls):
        cls._schema_env = _save_env('PG_SCHEMA')
        set_up_temp_pg_schema(cls, prefix='sample_bootstrap')
        os.environ['PG_SCHEMA'] = cls.schema
        clear_runtime_caches()

    @classmethod
    def tearDownClass(cls):
        try:
            tear_down_temp_pg_schema(cls)
        finally:
            _restore_env(cls._schema_env)
            clear_runtime_caches()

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

    def _seed_sample(self, conn, code):
        sample = dict(SAMPLE_SKILLS[0], skill_code=code)
        return _ensure_sample_skill(conn, now=utc_now_iso(), **sample)

    def test_new_sample_is_created_published(self):
        with get_conn() as conn:
            code = 'new-sample-' + uuid.uuid4().hex
            skill_id = self._seed_sample(conn, code)
            row = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,))
            self.assertEqual(row['status'], 'published')
            self.assertEqual(row['updated_by'], 'system')
            self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s AND is_published=1', (skill_id,))['n'], 1)
            conn.rollback()

    def test_published_sample_metadata_is_updated(self):
        with get_conn() as conn:
            code = 'published-sample-' + uuid.uuid4().hex
            skill_id = self._seed_sample(conn, code)
            execute(conn, "UPDATE skills SET skill_name='old metadata' WHERE skill_id=%s", (skill_id,))
            self.assertEqual(self._seed_sample(conn, code), skill_id)
            row = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,))
            self.assertEqual(row['status'], 'published')
            self.assertEqual(row['skill_name'], SAMPLE_SKILLS[0]['skill_name'])
            conn.rollback()

    def test_administrator_archive_survives_repeated_seed(self):
        with get_conn() as conn:
            for actor in ('admin-fixture', None):
                code = 'archived-sample-' + uuid.uuid4().hex
                skill_id = self._seed_sample(conn, code)
                execute(conn, "UPDATE skills SET status='archived', archived_by=%s, archived_at=%s, archived_reason='admin choice', updated_by='admin-fixture' WHERE skill_id=%s", (actor, utc_now_iso(), skill_id))
                before = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,))
                versions = fetch_all(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY skill_version_id', (skill_id,))
                for _ in range(2):
                    self.assertEqual(self._seed_sample(conn, code), skill_id)
                    self.assertEqual(fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,)), before)
                    self.assertEqual(fetch_all(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY skill_version_id', (skill_id,)), versions)
            conn.rollback()

    def test_system_archive_keeps_existing_republish_behavior(self):
        with get_conn() as conn:
            code = 'system-archived-sample-' + uuid.uuid4().hex
            skill_id = self._seed_sample(conn, code)
            execute(conn, "UPDATE skills SET status='archived', archived_by='system' WHERE skill_id=%s", (skill_id,))
            self._seed_sample(conn, code)
            self.assertEqual(fetch_one(conn, 'SELECT status FROM skills WHERE skill_id=%s', (skill_id,))['status'], 'published')
            conn.rollback()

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

    def test_ppi_table_batch_demo_has_rule_sources_and_reference_kb(self) -> None:
        skill = self._get_skill("platform-ppi-table-batch-v1")

        with get_conn() as conn:
            binding = fetch_one(
                conn,
                """
                SELECT binding_id
                FROM skill_kb_bindings
                WHERE skill_id = %s AND doc_id = %s AND enabled IS TRUE
                """,
                (skill["skill_id"], SEED_PPI_REFERENCE_DOC_ID),
            )
            chunk = fetch_one(
                conn,
                "SELECT chunk_text FROM retrieval_chunks WHERE chunk_id = %s AND is_searchable IS TRUE",
                (SEED_PPI_REFERENCE_CHUNK_ID,),
            )
            rule_count = fetch_one(
                conn,
                "SELECT COUNT(1) AS cnt FROM rule_assets WHERE collection_id = %s AND status = 'published'",
                (PPI_RULE_COLLECTION_ID,),
            )
            source_rows = fetch_all(
                conn,
                """
                SELECT ras.rule_id, ras.kb_doc_id
                FROM rule_asset_sources ras
                JOIN rule_assets ra ON ra.rule_id = ras.rule_id
                WHERE ra.collection_id = %s
                ORDER BY ras.rule_id, ras.kb_doc_id
                """,
                (PPI_RULE_COLLECTION_ID,),
            )

        expected_rule_ids = {str(spec["rule_id"]) for spec in load_ppi_rule_asset_specs()}
        self.assertIsNotNone(binding)
        self.assertIsNotNone(chunk)
        self.assertIn("奥美拉唑", str(chunk["chunk_text"]))
        self.assertIn("氯吡格雷", str(chunk["chunk_text"]))
        self.assertEqual(int((rule_count or {}).get("cnt", 0)), len(expected_rule_ids))
        self.assertEqual({str(row["rule_id"]) for row in source_rows}, expected_rule_ids)
        self.assertEqual(
            {str(row["kb_doc_id"]) for row in source_rows},
            {SEED_PPI_REFERENCE_DOC_ID},
        )

    def test_ppi_single_json_demo_exposes_inline_json_contract_and_reference_kb(self) -> None:
        skill = self._get_skill("platform-ppi-single-json-v1")
        version = self._get_published_version(skill["skill_id"])

        with get_conn() as conn:
            config = get_run_config_v2(conn, skill["skill_id"], user_id="member-1", is_admin=False)
            binding = fetch_one(
                conn,
                """
                SELECT binding_id
                FROM skill_kb_bindings
                WHERE skill_id = %s AND doc_id = %s AND enabled IS TRUE
                """,
                (skill["skill_id"], SEED_PPI_REFERENCE_DOC_ID),
            )

        self.assertEqual(skill["skill_name"], "PPI-Single点评")
        self.assertEqual(version["runtime_adapter"], "clinical_prescription_json")
        self.assertEqual(version["package_id"], "canonical-ppi-table-batch-package")
        self.assertEqual(version["source_ref"], "ppi_table_batch_v1")
        self.assertTrue(str(version["bundle_root_path"] or "").endswith("chart_platform/method_packages/ppi_table_batch_v1"))
        authoring_bundle = loads_json(version["authoring_bundle_json"], {})
        runtime_bundle = loads_json(version["runtime_bundle_json"], {})
        compiled_dsl = loads_json(version["compiled_dsl_json"], {})
        self.assertEqual(authoring_bundle["runtime_adapter"], "clinical_prescription_json")
        self.assertEqual(runtime_bundle["runtime_adapter"], "clinical_prescription_json")
        self.assertEqual(authoring_bundle["source_product_id"], "clinical_table_batch_review")
        self.assertIs(authoring_bundle["ppi_single_variant"], True)
        self.assertEqual(authoring_bundle["input_adapter"], "inline_prescription_json")
        self.assertEqual(authoring_bundle["capability_bundle"]["accepts_file_types"], [])
        self.assertEqual(authoring_bundle["capability_bundle"]["input_mode"], "json_text")
        self.assertIn("clinical_dictionaries", authoring_bundle)
        self.assertGreater(len(compiled_dsl.get("rules") or []), 0)
        self.assertIsNotNone(binding)
        self.assertIsNotNone(config)
        assert config is not None
        self.assertEqual(config["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(config["launch_contract"]["input_mode"], "json_text")
        self.assertFalse(config["launch_contract"]["requires_upload"])
        self.assertEqual(config["launch_contract"]["accepts_file_types"], [])
        self.assertEqual(config["input_schema"]["fields"][0]["key"], "prescription_json")

    def test_ppi_single_package_overlay_does_not_mark_other_demo_skills(self) -> None:
        for skill_code in ("platform-chart-qc-v2", "platform-neurology-med-risk-v1", "platform-ppi-analysis-v1"):
            with self.subTest(skill_code=skill_code):
                skill = self._get_skill(skill_code)
                version = self._get_published_version(skill["skill_id"])
                authoring_bundle = loads_json(version.get("authoring_bundle_json"), {})
                runtime_bundle = loads_json(version.get("runtime_bundle_json"), {})

                self.assertNotEqual(version.get("runtime_adapter"), "clinical_prescription_json")
                self.assertFalse(authoring_bundle.get("ppi_single_variant"))
                self.assertNotEqual(authoring_bundle.get("input_adapter"), "inline_prescription_json")
                self.assertFalse(runtime_bundle.get("ppi_single_variant"))

    def test_ppi_rule_bootstrap_preserves_manual_rule_sources(self) -> None:
        rule_id = str(load_ppi_rule_asset_specs()[0]["rule_id"])
        manual_source_id = f"manual-source::{rule_id}::{uuid.uuid4()}"
        now = utc_now_iso()

        try:
            with get_conn() as conn:
                execute(
                    conn,
                    """
                    INSERT INTO rule_asset_sources(
                      source_id, rule_id, source_file_id, kb_doc_id, source_sheet_name, source_row_number,
                      source_text, source_trace_json, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        manual_source_id,
                        rule_id,
                        None,
                        SEED_PPI_REFERENCE_DOC_ID,
                        None,
                        None,
                        "manual hospital guideline source",
                        dumps_json({"source_kind": "hospital_pdf", "seed": False}),
                        now,
                    ),
                )
                conn.commit()

            with get_conn() as conn:
                ensure_seed_data(conn)
                conn.commit()

            with get_conn() as conn:
                manual_row = fetch_one(
                    conn,
                    "SELECT source_trace_json FROM rule_asset_sources WHERE source_id = %s",
                    (manual_source_id,),
                )
                seed_rows = fetch_all(
                    conn,
                    """
                    SELECT source_id, source_trace_json
                    FROM rule_asset_sources
                    WHERE rule_id = %s AND source_id LIKE %s
                    """,
                    (rule_id, f"{rule_id}:%"),
                )

            self.assertIsNotNone(manual_row)
            self.assertIn("hospital_pdf", str((manual_row or {}).get("source_trace_json")))
            self.assertTrue(seed_rows)
            self.assertTrue(all('"seed": true' in str(row["source_trace_json"]) for row in seed_rows))
        finally:
            with get_conn() as conn:
                execute(conn, "DELETE FROM rule_asset_sources WHERE source_id = %s", (manual_source_id,))
                conn.commit()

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


class SeedSelectionAfterCustomPublishTests(unittest.TestCase):
    """publish_version (skill_service) demotes every other version to
    is_published=0 when a user publishes a custom draft on top of a sample
    skill. _resolve_selected_skill_snapshots picks the latest published
    version, so the seed (with skill_config.pipeline + pipeline_plan) used
    to be silently dropped — chart_qc V2 dispatch fell back to V1 because
    the selected published version had no pipeline_plan.

    Bootstrap re-asserts is_published=1 + bumps created_at on the seed row
    every startup so the seed wins the selection again.
    """

    _ENV_KEYS = ("LLM_MOCK_MODE", "STORAGE_ROOT")

    @classmethod
    def setUpClass(cls):
        cls._schema_env = _save_env('PG_SCHEMA')
        set_up_temp_pg_schema(cls, prefix='seed_selection')
        os.environ['PG_SCHEMA'] = cls.schema
        clear_runtime_caches()

    @classmethod
    def tearDownClass(cls):
        try:
            tear_down_temp_pg_schema(cls)
        finally:
            _restore_env(cls._schema_env)
            clear_runtime_caches()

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

    def test_bootstrap_repromotes_seed_after_custom_publish(self) -> None:
        """Simulate the dirty-dev-DB scenario: someone publishes a custom
        draft for sample-case-chart-qc-v1 that has no pipeline. After the
        next bootstrap, _resolve_selected_skill_snapshots must select the
        seed v1.0.0 again (which has pipeline_plan), not the custom draft.
        """
        import json
        import uuid

        from app.core.database import execute, fetch_one as _fetch_one
        from app.services.review_service import _resolve_selected_skill_snapshots

        with get_conn() as conn:
            skill = _fetch_one(
                conn,
                "SELECT skill_id FROM skills WHERE skill_code = %s",
                ("sample-case-chart-qc-v1",),
            )
            self.assertIsNotNone(skill)
            skill_id = str(skill["skill_id"])

            # 1. Insert a custom draft WITHOUT a pipeline. Same shape as a
            # user-authored version: skill_config_json carries other fields
            # but no "pipeline" key.
            custom_version_id = str(uuid.uuid4())
            custom_config = {
                "clinical_domains": ["chart_qc"],
                "required_case_views": ["patient_facts"],
            }
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, clinical_intent,
                  logic_notes, contraindication_notes, input_schema_json,
                  output_schema_json, skill_config_json, rule_templates_json,
                  risk_mapping_rules_json, compiled_dsl_json, validation_result,
                  validation_messages_json, is_published, release_note, created_at,
                  entry_shell_policy
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    custom_version_id,
                    skill_id,
                    "v0.0.0-custom-draft",
                    "user custom draft",
                    "no pipeline",
                    None,
                    "{}",
                    "{}",
                    json.dumps(custom_config),
                    "[]",
                    "[]",
                    "{}",
                    "pass",
                    "[]",
                    0,
                    "user_draft",
                    # Past timestamp; the dirty-DB scenario is "user published a
                    # custom draft after seed bootstrap, then we re-bootstrap".
                    # The fix relies on the re-bootstrap pinning the seed row's
                    # created_at to "now" so it beats this earlier-published row.
                    "2025-01-01T00:00:00Z",
                    "case_workspace",
                ),
            )
            conn.commit()

            # 2. Emulate publish_version's effect (skill_service.py:2297-2306):
            # demote every other version for this skill, then promote the
            # custom draft. We bypass the sandbox-pass guard to simulate the
            # dirty-dev-DB end state directly.
            execute(
                conn,
                "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s",
                (skill_id,),
            )
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET is_published = 1, release_note = %s
                 WHERE skill_id = %s AND skill_version_id = %s
                """,
                ("custom_publish", skill_id, custom_version_id),
            )
            conn.commit()

            # 3. Confirm the dirty-DB state: the published version is now the
            # custom draft and it has no pipeline.
            current = _fetch_one(
                conn,
                """
                SELECT skill_version_id, skill_config_json
                FROM skill_versions
                WHERE skill_id = %s AND is_published = 1
                ORDER BY created_at DESC, skill_version_id DESC
                LIMIT 1
                """,
                (skill_id,),
            )
            self.assertEqual(str(current["skill_version_id"]), custom_version_id)
            self.assertNotIn("pipeline", json.loads(current["skill_config_json"]))

            # 4. Re-run bootstrap. This must re-promote the seed and stamp
            # created_at = now so the seed beats the custom draft in
            # _resolve_selected_skill_snapshots' ORDER BY.
            ensure_seed_data(conn)
            conn.commit()

            # 5. The selection that review creation uses must now pick the
            # seed (which has pipeline) — V2 dispatch will route correctly.
            snapshots = _resolve_selected_skill_snapshots(conn, [skill_id])
            self.assertEqual(len(snapshots), 1)
            picked_id = str(snapshots[0]["skill_version_id"])
            picked_row = _fetch_one(
                conn,
                "SELECT release_note, skill_config_json FROM skill_versions WHERE skill_version_id = %s",
                (picked_id,),
            )
            self.assertEqual(str(picked_row["release_note"]), "seed")
            picked_config = json.loads(picked_row["skill_config_json"])
            self.assertIn(
                "pipeline",
                picked_config,
                msg=f"Selected version {picked_id} must carry skill_config.pipeline so V2 dispatch can route",
            )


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
