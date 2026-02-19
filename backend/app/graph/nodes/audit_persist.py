from __future__ import annotations

import sqlite3
import uuid

from app.core.database import dumps_json, execute, utc_now_iso
from app.graph.state import GraphState
from app.tools.write_audit import build_audit_payload


def audit_persist(state: GraphState, conn: sqlite3.Connection) -> GraphState:
    report = state.get("report", {})
    findings = report.get("findings", [])

    evidence_count = sum(len(item.get("evidence", [])) for item in findings)
    link_rate = 0.0 if not findings else evidence_count / max(1, len(findings))
    insufficient_count = sum(1 for item in findings if item.get("finding_type") == "insufficient_info")

    payload = build_audit_payload(
        run_id=state["run_id"],
        report=report,
        trace=state.get("retrieval_trace", []),
        skill_versions=state.get("skill_versions_used", []),
        llm_events=state.get("llm_events", []),
    )

    execute(
        conn,
        """
        INSERT INTO audit_runs(
          audit_id, run_id, skill_version_bundle_json, kb_snapshot_id,
          model_name, model_version, prompt_hash, retrieval_trace_json,
          final_report_hash, insufficient_judgement_count, evidence_link_rate,
          error_type, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            utc_now_iso(),
        ),
    )

    return state
