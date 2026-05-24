#!/usr/bin/env python3
"""Build the current sanitized Medication Order Safety pilot status index.

The status index reads only sanitized downstream artifacts. It does not read
PDFs, patient facts, DB rows, LLM outputs, filenames, source excerpts,
verbatim content, or original measurement/order values.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
CURRENT_STATUS_SCHEMA_VERSION = "medication_order_safety_pilot_current_status/v1"
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"
ORDER_CORE_GAP_COUNT_KEYS = {"name", "dose", "frequency", "route", "source_refs"}
RENAL_CONTEXT_GAP_COUNT_KEYS = {"age", "sex", "weight", "source_backed_renal_lab"}
UNKNOWN_GAP_FIELD = "unrecognized_field_omitted"
SOURCE_WEIGHT_STATUS_KEYS = {"explicit_value_present", "no_explicit_value_detected", "unknown"}
SOURCE_AVAILABILITY_COUNT_KEYS = {
    "line_count",
    "order_context_lines",
    "frequency_context_lines",
    "route_context_lines",
    "frequency_and_route_context_lines",
    "order_context_with_frequency_or_route_lines",
    "weight_context_lines",
    "explicit_weight_value_context_lines",
    "unknown_weight_context_lines",
}


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _safe_missing_field_counts(value: Any, *, allowed_keys: set[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for field, count_value in _as_dict(value).items():
        count = _int(count_value)
        if count > 0:
            safe_field = str(field) if str(field) in allowed_keys or str(field) == UNKNOWN_GAP_FIELD else UNKNOWN_GAP_FIELD
            counts[safe_field] = counts.get(safe_field, 0) + count
    return dict(sorted(counts.items()))


def _safe_weight_source_status_counts(value: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for status, count_value in _as_dict(value).items():
        safe_status = str(status) if str(status) in SOURCE_WEIGHT_STATUS_KEYS else "unknown"
        count = _int(count_value)
        if count > 0:
            counts[safe_status] = counts.get(safe_status, 0) + count
    return dict(sorted(counts.items()))


def _load_json_object(path: Path, *, arg_name: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{arg_name} must contain a JSON object")
    return value


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _checkpoint_ready_count(outcome: dict[str, Any], checkpoint_id: str) -> int:
    counts = _as_dict(_as_dict(outcome.get("checkpoint_status_counts")).get(checkpoint_id))
    if checkpoint_id == ORDER_CP_ID:
        return _int(counts.get("ready_for_source_backed_issue_check")) + _int(
            counts.get("ready_for_complete_source_backed_subset_issue_check")
        )
    if checkpoint_id == RENAL_CP_ID:
        return _int(counts.get("ready_for_source_backed_renal_check"))
    return 0


def _gap_totals(summary: dict[str, Any], key: str) -> dict[str, Any]:
    value = _as_dict(summary.get(key))
    if not value:
        return {
            "available": False,
            "raw_details_omitted": True,
        }
    result = {
        "available": True,
        "raw_details_omitted": True,
    }
    for count_key in (
        "orders_total",
        "complete_source_backed_orders",
        "incomplete_or_unsupported_orders",
        "source_backed_renal_labs",
    ):
        if count_key in value:
            result[count_key] = _int(value.get(count_key))
    allowed_keys = ORDER_CORE_GAP_COUNT_KEYS if key == "order_core_gap_totals" else RENAL_CONTEXT_GAP_COUNT_KEYS
    result["missing_field_counts"] = _safe_missing_field_counts(
        value.get("missing_field_counts"),
        allowed_keys=allowed_keys,
    )
    return result


def _source_availability_totals(summary: dict[str, Any]) -> dict[str, Any]:
    value = _as_dict(summary.get("source_availability_totals"))
    if not value:
        return {
            "available": False,
            "source_text_omitted": True,
            "source_values_omitted": True,
            "source_line_examples_omitted": True,
        }
    raw_counts = _as_dict(value.get("counts"))
    counts = {
        key: _int(raw_counts.get(key))
        for key in sorted(SOURCE_AVAILABILITY_COUNT_KEYS)
    }
    return {
        "available": True,
        "cases_with_source_availability": _int(value.get("cases_with_source_availability")),
        "weight_source_status_counts": _safe_weight_source_status_counts(value.get("weight_source_status_counts")),
        "counts": counts,
        "source_text_omitted": True,
        "source_values_omitted": True,
        "source_line_examples_omitted": True,
    }


def _all_raw_reports_omitted(report: dict[str, Any]) -> bool:
    cases = report.get("cases") if isinstance(report.get("cases"), list) else []
    return bool(cases) and all(bool(_as_dict(item).get("raw_report_omitted")) for item in cases)


def _sanitization_summary(
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    artifact_guard: dict[str, Any] | None,
) -> dict[str, bool]:
    batch_input = _as_dict(batch.get("input"))
    candidate_input = _as_dict(candidate_smoke.get("input"))
    checks = {
        "batch_paths_omitted": bool(batch_input.get("input_paths_omitted")),
        "batch_filenames_omitted": bool(batch_input.get("input_filenames_omitted")),
        "batch_manifest_path_omitted": bool(batch_input.get("manifest_path_omitted")),
        "batch_raw_reports_omitted": _all_raw_reports_omitted(batch),
        "acceptance_sentinels_present": bool(
            _as_dict(acceptance.get("sanitization_checks")).get("all_required_sentinels_present")
        ),
        "outcome_sentinels_present": bool(
            _as_dict(outcome.get("sanitization_checks")).get("all_required_sentinels_present")
        ),
        "operations_sentinels_present": bool(
            _as_dict(operations.get("sanitization_checks")).get("all_required_sentinels_present")
        ),
        "operations_integrity_passed": bool(
            _as_dict(operations.get("artifact_integrity_checks")).get("all_integrity_checks_passed")
        ),
        "candidate_paths_omitted": bool(candidate_input.get("input_paths_omitted")),
        "candidate_filenames_omitted": bool(candidate_input.get("input_filenames_omitted")),
        "candidate_raw_reports_omitted": bool(candidate_input.get("raw_reports_omitted"))
        and _all_raw_reports_omitted(candidate_smoke),
        "artifact_guard_passed": True
        if artifact_guard is None
        else bool(_as_dict(artifact_guard.get("decision")).get("passed")),
    }
    checks["all_required_sentinels_present"] = all(checks.values())
    return checks


def _blocking_reasons(
    *,
    case_count: int,
    order_ready_count: int,
    renal_ready_count: int,
    acceptance: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    pilot_smoke: dict[str, Any],
    sanitization: dict[str, bool],
) -> list[str]:
    blocking: list[str] = []
    if case_count <= 0:
        blocking.append("no_cases")
    if order_ready_count != case_count:
        blocking.append("order_core_not_ready_for_all_cases")
    if renal_ready_count != case_count:
        blocking.append("renal_context_not_ready_for_all_cases")
    if not bool(_as_dict(acceptance.get("decision")).get("can_enter_pilot_smoke")):
        blocking.append("acceptance_not_ready")
    if not bool(_as_dict(operations.get("decision")).get("can_promote_batch_to_pilot_smoke")):
        blocking.append("operations_pack_not_promotable")
    if not bool(_as_dict(candidate_smoke.get("decision")).get("all_selected_candidates_passed")):
        blocking.append("candidate_smoke_not_passed")
    if not bool(pilot_smoke.get("passed")):
        blocking.append("synthetic_pilot_smoke_not_passed")
    if not bool(sanitization.get("all_required_sentinels_present")):
        blocking.append("sanitization_or_integrity_checks_not_passed")
    return sorted(set(blocking))


def build_current_status_report(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    pilot_smoke: dict[str, Any],
    artifact_guard: dict[str, Any] | None = None,
) -> dict[str, Any]:
    batch_summary = _as_dict(batch.get("summary"))
    outcome_summary = _as_dict(outcome.get("summary"))
    operations_summary = _as_dict(operations.get("summary"))
    candidate_summary = _as_dict(candidate_smoke.get("summary"))
    batch_runtime = _as_dict(batch.get("runtime"))
    case_count = _int(batch_summary.get("case_count"))
    order_ready_count = _checkpoint_ready_count(outcome, ORDER_CP_ID)
    renal_ready_count = _checkpoint_ready_count(outcome, RENAL_CP_ID)
    manual_context_used_cases = _int(batch_summary.get("manual_context_used_cases"))
    manual_context_declared_cases = _int(batch_summary.get("manual_context_declared_cases"))
    if "manual_context_declared_cases" not in batch_summary:
        manual_context_declared_cases = manual_context_used_cases
    manual_context_ignored_cases = _int(batch_summary.get("manual_context_ignored_cases"))
    manual_context_mode = str(batch_runtime.get("manual_context_mode") or "unknown")
    sanitization = _sanitization_summary(batch, acceptance, outcome, operations, candidate_smoke, artifact_guard)
    blocking = _blocking_reasons(
        case_count=case_count,
        order_ready_count=order_ready_count,
        renal_ready_count=renal_ready_count,
        acceptance=acceptance,
        operations=operations,
        candidate_smoke=candidate_smoke,
        pilot_smoke=pilot_smoke,
        sanitization=sanitization,
    )
    return {
        "schema_version": CURRENT_STATUS_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "input": {
            "source_kind": "sanitized_pilot_artifacts",
            "artifact_paths_omitted": True,
            "artifact_filenames_omitted": True,
            "raw_pdfs_not_read": True,
            "raw_patient_facts_not_read": True,
            "db_not_used": True,
            "llm_not_called": True,
        },
        "decision": {
            "decision": "current_pilot_closeout_ready" if not blocking else "blocked",
            "ready_for_pilot_smoke": not blocking,
            "readiness_tier": (
                "blocked"
                if blocking
                else (
                    "pilot_smoke_ready_with_manual_context"
                    if manual_context_used_cases > 0
                    else (
                        "pilot_smoke_ready_source_backed_only"
                        if manual_context_mode == "source_backed_only"
                        else "pilot_smoke_ready_without_manual_context"
                    )
                )
            ),
            "blocking_reasons": blocking,
        },
        "current_snapshot": {
            "canonical_artifact_set": "medication-order-safety-order-core",
            "historical_artifact_set_retained": "medication-order-safety-full-batch",
            "historical_snapshot_status": "fail_closed_before_order_core_boundary_fix",
            "paths_and_filenames_omitted": True,
        },
        "summary": {
            "case_count": case_count,
            "pilot_ready_cases": _int(batch_summary.get("pilot_ready_cases")),
            "order_strict_ready_cases": _int(batch_summary.get("order_strict_ready_cases")),
            "order_subset_ready_cases": _int(batch_summary.get("order_subset_ready_cases")),
            "renal_ready_cases": _int(batch_summary.get("renal_ready_cases")),
            "accepted_for_pilot_smoke_cases": _int(outcome_summary.get("accepted_for_pilot_smoke_cases")),
            "accepted_candidate_cases": _int(operations_summary.get("accepted_candidate_cases")),
            "candidate_smoke_passed_cases": _int(candidate_summary.get("candidate_smoke_passed_cases")),
            "fail_closed_cases": _int(outcome_summary.get("fail_closed_cases")),
            "manual_context_declared_cases": manual_context_declared_cases,
            "manual_context_ignored_cases": manual_context_ignored_cases,
            "manual_context_used_cases": manual_context_used_cases,
            "source_backed_without_manual_context_cases": max(0, case_count - manual_context_used_cases),
            "synthetic_pilot_smoke_scenarios": _int(pilot_smoke.get("scenario_count")),
        },
        "checkpoint_closeout": {
            ORDER_CP_ID: {
                "ready_cases": order_ready_count,
                "closed_for_all_cases": case_count > 0 and order_ready_count == case_count,
                "strict_all_order_readiness_claimed": _int(batch_summary.get("order_strict_ready_cases")) == case_count
                and case_count > 0,
                "subset_policy_still_declared": bool(
                    _as_dict(outcome.get("non_blocking_reason_counts")).get(
                        "order_subset_mode:missing_medication_order_core_fields"
                    )
                ),
                "strict_gap_totals_available": bool(_as_dict(batch_summary.get("order_core_gap_totals"))),
            },
            RENAL_CP_ID: {
                "ready_cases": renal_ready_count,
                "closed_for_all_cases": case_count > 0 and renal_ready_count == case_count,
                "manual_context_dependency_declared": manual_context_used_cases > 0,
            },
        },
        "readiness_dependency": {
            "manual_context_mode": manual_context_mode,
            "manual_context_dependency_declared": manual_context_used_cases > 0,
            "manual_context_declared_cases": manual_context_declared_cases,
            "manual_context_ignored_cases": manual_context_ignored_cases,
            "manual_context_used_cases": manual_context_used_cases,
            "source_backed_without_manual_context_cases": max(0, case_count - manual_context_used_cases),
            "order_core_gap_totals": _gap_totals(batch_summary, "order_core_gap_totals"),
            "renal_context_gap_totals": _gap_totals(batch_summary, "renal_context_gap_totals"),
            "source_availability_totals": _source_availability_totals(batch_summary),
            "raw_details_omitted": True,
        },
        "upstream_decisions": {
            "acceptance": _as_dict(acceptance.get("decision")).get("decision"),
            "operations": _as_dict(operations.get("decision")).get("decision"),
            "candidate_smoke": _as_dict(candidate_smoke.get("decision")).get("decision"),
            "synthetic_pilot_smoke_passed": bool(pilot_smoke.get("passed")),
            "artifact_guard": None
            if artifact_guard is None
            else _as_dict(artifact_guard.get("decision")).get("decision"),
        },
        "sanitization_checks": sanitization,
        "scope_note": (
            "Current pilot status index only; derived from sanitized artifacts and does not claim clinical "
            "validation, production launch readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = _as_dict(report.get("decision"))
    summary = _as_dict(report.get("summary"))
    closeout = _as_dict(report.get("checkpoint_closeout"))
    current = _as_dict(report.get("current_snapshot"))
    dependency = _as_dict(report.get("readiness_dependency"))
    order_gap = _as_dict(dependency.get("order_core_gap_totals"))
    renal_gap = _as_dict(dependency.get("renal_context_gap_totals"))
    source_availability = _as_dict(dependency.get("source_availability_totals"))
    order_gap_available = bool(order_gap.get("available"))
    renal_gap_available = bool(renal_gap.get("available"))
    lines = [
        "# Medication Order Safety v0 Current Pilot Status",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Ready for pilot smoke: `{bool(decision.get('ready_for_pilot_smoke'))}`",
        f"- Readiness tier: `{decision.get('readiness_tier')}`",
        f"- Blocking reasons: `{json.dumps(decision.get('blocking_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Current Snapshot",
        "",
        f"- Canonical artifact set: `{current.get('canonical_artifact_set')}`",
        f"- Historical artifact set retained: `{current.get('historical_artifact_set_retained')}`",
        f"- Historical snapshot status: `{current.get('historical_snapshot_status')}`",
        "",
        "## Summary",
        "",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Pilot ready cases: `{summary.get('pilot_ready_cases')}`",
        f"- Order strict ready cases: `{summary.get('order_strict_ready_cases')}`",
        f"- Order subset ready cases: `{summary.get('order_subset_ready_cases')}`",
        f"- Renal ready cases: `{summary.get('renal_ready_cases')}`",
        f"- Accepted for pilot smoke cases: `{summary.get('accepted_for_pilot_smoke_cases')}`",
        f"- Candidate smoke passed cases: `{summary.get('candidate_smoke_passed_cases')}`",
        f"- Fail-closed cases: `{summary.get('fail_closed_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Manual context declared cases: `{summary.get('manual_context_declared_cases')}`",
        f"- Manual context ignored cases: `{summary.get('manual_context_ignored_cases')}`",
        f"- Synthetic pilot smoke scenarios: `{summary.get('synthetic_pilot_smoke_scenarios')}`",
        "",
        "## Checkpoint Closeout",
        "",
    ]
    for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID):
        item = _as_dict(closeout.get(checkpoint_id))
        lines.append(
            f"- `{checkpoint_id}`: ready_cases=`{item.get('ready_cases')}`, "
            f"closed_for_all_cases=`{bool(item.get('closed_for_all_cases'))}`"
        )
    lines.extend(
        [
            "",
            "## Readiness Dependency",
            "",
            f"- Manual context mode: `{dependency.get('manual_context_mode')}`",
            f"- Manual context dependency declared: `{bool(dependency.get('manual_context_dependency_declared'))}`",
            f"- Manual context declared cases: `{dependency.get('manual_context_declared_cases')}`",
            f"- Manual context ignored cases: `{dependency.get('manual_context_ignored_cases')}`",
            f"- Source-backed without manual context cases: `{dependency.get('source_backed_without_manual_context_cases')}`",
            f"- Order gap totals available: `{order_gap_available}`",
            f"- Complete source-backed orders: `{order_gap.get('complete_source_backed_orders') if order_gap_available else 'unavailable'}`",
            f"- Incomplete or unsupported orders: `{order_gap.get('incomplete_or_unsupported_orders') if order_gap_available else 'unavailable'}`",
            f"- Renal gap totals available: `{renal_gap_available}`",
            f"- Source-backed renal labs: `{renal_gap.get('source_backed_renal_labs') if renal_gap_available else 'unavailable'}`",
            f"- Source availability totals available: `{bool(source_availability.get('available'))}`",
            f"- Weight source status counts: `{json.dumps(source_availability.get('weight_source_status_counts') or {}, ensure_ascii=False) if source_availability.get('available') else 'unavailable'}`",
        ]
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
    parser.add_argument("--batch-preflight-json", type=Path, required=True)
    parser.add_argument("--pilot-acceptance-json", type=Path, required=True)
    parser.add_argument("--pilot-outcome-matrix-json", type=Path, required=True)
    parser.add_argument("--pilot-operations-pack-json", type=Path, required=True)
    parser.add_argument("--pilot-candidate-smoke-json", type=Path, required=True)
    parser.add_argument("--pilot-smoke-json", type=Path, required=True)
    parser.add_argument("--artifact-guard-json", type=Path)
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-pilot-current-status-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    artifact_guard = (
        _load_json_object(args.artifact_guard_json.expanduser().resolve(strict=False), arg_name="--artifact-guard-json")
        if args.artifact_guard_json
        else None
    )
    report = build_current_status_report(
        batch=_load_json_object(args.batch_preflight_json.expanduser().resolve(strict=False), arg_name="--batch-preflight-json"),
        acceptance=_load_json_object(args.pilot_acceptance_json.expanduser().resolve(strict=False), arg_name="--pilot-acceptance-json"),
        outcome=_load_json_object(args.pilot_outcome_matrix_json.expanduser().resolve(strict=False), arg_name="--pilot-outcome-matrix-json"),
        operations=_load_json_object(args.pilot_operations_pack_json.expanduser().resolve(strict=False), arg_name="--pilot-operations-pack-json"),
        candidate_smoke=_load_json_object(args.pilot_candidate_smoke_json.expanduser().resolve(strict=False), arg_name="--pilot-candidate-smoke-json"),
        pilot_smoke=_load_json_object(args.pilot_smoke_json.expanduser().resolve(strict=False), arg_name="--pilot-smoke-json"),
        artifact_guard=artifact_guard,
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0 if report.get("decision", {}).get("ready_for_pilot_smoke") else 1


if __name__ == "__main__":
    raise SystemExit(main())
