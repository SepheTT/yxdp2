from __future__ import annotations

import uuid

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.graph.state import GraphState
from app.services.trace_view_service import PHASE1_TRACE_VERSION, build_review_run_trace_payload
from app.tools.write_audit import build_audit_payload
from app.services.llm_registry_service import get_config_version


def audit_persist(state: GraphState, conn) -> GraphState:
    report = state.get("report", {})
    findings = report.get("findings", [])

    evidence_count = sum(len(item.get("evidence", [])) for item in findings)
    link_rate = 0.0 if not findings else evidence_count / max(1, len(findings))
    insufficient_count = sum(1 for item in findings if item.get("finding_type") in ("insufficient_info", "insufficient"))
    evidence_breakdown = _evidence_status_breakdown(findings)

    payload = build_audit_payload(
        run_id=state["run_id"],
        report=report,
        trace=state.get("retrieval_trace", []),
        skill_versions=state.get("skill_version_bundle") or state.get("skill_versions_used", []),
        llm_events=state.get("llm_events", []),
    )
    config_version = state.get("llm_config_version")
    if config_version is None:
        row = fetch_one(
            conn,
            """
            SELECT config_version
            FROM llm_call_audit
            WHERE run_id = %s
            ORDER BY created_at ASC
            LIMIT 1
            """,
            (state["run_id"],),
        )
        config_version = row.get("config_version") if row else None
    if config_version is None:
        try:
            config_version = get_config_version(conn)
        except Exception:
            config_version = None

    execute(
        conn,
        """
        INSERT INTO audit_runs(
          audit_id, run_id, skill_version_bundle_json, kb_snapshot_id,
          model_name, model_version, prompt_hash, retrieval_trace_json,
          final_report_hash, insufficient_judgement_count, evidence_link_rate,
          error_type, evidence_status_breakdown_json, config_version, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            state["run_id"],
            dumps_json(payload["skill_version_bundle"]),
            payload["kb_snapshot_id"],
            payload["model_name"],
            payload["model_version"],
            payload["prompt_hash"],
            dumps_json(payload["retrieval_trace"]),
            payload["final_report_hash"],
            insufficient_count,
            link_rate,
            None,
            dumps_json(evidence_breakdown),
            config_version,
            utc_now_iso(),
        ),
    )

    review_trace = build_review_run_trace_payload(
        retrieval_trace=state.get("retrieval_trace", []),
        llm_events=state.get("llm_events", []),
        warnings=state.get("warnings", []),
        errors=state.get("errors", []),
        flags=state.get("flags", {}),
        skill_versions_used=state.get("skill_versions_used", []),
        unit_outcomes=state.get("unit_outcomes"),
        outcome_summary=state.get("outcome_summary"),
        runtime_diagnostics=state.get("runtime_diagnostics"),
    )
    if review_trace is not None:
        execute(
            conn,
            """
            UPDATE review_runs
            SET trace_json = %s, trace_version = %s
            WHERE run_id = %s
            """,
            (
                dumps_json(review_trace),
                PHASE1_TRACE_VERSION,
                state["run_id"],
            ),
        )

    return state


def _evidence_status_breakdown(findings: list[dict]) -> dict[str, int]:
    counts = {
        "anchored": 0,
        "needs_evidence": 0,
        "observation_unanchored": 0,
        "blocked": 0,
    }
    for item in findings:
        if item.get("blocked", False):
            counts["blocked"] += 1
        elif item.get("evidence"):
            counts["anchored"] += 1
        elif item.get("finding_type") in ("insufficient_info", "insufficient"):
            counts["needs_evidence"] += 1
        elif item.get("source") == "ai_observation" or item.get("observation_unanchored"):
            counts["observation_unanchored"] += 1
        else:
            counts["needs_evidence"] += 1
    return counts
