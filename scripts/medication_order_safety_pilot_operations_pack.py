#!/usr/bin/env python3
"""Build a sanitized pilot operations pack from acceptance and outcome artifacts.

This script reads only sanitized downstream artifacts. It does not read PDFs,
patient facts, DB rows, LLM outputs, runtime findings, or raw clinical content.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


ACCEPTANCE_SCHEMA_VERSION = "medication_order_safety_pilot_acceptance/v1"
OUTCOME_SCHEMA_VERSION = "medication_order_safety_pilot_outcome_matrix/v1"
OPERATIONS_SCHEMA_VERSION = "medication_order_safety_pilot_operations_pack/v1"
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"
ALLOWED_BLOCKING_REASONS = {
    "case_preflight_failed",
    "no_patient_facts_extracted",
    "order_core_checkpoint_not_ready",
    "pilot_ready_not_satisfied_for_all_cases",
    "renal_context_blocked_cases_present",
    "renal_context_checkpoint_not_ready",
}
ALLOWED_NON_BLOCKING_REASONS = {
    "order_subset_mode:missing_medication_order_core_fields",
}
UNKNOWN_REASON = "unrecognized_reason_omitted"


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _safe_reasons(value: Any, allowed: set[str]) -> list[str]:
    reasons: set[str] = set()
    for item in _as_list(value):
        reason = str(item or "").strip()
        if not reason:
            continue
        reasons.add(reason if reason in allowed else UNKNOWN_REASON)
    return sorted(reasons)


def _load_json_object(path: Path, *, arg_name: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{arg_name} must contain a JSON object")
    return value


def load_acceptance(path: Path) -> dict[str, Any]:
    return _load_json_object(path, arg_name="--pilot-acceptance-json")


def load_outcome_matrix(path: Path) -> dict[str, Any]:
    return _load_json_object(path, arg_name="--pilot-outcome-matrix-json")


def _input_sentinels(acceptance: dict[str, Any], outcome: dict[str, Any]) -> dict[str, bool]:
    acceptance_input = _as_dict(acceptance.get("input"))
    outcome_input = _as_dict(outcome.get("input"))
    return {
        "acceptance_path_omitted": True,
        "outcome_matrix_path_omitted": True,
        "raw_pdfs_not_read": bool(acceptance_input.get("raw_pdfs_not_read"))
        and bool(outcome_input.get("raw_pdfs_not_read")),
        "raw_patient_facts_not_read": bool(acceptance_input.get("raw_patient_facts_not_read"))
        and bool(outcome_input.get("raw_patient_facts_not_read")),
        "db_not_used": bool(acceptance_input.get("db_not_used")) and bool(outcome_input.get("db_not_used")),
        "llm_not_called": bool(acceptance_input.get("llm_not_called")) and bool(outcome_input.get("llm_not_called")),
    }


def _sanitization_checks(acceptance: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    acceptance_checks = _as_dict(acceptance.get("sanitization_checks"))
    outcome_checks = _as_dict(outcome.get("sanitization_checks"))
    checks = {
        "acceptance_schema_ok": acceptance.get("schema_version") == ACCEPTANCE_SCHEMA_VERSION,
        "outcome_schema_ok": outcome.get("schema_version") == OUTCOME_SCHEMA_VERSION,
        "acceptance_sentinels_present": bool(acceptance_checks.get("all_required_sentinels_present")),
        "outcome_sentinels_present": bool(outcome_checks.get("all_required_sentinels_present")),
        "acceptance_privacy_note_present": bool(str(acceptance.get("privacy_note") or "").strip()),
        "outcome_privacy_note_present": bool(str(outcome.get("privacy_note") or "").strip()),
    }
    checks["all_required_sentinels_present"] = all(checks.values())
    return checks


def _summary_consistency(acceptance: dict[str, Any], outcome: dict[str, Any]) -> dict[str, bool]:
    acceptance_summary = _as_dict(acceptance.get("batch_summary"))
    outcome_summary = _as_dict(outcome.get("summary"))
    comparisons = {
        "case_count_matches": _int(acceptance_summary.get("case_count")) == _int(outcome_summary.get("case_count")),
        "pilot_ready_cases_match": _int(acceptance_summary.get("pilot_ready_cases"))
        == _int(outcome_summary.get("pilot_ready_cases")),
        "runtime_smoke_passed_cases_match": _int(acceptance_summary.get("runtime_smoke_passed_cases"))
        == _int(outcome_summary.get("runtime_smoke_passed_cases")),
        "manual_context_used_cases_match": _int(acceptance_summary.get("manual_context_used_cases"))
        == _int(outcome_summary.get("manual_context_used_cases")),
        "preflight_error_cases_match": _int(acceptance_summary.get("preflight_error_cases"))
        == _int(outcome_summary.get("preflight_error_cases")),
        "parse_failed_cases_match": _int(acceptance_summary.get("parse_failed_cases"))
        == _int(outcome_summary.get("parse_failed_cases")),
    }
    comparisons["acceptance_source_summary_matches_rows"] = bool(
        _as_dict(acceptance.get("artifact_integrity_checks")).get("source_summary_matches_case_rows")
    )
    comparisons["accepted_plus_fail_closed_matches_case_count"] = (
        _int(outcome_summary.get("accepted_for_pilot_smoke_cases"))
        + _int(outcome_summary.get("fail_closed_cases"))
        == _int(outcome_summary.get("case_count"))
    )
    comparisons["all_integrity_checks_passed"] = all(comparisons.values())
    return comparisons


def _operation_case_rows(outcome: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _as_list(outcome.get("cases")):
        case = _as_dict(item)
        accepted = bool(case.get("accepted_for_pilot_smoke"))
        checkpoint_status = _as_dict(case.get("checkpoint_status"))
        checkpoint_readiness_kind = _as_dict(case.get("checkpoint_readiness_kind"))
        rows.append(
            {
                "case_index": _int(case.get("case_index")),
                "operations_bucket": "accepted_candidate" if accepted else "fail_closed_hold",
                "accepted_for_pilot_smoke": accepted,
                "pilot_ready": bool(case.get("pilot_ready")),
                "runtime_smoke_passed": bool(case.get("runtime_smoke_passed")),
                "manual_context_used": bool(case.get("manual_context_used")),
                "preflight_error_count": _int(case.get("preflight_error_count")),
                "parse_error_count": _int(case.get("parse_error_count")),
                "checkpoint_status": {
                    ORDER_CP_ID: str(checkpoint_status.get(ORDER_CP_ID) or ""),
                    RENAL_CP_ID: str(checkpoint_status.get(RENAL_CP_ID) or ""),
                },
                "checkpoint_readiness_kind": {
                    ORDER_CP_ID: str(checkpoint_readiness_kind.get(ORDER_CP_ID) or ""),
                    RENAL_CP_ID: str(checkpoint_readiness_kind.get(RENAL_CP_ID) or ""),
                },
                "blocking_reasons": _safe_reasons(case.get("blocking_reasons"), ALLOWED_BLOCKING_REASONS),
                "non_blocking_reasons": _safe_reasons(case.get("non_blocking_reasons"), ALLOWED_NON_BLOCKING_REASONS),
                "raw_report_omitted": True,
            }
        )
    return rows


def _case_index_list(cases: list[dict[str, Any]], predicate_key: str) -> list[int]:
    return [_int(case.get("case_index")) for case in cases if bool(case.get(predicate_key))]


def _fail_closed_case_indexes(cases: list[dict[str, Any]]) -> list[int]:
    return [_int(case.get("case_index")) for case in cases if not bool(case.get("accepted_for_pilot_smoke"))]


def _reason_counts(cases: list[dict[str, Any]], key: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for case in cases:
        for reason in case.get(key) or []:
            counter[str(reason)] += 1
    return dict(sorted(counter.items()))


def _next_actions(
    *,
    decision: str,
    accepted_indexes: list[int],
    fail_closed_indexes: list[int],
    blocking_reasons: list[str],
    manual_context_used_cases: int,
    order_subset_declared: bool,
) -> list[str]:
    if decision == "artifact_blocked":
        return ["Regenerate sanitized acceptance and outcome matrix artifacts before making pilot operations decisions."]
    if decision == "batch_ready_for_pilot_smoke":
        actions = ["Proceed with pilot smoke for the sanitized batch; keep clinical validation claims out of scope."]
        if manual_context_used_cases > 0:
            actions.append("Track manual-context dependency separately; pilot smoke readiness does not mean every renal fact is source-backed from PDFs.")
        if order_subset_declared:
            actions.append("Keep strict all-order readiness out of scope until incomplete order-core gap counts reach zero.")
        return actions

    actions: list[str] = []
    if accepted_indexes:
        actions.append("Run pilot smoke only for accepted case indexes; keep batch-level acceptance blocked.")
    if fail_closed_indexes:
        actions.append("Keep fail-closed case indexes on hold until their blocking reasons are closed and batch preflight is rerun.")
    if "renal_context_blocked_cases_present" in blocking_reasons or "renal_context_checkpoint_not_ready" in blocking_reasons:
        actions.append("Close renal-context gaps with explicit source-backed weight/renal context or narrow manual-context sidecars, then rerun preflight.")
    if not accepted_indexes:
        actions.append("Collect additional deidentified or simulated cases before attempting pilot smoke.")
    return actions


def build_operations_pack(acceptance: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    input_sentinels = _input_sentinels(acceptance, outcome)
    sanitization = _sanitization_checks(acceptance, outcome)
    integrity = _summary_consistency(acceptance, outcome)
    cases = _operation_case_rows(outcome)
    outcome_summary = _as_dict(outcome.get("summary"))
    acceptance_decision = _as_dict(acceptance.get("decision"))
    batch_blocking_reasons = _safe_reasons(acceptance_decision.get("blocking_reasons"), ALLOWED_BLOCKING_REASONS)
    accepted_indexes = _case_index_list(cases, "accepted_for_pilot_smoke")
    fail_closed_indexes = _fail_closed_case_indexes(cases)
    non_blocking_counts = _reason_counts(cases, "non_blocking_reasons")
    manual_context_used_cases = _int(outcome_summary.get("manual_context_used_cases"))
    order_subset_declared = bool(non_blocking_counts.get("order_subset_mode:missing_medication_order_core_fields"))

    artifact_ok = bool(sanitization.get("all_required_sentinels_present")) and bool(
        integrity.get("all_integrity_checks_passed")
    )
    batch_can_enter = artifact_ok and bool(acceptance_decision.get("can_enter_pilot_smoke"))
    candidates_available = artifact_ok and bool(accepted_indexes)
    if not artifact_ok:
        operation_decision = "artifact_blocked"
    elif batch_can_enter:
        operation_decision = "batch_ready_for_pilot_smoke"
    elif candidates_available:
        operation_decision = "candidate_smoke_allowed_batch_hold"
    else:
        operation_decision = "blocked_no_pilot_smoke_candidates"

    return {
        "schema_version": OPERATIONS_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "sanitized_acceptance_and_outcome_artifacts",
            **input_sentinels,
        },
        "decision": {
            "decision": operation_decision,
            "can_promote_batch_to_pilot_smoke": batch_can_enter,
            "can_run_accepted_candidates": candidates_available,
            "batch_blocking_reasons": batch_blocking_reasons,
            "next_actions": _next_actions(
                decision=operation_decision,
                accepted_indexes=accepted_indexes,
                fail_closed_indexes=fail_closed_indexes,
                blocking_reasons=batch_blocking_reasons,
                manual_context_used_cases=manual_context_used_cases,
                order_subset_declared=order_subset_declared,
            ),
        },
        "summary": {
            "case_count": _int(outcome_summary.get("case_count")),
            "accepted_candidate_cases": len(accepted_indexes),
            "fail_closed_cases": len(fail_closed_indexes),
            "manual_context_used_cases": manual_context_used_cases,
            "order_subset_declared_cases": _int(
                _as_dict(outcome.get("non_blocking_reason_counts")).get(
                    "order_subset_mode:missing_medication_order_core_fields"
                )
            ),
            "runtime_smoke_passed_cases": _int(outcome_summary.get("runtime_smoke_passed_cases")),
            "preflight_error_cases": _int(outcome_summary.get("preflight_error_cases")),
            "parse_failed_cases": _int(outcome_summary.get("parse_failed_cases")),
        },
        "case_indexes": {
            "accepted_for_pilot_smoke": accepted_indexes,
            "fail_closed_hold": fail_closed_indexes,
            "manual_context_used": _case_index_list(cases, "manual_context_used"),
        },
        "checkpoint_status_counts": _as_dict(outcome.get("checkpoint_status_counts")),
        "blocking_reason_counts": _reason_counts(cases, "blocking_reasons"),
        "non_blocking_reason_counts": non_blocking_counts,
        "sanitization_checks": sanitization,
        "artifact_integrity_checks": integrity,
        "cases": cases,
        "scope_note": (
            "Pilot operations pack only; derived from sanitized acceptance and outcome artifacts. It does not "
            "claim clinical validation, production launch readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = _as_dict(report.get("decision"))
    summary = _as_dict(report.get("summary"))
    indexes = _as_dict(report.get("case_indexes"))
    sanitization = _as_dict(report.get("sanitization_checks"))
    integrity = _as_dict(report.get("artifact_integrity_checks"))
    lines = [
        "# Medication Order Safety v0 Pilot Operations Pack",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Can promote batch to pilot smoke: `{bool(decision.get('can_promote_batch_to_pilot_smoke'))}`",
        f"- Can run accepted candidates: `{bool(decision.get('can_run_accepted_candidates'))}`",
        f"- Batch blocking reasons: `{json.dumps(decision.get('batch_blocking_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Operations Summary",
        "",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Accepted candidates: `{summary.get('accepted_candidate_cases')}`",
        f"- Fail-closed cases: `{summary.get('fail_closed_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Order subset declared cases: `{summary.get('order_subset_declared_cases')}`",
        f"- Runtime smoke passed cases: `{summary.get('runtime_smoke_passed_cases')}`",
        f"- Accepted case indexes: `{json.dumps(indexes.get('accepted_for_pilot_smoke') or [])}`",
        f"- Fail-closed case indexes: `{json.dumps(indexes.get('fail_closed_hold') or [])}`",
        "",
        "## Next Actions",
        "",
    ]
    for action in _as_list(decision.get("next_actions")):
        lines.append(f"- {action}")
    lines.extend(
        [
            "",
            "## Artifact Checks",
            "",
            f"- Required sanitization sentinels present: `{bool(sanitization.get('all_required_sentinels_present'))}`",
            f"- Artifact integrity checks passed: `{bool(integrity.get('all_integrity_checks_passed'))}`",
            "",
            "## Case Operations Matrix",
            "",
            "| Case | Bucket | Accepted | Pilot ready | Runtime smoke | Manual context | Order readiness | Renal readiness | Blocking reasons |",
            "| ---: | --- | :---: | :---: | :---: | :---: | --- | --- | --- |",
        ]
    )
    for item in _as_list(report.get("cases")):
        case = _as_dict(item)
        readiness = _as_dict(case.get("checkpoint_readiness_kind"))
        lines.append(
            f"| {_int(case.get('case_index'))} "
            f"| `{case.get('operations_bucket')}` "
            f"| `{bool(case.get('accepted_for_pilot_smoke'))}` "
            f"| `{bool(case.get('pilot_ready'))}` "
            f"| `{bool(case.get('runtime_smoke_passed'))}` "
            f"| `{bool(case.get('manual_context_used'))}` "
            f"| `{readiness.get(ORDER_CP_ID)}` "
            f"| `{readiness.get(RENAL_CP_ID)}` "
            f"| `{json.dumps(case.get('blocking_reasons') or [], ensure_ascii=False)}` |"
        )
    lines.extend(["", "## Scope", "", str(report.get("scope_note") or ""), "", f"Privacy: {report.get('privacy_note')}"])
    return "\n".join(lines) + "\n"


def write_outputs(report: dict[str, Any], output_prefix: Path) -> tuple[Path, Path]:
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_prefix.with_suffix(".json")
    md_path = output_prefix.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pilot-acceptance-json",
        type=Path,
        required=True,
        help="Sanitized pilot acceptance JSON artifact. The path is never emitted.",
    )
    parser.add_argument(
        "--pilot-outcome-matrix-json",
        type=Path,
        required=True,
        help="Sanitized pilot outcome matrix JSON artifact. The path is never emitted.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-pilot-operations-pack-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    acceptance = load_acceptance(args.pilot_acceptance_json.expanduser().resolve(strict=False))
    outcome = load_outcome_matrix(args.pilot_outcome_matrix_json.expanduser().resolve(strict=False))
    report = build_operations_pack(acceptance, outcome)
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
