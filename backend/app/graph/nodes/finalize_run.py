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
    derived_views = state.get("derived_views") or {}
    derived_views_status = str(state.get("derived_views_status") or "").strip().lower()
    if derived_views_status not in {"skipped", "ready", "partial", "failed"}:
        derived_views_status = "ready" if derived_views else "skipped"
    derived_views_degraded = derived_views_status in {"partial", "failed"}
    manual_review_recommended = bool(state.get("manual_review_recommended")) or derived_views_status == "failed"
    if derived_views_degraded:
        report["degraded"] = True
    if manual_review_recommended:
        report["manual_review_recommended"] = True
    derived_views_notice = str(report.get("derived_views_notice") or "").strip() or None
    analysis_result = {
        "case_basic": state.get("case_basic") or {
            "case_id": state.get("case_id"),
            "case_version": state.get("case_version"),
        },
        "clinical_facts": state.get("clinical_decision_facts") or {},
        "findings": state.get("aggregated_findings") or state.get("findings") or [],
        "report": report,
        "derived_views_status": derived_views_status,
        "derived_views_notice": derived_views_notice,
        "degraded": derived_views_degraded,
        "manual_review_recommended": manual_review_recommended,
        "resource_summary": {
            "rule_asset_count": len(state.get("resolved_rule_assets") or []),
            "reference_doc_count": len((state.get("reference_scope") or {}).get("doc_ids") or []),
            "data_source_count": len(state.get("resolved_data_sources") or []),
            "derived_view_count": len(derived_views),
        },
    }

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
            result_schema_version = %s,
            analysis_result_json = %s,
            derived_views_json = %s,
            derived_views_status = %s,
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
            "case_platform_v1",
            dumps_json(analysis_result),
            dumps_json(derived_views) if derived_views else None,
            derived_views_status,
            utc_now_iso(),
            duration_ms,
            state["run_id"],
        ),
    )

    state["status"] = status
    state["final_outcome"] = final_outcome
    return state
