from __future__ import annotations

from datetime import datetime, timezone

from app.core.database import dumps_json, execute, utc_now_iso
from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState


def finalize_run(state: GraphState, conn, started_at: datetime) -> GraphState:
    errors = state.get("errors") or []
    warnings = state.get("warnings") or []

    if state.get("flags", {}).get("blocked", False):
        status = "blocked"
    elif errors:
        status = "failed"
    else:
        status = "success"

    final_outcome = compute_final_outcome(state)
    report = state.get("report", {})
    ended_at = datetime.now(timezone.utc)
    duration_ms = int((ended_at - started_at).total_seconds() * 1000)

    execute(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            final_outcome = %s,
            overall_risk_level = %s,
            overall_summary = %s,
            error_text = %s,
            warning_text = %s,
            ended_at = %s,
            duration_ms = %s
        WHERE run_id = %s
        """,
        (
            status,
            final_outcome,
            report.get("overall_risk_level"),
            report.get("overall_summary"),
            dumps_json(errors) if errors else None,
            dumps_json(warnings) if warnings else None,
            utc_now_iso(),
            duration_ms,
            state["run_id"],
        ),
    )

    state["status"] = status
    state["final_outcome"] = final_outcome
    return state
