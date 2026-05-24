#!/usr/bin/env python3
"""Run sanitized pilot smoke only for accepted Medication Order Safety candidates.

The local manifest contains PDF paths, but the output intentionally emits only
case indexes, counts, predefined statuses, and omitted sentinels. It never writes
input paths, filenames, patient identifiers, drug names, lab names, quotes, raw
text, or raw measurement/order values.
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
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from scripts.medication_order_safety_preflight_context import resolve_manual_weight_kg  # noqa: E402
from scripts.medication_order_safety_real_case_closure import run_pdf_closure  # noqa: E402
from scripts.medication_order_safety_real_case_readiness import ORDER_CP_ID, RENAL_CP_ID  # noqa: E402


MANIFEST_SCHEMA_VERSION = "medication_order_safety_batch_preflight_manifest/v1"
OPERATIONS_SCHEMA_VERSION = "medication_order_safety_pilot_operations_pack/v1"
CANDIDATE_SMOKE_SCHEMA_VERSION = "medication_order_safety_pilot_candidate_smoke/v1"
MANIFEST_ALLOWED_KEYS = {"schema_version", "cases"}
CASE_ALLOWED_KEYS = {"case_pdf", "manual_context_json"}
MANUAL_CONTEXT_ALLOW = "allow_manual_context"
MANUAL_CONTEXT_SOURCE_ONLY = "source_backed_only"
ALLOWED_BLOCKING_REASONS = {
    "case_preflight_failed",
    "candidate_smoke_failed",
    "no_patient_facts_extracted",
    "operations_pack_not_candidate_runnable",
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


def _load_manifest(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("--manifest must contain a JSON object")
    extra_keys = sorted(str(key) for key in value if str(key) not in MANIFEST_ALLOWED_KEYS)
    if extra_keys:
        raise ValueError("--manifest may only contain schema_version and cases")
    if value.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ValueError("--manifest has unexpected schema_version")
    cases = value.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("--manifest must contain a non-empty cases list")
    for index, item in enumerate(cases, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"manifest case {index} must be a JSON object")
        extra_case_keys = sorted(str(key) for key in item if str(key) not in CASE_ALLOWED_KEYS)
        if extra_case_keys:
            raise ValueError("manifest cases may only contain case_pdf and manual_context_json")
        if not str(item.get("case_pdf") or "").strip():
            raise ValueError(f"manifest case {index} is missing case_pdf")
    return value


def _load_operations_pack(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("--pilot-operations-pack-json must contain a JSON object")
    return value


def _resolve_local_path(value: Any, *, base_dir: Path) -> Path:
    path = Path(str(value or "")).expanduser()
    if path.is_absolute():
        return path
    return (base_dir / path).resolve(strict=False)


def _accepted_candidate_indexes(operations_pack: dict[str, Any]) -> list[int]:
    values = _as_list(_as_dict(operations_pack.get("case_indexes")).get("accepted_for_pilot_smoke"))
    return sorted({index for index in (_int(value) for value in values) if index > 0})


def _operations_allows_candidate_smoke(operations_pack: dict[str, Any]) -> bool:
    if operations_pack.get("schema_version") != OPERATIONS_SCHEMA_VERSION:
        return False
    decision = _as_dict(operations_pack.get("decision"))
    sanitization = _as_dict(operations_pack.get("sanitization_checks"))
    integrity = _as_dict(operations_pack.get("artifact_integrity_checks"))
    return (
        bool(decision.get("can_run_accepted_candidates"))
        and bool(sanitization.get("all_required_sentinels_present"))
        and bool(integrity.get("all_integrity_checks_passed"))
    )


def _summarize_closure_report(
    case_index: int,
    report: dict[str, Any],
    *,
    manual_context_declared: bool,
    manual_context_mode: str,
) -> dict[str, Any]:
    pilot_gate = _as_dict(report.get("pilot_gate"))
    runtime_smoke = _as_dict(report.get("real_case_runtime_smoke"))
    extraction = _as_dict(report.get("extraction_summary"))
    manual_context = _as_dict(report.get("manual_renal_context"))
    checkpoint_summary = _as_dict(report.get("checkpoint_summary"))
    blocking_reasons = _safe_reasons(pilot_gate.get("blocking_reasons"), ALLOWED_BLOCKING_REASONS)
    runtime_passed = bool(runtime_smoke.get("passed"))
    pilot_ready = bool(pilot_gate.get("pilot_ready"))
    parse_errors = _int(extraction.get("parse_error_count"))
    passed = runtime_passed and pilot_ready and parse_errors == 0 and not blocking_reasons
    return {
        "case_index": case_index,
        "selected_for_candidate_smoke": True,
        "completed": True,
        "candidate_smoke_passed": passed,
        "pilot_ready": pilot_ready,
        "runtime_smoke_passed": runtime_passed,
        "manual_context_declared": bool(manual_context_declared),
        "manual_context_ignored": bool(manual_context_declared and manual_context_mode == MANUAL_CONTEXT_SOURCE_ONLY),
        "manual_context_used": bool(manual_context.get("manual_weight_provided")),
        "preflight_error_count": 0,
        "parse_error_count": parse_errors,
        "parse_warning_count": _int(extraction.get("parse_warning_count")),
        "checkpoint_summary": {
            ORDER_CP_ID: checkpoint_summary.get(ORDER_CP_ID),
            RENAL_CP_ID: checkpoint_summary.get(RENAL_CP_ID),
        },
        "blocking_reasons": blocking_reasons,
        "non_blocking_reasons": _safe_reasons(pilot_gate.get("non_blocking_reasons"), ALLOWED_NON_BLOCKING_REASONS),
        "raw_report_omitted": True,
    }


def _failed_candidate_summary(
    case_index: int,
    exc: Exception,
    *,
    manual_context_declared: bool = False,
    manual_context_mode: str = MANUAL_CONTEXT_ALLOW,
) -> dict[str, Any]:
    return {
        "case_index": case_index,
        "selected_for_candidate_smoke": True,
        "completed": False,
        "candidate_smoke_passed": False,
        "pilot_ready": False,
        "runtime_smoke_passed": False,
        "manual_context_declared": bool(manual_context_declared),
        "manual_context_ignored": bool(manual_context_declared and manual_context_mode == MANUAL_CONTEXT_SOURCE_ONLY),
        "manual_context_used": False,
        "preflight_error_count": 1,
        "parse_error_count": 0,
        "parse_warning_count": 0,
        "checkpoint_summary": {},
        "blocking_reasons": ["candidate_smoke_failed"],
        "non_blocking_reasons": [],
        "error_type": type(exc).__name__,
        "error_message_omitted": True,
        "raw_report_omitted": True,
    }


def _skipped_case_summary(case_index: int) -> dict[str, Any]:
    return {
        "case_index": case_index,
        "selected_for_candidate_smoke": False,
        "completed": False,
        "candidate_smoke_passed": False,
        "pilot_ready": False,
        "runtime_smoke_passed": False,
        "manual_context_declared": False,
        "manual_context_ignored": False,
        "manual_context_used": False,
        "preflight_error_count": 0,
        "parse_error_count": 0,
        "parse_warning_count": 0,
        "checkpoint_summary": {},
        "blocking_reasons": [],
        "non_blocking_reasons": [],
        "skipped_reason": "not_in_accepted_candidate_indexes",
        "raw_report_omitted": True,
    }


def _summary(cases: list[dict[str, Any]]) -> dict[str, int]:
    counters: Counter[str] = Counter()
    for item in cases:
        selected = bool(item.get("selected_for_candidate_smoke"))
        counters["selected_candidate_cases"] += int(selected)
        counters["skipped_cases"] += int(not selected)
        counters["completed_candidate_cases"] += int(selected and bool(item.get("completed")))
        counters["candidate_smoke_passed_cases"] += int(bool(item.get("candidate_smoke_passed")))
        counters["candidate_smoke_failed_cases"] += int(selected and not bool(item.get("candidate_smoke_passed")))
        counters["manual_context_declared_cases"] += int(selected and bool(item.get("manual_context_declared")))
        counters["manual_context_ignored_cases"] += int(selected and bool(item.get("manual_context_ignored")))
        counters["manual_context_used_cases"] += int(selected and bool(item.get("manual_context_used")))
        counters["runtime_smoke_passed_cases"] += int(selected and bool(item.get("runtime_smoke_passed")))
        counters["preflight_error_cases"] += int(selected and _int(item.get("preflight_error_count")) > 0)
        counters["parse_failed_cases"] += int(selected and _int(item.get("parse_error_count")) > 0)
    return {
        "manifest_case_count": len(cases),
        **{key: int(counters.get(key, 0)) for key in sorted(counters)},
    }


def _reason_counts(cases: list[dict[str, Any]], key: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for item in cases:
        if not bool(item.get("selected_for_candidate_smoke")):
            continue
        for reason in item.get(key) or []:
            counter[str(reason)] += 1
    return dict(sorted(counter.items()))


def build_candidate_smoke_report(
    manifest: dict[str, Any],
    operations_pack: dict[str, Any],
    *,
    manifest_base_dir: Path,
    parse_strategy: str,
    allow_external_llm: bool,
    manual_context_mode: str = MANUAL_CONTEXT_ALLOW,
) -> dict[str, Any]:
    if manual_context_mode not in {MANUAL_CONTEXT_ALLOW, MANUAL_CONTEXT_SOURCE_ONLY}:
        raise ValueError("manual_context_mode must be allow_manual_context or source_backed_only")
    operations_allows = _operations_allows_candidate_smoke(operations_pack)
    accepted_indexes = _accepted_candidate_indexes(operations_pack) if operations_allows else []
    cases: list[dict[str, Any]] = []
    manifest_cases = _as_list(manifest.get("cases"))
    for index, item in enumerate(manifest_cases, start=1):
        if index not in accepted_indexes:
            cases.append(_skipped_case_summary(index))
            continue
        try:
            case = _as_dict(item)
            case_pdf = _resolve_local_path(case.get("case_pdf"), base_dir=manifest_base_dir)
            manual_context_json = case.get("manual_context_json")
            manual_context_declared = manual_context_json is not None
            manual_context_path = None
            manual_weight = None
            if manual_context_mode == MANUAL_CONTEXT_ALLOW:
                manual_context_path = (
                    _resolve_local_path(manual_context_json, base_dir=manifest_base_dir)
                    if manual_context_json is not None
                    else None
                )
                manual_weight = resolve_manual_weight_kg(manual_context_json=manual_context_path)
            closure_report = run_pdf_closure(
                case_pdf,
                upload_filename=f"medication-order-safety-candidate-smoke-case-{index}.pdf",
                parse_strategy=parse_strategy,
                allow_external_llm=allow_external_llm,
                manual_weight_kg=manual_weight,
            )
            cases.append(
                _summarize_closure_report(
                    index,
                    closure_report,
                    manual_context_declared=manual_context_declared,
                    manual_context_mode=manual_context_mode,
                )
            )
        except Exception as exc:  # Keep output sanitized and fail-closed per candidate.
            cases.append(
                _failed_candidate_summary(
                    index,
                    exc,
                    manual_context_declared=manual_context_declared,
                    manual_context_mode=manual_context_mode,
                )
            )

    summary = _summary(cases)
    selected_count = _int(summary.get("selected_candidate_cases"))
    passed_count = _int(summary.get("candidate_smoke_passed_cases"))
    failed_count = _int(summary.get("candidate_smoke_failed_cases"))
    if not operations_allows:
        decision = "blocked_by_operations_pack"
        blocking_reasons = ["operations_pack_not_candidate_runnable"]
    elif selected_count == 0:
        decision = "no_accepted_candidates"
        blocking_reasons = ["operations_pack_not_candidate_runnable"]
    elif failed_count == 0 and passed_count == selected_count:
        decision = "candidate_smoke_passed"
        blocking_reasons = []
    else:
        decision = "candidate_smoke_failed"
        reason_counts = _reason_counts(cases, "blocking_reasons")
        blocking_reasons = sorted(reason_counts) if reason_counts else ["candidate_smoke_failed"]

    return {
        "schema_version": CANDIDATE_SMOKE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "local_manifest_plus_sanitized_operations_pack",
            "manifest_path_omitted": True,
            "operations_pack_path_omitted": True,
            "input_paths_omitted": True,
            "input_filenames_omitted": True,
            "raw_pdfs_not_committed": True,
            "raw_patient_facts_not_committed": True,
            "raw_reports_omitted": True,
        },
        "runtime": {
            "parse_strategy": parse_strategy,
            "external_llm_allowed": bool(allow_external_llm),
            "default_mode": "mock_llm_no_external_call" if not allow_external_llm else "external_llm_allowed_by_user",
            "manual_context_mode": manual_context_mode,
        },
        "decision": {
            "decision": decision,
            "all_selected_candidates_passed": decision == "candidate_smoke_passed",
            "blocking_reasons": blocking_reasons,
        },
        "summary": summary,
        "case_indexes": {
            "selected_for_candidate_smoke": accepted_indexes,
            "skipped_not_accepted": [
                _int(item.get("case_index")) for item in cases if not bool(item.get("selected_for_candidate_smoke"))
            ],
            "candidate_smoke_passed": [
                _int(item.get("case_index")) for item in cases if bool(item.get("candidate_smoke_passed"))
            ],
            "candidate_smoke_failed": [
                _int(item.get("case_index"))
                for item in cases
                if bool(item.get("selected_for_candidate_smoke")) and not bool(item.get("candidate_smoke_passed"))
            ],
        },
        "blocking_reason_counts": _reason_counts(cases, "blocking_reasons"),
        "non_blocking_reason_counts": _reason_counts(cases, "non_blocking_reasons"),
        "cases": cases,
        "scope_note": (
            "Candidate smoke only; runs accepted case indexes from the sanitized operations pack and keeps the "
            "batch-level acceptance decision unchanged. It does not claim clinical validation, production launch "
            "readiness, or deterministic clinical rule evaluation."
        ),
        "privacy_note": (
            "Output intentionally omits manifest paths, input filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = _as_dict(report.get("decision"))
    summary = _as_dict(report.get("summary"))
    indexes = _as_dict(report.get("case_indexes"))
    lines = [
        "# Medication Order Safety v0 Pilot Candidate Smoke",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- All selected candidates passed: `{bool(decision.get('all_selected_candidates_passed'))}`",
        f"- Blocking reasons: `{json.dumps(decision.get('blocking_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Candidate Summary",
        "",
        f"- Manifest cases: `{summary.get('manifest_case_count')}`",
        f"- Selected candidate cases: `{summary.get('selected_candidate_cases')}`",
        f"- Skipped cases: `{summary.get('skipped_cases')}`",
        f"- Candidate smoke passed cases: `{summary.get('candidate_smoke_passed_cases')}`",
        f"- Candidate smoke failed cases: `{summary.get('candidate_smoke_failed_cases')}`",
        f"- Manual context declared cases: `{summary.get('manual_context_declared_cases')}`",
        f"- Manual context ignored cases: `{summary.get('manual_context_ignored_cases')}`",
        f"- Selected case indexes: `{json.dumps(indexes.get('selected_for_candidate_smoke') or [])}`",
        f"- Skipped case indexes: `{json.dumps(indexes.get('skipped_not_accepted') or [])}`",
        "",
        "## Case Matrix",
        "",
        "| Case | Selected | Completed | Candidate passed | Pilot ready | Runtime smoke | Manual declared | Manual ignored | Manual used | Blocking reasons |",
        "| ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |",
    ]
    for item in _as_list(report.get("cases")):
        case = _as_dict(item)
        lines.append(
            f"| {_int(case.get('case_index'))} "
            f"| `{bool(case.get('selected_for_candidate_smoke'))}` "
            f"| `{bool(case.get('completed'))}` "
            f"| `{bool(case.get('candidate_smoke_passed'))}` "
            f"| `{bool(case.get('pilot_ready'))}` "
            f"| `{bool(case.get('runtime_smoke_passed'))}` "
            f"| `{bool(case.get('manual_context_declared'))}` "
            f"| `{bool(case.get('manual_context_ignored'))}` "
            f"| `{bool(case.get('manual_context_used'))}` "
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
    parser.add_argument("--manifest", type=Path, required=True, help="Local batch manifest. The path is never emitted.")
    parser.add_argument(
        "--pilot-operations-pack-json",
        type=Path,
        required=True,
        help="Sanitized pilot operations pack JSON artifact. The path is never emitted.",
    )
    parser.add_argument(
        "--parse-strategy",
        default="force_vlm_ocr",
        choices=["fast", "vlm_ocr", "force_vlm_ocr"],
        help="PDF parse strategy. Default force_vlm_ocr requires a configured OCR adapter; pass fast for offline pilots.",
    )
    parser.add_argument(
        "--allow-external-llm",
        action="store_true",
        help="Allow configured external LLM calls. Default keeps the closure runner in mock-LLM mode.",
    )
    parser.add_argument(
        "--source-backed-only",
        action="store_true",
        help="Ignore manifest manual-context sidecars and evaluate only source-backed PDF facts.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-pilot-candidate-smoke-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest_path = args.manifest.expanduser().resolve(strict=False)
    operations_path = args.pilot_operations_pack_json.expanduser().resolve(strict=False)
    manifest = _load_manifest(manifest_path)
    operations_pack = _load_operations_pack(operations_path)
    report = build_candidate_smoke_report(
        manifest,
        operations_pack,
        manifest_base_dir=manifest_path.parent,
        parse_strategy=str(args.parse_strategy or "force_vlm_ocr"),
        allow_external_llm=bool(args.allow_external_llm),
        manual_context_mode=MANUAL_CONTEXT_SOURCE_ONLY if args.source_backed_only else MANUAL_CONTEXT_ALLOW,
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
