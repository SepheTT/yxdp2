#!/usr/bin/env python3
"""Run sanitized batch preflight for Medication Order Safety v0 pilot PDFs.

The manifest contains local input paths, but the output intentionally emits
only aggregate and per-case index/status fields. It never writes input paths,
input filenames, patient identifiers, drug names, lab names, quotes, raw text,
or raw measurement/order values.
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


MANIFEST_ALLOWED_KEYS = {"schema_version", "cases"}
CASE_ALLOWED_KEYS = {"case_pdf", "manual_context_json"}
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
MANUAL_CONTEXT_ALLOW = "allow_manual_context"
MANUAL_CONTEXT_SOURCE_ONLY = "source_backed_only"


def _load_manifest(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("--manifest must contain a JSON object")
    extra_keys = sorted(str(key) for key in value if str(key) not in MANIFEST_ALLOWED_KEYS)
    if extra_keys:
        raise ValueError("--manifest may only contain schema_version and cases")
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


def _resolve_local_path(value: Any, *, base_dir: Path) -> Path:
    path = Path(str(value or "")).expanduser()
    if path.is_absolute():
        return path
    return (base_dir / path).resolve(strict=False)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _safe_count_map(value: Any, *, allowed_keys: set[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, raw_count in _as_dict(value).items():
        count = _int(raw_count)
        if count > 0:
            safe_key = str(key) if str(key) in allowed_keys or str(key) == UNKNOWN_GAP_FIELD else UNKNOWN_GAP_FIELD
            counts[safe_key] = counts.get(safe_key, 0) + count
    return dict(sorted(counts.items()))


def _safe_source_weight_status(value: Any) -> str:
    status = str(value or "unknown")
    return status if status in SOURCE_WEIGHT_STATUS_KEYS else "unknown"


def _source_availability_summary(source_availability: Any) -> dict[str, Any]:
    source = _as_dict(source_availability)
    counts = _as_dict(source.get("counts"))
    safe_counts = {"line_count": _int(source.get("line_count"))}
    for key in SOURCE_AVAILABILITY_COUNT_KEYS - {"line_count"}:
        safe_counts[key] = _int(counts.get(key))
    return {
        "available": bool(source),
        "weight_source_status": _safe_source_weight_status(source.get("weight_source_status")),
        "counts": dict(sorted(safe_counts.items())),
        "source_text_omitted": True,
        "source_values_omitted": True,
        "source_line_examples_omitted": True,
    }


def _order_core_gap_summary(gap_drilldown: dict[str, Any]) -> dict[str, Any]:
    order_gap = _as_dict(gap_drilldown.get("order_core"))
    return {
        "orders_total": _int(order_gap.get("orders_total")),
        "complete_source_backed_orders": _int(order_gap.get("complete_source_backed_orders")),
        "incomplete_or_unsupported_orders": _int(order_gap.get("incomplete_or_unsupported_orders")),
        "missing_field_counts": _safe_count_map(
            order_gap.get("missing_field_counts"),
            allowed_keys=ORDER_CORE_GAP_COUNT_KEYS,
        ),
        "raw_order_details_omitted": True,
    }


def _renal_context_gap_summary(gap_drilldown: dict[str, Any]) -> dict[str, Any]:
    renal_gap = _as_dict(gap_drilldown.get("renal_context"))
    return {
        "source_backed_renal_labs": _int(renal_gap.get("source_backed_renal_labs")),
        "missing_field_counts": _safe_count_map(
            renal_gap.get("missing_field_counts"),
            allowed_keys=RENAL_CONTEXT_GAP_COUNT_KEYS,
        ),
        "raw_lab_details_omitted": True,
    }


def _case_summary(
    case_index: int,
    report: dict[str, Any],
    *,
    manual_context_declared: bool,
    manual_context_mode: str,
) -> dict[str, Any]:
    pilot_gate = report.get("pilot_gate") if isinstance(report.get("pilot_gate"), dict) else {}
    runtime_smoke = (
        report.get("real_case_runtime_smoke") if isinstance(report.get("real_case_runtime_smoke"), dict) else {}
    )
    extraction = report.get("extraction_summary") if isinstance(report.get("extraction_summary"), dict) else {}
    manual_context = report.get("manual_renal_context") if isinstance(report.get("manual_renal_context"), dict) else {}
    checkpoint_summary = (
        report.get("checkpoint_summary") if isinstance(report.get("checkpoint_summary"), dict) else {}
    )
    gap_drilldown = _as_dict(report.get("gap_drilldown"))
    return {
        "case_index": case_index,
        "completed": True,
        "pilot_ready": bool(pilot_gate.get("pilot_ready")),
        "order_strict_ready": bool(pilot_gate.get("order_strict_ready")),
        "order_subset_ready": bool(pilot_gate.get("order_subset_ready")),
        "renal_ready": bool(pilot_gate.get("renal_ready")),
        "manual_context_declared": bool(manual_context_declared),
        "manual_context_ignored": bool(manual_context_declared and manual_context_mode == MANUAL_CONTEXT_SOURCE_ONLY),
        "manual_context_used": bool(manual_context.get("manual_weight_provided")),
        "runtime_smoke_passed": bool(runtime_smoke.get("passed")),
        "preflight_error_count": 0,
        "parse_error_count": int(extraction.get("parse_error_count") or 0),
        "parse_warning_count": int(extraction.get("parse_warning_count") or 0),
        "checkpoint_summary": {
            ORDER_CP_ID: checkpoint_summary.get(ORDER_CP_ID),
            RENAL_CP_ID: checkpoint_summary.get(RENAL_CP_ID),
        },
        "source_availability": _source_availability_summary(report.get("source_availability")),
        "order_core_gap": _order_core_gap_summary(gap_drilldown),
        "renal_context_gap": _renal_context_gap_summary(gap_drilldown),
        "blocking_reasons": sorted(str(item) for item in (pilot_gate.get("blocking_reasons") or [])),
        "non_blocking_reasons": sorted(str(item) for item in (pilot_gate.get("non_blocking_reasons") or [])),
        "raw_report_omitted": True,
    }


def _failed_case_summary(
    case_index: int,
    exc: Exception,
    *,
    manual_context_declared: bool = False,
    manual_context_mode: str = MANUAL_CONTEXT_ALLOW,
) -> dict[str, Any]:
    return {
        "case_index": case_index,
        "completed": False,
        "pilot_ready": False,
        "order_strict_ready": False,
        "order_subset_ready": False,
        "renal_ready": False,
        "manual_context_declared": bool(manual_context_declared),
        "manual_context_ignored": bool(manual_context_declared and manual_context_mode == MANUAL_CONTEXT_SOURCE_ONLY),
        "manual_context_used": False,
        "runtime_smoke_passed": False,
        "preflight_error_count": 1,
        "parse_error_count": 0,
        "parse_warning_count": 0,
        "checkpoint_summary": {},
        "source_availability": _source_availability_summary({}),
        "order_core_gap": _order_core_gap_summary({}),
        "renal_context_gap": _renal_context_gap_summary({}),
        "blocking_reasons": ["case_preflight_failed"],
        "non_blocking_reasons": [],
        "error_type": type(exc).__name__,
        "error_message_omitted": True,
        "raw_report_omitted": True,
    }


def _summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    counters: Counter[str] = Counter()
    order_missing_field_counts: Counter[str] = Counter()
    renal_missing_field_counts: Counter[str] = Counter()
    order_gap_totals: Counter[str] = Counter()
    renal_gap_totals: Counter[str] = Counter()
    source_availability_totals: Counter[str] = Counter()
    weight_source_status_counts: Counter[str] = Counter()
    cases_with_source_availability = 0
    for item in cases:
        counters["completed_cases"] += int(bool(item.get("completed")))
        counters["failed_cases"] += int(not bool(item.get("completed")))
        counters["pilot_ready_cases"] += int(bool(item.get("pilot_ready")))
        counters["order_strict_ready_cases"] += int(bool(item.get("order_strict_ready")))
        counters["order_subset_ready_cases"] += int(bool(item.get("order_subset_ready")))
        counters["renal_ready_cases"] += int(bool(item.get("renal_ready")))
        counters["renal_blocked_cases"] += int(bool(item.get("completed")) and not bool(item.get("renal_ready")))
        counters["manual_context_declared_cases"] += int(bool(item.get("manual_context_declared")))
        counters["manual_context_ignored_cases"] += int(bool(item.get("manual_context_ignored")))
        counters["manual_context_used_cases"] += int(bool(item.get("manual_context_used")))
        counters["runtime_smoke_passed_cases"] += int(bool(item.get("runtime_smoke_passed")))
        counters["preflight_error_cases"] += int(int(item.get("preflight_error_count") or 0) > 0)
        counters["parse_failed_cases"] += int(int(item.get("parse_error_count") or 0) > 0)
        order_gap = _as_dict(item.get("order_core_gap"))
        renal_gap = _as_dict(item.get("renal_context_gap"))
        source_availability = _as_dict(item.get("source_availability"))
        if source_availability.get("available"):
            cases_with_source_availability += 1
        weight_source_status_counts[_safe_source_weight_status(source_availability.get("weight_source_status"))] += 1
        for key, count in _as_dict(source_availability.get("counts")).items():
            if key in SOURCE_AVAILABILITY_COUNT_KEYS:
                source_availability_totals[key] += _int(count)
        for key in ("orders_total", "complete_source_backed_orders", "incomplete_or_unsupported_orders"):
            order_gap_totals[key] += _int(order_gap.get(key))
        renal_gap_totals["source_backed_renal_labs"] += _int(renal_gap.get("source_backed_renal_labs"))
        order_missing_field_counts.update(
            _safe_count_map(order_gap.get("missing_field_counts"), allowed_keys=ORDER_CORE_GAP_COUNT_KEYS)
        )
        renal_missing_field_counts.update(
            _safe_count_map(renal_gap.get("missing_field_counts"), allowed_keys=RENAL_CONTEXT_GAP_COUNT_KEYS)
        )
    summary = {
        "case_count": len(cases),
        **{key: int(counters.get(key, 0)) for key in sorted(counters)},
    }
    summary["order_core_gap_totals"] = {
        "orders_total": int(order_gap_totals.get("orders_total", 0)),
        "complete_source_backed_orders": int(order_gap_totals.get("complete_source_backed_orders", 0)),
        "incomplete_or_unsupported_orders": int(order_gap_totals.get("incomplete_or_unsupported_orders", 0)),
        "missing_field_counts": dict(sorted(order_missing_field_counts.items())),
        "raw_order_details_omitted": True,
    }
    summary["renal_context_gap_totals"] = {
        "source_backed_renal_labs": int(renal_gap_totals.get("source_backed_renal_labs", 0)),
        "missing_field_counts": dict(sorted(renal_missing_field_counts.items())),
        "raw_lab_details_omitted": True,
    }
    summary["source_availability_totals"] = {
        "cases_with_source_availability": cases_with_source_availability,
        "weight_source_status_counts": dict(sorted(weight_source_status_counts.items())),
        "counts": dict(sorted((key, int(source_availability_totals.get(key, 0))) for key in SOURCE_AVAILABILITY_COUNT_KEYS)),
        "source_text_omitted": True,
        "source_values_omitted": True,
        "source_line_examples_omitted": True,
    }
    return summary


def build_batch_preflight_report(
    manifest: dict[str, Any],
    *,
    manifest_base_dir: Path,
    parse_strategy: str,
    allow_external_llm: bool,
    manual_context_mode: str = MANUAL_CONTEXT_ALLOW,
) -> dict[str, Any]:
    if manual_context_mode not in {MANUAL_CONTEXT_ALLOW, MANUAL_CONTEXT_SOURCE_ONLY}:
        raise ValueError("manual_context_mode must be allow_manual_context or source_backed_only")
    cases: list[dict[str, Any]] = []
    for index, item in enumerate(manifest.get("cases") or [], start=1):
        manual_context_json = item.get("manual_context_json")
        manual_context_declared = manual_context_json is not None
        try:
            case_pdf = _resolve_local_path(item.get("case_pdf"), base_dir=manifest_base_dir)
            manual_context_path = None
            manual_weight = None
            if manual_context_mode == MANUAL_CONTEXT_ALLOW:
                manual_context_path = (
                    _resolve_local_path(manual_context_json, base_dir=manifest_base_dir)
                    if manual_context_json is not None
                    else None
                )
                manual_weight = resolve_manual_weight_kg(manual_context_json=manual_context_path)
            report = run_pdf_closure(
                case_pdf,
                upload_filename=f"medication-order-safety-batch-case-{index}.pdf",
                parse_strategy=parse_strategy,
                allow_external_llm=allow_external_llm,
                manual_weight_kg=manual_weight,
            )
            cases.append(
                _case_summary(
                    index,
                    report,
                    manual_context_declared=manual_context_declared,
                    manual_context_mode=manual_context_mode,
                )
            )
        except Exception as exc:  # Keep batch artifact sanitized and fail-closed per case.
            cases.append(
                _failed_case_summary(
                    index,
                    exc,
                    manual_context_declared=manual_context_declared,
                    manual_context_mode=manual_context_mode,
                )
            )
    summary = _summary(cases)
    return {
        "schema_version": "medication_order_safety_batch_preflight/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "manifest_path_omitted": True,
            "input_paths_omitted": True,
            "input_filenames_omitted": True,
            "raw_pdfs_not_committed": True,
            "case_count_requested": len(manifest.get("cases") or []),
        },
        "runtime": {
            "parse_strategy": parse_strategy,
            "external_llm_allowed": bool(allow_external_llm),
            "default_mode": "mock_llm_no_external_call" if not allow_external_llm else "external_llm_allowed_by_user",
            "manual_context_mode": manual_context_mode,
        },
        "summary": summary,
        "cases": cases,
        "scope_note": (
            "Batch pilot preflight only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, "
            "PPI full review, DDI review, or clinical validation claim."
        ),
        "privacy_note": (
            "Output intentionally omits manifest paths, input filenames, patient identifiers, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    order_gap = _as_dict(summary.get("order_core_gap_totals"))
    renal_gap = _as_dict(summary.get("renal_context_gap_totals"))
    source_availability = _as_dict(summary.get("source_availability_totals"))
    lines = [
        "# Medication Order Safety v0 Batch Preflight",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Default mode: `{(report.get('runtime') or {}).get('default_mode')}`",
        f"- Cases: `{summary.get('case_count')}`",
        f"- Completed cases: `{summary.get('completed_cases')}`",
        f"- Failed cases: `{summary.get('failed_cases')}`",
        f"- Preflight error cases: `{summary.get('preflight_error_cases')}`",
        f"- Parse failed cases: `{summary.get('parse_failed_cases')}`",
        f"- Pilot ready cases: `{summary.get('pilot_ready_cases')}`",
        f"- Order subset ready cases: `{summary.get('order_subset_ready_cases')}`",
        f"- Renal blocked cases: `{summary.get('renal_blocked_cases')}`",
        f"- Manual context declared cases: `{summary.get('manual_context_declared_cases')}`",
        f"- Manual context ignored cases: `{summary.get('manual_context_ignored_cases')}`",
        f"- Manual context used cases: `{summary.get('manual_context_used_cases')}`",
        f"- Runtime smoke passed cases: `{summary.get('runtime_smoke_passed_cases')}`",
        f"- Complete source-backed orders: `{order_gap.get('complete_source_backed_orders')}`",
        f"- Incomplete or unsupported orders: `{order_gap.get('incomplete_or_unsupported_orders')}`",
        f"- Source-backed renal labs: `{renal_gap.get('source_backed_renal_labs')}`",
        f"- Source availability cases: `{source_availability.get('cases_with_source_availability')}`",
        f"- Weight source status counts: `{json.dumps(source_availability.get('weight_source_status_counts') or {}, ensure_ascii=False)}`",
        "",
        "## Readiness Matrix",
        "",
        "| Case | Completed | Pilot ready | Order strict | Order subset | Renal ready | Manual declared | Manual ignored | Manual used | Runtime smoke | Blocking reasons |",
        "| ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |",
    ]
    for item in report.get("cases") or []:
        lines.append(
            f"| {int(item.get('case_index') or 0)} "
            f"| `{bool(item.get('completed'))}` "
            f"| `{bool(item.get('pilot_ready'))}` "
            f"| `{bool(item.get('order_strict_ready'))}` "
            f"| `{bool(item.get('order_subset_ready'))}` "
            f"| `{bool(item.get('renal_ready'))}` "
            f"| `{bool(item.get('manual_context_declared'))}` "
            f"| `{bool(item.get('manual_context_ignored'))}` "
            f"| `{bool(item.get('manual_context_used'))}` "
            f"| `{bool(item.get('runtime_smoke_passed'))}` "
            f"| `{json.dumps(item.get('blocking_reasons') or [], ensure_ascii=False)}` |"
        )
    lines.extend(
        [
            "",
            "## Scope",
            "",
            str(report.get("scope_note") or ""),
            "",
            f"Privacy: {report.get('privacy_note')}",
        ]
    )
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
        default=f"tasks/medication-order-safety-batch-preflight-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest_path = args.manifest.expanduser().resolve(strict=False)
    manifest = _load_manifest(manifest_path)
    report = build_batch_preflight_report(
        manifest,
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
