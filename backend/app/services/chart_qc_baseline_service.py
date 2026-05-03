from __future__ import annotations

from statistics import median
from typing import Any

from app.core.database import fetch_all
from app.services.skill_normalizer.llm_budget import aggregate_llm_budget_for_run


def _percentile(values: list[int], percentile: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    weight = rank - lower
    return int(round(ordered[lower] * (1 - weight) + ordered[upper] * weight))


def build_chart_qc_baseline_snapshot(
    conn,
    *,
    run_ids: list[str],
    shared_fixture_ids: list[str],
    fixture_hashes: dict[str, str],
    baseline_kind: str,
) -> dict[str, Any]:
    normalized_run_ids = [str(run_id).strip() for run_id in run_ids if str(run_id).strip()]
    if not normalized_run_ids:
        raise ValueError("baseline_requires_run_ids")
    normalized_fixture_ids = [
        str(fixture_id).strip()
        for fixture_id in shared_fixture_ids
        if str(fixture_id).strip()
    ]
    if len(normalized_fixture_ids) < 2:
        raise ValueError("baseline_requires_two_shared_fixture_ids")

    placeholders = ",".join(["%s"] * len(normalized_run_ids))
    rows = fetch_all(
        conn,
        f"""
        SELECT run_id, status, duration_ms, created_at, run_purpose, primary_skill_id
          FROM review_runs
         WHERE run_id IN ({placeholders})
         ORDER BY created_at, run_id
        """,
        tuple(normalized_run_ids),
    )
    rows_by_id = {str(row.get("run_id") or ""): row for row in rows}
    missing = [run_id for run_id in normalized_run_ids if run_id not in rows_by_id]
    if missing:
        raise ValueError(f"baseline_run_not_found:{','.join(missing)}")

    run_items: list[dict[str, Any]] = []
    durations: list[int] = []
    logical_calls: list[int] = []
    total_tokens: list[int] = []
    for run_id in normalized_run_ids:
        row = rows_by_id[run_id]
        duration_ms = int(row.get("duration_ms") or 0)
        budget = aggregate_llm_budget_for_run(conn, run_id=run_id)
        calls = int(budget.get("logical_call_count") or 0)
        tokens = int(budget.get("total_tokens") or 0)
        durations.append(duration_ms)
        logical_calls.append(calls)
        total_tokens.append(tokens)
        run_items.append(
            {
                "run_id": run_id,
                "status": row.get("status"),
                "run_purpose": row.get("run_purpose"),
                "primary_skill_id": row.get("primary_skill_id"),
                "duration_ms": duration_ms,
                "llm_logical_call_count": calls,
                "llm_total_tokens": tokens,
            }
        )

    return {
        "baseline_kind": baseline_kind,
        "run_count": len(run_items),
        "shared_fixture_ids": normalized_fixture_ids,
        "shared_fixture_hashes": {
            fixture_id: str(fixture_hashes.get(fixture_id) or "").strip()
            for fixture_id in normalized_fixture_ids
        },
        "metrics": {
            "duration_ms_p50": int(median(durations)),
            "duration_ms_p95": _percentile(durations, 0.95),
            "llm_logical_call_count_p50": int(median(logical_calls)),
            "llm_logical_call_count_p95": _percentile(logical_calls, 0.95),
            "llm_total_tokens_p50": int(median(total_tokens)),
            "llm_total_tokens_p95": _percentile(total_tokens, 0.95),
        },
        "runs": run_items,
    }


__all__ = ["build_chart_qc_baseline_snapshot"]
