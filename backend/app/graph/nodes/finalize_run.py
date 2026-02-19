from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from app.core.database import dumps_json, execute, utc_now_iso
from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState


def finalize_run(state: GraphState, conn: sqlite3.Connection, started_at: datetime) -> GraphState:
    if state.get("flags", {}).get("blocked", False):
        status = "blocked"
    elif state.get("errors") and not state.get("report"):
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
        SET status = ?,
            final_outcome = ?,
            overall_risk_level = ?,
            overall_summary = ?,
            error_text = ?,
            ended_at = ?,
            duration_ms = ?
        WHERE run_id = ?
        """,
        (
            status,
            final_outcome,
            report.get("overall_risk_level"),
            report.get("overall_summary"),
            dumps_json(state.get("errors", [])) if state.get("errors") else None,
            utc_now_iso(),
            duration_ms,
            state["run_id"],
        ),
    )

    state["status"] = status
    state["final_outcome"] = final_outcome
    return state
