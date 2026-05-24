#!/usr/bin/env python3
"""Build a sanitized Medication Order Safety source-backed closeout report.

The report reads only sanitized downstream artifacts. It does not read PDFs,
patient facts, DB rows, LLM outputs, filenames, source excerpts, verbatim
content, or original measurement/order values.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_BACKED_CLOSEOUT_SCHEMA_VERSION = "medication_order_safety_source_backed_closeout/v1"
BATCH_SCHEMA_VERSION = "medication_order_safety_batch_preflight/v1"
ACCEPTANCE_SCHEMA_VERSION = "medication_order_safety_pilot_acceptance/v1"
OUTCOME_SCHEMA_VERSION = "medication_order_safety_pilot_outcome_matrix/v1"
OPERATIONS_SCHEMA_VERSION = "medication_order_safety_pilot_operations_pack/v1"
CANDIDATE_SMOKE_SCHEMA_VERSION = "medication_order_safety_pilot_candidate_smoke/v1"
PILOT_SMOKE_SCHEMA_VERSION = "medication_order_safety_pilot_smoke/v1"
CURRENT_STATUS_SCHEMA_VERSION = "medication_order_safety_pilot_current_status/v1"
ARTIFACT_GUARD_SCHEMA_VERSION = "medication_order_safety_pilot_artifact_guard/v1"
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _load_json_object(path: Path, *, arg_name: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{arg_name} must contain a JSON object")
    return value


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _all_raw_reports_omitted(report: dict[str, Any]) -> bool:
    cases = report.get("cases") if isinstance(report.get("cases"), list) else []
    return bool(cases) and all(bool(_as_dict(item).get("raw_report_omitted")) for item in cases)


def _gap_available(current_status: dict[str, Any], key: str) -> bool:
    return bool(_as_dict(_as_dict(current_status.get("readiness_dependency")).get(key)).get("available"))


def _schema_checks(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    pilot_smoke: dict[str, Any],
    current_status: dict[str, Any],
    artifact_guard: dict[str, Any],
) -> dict[str, bool]:
    checks = {
        "batch_schema_ok": batch.get("schema_version") == BATCH_SCHEMA_VERSION,
        "acceptance_schema_ok": acceptance.get("schema_version") == ACCEPTANCE_SCHEMA_VERSION,
        "outcome_schema_ok": outcome.get("schema_version") == OUTCOME_SCHEMA_VERSION,
        "operations_schema_ok": operations.get("schema_version") == OPERATIONS_SCHEMA_VERSION,
        "candidate_smoke_schema_ok": candidate_smoke.get("schema_version") == CANDIDATE_SMOKE_SCHEMA_VERSION,
        "pilot_smoke_schema_ok": pilot_smoke.get("schema_version") == PILOT_SMOKE_SCHEMA_VERSION,
        "current_status_schema_ok": current_status.get("schema_version") == CURRENT_STATUS_SCHEMA_VERSION,
        "artifact_guard_schema_ok": artifact_guard.get("schema_version") == ARTIFACT_GUARD_SCHEMA_VERSION,
    }
    checks["all_schema_checks_passed"] = all(checks.values())
    return checks


def _sanitization_checks(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    current_status: dict[str, Any],
    artifact_guard: dict[str, Any],
) -> dict[str, bool]:
    batch_input = _as_dict(batch.get("input"))
    candidate_input = _as_dict(candidate_smoke.get("input"))
    current_input = _as_dict(current_status.get("input"))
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
        "candidate_paths_omitted": bool(candidate_input.get("input_paths_omitted")),
        "candidate_filenames_omitted": bool(candidate_input.get("input_filenames_omitted")),
        "candidate_raw_reports_omitted": bool(candidate_input.get("raw_reports_omitted"))
        and _all_raw_reports_omitted(candidate_smoke),
        "current_paths_omitted": bool(current_input.get("artifact_paths_omitted")),
        "current_filenames_omitted": bool(current_input.get("artifact_filenames_omitted")),
        "current_raw_inputs_not_read": bool(current_input.get("raw_pdfs_not_read"))
        and bool(current_input.get("raw_patient_facts_not_read")),
        "current_sentinels_present": bool(
            _as_dict(current_status.get("sanitization_checks")).get("all_required_sentinels_present")
        ),
        "artifact_guard_passed": bool(_as_dict(artifact_guard.get("decision")).get("passed")),
    }
    checks["all_required_sentinels_present"] = all(checks.values())
    return checks


def _integrity_checks(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    current_status: dict[str, Any],
) -> dict[str, bool]:
    batch_summary = _as_dict(batch.get("summary"))
    acceptance_summary = _as_dict(acceptance.get("batch_summary"))
    outcome_summary = _as_dict(outcome.get("summary"))
    operations_summary = _as_dict(operations.get("summary"))
    candidate_summary = _as_dict(candidate_smoke.get("summary"))
    current_summary = _as_dict(current_status.get("summary"))
    case_count = _int(batch_summary.get("case_count"))
    checks = {
        "acceptance_summary_matches_batch": _int(acceptance_summary.get("case_count")) == case_count,
        "outcome_summary_matches_batch": _int(outcome_summary.get("case_count")) == case_count,
        "operations_summary_matches_batch": _int(operations_summary.get("case_count")) == case_count,
        "candidate_manifest_matches_batch": _int(candidate_summary.get("manifest_case_count")) == case_count,
        "current_summary_matches_batch": _int(current_summary.get("case_count")) == case_count,
        "pilot_ready_cases_match": _int(batch_summary.get("pilot_ready_cases"))
        == _int(current_summary.get("pilot_ready_cases")),
        "accepted_cases_match": _int(outcome_summary.get("accepted_for_pilot_smoke_cases"))
        == _int(operations_summary.get("accepted_candidate_cases"))
        == _int(current_summary.get("accepted_for_pilot_smoke_cases")),
        "manual_context_cases_match": _int(batch_summary.get("manual_context_used_cases"))
        == _int(outcome_summary.get("manual_context_used_cases"))
        == _int(operations_summary.get("manual_context_used_cases"))
        == _int(current_summary.get("manual_context_used_cases")),
        "candidate_smoke_cases_match": _int(candidate_summary.get("candidate_smoke_passed_cases"))
        == _int(current_summary.get("candidate_smoke_passed_cases")),
        "acceptance_integrity_passed": bool(
            _as_dict(acceptance.get("artifact_integrity_checks")).get("source_summary_matches_case_rows")
        ),
        "operations_integrity_passed": bool(
            _as_dict(operations.get("artifact_integrity_checks")).get("all_integrity_checks_passed")
        ),
    }
    checks["all_integrity_checks_passed"] = all(checks.values())
    return checks


def _source_backed_requirements(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    current_status: dict[str, Any],
    pilot_smoke: dict[str, Any],
    schema_checks: dict[str, bool],
    sanitization_checks: dict[str, bool],
    integrity_checks: dict[str, bool],
) -> dict[str, bool]:
    batch_summary = _as_dict(batch.get("summary"))
    batch_runtime = _as_dict(batch.get("runtime"))
    current_decision = _as_dict(current_status.get("decision"))
    current_summary = _as_dict(current_status.get("summary"))
    current_closeout = _as_dict(current_status.get("checkpoint_closeout"))
    order_closeout = _as_dict(current_closeout.get(ORDER_CP_ID))
    renal_closeout = _as_dict(current_closeout.get(RENAL_CP_ID))
    operations_decision = _as_dict(operations.get("decision"))
    candidate_decision = _as_dict(candidate_smoke.get("decision"))
    acceptance_decision = _as_dict(acceptance.get("decision"))
    case_count = _int(batch_summary.get("case_count"))
    order_strict_ready_cases = _int(batch_summary.get("order_strict_ready_cases"))
    manual_context_used_cases = _int(current_summary.get("manual_context_used_cases"))
    checks = {
        "artifact_schema_checks_passed": bool(schema_checks.get("all_schema_checks_passed")),
        "artifact_sanitization_checks_passed": bool(sanitization_checks.get("all_required_sentinels_present")),
        "artifact_integrity_checks_passed": bool(integrity_checks.get("all_integrity_checks_passed")),
        "acceptance_ready": bool(acceptance_decision.get("can_enter_pilot_smoke")),
        "operations_promotable": bool(operations_decision.get("can_promote_batch_to_pilot_smoke")),
        "candidate_smoke_passed": bool(candidate_decision.get("all_selected_candidates_passed")),
        "synthetic_pilot_smoke_passed": bool(pilot_smoke.get("passed")),
        "current_status_ready": bool(current_decision.get("ready_for_pilot_smoke")),
        "order_checkpoint_closed_for_all_cases": bool(order_closeout.get("closed_for_all_cases")),
        "renal_checkpoint_closed_for_all_cases": bool(renal_closeout.get("closed_for_all_cases")),
        "source_backed_only_runtime_declared": str(batch_runtime.get("manual_context_mode") or "")
        == "source_backed_only",
        "manual_context_dependency_absent": manual_context_used_cases == 0 and case_count > 0,
        "strict_all_order_readiness_claimed": order_strict_ready_cases == case_count and case_count > 0,
        "order_subset_policy_absent": not bool(order_closeout.get("subset_policy_still_declared")),
        "order_core_gap_totals_available": _gap_available(current_status, "order_core_gap_totals"),
        "renal_context_gap_totals_available": _gap_available(current_status, "renal_context_gap_totals"),
    }
    checks["pilot_smoke_chain_ready"] = all(
        bool(checks.get(key))
        for key in (
            "artifact_schema_checks_passed",
            "artifact_sanitization_checks_passed",
            "artifact_integrity_checks_passed",
            "acceptance_ready",
            "operations_promotable",
            "candidate_smoke_passed",
            "synthetic_pilot_smoke_passed",
            "current_status_ready",
            "order_checkpoint_closed_for_all_cases",
            "renal_checkpoint_closed_for_all_cases",
        )
    )
    checks["source_backed_closeout_ready"] = bool(checks.get("pilot_smoke_chain_ready")) and all(
        bool(checks.get(key))
        for key in (
            "manual_context_dependency_absent",
            "source_backed_only_runtime_declared",
            "strict_all_order_readiness_claimed",
            "order_subset_policy_absent",
            "order_core_gap_totals_available",
            "renal_context_gap_totals_available",
        )
    )
    return checks


def _dependency_reasons(requirements: dict[str, bool]) -> list[str]:
    mapping = {
        "manual_context_dependency_absent": "manual_context_dependency_present",
        "source_backed_only_runtime_declared": "source_backed_only_runtime_not_declared",
        "strict_all_order_readiness_claimed": "strict_all_order_readiness_not_claimed",
        "order_subset_policy_absent": "order_subset_policy_still_declared",
        "order_core_gap_totals_available": "order_core_gap_totals_unavailable",
        "renal_context_gap_totals_available": "renal_context_gap_totals_unavailable",
    }
    return sorted(reason for key, reason in mapping.items() if not bool(requirements.get(key)))


def _source_blocker_reasons(current_status: dict[str, Any], requirements: dict[str, bool]) -> list[str]:
    dependency = _as_dict(current_status.get("readiness_dependency"))
    order_gap = _as_dict(dependency.get("order_core_gap_totals"))
    renal_gap = _as_dict(dependency.get("renal_context_gap_totals"))
    source_availability = _as_dict(dependency.get("source_availability_totals"))
    source_weight_counts = _as_dict(source_availability.get("weight_source_status_counts"))
    reasons: list[str] = []
    renal_missing = _as_dict(renal_gap.get("missing_field_counts"))
    order_missing = _as_dict(order_gap.get("missing_field_counts"))
    if not bool(requirements.get("renal_checkpoint_closed_for_all_cases")) and _int(renal_missing.get("weight")) > 0:
        if _int(source_weight_counts.get("no_explicit_value_detected")) > 0:
            reasons.append("source_weight_value_not_detected")
        elif _int(source_weight_counts.get("explicit_value_present")) > 0:
            reasons.append("source_weight_extraction_gap_possible")
        else:
            reasons.append("source_weight_unavailable_or_unverified")
    if not bool(requirements.get("strict_all_order_readiness_claimed")) and _int(order_missing.get("frequency")) > 0:
        reasons.append("order_frequency_missing_for_strict_all_order_readiness")
    return sorted(set(reasons))


def _blocking_reasons(requirements: dict[str, bool]) -> list[str]:
    mapping = {
        "artifact_schema_checks_passed": "artifact_schema_checks_failed",
        "artifact_sanitization_checks_passed": "artifact_sanitization_checks_failed",
        "artifact_integrity_checks_passed": "artifact_integrity_checks_failed",
        "acceptance_ready": "acceptance_not_ready",
        "operations_promotable": "operations_pack_not_promotable",
        "candidate_smoke_passed": "candidate_smoke_not_passed",
        "synthetic_pilot_smoke_passed": "synthetic_pilot_smoke_not_passed",
        "current_status_ready": "current_status_not_ready",
        "order_checkpoint_closed_for_all_cases": "order_checkpoint_not_closed_for_all_cases",
        "renal_checkpoint_closed_for_all_cases": "renal_checkpoint_not_closed_for_all_cases",
    }
    return sorted(reason for key, reason in mapping.items() if not bool(requirements.get(key)))


def build_source_backed_closeout_report(
    *,
    batch: dict[str, Any],
    acceptance: dict[str, Any],
    outcome: dict[str, Any],
    operations: dict[str, Any],
    candidate_smoke: dict[str, Any],
    pilot_smoke: dict[str, Any],
    current_status: dict[str, Any],
    artifact_guard: dict[str, Any],
) -> dict[str, Any]:
    schema_checks = _schema_checks(
        batch=batch,
        acceptance=acceptance,
        outcome=outcome,
        operations=operations,
        candidate_smoke=candidate_smoke,
        pilot_smoke=pilot_smoke,
        current_status=current_status,
        artifact_guard=artifact_guard,
    )
    sanitization_checks = _sanitization_checks(
        batch=batch,
        acceptance=acceptance,
        outcome=outcome,
        operations=operations,
        candidate_smoke=candidate_smoke,
        current_status=current_status,
        artifact_guard=artifact_guard,
    )
    integrity_checks = _integrity_checks(
        batch=batch,
        acceptance=acceptance,
        outcome=outcome,
        operations=operations,
        candidate_smoke=candidate_smoke,
        current_status=current_status,
    )
    requirements = _source_backed_requirements(
        batch=batch,
        acceptance=acceptance,
        operations=operations,
        candidate_smoke=candidate_smoke,
        current_status=current_status,
        pilot_smoke=pilot_smoke,
        schema_checks=schema_checks,
        sanitization_checks=sanitization_checks,
        integrity_checks=integrity_checks,
    )
    blocking = _blocking_reasons(requirements)
    dependencies = _dependency_reasons(requirements)
    source_blockers = _source_blocker_reasons(current_status, requirements)
    pilot_ready = bool(requirements.get("pilot_smoke_chain_ready"))
    source_backed_ready = bool(requirements.get("source_backed_closeout_ready"))
    if source_backed_ready:
        decision = "source_backed_closeout_ready"
    elif pilot_ready:
        decision = "pilot_smoke_ready_with_disclosed_dependencies"
    else:
        decision = "blocked"

    batch_summary = _as_dict(batch.get("summary"))
    batch_runtime = _as_dict(batch.get("runtime"))
    current_summary = _as_dict(current_status.get("summary"))
    current_dependency = _as_dict(current_status.get("readiness_dependency"))
    return {
        "schema_version": SOURCE_BACKED_CLOSEOUT_SCHEMA_VERSION,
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
            "decision": decision,
            "can_run_pilot_smoke": pilot_ready,
            "source_backed_closeout_ready": source_backed_ready,
            "blocking_reasons": blocking,
            "dependency_reasons": dependencies,
            "source_blocker_reasons": source_blockers,
        },
        "summary": {
            "case_count": _int(batch_summary.get("case_count")),
            "pilot_ready_cases": _int(batch_summary.get("pilot_ready_cases")),
            "accepted_for_pilot_smoke_cases": _int(current_summary.get("accepted_for_pilot_smoke_cases")),
            "candidate_smoke_passed_cases": _int(current_summary.get("candidate_smoke_passed_cases")),
            "order_strict_ready_cases": _int(batch_summary.get("order_strict_ready_cases")),
            "order_subset_ready_cases": _int(batch_summary.get("order_subset_ready_cases")),
            "renal_ready_cases": _int(batch_summary.get("renal_ready_cases")),
            "manual_context_mode": str(batch_runtime.get("manual_context_mode") or "unknown"),
            "manual_context_declared_cases": _int(current_summary.get("manual_context_declared_cases")),
            "manual_context_ignored_cases": _int(current_summary.get("manual_context_ignored_cases")),
            "manual_context_used_cases": _int(current_summary.get("manual_context_used_cases")),
            "source_backed_without_manual_context_cases": _int(
                current_summary.get("source_backed_without_manual_context_cases")
            ),
            "order_core_gap_totals_available": _gap_available(current_status, "order_core_gap_totals"),
            "renal_context_gap_totals_available": _gap_available(current_status, "renal_context_gap_totals"),
        },
        "requirements": requirements,
        "schema_checks": schema_checks,
        "sanitization_checks": sanitization_checks,
        "artifact_integrity_checks": integrity_checks,
        "readiness_dependency": {
            "manual_context_dependency_declared": bool(current_dependency.get("manual_context_dependency_declared")),
            "manual_context_mode": str(current_dependency.get("manual_context_mode") or "unknown"),
            "manual_context_declared_cases": _int(current_dependency.get("manual_context_declared_cases")),
            "manual_context_ignored_cases": _int(current_dependency.get("manual_context_ignored_cases")),
            "manual_context_used_cases": _int(current_dependency.get("manual_context_used_cases")),
            "source_backed_without_manual_context_cases": _int(
                current_dependency.get("source_backed_without_manual_context_cases")
            ),
            "order_core_gap_totals": _as_dict(current_dependency.get("order_core_gap_totals")),
            "renal_context_gap_totals": _as_dict(current_dependency.get("renal_context_gap_totals")),
            "source_availability_totals": _as_dict(current_dependency.get("source_availability_totals")),
            "raw_details_omitted": True,
        },
        "scope_note": (
            "Source-backed closeout report only; derived from sanitized pilot artifacts. It separates pilot-smoke "
            "readiness from source-backed closeout and does not claim clinical validation, production launch "
            "readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = _as_dict(report.get("decision"))
    summary = _as_dict(report.get("summary"))
    dependency = _as_dict(report.get("readiness_dependency"))
    order_gap = _as_dict(dependency.get("order_core_gap_totals"))
    renal_gap = _as_dict(dependency.get("renal_context_gap_totals"))
    source_availability = _as_dict(dependency.get("source_availability_totals"))
    order_gap_available = bool(order_gap.get("available"))
    renal_gap_available = bool(renal_gap.get("available"))
    lines = [
        "# Medication Order Safety v0 Source-Backed Closeout",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Can run pilot smoke: `{bool(decision.get('can_run_pilot_smoke'))}`",
        f"- Source-backed closeout ready: `{bool(decision.get('source_backed_closeout_ready'))}`",
        f"- Blocking reasons: `{json.dumps(decision.get('blocking_reasons') or [], ensure_ascii=False)}`",
        f"- Dependency reasons: `{json.dumps(decision.get('dependency_reasons') or [], ensure_ascii=False)}`",
        f"- Source blocker reasons: `{json.dumps(decision.get('source_blocker_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Summary",
        "",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Pilot ready cases: `{summary.get('pilot_ready_cases')}`",
        f"- Accepted for pilot smoke cases: `{summary.get('accepted_for_pilot_smoke_cases')}`",
        f"- Candidate smoke passed cases: `{summary.get('candidate_smoke_passed_cases')}`",
        f"- Order strict ready cases: `{summary.get('order_strict_ready_cases')}`",
        f"- Order subset ready cases: `{summary.get('order_subset_ready_cases')}`",
        f"- Renal ready cases: `{summary.get('renal_ready_cases')}`",
        f"- Manual context mode: `{summary.get('manual_context_mode')}`",
        f"- Manual context declared cases: `{summary.get('manual_context_declared_cases')}`",
        f"- Manual context ignored cases: `{summary.get('manual_context_ignored_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Source-backed without manual context cases: `{summary.get('source_backed_without_manual_context_cases')}`",
        "",
        "## Source-Backed Gaps",
        "",
        f"- Order core gap totals available: `{order_gap_available}`",
        f"- Complete source-backed orders: `{order_gap.get('complete_source_backed_orders') if order_gap_available else 'unavailable'}`",
        f"- Incomplete or unsupported orders: `{order_gap.get('incomplete_or_unsupported_orders') if order_gap_available else 'unavailable'}`",
        f"- Order missing field counts: `{json.dumps(order_gap.get('missing_field_counts') or {}, ensure_ascii=False) if order_gap_available else 'unavailable'}`",
        f"- Renal context gap totals available: `{renal_gap_available}`",
        f"- Source-backed renal labs: `{renal_gap.get('source_backed_renal_labs') if renal_gap_available else 'unavailable'}`",
        f"- Renal missing field counts: `{json.dumps(renal_gap.get('missing_field_counts') or {}, ensure_ascii=False) if renal_gap_available else 'unavailable'}`",
        f"- Source availability totals available: `{bool(source_availability.get('available'))}`",
        f"- Weight source status counts: `{json.dumps(source_availability.get('weight_source_status_counts') or {}, ensure_ascii=False) if source_availability.get('available') else 'unavailable'}`",
        "",
        "## Scope",
        "",
        str(report.get("scope_note") or ""),
        "",
        f"Privacy: {report.get('privacy_note')}",
    ]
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
    parser.add_argument("--pilot-current-status-json", type=Path, required=True)
    parser.add_argument("--artifact-guard-json", type=Path, required=True)
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-source-backed-closeout-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument(
        "--require-source-backed-closeout",
        action="store_true",
        help="Exit non-zero unless the stricter source-backed closeout gate is ready.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_source_backed_closeout_report(
        batch=_load_json_object(args.batch_preflight_json, arg_name="--batch-preflight-json"),
        acceptance=_load_json_object(args.pilot_acceptance_json, arg_name="--pilot-acceptance-json"),
        outcome=_load_json_object(args.pilot_outcome_matrix_json, arg_name="--pilot-outcome-matrix-json"),
        operations=_load_json_object(args.pilot_operations_pack_json, arg_name="--pilot-operations-pack-json"),
        candidate_smoke=_load_json_object(args.pilot_candidate_smoke_json, arg_name="--pilot-candidate-smoke-json"),
        pilot_smoke=_load_json_object(args.pilot_smoke_json, arg_name="--pilot-smoke-json"),
        current_status=_load_json_object(args.pilot_current_status_json, arg_name="--pilot-current-status-json"),
        artifact_guard=_load_json_object(args.artifact_guard_json, arg_name="--artifact-guard-json"),
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    if args.require_source_backed_closeout:
        return 0 if report.get("decision", {}).get("source_backed_closeout_ready") else 1
    return 0 if report.get("decision", {}).get("can_run_pilot_smoke") else 1


if __name__ == "__main__":
    raise SystemExit(main())
