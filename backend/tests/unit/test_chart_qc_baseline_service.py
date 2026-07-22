from __future__ import annotations

import unittest
import uuid
from contextlib import contextmanager

from app.core.database import close_pool, dumps_json, execute, get_conn, init_db, utc_now_iso
from app.services.chart_qc_baseline_service import (
    build_chart_qc_baseline_snapshot,
    build_chart_qc_stabilization_baseline,
    render_chart_qc_stabilization_baseline_markdown,
)


class TestChartQcBaselineService(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    @contextmanager
    def _test_conn(self):
        """Use the real PostgreSQL schema without committing synthetic rows."""
        with get_conn() as conn:
            try:
                yield conn
            finally:
                conn.rollback()

    def _insert_run(self, conn, *, duration_ms: int, logical_calls: int, tokens: int) -> str:
        suffix = f"chart-qc-baseline-test-{uuid.uuid4().hex}"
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

    def _insert_chart_qc_run(
        self,
        conn,
        *,
        status: str = "success",
        duration_ms: int = 1000,
        started_at: str | None = None,
        ended_at: str | None = None,
        cancel_requested_at: str | None = None,
        trace: dict | None = None,
        warning_text: str | None = None,
    ) -> str:
        suffix = f"chart-qc-baseline-test-{uuid.uuid4().hex}"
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
              primary_skill_id, created_at, started_at, ended_at,
              cancel_requested_at, warning_text, trace_json, run_purpose
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                case_id,
                '["chart_qc_case_review"]',
                status,
                duration_ms,
                "skill-chart-qc",
                now,
                started_at,
                ended_at,
                cancel_requested_at,
                warning_text,
                dumps_json(trace or {}),
                "baseline",
            ),
        )
        return run_id

    def test_builds_snapshot_with_shared_fixture_ids(self) -> None:
        with self._test_conn() as conn:
            run1 = self._insert_run(conn, duration_ms=1000, logical_calls=2, tokens=200)
            run2 = self._insert_run(conn, duration_ms=3000, logical_calls=4, tokens=400)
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
        with self._test_conn() as conn:
            run_id = self._insert_run(conn, duration_ms=1000, logical_calls=1, tokens=100)
            with self.assertRaisesRegex(ValueError, "baseline_requires_two_shared_fixture_ids"):
                build_chart_qc_baseline_snapshot(
                    conn,
                    run_ids=[run_id],
                    shared_fixture_ids=["only-one"],
                    fixture_hashes={"only-one": "sha256:1"},
                        baseline_kind="reference",
                    )

    def test_builds_stabilization_baseline_with_events_and_trace(self) -> None:
        suffix = f"chart-qc-baseline-test-{uuid.uuid4().hex}"
        case_id = f"case-{suffix}"
        run_id = f"run-{suffix}"
        file_id = f"file-{suffix}"
        source_file_id = f"sf-{suffix}"
        now = utc_now_iso()
        trace = {
            "runtime_diagnostics": [
                {
                    "code": "llm_output_parse_failed",
                    "node": "run_reasoning_units",
                    "unit_name": "unit-a",
                }
            ],
            "llm_events": [
                {
                    "task": "run_reasoning_units",
                    "unit_id": "unit-a",
                    "checkpoint_ids": ["cp-1", "cp-2"],
                    "latency_ms": 1200,
                    "prompt_chars": 3000,
                    "response_chars": 400,
                    "parse_ok": False,
                }
            ],
        }
        with self._test_conn() as conn:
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
                  primary_skill_id, created_at, run_purpose, trace_json
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    case_id,
                    '["chart_qc_case_review"]',
                    "failed",
                    2500,
                    "skill-chart-qc",
                    now,
                    "baseline",
                    dumps_json(trace),
                ),
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 1, 'run_progress', 'running', 'start', 'started', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T00:00:00+00:00"),
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 2, 'run_progress', 'failed', 'end', 'JSONDecodeError', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T00:00:02+00:00"),
            )
            execute(
                conn,
                """
                INSERT INTO files(file_id, original_name, stored_path, storage_backend, storage_key,
                                  file_sha256, file_size_bytes, created_at)
                VALUES (%s, %s, %s, 'local', %s, %s, %s, %s)
                """,
                (file_id, "case.pdf", "/tmp/case.pdf", f"uploads/{file_id}.pdf", "sha", 123, now),
            )
            execute(
                conn,
                "INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at) VALUES (%s, %s, %s, 1, %s)",
                (f"rcf-{suffix}", case_id, file_id, now),
            )
            execute(
                conn,
                "INSERT INTO source_file(source_file_id, storage_file_id, display_name, mime_type, page_count) VALUES (%s, %s, %s, %s, %s)",
                (source_file_id, file_id, "case.pdf", "application/pdf", 1),
            )
            execute(
                conn,
                "INSERT INTO pdf_page(pdf_page_id, source_file_id, page_number, raw_text, text_source) VALUES (%s, %s, 1, %s, %s)",
                (f"pdfp-{suffix}", source_file_id, "raw", "pymupdf"),
            )
            execute(
                conn,
                """
                INSERT INTO llm_call_audit(
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, status_code, elapsed_ms,
                  prompt_tokens, completion_tokens, error_kind, created_at
                ) VALUES (%s, %s, 0, 'review_run', %s, %s, 'run_reasoning_units', 'reasoning',
                          'provider', 'provider', 'api', 'model', 'model', 'model-name', 1,
                          500, 1200, 100, 20, 'JSONDecodeError', NOW())
                """,
                (f"audit-{uuid.uuid4().hex}", f"logical-{run_id}", run_id, run_id),
            )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        self.assertEqual(snapshot["sample"]["run_count"], 1)
        self.assertEqual(snapshot["metrics"]["wall_clock_duration_ms"]["p50"], 2500)
        self.assertEqual(snapshot["metrics"]["max_silent_interval_ms"]["p50"], 2000)
        self.assertEqual(snapshot["json_parse_failures"]["entry_count"], 2)
        self.assertTrue(snapshot["accel0_unit_profile"]["unit_level_trace_available"])
        self.assertEqual(snapshot["source_pdf_cache"]["runs_with_current_page_cache"], 1)
        rendered = render_chart_qc_stabilization_baseline_markdown(snapshot)
        self.assertIn("Chart QC V2 Stabilization Baseline", rendered)
        self.assertIn("attempt_sink", rendered)
        self.assertIn("parse_result_sink", rendered)
        self.assertIn("unit-a", rendered)

    def test_event_gap_uses_run_window_not_queue_wait(self) -> None:
        with self._test_conn() as conn:
            run_id = self._insert_chart_qc_run(
                conn,
                duration_ms=25000,
                started_at="2026-05-14T01:00:00+00:00",
                ended_at="2026-05-14T01:00:25+00:00",
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 1, 'run_progress', 'enqueueing', 'queued', 'queued', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T00:36:30+00:00"),
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 2, 'run_progress', 'running', 'start', 'started', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:00+00:00"),
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 3, 'run_progress', 'success', 'end', 'done', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:25+00:00"),
            )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        self.assertEqual(snapshot["metrics"]["max_silent_interval_ms"]["p50"], 25000)
        self.assertEqual(snapshot["runs"][0]["event_count"], 3)
        self.assertEqual(snapshot["runs"][0]["window_event_count"], 2)
        self.assertEqual(snapshot["runs"][0]["events_outside_run_window"], 1)
        self.assertFalse(snapshot["runs"][0]["silent_interval_clamped_to_duration"])

    def test_event_gap_marks_duration_clamp_when_terminal_event_lags(self) -> None:
        with self._test_conn() as conn:
            run_id = self._insert_chart_qc_run(
                conn,
                duration_ms=1000,
                started_at="2026-05-14T01:00:00+00:00",
                ended_at="2026-05-14T01:00:01+00:00",
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 1, 'run_progress', 'running', 'start', 'started', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:00+00:00"),
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 2, 'run_progress', 'success', 'end', 'done', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:01.500000+00:00"),
            )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        self.assertEqual(snapshot["runs"][0]["raw_max_silent_interval_ms"], 1500)
        self.assertEqual(snapshot["runs"][0]["max_silent_interval_ms"], 1000)
        self.assertTrue(snapshot["runs"][0]["silent_interval_clamped_to_duration"])

    def test_stabilization_metrics_aggregate_across_multiple_runs(self) -> None:
        durations = [1000, 3000, 5000]
        end_times = [
            "2026-05-14T01:00:01+00:00",
            "2026-05-14T01:00:03+00:00",
            "2026-05-14T01:00:05+00:00",
        ]
        run_ids: list[str] = []
        with self._test_conn() as conn:
            for duration_ms, ended_at in zip(durations, end_times):
                run_id = self._insert_chart_qc_run(
                    conn,
                    duration_ms=duration_ms,
                    started_at="2026-05-14T01:00:00+00:00",
                    ended_at=ended_at,
                )
                run_ids.append(run_id)
                execute(
                    conn,
                    """
                    INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                    VALUES (%s, %s, 1, 'run_progress', 'running', 'start', 'started', %s)
                    """,
                    (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:00+00:00"),
                )
                execute(
                    conn,
                    """
                    INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                    VALUES (%s, %s, 2, 'run_progress', 'success', 'end', 'done', %s)
                    """,
                    (f"evt-{uuid.uuid4().hex}", run_id, ended_at),
                )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=run_ids)

        self.assertEqual(snapshot["metrics"]["wall_clock_duration_ms"], {"p50": 3000, "p95": 4800, "max": 5000})
        self.assertEqual(snapshot["metrics"]["max_silent_interval_ms"], {"p50": 3000, "p95": 4800, "max": 5000})

    def test_json_failure_counts_entries_and_unique_identities(self) -> None:
        trace = {
            "runtime_diagnostics": [
                {
                    "code": "llm_output_parse_failed",
                    "node": "run_reasoning_units",
                    "unit_name": "unit-a",
                }
            ],
            "warnings": [
                {
                    "code": "llm_output_parse_failed",
                    "node": "run_reasoning_units",
                    "unit_name": "unit-a",
                }
            ],
            "llm_events": [
                {
                    "code": "llm_output_parse_failed",
                    "task": "run_reasoning_units",
                    "unit_id": "unit-a",
                    "latency_ms": 100,
                    "parse_ok": False,
                }
            ],
        }
        with self._test_conn() as conn:
            run_id = self._insert_chart_qc_run(conn, status="failed", duration_ms=1000, trace=trace)
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        failures = snapshot["json_parse_failures"]
        self.assertEqual(failures["entry_count"], 3)
        self.assertEqual(failures["unique_failure_count"], 1)
        self.assertEqual(failures["signature_count"], 3)

    def test_http_error_pattern_does_not_count_plain_http_context(self) -> None:
        with self._test_conn() as conn:
            run_id = self._insert_chart_qc_run(conn, duration_ms=1000)
            for error_kind, error_text in (
                ("http_client_v2", "provider url https://api.example.invalid/v1/chat"),
                ("http_error", "upstream returned 502"),
            ):
                execute(
                    conn,
                    """
                    INSERT INTO llm_call_audit(
                      audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id,
                      task_name, capability, provider_id, provider_name, api_base_fingerprint,
                      model_id, model_alias, model_name, config_version, elapsed_ms,
                      prompt_tokens, completion_tokens, error_kind, error_text, created_at
                    ) VALUES (%s, %s, 0, 'review_run', %s, %s, 'run_reasoning_units', 'reasoning',
                              'provider', 'provider', 'api', 'model', 'model', 'model-name', 1,
                              100, 10, 2, %s, %s, NOW())
                    """,
                    (
                        f"audit-{uuid.uuid4().hex}",
                        f"logical-{uuid.uuid4().hex}",
                        run_id,
                        run_id,
                        error_kind,
                        error_text,
                    ),
                )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        self.assertEqual(snapshot["llm_audit"]["error_attempt_count"], 2)
        self.assertEqual(snapshot["llm_audit"]["http_or_timeout_error_count"], 1)

    def test_cancel_latency_with_collapsed_timestamps_is_unmeasurable(self) -> None:
        with self._test_conn() as conn:
            run_id = self._insert_chart_qc_run(
                conn,
                status="cancelled",
                duration_ms=5000,
                started_at="2026-05-14T01:00:00+00:00",
                ended_at="2026-05-14T01:00:05+00:00",
                cancel_requested_at="2026-05-14T01:00:05+00:00",
            )
            execute(
                conn,
                """
                INSERT INTO review_run_events(event_id, run_id, seq, event_type, status, label, detail, created_at)
                VALUES (%s, %s, 1, 'run_progress', 'cancelled', 'cancelled', 'cancelled', %s)
                """,
                (f"evt-{uuid.uuid4().hex}", run_id, "2026-05-14T01:00:05+00:00"),
            )
            snapshot = build_chart_qc_stabilization_baseline(conn, run_ids=[run_id])

        self.assertIsNone(snapshot["runs"][0]["cancel_to_terminal_ms"])
        self.assertEqual(snapshot["metrics"]["cancel_to_terminal_ms"]["p50"], None)
        self.assertEqual(snapshot["metrics"]["cancel_to_terminal_unmeasurable_count"], 1)
        self.assertTrue(
            any("cancel_to_terminal cannot be measured" in gap for gap in snapshot["instrumentation_gaps"])
        )


if __name__ == "__main__":
    unittest.main()
