from __future__ import annotations

import re

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.measure_pharmacy_l1_v0_proxy import measure_patient_facts_rows, render_markdown  # noqa: E402
from scripts.medication_order_safety_pilot_run_closure import build_closure_report, render_markdown as render_closure_markdown  # noqa: E402
from scripts.medication_order_safety_pilot_smoke import run_scenarios  # noqa: E402
from scripts.medication_order_safety_real_case_closure import (  # noqa: E402
    build_closure_report_from_state as build_real_case_closure_report,
    render_markdown as render_real_case_closure_markdown,
    _source_availability_audit,
)
from scripts.medication_order_safety_batch_preflight import (  # noqa: E402
    build_batch_preflight_report,
    main as batch_preflight_main,
    render_markdown as render_batch_preflight_markdown,
)
from scripts.medication_order_safety_pilot_acceptance import (  # noqa: E402
    build_acceptance_report,
    main as pilot_acceptance_main,
    render_markdown as render_pilot_acceptance_markdown,
)
from scripts.medication_order_safety_pilot_outcome_matrix import (  # noqa: E402
    build_outcome_matrix,
    main as pilot_outcome_matrix_main,
    render_markdown as render_pilot_outcome_matrix_markdown,
)
from scripts.medication_order_safety_pilot_operations_pack import (  # noqa: E402
    build_operations_pack,
    main as pilot_operations_pack_main,
    render_markdown as render_pilot_operations_pack_markdown,
)
from scripts.medication_order_safety_pilot_candidate_smoke import (  # noqa: E402
    build_candidate_smoke_report,
    main as pilot_candidate_smoke_main,
    render_markdown as render_pilot_candidate_smoke_markdown,
)
from scripts.medication_order_safety_pilot_artifact_guard import (  # noqa: E402
    build_artifact_guard_report,
    main as pilot_artifact_guard_main,
    render_markdown as render_pilot_artifact_guard_markdown,
)
from scripts.medication_order_safety_pilot_current_status import (  # noqa: E402
    build_current_status_report,
    main as pilot_current_status_main,
    render_markdown as render_pilot_current_status_markdown,
)
from scripts.medication_order_safety_pilot_closeout import main as pilot_closeout_main  # noqa: E402
from scripts.medication_order_safety_pilot_source_backed_closeout import (  # noqa: E402
    build_source_backed_closeout_report,
    main as pilot_source_backed_closeout_main,
    render_markdown as render_pilot_source_backed_closeout_markdown,
    _source_blocker_reasons,
)
from scripts.medication_order_safety_preflight_context import resolve_manual_weight_kg  # noqa: E402
from scripts.medication_order_safety_real_case_readiness import (  # noqa: E402
    ORDER_CP_ID,
    RENAL_CP_ID,
    build_readiness_report,
    _display_path,
    main as real_case_readiness_main,
    render_markdown as render_real_case_markdown,
)


def _patient_facts_missing_weight_fixture() -> dict:
    return {
        "pharmacy_core": {
            "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": None},
            "medication_orders": [
                {
                    "raw_name": "奥美拉唑",
                    "dose_text": "20mg",
                    "frequency": "bid",
                    "route": "口服",
                    "source_refs": [{"quote": "奥美拉唑 20mg bid 口服"}],
                },
                {
                    "raw_name": "阿司匹林",
                    "dose_text": "100mg",
                    "frequency": "",
                    "route": "",
                    "source_refs": [],
                },
            ],
            "key_labs": [
                {
                    "name": "肌酐",
                    "value_text": "120",
                    "value_num": 120,
                    "unit": "umol/L",
                    "source_refs": [{"quote": "肌酐 120 umol/L"}],
                }
            ],
            "missingness": [
                {
                    "key": "missing_medication_order_core_fields",
                    "status": "unknown",
                    "related_path": "patient_facts.pharmacy_core.medication_orders.med_1",
                    "detail": "missing order core fields",
                    "source_refs": [],
                },
                {
                    "key": "missing_weight",
                    "status": "unknown",
                    "related_path": "patient_facts.pharmacy_core.patient_basics.weight_kg",
                    "detail": "missing weight",
                    "source_refs": [],
                },
            ],
        }
    }


def _sanitized_batch_preflight_fixture(*, all_ready: bool = False, missing_sentinel: bool = False) -> dict:
    summary = {
        "case_count": 2,
        "completed_cases": 2,
        "failed_cases": 0,
        "manual_context_used_cases": 1,
        "order_strict_ready_cases": 0,
        "order_subset_ready_cases": 2,
        "parse_failed_cases": 0,
        "manual_context_declared_cases": 1,
        "manual_context_ignored_cases": 0,
        "pilot_ready_cases": 2 if all_ready else 1,
        "preflight_error_cases": 0,
        "renal_blocked_cases": 0 if all_ready else 1,
        "renal_ready_cases": 2 if all_ready else 1,
        "runtime_smoke_passed_cases": 2,
        "order_core_gap_totals": {
            "orders_total": 4,
            "complete_source_backed_orders": 2,
            "incomplete_or_unsupported_orders": 2,
            "missing_field_counts": {"frequency": 2, "route": 2, "source_refs": 2},
            "raw_order_details_omitted": True,
        },
        "renal_context_gap_totals": {
            "source_backed_renal_labs": 2 if all_ready else 1,
            "missing_field_counts": {} if all_ready else {"weight": 1},
            "raw_lab_details_omitted": True,
        },
        "source_availability_totals": {
            "cases_with_source_availability": 2,
            "weight_source_status_counts": (
                {"explicit_value_present": 2}
                if all_ready
                else {"explicit_value_present": 1, "no_explicit_value_detected": 1}
            ),
            "counts": {
                "line_count": 20,
                "order_context_lines": 6,
                "frequency_context_lines": 2,
                "route_context_lines": 4,
                "frequency_and_route_context_lines": 2,
                "order_context_with_frequency_or_route_lines": 2,
                "weight_context_lines": 2,
                "explicit_weight_value_context_lines": 2 if all_ready else 1,
                "unknown_weight_context_lines": 0 if all_ready else 1,
            },
            "source_text_omitted": True,
            "source_values_omitted": True,
            "source_line_examples_omitted": True,
        },
    }
    cases = [
        {
            "case_index": 1,
            "completed": True,
            "pilot_ready": all_ready,
            "order_strict_ready": False,
            "order_subset_ready": True,
            "renal_ready": all_ready,
            "manual_context_declared": False,
            "manual_context_ignored": False,
            "manual_context_used": False,
            "runtime_smoke_passed": True,
            "preflight_error_count": 0,
            "parse_error_count": 0,
            "parse_warning_count": 0,
            "blocking_reasons": [] if all_ready else ["renal_context_checkpoint_not_ready"],
            "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
            "checkpoint_summary": {
                ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                RENAL_CP_ID: "ready_for_source_backed_renal_check" if all_ready else "insufficient_info_expected",
            },
            "source_availability": {
                "available": True,
                "weight_source_status": "explicit_value_present" if all_ready else "no_explicit_value_detected",
                "counts": {
                    "line_count": 10,
                    "order_context_lines": 3,
                    "frequency_context_lines": 1,
                    "route_context_lines": 2,
                    "frequency_and_route_context_lines": 1,
                    "order_context_with_frequency_or_route_lines": 1,
                    "weight_context_lines": 1,
                    "explicit_weight_value_context_lines": 1 if all_ready else 0,
                    "unknown_weight_context_lines": 0 if all_ready else 1,
                },
                "source_text_omitted": True,
                "source_values_omitted": True,
                "source_line_examples_omitted": True,
            },
            "order_core_gap": {
                "orders_total": 2,
                "complete_source_backed_orders": 1,
                "incomplete_or_unsupported_orders": 1,
                "missing_field_counts": {"frequency": 1, "route": 1, "source_refs": 1},
                "raw_order_details_omitted": True,
            },
            "renal_context_gap": {
                "source_backed_renal_labs": 1 if all_ready else 0,
                "missing_field_counts": {} if all_ready else {"weight": 1},
                "raw_lab_details_omitted": True,
            },
            "raw_report_omitted": True,
        },
        {
            "case_index": 2,
            "completed": True,
            "pilot_ready": True,
            "order_strict_ready": False,
            "order_subset_ready": True,
            "renal_ready": True,
            "manual_context_declared": True,
            "manual_context_ignored": False,
            "manual_context_used": True,
            "runtime_smoke_passed": True,
            "preflight_error_count": 0,
            "parse_error_count": 0,
            "parse_warning_count": 0,
            "blocking_reasons": [],
            "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
            "checkpoint_summary": {
                ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                RENAL_CP_ID: "ready_for_source_backed_renal_check",
            },
            "source_availability": {
                "available": True,
                "weight_source_status": "explicit_value_present",
                "counts": {
                    "line_count": 10,
                    "order_context_lines": 3,
                    "frequency_context_lines": 1,
                    "route_context_lines": 2,
                    "frequency_and_route_context_lines": 1,
                    "order_context_with_frequency_or_route_lines": 1,
                    "weight_context_lines": 1,
                    "explicit_weight_value_context_lines": 1,
                    "unknown_weight_context_lines": 0,
                },
                "source_text_omitted": True,
                "source_values_omitted": True,
                "source_line_examples_omitted": True,
            },
            "order_core_gap": {
                "orders_total": 2,
                "complete_source_backed_orders": 1,
                "incomplete_or_unsupported_orders": 1,
                "missing_field_counts": {"frequency": 1, "route": 1, "source_refs": 1},
                "raw_order_details_omitted": True,
            },
            "renal_context_gap": {
                "source_backed_renal_labs": 1,
                "missing_field_counts": {},
                "raw_lab_details_omitted": True,
            },
            "raw_report_omitted": True,
        },
    ]
    input_meta = {
        "manifest_path_omitted": True,
        "input_paths_omitted": True,
        "input_filenames_omitted": True,
        "raw_pdfs_not_committed": True,
        "case_count_requested": 2,
    }
    if missing_sentinel:
        input_meta["input_paths_omitted"] = False
        cases[0]["raw_report_omitted"] = False
    return {
        "schema_version": "medication_order_safety_batch_preflight/v1",
        "input": input_meta,
        "runtime": {"default_mode": "mock_llm_no_external_call", "manual_context_mode": "allow_manual_context"},
        "summary": summary,
        "cases": cases,
        "privacy_note": "sanitized",
    }


def _candidate_manifest_fixture(case1_pdf: str, case2_pdf: str, manual_context_json: str | None = None) -> dict:
    case2: dict[str, str] = {"case_pdf": case2_pdf}
    if manual_context_json is not None:
        case2["manual_context_json"] = manual_context_json
    return {
        "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
        "cases": [
            {"case_pdf": case1_pdf},
            case2,
        ],
    }


def _fake_candidate_closure_report() -> dict:
    return {
        "pilot_gate": {
            "pilot_ready": True,
            "blocking_reasons": [],
            "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
        },
        "real_case_runtime_smoke": {"passed": True},
        "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
        "manual_renal_context": {"manual_weight_provided": True},
        "checkpoint_summary": {
            ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
            RENAL_CP_ID: "ready_for_source_backed_renal_check",
        },
    }


def _candidate_smoke_fixture(*, passed: bool = True) -> dict:
    return {
        "schema_version": "medication_order_safety_pilot_candidate_smoke/v1",
        "input": {
            "input_paths_omitted": True,
            "input_filenames_omitted": True,
            "raw_reports_omitted": True,
        },
        "decision": {
            "decision": "candidate_smoke_passed" if passed else "candidate_smoke_failed",
            "all_selected_candidates_passed": passed,
            "blocking_reasons": [] if passed else ["candidate_smoke_failed"],
        },
        "summary": {
            "manifest_case_count": 2,
            "selected_candidate_cases": 2,
            "skipped_cases": 0,
            "completed_candidate_cases": 2 if passed else 1,
            "candidate_smoke_passed_cases": 2 if passed else 1,
            "candidate_smoke_failed_cases": 0 if passed else 1,
            "manual_context_used_cases": 1,
            "runtime_smoke_passed_cases": 2 if passed else 1,
            "preflight_error_cases": 0,
            "parse_failed_cases": 0,
        },
        "case_indexes": {
            "selected_for_candidate_smoke": [1, 2],
            "skipped_not_accepted": [],
            "candidate_smoke_passed": [1, 2] if passed else [1],
            "candidate_smoke_failed": [] if passed else [2],
        },
        "cases": [
            {"case_index": 1, "raw_report_omitted": True},
            {"case_index": 2, "raw_report_omitted": True},
        ],
        "privacy_note": "sanitized",
    }


def _pilot_smoke_fixture(*, passed: bool = True) -> dict:
    return {
        "schema_version": "medication_order_safety_pilot_smoke/v1",
        "synthetic_no_phi": True,
        "scenario_count": 5,
        "passed": passed,
        "scenarios": [],
    }



def _scrub_timestamps(text):
    """generated_at microseconds can contain a forbidden sentinel such as 105."""
    return re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.]+(?:\+00:00|Z)?", "<timestamp>", text)

class PharmacyReadinessScriptTests(unittest.TestCase):
    def test_proxy_measurement_reports_aggregate_launch_fact_coverage(self) -> None:
        rows = [
            {
                "patient_facts_json": json.dumps(
                    {
                        "pharmacy_core": {
                            "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": 70},
                            "medication_orders": [
                                {
                                    "raw_name": "奥美拉唑",
                                    "dose_text": "20mg",
                                    "frequency": "bid",
                                    "route": "口服",
                                    "source_refs": [{"quote": "医嘱证据"}],
                                }
                            ],
                            "key_labs": [
                                {
                                    "name": "肌酐",
                                    "value_text": "120",
                                    "value_num": 120,
                                    "unit": "umol/L",
                                    "source_refs": [{"quote": "检验证据"}],
                                }
                            ],
                            "missingness": [],
                        }
                    },
                    ensure_ascii=False,
                )
            },
            {
                "patient_facts_json": json.dumps(
                    {
                        "medications": [
                            {"name": "阿司匹林", "dose": "", "frequency": "", "route": "", "source_refs": []}
                        ],
                        "lab_results": [{"item": "ALT", "value": "33", "unit": "U/L"}],
                        "age": None,
                        "sex": "unknown",
                        "weight": None,
                    },
                    ensure_ascii=False,
                )
            },
        ]

        report = measure_patient_facts_rows(rows)

        self.assertEqual(report["cases_scanned"], 2)
        self.assertEqual(report["cases_parsed"], 2)
        self.assertEqual(report["source_modes"], {"legacy_proxy": 1, "pharmacy_core": 1})
        self.assertEqual(report["coverage"]["has_source_backed_complete_order_core"]["cases"], 1)
        self.assertEqual(report["coverage"]["has_renal_lab"]["cases"], 1)
        self.assertEqual(report["coverage"]["has_source_backed_renal_lab"]["cases"], 1)
        self.assertEqual(report["coverage_by_source"]["pharmacy_core"]["has_source_backed_complete_order_core"]["cases"], 1)
        self.assertEqual(report["coverage_by_source"]["legacy_proxy"]["has_source_backed_complete_order_core"]["cases"], 0)
        self.assertEqual(report["evidence_summary"]["medication_orders_without_source_refs"], 1)

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_markdown(report)
        self.assertNotIn("奥美拉唑", serialized)
        self.assertNotIn("阿司匹林", serialized)
        self.assertNotIn("医嘱证据", serialized)
        self.assertNotIn("奥美拉唑", markdown)

    def test_medication_order_safety_synthetic_smoke_scenarios_pass(self) -> None:
        report = run_scenarios(["missing_context", "disallowed_pass", "renal_missingness", "order_subset_issue", "source_backed_issue"])

        self.assertTrue(report["synthetic_no_phi"])
        self.assertTrue(report["passed"], report)
        by_name = {item["scenario"]: item for item in report["scenarios"]}
        self.assertEqual(
            by_name["disallowed_pass"]["actual_status"]["order_core_fields_source_backed"],
            "insufficient_info",
        )
        self.assertEqual(
            by_name["renal_missingness"]["actual_status"]["renal_dose_context_source_backed"],
            "insufficient_info",
        )
        self.assertEqual(
            by_name["source_backed_issue"]["actual_status"]["order_core_fields_source_backed"],
            "issue",
        )
        self.assertEqual(
            by_name["order_subset_issue"]["actual_status"]["order_core_fields_source_backed"],
            "issue",
        )

    def test_pilot_run_closure_smoke_without_db(self) -> None:
        report = build_closure_report(execute_db=False)

        self.assertTrue(report["passed"], report)
        self.assertFalse(report["execute_db"])
        self.assertTrue(report["checks"]["product"])
        self.assertTrue(report["checks"]["package"])
        self.assertTrue(report["checks"]["runtime_smoke"])
        self.assertTrue(report["checks"]["db_creation"])
        self.assertTrue(report["product"]["checks"]["support_status_pilot"])
        self.assertTrue(report["product"]["checks"]["dry_run_recommends_pharmacy_contract"])
        self.assertTrue(report["package"]["checks"]["pharmacy_paths_rejected_without_contract"])
        self.assertTrue(report["package"]["checks"]["pharmacy_paths_accepted_with_contract"])
        self.assertTrue(report["package"]["checks"]["allowed_statuses_excludes_ok"])
        self.assertTrue(report["runtime_smoke"]["smoke"]["passed"])
        scenarios = {item["scenario"] for item in report["runtime_smoke"]["smoke"]["scenarios"]}
        self.assertIn("order_subset_issue", scenarios)

        markdown = render_closure_markdown(report)
        self.assertIn("Pilot Run Closure", markdown)
        self.assertIn("DB creation executed: `False`", markdown)
        self.assertNotIn("synthetic-drug-a", _scrub_timestamps(json.dumps(report, ensure_ascii=False)))

    def test_real_case_readiness_report_is_sanitized_and_checkpoint_specific(self) -> None:
        report = build_readiness_report(
            [
                {
                    "pharmacy_core": {
                        "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": 70},
                        "medication_orders": [
                            {
                                "raw_name": "奥美拉唑",
                                "dose_text": "20mg",
                                "frequency": "bid",
                                "route": "口服",
                                "source_refs": [{"quote": "奥美拉唑 20mg bid 口服"}],
                            },
                            {
                                "raw_name": "阿司匹林",
                                "dose_text": "100mg",
                                "frequency": "",
                                "route": "",
                                "source_refs": [],
                            }
                        ],
                        "key_labs": [
                            {
                                "name": "肌酐",
                                "value_text": "120",
                                "value_num": 120,
                                "unit": "umol/L",
                                "source_refs": [{"quote": "肌酐 120 umol/L"}],
                            }
                        ],
                        "missingness": [],
                    }
                },
                {
                    "pharmacy_core": {
                        "patient_basics": {"age_years": 72, "sex": "female", "weight_kg": None},
                        "medication_orders": [
                            {
                                "raw_name": "阿司匹林",
                                "dose_text": "100mg",
                                "frequency": "qd",
                                "route": "口服",
                                "source_refs": [],
                            }
                        ],
                        "key_labs": [],
                        "missingness": [
                            {
                                "key": "missing_weight",
                                "status": "unknown",
                                "related_path": "patient_facts.pharmacy_core.patient_basics.weight_kg",
                                "detail": "missing weight",
                                "source_refs": [],
                            },
                            {
                                "key": "missing_renal_function_lab",
                                "status": "unknown",
                                "related_path": "patient_facts.pharmacy_core.key_labs",
                                "detail": "missing renal lab",
                                "source_refs": [],
                            },
                        ],
                    }
                },
            ]
        )

        self.assertEqual(report["case_count"], 2)
        self.assertEqual(
            report["checkpoint_status_counts"][ORDER_CP_ID],
            {"insufficient_info_expected": 1, "ready_for_source_backed_issue_check": 1},
        )
        self.assertEqual(
            report["checkpoint_status_counts"][RENAL_CP_ID],
            {"insufficient_info_expected": 1, "ready_for_source_backed_renal_check": 1},
        )
        self.assertEqual(report["coverage"]["has_source_backed_complete_order_core"]["cases"], 1)
        self.assertEqual(report["coverage"]["has_source_backed_renal_lab"]["cases"], 1)
        self.assertEqual(report["checkpoint_reason_counts"][ORDER_CP_ID]["missing_source_backed_complete_order_core"], 1)
        self.assertEqual(report["checkpoint_reason_counts"][RENAL_CP_ID]["missing_weight"], 1)
        self.assertEqual(report["checkpoint_reason_counts"][RENAL_CP_ID]["missing_source_backed_renal_function_lab"], 1)

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_real_case_markdown(report)
        self.assertNotIn("奥美拉唑", serialized)
        self.assertNotIn("阿司匹林", serialized)
        self.assertNotIn("肌酐", serialized)
        self.assertNotIn("奥美拉唑", markdown)
        self.assertNotIn("阿司匹林", markdown)
        self.assertNotIn("肌酐", markdown)

    def test_real_case_readiness_display_path_accepts_tmp_outputs(self) -> None:
        tmp_path = Path("/tmp/medication_order_safety_real_pilot/out.json")
        self.assertEqual(_display_path(tmp_path), str(tmp_path))

    def test_real_case_readiness_manual_weight_matches_closure_preflight_semantics(self) -> None:
        patient_facts = _patient_facts_missing_weight_fixture()
        default_report = build_readiness_report([patient_facts])
        manual_report = build_readiness_report([patient_facts], manual_weight_kg=105)

        serialized = _scrub_timestamps(json.dumps(manual_report, ensure_ascii=False))
        markdown = render_real_case_markdown(manual_report)
        self.assertEqual(
            default_report["checkpoint_status_counts"][RENAL_CP_ID],
            {"insufficient_info_expected": 1},
        )
        self.assertEqual(
            manual_report["checkpoint_status_counts"][RENAL_CP_ID],
            {"ready_for_source_backed_renal_check": 1},
        )
        self.assertTrue(manual_report["manual_renal_context"]["manual_weight_provided"])
        self.assertTrue(manual_report["manual_renal_context"]["manual_weight_value_omitted"])
        self.assertTrue(manual_report["manual_renal_context"]["applied_to_pilot_preflight_only"])
        self.assertEqual(manual_report["cases"][0]["coverage"]["has_weight"], True)
        self.assertNotIn("missing_weight", manual_report["cases"][0]["missingness_keys"])
        self.assertIn("Manual renal weight provided: `True`", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "source_refs", "raw text"):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_real_case_readiness_cli_accepts_manual_weight_without_leaking_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            input_path = tmp / "facts.json"
            output_prefix = tmp / "readiness"
            input_path.write_text(
                json.dumps({"patient_facts": _patient_facts_missing_weight_fixture()}, ensure_ascii=False),
                encoding="utf-8",
            )

            exit_code = real_case_readiness_main(
                [
                    "--patient-facts-json",
                    str(input_path),
                    "--manual-weight-kg",
                    "105",
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertEqual(
                report["checkpoint_status_counts"][RENAL_CP_ID],
                {"ready_for_source_backed_renal_check": 1},
            )
            self.assertTrue(report["manual_renal_context"]["manual_weight_provided"])
            self.assertIn("Manual renal weight provided: `True`", markdown)
            for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "source_refs", "raw text"):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_real_case_readiness_cli_accepts_manual_context_sidecar_without_leaking_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            input_path = tmp / "facts.json"
            sidecar_path = tmp / "manual-context.json"
            output_prefix = tmp / "readiness"
            input_path.write_text(
                json.dumps({"patient_facts": _patient_facts_missing_weight_fixture()}, ensure_ascii=False),
                encoding="utf-8",
            )
            sidecar_path.write_text(json.dumps({"manual_weight_kg": 105}), encoding="utf-8")

            exit_code = real_case_readiness_main(
                [
                    "--patient-facts-json",
                    str(input_path),
                    "--manual-context-json",
                    str(sidecar_path),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertEqual(
                report["checkpoint_status_counts"][RENAL_CP_ID],
                {"ready_for_source_backed_renal_check": 1},
            )
            self.assertTrue(report["manual_renal_context"]["manual_weight_provided"])
            for forbidden in ("105", "manual-context.json", "奥美拉唑", "阿司匹林", "肌酐", "\"quote\"", "raw text"):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_manual_context_sidecar_rejects_extra_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sidecar_path = Path(tmpdir) / "manual-context.json"
            sidecar_path.write_text(json.dumps({"manual_weight_kg": 105, "patient_name": "测试患者"}), encoding="utf-8")

            with self.assertRaises(ValueError):
                resolve_manual_weight_kg(manual_context_json=sidecar_path)

    def test_manual_context_sidecar_conflict_is_reported_before_file_read(self) -> None:
        with self.assertRaisesRegex(ValueError, "Use either --manual-weight-kg or --manual-context-json"):
            resolve_manual_weight_kg(manual_weight_kg=80, manual_context_json="/tmp/does-not-exist-manual-context.json")

    def test_manual_weight_validation_rejects_unusable_values(self) -> None:
        patient_facts = _patient_facts_missing_weight_fixture()
        for value in (0, -1, 1000):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    build_readiness_report([patient_facts], manual_weight_kg=value)

    def test_real_case_closure_report_is_sanitized(self) -> None:
        report = build_real_case_closure_report(
            {
                "errors": [{"node": "parse_pdf", "message": "secret-file-name.pdf failed"}],
                "warnings": [{"node": "parse_pdf", "message": "secret-file-name.pdf warning"}],
                "parsed_text": "患者姓名：测试患者。\n给予奥美拉唑 20mg bid 口服。\n体重未见明确记录。",
                "parsed_pages": [{"text": "raw page text"}],
                "chunks": [{"text": "奥美拉唑 20mg bid 口服"}],
                "llm_events": [{"task": "extract_segment_facts"}],
                "patient_facts": {
                    "pharmacy_core": {
                        "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": None},
                        "medication_orders": [
                            {
                                "raw_name": "奥美拉唑",
                                "dose_text": "20mg",
                                "frequency": "bid",
                                "route": "口服",
                                "source_refs": [{"quote": "奥美拉唑 20mg bid 口服"}],
                            },
                            {
                                "raw_name": "阿司匹林",
                                "dose_text": "100mg",
                                "frequency": "",
                                "route": "",
                                "source_refs": [],
                            }
                        ],
                        "key_labs": [],
                        "missingness": [
                            {
                                "key": "missing_medication_order_core_fields",
                                "status": "unknown",
                                "related_path": "patient_facts.pharmacy_core.medication_orders.med_1",
                                "detail": "missing order core fields",
                                "source_refs": [],
                            },
                            {
                                "key": "missing_weight",
                                "status": "unknown",
                                "related_path": "patient_facts.pharmacy_core.patient_basics.weight_kg",
                                "detail": "missing weight",
                                "source_refs": [],
                            }
                        ],
                    }
                },
            },
            allow_external_llm=False,
            parse_strategy="fast",
        )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_real_case_closure_markdown(report)
        self.assertEqual(report["schema_version"], "medication_order_safety_real_case_closure/v5")
        self.assertEqual(report["extraction_summary"]["parse_error_nodes"], {"parse_pdf": 1})
        self.assertEqual(
            report["checkpoint_summary"][ORDER_CP_ID],
            "ready_for_complete_source_backed_subset_issue_check",
        )
        self.assertEqual(
            report["checkpoint_summary"][RENAL_CP_ID],
            "insufficient_info_expected",
        )
        self.assertFalse(report["pilot_gate"]["pilot_ready"])
        self.assertFalse(report["pilot_gate"]["order_strict_ready"])
        self.assertTrue(report["pilot_gate"]["order_subset_ready"])
        self.assertEqual(report["pilot_gate"]["order_evaluation_policy"], "complete_source_backed_orders_only")
        self.assertFalse(report["pilot_gate"]["renal_ready"])
        self.assertEqual(report["pilot_gate"]["renal_weight_source_status"], "no_explicit_value_detected")
        self.assertFalse(report["pilot_gate"]["manual_weight_provided"])
        self.assertEqual(report["pilot_gate"]["blocking_reasons"], ["renal_context_checkpoint_not_ready"])
        self.assertEqual(report["pilot_gate"]["non_blocking_reasons"], ["order_subset_mode:missing_medication_order_core_fields"])
        self.assertEqual(report["gap_drilldown"]["order_core"]["missing_field_counts"]["frequency"], 1)
        self.assertEqual(report["gap_drilldown"]["order_core"]["missing_field_counts"]["route"], 1)
        self.assertEqual(report["gap_drilldown"]["order_core"]["missing_field_counts"]["source_refs"], 1)
        self.assertEqual(report["gap_drilldown"]["renal_context"]["missing_field_counts"]["weight"], 1)
        self.assertGreaterEqual(report["source_availability"]["counts"]["frequency_context_lines"], 1)
        self.assertGreaterEqual(report["source_availability"]["counts"]["route_context_lines"], 1)
        self.assertGreaterEqual(report["source_availability"]["counts"]["weight_context_lines"], 1)
        self.assertEqual(report["source_availability"]["counts"]["explicit_weight_value_context_lines"], 0)
        self.assertGreaterEqual(report["source_availability"]["counts"]["unknown_weight_context_lines"], 1)
        self.assertEqual(report["source_availability"]["weight_source_status"], "no_explicit_value_detected")
        self.assertFalse(report["manual_renal_context"]["manual_weight_provided"])
        self.assertTrue(report["manual_renal_context"]["manual_weight_value_omitted"])
        self.assertFalse(report["manual_renal_context"]["applied_to_pilot_preflight_only"])
        self.assertEqual(report["readiness"]["manual_renal_context"], report["manual_renal_context"])
        self.assertTrue(report["real_case_runtime_smoke"]["passed"], report["real_case_runtime_smoke"])
        self.assertEqual(
            report["real_case_runtime_smoke"]["actual_status"][ORDER_CP_ID],
            "issue",
        )
        self.assertEqual(
            report["real_case_runtime_smoke"]["actual_status"][RENAL_CP_ID],
            "insufficient_info",
        )
        self.assertIn("Pilot ready: `False`", markdown)
        self.assertIn("Order subset ready: `True`", markdown)
        self.assertIn("Manual weight provided: `False`", markdown)
        self.assertIn("Source Availability Audit", markdown)
        self.assertIn("Real-Case Runtime Smoke", markdown)
        self.assertIn("Order missing field counts", markdown)
        for forbidden in ("测试患者", "奥美拉唑", "阿司匹林", "secret-file-name.pdf", "raw page text"):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_real_case_closure_renal_gap_uses_shared_unknown_values(self) -> None:
        report = build_real_case_closure_report(
            {
                "patient_facts": {
                    "pharmacy_core": {
                        "patient_basics": {"age_years": 67, "sex": "未知", "weight_kg": 70},
                        "medication_orders": [],
                        "key_labs": [],
                        "missingness": [],
                    }
                }
            },
            allow_external_llm=False,
            parse_strategy="fast",
        )

        self.assertEqual(report["gap_drilldown"]["renal_context"]["missing_field_counts"]["sex"], 1)

    def test_source_availability_audit_classifies_explicit_weight_without_raw_values(self) -> None:
        report = _source_availability_audit("生命体征记录：体重 105kg。")

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        self.assertEqual(report["counts"]["explicit_weight_value_context_lines"], 1)
        self.assertEqual(report["counts"]["unknown_weight_context_lines"], 0)
        self.assertEqual(report["weight_source_status"], "explicit_value_present")
        self.assertNotIn("105", serialized)
        self.assertNotIn("体重 105kg", serialized)

    def test_source_availability_audit_does_not_treat_mg_per_kg_as_weight(self) -> None:
        report = _source_availability_audit("给药剂量按 5 mg/kg/day 计算。")

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        self.assertEqual(report["counts"]["weight_context_lines"], 1)
        self.assertEqual(report["counts"]["explicit_weight_value_context_lines"], 0)
        self.assertEqual(report["weight_source_status"], "no_explicit_value_detected")
        self.assertNotIn("5", serialized)
        self.assertNotIn("mg/kg", serialized)

    def test_manual_weight_pilot_input_can_close_renal_gate_without_leaking_value(self) -> None:
        report = build_real_case_closure_report(
            {
                "parsed_text": "患者姓名：测试患者。\n给予奥美拉唑 20mg bid 口服。\n体重未见明确记录。",
                "patient_facts": _patient_facts_missing_weight_fixture(),
            },
            allow_external_llm=False,
            parse_strategy="fast",
            manual_weight_kg=105,
        )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_real_case_closure_markdown(report)
        self.assertTrue(report["pilot_gate"]["pilot_ready"])
        self.assertTrue(report["pilot_gate"]["renal_ready"])
        self.assertTrue(report["pilot_gate"]["order_subset_ready"])
        self.assertTrue(report["pilot_gate"]["manual_weight_provided"])
        self.assertTrue(report["manual_renal_context"]["manual_weight_provided"])
        self.assertEqual(report["readiness"]["manual_renal_context"], report["manual_renal_context"])
        self.assertTrue(report["manual_renal_context"]["manual_weight_value_omitted"])
        self.assertTrue(report["manual_renal_context"]["applied_to_pilot_preflight_only"])
        self.assertEqual(report["pilot_gate"]["blocking_reasons"], [])
        self.assertEqual(report["pilot_gate"]["non_blocking_reasons"], ["order_subset_mode:missing_medication_order_core_fields"])
        self.assertEqual(report["gap_drilldown"]["renal_context"]["missing_field_counts"]["weight"], 0)
        self.assertEqual(report["checkpoint_summary"][RENAL_CP_ID], "ready_for_source_backed_renal_check")
        self.assertEqual(report["real_case_runtime_smoke"]["actual_status"][RENAL_CP_ID], "issue")
        self.assertTrue(report["real_case_runtime_smoke"]["raw_findings_omitted"])
        self.assertIn("Pilot ready: `True`", markdown)
        self.assertIn("Manual weight provided: `True`", markdown)
        for forbidden in ("105", "测试患者", "奥美拉唑", "阿司匹林", "肌酐", "体重未见", "raw text", "quote"):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_batch_preflight_cli_writes_sanitized_aggregate_matrix(self) -> None:
        def fake_report(*, manual_weight: bool) -> dict:
            return {
                "pilot_gate": {
                    "pilot_ready": manual_weight,
                    "order_strict_ready": False,
                    "order_subset_ready": True,
                    "renal_ready": manual_weight,
                    "manual_weight_provided": manual_weight,
                    "blocking_reasons": [] if manual_weight else ["renal_context_checkpoint_not_ready"],
                    "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
                },
                "real_case_runtime_smoke": {"passed": True},
                "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
                "manual_renal_context": {
                    "manual_weight_provided": manual_weight,
                    "manual_weight_value_omitted": True,
                    "applied_to_pilot_preflight_only": manual_weight,
                },
                "checkpoint_summary": {
                    ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                    RENAL_CP_ID: "ready_for_source_backed_renal_check" if manual_weight else "insufficient_info_expected",
                },
            }

        def fake_run_pdf_closure(case_pdf: Path, **kwargs: object) -> dict:
            if case_pdf.name == "case-fails.pdf":
                raise RuntimeError("secret path /Users/ryan/Downloads/脑卒中0447210_韩吉华.pdf raw text")
            return fake_report(manual_weight=kwargs.get("manual_weight_kg") is not None)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sidecar_path = tmp / "manual-context.json"
            manifest_path = tmp / "manifest.json"
            output_prefix = tmp / "batch-preflight"
            sidecar_path.write_text(json.dumps({"manual_weight_kg": 105}), encoding="utf-8")
            manifest_path.write_text(
                json.dumps(
                    {
                        "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
                        "cases": [
                            {"case_pdf": "case-a-secret-name.pdf", "manual_context_json": "manual-context.json"},
                            {"case_pdf": "case-b-secret-name.pdf"},
                            {"case_pdf": "case-fails.pdf"},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            with patch(
                "scripts.medication_order_safety_batch_preflight.run_pdf_closure",
                side_effect=fake_run_pdf_closure,
            ):
                exit_code = batch_preflight_main(
                    [
                        "--manifest",
                        str(manifest_path),
                        "--output-prefix",
                        str(output_prefix),
                    ]
                )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertEqual(report["schema_version"], "medication_order_safety_batch_preflight/v1")
            self.assertEqual(report["summary"]["case_count"], 3)
            self.assertEqual(report["summary"]["completed_cases"], 2)
            self.assertEqual(report["summary"]["failed_cases"], 1)
            self.assertEqual(report["summary"]["preflight_error_cases"], 1)
            self.assertEqual(report["summary"]["parse_failed_cases"], 0)
            self.assertEqual(report["summary"]["pilot_ready_cases"], 1)
            self.assertEqual(report["summary"]["order_subset_ready_cases"], 2)
            self.assertEqual(report["summary"]["renal_blocked_cases"], 1)
            self.assertEqual(report["summary"]["manual_context_declared_cases"], 1)
            self.assertEqual(report["summary"]["manual_context_ignored_cases"], 0)
            self.assertEqual(report["summary"]["manual_context_used_cases"], 1)
            self.assertEqual(report["summary"]["runtime_smoke_passed_cases"], 2)
            self.assertEqual(report["cases"][2]["preflight_error_count"], 1)
            self.assertEqual(report["cases"][2]["parse_error_count"], 0)
            self.assertEqual(report["cases"][2]["blocking_reasons"], ["case_preflight_failed"])
            self.assertTrue(report["cases"][2]["error_message_omitted"])
            self.assertIn("Readiness Matrix", markdown)
            self.assertIn("Manual context used cases: `1`", markdown)
            self.assertIn("Preflight error cases: `1`", markdown)
            self.assertIn("Parse failed cases: `0`", markdown)
            for forbidden in (
                "105",
                "manual-context.json",
                "manifest.json",
                "case-a-secret-name.pdf",
                "case-b-secret-name.pdf",
                "case-fails.pdf",
                "韩吉华",
                "/Users/ryan",
                "Downloads",
                "raw text",
                "quote",
            ):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_batch_preflight_markdown_omits_raw_report_content(self) -> None:
        markdown = render_batch_preflight_markdown(
            {
                "generated_at": "2026-05-22T00:00:00+00:00",
                "runtime": {"default_mode": "mock_llm_no_external_call"},
                "summary": {
                    "case_count": 1,
                    "completed_cases": 1,
                    "failed_cases": 0,
                    "pilot_ready_cases": 1,
                    "order_subset_ready_cases": 1,
                    "renal_blocked_cases": 0,
                    "manual_context_used_cases": 1,
                    "runtime_smoke_passed_cases": 1,
                },
                "cases": [
                    {
                        "case_index": 1,
                        "completed": True,
                        "pilot_ready": True,
                        "order_strict_ready": False,
                        "order_subset_ready": True,
                        "renal_ready": True,
                        "manual_context_used": True,
                        "runtime_smoke_passed": True,
                        "blocking_reasons": [],
                    }
                ],
                "scope_note": "scope",
                "privacy_note": "privacy",
            }
        )

        self.assertIn("Batch Preflight", markdown)
        self.assertNotIn("raw_report", markdown)

    def test_batch_preflight_source_backed_only_ignores_manual_context_sidecar(self) -> None:
        def fake_run_pdf_closure(_case_pdf: Path, **kwargs: object) -> dict:
            self.assertIsNone(kwargs.get("manual_weight_kg"))
            return {
                "pilot_gate": {
                    "pilot_ready": False,
                    "order_strict_ready": False,
                    "order_subset_ready": True,
                    "renal_ready": False,
                    "blocking_reasons": ["renal_context_checkpoint_not_ready"],
                    "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
                },
                "real_case_runtime_smoke": {"passed": True},
                "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
                "manual_renal_context": {"manual_weight_provided": False},
                "checkpoint_summary": {
                    ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                    RENAL_CP_ID: "insufficient_info_expected",
                },
                "gap_drilldown": {
                    "order_core": {
                        "orders_total": 1,
                        "complete_source_backed_orders": 1,
                        "incomplete_or_unsupported_orders": 0,
                        "missing_field_counts": {},
                    },
                    "renal_context": {
                        "source_backed_renal_labs": 0,
                        "missing_field_counts": {"weight": 1},
                    },
                },
            }

        manifest = {
            "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
            "cases": [{"case_pdf": "case-a.pdf", "manual_context_json": "/tmp/does-not-exist-manual-context.json"}],
        }

        with patch("scripts.medication_order_safety_batch_preflight.run_pdf_closure", side_effect=fake_run_pdf_closure):
            report = build_batch_preflight_report(
                manifest,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
                manual_context_mode="source_backed_only",
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_batch_preflight_markdown(report)
        self.assertEqual(report["runtime"]["manual_context_mode"], "source_backed_only")
        self.assertEqual(report["summary"]["manual_context_declared_cases"], 1)
        self.assertEqual(report["summary"]["manual_context_ignored_cases"], 1)
        self.assertEqual(report["summary"]["manual_context_used_cases"], 0)
        self.assertTrue(report["cases"][0]["manual_context_declared"])
        self.assertTrue(report["cases"][0]["manual_context_ignored"])
        self.assertIn("Manual context ignored cases: `1`", markdown)
        for forbidden in ("does-not-exist-manual-context.json", "case-a.pdf", "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_batch_preflight_summarizes_strict_order_and_renal_gap_counts(self) -> None:
        def fake_run_pdf_closure(_case_pdf: Path, **_kwargs: object) -> dict:
            return {
                "pilot_gate": {
                    "pilot_ready": True,
                    "order_strict_ready": False,
                    "order_subset_ready": True,
                    "renal_ready": True,
                    "blocking_reasons": [],
                    "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
                },
                "real_case_runtime_smoke": {"passed": True},
                "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
                "manual_renal_context": {"manual_weight_provided": False},
                "checkpoint_summary": {
                    ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                    RENAL_CP_ID: "ready_for_source_backed_renal_check",
                },
                "gap_drilldown": {
                    "order_core": {
                        "orders_total": 2,
                        "complete_source_backed_orders": 1,
                        "incomplete_or_unsupported_orders": 1,
                        "missing_field_counts": {"frequency": 1, "route": 1, "source_refs": 1},
                    },
                    "renal_context": {
                        "source_backed_renal_labs": 1,
                        "missing_field_counts": {},
                    },
                },
            }

        manifest = {
            "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
            "cases": [{"case_pdf": "case-a.pdf"}, {"case_pdf": "case-b.pdf"}],
        }

        with patch("scripts.medication_order_safety_batch_preflight.run_pdf_closure", side_effect=fake_run_pdf_closure):
            report = build_batch_preflight_report(
                manifest,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_batch_preflight_markdown(report)
        self.assertEqual(report["summary"]["order_core_gap_totals"]["orders_total"], 4)
        self.assertEqual(report["summary"]["order_core_gap_totals"]["complete_source_backed_orders"], 2)
        self.assertEqual(report["summary"]["order_core_gap_totals"]["incomplete_or_unsupported_orders"], 2)
        self.assertEqual(
            report["summary"]["order_core_gap_totals"]["missing_field_counts"],
            {"frequency": 2, "route": 2, "source_refs": 2},
        )
        self.assertEqual(report["summary"]["renal_context_gap_totals"]["source_backed_renal_labs"], 2)
        self.assertEqual(report["cases"][0]["order_core_gap"]["complete_source_backed_orders"], 1)
        self.assertIn("Complete source-backed orders: `2`", markdown)
        for forbidden in ("case-a.pdf", "case-b.pdf", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_batch_preflight_omits_unrecognized_gap_count_keys(self) -> None:
        def fake_run_pdf_closure(_case_pdf: Path, **_kwargs: object) -> dict:
            return {
                "pilot_gate": {
                    "pilot_ready": True,
                    "order_strict_ready": False,
                    "order_subset_ready": True,
                    "renal_ready": True,
                    "blocking_reasons": [],
                    "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
                },
                "real_case_runtime_smoke": {"passed": True},
                "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
                "manual_renal_context": {"manual_weight_provided": False},
                "checkpoint_summary": {
                    ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                    RENAL_CP_ID: "ready_for_source_backed_renal_check",
                },
                "gap_drilldown": {
                    "order_core": {
                        "orders_total": 1,
                        "complete_source_backed_orders": 1,
                        "incomplete_or_unsupported_orders": 0,
                        "missing_field_counts": {
                            "frequency": 1,
                            "韩吉华_secret_key": 2,
                            "raw text /Users/ryan/x.pdf": 3,
                        },
                    },
                    "renal_context": {
                        "source_backed_renal_labs": 1,
                        "missing_field_counts": {"weight": 1, "manual-context.json": 4},
                    },
                },
            }

        manifest = {
            "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
            "cases": [{"case_pdf": "case-a.pdf"}],
        }

        with patch("scripts.medication_order_safety_batch_preflight.run_pdf_closure", side_effect=fake_run_pdf_closure):
            report = build_batch_preflight_report(
                manifest,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        self.assertEqual(
            report["cases"][0]["order_core_gap"]["missing_field_counts"],
            {"frequency": 1, "unrecognized_field_omitted": 5},
        )
        self.assertEqual(
            report["summary"]["renal_context_gap_totals"]["missing_field_counts"],
            {"unrecognized_field_omitted": 4, "weight": 1},
        )
        self.assertIn("unrecognized_field_omitted", serialized)
        for forbidden in ("韩吉华", "/Users/ryan", "raw text", "manual-context.json", "case-a.pdf"):
            self.assertNotIn(forbidden, serialized)

    def test_batch_preflight_summarizes_source_availability_without_raw_content(self) -> None:
        def fake_run_pdf_closure(_case_pdf: Path, **_kwargs: object) -> dict:
            return {
                "pilot_gate": {
                    "pilot_ready": False,
                    "order_strict_ready": False,
                    "order_subset_ready": True,
                    "renal_ready": False,
                    "blocking_reasons": ["renal_context_checkpoint_not_ready"],
                    "non_blocking_reasons": ["order_subset_mode:missing_medication_order_core_fields"],
                },
                "real_case_runtime_smoke": {"passed": True},
                "extraction_summary": {"parse_error_count": 0, "parse_warning_count": 0},
                "manual_renal_context": {"manual_weight_provided": False},
                "checkpoint_summary": {
                    ORDER_CP_ID: "ready_for_complete_source_backed_subset_issue_check",
                    RENAL_CP_ID: "insufficient_info_expected",
                },
                "source_availability": {
                    "weight_source_status": "no_explicit_value_detected",
                    "line_count": 9,
                    "counts": {
                        "order_context_lines": 3,
                        "frequency_context_lines": 1,
                        "route_context_lines": 3,
                        "frequency_and_route_context_lines": 0,
                        "order_context_with_frequency_or_route_lines": 1,
                        "weight_context_lines": 2,
                        "explicit_weight_value_context_lines": 0,
                        "unknown_weight_context_lines": 2,
                    },
                    "source_text_omitted": True,
                    "source_values_omitted": True,
                    "source_line_examples_omitted": True,
                },
                "gap_drilldown": {
                    "order_core": {
                        "orders_total": 2,
                        "complete_source_backed_orders": 1,
                        "incomplete_or_unsupported_orders": 1,
                        "missing_field_counts": {"frequency": 1},
                    },
                    "renal_context": {
                        "source_backed_renal_labs": 1,
                        "missing_field_counts": {"weight": 1},
                    },
                },
            }

        manifest = {
            "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
            "cases": [{"case_pdf": "case-a-secret-name.pdf"}],
        }

        with patch("scripts.medication_order_safety_batch_preflight.run_pdf_closure", side_effect=fake_run_pdf_closure):
            report = build_batch_preflight_report(
                manifest,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_batch_preflight_markdown(report)
        self.assertEqual(report["cases"][0]["source_availability"]["weight_source_status"], "no_explicit_value_detected")
        self.assertEqual(
            report["summary"]["source_availability_totals"]["weight_source_status_counts"],
            {"no_explicit_value_detected": 1},
        )
        self.assertEqual(report["summary"]["source_availability_totals"]["counts"]["unknown_weight_context_lines"], 2)
        self.assertIn('Weight source status counts: `{"no_explicit_value_detected": 1}`', markdown)
        for forbidden in ("case-a-secret-name.pdf", "韩吉华", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_acceptance_all_ready_batch_can_enter_pilot_smoke(self) -> None:
        report = build_acceptance_report(_sanitized_batch_preflight_fixture(all_ready=True))

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_acceptance_markdown(report)
        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_acceptance/v1")
        self.assertTrue(report["decision"]["can_enter_pilot_smoke"])
        self.assertEqual(report["decision"]["decision"], "ready_for_pilot_smoke")
        self.assertEqual(report["decision"]["blocking_reasons"], [])
        self.assertTrue(report["sanitization_checks"]["all_required_sentinels_present"])
        self.assertEqual(report["batch_summary"]["manual_context_used_cases"], 1)
        self.assertIn("Can enter pilot smoke: `True`", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_acceptance_blocks_current_renal_gap_batch(self) -> None:
        report = build_acceptance_report(_sanitized_batch_preflight_fixture(all_ready=False))

        blocking_reasons = set(report["decision"]["blocking_reasons"])
        self.assertFalse(report["decision"]["can_enter_pilot_smoke"])
        self.assertEqual(report["decision"]["decision"], "blocked")
        self.assertIn("pilot_ready_not_satisfied_for_all_cases", blocking_reasons)
        self.assertIn("renal_context_blocked_cases_present", blocking_reasons)
        self.assertEqual(report["decision"]["case_blocking_reason_counts"], {"renal_context_checkpoint_not_ready": 1})

    def test_pilot_acceptance_blocks_malformed_or_unsanitized_batch_artifact(self) -> None:
        malformed = build_acceptance_report({})
        unsanitized = build_acceptance_report(_sanitized_batch_preflight_fixture(all_ready=True, missing_sentinel=True))
        inconsistent_source = _sanitized_batch_preflight_fixture(all_ready=False)
        inconsistent_source["summary"]["pilot_ready_cases"] = 2
        inconsistent = build_acceptance_report(inconsistent_source)
        non_mock_source = _sanitized_batch_preflight_fixture(all_ready=True)
        non_mock_source["runtime"]["default_mode"] = "external_llm_allowed"
        non_mock = build_acceptance_report(non_mock_source)

        self.assertFalse(malformed["decision"]["can_enter_pilot_smoke"])
        self.assertIn("unexpected_batch_preflight_schema", malformed["decision"]["blocking_reasons"])
        self.assertIn("batch_artifact_sanitization_sentinels_missing", malformed["decision"]["blocking_reasons"])
        self.assertFalse(unsanitized["decision"]["can_enter_pilot_smoke"])
        self.assertIn("batch_artifact_sanitization_sentinels_missing", unsanitized["decision"]["blocking_reasons"])
        self.assertFalse(inconsistent["decision"]["can_enter_pilot_smoke"])
        self.assertIn("batch_summary_case_rows_mismatch", inconsistent["decision"]["blocking_reasons"])
        self.assertIn("pilot_ready_not_satisfied_for_all_cases", inconsistent["decision"]["blocking_reasons"])
        self.assertFalse(non_mock["decision"]["can_enter_pilot_smoke"])
        self.assertIn("non_mock_runtime_mode", non_mock["decision"]["blocking_reasons"])

    def test_pilot_acceptance_cli_writes_sanitized_blocked_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            input_path = tmp / "脑卒中0447210_韩吉华-batch.json"
            output_prefix = tmp / "acceptance"
            input_path.write_text(
                json.dumps(_sanitized_batch_preflight_fixture(all_ready=False), ensure_ascii=False),
                encoding="utf-8",
            )

            exit_code = pilot_acceptance_main(
                [
                    "--batch-preflight-json",
                    str(input_path),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
        self.assertFalse(report["decision"]["can_enter_pilot_smoke"])
        self.assertIn("Pilot Acceptance", markdown)
        self.assertTrue(report["input"]["batch_preflight_path_omitted"])
        for forbidden in ("韩吉华", "脑卒中0447210", str(input_path), "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_acceptance_omits_unrecognized_case_blocking_reason(self) -> None:
        source = _sanitized_batch_preflight_fixture(all_ready=False)
        source["cases"][0]["blocking_reasons"] = ["secret path /Users/ryan/Downloads/脑卒中0447210_韩吉华.pdf"]

        report = build_acceptance_report(source)
        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))

        self.assertIn(
            "unrecognized_blocking_reason_omitted",
            report["decision"]["case_blocking_reason_counts"],
        )
        self.assertNotIn("韩吉华", serialized)
        self.assertNotIn("/Users/ryan", serialized)

    def test_pilot_outcome_matrix_reports_accepted_subset_without_raw_content(self) -> None:
        report = build_outcome_matrix(_sanitized_batch_preflight_fixture(all_ready=False))

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_outcome_matrix_markdown(report)
        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_outcome_matrix/v1")
        self.assertEqual(report["summary"]["case_count"], 2)
        self.assertEqual(report["summary"]["accepted_for_pilot_smoke_cases"], 1)
        self.assertEqual(report["summary"]["fail_closed_cases"], 1)
        self.assertEqual(
            report["checkpoint_status_counts"][RENAL_CP_ID],
            {"insufficient_info_expected": 1, "ready_for_source_backed_renal_check": 1},
        )
        self.assertFalse(report["cases"][0]["accepted_for_pilot_smoke"])
        self.assertTrue(report["cases"][1]["accepted_for_pilot_smoke"])
        self.assertEqual(
            report["cases"][0]["checkpoint_readiness_kind"][RENAL_CP_ID],
            "fail_closed_insufficient",
        )
        self.assertIn("Accepted for pilot smoke: `1`", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_outcome_matrix_blocks_acceptance_when_sentinels_missing(self) -> None:
        report = build_outcome_matrix(_sanitized_batch_preflight_fixture(all_ready=True, missing_sentinel=True))

        self.assertFalse(report["sanitization_checks"]["all_required_sentinels_present"])
        self.assertEqual(report["summary"]["accepted_for_pilot_smoke_cases"], 0)
        self.assertTrue(all(case["fail_closed"] for case in report["cases"]))

    def test_pilot_outcome_matrix_cli_writes_sanitized_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            input_path = tmp / "脑卒中0447210_韩吉华-batch.json"
            output_prefix = tmp / "outcome"
            input_path.write_text(
                json.dumps(_sanitized_batch_preflight_fixture(all_ready=False), ensure_ascii=False),
                encoding="utf-8",
            )

            exit_code = pilot_outcome_matrix_main(
                [
                    "--batch-preflight-json",
                    str(input_path),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertTrue(report["input"]["batch_preflight_path_omitted"])
            self.assertEqual(report["summary"]["accepted_for_pilot_smoke_cases"], 1)
            for forbidden in ("韩吉华", "脑卒中0447210", str(input_path), "105", "raw text", "\"quote\""):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_operations_pack_reports_candidate_smoke_batch_hold(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=False)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)

        report = build_operations_pack(acceptance, outcome)
        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_operations_pack_markdown(report)

        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_operations_pack/v1")
        self.assertEqual(report["decision"]["decision"], "candidate_smoke_allowed_batch_hold")
        self.assertFalse(report["decision"]["can_promote_batch_to_pilot_smoke"])
        self.assertTrue(report["decision"]["can_run_accepted_candidates"])
        self.assertEqual(report["summary"]["accepted_candidate_cases"], 1)
        self.assertEqual(report["summary"]["fail_closed_cases"], 1)
        self.assertEqual(report["summary"]["order_subset_declared_cases"], 2)
        self.assertEqual(report["case_indexes"]["accepted_for_pilot_smoke"], [2])
        self.assertEqual(report["case_indexes"]["fail_closed_hold"], [1])
        self.assertIn("Run pilot smoke only for accepted case indexes", report["decision"]["next_actions"][0])
        self.assertIn("Decision: `candidate_smoke_allowed_batch_hold`", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_operations_pack_blocks_when_artifacts_are_unsanitized_or_inconsistent(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True, missing_sentinel=True)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        outcome["summary"]["case_count"] = 99

        report = build_operations_pack(acceptance, outcome)

        self.assertEqual(report["decision"]["decision"], "artifact_blocked")
        self.assertFalse(report["decision"]["can_run_accepted_candidates"])
        self.assertFalse(report["sanitization_checks"]["all_required_sentinels_present"])
        self.assertFalse(report["artifact_integrity_checks"]["case_count_matches"])
        self.assertIn("Regenerate sanitized acceptance", report["decision"]["next_actions"][0])

    def test_pilot_operations_pack_cli_writes_sanitized_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            acceptance_path = tmp / "脑卒中0447210_韩吉华-acceptance.json"
            outcome_path = tmp / "脑卒中0447210_韩吉华-outcome.json"
            output_prefix = tmp / "operations"
            batch = _sanitized_batch_preflight_fixture(all_ready=False)
            acceptance_path.write_text(
                json.dumps(build_acceptance_report(batch), ensure_ascii=False),
                encoding="utf-8",
            )
            outcome_path.write_text(
                json.dumps(build_outcome_matrix(batch), ensure_ascii=False),
                encoding="utf-8",
            )

            exit_code = pilot_operations_pack_main(
                [
                    "--pilot-acceptance-json",
                    str(acceptance_path),
                    "--pilot-outcome-matrix-json",
                    str(outcome_path),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertTrue(report["input"]["acceptance_path_omitted"])
            self.assertTrue(report["input"]["outcome_matrix_path_omitted"])
            self.assertEqual(report["summary"]["accepted_candidate_cases"], 1)
            for forbidden in (
                "韩吉华",
                "脑卒中0447210",
                str(acceptance_path),
                str(outcome_path),
                "105",
                "raw text",
                "\"quote\"",
            ):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_candidate_smoke_runs_only_accepted_indexes(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=False)
        operations = build_operations_pack(build_acceptance_report(batch), build_outcome_matrix(batch))
        manifest = _candidate_manifest_fixture(
            "/tmp/脑卒中0447210_韩吉华-case-1.pdf",
            "/tmp/脑卒中0447210_韩吉华-case-2.pdf",
        )

        with patch(
            "scripts.medication_order_safety_pilot_candidate_smoke.run_pdf_closure",
            return_value=_fake_candidate_closure_report(),
        ) as mocked:
            report = build_candidate_smoke_report(
                manifest,
                operations,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_candidate_smoke_markdown(report)
        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_candidate_smoke/v1")
        self.assertEqual(report["decision"]["decision"], "candidate_smoke_passed")
        self.assertTrue(report["decision"]["all_selected_candidates_passed"])
        self.assertEqual(report["summary"]["selected_candidate_cases"], 1)
        self.assertEqual(report["summary"]["skipped_cases"], 1)
        self.assertEqual(report["case_indexes"]["selected_for_candidate_smoke"], [2])
        self.assertEqual(report["case_indexes"]["skipped_not_accepted"], [1])
        self.assertEqual(report["cases"][0]["skipped_reason"], "not_in_accepted_candidate_indexes")
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(mocked.call_args.kwargs["upload_filename"], "medication-order-safety-candidate-smoke-case-2.pdf")
        self.assertIn("Decision: `candidate_smoke_passed`", markdown)
        for forbidden in ("韩吉华", "脑卒中0447210", "/tmp", "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_candidate_smoke_blocks_when_operations_pack_is_not_candidate_runnable(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True, missing_sentinel=True)
        operations = build_operations_pack(build_acceptance_report(batch), build_outcome_matrix(batch))
        manifest = _candidate_manifest_fixture("/tmp/case-1.pdf", "/tmp/case-2.pdf")

        with patch("scripts.medication_order_safety_pilot_candidate_smoke.run_pdf_closure") as mocked:
            report = build_candidate_smoke_report(
                manifest,
                operations,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
            )

        self.assertEqual(report["decision"]["decision"], "blocked_by_operations_pack")
        self.assertFalse(report["decision"]["all_selected_candidates_passed"])
        self.assertEqual(report["decision"]["blocking_reasons"], ["operations_pack_not_candidate_runnable"])
        self.assertEqual(report["summary"]["selected_candidate_cases"], 0)
        self.assertEqual(report["summary"]["skipped_cases"], 2)
        mocked.assert_not_called()

    def test_pilot_candidate_smoke_cli_writes_sanitized_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifest_path = tmp / "脑卒中0447210_韩吉华-manifest.json"
            operations_path = tmp / "脑卒中0447210_韩吉华-operations.json"
            manual_context_path = tmp / "manual-context.json"
            output_prefix = tmp / "candidate-smoke"
            manual_context_path.write_text(json.dumps({"manual_weight_kg": 68}), encoding="utf-8")
            manifest_path.write_text(
                json.dumps(
                    _candidate_manifest_fixture(
                        "脑卒中0447210_韩吉华-case-1.pdf",
                        "脑卒中0447210_韩吉华-case-2.pdf",
                        "manual-context.json",
                    ),
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            batch = _sanitized_batch_preflight_fixture(all_ready=False)
            operations_path.write_text(
                json.dumps(build_operations_pack(build_acceptance_report(batch), build_outcome_matrix(batch)), ensure_ascii=False),
                encoding="utf-8",
            )

            with patch(
                "scripts.medication_order_safety_pilot_candidate_smoke.run_pdf_closure",
                return_value=_fake_candidate_closure_report(),
            ), patch("scripts.medication_order_safety_pilot_candidate_smoke.datetime") as clock:
                # The privacy sentinel "68" must not match random timestamp microseconds.
                clock.now.return_value = datetime(2026, 5, 22, tzinfo=timezone.utc)
                exit_code = pilot_candidate_smoke_main(
                    [
                        "--manifest",
                        str(manifest_path),
                        "--pilot-operations-pack-json",
                        str(operations_path),
                        "--output-prefix",
                        str(output_prefix),
                    ]
                )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")
            self.assertTrue(report["input"]["manifest_path_omitted"])
            self.assertTrue(report["input"]["operations_pack_path_omitted"])
            self.assertEqual(report["summary"]["candidate_smoke_passed_cases"], 1)
            self.assertEqual(report["summary"]["manual_context_declared_cases"], 1)
            self.assertEqual(report["summary"]["manual_context_ignored_cases"], 0)
            for forbidden in (
                "韩吉华",
                "脑卒中0447210",
                str(manifest_path),
                str(operations_path),
                "manual-context.json",
                "68",
                "raw text",
                "\"quote\"",
            ):
                self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
                self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_artifact_guard_reports_hits_without_leaking_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            artifact_path = tmp / "脑卒中0447210_韩吉华-artifact.json"
            artifact_path.write_text(
                '{"privacy_note":"sanitized","bad":"secret path /Users/ryan/Downloads raw text 105"}',
                encoding="utf-8",
            )

            report = build_artifact_guard_report([artifact_path])
            markdown = render_pilot_artifact_guard_markdown(report)

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_artifact_guard/v1")
        self.assertFalse(report["decision"]["passed"])
        self.assertIn("forbidden_content_hits_present", report["decision"]["blocking_reasons"])
        self.assertIn("raw_content_markers_present", report["decision"]["blocking_reasons"])
        self.assertEqual(report["summary"]["artifact_count"], 1)
        self.assertGreater(report["summary"]["forbidden_content_hits"], 0)
        self.assertGreater(report["summary"]["raw_marker_hits"], 0)
        for forbidden in ("韩吉华", "脑卒中0447210", str(artifact_path), "/Users/ryan", "105", "raw text"):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_artifact_guard_cli_writes_sanitized_pass_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            artifact_path = tmp / "脑卒中0447210_韩吉华-clean.json"
            output_prefix = tmp / "guard"
            artifact_path.write_text('{"privacy_note":"sanitized","status":"ok"}', encoding="utf-8")

            exit_code = pilot_artifact_guard_main([str(artifact_path), "--output-prefix", str(output_prefix)])

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")

        self.assertTrue(report["decision"]["passed"])
        self.assertTrue(report["input"]["artifact_paths_omitted"])
        for forbidden in ("韩吉华", "脑卒中0447210", str(artifact_path), "raw text", "\"quote\""):
            self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_candidate_smoke_source_backed_only_ignores_manual_context_sidecar(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        operations = build_operations_pack(build_acceptance_report(batch), build_outcome_matrix(batch))
        manifest = _candidate_manifest_fixture(
            "/tmp/case-1.pdf",
            "/tmp/case-2.pdf",
            "/tmp/does-not-exist-manual-context.json",
        )

        def fake_run_pdf_closure(_case_pdf: Path, **kwargs: object) -> dict:
            self.assertIsNone(kwargs.get("manual_weight_kg"))
            report = _fake_candidate_closure_report()
            report["manual_renal_context"] = {"manual_weight_provided": False}
            return report

        with patch(
            "scripts.medication_order_safety_pilot_candidate_smoke.run_pdf_closure",
            side_effect=fake_run_pdf_closure,
        ):
            report = build_candidate_smoke_report(
                manifest,
                operations,
                manifest_base_dir=Path("/tmp"),
                parse_strategy="fast",
                allow_external_llm=False,
                manual_context_mode="source_backed_only",
            )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_candidate_smoke_markdown(report)
        self.assertEqual(report["runtime"]["manual_context_mode"], "source_backed_only")
        self.assertEqual(report["summary"]["manual_context_declared_cases"], 1)
        self.assertEqual(report["summary"]["manual_context_ignored_cases"], 1)
        self.assertEqual(report["summary"]["manual_context_used_cases"], 0)
        self.assertTrue(report["cases"][1]["manual_context_ignored"])
        for forbidden in ("does-not-exist-manual-context.json", "/tmp", "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_current_status_indexes_canonical_ready_snapshot(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        self.assertIn("manual-context dependency", " ".join(operations["decision"]["next_actions"]))
        candidate_smoke = _candidate_smoke_fixture(passed=True)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }

        report = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            artifact_guard=guard,
        )
        markdown = render_pilot_current_status_markdown(report)
        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))

        self.assertEqual(report["schema_version"], "medication_order_safety_pilot_current_status/v1")
        self.assertEqual(report["decision"]["decision"], "current_pilot_closeout_ready")
        self.assertTrue(report["decision"]["ready_for_pilot_smoke"])
        self.assertEqual(report["decision"]["readiness_tier"], "pilot_smoke_ready_with_manual_context")
        self.assertTrue(report["checkpoint_closeout"][ORDER_CP_ID]["closed_for_all_cases"])
        self.assertTrue(report["checkpoint_closeout"][RENAL_CP_ID]["closed_for_all_cases"])
        self.assertTrue(report["checkpoint_closeout"][RENAL_CP_ID]["manual_context_dependency_declared"])
        self.assertTrue(report["readiness_dependency"]["manual_context_dependency_declared"])
        self.assertEqual(report["readiness_dependency"]["manual_context_mode"], "allow_manual_context")
        self.assertEqual(report["readiness_dependency"]["manual_context_declared_cases"], 1)
        self.assertEqual(report["readiness_dependency"]["manual_context_ignored_cases"], 0)
        self.assertEqual(report["readiness_dependency"]["manual_context_used_cases"], 1)
        self.assertTrue(report["readiness_dependency"]["order_core_gap_totals"]["available"])
        self.assertEqual(report["readiness_dependency"]["order_core_gap_totals"]["complete_source_backed_orders"], 2)
        self.assertEqual(
            report["readiness_dependency"]["source_availability_totals"]["weight_source_status_counts"],
            {"explicit_value_present": 2},
        )
        self.assertEqual(report["current_snapshot"]["canonical_artifact_set"], "medication-order-safety-order-core")
        self.assertEqual(report["current_snapshot"]["historical_artifact_set_retained"], "medication-order-safety-full-batch")
        self.assertIn("Readiness tier: `pilot_smoke_ready_with_manual_context`", markdown)
        self.assertIn("Readiness Dependency", markdown)
        self.assertIn('Weight source status counts: `{"explicit_value_present": 2}`', markdown)
        self.assertIn("Canonical artifact set", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_current_status_marks_ready_without_manual_context_tier(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        batch["summary"]["manual_context_used_cases"] = 0
        for case in batch["cases"]:
            case["manual_context_used"] = False
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        candidate_smoke = _candidate_smoke_fixture(passed=True)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }

        report = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            artifact_guard=guard,
        )

        self.assertEqual(report["decision"]["readiness_tier"], "pilot_smoke_ready_without_manual_context")
        self.assertFalse(report["readiness_dependency"]["manual_context_dependency_declared"])
        self.assertEqual(report["summary"]["source_backed_without_manual_context_cases"], 2)

    def test_pilot_current_status_marks_source_backed_only_tier(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        batch["runtime"]["manual_context_mode"] = "source_backed_only"
        batch["summary"]["manual_context_declared_cases"] = 1
        batch["summary"]["manual_context_ignored_cases"] = 1
        batch["summary"]["manual_context_used_cases"] = 0
        for case in batch["cases"]:
            case["manual_context_used"] = False
        batch["cases"][1]["manual_context_ignored"] = True
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }

        report = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=_candidate_smoke_fixture(passed=True),
            pilot_smoke=_pilot_smoke_fixture(passed=True),
            artifact_guard=guard,
        )

        self.assertEqual(report["decision"]["readiness_tier"], "pilot_smoke_ready_source_backed_only")
        self.assertEqual(report["readiness_dependency"]["manual_context_mode"], "source_backed_only")
        self.assertEqual(report["summary"]["manual_context_declared_cases"], 1)
        self.assertEqual(report["summary"]["manual_context_ignored_cases"], 1)
        self.assertFalse(report["readiness_dependency"]["manual_context_dependency_declared"])

    def test_pilot_current_status_omits_unrecognized_gap_count_keys(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        batch["summary"]["order_core_gap_totals"]["missing_field_counts"] = {
            "frequency": 1,
            "raw text /Users/ryan/x.pdf": 3,
        }
        batch["summary"]["renal_context_gap_totals"]["missing_field_counts"] = {
            "weight": 1,
            "韩吉华_secret_key": 2,
        }
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }

        report = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=_candidate_smoke_fixture(passed=True),
            pilot_smoke=_pilot_smoke_fixture(passed=True),
            artifact_guard=guard,
        )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        self.assertEqual(
            report["readiness_dependency"]["order_core_gap_totals"]["missing_field_counts"],
            {"frequency": 1, "unrecognized_field_omitted": 3},
        )
        self.assertEqual(
            report["readiness_dependency"]["renal_context_gap_totals"]["missing_field_counts"],
            {"unrecognized_field_omitted": 2, "weight": 1},
        )
        for forbidden in ("韩吉华", "/Users/ryan", "raw text"):
            self.assertNotIn(forbidden, serialized)

    def test_pilot_current_status_cli_writes_sanitized_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            batch = _sanitized_batch_preflight_fixture(all_ready=True)
            acceptance = build_acceptance_report(batch)
            outcome = build_outcome_matrix(batch)
            operations = build_operations_pack(acceptance, outcome)
            candidate_smoke = _candidate_smoke_fixture(passed=True)
            pilot_smoke = _pilot_smoke_fixture(passed=True)
            guard = build_artifact_guard_report([])
            guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
            paths = {
                "batch": tmp / "脑卒中0447210_韩吉华-batch.json",
                "acceptance": tmp / "脑卒中0447210_韩吉华-acceptance.json",
                "outcome": tmp / "脑卒中0447210_韩吉华-outcome.json",
                "operations": tmp / "脑卒中0447210_韩吉华-operations.json",
                "candidate": tmp / "脑卒中0447210_韩吉华-candidate.json",
                "pilot": tmp / "脑卒中0447210_韩吉华-pilot.json",
                "guard": tmp / "脑卒中0447210_韩吉华-guard.json",
            }
            payloads = {
                "batch": batch,
                "acceptance": acceptance,
                "outcome": outcome,
                "operations": operations,
                "candidate": candidate_smoke,
                "pilot": pilot_smoke,
                "guard": guard,
            }
            for key, path in paths.items():
                path.write_text(json.dumps(payloads[key], ensure_ascii=False), encoding="utf-8")
            output_prefix = tmp / "current-status"

            exit_code = pilot_current_status_main(
                [
                    "--batch-preflight-json",
                    str(paths["batch"]),
                    "--pilot-acceptance-json",
                    str(paths["acceptance"]),
                    "--pilot-outcome-matrix-json",
                    str(paths["outcome"]),
                    "--pilot-operations-pack-json",
                    str(paths["operations"]),
                    "--pilot-candidate-smoke-json",
                    str(paths["candidate"]),
                    "--pilot-smoke-json",
                    str(paths["pilot"]),
                    "--artifact-guard-json",
                    str(paths["guard"]),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )

            self.assertEqual(exit_code, 0)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")

        self.assertTrue(report["input"]["artifact_paths_omitted"])
        self.assertEqual(report["decision"]["decision"], "current_pilot_closeout_ready")
        for forbidden in ("韩吉华", "脑卒中0447210", str(paths["batch"]), "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_source_backed_closeout_discloses_manual_context_and_subset_dependencies(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        candidate_smoke = _candidate_smoke_fixture(passed=True)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }
        current_status = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            artifact_guard=guard,
        )

        report = build_source_backed_closeout_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            current_status=current_status,
            artifact_guard=guard,
        )
        markdown = render_pilot_source_backed_closeout_markdown(report)
        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))

        self.assertEqual(report["schema_version"], "medication_order_safety_source_backed_closeout/v1")
        self.assertEqual(report["decision"]["decision"], "pilot_smoke_ready_with_disclosed_dependencies")
        self.assertTrue(report["decision"]["can_run_pilot_smoke"])
        self.assertFalse(report["decision"]["source_backed_closeout_ready"])
        self.assertEqual(report["decision"]["blocking_reasons"], [])
        self.assertIn("manual_context_dependency_present", report["decision"]["dependency_reasons"])
        self.assertIn("source_backed_only_runtime_not_declared", report["decision"]["dependency_reasons"])
        self.assertIn("strict_all_order_readiness_not_claimed", report["decision"]["dependency_reasons"])
        self.assertIn("order_subset_policy_still_declared", report["decision"]["dependency_reasons"])
        self.assertTrue(report["requirements"]["pilot_smoke_chain_ready"])
        self.assertFalse(report["requirements"]["source_backed_closeout_ready"])
        self.assertIn("Source-backed closeout ready: `False`", markdown)
        for forbidden in ("105", "奥美拉唑", "阿司匹林", "肌酐", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_source_backed_closeout_blocks_bad_pilot_smoke_schema_and_current_summary_drift(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        candidate_smoke = _candidate_smoke_fixture(passed=True)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        pilot_smoke["schema_version"] = "unexpected"
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }
        current_status = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=_pilot_smoke_fixture(passed=True),
            artifact_guard=guard,
        )
        current_status["summary"]["pilot_ready_cases"] = 1

        report = build_source_backed_closeout_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            current_status=current_status,
            artifact_guard=guard,
        )

        self.assertFalse(report["schema_checks"]["pilot_smoke_schema_ok"])
        self.assertFalse(report["artifact_integrity_checks"]["pilot_ready_cases_match"])
        self.assertFalse(report["decision"]["can_run_pilot_smoke"])
        self.assertIn("artifact_schema_checks_failed", report["decision"]["blocking_reasons"])
        self.assertIn("artifact_integrity_checks_failed", report["decision"]["blocking_reasons"])

    def test_source_backed_closeout_classifies_source_gap_blockers(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=False)
        batch["runtime"]["manual_context_mode"] = "source_backed_only"
        batch["summary"]["manual_context_declared_cases"] = 0
        batch["summary"]["manual_context_ignored_cases"] = 0
        batch["summary"]["manual_context_used_cases"] = 0
        batch["summary"]["source_availability_totals"]["weight_source_status_counts"] = {
            "no_explicit_value_detected": 2
        }
        batch["summary"]["source_availability_totals"]["counts"]["unknown_weight_context_lines"] = 2
        for case in batch["cases"]:
            case["manual_context_declared"] = False
            case["manual_context_ignored"] = False
            case["manual_context_used"] = False
            case["source_availability"]["weight_source_status"] = "no_explicit_value_detected"
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        candidate_smoke = _candidate_smoke_fixture(passed=False)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }
        current_status = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            artifact_guard=guard,
        )

        report = build_source_backed_closeout_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            current_status=current_status,
            artifact_guard=guard,
        )

        serialized = _scrub_timestamps(json.dumps(report, ensure_ascii=False))
        markdown = render_pilot_source_backed_closeout_markdown(report)
        self.assertEqual(report["summary"]["manual_context_mode"], "source_backed_only")
        self.assertIn("renal_checkpoint_not_closed_for_all_cases", report["decision"]["blocking_reasons"])
        self.assertEqual(
            report["decision"]["source_blocker_reasons"],
            [
                "order_frequency_missing_for_strict_all_order_readiness",
                "source_weight_value_not_detected",
            ],
        )
        self.assertEqual(
            report["readiness_dependency"]["source_availability_totals"]["weight_source_status_counts"],
            {"no_explicit_value_detected": 2},
        )
        self.assertIn("Source blocker reasons", markdown)
        for forbidden in ("105", "韩吉华", "脑卒中0447210", "/Users/ryan", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, serialized)
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_source_backed_closeout_classifies_weight_source_gap_branches(self) -> None:
        requirements = {
            "renal_checkpoint_closed_for_all_cases": False,
            "strict_all_order_readiness_claimed": True,
        }
        cases = [
            ({"explicit_value_present": 2}, "source_weight_extraction_gap_possible"),
            ({}, "source_weight_unavailable_or_unverified"),
        ]
        for weight_counts, expected_reason in cases:
            with self.subTest(expected_reason=expected_reason):
                current_status = {
                    "readiness_dependency": {
                        "order_core_gap_totals": {"missing_field_counts": {}},
                        "renal_context_gap_totals": {"missing_field_counts": {"weight": 1}},
                        "source_availability_totals": {"weight_source_status_counts": weight_counts},
                    }
                }
                self.assertEqual(
                    _source_blocker_reasons(current_status, requirements),
                    [expected_reason],
                )

    def test_source_backed_closeout_can_pass_when_dependencies_are_absent(self) -> None:
        batch = _sanitized_batch_preflight_fixture(all_ready=True)
        batch["runtime"]["manual_context_mode"] = "source_backed_only"
        batch["summary"]["manual_context_declared_cases"] = 0
        batch["summary"]["manual_context_ignored_cases"] = 0
        batch["summary"]["manual_context_used_cases"] = 0
        batch["summary"]["order_strict_ready_cases"] = 2
        for case in batch["cases"]:
            case["manual_context_declared"] = False
            case["manual_context_ignored"] = False
            case["manual_context_used"] = False
            case["order_strict_ready"] = True
            case["non_blocking_reasons"] = []
        acceptance = build_acceptance_report(batch)
        outcome = build_outcome_matrix(batch)
        operations = build_operations_pack(acceptance, outcome)
        candidate_smoke = _candidate_smoke_fixture(passed=True)
        pilot_smoke = _pilot_smoke_fixture(passed=True)
        guard = build_artifact_guard_report([])
        guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
        guard["summary"] = {
            "artifact_count": 1,
            "checked_artifacts": 1,
            "failed_artifacts": 0,
            "forbidden_content_hits": 0,
            "raw_marker_hits": 0,
            "read_error_count": 0,
        }
        current_status = build_current_status_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            artifact_guard=guard,
        )

        report = build_source_backed_closeout_report(
            batch=batch,
            acceptance=acceptance,
            outcome=outcome,
            operations=operations,
            candidate_smoke=candidate_smoke,
            pilot_smoke=pilot_smoke,
            current_status=current_status,
            artifact_guard=guard,
        )

        self.assertEqual(report["decision"]["decision"], "source_backed_closeout_ready")
        self.assertTrue(report["decision"]["can_run_pilot_smoke"])
        self.assertTrue(report["decision"]["source_backed_closeout_ready"])
        self.assertEqual(report["decision"]["dependency_reasons"], [])
        self.assertTrue(report["requirements"]["manual_context_dependency_absent"])
        self.assertTrue(report["requirements"]["source_backed_only_runtime_declared"])
        self.assertTrue(report["requirements"]["strict_all_order_readiness_claimed"])
        self.assertTrue(report["requirements"]["order_core_gap_totals_available"])
        self.assertEqual(report["summary"]["manual_context_mode"], "source_backed_only")
        self.assertEqual(report["summary"]["manual_context_declared_cases"], 0)
        self.assertEqual(report["summary"]["manual_context_ignored_cases"], 0)
        self.assertEqual(report["summary"]["manual_context_used_cases"], 0)
        self.assertEqual(report["decision"]["source_blocker_reasons"], [])

    def test_source_backed_closeout_cli_writes_sanitized_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            batch = _sanitized_batch_preflight_fixture(all_ready=True)
            acceptance = build_acceptance_report(batch)
            outcome = build_outcome_matrix(batch)
            operations = build_operations_pack(acceptance, outcome)
            candidate_smoke = _candidate_smoke_fixture(passed=True)
            pilot_smoke = _pilot_smoke_fixture(passed=True)
            guard = build_artifact_guard_report([])
            guard["decision"] = {"decision": "passed", "passed": True, "blocking_reasons": []}
            guard["summary"] = {
                "artifact_count": 1,
                "checked_artifacts": 1,
                "failed_artifacts": 0,
                "forbidden_content_hits": 0,
                "raw_marker_hits": 0,
                "read_error_count": 0,
            }
            current_status = build_current_status_report(
                batch=batch,
                acceptance=acceptance,
                outcome=outcome,
                operations=operations,
                candidate_smoke=candidate_smoke,
                pilot_smoke=pilot_smoke,
                artifact_guard=guard,
            )
            paths = {
                "batch": tmp / "脑卒中0447210_韩吉华-batch.json",
                "acceptance": tmp / "脑卒中0447210_韩吉华-acceptance.json",
                "outcome": tmp / "脑卒中0447210_韩吉华-outcome.json",
                "operations": tmp / "脑卒中0447210_韩吉华-operations.json",
                "candidate": tmp / "脑卒中0447210_韩吉华-candidate.json",
                "pilot": tmp / "脑卒中0447210_韩吉华-pilot.json",
                "current": tmp / "脑卒中0447210_韩吉华-current.json",
                "guard": tmp / "脑卒中0447210_韩吉华-guard.json",
            }
            payloads = {
                "batch": batch,
                "acceptance": acceptance,
                "outcome": outcome,
                "operations": operations,
                "candidate": candidate_smoke,
                "pilot": pilot_smoke,
                "current": current_status,
                "guard": guard,
            }
            for key, payload in payloads.items():
                paths[key].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            output_prefix = tmp / "source-backed-closeout"

            exit_code = pilot_source_backed_closeout_main(
                [
                    "--batch-preflight-json",
                    str(paths["batch"]),
                    "--pilot-acceptance-json",
                    str(paths["acceptance"]),
                    "--pilot-outcome-matrix-json",
                    str(paths["outcome"]),
                    "--pilot-operations-pack-json",
                    str(paths["operations"]),
                    "--pilot-candidate-smoke-json",
                    str(paths["candidate"]),
                    "--pilot-smoke-json",
                    str(paths["pilot"]),
                    "--pilot-current-status-json",
                    str(paths["current"]),
                    "--artifact-guard-json",
                    str(paths["guard"]),
                    "--output-prefix",
                    str(output_prefix),
                ]
            )
            strict_exit_code = pilot_source_backed_closeout_main(
                [
                    "--batch-preflight-json",
                    str(paths["batch"]),
                    "--pilot-acceptance-json",
                    str(paths["acceptance"]),
                    "--pilot-outcome-matrix-json",
                    str(paths["outcome"]),
                    "--pilot-operations-pack-json",
                    str(paths["operations"]),
                    "--pilot-candidate-smoke-json",
                    str(paths["candidate"]),
                    "--pilot-smoke-json",
                    str(paths["pilot"]),
                    "--pilot-current-status-json",
                    str(paths["current"]),
                    "--artifact-guard-json",
                    str(paths["guard"]),
                    "--output-prefix",
                    str(tmp / "source-backed-closeout-strict"),
                    "--require-source-backed-closeout",
                ]
            )

            self.assertEqual(exit_code, 0)
            self.assertEqual(strict_exit_code, 1)
            report = json.loads(output_prefix.with_suffix(".json").read_text(encoding="utf-8"))
            markdown = output_prefix.with_suffix(".md").read_text(encoding="utf-8")

        self.assertTrue(report["decision"]["can_run_pilot_smoke"])
        self.assertTrue(report["input"]["artifact_paths_omitted"])
        for forbidden in ("韩吉华", "脑卒中0447210", str(paths["batch"]), "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
            self.assertNotIn(forbidden, _scrub_timestamps(markdown))

    def test_pilot_closeout_cli_runs_sanitized_chain_with_mocked_pdf_steps(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifest_path = tmp / "脑卒中0447210_韩吉华-manifest.json"
            manifest_path.write_text(
                json.dumps(_candidate_manifest_fixture("case-1.pdf", "case-2.pdf"), ensure_ascii=False),
                encoding="utf-8",
            )
            output_prefix_base = str(tmp / "closeout")
            batch = _sanitized_batch_preflight_fixture(all_ready=True)

            with (
                patch(
                    "scripts.medication_order_safety_pilot_closeout.build_batch_preflight_report",
                    return_value=batch,
                ),
                patch(
                    "scripts.medication_order_safety_pilot_closeout.build_candidate_smoke_report",
                    return_value=_candidate_smoke_fixture(passed=True),
                ),
                patch(
                    "scripts.medication_order_safety_pilot_closeout.run_scenarios",
                    return_value=_pilot_smoke_fixture(passed=True),
                ),
            ):
                exit_code = pilot_closeout_main(
                    [
                        "--manifest",
                        str(manifest_path),
                        "--output-prefix-base",
                        output_prefix_base,
                    ]
                )

            self.assertEqual(exit_code, 0)
            current_status_path = tmp / "closeout-current-status.json"
            guard_path = tmp / "closeout-artifact-guard.json"
            report = json.loads(current_status_path.read_text(encoding="utf-8"))
            guard = json.loads(guard_path.read_text(encoding="utf-8"))

        self.assertEqual(report["decision"]["decision"], "current_pilot_closeout_ready")
        self.assertTrue(guard["decision"]["passed"])
        for forbidden in ("韩吉华", "脑卒中0447210", str(manifest_path), "105", "raw text", "\"quote\""):
            self.assertNotIn(forbidden, _scrub_timestamps(json.dumps(report, ensure_ascii=False)))
            self.assertNotIn(forbidden, json.dumps(guard, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
