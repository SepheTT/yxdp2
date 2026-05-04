from __future__ import annotations

import unittest
import uuid
from datetime import datetime, timedelta, timezone

from app.core.database import close_pool, dumps_json, execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.chart_qc_cache_service import (
    build_l5_finding_cache_material,
    fixture_set_hash,
    load_finding_cache,
    load_valid_consistency_gate,
    list_ocr_proxy_cutover_warnings,
    record_consistency_gate_run,
    upsert_finding_cache,
)
from app.services.skill_normalizer.publish_gate import _validate_chart_qc_v2_consistency_gate


class TestChartQcCacheService(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def _ids(self) -> tuple[str, str, str, str]:
        suffix = uuid.uuid4().hex
        return f"skill-{suffix}", f"version-{suffix}", f"case-{suffix}", f"run-{suffix}"

    def _insert_skill_version_and_run(self, conn) -> tuple[str, str, str]:
        skill_id, version_id, case_id, run_id = self._ids()
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category,
              applicable_review_type, capability_type, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "Chart QC",
                f"chart-qc-{uuid.uuid4().hex}",
                "clinical",
                "chart_qc_case_review",
                "chart_qc",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, authoring_source,
              source_type, method_version, method_compile_hash, facts_contract_id,
              catalog_hash, report_template_id, is_published, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s)
            """,
            (
                version_id,
                skill_id,
                "draft",
                "nl_clinical_method_authoring_v1",
                "guideline_doc",
                "v1",
                "compile-hash",
                "chart_qc_inpatient_v2",
                "catalog-hash",
                "chart_qc_inpatient_v1",
                now,
            ),
        )
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at, run_purpose)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, case_id, dumps_json(["chart_qc_case_review"]), "success", now, "authoring_dryrun"),
        )
        return skill_id, version_id, run_id

    def _passing_case_results(self, fixtures: list[dict[str, str]]) -> list[dict[str, object]]:
        return [
            {
                "fixture_id": fixture["fixture_id"],
                "n_runs": 5,
                "diff_zero": True,
                "run_ids": [f"{fixture['fixture_id']}-run-{index}" for index in range(5)],
            }
            for fixture in fixtures
        ]

    def test_fixture_set_hash_is_order_stable(self) -> None:
        fixtures = [
            {"fixture_id": "b", "fixture_content_hash": "sha256:b"},
            {"fixture_id": "a", "fixture_content_hash": "sha256:a"},
        ]
        self.assertEqual(fixture_set_hash(fixtures), fixture_set_hash(list(reversed(fixtures))))

    def test_l5_finding_cache_round_trip(self) -> None:
        material = build_l5_finding_cache_material(
            case_version="case-v1",
            method_version="method-v1",
            file_sha256="file-sha",
            method_compile_hash="compile-hash",
            catalog_hash="catalog-hash",
        )
        with get_conn() as conn:
            _skill_id, _version_id, run_id = self._insert_skill_version_and_run(conn)
            cache_key = upsert_finding_cache(
                conn,
                cache_namespace="chart_qc:l5",
                cache_key_material=material,
                skill_version_id=None,
                case_version="case-v1",
                method_version="method-v1",
                file_sha256="file-sha",
                method_compile_hash="compile-hash",
                facts_contract_id="chart_qc_inpatient_v2",
                catalog_id="catalog",
                catalog_version="1.0.0",
                catalog_hash="catalog-hash",
                finding_payload=[{"finding_id": "f1"}],
            )
            conn.commit()
            cached = load_finding_cache(
                conn,
                cache_namespace="chart_qc:l5",
                cache_key_material=material,
                run_id=run_id,
                user_id="admin",
                role="admin",
            )
            cache_row = fetch_one(
                conn,
                "SELECT facts_contract_id, last_accessed_at FROM chart_qc_finding_cache WHERE cache_key_hash = %s",
                (cache_key,),
            )
        self.assertIsNotNone(cached)
        self.assertEqual(cached["cache_key_hash"], cache_key)
        self.assertEqual(cached["finding_payload"], [{"finding_id": "f1"}])
        self.assertEqual(cache_row["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertIsNotNone(cache_row["last_accessed_at"])

    def test_consistency_gate_validity_and_publish_gate_seed_fallback(self) -> None:
        fixtures = [
            {"fixture_id": "full", "fixture_content_hash": "sha256:1"},
            {"fixture_id": "surgery", "fixture_content_hash": "sha256:2"},
            {"fixture_id": "ocr", "fixture_content_hash": "sha256:3"},
        ]
        with get_conn() as conn:
            _skill_id, version_id, run_id = self._insert_skill_version_and_run(conn)
            execute(
                conn,
                """
                INSERT INTO method_dryrun_runs(
                  run_id, skill_version_id, catalog_hash, facts_contract_id, report_template_id,
                  method_compile_hash, fixture_set_hash, llm_seed_support, dryrun_status,
                  approved_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'approved', NOW(), NOW(), NOW())
                """,
                (
                    run_id,
                    version_id,
                    "catalog-hash",
                    "chart_qc_inpatient_v2",
                    "chart_qc_inpatient_v1",
                    "compile-hash",
                    fixture_set_hash(fixtures),
                    "unsupported",
                ),
            )
            gate_id = record_consistency_gate_run(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                facts_contract_hash="facts-hash",
                fixtures=fixtures,
                n_runs=5,
                case_results=self._passing_case_results(fixtures),
                diff_zero=True,
                ran_by=None,
            )
            conn.commit()
            valid = load_valid_consistency_gate(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                fixture_set_hash_value=fixture_set_hash(fixtures),
            )
            self.assertEqual(valid["gate_run_id"], gate_id)
            _validate_chart_qc_v2_consistency_gate(
                conn,
                {
                    "skill_version_id": version_id,
                    "last_dryrun_run_id": run_id,
                    "catalog_hash": "catalog-hash",
                    "report_template_id": "chart_qc_inpatient_v1",
                    "method_compile_hash": "compile-hash",
                },
                contract_id="chart_qc_inpatient_v2",
            )

    def test_v2_consistency_gate_requires_catalog_hash(self) -> None:
        with get_conn() as conn:
            _skill_id, version_id, run_id = self._insert_skill_version_and_run(conn)
            with self.assertRaises(ValueError) as ctx:
                _validate_chart_qc_v2_consistency_gate(
                    conn,
                    {
                        "skill_version_id": version_id,
                        "last_dryrun_run_id": run_id,
                        "catalog_hash": None,
                        "report_template_id": "chart_qc_inpatient_v1",
                        "method_compile_hash": "compile-hash",
                    },
                    contract_id="chart_qc_inpatient_v2",
                )

        self.assertEqual(str(ctx.exception), "rejected_v2_requires_catalog_hash")

    def test_expired_ocr_proxy_gate_is_invalid(self) -> None:
        fixtures = [
            {"fixture_id": "full", "fixture_content_hash": "sha256:1"},
            {"fixture_id": "surgery", "fixture_content_hash": "sha256:2"},
            {"fixture_id": "ocr", "fixture_content_hash": "sha256:3"},
        ]
        with get_conn() as conn:
            _skill_id, version_id, _run_id = self._insert_skill_version_and_run(conn)
            record_consistency_gate_run(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                facts_contract_hash="facts-hash",
                fixtures=fixtures,
                n_runs=5,
                case_results=self._passing_case_results(fixtures),
                diff_zero=True,
                ran_by=None,
                fixture_quality="synthetic_ocr_degraded_proxy",
                cutover_deadline_at=datetime.now(timezone.utc) - timedelta(days=1),
            )
            conn.commit()
            valid = load_valid_consistency_gate(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                fixture_set_hash_value=fixture_set_hash(fixtures),
            )
        self.assertIsNone(valid)

    def test_ocr_proxy_cutover_warning_lists_deadlines_within_fourteen_days(self) -> None:
        fixtures = [
            {"fixture_id": "full", "fixture_content_hash": "sha256:1"},
            {"fixture_id": "surgery", "fixture_content_hash": "sha256:2"},
            {"fixture_id": "ocr", "fixture_content_hash": "sha256:3"},
        ]
        current = datetime(2026, 5, 4, tzinfo=timezone.utc)
        with get_conn() as conn:
            _skill_id, version_id, _run_id = self._insert_skill_version_and_run(conn)
            gate_id = record_consistency_gate_run(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                facts_contract_hash="facts-hash",
                fixtures=fixtures,
                n_runs=5,
                case_results=self._passing_case_results(fixtures),
                diff_zero=True,
                ran_by=None,
                fixture_quality="synthetic_ocr_degraded_proxy",
                cutover_deadline_at=current + timedelta(days=13),
            )
            record_consistency_gate_run(
                conn,
                skill_version_id=version_id,
                catalog_hash="catalog-hash",
                facts_contract_hash="facts-hash",
                fixtures=fixtures,
                n_runs=5,
                case_results=self._passing_case_results(fixtures),
                diff_zero=True,
                ran_by=None,
                fixture_quality="synthetic_ocr_degraded_proxy",
                cutover_deadline_at=current + timedelta(days=30),
            )
            conn.commit()
            warnings = list_ocr_proxy_cutover_warnings(conn, now=current, skill_version_id=version_id)

        self.assertEqual([item["gate_run_id"] for item in warnings], [gate_id])

    def test_consistency_gate_requires_each_case_to_pass_five_runs(self) -> None:
        fixtures = [
            {"fixture_id": "full", "fixture_content_hash": "sha256:1"},
            {"fixture_id": "surgery", "fixture_content_hash": "sha256:2"},
            {"fixture_id": "ocr", "fixture_content_hash": "sha256:3"},
        ]
        case_results = self._passing_case_results(fixtures)
        case_results[0]["n_runs"] = 1
        case_results[0]["run_ids"] = ["full-run-0"]

        with get_conn() as conn:
            _skill_id, version_id, _run_id = self._insert_skill_version_and_run(conn)
            with self.assertRaises(ValueError) as ctx:
                record_consistency_gate_run(
                    conn,
                    skill_version_id=version_id,
                    catalog_hash="catalog-hash",
                    facts_contract_hash="facts-hash",
                    fixtures=fixtures,
                    n_runs=5,
                    case_results=case_results,
                    diff_zero=True,
                    ran_by=None,
                )
        self.assertEqual(str(ctx.exception), "consistency_gate_requires_five_runs_per_case")


if __name__ == "__main__":
    unittest.main()
