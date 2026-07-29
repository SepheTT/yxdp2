from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json


def load_review_findings(
    conn: Any,
    review_run_id: str,
    *,
    include_superseded: bool = False,
) -> dict[str, Any]:
    """Load active case_skill_run rows, findings, and evidence for a review."""
    active_filter = "" if include_superseded else "AND is_active = TRUE"
    case_skill_runs = fetch_all(
        conn,
        f"""
        SELECT case_skill_run_id, review_run_id, skill_id, capability_type, status,
               sequence_no, attempt_no, is_active, superseded_by, started_at,
               completed_at, error_text, catalog_hash, execution_path
          FROM case_skill_run
         WHERE review_run_id = %s
           {active_filter}
         ORDER BY sequence_no ASC, attempt_no ASC, case_skill_run_id ASC
        """,
        (review_run_id,),
    )
    shaped_case_skill_runs = _attach_selected_skill_snapshot(
        conn,
        review_run_id,
        [dict(row) for row in case_skill_runs],
    )
    case_skill_run_ids = [row["case_skill_run_id"] for row in shaped_case_skill_runs]
    if not case_skill_run_ids:
        return {"case_skill_runs": shaped_case_skill_runs, "findings": [], "warnings": []}

    findings = fetch_all(
        conn,
        """
        SELECT finding_id, run_id, finding_type, risk_level, trigger_conditions_json,
               reasoning_path, recommendation, confidence_score, blocked,
               case_skill_run_id, capability_type, source, evidence_status,
               parent_finding_id, severity, title, payload_json, created_at
          FROM findings
         WHERE case_skill_run_id = ANY(%s)
           AND evidence_status <> 'blocked'
         ORDER BY case_skill_run_id,
                  source DESC,
                  CASE severity
                    WHEN 'critical' THEN 1
                    WHEN 'high'     THEN 2
                    WHEN 'medium'   THEN 3
                    WHEN 'low'      THEN 4
                    ELSE 99
                  END,
                  created_at ASC
        """,
        (case_skill_run_ids,),
    )
    evidence_by_finding = _fetch_evidence_for_findings(conn, [row["finding_id"] for row in findings])
    return {
        "case_skill_runs": shaped_case_skill_runs,
        "findings": [
            _shape_finding(row, evidence_by_finding.get(row["finding_id"], []))
            for row in findings
        ],
        "warnings": [],
    }


def _attach_selected_skill_snapshot(
    conn: Any,
    review_run_id: str,
    case_skill_runs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not case_skill_runs:
        return []
    row = fetch_one(
        conn,
        "SELECT selected_skills_json FROM review_runs WHERE run_id = %s",
        (review_run_id,),
    )
    snapshots = loads_json((row or {}).get("selected_skills_json"), [])
    if not isinstance(snapshots, list):
        snapshots = []
    by_skill_id = {
        str(item.get("skill_id")): item
        for item in snapshots
        if isinstance(item, dict) and item.get("skill_id")
    }
    for case_skill_run in case_skill_runs:
        snapshot = by_skill_id.get(str(case_skill_run.get("skill_id") or ""))
        if not isinstance(snapshot, dict):
            continue
        for key in ("skill_version_id", "version_label", "review_type"):
            if snapshot.get(key) is not None:
                case_skill_run[key] = snapshot.get(key)
    return case_skill_runs


def load_review_artifacts(
    conn: Any,
    review_run_id: str,
    *,
    include_superseded: bool = False,
) -> list[dict[str, Any]]:
    active_filter = "" if include_superseded else "AND csr.is_active = TRUE"
    rows = fetch_all(
        conn,
        f"""
        SELECT a.*
          FROM review_artifact a
          JOIN case_skill_run csr ON csr.case_skill_run_id = a.case_skill_run_id
         WHERE a.review_run_id = %s
           {active_filter}
         ORDER BY csr.sequence_no ASC, csr.attempt_no ASC, a.created_at ASC
        """,
        (review_run_id,),
    )
    shaped: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["content_json"] = loads_json(item.get("content_json"), item.get("content_json"))
        shaped.append(item)
    return shaped


def _fetch_evidence_for_findings(conn: Any, finding_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not finding_ids:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT ev.evidence_id, ev.finding_id, ev.doc_title, ev.doc_version,
               ev.page_no, ev.paragraph_id, ev.quote_text, ev.source_scope,
               ev.source_kind, ev.source_subkind, ev.source_id, ev.source_chunk_id,
               -- D11: carry the parse version so every downstream preview and
               -- A/B comparison resolves the version the finding was written
               -- against instead of whatever is active now.
               ev.source_parse_run_id,
               ev.chart_document_id, ev.chart_section_id, ev.kb_chunk_id,
               ev.anchor_owner_kind, ev.anchor_owner_id, ev.retrieval_score,
               ev.is_cross_domain, ev.provenance_json, ev.created_at,
               COALESCE(cd.normalized_title, sf.display_name, ev.doc_title) AS resolved_doc_title
          FROM evidence_links ev
          LEFT JOIN chart_document cd ON cd.chart_document_id = ev.chart_document_id
          LEFT JOIN source_file sf ON sf.source_file_id = ev.source_id
         WHERE ev.anchor_owner_kind = 'finding'
           AND ev.anchor_owner_id = ANY(%s)
         ORDER BY ev.finding_id, ev.page_no NULLS LAST, ev.created_at
        """,
        (finding_ids,),
    )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        shaped = dict(row)
        shaped["doc_title"] = shaped.get("resolved_doc_title") or shaped.get("doc_title")
        shaped.pop("resolved_doc_title", None)
        provenance = loads_json(shaped.get("provenance_json"), None)
        if isinstance(provenance, dict):
            shaped["provenance"] = provenance
        grouped[str(row["anchor_owner_id"])].append(shaped)
    return grouped


def _shape_finding(row: dict[str, Any], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    item = dict(row)
    item["trigger_conditions"] = loads_json(item.pop("trigger_conditions_json", None), [])
    item["payload"] = loads_json(item.pop("payload_json", None), {})
    item["evidence"] = evidence
    return item
