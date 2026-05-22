#!/usr/bin/env python3
"""Assess local real-case readiness for Medication Order Safety v0.

This runner is intentionally aggregate/sanitized. It accepts local
``patient_facts`` JSON exports or structured-facts row JSON and reports whether
the current facts are ready for the two pilot checkpoints, without emitting
patient identifiers, filenames, drug names, lab names, quotes, or raw values.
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

ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"
ORDER_STRICT_READY_STATUS = "ready_for_source_backed_issue_check"
ORDER_SUBSET_READY_STATUS = "ready_for_complete_source_backed_subset_issue_check"
INSUFFICIENT_STATUS = "insufficient_info_expected"
RENAL_READY_STATUS = "ready_for_source_backed_renal_check"

PHARMACY_MISSINGNESS_KEYS = {
    "missing_age",
    "missing_sex",
    "missing_weight",
    "missing_renal_function_lab",
    "missing_medication_order_core_fields",
}


from scripts.measure_pharmacy_l1_v0_proxy import (  # noqa: E402
    _case_flags,
    _is_renal_lab,
    _key_labs,
    _lab_has_value,
    _medication_orders,
    _missingness_keys,
    _order_has_dose,
    _order_has_frequency,
    _order_has_name,
    _order_has_route,
    _patient_basics,
    _patient_facts_from_row,
    _source_backed,
)
from scripts.medication_order_safety_preflight_context import (  # noqa: E402
    manual_renal_context,
    patient_facts_with_manual_weight,
    resolve_manual_weight_kg,
    validated_manual_weight_kg,
)


def _parse_patient_facts_value(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        parsed: list[dict[str, Any]] = []
        for item in value:
            parsed.extend(_parse_patient_facts_value(item))
        return parsed
    if not isinstance(value, dict):
        return []
    if isinstance(value.get("patient_facts"), dict):
        return [value["patient_facts"]]
    if isinstance(value.get("patient_facts_json"), str):
        patient_facts = _patient_facts_from_row(value)
        return [patient_facts] if patient_facts is not None else []
    return [value]


def load_patient_facts_files(paths: list[Path]) -> list[dict[str, Any]]:
    patient_facts: list[dict[str, Any]] = []
    for path in paths:
        value = json.loads(path.read_text(encoding="utf-8"))
        patient_facts.extend(_parse_patient_facts_value(value))
    return patient_facts


def _complete_source_backed_order_count(patient_facts: dict[str, Any]) -> int:
    _source, orders = _medication_orders(patient_facts)
    return sum(
        1
        for order in orders
        if _order_has_name(order)
        and _order_has_dose(order)
        and _order_has_frequency(order)
        and _order_has_route(order)
        and _source_backed(order)
    )


def _source_backed_renal_lab_count(patient_facts: dict[str, Any]) -> int:
    _source, labs = _key_labs(patient_facts)
    return sum(1 for lab in labs if _is_renal_lab(lab) and _lab_has_value(lab) and _source_backed(lab))


def assess_patient_facts(patient_facts: dict[str, Any], *, case_index: int) -> dict[str, Any]:
    order_source, orders = _medication_orders(patient_facts)
    lab_source, labs = _key_labs(patient_facts)
    source_mode = order_source if order_source == lab_source else "mixed_proxy"
    flags = _case_flags(patient_facts)
    basics = _patient_basics(patient_facts)
    missingness_keys = sorted(key for key in set(_missingness_keys(patient_facts)) if key in PHARMACY_MISSINGNESS_KEYS)
    complete_source_backed_orders = _complete_source_backed_order_count(patient_facts)
    source_backed_renal_labs = _source_backed_renal_lab_count(patient_facts)

    order_reasons: list[str] = []
    if not flags["has_source_backed_complete_order_core"]:
        order_reasons.append("missing_source_backed_complete_order_core")
    if "missing_medication_order_core_fields" in missingness_keys:
        order_reasons.append("missing_medication_order_core_fields")

    if not order_reasons:
        order_status = ORDER_STRICT_READY_STATUS
    elif complete_source_backed_orders > 0 and set(order_reasons).issubset({"missing_medication_order_core_fields"}):
        order_status = ORDER_SUBSET_READY_STATUS
    else:
        order_status = INSUFFICIENT_STATUS

    renal_reasons: list[str] = []
    if not flags["has_age"]:
        renal_reasons.append("missing_age")
    if not flags["has_sex"]:
        renal_reasons.append("missing_sex")
    if not flags["has_weight"]:
        renal_reasons.append("missing_weight")
    if not flags["has_source_backed_renal_lab"]:
        renal_reasons.append("missing_source_backed_renal_function_lab")
    for key in ("missing_age", "missing_sex", "missing_weight", "missing_renal_function_lab"):
        if key in missingness_keys and key not in renal_reasons:
            renal_reasons.append(key)

    return {
        "case_index": case_index,
        "source_mode": source_mode,
        "counts": {
            "medication_orders": len(orders),
            "key_labs": len(labs),
            "complete_source_backed_orders": complete_source_backed_orders,
            "source_backed_renal_labs": source_backed_renal_labs,
        },
        "coverage": flags,
        "missingness_keys": missingness_keys,
        "checkpoint_readiness": {
            ORDER_CP_ID: {
                "expected_status": order_status,
                "reasons": sorted(set(order_reasons)),
            },
            RENAL_CP_ID: {
                "expected_status": RENAL_READY_STATUS if not renal_reasons else INSUFFICIENT_STATUS,
                "reasons": sorted(set(renal_reasons)),
            },
        },
        "patient_basics_shape": {
            "age_present": flags["has_age"],
            "sex_present": flags["has_sex"],
            "weight_present": flags["has_weight"],
            "raw_values_omitted": True,
            "source_keys_present": sorted(key for key in ("age_years", "sex", "weight_kg") if key in basics),
        },
    }


def build_readiness_report(
    patient_facts_items: list[dict[str, Any]],
    *,
    manual_weight_kg: float | int | str | None = None,
) -> dict[str, Any]:
    manual_weight = validated_manual_weight_kg(manual_weight_kg)
    manual_context = manual_renal_context(manual_weight)
    effective_items = [patient_facts_with_manual_weight(patient_facts, manual_weight) for patient_facts in patient_facts_items]
    cases = [assess_patient_facts(patient_facts, case_index=idx + 1) for idx, patient_facts in enumerate(effective_items)]
    source_modes = Counter(str(item.get("source_mode") or "unknown") for item in cases)
    coverage_counts: Counter[str] = Counter()
    checkpoint_status_counts: dict[str, Counter[str]] = {ORDER_CP_ID: Counter(), RENAL_CP_ID: Counter()}
    reason_counts: dict[str, Counter[str]] = {ORDER_CP_ID: Counter(), RENAL_CP_ID: Counter()}

    for item in cases:
        for key, value in (item.get("coverage") or {}).items():
            if value:
                coverage_counts[str(key)] += 1
        for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID):
            checkpoint = (item.get("checkpoint_readiness") or {}).get(checkpoint_id) or {}
            status = str(checkpoint.get("expected_status") or "unknown")
            checkpoint_status_counts[checkpoint_id][status] += 1
            for reason in checkpoint.get("reasons") or []:
                reason_counts[checkpoint_id][str(reason)] += 1

    return {
        "schema_version": "medication_order_safety_real_case_readiness/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_count": len(cases),
        "source_modes": dict(sorted(source_modes.items())),
        "coverage": {
            key: {"cases": int(coverage_counts.get(key, 0)), "percent": _percent(coverage_counts.get(key, 0), len(cases))}
            for key in sorted(
                {
                    "has_medication_order_name",
                    "has_source_backed_medication_order",
                    "has_any_order_dose",
                    "has_any_order_frequency",
                    "has_any_order_route",
                    "has_complete_order_core",
                    "has_source_backed_complete_order_core",
                    "has_age",
                    "has_sex",
                    "has_weight",
                    "has_renal_lab",
                    "has_source_backed_renal_lab",
                }
            )
        },
        "checkpoint_status_counts": {
            key: dict(sorted(counter.items())) for key, counter in checkpoint_status_counts.items()
        },
        "checkpoint_reason_counts": {key: dict(sorted(counter.items())) for key, counter in reason_counts.items()},
        "cases": cases,
        "manual_renal_context": manual_context,
        "privacy_note": "Local readiness report only; patient identifiers, input filenames, drug names, lab names, quotes, and raw values are intentionally omitted.",
    }


def _percent(value: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(value * 100.0 / total, 2)


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Medication Order Safety v0 Real-Case Readiness",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Cases assessed: `{report.get('case_count')}`",
        f"- Source modes: `{json.dumps(report.get('source_modes') or {}, ensure_ascii=False)}`",
        f"- Manual renal weight provided: `{bool((report.get('manual_renal_context') or {}).get('manual_weight_provided'))}`",
        f"- Manual renal weight value omitted: `{bool((report.get('manual_renal_context') or {}).get('manual_weight_value_omitted'))}`",
        "",
        "## Checkpoint Status",
        "",
    ]
    for checkpoint_id, counts in (report.get("checkpoint_status_counts") or {}).items():
        lines.append(f"- `{checkpoint_id}`: `{json.dumps(counts, ensure_ascii=False)}`")
    lines.extend(["", "## Launch-Fact Coverage", "", "| Fact proxy | Cases | Percent |", "| --- | ---: | ---: |"])
    for key, value in sorted((report.get("coverage") or {}).items()):
        item = value if isinstance(value, dict) else {}
        lines.append(f"| `{key}` | {int(item.get('cases') or 0)} | {float(item.get('percent') or 0):.2f}% |")
    lines.extend(["", "## Readiness Reasons", ""])
    for checkpoint_id, counts in (report.get("checkpoint_reason_counts") or {}).items():
        lines.append(f"### `{checkpoint_id}`")
        if counts:
            for reason, count in sorted(counts.items()):
                lines.append(f"- `{reason}`: `{count}`")
        else:
            lines.append("- None.")
        lines.append("")
    lines.extend(["## Per-Case Sanitized Summary", ""])
    for item in report.get("cases") or []:
        statuses = {
            key: ((item.get("checkpoint_readiness") or {}).get(key) or {}).get("expected_status")
            for key in (ORDER_CP_ID, RENAL_CP_ID)
        }
        counts = item.get("counts") or {}
        lines.append(
            f"- Case `{item.get('case_index')}`: source_mode=`{item.get('source_mode')}`, "
            f"orders=`{counts.get('medication_orders')}`, key_labs=`{counts.get('key_labs')}`, "
            f"statuses=`{json.dumps(statuses, ensure_ascii=False)}`"
        )
    lines.extend(["", f"Privacy: {report.get('privacy_note')}"])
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
        "--patient-facts-json",
        action="append",
        type=Path,
        required=True,
        help="Local JSON file containing patient_facts, {patient_facts: ...}, {patient_facts_json: ...}, or a list of those.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-real-case-readiness-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument(
        "--manual-weight-kg",
        type=float,
        default=None,
        help="Explicit pilot-preflight weight input. The numeric value is used only in-memory and omitted from artifacts.",
    )
    parser.add_argument(
        "--manual-context-json",
        type=Path,
        default=None,
        help="Optional local sidecar JSON containing only manual_weight_kg. Values are used in-memory and omitted from artifacts.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    patient_facts = load_patient_facts_files(args.patient_facts_json)
    if not patient_facts:
        print("No valid patient_facts payloads were found in the provided JSON input.", file=sys.stderr)
        return 2
    manual_weight = resolve_manual_weight_kg(
        manual_weight_kg=args.manual_weight_kg,
        manual_context_json=args.manual_context_json,
    )
    report = build_readiness_report(patient_facts, manual_weight_kg=manual_weight)
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
