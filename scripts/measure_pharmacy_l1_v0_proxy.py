#!/usr/bin/env python3
"""Measure Pharmacy L1 v0 proxy coverage from structured case facts.

The report is aggregate-only on purpose. It does not emit patient identifiers,
drug names, lab names, quotes, filenames, or raw fact payloads.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

RENAL_LAB_TOKENS = (
    "scr",
    "egfr",
    "crcl",
    "creatinine",
    "cystatin",
    "bun",
    "肌酐",
    "肾小球",
    "内生肌酐",
    "尿素氮",
    "尿素",
    "胱抑素",
)

UNKNOWN_VALUES = {"", "unknown", "none", "null", "nan", "未见", "未知", "不详", "无"}
COVERAGE_KEYS = (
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
)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip()


def _has_value(value: Any) -> bool:
    text = _text(value).strip().lower()
    return text not in UNKNOWN_VALUES


def _source_backed(item: dict[str, Any]) -> bool:
    refs = item.get("source_refs")
    return isinstance(refs, list) and bool(refs)


def _percent(value: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(value * 100.0 / total, 2)


def _percentile(values: list[int], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * pct
    lower = int(pos)
    upper = min(lower + 1, len(ordered) - 1)
    weight = pos - lower
    return round(ordered[lower] * (1 - weight) + ordered[upper] * weight, 2)


def _count_stats(values: list[int]) -> dict[str, Any]:
    return {
        "total": int(sum(values)),
        "p50": _percentile(values, 0.50),
        "p95": _percentile(values, 0.95),
        "max": max(values) if values else 0,
    }


def _medication_orders(patient_facts: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    pharmacy_core = _as_dict(patient_facts.get("pharmacy_core"))
    orders = _as_list(pharmacy_core.get("medication_orders"))
    if orders:
        return "pharmacy_core", [_as_dict(item) for item in orders]

    proxy_orders: list[dict[str, Any]] = []
    for source_key in ("medications", "discharge_medications"):
        for item in _as_list(patient_facts.get(source_key)):
            med = _as_dict(item)
            proxy_orders.append(
                {
                    "raw_name": med.get("raw_name") or med.get("name") or med.get("drug") or med.get("medication"),
                    "dose_text": med.get("dose_text") or med.get("dose") or med.get("dosage"),
                    "dose_value": med.get("dose_value"),
                    "dose_unit": med.get("dose_unit"),
                    "frequency": med.get("frequency") or med.get("freq"),
                    "route": med.get("route"),
                    "source_refs": med.get("source_refs") or med.get("evidence") or [],
                }
            )
    return "legacy_proxy", proxy_orders


def _key_labs(patient_facts: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    pharmacy_core = _as_dict(patient_facts.get("pharmacy_core"))
    labs = _as_list(pharmacy_core.get("key_labs"))
    if labs:
        return "pharmacy_core", [_as_dict(item) for item in labs]

    proxy_labs: list[dict[str, Any]] = []
    for item in _as_list(patient_facts.get("lab_results")):
        lab = _as_dict(item)
        proxy_labs.append(
            {
                "name": lab.get("name") or lab.get("item") or lab.get("test_name"),
                "value": lab.get("value") or lab.get("result"),
                "unit": lab.get("unit"),
                "source_refs": lab.get("source_refs") or lab.get("evidence") or [],
            }
        )
    return "legacy_proxy", proxy_labs


def _patient_basics(patient_facts: dict[str, Any]) -> dict[str, Any]:
    pharmacy_core = _as_dict(patient_facts.get("pharmacy_core"))
    basics = _as_dict(pharmacy_core.get("patient_basics"))
    if basics:
        return basics
    return {
        "age_years": patient_facts.get("age_years") or patient_facts.get("age") or patient_facts.get("patient_age"),
        "sex": patient_facts.get("sex") or patient_facts.get("gender") or patient_facts.get("patient_sex"),
        "weight_kg": patient_facts.get("weight_kg") or patient_facts.get("weight"),
    }


def _missingness_keys(patient_facts: dict[str, Any]) -> list[str]:
    pharmacy_core = _as_dict(patient_facts.get("pharmacy_core"))
    keys: list[str] = []
    for item in _as_list(pharmacy_core.get("missingness")):
        if isinstance(item, dict):
            key = _text(item.get("key"))
        else:
            key = _text(item)
        if key:
            keys.append(key)
    return keys


def _lab_name(lab: dict[str, Any]) -> str:
    return _text(lab.get("name") or lab.get("item") or lab.get("test_name"))


def _is_renal_lab(lab: dict[str, Any]) -> bool:
    lowered = _lab_name(lab).lower()
    return any(token.lower() in lowered for token in RENAL_LAB_TOKENS)


def _lab_has_value(lab: dict[str, Any]) -> bool:
    return _has_value(lab.get("value")) or _has_value(lab.get("value_text")) or _has_value(lab.get("value_num"))


def _order_has_name(order: dict[str, Any]) -> bool:
    return _has_value(order.get("raw_name") or order.get("name"))


def _order_has_dose(order: dict[str, Any]) -> bool:
    return _has_value(order.get("dose_text")) or (
        _has_value(order.get("dose_value")) and _has_value(order.get("dose_unit"))
    )


def _order_has_frequency(order: dict[str, Any]) -> bool:
    return _has_value(order.get("frequency"))


def _order_has_route(order: dict[str, Any]) -> bool:
    return _has_value(order.get("route"))


def _case_flags(patient_facts: dict[str, Any]) -> dict[str, bool]:
    _order_source, orders = _medication_orders(patient_facts)
    _lab_source, labs = _key_labs(patient_facts)
    basics = _patient_basics(patient_facts)
    renal_labs = [lab for lab in labs if _is_renal_lab(lab)]
    complete_orders = [
        order
        for order in orders
        if _order_has_name(order)
        and _order_has_dose(order)
        and _order_has_frequency(order)
        and _order_has_route(order)
    ]

    sex_text = _text(basics.get("sex")).lower()
    return {
        "has_medication_order_name": any(_order_has_name(order) for order in orders),
        "has_source_backed_medication_order": any(_order_has_name(order) and _source_backed(order) for order in orders),
        "has_any_order_dose": any(_order_has_dose(order) for order in orders),
        "has_any_order_frequency": any(_order_has_frequency(order) for order in orders),
        "has_any_order_route": any(_order_has_route(order) for order in orders),
        "has_complete_order_core": bool(complete_orders),
        "has_source_backed_complete_order_core": any(_source_backed(order) for order in complete_orders),
        "has_age": _has_value(basics.get("age_years")),
        "has_sex": sex_text not in UNKNOWN_VALUES,
        "has_weight": _has_value(basics.get("weight_kg")),
        "has_renal_lab": any(_lab_has_value(lab) for lab in renal_labs),
        "has_source_backed_renal_lab": any(_lab_has_value(lab) and _source_backed(lab) for lab in renal_labs),
    }


def _patient_facts_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(row.get("patient_facts"), dict):
        return row["patient_facts"]
    raw = row.get("patient_facts_json")
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def measure_patient_facts_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    order_counts: list[int] = []
    lab_counts: list[int] = []
    coverage_counts: Counter[str] = Counter()
    coverage_counts_by_source: dict[str, Counter[str]] = defaultdict(Counter)
    missingness_counts: Counter[str] = Counter()
    source_modes: Counter[str] = Counter()
    parse_errors = 0
    total_orders = 0
    total_labs = 0
    orders_without_source_refs = 0
    labs_without_source_refs = 0

    for row in rows:
        patient_facts = _patient_facts_from_row(row)
        if patient_facts is None:
            parse_errors += 1
            continue

        order_source, orders = _medication_orders(patient_facts)
        lab_source, labs = _key_labs(patient_facts)
        source_mode = order_source if order_source == lab_source else "mixed_proxy"
        source_modes[source_mode] += 1

        order_counts.append(len(orders))
        lab_counts.append(len(labs))
        total_orders += len(orders)
        total_labs += len(labs)
        orders_without_source_refs += sum(1 for order in orders if not _source_backed(order))
        labs_without_source_refs += sum(1 for lab in labs if not _source_backed(lab))

        for key, present in _case_flags(patient_facts).items():
            if present:
                coverage_counts[key] += 1
                coverage_counts_by_source[source_mode][key] += 1
        missingness_counts.update(_missingness_keys(patient_facts))

    parsed_cases = len(rows) - parse_errors
    coverage = {
        key: {"cases": int(count), "percent": _percent(int(count), parsed_cases)}
        for key, count in sorted(coverage_counts.items())
    }
    for key in COVERAGE_KEYS:
        coverage.setdefault(key, {"cases": 0, "percent": 0.0})
    coverage_by_source = {}
    for mode, case_count in sorted(source_modes.items()):
        counter = coverage_counts_by_source.get(mode, Counter())
        coverage_by_source[mode] = {
            key: {"cases": int(counter.get(key, 0)), "percent": _percent(int(counter.get(key, 0)), int(case_count))}
            for key in COVERAGE_KEYS
        }

    return {
        "schema_version": "pharmacy_l1_v0_proxy_measurement/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cases_scanned": len(rows),
        "cases_parsed": parsed_cases,
        "patient_facts_parse_errors": parse_errors,
        "source_modes": dict(sorted(source_modes.items())),
        "medication_order_counts": _count_stats(order_counts),
        "key_lab_counts": _count_stats(lab_counts),
        "coverage": coverage,
        "coverage_by_source": coverage_by_source,
        "missingness_key_counts": dict(sorted(missingness_counts.items())),
        "evidence_summary": {
            "medication_orders_total": total_orders,
            "medication_orders_without_source_refs": orders_without_source_refs,
            "medication_orders_without_source_refs_percent": _percent(orders_without_source_refs, total_orders),
            "key_labs_total": total_labs,
            "key_labs_without_source_refs": labs_without_source_refs,
            "key_labs_without_source_refs_percent": _percent(labs_without_source_refs, total_labs),
        },
        "privacy_note": "Aggregate-only report; patient identifiers, drug names, lab names, quotes, filenames, and raw facts are intentionally omitted.",
    }


def render_markdown(measurement: dict[str, Any]) -> str:
    coverage = measurement.get("coverage") or {}
    coverage_by_source = measurement.get("coverage_by_source") or {}
    evidence = measurement.get("evidence_summary") or {}
    lines = [
        "# Pharmacy L1 v0 Proxy Measurement",
        "",
        f"- Generated at: `{measurement.get('generated_at')}`",
        f"- Cases scanned: `{measurement.get('cases_scanned')}`",
        f"- Cases parsed: `{measurement.get('cases_parsed')}`",
        f"- Parse errors: `{measurement.get('patient_facts_parse_errors')}`",
        f"- Source modes: `{json.dumps(measurement.get('source_modes') or {}, ensure_ascii=False)}`",
        "",
        "## Count Distribution",
        "",
        f"- Medication orders: `{json.dumps(measurement.get('medication_order_counts') or {}, ensure_ascii=False)}`",
        f"- Key labs: `{json.dumps(measurement.get('key_lab_counts') or {}, ensure_ascii=False)}`",
        "",
        "## Launch-Fact Proxy Coverage",
        "",
        "| Fact proxy | Cases | Percent |",
        "| --- | ---: | ---: |",
    ]
    for key in sorted(coverage):
        item = coverage[key] or {}
        lines.append(f"| `{key}` | {int(item.get('cases') or 0)} | {float(item.get('percent') or 0):.2f}% |")
    if coverage_by_source:
        lines.extend(["", "## Launch-Fact Proxy Coverage By Source Mode", ""])
        for mode, source_coverage in sorted(coverage_by_source.items()):
            lines.extend([f"### `{mode}`", "", "| Fact proxy | Cases | Percent |", "| --- | ---: | ---: |"])
            for key in sorted(source_coverage):
                item = source_coverage[key] or {}
                lines.append(f"| `{key}` | {int(item.get('cases') or 0)} | {float(item.get('percent') or 0):.2f}% |")
            lines.append("")
    lines.extend(
        [
            "",
            "## Evidence Summary",
            "",
            f"- Medication orders without `source_refs`: `{evidence.get('medication_orders_without_source_refs')}` / `{evidence.get('medication_orders_total')}` ({evidence.get('medication_orders_without_source_refs_percent')}%)",
            f"- Key labs without `source_refs`: `{evidence.get('key_labs_without_source_refs')}` / `{evidence.get('key_labs_total')}` ({evidence.get('key_labs_without_source_refs_percent')}%)",
            "",
            "## Missingness Keys",
            "",
        ]
    )
    missingness = measurement.get("missingness_key_counts") or {}
    if missingness:
        for key, count in sorted(missingness.items()):
            lines.append(f"- `{key}`: `{count}`")
    else:
        lines.append("- None observed.")
    lines.extend(["", f"Privacy: {measurement.get('privacy_note')}"])
    return "\n".join(lines) + "\n"


def fetch_patient_facts_rows(limit: int) -> list[dict[str, Any]]:
    from app.core.database import fetch_all, get_conn

    query = """
        SELECT patient_facts_json
        FROM case_structured_facts
        ORDER BY updated_at DESC
        LIMIT %s
    """
    with get_conn() as conn:
        return fetch_all(conn, query, (limit,))


def write_outputs(measurement: dict[str, Any], output_prefix: Path) -> tuple[Path, Path]:
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_prefix.with_suffix(".json")
    md_path = output_prefix.with_suffix(".md")
    json_path.write_text(json.dumps(measurement, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(measurement), encoding="utf-8")
    return json_path, md_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=250, help="Maximum structured-facts rows to scan.")
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/pharmacy-l1-v0-proxy-measurement-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the aggregate JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    rows = fetch_patient_facts_rows(max(1, int(args.limit)))
    measurement = measure_patient_facts_rows(rows)
    json_path, md_path = write_outputs(measurement, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(measurement, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {json_path.relative_to(REPO_ROOT)}")
        print(f"Wrote {md_path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
