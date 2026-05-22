#!/usr/bin/env python3
"""Build a sanitized pilot outcome matrix from batch preflight output.

This script reads only the sanitized batch preflight JSON artifact. It does not
read PDFs, patient facts, DB rows, LLM outputs, or runtime findings.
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
OUTCOME_SCHEMA_VERSION = "medication_order_safety_pilot_outcome_matrix/v1"
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"
ALLOWED_BLOCKING_REASONS = {
    "case_preflight_failed",
    "no_patient_facts_extracted",
    "order_core_checkpoint_not_ready",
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


def _checkpoint_readiness_kind(checkpoint_id: str, status: str) -> str:
    if checkpoint_id == ORDER_CP_ID:
        if status == "ready_for_source_backed_issue_check":
            return "source_backed_ready"
        if status == "ready_for_complete_source_backed_subset_issue_check":
            return "complete_source_backed_subset_ready"
    if checkpoint_id == RENAL_CP_ID and status == "ready_for_source_backed_renal_check":
        return "source_backed_ready"
    if status == "insufficient_info_expected":
        return "fail_closed_insufficient"
    if not status:
        return "missing_status_fail_closed"
    return "unrecognized_status_fail_closed"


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


def _case_rows(batch_report: dict[str, Any], *, sanitization_ok: bool) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _as_list(batch_report.get("cases")):
        case = _as_dict(item)
        checkpoint_summary = _as_dict(case.get("checkpoint_summary"))
        order_status = str(checkpoint_summary.get(ORDER_CP_ID) or "")
        renal_status = str(checkpoint_summary.get(RENAL_CP_ID) or "")
        blocking_reasons = _safe_reasons(case.get("blocking_reasons"), ALLOWED_BLOCKING_REASONS)
        non_blocking_reasons = _safe_reasons(case.get("non_blocking_reasons"), ALLOWED_NON_BLOCKING_REASONS)
        completed = bool(case.get("completed"))
        pilot_ready = bool(case.get("pilot_ready"))
        runtime_smoke_passed = bool(case.get("runtime_smoke_passed"))
        preflight_error_count = _int(case.get("preflight_error_count"))
        parse_error_count = _int(case.get("parse_error_count"))
        accepted = (
            sanitization_ok
            and completed
            and pilot_ready
            and runtime_smoke_passed
            and preflight_error_count == 0
            and parse_error_count == 0
            and not blocking_reasons
        )
        rows.append(
            {
                "case_index": _int(case.get("case_index")),
                "completed": completed,
                "accepted_for_pilot_smoke": accepted,
                "pilot_ready": pilot_ready,
                "runtime_smoke_passed": runtime_smoke_passed,
                "manual_context_used": bool(case.get("manual_context_used")),
                "preflight_error_count": preflight_error_count,
                "parse_error_count": parse_error_count,
                "checkpoint_status": {
                    ORDER_CP_ID: order_status,
                    RENAL_CP_ID: renal_status,
                },
                "checkpoint_readiness_kind": {
                    ORDER_CP_ID: _checkpoint_readiness_kind(ORDER_CP_ID, order_status),
                    RENAL_CP_ID: _checkpoint_readiness_kind(RENAL_CP_ID, renal_status),
                },
                "fail_closed": not accepted,
                "blocking_reasons": blocking_reasons,
                "non_blocking_reasons": non_blocking_reasons,
                "raw_report_omitted": True,
            }
        )
    return rows


def _summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    counters: Counter[str] = Counter()
    for item in rows:
        counters["completed_cases"] += int(bool(item.get("completed")))
        counters["accepted_for_pilot_smoke_cases"] += int(bool(item.get("accepted_for_pilot_smoke")))
        counters["pilot_ready_cases"] += int(bool(item.get("pilot_ready")))
        counters["runtime_smoke_passed_cases"] += int(bool(item.get("runtime_smoke_passed")))
        counters["manual_context_used_cases"] += int(bool(item.get("manual_context_used")))
        counters["fail_closed_cases"] += int(bool(item.get("fail_closed")))
        counters["preflight_error_cases"] += int(_int(item.get("preflight_error_count")) > 0)
        counters["parse_failed_cases"] += int(_int(item.get("parse_error_count")) > 0)
    return {
        "case_count": len(rows),
        **{key: int(counters.get(key, 0)) for key in sorted(counters)},
    }


def _checkpoint_status_counts(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {ORDER_CP_ID: Counter(), RENAL_CP_ID: Counter()}
    for item in rows:
        statuses = _as_dict(item.get("checkpoint_status"))
        for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID):
            status = str(statuses.get(checkpoint_id) or "missing_status")
            counts[checkpoint_id][status] += 1
    return {key: dict(sorted(counter.items())) for key, counter in counts.items()}


def _reason_counts(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for item in rows:
        for reason in item.get(key) or []:
            counter[str(reason)] += 1
    return dict(sorted(counter.items()))


def build_outcome_matrix(batch_report: dict[str, Any]) -> dict[str, Any]:
    checks = _sanitization_checks(batch_report)
    rows = _case_rows(batch_report, sanitization_ok=bool(checks.get("all_required_sentinels_present")))
    return {
        "schema_version": OUTCOME_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "sanitized_batch_preflight_json",
            "batch_preflight_path_omitted": True,
            "raw_pdfs_not_read": True,
            "raw_patient_facts_not_read": True,
            "db_not_used": True,
            "llm_not_called": True,
        },
        "summary": _summary(rows),
        "checkpoint_status_counts": _checkpoint_status_counts(rows),
        "blocking_reason_counts": _reason_counts(rows, "blocking_reasons"),
        "non_blocking_reason_counts": _reason_counts(rows, "non_blocking_reasons"),
        "sanitization_checks": checks,
        "cases": rows,
        "scope_note": (
            "Pilot outcome matrix only; derived from sanitized batch preflight output and does not claim "
            "clinical validation, production launch readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    summary = _as_dict(report.get("summary"))
    checks = _as_dict(report.get("sanitization_checks"))
    lines = [
        "# Medication Order Safety v0 Pilot Outcome Matrix",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Accepted for pilot smoke: `{summary.get('accepted_for_pilot_smoke_cases')}`",
        f"- Fail-closed cases: `{summary.get('fail_closed_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Required sanitization sentinels present: `{bool(checks.get('all_required_sentinels_present'))}`",
        "",
        "## Checkpoint Status Counts",
        "",
    ]
    for checkpoint_id, counts in (_as_dict(report.get("checkpoint_status_counts"))).items():
        lines.append(f"- `{checkpoint_id}`: `{json.dumps(counts, ensure_ascii=False)}`")
    lines.extend(
        [
            "",
            "## Case Matrix",
            "",
            "| Case | Accepted | Pilot ready | Runtime smoke | Manual context | Order checkpoint | Renal checkpoint | Blocking reasons |",
            "| ---: | :---: | :---: | :---: | :---: | --- | --- | --- |",
        ]
    )
    for item in _as_list(report.get("cases")):
        case = _as_dict(item)
        statuses = _as_dict(case.get("checkpoint_status"))
        lines.append(
            f"| {_int(case.get('case_index'))} "
            f"| `{bool(case.get('accepted_for_pilot_smoke'))}` "
            f"| `{bool(case.get('pilot_ready'))}` "
            f"| `{bool(case.get('runtime_smoke_passed'))}` "
            f"| `{bool(case.get('manual_context_used'))}` "
            f"| `{statuses.get(ORDER_CP_ID)}` "
            f"| `{statuses.get(RENAL_CP_ID)}` "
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
        default=f"tasks/medication-order-safety-pilot-outcome-matrix-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    batch_report = load_batch_preflight(args.batch_preflight_json.expanduser().resolve(strict=False))
    report = build_outcome_matrix(batch_report)
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
