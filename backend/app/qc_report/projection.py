from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any, Iterator

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.qc_report.models import ReportPayload, SHADOW_SCHEMA_VERSION


def project_shadow_report(payload: ReportPayload, conn) -> dict[str, Any]:
    review_run_id = str(payload.get("review_run_id") or "").strip()
    if not review_run_id:
        raise ValueError("ReportPayload.review_run_id is required")
    with _maybe_transaction(conn):
        _cleanup_shadow_rows(conn, review_run_id)
        qc_run_id = _upsert_qc_run(conn, payload)
        finding_ids = _insert_qc_findings(conn, payload, qc_run_id)
        evidence_ids = _insert_qc_evidence(conn, payload)
        target_ids = _insert_qc_targets(conn, payload)
        _upsert_manifest(conn, review_run_id, qc_run_id, finding_ids, evidence_ids)

    result = {
        "review_run_id": review_run_id,
        "qc_run_id": qc_run_id,
        "projected_finding_ids": finding_ids,
        "projected_evidence_ids": evidence_ids,
        "projected_target_ids": target_ids,
        "sidecar_path": None,
    }
    try:
        result["sidecar_path"] = _write_sidecar(payload, result)
    except OSError as exc:
        result.setdefault("warnings", []).append(
            {
                "kind": "compiler_shadow_sidecar_failure",
                "message": str(exc),
                "exception_type": type(exc).__name__,
            }
        )
    return result


def _cleanup_shadow_rows(conn, review_run_id: str) -> None:
    execute(
        conn,
        """
        DELETE FROM qc_evidence
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding WHERE review_run_id = %s
        )
        """,
        (review_run_id,),
    )
    execute(
        conn,
        """
        DELETE FROM qc_finding_targets
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding WHERE review_run_id = %s
        )
        """,
        (review_run_id,),
    )
    execute(conn, "DELETE FROM qc_finding WHERE review_run_id = %s", (review_run_id,))


def _upsert_qc_run(conn, payload: ReportPayload) -> str:
    review_run_id = str(payload.get("review_run_id") or "").strip()
    proposed_qc_run_id = str(payload.get("qc_run_id") or "").strip() or f"{review_run_id}::qc"
    source_file_id = _first_source_file_id(payload)
    rulebase_version = str(payload.get("catalog_hash") or payload.get("compiler_version") or "").strip()
    row = fetch_one(
        conn,
        """
        INSERT INTO qc_run(
          qc_run_id, review_run_id, source_file_id, run_type,
          schema_version, parser_version, rulebase_version,
          prompt_version, model_name, git_sha, branch, dirty_tree
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (qc_run_id) DO UPDATE SET
          source_file_id = COALESCE(EXCLUDED.source_file_id, qc_run.source_file_id),
          schema_version = EXCLUDED.schema_version,
          rulebase_version = EXCLUDED.rulebase_version,
          dirty_tree = EXCLUDED.dirty_tree
        RETURNING qc_run_id
        """,
        (
            proposed_qc_run_id,
            review_run_id,
            source_file_id,
            "full",
            SHADOW_SCHEMA_VERSION,
            None,
            rulebase_version,
            None,
            None,
            None,
            None,
            False,
        ),
    )
    return str((row or {}).get("qc_run_id") or proposed_qc_run_id)


def _insert_qc_findings(conn, payload: ReportPayload, qc_run_id: str) -> list[str]:
    now = utc_now_iso()
    ids: list[str] = []
    for row in payload.get("qc_findings") or []:
        qc_finding_id = str(row.get("qc_finding_id") or "").strip()
        if not qc_finding_id:
            continue
        ids.append(qc_finding_id)
        execute(
            conn,
            """
            INSERT INTO qc_finding(
              qc_finding_id, qc_run_id, review_run_id, qc_type,
              rule_id, rule_code, rule_name, rule_summary,
              subject_type, subject_ref, chart_document_id, chart_section_id,
              source_file_id, bundle_fingerprint, severity, status,
              verifier_status, suppressed_reason, finding_title, finding_detail,
              recommended_action, confidence, pre_suppress_finding_type,
              suppressed_original_reasoning_path, suppressed_original_conclusion,
              suppressed_original_recommendation, suppressed_by_rule_gate,
              finding_payload, created_at, updated_at
            ) VALUES (
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s,
              %s, %s,
              %s, %s,
              %s::jsonb, %s, %s
            )
            """,
            (
                qc_finding_id,
                qc_run_id,
                row.get("review_run_id"),
                row.get("qc_type"),
                row.get("rule_id"),
                row.get("rule_code"),
                row.get("rule_name"),
                row.get("rule_summary"),
                row.get("subject_type") or "document",
                row.get("subject_ref"),
                row.get("chart_document_id"),
                row.get("chart_section_id"),
                row.get("source_file_id"),
                row.get("bundle_fingerprint"),
                row.get("severity"),
                row.get("status"),
                row.get("verifier_status"),
                row.get("suppressed_reason"),
                row.get("finding_title"),
                row.get("finding_detail"),
                row.get("recommended_action"),
                row.get("confidence"),
                row.get("pre_suppress_finding_type"),
                row.get("suppressed_original_reasoning_path"),
                row.get("suppressed_original_conclusion"),
                row.get("suppressed_original_recommendation"),
                bool(row.get("suppressed_by_rule_gate")),
                _dumps(row.get("finding_payload") or row),
                now,
                now,
            ),
        )
    return ids


def _insert_qc_evidence(conn, payload: ReportPayload) -> list[str]:
    now = utc_now_iso()
    ids: list[str] = []
    for row in payload.get("qc_evidence") or []:
        qc_evidence_id = str(row.get("qc_evidence_id") or "").strip()
        if not qc_evidence_id:
            continue
        ids.append(qc_evidence_id)
        execute(
            conn,
            """
            INSERT INTO qc_evidence(
              qc_evidence_id, qc_finding_id, source_file_id,
              chart_document_id, chart_section_id, source_kind,
              source_id, source_chunk_id, source_parse_run_id, page_number, quote_text,
              evidence_payload, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            """,
            (
                qc_evidence_id,
                row.get("qc_finding_id"),
                row.get("source_file_id"),
                row.get("chart_document_id"),
                row.get("chart_section_id"),
                row.get("source_kind"),
                row.get("source_id"),
                row.get("source_chunk_id"),
                _qc_evidence_parse_run(row),
                row.get("page_number"),
                row.get("quote_text"),
                _dumps(_qc_evidence_payload(row.get("evidence_payload") or row, row)),
                now,
            ),
        )
    return ids


def _insert_qc_targets(conn, payload: ReportPayload) -> list[str]:
    now = utc_now_iso()
    ids: list[str] = []
    for row in payload.get("qc_finding_targets") or []:
        target_id = str(row.get("qc_finding_target_id") or "").strip()
        if not target_id:
            continue
        ids.append(target_id)
        execute(
            conn,
            """
            INSERT INTO qc_finding_targets(
              qc_finding_target_id, qc_finding_id, chart_document_id,
              chart_section_id, source_file_id, target_role,
              target_payload, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            """,
            (
                target_id,
                row.get("qc_finding_id"),
                row.get("chart_document_id"),
                row.get("chart_section_id"),
                row.get("source_file_id"),
                row.get("target_role") or "primary",
                _dumps(row.get("target_payload") or row),
                now,
            ),
        )
    return ids


def _upsert_manifest(
    conn,
    review_run_id: str,
    qc_run_id: str,
    finding_ids: list[str],
    evidence_ids: list[str],
) -> None:
    execute(
        conn,
        """
        INSERT INTO qc_projection_manifest(
          review_run_id, kind, last_qc_run_id,
          projected_finding_ids, projected_evidence_ids
        ) VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
        ON CONFLICT (review_run_id, kind) DO UPDATE SET
          last_qc_run_id = EXCLUDED.last_qc_run_id,
          projected_finding_ids = EXCLUDED.projected_finding_ids,
          projected_evidence_ids = EXCLUDED.projected_evidence_ids,
          projected_at = now()
        """,
        (
            review_run_id,
            "shadow",
            qc_run_id,
            _dumps(finding_ids),
            _dumps(evidence_ids),
        ),
    )


def _write_sidecar(payload: ReportPayload, result: dict[str, Any]) -> str:
    review_run_id = str(payload.get("review_run_id") or "").strip()
    path = _sidecar_path(review_run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    sidecar = {
        "compiler_version": payload.get("compiler_version"),
        "catalog_hash": payload.get("catalog_hash"),
        "review_run_id": review_run_id,
        "qc_run_id": result.get("qc_run_id"),
        "projected_finding_ids": result.get("projected_finding_ids") or [],
        "projected_evidence_ids": result.get("projected_evidence_ids") or [],
        "projected_target_ids": result.get("projected_target_ids") or [],
        "summary": payload.get("summary") or {},
        "coverage": payload.get("coverage") or {},
        "unknown_documents": payload.get("unknown_documents") or [],
        "warnings": payload.get("warnings") or [],
    }
    path.write_text(_dumps(sidecar, indent=2, sort_keys=True), encoding="utf-8")
    return str(path)


def _sidecar_path(review_run_id: str) -> Path:
    return get_settings().storage_root / "qc_compiler_shadow" / f"{review_run_id}.json"


def _first_source_file_id(payload: ReportPayload) -> str | None:
    for row in payload.get("qc_findings") or []:
        value = str(row.get("source_file_id") or "").strip()
        if value:
            return value
    return None


def _dumps(value: Any, *, indent: int | None = None, sort_keys: bool = False) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=indent, sort_keys=sort_keys)


@contextmanager
def _maybe_transaction(conn) -> Iterator[None]:
    transaction = getattr(conn, "transaction", None)
    if callable(transaction):
        with transaction():
            yield
    else:
        yield


def _qc_evidence_parse_run(evidence: dict) -> str | None:
    """D11: pin the parse version behind a qc_evidence row (None for non-KB)."""
    from app.services.evidence_version_anchor import anchored_values

    if not isinstance(evidence, dict):
        return None
    parse_run_id, _ = anchored_values(evidence)
    return parse_run_id


def _qc_evidence_payload(evidence: dict, source: dict | None = None) -> dict:
    """Mirror the version anchor into evidence_payload so previews stay exact."""
    from app.services.evidence_version_anchor import version_provenance

    if not isinstance(evidence, dict):
        return evidence
    anchor = version_provenance(source if isinstance(source, dict) else evidence)
    return {**evidence, **anchor} if anchor else evidence
