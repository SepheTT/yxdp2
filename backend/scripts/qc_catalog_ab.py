#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.core.database import fetch_all, fetch_one, get_conn, loads_json  # noqa: E402


def _loads_json_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _shadow_sidecar_path(review_run_id: str) -> Path:
    return get_settings().storage_root / "qc_catalog_shadow" / f"{review_run_id}.json"


def _load_shadow_from_db(conn: Any, review_run_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        "SELECT derived_views_json FROM review_runs WHERE run_id = %s",
        (review_run_id,),
    )
    derived = loads_json((row or {}).get("derived_views_json"), {}) if row else {}
    if not isinstance(derived, dict):
        return None
    shadow = ((derived.get("chart_qc_review") or {}) if isinstance(derived.get("chart_qc_review"), dict) else {}).get(
        "catalog_shadow"
    )
    return shadow if isinstance(shadow, dict) else None


def load_shadow_payload(review_run_id: str, *, conn: Any | None = None) -> dict[str, Any] | None:
    sidecar = _loads_json_file(_shadow_sidecar_path(review_run_id))
    if sidecar is not None:
        return sidecar
    if conn is None:
        return None
    return _load_shadow_from_db(conn, review_run_id)


def _load_live_from_review_row(row: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str]:
    if not row:
        return [], "missing"
    aggregated = loads_json(row.get("aggregated_findings_json"), None)
    if isinstance(aggregated, list):
        return [item for item in aggregated if isinstance(item, dict)], "aggregated_findings_json"
    return [], "missing"


def load_live_findings(review_run_id: str, *, conn: Any | None = None) -> tuple[list[dict[str, Any]], str]:
    if conn is None:
        return [], "missing"
    row = fetch_one(
        conn,
        "SELECT aggregated_findings_json, analysis_result_json FROM review_runs WHERE run_id = %s",
        (review_run_id,),
    )
    findings, tier = _load_live_from_review_row(row)
    if tier != "missing":
        return findings, tier
    table_rows = fetch_all(
        conn,
        "SELECT * FROM findings WHERE run_id = %s ORDER BY created_at ASC",
        (review_run_id,),
    )
    if table_rows:
        return table_rows, "findings_table"
    analysis = loads_json((row or {}).get("analysis_result_json"), None)
    if isinstance(analysis, dict) and isinstance(analysis.get("findings"), list):
        return [item for item in analysis["findings"] if isinstance(item, dict)], "analysis_result_json"
    return findings, tier


def _first_text(*values: Any) -> str | None:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return None


def _iter_trigger_conditions(finding: dict[str, Any]) -> list[dict[str, Any]]:
    triggers = finding.get("trigger_conditions")
    if isinstance(triggers, dict):
        return [triggers]
    if isinstance(triggers, list):
        return [item for item in triggers if isinstance(item, dict)]
    triggers_json = finding.get("trigger_conditions_json")
    if isinstance(triggers_json, str):
        try:
            parsed = json.loads(triggers_json)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    return []


def _live_key(finding: dict[str, Any]) -> tuple[str, str, str, str] | None:
    trigger = _iter_trigger_conditions(finding)[0] if _iter_trigger_conditions(finding) else {}
    rule_code = _first_text(
        finding.get("rule_code"),
        finding.get("_checkpoint_id"),
        finding.get("checkpoint_id"),
        finding.get("rule_id"),
        trigger.get("rule_code"),
        trigger.get("checkpoint_id"),
        trigger.get("rule_id"),
    )
    qc_type = _first_text(finding.get("qc_type"), trigger.get("qc_type"), "unknown_qc")
    subject_type = _first_text(finding.get("subject_type"), trigger.get("subject_type"), "chart_document")
    subject_ref = _first_text(
        finding.get("subject_ref"),
        trigger.get("subject_ref"),
        finding.get("chart_document_id"),
        finding.get("_chart_document_id"),
        trigger.get("chart_document_id"),
        finding.get("source_file_id"),
        finding.get("_source_file_id"),
        trigger.get("source_file_id"),
    )
    if not rule_code or not qc_type or not subject_type or not subject_ref:
        return None
    return (rule_code, qc_type, subject_type, subject_ref)


def _shadow_key(item: dict[str, Any]) -> tuple[str, str, str, str] | None:
    rule_code = _first_text(item.get("rule_code"))
    qc_type = _first_text(item.get("qc_type"))
    subject_type = _first_text(item.get("subject_type"))
    subject_ref = _first_text(
        item.get("subject_ref"),
        item.get("chart_document_id"),
        item.get("source_file_id"),
    )
    if not rule_code or not qc_type or not subject_type or not subject_ref:
        return None
    return (rule_code, qc_type, subject_type, subject_ref)


def _jaccard(left: set[tuple[str, str, str, str]], right: set[tuple[str, str, str, str]]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    return len(left & right) / len(union) if union else 1.0


def build_diff_report(
    review_run_id: str,
    *,
    shadow_payload: dict[str, Any] | None,
    live_findings: list[dict[str, Any]],
    live_source_tier: str,
) -> dict[str, Any]:
    shadow_findings = []
    if isinstance(shadow_payload, dict) and isinstance(shadow_payload.get("shadow_findings"), list):
        shadow_findings = [item for item in shadow_payload["shadow_findings"] if isinstance(item, dict)]

    live_keys: set[tuple[str, str, str, str]] = set()
    shadow_keys: set[tuple[str, str, str, str]] = set()
    field_drift: list[dict[str, Any]] = []
    for idx, finding in enumerate(live_findings):
        key = _live_key(finding)
        if key is None:
            field_drift.append({"side": "live", "index": idx, "reason": "unmappable_key"})
        else:
            live_keys.add(key)
    for idx, item in enumerate(shadow_findings):
        key = _shadow_key(item)
        if key is None:
            field_drift.append({"side": "shadow", "index": idx, "reason": "unmappable_key"})
        else:
            shadow_keys.add(key)

    shadow_summary = shadow_payload.get("shadow_summary") if isinstance(shadow_payload, dict) else {}
    if not isinstance(shadow_summary, dict):
        shadow_summary = {}
    verdict_counts = Counter(str(item.get("shadow_verdict") or "unknown") for item in shadow_findings)
    return {
        "review_run_id": review_run_id,
        "catalog_version": (shadow_payload or {}).get("catalog_version") if isinstance(shadow_payload, dict) else None,
        "catalog_hash": (shadow_payload or {}).get("catalog_hash") if isinstance(shadow_payload, dict) else None,
        "live_count": len(live_findings),
        "shadow_count": len(shadow_findings),
        "row_count_delta": len(shadow_findings) - len(live_findings),
        "jaccard_rule_subject": _jaccard(live_keys, shadow_keys),
        "shadow_verdict_distribution": dict(sorted(verdict_counts.items())),
        "field_drift": field_drift,
        "suppressed_count": int(shadow_summary.get("suppressed_count") or 0),
        "unknown_subtype_count": int(shadow_summary.get("unknown_subtype_count") or 0),
        "blocked_count": int(shadow_summary.get("blocked_count") or 0),
        "live_source_tier": live_source_tier,
        "missing_shadow": shadow_payload is None,
        "warnings": list((shadow_payload or {}).get("warnings") or []) if isinstance(shadow_payload, dict) else [],
    }


def _write_report(report: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _stdout_summary(reports: list[dict[str, Any]]) -> None:
    if not reports:
        print("review_runs=0 status=no_runs_in_window jaccard=N/A")
        return
    avg_jaccard = sum(float(report.get("jaccard_rule_subject") or 0) for report in reports) / len(reports)
    print(
        "review_runs={count} row_count_delta={delta} jaccard={jaccard:.3f} "
        "suppressed_count={suppressed} unknown_subtype_count={unknown} blocked_count={blocked}".format(
            count=len(reports),
            delta=sum(int(report.get("row_count_delta") or 0) for report in reports),
            jaccard=avg_jaccard,
            suppressed=sum(int(report.get("suppressed_count") or 0) for report in reports),
            unknown=sum(int(report.get("unknown_subtype_count") or 0) for report in reports),
            blocked=sum(int(report.get("blocked_count") or 0) for report in reports),
        )
    )


def _run_one(review_run_id: str, *, conn: Any | None, output_path: Path) -> dict[str, Any]:
    shadow = load_shadow_payload(review_run_id, conn=conn)
    live, tier = load_live_findings(review_run_id, conn=conn)
    report = build_diff_report(
        review_run_id,
        shadow_payload=shadow,
        live_findings=live,
        live_source_tier=tier,
    )
    _write_report(report, output_path)
    return report


def _batch_run_ids(conn: Any, *, since: str, until: str | None) -> list[str]:
    if until:
        rows = fetch_all(
            conn,
            "SELECT run_id FROM review_runs WHERE created_at >= %s AND created_at < %s ORDER BY created_at ASC",
            (since, until),
        )
    else:
        rows = fetch_all(
            conn,
            "SELECT run_id FROM review_runs WHERE created_at >= %s ORDER BY created_at ASC",
            (since,),
        )
    return [str(row.get("run_id") or "") for row in rows if str(row.get("run_id") or "").strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chart QC catalog shadow A/B diff")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--review-run-id")
    group.add_argument("--since")
    parser.add_argument("--until")
    parser.add_argument("--output")
    parser.add_argument("--output-dir")
    args = parser.parse_args(argv)

    reports: list[dict[str, Any]] = []
    with get_conn() as conn:
        if args.review_run_id:
            default_path = get_settings().storage_root / "qc_catalog_shadow" / "ab_diff" / f"{args.review_run_id}.json"
            output_path = Path(args.output) if args.output else default_path
            reports.append(_run_one(args.review_run_id, conn=conn, output_path=output_path))
        else:
            output_dir = Path(args.output_dir) if args.output_dir else get_settings().storage_root / "qc_catalog_shadow" / "ab_diff"
            for review_run_id in _batch_run_ids(conn, since=args.since, until=args.until):
                reports.append(_run_one(review_run_id, conn=conn, output_path=output_dir / f"{review_run_id}.json"))

    _stdout_summary(reports)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
