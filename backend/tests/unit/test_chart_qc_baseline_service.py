from __future__ import annotations

import unittest
import uuid

from app.core.database import close_pool, execute, get_conn, init_db, utc_now_iso
from app.services.chart_qc_baseline_service import build_chart_qc_baseline_snapshot


class TestChartQcBaselineService(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def _insert_run(self, conn, *, duration_ms: int, logical_calls: int, tokens: int) -> str:
        suffix = uuid.uuid4().hex
        case_id = f"case-{suffix}"
        run_id = f"run-{suffix}"
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(
              run_id, case_id, review_types_json, status, duration_ms,
              primary_skill_id, created_at, run_purpose
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_id, case_id, '["chart_qc_case_review"]', "success", duration_ms, "skill-chart-qc", now, "baseline"),
        )
        for idx in range(logical_calls):
            execute(
                conn,
                """
                INSERT INTO llm_call_audit(
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, prompt_tokens,
                  completion_tokens, created_at
                ) VALUES (%s, %s, 0, 'review_run', %s, %s, %s, 'chat', 'provider', 'provider',
                          'api', 'model', 'model', 'model-name', 1, %s, %s, NOW())
                """,
                (
                    f"audit-{uuid.uuid4().hex}",
                    f"logical-{run_id}-{idx}",
                    run_id,
                    run_id,
                    "skill_reasoning",
                    tokens // max(1, logical_calls),
                    0,
                ),
            )
        return run_id

    def test_builds_snapshot_with_shared_fixture_ids(self) -> None:
        with get_conn() as conn:
            run1 = self._insert_run(conn, duration_ms=1000, logical_calls=2, tokens=200)
            run2 = self._insert_run(conn, duration_ms=3000, logical_calls=4, tokens=400)
            conn.commit()
            snapshot = build_chart_qc_baseline_snapshot(
                conn,
                run_ids=[run1, run2],
                shared_fixture_ids=["shared_full_inpatient_synthetic_v1", "shared_ocr_degraded_synthetic_v1"],
                fixture_hashes={
                    "shared_full_inpatient_synthetic_v1": "sha256:full",
                    "shared_ocr_degraded_synthetic_v1": "sha256:ocr",
                },
                baseline_kind="reference",
            )
        self.assertEqual(snapshot["run_count"], 2)
        self.assertEqual(snapshot["metrics"]["duration_ms_p50"], 2000)
        self.assertEqual(snapshot["metrics"]["llm_logical_call_count_p50"], 3)
        self.assertEqual(snapshot["shared_fixture_hashes"]["shared_ocr_degraded_synthetic_v1"], "sha256:ocr")

    def test_requires_two_shared_fixtures(self) -> None:
        with get_conn() as conn:
            run_id = self._insert_run(conn, duration_ms=1000, logical_calls=1, tokens=100)
            conn.commit()
            with self.assertRaisesRegex(ValueError, "baseline_requires_two_shared_fixture_ids"):
                build_chart_qc_baseline_snapshot(
                    conn,
                    run_ids=[run_id],
                    shared_fixture_ids=["only-one"],
                    fixture_hashes={"only-one": "sha256:1"},
                    baseline_kind="reference",
                )


if __name__ == "__main__":
    unittest.main()
