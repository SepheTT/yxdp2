from __future__ import annotations

import argparse
import json
from typing import Any

from app.core.database import get_conn
from app.services.review_service import get_review_detail


def _finding_type_counts(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in findings:
        key = str(item.get("finding_type") or "unknown")
        counts[key] = counts.get(key, 0) + 1
    return counts


def _legacy_fallback_count(warnings: list[dict[str, Any]]) -> int:
    return sum(1 for item in warnings if str(item.get("type") or "") == "legacy_fallback_used")


def _build_metrics(detail: dict[str, Any]) -> dict[str, Any]:
    findings = detail.get("findings") or []
    warnings = detail.get("warnings") or []
    return {
        "status": str(detail.get("status") or ""),
        "finding_count": len(findings),
        "finding_types": _finding_type_counts(findings),
        "skill_kb_citation_count": int(detail.get("skill_kb_citation_count") or 0),
        "case_record_citation_count": int(detail.get("case_record_citation_count") or 0),
        "citation_mix_ratio": float(detail.get("citation_mix_ratio") or 0.0),
        "legacy_fallback_used_count": _legacy_fallback_count(warnings),
        "warnings": warnings,
    }


def _evaluate_gate(
    metrics: dict[str, Any],
    *,
    min_findings: int,
    max_fallback: int,
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    if metrics["status"] != "success":
        failures.append(f"status={metrics['status']} (require success)")
    if int(metrics["finding_count"]) < min_findings:
        failures.append(f"finding_count={metrics['finding_count']} < {min_findings}")
    if int(metrics["skill_kb_citation_count"]) <= 0:
        failures.append("skill_kb_citation_count <= 0")
    if int(metrics["case_record_citation_count"]) <= 0:
        failures.append("case_record_citation_count <= 0")
    if int(metrics["legacy_fallback_used_count"]) > max_fallback:
        failures.append(
            f"legacy_fallback_used_count={metrics['legacy_fallback_used_count']} > {max_fallback}"
        )
    return (len(failures) == 0), failures


def _load_detail(run_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        detail = get_review_detail(conn, run_id)
    if not detail:
        raise ValueError(f"run_id not found: {run_id}")
    return detail


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate migration gate for a review run.")
    parser.add_argument("--run-id", required=True, help="Target run_id to evaluate.")
    parser.add_argument("--baseline-run-id", default="", help="Optional baseline run_id for comparison.")
    parser.add_argument("--min-findings", type=int, default=8, help="Minimum finding count threshold.")
    parser.add_argument("--max-fallback", type=int, default=0, help="Maximum allowed legacy_fallback_used warnings. Default 0: platform-preheated runs should never trigger legacy fallback.")
    args = parser.parse_args()

    detail = _load_detail(args.run_id)
    metrics = _build_metrics(detail)
    passed, failures = _evaluate_gate(metrics, min_findings=max(1, args.min_findings), max_fallback=max(0, args.max_fallback))

    output: dict[str, Any] = {
        "run_id": args.run_id,
        "gate_result": "PASS" if passed else "FAIL",
        "metrics": metrics,
        "failures": failures,
    }

    if args.baseline_run_id.strip():
        baseline_detail = _load_detail(args.baseline_run_id.strip())
        baseline_metrics = _build_metrics(baseline_detail)
        output["baseline_run_id"] = args.baseline_run_id.strip()
        output["baseline_metrics"] = baseline_metrics

    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
