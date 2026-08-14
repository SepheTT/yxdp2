"""Canonical document ingest: parse → Document IR → versioned projections → switch.

One worker entry point (`run_canonical_ingest`) implements the D9 order:

    stage local kb_chunks → stage PG (is_searchable=false) → stage Qdrant
    → stage graph (best effort) → exact-run + current-token verification
    → one PG transaction that flips projection_status/is_searchable/pointers

Nothing is deleted before the replacement is verified, every durable write is
fenced on the current lease `(owner_token, epoch)`, and Qdrant needs no
"activation flip" because ordinary readers resolve `active_parse_run_id` first
and filter on the exact run.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services import document_ingest_contract as contract
from app.services import document_ingest_request_service as requests
from app.services import document_ir_repository_service as ir_repo
from app.services.document_distillation_scope import canonical_hash
from app.services.document_retrieval_projection_service import (
    EmptyProjectionError,
    build_document_retrieval_projection,
    retrieval_payload,
)
from app.services.knowledge_ocr_policy_service import (
    cutover_allowed,
    resolve_parse_policy,
    structured_tables_trustworthy,
)

logger = logging.getLogger(__name__)

# Channels whose documents are canonical source parses (D12.1 判据 A).
CANONICAL_SOURCE_CHANNELS = frozenset(
    {"library_upload", "kb_upload", "system_kb_upload", "chat_upload"}
)
# Channels that may become canonical only through an explicit migration allowlist.
MIGRATION_ALLOWLIST_CHANNELS = frozenset(
    {"legacy", "kb_submission", "system_kb_repair", "document_distillation", "api"}
)
# Derived / seeded knowledge: permanently `run_id IS NULL`, never a fake parse run.
DERIVED_CHANNELS = frozenset(
    {"distillation", "manual_distillation", "seed", "codex_db_seed"}
)
# Blocked/transient producers that never enter canonical document ingest.
NON_CANONICAL_CHANNELS = frozenset(
    {
        "external_facade",
        "harness_stage1_demo",
        "user_uploaded_flowchart",
        "chat_artifact",
        "sentinel",
        "skill_md",
        "nl_authoring_dryrun_fixture",
    }
)

SUPPORTED_SOURCE_SUFFIXES = frozenset(
    {".pdf", ".docx", ".doc", ".md", ".markdown", ".txt", ".csv", ".tsv", ".xlsx", ".xls", ".html", ".htm"}
)


class CanonicalIngestError(Exception):
    def __init__(self, stage: str, code: str, detail: str = ""):
        self.stage = stage
        self.code = code
        self.detail = detail
        super().__init__(f"{stage}:{code}:{detail}")


def channel_is_canonical(source_channel: str | None, *, migration_allowlisted: bool = False) -> bool:
    channel = str(source_channel or "").strip().lower()
    if channel in CANONICAL_SOURCE_CHANNELS:
        return True
    if channel in MIGRATION_ALLOWLIST_CHANNELS:
        return bool(migration_allowlisted)
    return False


def channel_classification(source_channel: str | None) -> str:
    """Classify a persisted channel for Gate A reporting (D12.1 table)."""
    channel = str(source_channel or "").strip().lower()
    if channel in CANONICAL_SOURCE_CHANNELS:
        return "canonical_now"
    if channel in MIGRATION_ALLOWLIST_CHANNELS:
        return "canonical_if_allowlisted"
    if channel in DERIVED_CHANNELS:
        return "derived_legacy"
    if channel in NON_CANONICAL_CHANNELS:
        return "non_canonical"
    return "unknown"


# ── Inputs ───────────────────────────────────────────────────────────


def _load_document(conn: Any, doc_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT d.doc_id, d.doc_title, d.parse_strategy, d.source_channel, d.doc_type,
                  COALESCE(d.version_label,'uploaded') AS doc_version,
                  d.visibility_scope, d.owner_user_id, d.source_file_id,
                  d.active_parse_run_id, d.latest_parse_run_id, d.index_status,
                  f.storage_backend, f.storage_key, f.stored_path, f.folder_id,
                  f.file_sha256, f.original_name, f.lifecycle_status AS file_lifecycle
             FROM kb_documents d
             JOIN files f ON f.file_id = d.source_file_id
            WHERE d.doc_id = %s""",
        (doc_id,),
    )
    if not row:
        raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "document_or_file_missing", doc_id)
    if str(row.get("file_lifecycle") or "active") != "active":
        raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "source_file_not_active", doc_id)
    return dict(row)


def _source_path(document: dict[str, Any]) -> Path:
    path = require_local_path(document)
    if path.suffix.lower() not in SUPPORTED_SOURCE_SUFFIXES:
        raise CanonicalIngestError(
            contract.STAGE_PARSER_COMPLETED, "unsupported_source_type", path.suffix
        )
    return path


# ── Parse ────────────────────────────────────────────────────────────


def _parse_source(path: Path, *, effective_strategy: str, authorized: bool, trace: dict[str, Any]):
    from app.parsing.non_pdf_parser import parse_non_pdf_document
    from app.services.document_parse_orchestrator_service import (
        DocumentParseOrchestratorError,
        build_parse_plan,
        execute_parse_plan,
    )

    if path.suffix.lower() != ".pdf":
        parsed = parse_non_pdf_document(path)
        plan = build_parse_plan(
            source_path=path, requested_strategy="fast", ocr_transmission_authorized=authorized
        )
        metadata = dict(parsed.metadata or {})
        metadata["parse_plan"] = plan
        parsed.metadata = metadata
        return parsed, plan
    try:
        plan = build_parse_plan(
            source_path=path,
            requested_strategy=effective_strategy,
            ocr_transmission_authorized=authorized,
        )
        parsed = execute_parse_plan(source_path=path, plan=plan, trace_context=trace)
    except DocumentParseOrchestratorError as exc:
        raise CanonicalIngestError(contract.STAGE_PARSER_COMPLETED, str(exc), str(exc)) from exc
    return parsed, plan


def _document_ir_warning_codes(document_ir: dict[str, Any]) -> list[str]:
    """Project source-structure limitations into the ingest status surface."""
    return (
        [contract.WARNING_FIGURE_STRUCTURE_UNVERIFIED]
        if any(isinstance(figure, dict) for figure in document_ir.get("figures") or [])
        else []
    )


def _build_ir_bundle(
    *,
    conn: Any,
    source_path: Path,
    document: dict[str, Any],
    parse_run_id: str,
    parsed: Any,
    parse_plan: dict[str, Any],
    parse_policy_snapshot: dict[str, Any],
    created_by: str,
) -> dict[str, Any]:
    from app.services import document_distillation_ir_service as ir_engine
    from app.services import document_distillation_scope as scope_engine
    from app.services.document_distillation_pipeline import build_source_packet
    from app.services.document_source_coverage_service import build_source_coverage_ledger
    from app.services.document_visual_structure_service import prepare_document_ir_visual_structures

    manifest = {
        "schema_version": ir_repo.SOURCE_MANIFEST_SCHEMA,
        "source_id": str(document["doc_id"]),
        "source_document_id": str(document["doc_id"]),
        "source_title": str(document.get("doc_title") or document.get("original_name") or ""),
        "source_file_id": str(document.get("source_file_id") or ""),
        "source_file_sha256": str(document.get("file_sha256") or ""),
        "parse_strategy": str(parse_plan.get("effective_strategy") or "fast"),
        "parse_run_id": parse_run_id,
        "parse_plan_hash": str(parse_plan.get("parse_plan_hash") or ""),
        "parse_policy_snapshot": parse_policy_snapshot,
        "created_by": created_by,
    }
    source_packet, ingestion_report = build_source_packet(manifest, parsed)
    document_ir = ir_engine.build_document_ir(manifest=manifest, source_packet=source_packet, parsed=parsed)
    document_ir["parse_run_id"] = parse_run_id
    document_ir, visual_structure_shadow = prepare_document_ir_visual_structures(
        conn,
        source_path=source_path,
        source_document_id=str(document["doc_id"]),
        document_ir=document_ir,
    )
    coverage_ledger = build_source_coverage_ledger(document_ir)
    structural_packet, structure_map = scope_engine.build_structure_artifacts(
        ir_engine.build_scope_source_packet(document_ir)
    )
    return {
        "manifest": manifest,
        "source_packet": source_packet,
        "ingestion_report": ingestion_report,
        "document_ir": document_ir,
        "coverage_ledger": coverage_ledger,
        "structural_packet": structural_packet,
        "structure_map": structure_map,
        "visual_structure_shadow": visual_structure_shadow,
    }


# ── Projection staging ───────────────────────────────────────────────


def _stage_local_chunks(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection: dict[str, Any],
    write_token: str,
) -> int:
    """Upsert this run's chunks by exact ID; never a doc-level DELETE (D7)."""
    now = utc_now_iso()
    chunk_ids: list[str] = []
    for chunk in projection["chunks"]:
        chunk_ids.append(chunk["chunk_id"])
        execute(
            conn,
            """INSERT INTO kb_chunks(
                 kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at,
                 parse_run_id, chunk_kind, page_order_index, unit_index, source_ref_json,
                 text_hash, projection_hash, projection_status, projection_write_token)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (kb_chunk_id) DO UPDATE SET
                 doc_id = EXCLUDED.doc_id,
                 chunk_order = EXCLUDED.chunk_order,
                 page_no = EXCLUDED.page_no,
                 paragraph_id = EXCLUDED.paragraph_id,
                 chunk_text = EXCLUDED.chunk_text,
                 parse_run_id = EXCLUDED.parse_run_id,
                 chunk_kind = EXCLUDED.chunk_kind,
                 page_order_index = EXCLUDED.page_order_index,
                 unit_index = EXCLUDED.unit_index,
                 source_ref_json = EXCLUDED.source_ref_json,
                 text_hash = EXCLUDED.text_hash,
                 projection_hash = EXCLUDED.projection_hash,
                 projection_status = EXCLUDED.projection_status,
                 projection_write_token = EXCLUDED.projection_write_token""",
            (
                chunk["chunk_id"],
                doc_id,
                int(chunk["chunk_order"]),
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                chunk["text"],
                now,
                parse_run_id,
                chunk.get("chunk_kind"),
                chunk.get("page_order_index"),
                chunk.get("unit_index"),
                dumps_json(chunk.get("source_ref") or {}),
                chunk["text_hash"],
                projection["projection_hash"],
                "staged",
                write_token,
            ),
        )
    # Only rows of *this* doc+run that are not part of the current attempt are
    # removed. Other versions and other documents are untouched.
    execute(
        conn,
        """DELETE FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s
              AND (projection_write_token IS DISTINCT FROM %s OR NOT (kb_chunk_id = ANY(%s)))""",
        (doc_id, parse_run_id, write_token, chunk_ids or [""]),
    )
    return len(chunk_ids)


def _stage_remote_projection(
    *,
    projection: dict[str, Any],
    write_token: str,
) -> dict[str, Any]:
    """Write PG staging rows (invisible) and Qdrant points for this run."""
    from app.retrieval.pg_fts import delete_retrieval_chunks_by_run, upsert_retrieval_chunks
    from app.retrieval.vector_qdrant import delete_qdrant_by_run, upsert_semantic_chunks

    payload = [
        retrieval_payload(chunk, projection_write_token=write_token, is_searchable=False)
        for chunk in projection["chunks"]
    ]
    parse_run_id = projection["parse_run_id"]

    # Reclaim any abandoned epoch of this same run before writing ours. This can
    # never touch the old active version: it is filtered by run *and* token.
    delete_retrieval_chunks_by_run(
        parse_run_id, source_scope="kb", projection_write_token=write_token, exclude_token=True
    )
    written = upsert_retrieval_chunks(payload, raise_on_error=True)
    if written != len(payload):
        raise CanonicalIngestError(
            contract.STAGE_PG_STAGED, "pg_staging_incomplete", f"{written}/{len(payload)}"
        )

    try:
        delete_qdrant_by_run(
            parse_run_id, source_scope="kb", projection_write_token=write_token, exclude_token=True
        )
    except Exception as exc:  # noqa: BLE001 - reclaim is best effort, staging is not
        logger.warning("Qdrant stale-epoch reclaim failed for run %s: %s", parse_run_id, exc)
    vectors = upsert_semantic_chunks(payload, raise_on_error=True)
    return {"pg_rows": written, "qdrant_points": vectors, "expected": len(payload)}


def _verify_three_way(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection: dict[str, Any],
    write_token: str,
) -> dict[str, Any]:
    """Exact-run + current-token comparison of local / PG / Qdrant (§9.2).

    Compares ID sets *and* full-text hash sets; the truncated `chunk_text` /
    Qdrant `text` are display copies and are never compared.
    """
    from app.core.config import get_settings
    from app.retrieval.pg_fts import list_retrieval_chunk_identities_by_run
    from app.retrieval.vector_qdrant import scroll_qdrant_chunk_identities_by_run

    expected_ids = {chunk["chunk_id"] for chunk in projection["chunks"]}
    expected_hashes = {(chunk["chunk_id"], chunk["text_hash"]) for chunk in projection["chunks"]}

    local_rows = fetch_all(
        conn,
        """SELECT kb_chunk_id, text_hash, projection_write_token
             FROM kb_chunks WHERE doc_id = %s AND parse_run_id = %s""",
        (doc_id, parse_run_id),
    )
    local_ids = {str(row["kb_chunk_id"]) for row in local_rows}
    local_hashes = {(str(row["kb_chunk_id"]), str(row.get("text_hash") or "")) for row in local_rows}
    foreign_local = [
        str(row["kb_chunk_id"])
        for row in local_rows
        if str(row.get("projection_write_token") or "") != write_token
    ]

    pg_rows = list_retrieval_chunk_identities_by_run(parse_run_id, source_scope="kb")
    pg_ids = {str(row["chunk_id"]) for row in pg_rows}
    pg_hashes = {(str(row["chunk_id"]), str(row.get("text_hash") or "")) for row in pg_rows}
    foreign_pg = [
        str(row["chunk_id"])
        for row in pg_rows
        if str(row.get("projection_write_token") or "") != write_token
    ]

    settings = get_settings()
    qdrant_enabled = bool(settings.vector_backend == "qdrant" and settings.qdrant_url)
    qdrant_rows = scroll_qdrant_chunk_identities_by_run(parse_run_id) if qdrant_enabled else None
    if qdrant_enabled and qdrant_rows is None:
        raise CanonicalIngestError(contract.STAGE_VERIFIED, "qdrant_verification_unavailable", "")
    qdrant_ids = {str(row["chunk_id"]) for row in (qdrant_rows or [])}
    qdrant_hashes = {
        (str(row["chunk_id"]), str(row.get("text_hash") or "")) for row in (qdrant_rows or [])
    }
    foreign_qdrant = [
        str(row["chunk_id"])
        for row in (qdrant_rows or [])
        if str(row.get("projection_write_token") or "") != write_token
    ]

    problems: list[str] = []
    if local_ids != expected_ids:
        problems.append(f"local_id_mismatch:{len(local_ids)}!={len(expected_ids)}")
    if pg_ids != expected_ids:
        problems.append(f"pg_id_mismatch:{len(pg_ids)}!={len(expected_ids)}")
    if local_hashes != expected_hashes:
        problems.append("local_text_hash_mismatch")
    if pg_hashes != expected_hashes:
        problems.append("pg_text_hash_mismatch")
    if qdrant_enabled:
        if qdrant_ids != expected_ids:
            problems.append(f"qdrant_id_mismatch:{len(qdrant_ids)}!={len(expected_ids)}")
        if qdrant_hashes != expected_hashes:
            problems.append("qdrant_text_hash_mismatch")
    # A row written by a *different* lease epoch may not be counted towards this
    # gate, even if its content happens to match.
    if foreign_local or foreign_pg or foreign_qdrant:
        problems.append("foreign_projection_token_rows_present")
    if problems:
        raise CanonicalIngestError(contract.STAGE_VERIFIED, "three_way_mismatch", ";".join(problems))
    return {
        "local_count": len(local_ids),
        "pg_count": len(pg_ids),
        "qdrant_count": len(qdrant_ids) if qdrant_enabled else None,
        "qdrant_enabled": qdrant_enabled,
        "projection_hash": projection["projection_hash"],
    }


def _stage_graph(
    conn: Any,
    *,
    document: dict[str, Any],
    parse_run_id: str,
    write_token: str,
    chunk_count: int,
) -> dict[str, Any]:
    """Best-effort versioned Tri-Graph build (D14). Failure degrades, never blocks."""
    from app.services.ingest_service import should_build_trigraph

    doc_id = str(document["doc_id"])
    bound = fetch_one(
        conn,
        "SELECT 1 AS ok FROM skill_kb_bindings WHERE doc_id = %s"
        " AND (binding_role IS NULL OR binding_role = 'reference') LIMIT 1",
        (doc_id,),
    )
    eligible = should_build_trigraph(
        doc_type=str(document.get("doc_type") or "unknown"),
        chunk_count=chunk_count,
        is_skill_bound=bool(bound),
        source_channel=document.get("source_channel"),
    )
    if not eligible:
        return {"graph_status": "not_applicable", "reason": "not_eligible"}
    try:
        from app.services.trigraph_orchestrator import build_versioned_trigraph

        result = build_versioned_trigraph(
            conn,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection_write_token=write_token,
        )
        return {"graph_status": "verified", **result}
    except Exception as exc:  # noqa: BLE001 - optional capability
        logger.warning("Tri-Graph staging failed for doc=%s run=%s: %s", doc_id, parse_run_id, exc)
        return {"graph_status": "failed", "error": str(exc)[:300]}


# ── Activation ───────────────────────────────────────────────────────


def activate_parse_run(
    conn: Any,
    *,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    doc_id: str,
    parse_run_id: str,
    write_token: str,
    projection_hash: str,
    warning_codes: list[str],
    graph_status: str,
    graph_stats: dict[str, Any] | None = None,
    request_status: str = contract.REQUEST_SUCCESS,
) -> dict[str, Any]:
    """One transaction: verify → flip local + PG → move pointers → close request."""
    from app.retrieval.pg_fts import set_retrieval_chunks_searchable_by_run

    document = fetch_one(
        conn,
        """SELECT doc_id, source_file_id, active_parse_run_id, current_ingest_request_id
             FROM kb_documents WHERE doc_id = %s FOR UPDATE""",
        (doc_id,),
    )
    if not document:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "document_missing", doc_id)
    if str(document.get("current_ingest_request_id") or "") != request_id:
        raise requests.LeaseLost(request_id, reason="current_request_changed")
    requests.assert_lease(
        conn, request_id=request_id, lease_owner_token=lease_owner_token, lease_epoch=lease_epoch
    )

    execute(
        conn,
        """UPDATE kb_chunks SET projection_status = 'verified'
            WHERE doc_id = %s AND parse_run_id = %s AND projection_write_token = %s""",
        (doc_id, parse_run_id, write_token),
    )
    set_retrieval_chunks_searchable_by_run(
        parse_run_id, projection_write_token=write_token, source_scope="kb", searchable=True, conn=conn
    )

    availability = (
        contract.AVAILABILITY_READY_WITH_WARNINGS if warning_codes else contract.AVAILABILITY_READY
    )
    execute(
        conn,
        """UPDATE kb_documents
              SET active_parse_run_id = %s,
                  latest_parse_run_id = %s,
                  active_projection_hash = %s,
                  index_status = 'success',
                  parse_status = 'success',
                  is_searchable = TRUE,
                  availability_state = %s,
                  ingest_warning_codes_json = %s,
                  current_ingest_request_id = NULL,
                  active_job_id = NULL,
                  last_ingest_stage = %s,
                  last_index_error_text = NULL,
                  graph_status = %s,
                  graph_entity_count = COALESCE(%s, graph_entity_count),
                  graph_domain = COALESCE(%s, graph_domain),
                  graph_domain_stale = FALSE,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            parse_run_id,
            parse_run_id,
            projection_hash,
            availability,
            dumps_json(sorted(set(warning_codes))),
            contract.STAGE_ACTIVATED,
            _document_graph_status(graph_status),
            (graph_stats or {}).get("entities"),
            (graph_stats or {}).get("domain"),
            doc_id,
        ),
    )
    execute(
        conn,
        """UPDATE document_parse_runs
              SET graph_status = %s, updated_at = %s
            WHERE parse_run_id = %s""",
        (
            graph_status if graph_status in contract.GRAPH_STATUSES else "not_applicable",
            utc_now_iso(),
            parse_run_id,
        ),
    )
    from app.services.document_distillation_lifecycle_service import (
        reconcile_reuploaded_source_document,
    )

    document_knowledge_reconciliation = reconcile_reuploaded_source_document(
        conn,
        new_source_document_id=doc_id,
    )
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_ACTIVATED,
        inputs={"parse_run_id": parse_run_id, "projection_write_token": write_token},
        outputs={
            "projection_hash": projection_hash,
            "availability_state": availability,
            "document_knowledge_reconciliation": document_knowledge_reconciliation,
        },
    )
    requests.finish_request(conn, request_id=request_id, status=request_status)
    return {
        "availability_state": availability,
        "active_parse_run_id": parse_run_id,
        "document_knowledge_reconciliation": document_knowledge_reconciliation,
    }


def _document_graph_status(graph_status: str) -> str:
    """Map the run's graph state onto kb_documents' existing vocabulary (D14)."""
    if graph_status == "verified":
        return "success"
    if graph_status == "failed":
        return "failed"
    return "skipped"


def rollback_active_parse_run(
    conn: Any,
    *,
    doc_id: str,
    target_parse_run_id: str,
    expected_current_active_parse_run_id: str,
    actor: str = "system",
) -> dict[str, Any]:
    """Audited pointer rollback to a previously verified run (§8.2).

    Deliberately separate from `projection_repair`, which must never move the
    pointer, and it refuses to run if the current pointer is not what the
    operator believed it was.
    """
    document = fetch_one(
        conn,
        "SELECT doc_id, active_parse_run_id FROM kb_documents WHERE doc_id = %s FOR UPDATE",
        (doc_id,),
    )
    if not document:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "document_missing", doc_id)
    if str(document.get("active_parse_run_id") or "") != str(expected_current_active_parse_run_id or ""):
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "active_pointer_changed", doc_id)
    target = fetch_one(
        conn,
        """SELECT parse_run_id, parse_status, graph_status FROM document_parse_runs
            WHERE parse_run_id = %s AND source_document_id = %s""",
        (target_parse_run_id, doc_id),
    )
    if not target or str(target.get("parse_status")) not in {"success", "partial"}:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "rollback_target_not_verified", target_parse_run_id)
    verified = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_status = 'verified'""",
        (doc_id, target_parse_run_id),
    )
    if int((verified or {}).get("n") or 0) <= 0:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "rollback_target_has_no_projection", target_parse_run_id)
    execute(
        conn,
        """UPDATE kb_documents
              SET active_parse_run_id = %s,
                  graph_status = %s,
                  availability_state = %s,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            target_parse_run_id,
            _document_graph_status(str(target.get("graph_status") or "not_applicable")),
            contract.AVAILABILITY_READY_WITH_WARNINGS,
            doc_id,
        ),
    )
    logger.info(
        "Rolled back doc=%s active parse run %s → %s by %s",
        doc_id,
        expected_current_active_parse_run_id,
        target_parse_run_id,
        actor,
    )
    return {"doc_id": doc_id, "active_parse_run_id": target_parse_run_id}


# ── Failure bookkeeping (D8) ─────────────────────────────────────────


def _record_failure(
    conn: Any,
    *,
    doc_id: str,
    request_id: str,
    stage: str,
    code: str,
    detail: str,
) -> None:
    document = fetch_one(
        conn,
        "SELECT active_parse_run_id, ingest_warning_codes_json FROM kb_documents WHERE doc_id = %s",
        (doc_id,),
    ) or {}
    has_active = bool(str(document.get("active_parse_run_id") or "").strip())
    if has_active:
        warnings = loads_json(document.get("ingest_warning_codes_json"), []) or []
        if contract.WARNING_LATEST_REQUEST_FAILED not in warnings:
            warnings.append(contract.WARNING_LATEST_REQUEST_FAILED)
        # An existing active version stays fully available; only the *latest
        # attempt* failed, and that fact lives on the request row.
        execute(
            conn,
            """UPDATE kb_documents
                  SET availability_state = %s,
                      ingest_warning_codes_json = %s,
                      last_ingest_stage = %s,
                      active_job_id = NULL,
                      last_index_error_text = %s,
                      status_updated_at = NOW()
                WHERE doc_id = %s""",
            (
                contract.AVAILABILITY_READY_WITH_WARNINGS,
                dumps_json(sorted(set(warnings))),
                stage,
                f"{code}: {detail}"[:500],
                doc_id,
            ),
        )
    else:
        execute(
            conn,
            """UPDATE kb_documents
                  SET index_status = 'failed',
                      parse_status = CASE WHEN parse_status IN ('pending','running') THEN 'failed' ELSE parse_status END,
                      availability_state = %s,
                      last_ingest_stage = %s,
                      active_job_id = NULL,
                      is_searchable = FALSE,
                      last_parse_error_text = %s,
                      status_updated_at = NOW()
                WHERE doc_id = %s""",
            (
                contract.AVAILABILITY_FAILED,
                stage,
                f"{code}: {detail}"[:500],
                doc_id,
            ),
        )
    requests.finish_request(
        conn,
        request_id=request_id,
        status=contract.REQUEST_FAILED,
        failure_stage=stage,
        failure_code=code,
        failure_detail=detail,
    )


# ── Entry point ──────────────────────────────────────────────────────


def run_canonical_ingest(conn: Any, *, request_id: str) -> dict[str, Any]:
    """Execute one ingest request end to end. Returns a structured outcome."""
    claimed = requests.claim_request(conn, request_id=request_id)
    conn.commit()
    if not claimed:
        existing = fetch_one(
            conn, "SELECT request_status FROM document_ingest_requests WHERE request_id = %s", (request_id,)
        )
        status = str((existing or {}).get("request_status") or "unknown")
        logger.info("Canonical ingest not claimed for request=%s (status=%s)", request_id, status)
        return {"request_id": request_id, "status": "not_claimed", "request_status": status}

    owner_token = str(claimed["lease_owner_token"])
    lease_epoch = int(claimed["lease_epoch"])
    write_token = contract.projection_write_token(request_id, lease_epoch)
    doc_id = str(claimed["source_document_id"])
    operation = str(claimed["operation_kind"])
    stage = contract.STAGE_REQUEST_CREATED

    # Renewal runs for as long as this attempt does: parsing alone can outlive
    # the lease TTL, and an expired lease would hand the request to a second
    # worker while this one is still writing.
    heartbeat = requests.LeaseHeartbeat(
        request_id=request_id, lease_owner_token=owner_token, lease_epoch=lease_epoch
    ).start()

    try:
        document = _load_document(conn, doc_id)
        execute(
            conn,
            """UPDATE kb_documents
                  SET parse_status = 'running',
                      availability_state = CASE
                        WHEN active_parse_run_id IS NOT NULL THEN availability_state
                        ELSE %s END,
                      status_updated_at = NOW()
                WHERE doc_id = %s""",
            (contract.AVAILABILITY_PROCESSING, doc_id),
        )
        conn.commit()

        source_path = _source_path(document)
        is_pdf = source_path.suffix.lower() == ".pdf"
        from app.services.system_settings_service import (
            get_kb_default_pdf_parse_strategy,
            resolve_library_pdf_default_strategy,
        )

        if is_pdf:
            default_strategy = resolve_library_pdf_default_strategy(
                document.get("source_channel")
            ) or get_kb_default_pdf_parse_strategy(conn)
        else:
            default_strategy = "fast"
        resolved = resolve_parse_policy(
            conn,
            requested_strategy=document.get("parse_strategy"),
            is_pdf=is_pdf,
            default_strategy=default_strategy,
        )
        policy_snapshot = resolved["snapshot"]
        warning_codes = list(resolved["warning_codes"])
        identity_hash = contract.parse_input_identity_hash(
            source_file_sha256=str(document.get("file_sha256") or ""),
            effective_parse_strategy=str(resolved["effective_strategy"]),
            parse_policy_snapshot=policy_snapshot,
        )

        parse_run_id, bundle, reused = _resolve_parse_run(
            conn,
            claimed=claimed,
            document=document,
            operation=operation,
            identity_hash=identity_hash,
            resolved_policy=resolved,
            source_path=source_path,
            owner_token=owner_token,
            lease_epoch=lease_epoch,
            write_token=write_token,
            heartbeat=heartbeat,
        )
        stage = contract.STAGE_IR_PERSISTED
        document_ir = bundle["document_ir"]
        warning_codes.extend(_document_ir_warning_codes(document_ir))

        projection = build_document_retrieval_projection(
            document_ir,
            source_document_id=doc_id,
            parse_run_id=parse_run_id,
            file_id=str(document.get("source_file_id") or ""),
            visibility_scope=str(document.get("visibility_scope") or "user"),
            owner_user_id=document.get("owner_user_id"),
            folder_id=document.get("folder_id"),
            doc_title=str(document.get("doc_title") or ""),
            doc_version=str(document.get("doc_version") or "uploaded"),
        )
        if not projection["chunks"]:
            raise CanonicalIngestError(
                contract.STAGE_LOCAL_PROJECTED, contract.FAILURE_EMPTY_PROJECTION, doc_id
            )

        stage = contract.STAGE_LOCAL_PROJECTED
        heartbeat.fence(conn)
        local_count = _stage_local_chunks(
            conn,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection=projection,
            write_token=write_token,
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_LOCAL_PROJECTED,
            inputs={"parse_run_id": parse_run_id, "document_ir_hash": document_ir.get("ir_hash")},
            outputs={"chunk_count": local_count, "projection_hash": projection["projection_hash"]},
        )
        conn.commit()

        stage = contract.STAGE_PG_STAGED
        # PG and Qdrant are written outside this connection, so the gate has to
        # sit before the write; `record_stage` re-checks the lease after it.
        heartbeat.fence(conn)
        remote = _stage_remote_projection(projection=projection, write_token=write_token)
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_PG_STAGED,
            inputs={"parse_run_id": parse_run_id},
            outputs={"pg_rows": remote["pg_rows"]},
        )
        stage = contract.STAGE_QDRANT_STAGED
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_QDRANT_STAGED,
            inputs={"parse_run_id": parse_run_id},
            outputs={"qdrant_points": remote["qdrant_points"]},
        )
        conn.commit()

        stage = contract.STAGE_GRAPH_STAGED
        heartbeat.fence(conn)
        graph = _stage_graph(
            conn,
            document=document,
            parse_run_id=parse_run_id,
            write_token=write_token,
            chunk_count=local_count,
        )
        if graph.get("graph_status") == "failed":
            warning_codes.append(contract.WARNING_GRAPH_FAILED)
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_GRAPH_STAGED,
            inputs={"parse_run_id": parse_run_id},
            outputs={"graph_status": graph.get("graph_status")},
        )
        conn.commit()

        stage = contract.STAGE_VERIFIED
        verification = _verify_three_way(
            conn,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection=projection,
            write_token=write_token,
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_VERIFIED,
            inputs={"parse_run_id": parse_run_id},
            outputs=verification,
        )
        conn.commit()

        if not structured_tables_trustworthy(policy_snapshot):
            warning_codes.extend(
                [contract.WARNING_OCR_NOT_AUTHORIZED, contract.WARNING_TABLE_STRUCTURE_UNVERIFIED]
                if resolved["structure_capability_degraded"]
                else []
            )

        mode = contract.unified_ingest_mode()
        # Gate C (D12.2): an administrator must have saved the OCR policy at
        # least once before any canonical version may become the served one.
        # Choosing `disabled` is a valid decision; leaving the migration default
        # in place is not, because it would silently ship body-only indexes as
        # if someone had accepted that trade-off.
        ocr_cutover_allowed = cutover_allowed(resolved.get("policy"))
        if mode != contract.MODE_ACTIVE or not ocr_cutover_allowed:
            # Shadow: everything above is verified, but the pointer stays where
            # it is. Nothing rebuilt the parser a second time to get here.
            blocked_reason = (
                "shadow_mode_no_activation"
                if mode != contract.MODE_ACTIVE
                else "ocr_policy_not_configured"
            )
            requests.finish_request(
                conn,
                request_id=request_id,
                status=contract.REQUEST_PARTIAL,
                failure_stage=contract.STAGE_VERIFIED,
                failure_code=blocked_reason,
            )
            _restore_document_state_after_shadow(conn, doc_id=doc_id)
            conn.commit()
            if blocked_reason == "ocr_policy_not_configured":
                logger.warning(
                    "Canonical ingest verified doc=%s run=%s but activation is blocked: "
                    "knowledge_document_ocr_policy has never been saved by an administrator",
                    doc_id,
                    parse_run_id,
                )
            return {
                "request_id": request_id,
                "status": "shadow_verified",
                "blocked_reason": blocked_reason,
                "parse_run_id": parse_run_id,
                "chunk_count": local_count,
                "verification": verification,
                "reused_parse_run": reused,
            }

        stage = contract.STAGE_ACTIVATED
        heartbeat.fence(conn)
        activation = activate_parse_run(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            write_token=write_token,
            projection_hash=projection["projection_hash"],
            warning_codes=warning_codes,
            graph_status=str(graph.get("graph_status") or "not_applicable"),
            graph_stats=graph,
        )
        if document.get("source_file_id"):
            execute(
                conn, "UPDATE files SET inline_context = NULL WHERE file_id = %s",
                (document["source_file_id"],),
            )
        conn.commit()
        logger.info(
            "Canonical ingest activated doc=%s run=%s chunks=%d warnings=%s",
            doc_id,
            parse_run_id,
            local_count,
            sorted(set(warning_codes)),
        )
        return {
            "request_id": request_id,
            "status": "success",
            "parse_run_id": parse_run_id,
            "chunk_count": local_count,
            "verification": verification,
            "availability_state": activation["availability_state"],
            "document_knowledge_reconciliation": activation[
                "document_knowledge_reconciliation"
            ],
            "warning_codes": sorted(set(warning_codes)),
            "reused_parse_run": reused,
        }

    except requests.LeaseLost as exc:
        # Fenced: another epoch owns this request now. Exit without touching any
        # pointer or deleting the new owner's data.
        conn.rollback()
        logger.warning("Canonical ingest fenced for request=%s: %s", request_id, exc)
        return {"request_id": request_id, "status": "fenced", "reason": exc.reason}
    except CanonicalIngestError as exc:
        conn.rollback()
        _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            stage=exc.stage,
            code=exc.code,
            detail=exc.detail,
        )
        conn.commit()
        logger.error("Canonical ingest failed doc=%s stage=%s code=%s", doc_id, exc.stage, exc.code)
        return {"request_id": request_id, "status": "failed", "stage": exc.stage, "code": exc.code}
    except EmptyProjectionError:
        conn.rollback()
        _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            stage=contract.STAGE_LOCAL_PROJECTED,
            code=contract.FAILURE_EMPTY_PROJECTION,
            detail="",
        )
        conn.commit()
        return {"request_id": request_id, "status": "failed", "code": contract.FAILURE_EMPTY_PROJECTION}
    except Exception as exc:  # noqa: BLE001 - any unexpected error is a terminal attempt
        conn.rollback()
        _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            stage=stage,
            code=contract.FAILURE_INDEX_FAILED,
            detail=str(exc)[:500],
        )
        conn.commit()
        logger.exception("Canonical ingest crashed doc=%s stage=%s", doc_id, stage)
        return {"request_id": request_id, "status": "failed", "stage": stage, "code": contract.FAILURE_INDEX_FAILED}
    finally:
        heartbeat.stop()


def _restore_document_state_after_shadow(conn: Any, *, doc_id: str) -> None:
    """Verification passed but activation is blocked (shadow mode / OCR policy).

    The new run is no longer "running" — it is verified and waiting on
    activation config. A document with no prior active version becomes
    ``deferred`` (verified, waiting to be enabled); a document that already
    has an active served version keeps its ``ready`` state untouched.

    ``index_status`` is deliberately left alone here: writing
    ``ingest_deferred`` would make ``resume_deferred_ingest()`` requeue this
    document automatically on the next worker startup, which this blocked
    state must not trigger.
    """
    execute(
        conn,
        """UPDATE kb_documents
              SET parse_status = 'success',
                  active_job_id = NULL,
                  availability_state = CASE
                    WHEN active_parse_run_id IS NOT NULL
                      THEN COALESCE(NULLIF(availability_state,'processing'),'ready')
                    ELSE %s END,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (contract.AVAILABILITY_DEFERRED, doc_id),
    )


def _resolve_parse_run(
    conn: Any,
    *,
    claimed: dict[str, Any],
    document: dict[str, Any],
    operation: str,
    identity_hash: str,
    resolved_policy: dict[str, Any],
    source_path: Path,
    owner_token: str,
    lease_epoch: int,
    write_token: str,
    heartbeat: requests.LeaseHeartbeat,
) -> tuple[str, dict[str, Any], bool]:
    """Decide which parse run this request works on, parsing only when needed.

    * `projection_repair` → the pinned run; IR is loaded, never re-parsed.
    * `ensure` → re-use a verified run with the same identity when one exists.
    * `reparse` → always a brand new version, even for identical input (D2).
    """
    request_id = str(claimed["request_id"])
    doc_id = str(document["doc_id"])

    if operation == contract.OPERATION_PROJECTION_REPAIR:
        target = str(claimed.get("target_parse_run_id") or "").strip()
        if not target:
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED, "projection_repair_target_missing", request_id
            )
        loaded = ir_repo.load_document_ir(conn, target)
        return target, {"document_ir": loaded["document_ir"]}, True

    if operation == contract.OPERATION_ENSURE:
        existing = fetch_one(
            conn,
            """SELECT parse_run_id, artifact_paths_json, document_ir_hash
                 FROM document_parse_runs
                WHERE source_document_id = %s
                  AND parse_input_identity_hash = %s
                  AND parse_status IN ('success','partial')
                ORDER BY created_at DESC LIMIT 1""",
            (doc_id, identity_hash),
        )
        if existing:
            try:
                loaded = ir_repo.load_document_ir(conn, str(existing["parse_run_id"]))
            except ir_repo.DocumentIrRepositoryError as exc:
                logger.warning(
                    "Reusable parse run %s failed artifact verification (%s); re-parsing",
                    existing.get("parse_run_id"),
                    exc,
                )
            else:
                execute(
                    conn,
                    "UPDATE document_ingest_requests SET target_parse_run_id = %s, updated_at = %s WHERE request_id = %s",
                    (str(existing["parse_run_id"]), utc_now_iso(), request_id),
                )
                return str(existing["parse_run_id"]), {"document_ir": loaded["document_ir"]}, True

    # New version: create the row first so a crash still leaves an auditable
    # attempt, then parse, then fill in the facts.
    parse_run_id = contract.new_parse_run_id()
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO document_parse_runs(
             parse_run_id, source_document_id, origin_ingest_request_id, parse_input_identity_hash,
             parse_policy_snapshot_json, source_file_id, source_file_sha256, parse_strategy,
             parse_status, graph_status, created_by, created_at, updated_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'queued','not_applicable',%s,%s,%s)""",
        (
            parse_run_id,
            doc_id,
            request_id,
            identity_hash,
            dumps_json(resolved_policy["snapshot"]),
            document.get("source_file_id"),
            document.get("file_sha256"),
            str(resolved_policy["effective_strategy"]),
            str(claimed.get("created_by") or "system"),
            now,
            now,
        ),
    )
    execute(
        conn,
        """UPDATE document_ingest_requests SET target_parse_run_id = %s, updated_at = %s
            WHERE request_id = %s""",
        (parse_run_id, now, request_id),
    )
    execute(
        conn,
        "UPDATE kb_documents SET latest_parse_run_id = %s, status_updated_at = NOW() WHERE doc_id = %s",
        (parse_run_id, doc_id),
    )
    conn.commit()

    parsed, plan = _parse_source(
        source_path,
        effective_strategy=str(resolved_policy["effective_strategy"]),
        authorized=bool(resolved_policy["snapshot"].get("external_transmission_authorized")),
        trace={"doc_id": doc_id, "owner_user_id": document.get("owner_user_id")},
    )
    if str(getattr(parsed, "parse_status", "")) == "failed" or not getattr(parsed, "pages", None):
        raise CanonicalIngestError(
            contract.STAGE_PARSER_COMPLETED, contract.FAILURE_PARSE_FAILED, str(parsed.parse_status)
        )
    heartbeat.fence(conn)
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_PARSER_COMPLETED,
        inputs={"parse_run_id": parse_run_id, "identity_hash": identity_hash},
        outputs={"parse_status": parsed.parse_status, "total_pages": parsed.total_pages},
    )
    conn.commit()

    # The file must still be the file we started from.
    current_file = fetch_one(
        conn, "SELECT file_sha256 FROM files WHERE file_id = %s", (document.get("source_file_id"),)
    ) or {}
    if str(current_file.get("file_sha256") or "") != str(document.get("file_sha256") or ""):
        raise CanonicalIngestError(
            contract.STAGE_PARSER_COMPLETED, contract.FAILURE_SOURCE_CHANGED, doc_id
        )

    bundle = _build_ir_bundle(
        conn=conn,
        source_path=source_path,
        document=document,
        parse_run_id=parse_run_id,
        parsed=parsed,
        parse_plan=plan,
        parse_policy_snapshot=resolved_policy["snapshot"],
        created_by=str(claimed.get("created_by") or "system"),
    )
    persisted = ir_repo.persist_document_ir(
        source_document_id=doc_id,
        parse_run_id=parse_run_id,
        projection_write_token=write_token,
        manifest=bundle["manifest"],
        source_packet=bundle["source_packet"],
        document_ir=bundle["document_ir"],
        structural_packet=bundle["structural_packet"],
        structure_map=bundle["structure_map"],
        raw_ocr_payload=(getattr(parsed, "metadata", None) or {}).get("structured_content"),
        coverage_ledger=bundle["coverage_ledger"],
        visual_structure_shadow=bundle.get("visual_structure_shadow"),
    )
    from app.services.document_parse_orchestrator_service import persist_document_ir_rows

    heartbeat.fence(conn)
    persist_document_ir_rows(
        conn,
        parse_run_id=parse_run_id,
        document_ir=bundle["document_ir"],
        coverage_ledger=bundle["coverage_ledger"],
    )
    parse_status = "success" if parsed.parse_status == "success" else "partial"
    table_asset_hash = canonical_hash(
        [str(table.get("table_asset_hash") or "") for table in bundle["document_ir"].get("tables") or []]
    )
    execute(
        conn,
        """UPDATE document_parse_runs
              SET parse_status = %s,
                  parser_backend = %s,
                  parse_plan_hash = %s,
                  document_ir_hash = %s,
                  raw_artifact_hash = %s,
                  table_asset_hash = %s,
                  coverage_state_hash = %s,
                  artifact_paths_json = %s,
                  updated_at = %s
            WHERE parse_run_id = %s""",
        (
            parse_status,
            ",".join(str(value) for value in parsed.parse_sources or []) or "unknown",
            str(plan.get("parse_plan_hash") or ""),
            str(bundle["document_ir"].get("ir_hash") or ""),
            persisted.get("raw_artifact_hash") or None,
            table_asset_hash,
            str(bundle["coverage_ledger"].get("coverage_state_hash") or ""),
            ir_repo.artifact_paths_json(persisted["artifact_paths"]),
            utc_now_iso(),
            parse_run_id,
        ),
    )
    execute(
        conn,
        """UPDATE kb_documents
              SET total_pages = %s, ocr_pages = %s, parse_failed_pages = %s,
                  parse_sources_json = %s, status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            parsed.total_pages,
            parsed.ocr_pages,
            parsed.parse_failed_pages,
            json.dumps(list(parsed.parse_sources or [])),
            doc_id,
        ),
    )
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_IR_PERSISTED,
        inputs={"parse_run_id": parse_run_id},
        outputs={
            "document_ir_hash": str(bundle["document_ir"].get("ir_hash") or ""),
            "block_count": len(bundle["document_ir"].get("blocks") or []),
            "table_count": len(bundle["document_ir"].get("tables") or []),
        },
    )
    conn.commit()
    return parse_run_id, bundle, False
