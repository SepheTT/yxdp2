#!/usr/bin/env python3
"""Build a sanitized pilot-acceptance summary from batch preflight output.

This script reads only the sanitized batch preflight JSON artifact. It does not
read PDFs, call LLMs, write DB rows, or inspect raw clinical content.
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


BATCH_SCHEMA_VERSION = "medication_order_safety_batch_preflight/v1"
ACCEPTANCE_SCHEMA_VERSION = "medication_order_safety_pilot_acceptance/v1"
CRITERIA_VERSION = "medication_order_safety_pilot_acceptance_criteria/v1"
ALLOWED_CASE_BLOCKING_REASONS = {
    "case_preflight_failed",
    "no_patient_facts_extracted",
    "order_core_checkpoint_not_ready",
    "renal_context_checkpoint_not_ready",
}
UNKNOWN_CASE_BLOCKING_REASON = "unrecognized_blocking_reason_omitted"


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _safe_case_blocking_reasons(value: Any) -> list[str]:
    reasons: set[str] = set()
    for item in _as_list(value):
        reason = str(item or "").strip()
        if not reason:
            continue
        if reason in ALLOWED_CASE_BLOCKING_REASONS:
            reasons.add(reason)
        else:
            reasons.add(UNKNOWN_CASE_BLOCKING_REASON)
    return sorted(reasons)


def load_batch_preflight(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("--batch-preflight-json must contain a JSON object")
    return value


def _sanitization_checks(batch_report: dict[str, Any]) -> dict[str, Any]:
    input_meta = _as_dict(batch_report.get("input"))
    cases = _as_list(batch_report.get("cases"))
    checks = {
        "schema_ok": batch_report.get("schema_version") == BATCH_SCHEMA_VERSION,
        "batch_preflight_input_paths_omitted": bool(input_meta.get("input_paths_omitted")),
        "batch_preflight_input_filenames_omitted": bool(input_meta.get("input_filenames_omitted")),
        "batch_preflight_manifest_path_omitted": bool(input_meta.get("manifest_path_omitted")),
        "batch_preflight_raw_pdfs_not_committed": bool(input_meta.get("raw_pdfs_not_committed")),
        "all_case_raw_reports_omitted": bool(cases) and all(bool(_as_dict(item).get("raw_report_omitted")) for item in cases),
        "privacy_note_present": bool(str(batch_report.get("privacy_note") or "").strip()),
    }
    checks["all_required_sentinels_present"] = all(checks.values())
    return checks


def _case_acceptance_rows(batch_report: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _as_list(batch_report.get("cases")):
        case = _as_dict(item)
        rows.append(
            {
                "case_index": _int(case.get("case_index")),
                "completed": bool(case.get("completed")),
                "pilot_ready": bool(case.get("pilot_ready")),
                "renal_ready": bool(case.get("renal_ready")),
                "runtime_smoke_passed": bool(case.get("runtime_smoke_passed")),
                "manual_context_used": bool(case.get("manual_context_used")),
                "preflight_error_count": _int(case.get("preflight_error_count")),
                "parse_error_count": _int(case.get("parse_error_count")),
                "blocking_reasons": _safe_case_blocking_reasons(case.get("blocking_reasons")),
            }
        )
    return rows


def _reason_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for item in cases:
        for reason in item.get("blocking_reasons") or []:
            counter[str(reason)] += 1
    return dict(sorted(counter.items()))


def _case_summary_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    counters: Counter[str] = Counter()
    for item in cases:
        counters["completed_cases"] += int(bool(item.get("completed")))
        counters["failed_cases"] += int(not bool(item.get("completed")))
        counters["pilot_ready_cases"] += int(bool(item.get("pilot_ready")))
        counters["renal_blocked_cases"] += int(bool(item.get("completed")) and not bool(item.get("renal_ready")))
        counters["manual_context_used_cases"] += int(bool(item.get("manual_context_used")))
        counters["runtime_smoke_passed_cases"] += int(bool(item.get("runtime_smoke_passed")))
        counters["preflight_error_cases"] += int(_int(item.get("preflight_error_count")) > 0)
        counters["parse_failed_cases"] += int(_int(item.get("parse_error_count")) > 0)
    return {
        "case_count": len(cases),
        **{key: int(counters.get(key, 0)) for key in sorted(counters)},
    }


def _summary_matches_cases(source_summary: dict[str, Any], computed_summary: dict[str, int]) -> bool:
    return all(_int(source_summary.get(key)) == value for key, value in computed_summary.items())


def _blocking_reasons(
    batch_report: dict[str, Any],
    checks: dict[str, Any],
    integrity_checks: dict[str, Any],
    summary: dict[str, int],
) -> list[str]:
    case_count = _int(summary.get("case_count"))
    completed_cases = _int(summary.get("completed_cases"))
    pilot_ready_cases = _int(summary.get("pilot_ready_cases"))
    runtime_smoke_passed_cases = _int(summary.get("runtime_smoke_passed_cases"))
    blocking: list[str] = []
    if not checks.get("schema_ok"):
        blocking.append("unexpected_batch_preflight_schema")
    if not checks.get("all_required_sentinels_present"):
        blocking.append("batch_artifact_sanitization_sentinels_missing")
    if not integrity_checks.get("source_summary_matches_case_rows"):
        blocking.append("batch_summary_case_rows_mismatch")
    if case_count <= 0:
        blocking.append("no_batch_cases")
    if _int(summary.get("failed_cases")) > 0:
        blocking.append("batch_cases_failed")
    if _int(summary.get("preflight_error_cases")) > 0:
        blocking.append("preflight_errors_present")
    if _int(summary.get("parse_failed_cases")) > 0:
        blocking.append("parse_failures_present")
    if completed_cases != case_count:
        blocking.append("not_all_cases_completed")
    if runtime_smoke_passed_cases != completed_cases:
        blocking.append("runtime_smoke_not_passed_for_all_completed_cases")
    if pilot_ready_cases != case_count:
        blocking.append("pilot_ready_not_satisfied_for_all_cases")
    if _int(summary.get("renal_blocked_cases")) > 0:
        blocking.append("renal_context_blocked_cases_present")
    if str(_as_dict(batch_report.get("runtime")).get("default_mode") or "") != "mock_llm_no_external_call":
        blocking.append("non_mock_runtime_mode")
    return sorted(set(blocking))


def build_acceptance_report(batch_report: dict[str, Any]) -> dict[str, Any]:
    checks = _sanitization_checks(batch_report)
    cases = _case_acceptance_rows(batch_report)
    summary = _case_summary_counts(cases)
    integrity_checks = {
        "source_summary_matches_case_rows": _summary_matches_cases(_as_dict(batch_report.get("summary")), summary),
    }
    blocking = _blocking_reasons(batch_report, checks, integrity_checks, summary)
    decision = "ready_for_pilot_smoke" if not blocking else "blocked"
    return {
        "schema_version": ACCEPTANCE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "sanitized_batch_preflight_json",
            "batch_preflight_path_omitted": True,
            "raw_pdfs_not_read": True,
            "raw_patient_facts_not_read": True,
            "db_not_used": True,
            "llm_not_called": True,
        },
        "criteria": {
            "criteria_version": CRITERIA_VERSION,
            "requires_expected_batch_schema": BATCH_SCHEMA_VERSION,
            "requires_sanitization_sentinels": True,
            "requires_all_cases_completed": True,
            "requires_no_preflight_errors": True,
            "requires_no_parse_failures": True,
            "requires_runtime_smoke_passed_for_all_completed_cases": True,
            "requires_all_cases_pilot_ready": True,
            "requires_mock_llm_batch_preflight": True,
            "requires_batch_summary_case_row_consistency": True,
        },
        "decision": {
            "can_enter_pilot_smoke": decision == "ready_for_pilot_smoke",
            "decision": decision,
            "blocking_reasons": blocking,
            "case_blocking_reason_counts": _reason_counts(cases),
        },
        "batch_summary": {
            "case_count": _int(summary.get("case_count")),
            "completed_cases": _int(summary.get("completed_cases")),
            "failed_cases": _int(summary.get("failed_cases")),
            "preflight_error_cases": _int(summary.get("preflight_error_cases")),
            "parse_failed_cases": _int(summary.get("parse_failed_cases")),
            "pilot_ready_cases": _int(summary.get("pilot_ready_cases")),
            "renal_blocked_cases": _int(summary.get("renal_blocked_cases")),
            "manual_context_used_cases": _int(summary.get("manual_context_used_cases")),
            "runtime_smoke_passed_cases": _int(summary.get("runtime_smoke_passed_cases")),
        },
        "sanitization_checks": checks,
        "artifact_integrity_checks": integrity_checks,
        "cases": cases,
        "scope_note": (
            "Pilot acceptance preflight only; reads sanitized batch output and does not claim clinical validation, "
            "production launch readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = _as_dict(report.get("decision"))
    summary = _as_dict(report.get("batch_summary"))
    checks = _as_dict(report.get("sanitization_checks"))
    integrity_checks = _as_dict(report.get("artifact_integrity_checks"))
    lines = [
        "# Medication Order Safety v0 Pilot Acceptance",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Can enter pilot smoke: `{bool(decision.get('can_enter_pilot_smoke'))}`",
        f"- Blocking reasons: `{json.dumps(decision.get('blocking_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Batch Summary",
        "",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Completed cases: `{summary.get('completed_cases')}`",
        f"- Failed cases: `{summary.get('failed_cases')}`",
        f"- Preflight error cases: `{summary.get('preflight_error_cases')}`",
        f"- Parse failed cases: `{summary.get('parse_failed_cases')}`",
        f"- Pilot ready cases: `{summary.get('pilot_ready_cases')}`",
        f"- Renal blocked cases: `{summary.get('renal_blocked_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Runtime smoke passed cases: `{summary.get('runtime_smoke_passed_cases')}`",
        "",
        "## Sanitization",
        "",
        f"- Required sentinels present: `{bool(checks.get('all_required_sentinels_present'))}`",
        f"- Input paths omitted: `{bool(checks.get('batch_preflight_input_paths_omitted'))}`",
        f"- Input filenames omitted: `{bool(checks.get('batch_preflight_input_filenames_omitted'))}`",
        f"- Case raw reports omitted: `{bool(checks.get('all_case_raw_reports_omitted'))}`",
        f"- Batch summary matches case rows: `{bool(integrity_checks.get('source_summary_matches_case_rows'))}`",
        "",
        "## Case Matrix",
        "",
        "| Case | Completed | Pilot ready | Renal ready | Runtime smoke | Manual context | Preflight errors | Parse errors | Blocking reasons |",
        "| ---: | :---: | :---: | :---: | :---: | :---: | ---: | ---: | --- |",
    ]
    for item in _as_list(report.get("cases")):
        case = _as_dict(item)
        lines.append(
            f"| {_int(case.get('case_index'))} "
            f"| `{bool(case.get('completed'))}` "
            f"| `{bool(case.get('pilot_ready'))}` "
            f"| `{bool(case.get('renal_ready'))}` "
            f"| `{bool(case.get('runtime_smoke_passed'))}` "
            f"| `{bool(case.get('manual_context_used'))}` "
            f"| {_int(case.get('preflight_error_count'))} "
            f"| {_int(case.get('parse_error_count'))} "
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
        "--batch-preflight-json",
        type=Path,
        required=True,
        help="Sanitized batch preflight JSON artifact. The path is never emitted.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-pilot-acceptance-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    batch_report = load_batch_preflight(args.batch_preflight_json.expanduser().resolve(strict=False))
    report = build_acceptance_report(batch_report)
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
