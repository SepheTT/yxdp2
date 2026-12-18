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
from app.services.document_ocr_quality import (
    EXCLUDED_PAGES,
    PARTIAL,
    PARTIAL_CODE,
    REJECT_CODE,
    REPLACE_SOURCE_MESSAGE,
    UNRELIABLE,
    check_document_ir,
    filter_ir_for_ocr_quality,
    unreliable_pages,
)
from app.services.document_retrieval_projection_service import (
    EmptyProjectionError,
    build_document_retrieval_projection,
    build_kb_retrieval_projection_v3,
    new_projection_id,
    parser_self_description_chunk_policy,
    projection_v3_identity_hash,
    retrieval_payload,
    retrieval_payload_v3,
    validate_document_retrieval_projection_v3,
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
                  d.active_parse_run_id, d.active_retrieval_projection_id,
                  d.latest_parse_run_id, d.index_status,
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


def _parse_source(path: Path, *, effective_strategy: str, authorized: bool, trace: dict[str, Any],
                  progress_callback=None, check_cancelled=None):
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
        parsed = execute_parse_plan(
            source_path=path,
            plan=plan,
            trace_context=trace,
            allow_table_page_degradation=True,
            **({"progress_callback": progress_callback, "check_cancelled": check_cancelled}
               if progress_callback is not None or check_cancelled is not None else {}),
        )
    except DocumentParseOrchestratorError as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = json.dumps(detail, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        raise CanonicalIngestError(
            contract.STAGE_PARSER_COMPLETED,
            str(getattr(exc, "code", str(exc))),
            str(detail if detail is not None else str(exc)),
        ) from exc
    return parsed, plan


def _document_ir_warning_codes(
    document_ir: dict[str, Any], *, table_page_safety: dict[str, Any] | None = None,
    table_page_alignment: dict[str, Any] | None = None,
) -> list[str]:
    """Project source-structure limitations into the ingest status surface."""
    warnings = []
    if (document_ir.get("page_coverage") or {}).get("missing_page_numbers"):
        warnings.append("page_content_missing")
    if any(isinstance(figure, dict) for figure in document_ir.get("figures") or []):
        warnings.append(contract.WARNING_FIGURE_STRUCTURE_UNVERIFIED)
    if table_page_safety is not None:
        warnings.append(contract.WARNING_TABLE_PAGES_EXCLUDED)
    if document_ir.get("mineru_content_policy") or document_ir.get("program_recognition"):
        warnings.append("program_recognized_unreviewed")
        if (table_page_alignment or {}).get("excluded_table_items"):
            warnings.append("invalid_table_units_excluded")
    if any(
        isinstance(block, dict) and block.get("source_boundary_reason") == "text_layer_unmappable"
        for block in document_ir.get("blocks") or []
    ) or (
        isinstance(table_page_safety, dict)
        and bool(table_page_safety.get("ocr_unverified_page_numbers"))
    ) or bool((table_page_alignment or {}).get("ocr_unverified_page_numbers")):
        warnings.append(contract.WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED)
    return warnings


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
    visual_progress_callback: Any = None,
    _coverage_rebuilt: bool = False,
) -> dict[str, Any]:
    from app.services import document_distillation_ir_service as ir_engine
    from app.services import document_distillation_scope as scope_engine
    from app.services.document_distillation_pipeline import build_source_packet
    from app.services.document_source_coverage_service import build_source_coverage_ledger
    from app.services.document_visual_structure_service import prepare_document_ir_visual_structures
    from app.services.document_table_page_safety_service import filter_parse_result_for_table_page_safety

    # Keep parsed unchanged for raw-artifact persistence. A malformed excluded
    # table must never reach IR normalization or source packet construction.
    ir_parsed = filter_parse_result_for_table_page_safety(parsed)
    missing_raw_pages = set(((getattr(parsed, "metadata", None) or {}).get("page_coverage") or {}).get("missing_page_numbers", []))
    if missing_raw_pages:
        from copy import deepcopy
        ir_parsed = deepcopy(ir_parsed)
        for page in ir_parsed.pages:
            if page.get("page_no") in missing_raw_pages:
                page["text"] = ""
        ir_parsed.text = "\n\n".join(p.get("text", "") for p in ir_parsed.pages if p.get("text"))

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
    source_packet, ingestion_report = build_source_packet(manifest, ir_parsed)
    document_ir = ir_engine.build_document_ir(
        manifest=manifest,
        source_packet=source_packet,
        parsed=ir_parsed,
        source_path=source_path,
    )
    document_ir["parse_run_id"] = parse_run_id
    visual_structure_shadow = None
    if (getattr(parsed, "metadata", None) or {}).get("reused_saved_mineru"):
        # A migration rebuild uses the saved parser facts only. Optional visual
        # model extraction belongs to an explicitly requested fresh parse.
        pass
    elif not (getattr(parsed, "metadata", None) or {}).get("table_page_safety"):
        # Page-isolated projections already exclude visual structures. Do not
        # rescan the PDF and attempt visual reconstruction of excluded pages.
        document_ir, visual_structure_shadow = prepare_document_ir_visual_structures(
            conn,
            source_path=source_path,
            source_document_id=str(document["doc_id"]),
            document_ir=document_ir,
            raw_ocr_payload=(getattr(ir_parsed, "metadata", None) or {}).get("structured_content"),
            progress_callback=visual_progress_callback,
        )
    else:
        from app.services.document_visual_structure_service import prepare_failed_table_suggestions
        visual_structure_shadow = prepare_failed_table_suggestions(
            conn, source_path=source_path, source_document_id=str(document["doc_id"]),
            document_ir=document_ir,
            raw_ocr_payload=(getattr(parsed, "metadata", None) or {}).get("structured_content") or {},
            table_page_safety=parsed.metadata["table_page_safety"],
            progress_callback=visual_progress_callback,
        )
    # Check the units that will actually be persisted, after table filtering,
    # normalization and cross-page merging. Raw provider pages are insufficient.
    from app.parsing.page_coverage import ir_content_pages
    from app.services.document_parse_orchestrator_service import check_pdf_page_coverage, validate_parse_result
    covered = ir_content_pages(document_ir)
    receipt = check_pdf_page_coverage(source_path=source_path, result=parsed, plan=parse_plan,
                                      covered_pages=covered, retry=not _coverage_rebuilt)
    if receipt and parsed.parse_status != "failed" and not _coverage_rebuilt and (receipt["missing_page_numbers"] or any(
        p["retry_count"] and p["page_no"] not in covered for p in receipt["pages"]
    )):
        # A retry changes parser facts, so rebuild every derived layer together.
        validate_parse_result(source_path=source_path, plan=parse_plan, result=parsed,
                              allow_table_page_degradation=True)
        return _build_ir_bundle(conn=conn, source_path=source_path, document=document,
                                parse_run_id=parse_run_id, parsed=parsed, parse_plan=parse_plan,
                                parse_policy_snapshot=parse_policy_snapshot, created_by=created_by,
                                visual_progress_callback=visual_progress_callback, _coverage_rebuilt=True)
    if receipt:
        document_ir["page_coverage"] = receipt
        ir_engine.rebuild_document_ir_derived_fields(document_ir)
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
        "table_page_safety": (getattr(parsed, "metadata", None) or {}).get(
            "table_page_safety"
        ),
        "table_page_alignment": (getattr(parsed, "metadata", None) or {}).get(
            "table_page_alignment"
        ),
    }


# ── Projection staging ───────────────────────────────────────────────


def _embedding_identity_from_settings() -> dict[str, Any]:
    """Freeze the complete embedding identity used by Projection v3."""
    from app.core.config import get_settings

    settings = get_settings()
    try:
        return contract.embedding_identity(
            model=getattr(settings, "embedding_model_name", None),
            revision=getattr(settings, "embedding_model_revision", None),
            dimension=getattr(settings, "embedding_dim", None),
        )
    except ValueError as exc:
        raise CanonicalIngestError(
            contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
            "embedding_identity_incomplete",
            "model, revision and dimension are required",
        ) from exc


def _insert_structure_annotation_record(
    conn: Any,
    record: dict[str, Any],
    *,
    annotation: dict[str, Any],
) -> None:
    """Map the artifact repository record onto the additive Gate-1 schema."""
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO document_structure_annotations(
             annotation_id, source_document_id, parse_run_id, document_ir_hash,
             schema_version, ruleset_version, annotation_identity_hash,
             annotation_hash, status, artifact_path, metrics_json, created_at, updated_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'staged',%s,%s,%s,%s)""",
        (
            record["annotation_id"],
            record["source_document_id"],
            record["parse_run_id"],
            record["document_ir_hash"],
            record["schema_version"],
            record["ruleset_version"],
            record["annotation_identity_hash"],
            record["annotation_hash"],
            record["artifact_path"],
            dumps_json(record.get("metrics") or {}),
            now,
            now,
        ),
    )
    for node in annotation.get("structure_nodes") or []:
        execute(
            conn,
            """INSERT INTO document_structure_nodes(
                 structure_node_id, annotation_id, node_kind, parent_node_id,
                 label, level, path_json, source_kind, source_provenance_json,
                 eligibility, heading_block_id, start_page_number, end_page_number,
                 start_page_order_index, end_page_order_index,
                 start_source_unit_id, end_source_unit_id, created_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                node["structure_node_id"],
                record["annotation_id"],
                node["node_kind"],
                node.get("parent_node_id"),
                node.get("label"),
                node.get("level"),
                dumps_json(node.get("path_json") or []),
                node["source_kind"],
                dumps_json(node.get("source_provenance_json") or []),
                node["eligibility"],
                node.get("heading_block_id"),
                int(node["start_page_number"]),
                int(node["end_page_number"]),
                int(node["start_page_order"]),
                int(node["end_page_order"]),
                node["start_source_unit_id"],
                node["end_source_unit_id"],
                now,
            ),
        )


def _insert_retrieval_projection_record(conn: Any, record: dict[str, Any]) -> None:
    """Persist every immutable repository field, including write_token."""
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO document_retrieval_projections(
             projection_id, source_document_id, parse_run_id,
             structure_annotation_id, schema_version, projection_identity_hash,
             projection_hash, status, write_token, chunk_count, parent_count,
             stats_json, artifact_path, created_at, updated_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,'staged',%s,%s,%s,%s,%s,%s,%s)""",
        (
            record["projection_id"],
            record["source_document_id"],
            record["parse_run_id"],
            record["structure_annotation_id"],
            record["schema_version"],
            record["projection_identity_hash"],
            record["projection_hash"],
            record["write_token"],
            int(record.get("chunk_count") or 0),
            int(record.get("parent_count") or 0),
            dumps_json(record.get("stats") or {}),
            record["artifact_path"],
            now,
            now,
        ),
    )


def _projection_content_signature(projection: dict[str, Any]) -> str:
    """Compare deterministic content while excluding projection-scoped IDs.

    A repair must mint a new random projection ID; child and parent IDs embed
    that version ID by contract, so the ordinary projection hash necessarily
    changes.  This normalized signature preserves the nondeterminism guard over
    the actual facts, dual text, source refs and parent membership.
    """
    parents = {
        str(parent.get("semantic_parent_id") or ""): parent
        for parent in projection.get("semantic_parents") or []
    }
    chunk_source_keys = {
        str(chunk.get("chunk_id") or ""): {
            "source_unit_id": chunk.get("source_unit_id"),
            "window_index": chunk.get("window_index"),
        }
        for chunk in projection.get("chunks") or []
    }
    reading_groups = {}
    for group in projection.get("reading_groups") or []:
        stable = {k: v for k, v in group.items() if k not in {"group_id", "projection_id", "members"}}
        stable["members"] = [{k: v for k, v in member.items() if k != "chunk_id"} for member in group["members"]]
        reading_groups[group["group_id"]] = canonical_hash(stable)
    chunks = []
    for chunk in projection.get("chunks") or []:
        parent = parents.get(str(chunk.get("semantic_parent_id") or ""), {})
        source_ref = dict(chunk.get("source_ref") or {})
        source_ref.pop("projection_id", None)  # figure text refs bind their own version ID
        if "reading_group_id" in source_ref:
            source_ref["reading_group_id"] = reading_groups[source_ref["reading_group_id"]]
        chunks.append(
            {
                "chunk_order": int(chunk.get("chunk_order") or 0),
                "chunk_kind": chunk.get("chunk_kind"),
                "source_unit_id": chunk.get("source_unit_id"),
                "window_index": chunk.get("window_index"),
                "window_count": chunk.get("window_count"),
                "evidence_text_hash": chunk.get("evidence_text_hash"),
                "search_text_hash": chunk.get("search_text_hash"),
                "source_ref": source_ref,
                "section_path_json": chunk.get("section_path_json") or [],
                "structure_source_kind": chunk.get("structure_source_kind"),
                "parent_structure_identity": parent.get("structure_identity"),
                "parent_window_index": parent.get("parent_window_index"),
                "child_order_in_parent": chunk.get("child_order_in_parent"),
            }
        )
    return canonical_hash(
        {
            "schema_version": projection.get("schema_version"),
            "source_document_id": projection.get("source_document_id"),
            "parse_run_id": projection.get("parse_run_id"),
            "document_ir_hash": projection.get("document_ir_hash"),
            "annotation_hash": projection.get("annotation_hash"),
            "projection_identity_hash": projection.get("projection_identity_hash"),
            "reading_groups": list(reading_groups.values()),
            "chunks": chunks,
            "semantic_parents": [
                {
                    "structure_identity": parent.get("structure_identity"),
                    "structure_kind": parent.get("structure_kind"),
                    "parent_window_index": parent.get("parent_window_index"),
                    "token_count": parent.get("token_count"),
                    "children": [
                        chunk_source_keys.get(str(chunk_id), {})
                        for chunk_id in parent.get("child_chunk_ids") or []
                    ],
                }
                for parent in projection.get("semantic_parents") or []
            ],
            "excluded_units": projection.get("excluded_units") or [],
            "unit_coverage": [
                {
                    key: value
                    for key, value in item.items()
                    if key != "chunk_ids"
                }
                for item in projection.get("unit_coverage") or []
            ],
        }
    )


def _find_reusable_retrieval_projection(
    conn: Any,
    *,
    source_document_id: str,
    parse_run_id: str,
    projection_identity_hash: str,
) -> dict[str, Any] | None:
    """Return only a projection that an ordinary ingest may reuse.

    ``superseded`` is intentionally excluded: that state is historical and can
    become active again only through ``rollback_active_projection_pair`` after
    its complete artifact/index verification.
    """
    row = fetch_one(
        conn,
        """SELECT * FROM document_retrieval_projections
            WHERE source_document_id = %s AND parse_run_id = %s
              AND projection_identity_hash = %s
              AND status IN ('verified','active')
            ORDER BY created_at DESC LIMIT 1""",
        (source_document_id, parse_run_id, projection_identity_hash),
    )
    if row and str(row.get("status") or "") not in {"verified", "active"}:
        return None
    return row


def _find_projection_for_determinism_check(
    conn: Any,
    *,
    source_document_id: str,
    parse_run_id: str,
    projection_identity_hash: str,
) -> dict[str, Any] | None:
    """Load immutable history for repair comparison, never for reuse."""
    return fetch_one(
        conn,
        """SELECT * FROM document_retrieval_projections
            WHERE source_document_id = %s AND parse_run_id = %s
              AND projection_identity_hash = %s
              AND status IN ('verified','active','superseded')
            ORDER BY created_at DESC LIMIT 1""",
        (source_document_id, parse_run_id, projection_identity_hash),
    )


def _resolve_v3_derived_layers(
    conn: Any,
    *,
    claimed: dict[str, Any],
    document: dict[str, Any],
    document_ir: dict[str, Any],
    table_page_safety: dict[str, Any] | None,
    parse_run_id: str,
    parse_fact_identity_hash: str,
    operation: str,
    lease_owner_token: str,
    lease_epoch: int,
    projection_write_token: str,
    heartbeat: requests.LeaseHeartbeat,
    ocr_pages: list[int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build/reuse annotation then projection, recording every layer receipt."""
    from app.services.document_structure_annotation_service import (
        STRUCTURE_ANNOTATION_SCHEMA_VERSION,
        STRUCTURE_RULESET_VERSION,
        annotation_identity_hash,
        build_document_structure_annotation,
        new_annotation_id,
    )
    from app.services import document_structure_annotation_repository_service as annotation_repo
    from app.services import document_retrieval_projection_repository_service as projection_repo

    request_id = str(claimed["request_id"])
    doc_id = str(document["doc_id"])
    ir_hash = str(document_ir.get("ir_hash") or "").strip()
    if str(document_ir.get("schema_version") or "") != "document_ir/v3" or not ir_hash:
        raise CanonicalIngestError(
            contract.STAGE_STRUCTURE_ANNOTATED, "document_ir_v3_required", parse_run_id
        )
    annotation_identity = annotation_identity_hash(
        document_ir_hash=ir_hash,
        schema_version=STRUCTURE_ANNOTATION_SCHEMA_VERSION,
        ruleset_version=STRUCTURE_RULESET_VERSION,
    )
    heartbeat.fence(conn)
    requests.record_incremental_request_identity(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        requested_parse_fact_identity_hash=parse_fact_identity_hash,
        requested_annotation_identity_hash=annotation_identity,
        target_parse_run_id=parse_run_id,
    )

    annotation_row = fetch_one(
        conn,
        """SELECT * FROM document_structure_annotations
            WHERE source_document_id = %s AND parse_run_id = %s
              AND annotation_identity_hash = %s AND status = 'verified'
            ORDER BY created_at DESC LIMIT 1""",
        (doc_id, parse_run_id, annotation_identity),
    )
    if annotation_row:
        annotation = annotation_repo.load_structure_annotation(
            dict(annotation_row), document_ir=document_ir
        )
        annotation_outcome = "reused"
    else:
        annotation = build_document_structure_annotation(
            document_ir,
            source_document_id=doc_id,
            parse_run_id=parse_run_id,
            annotation_id=new_annotation_id(),
        )
        heartbeat.fence(conn)
        annotation_repo.persist_structure_annotation(
            annotation,
            projection_write_token=projection_write_token,
            conn=conn,
            find_by_identity=lambda db, run_id, identity: fetch_one(
                db,
                """SELECT * FROM document_structure_annotations
                    WHERE parse_run_id = %s AND annotation_identity_hash = %s
                      AND status = 'verified' ORDER BY created_at DESC LIMIT 1""",
                (run_id, identity),
            ),
            save_record=lambda db, record: _insert_structure_annotation_record(
                db, record, annotation=annotation
            ),
        )
        annotation_outcome = "built"

    requests.record_incremental_request_identity(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        target_structure_annotation_id=str(annotation["annotation_id"]),
    )
    annotation_inputs = {
        "parse_run_id": parse_run_id,
        "parse_fact_identity_hash": parse_fact_identity_hash,
        "document_ir_hash": ir_hash,
        "annotation_identity_hash": annotation_identity,
    }
    annotation_outputs = {
        "outcome": annotation_outcome,
        "annotation_id": annotation["annotation_id"],
        "annotation_hash": annotation["annotation_hash"],
        "schema_version": annotation["schema_version"],
    }
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_STRUCTURE_ANNOTATED,
        inputs=annotation_inputs,
        outputs=annotation_outputs,
    )
    conn.commit()

    embedding_identity = _embedding_identity_from_settings()
    from app.services.document_reading_group_service import READING_GROUP_POLICY
    from app.services.document_retrieval_projection_service import BODY_SOURCE_POLICY, TABLE_CONTINUATION_POLICY
    from app.services.document_structure_contract import FIGURE_CAPTION_POLICY, FIGURE_TEXT_POLICY
    projection_identity = projection_v3_identity_hash(
        document_ir_hash=ir_hash,
        annotation_hash=str(annotation["annotation_hash"]),
        chunk_policy={
            "tokenizer_version": contract.UNICODE_TOKENIZER_VERSION,
            "child_max_tokens": contract.CHILD_TOKEN_CAP,
            "token_overlap": contract.OVERSIZED_SENTENCE_OVERLAP_TOKENS,
            "parent_max_tokens": contract.PARENT_TOKEN_CAP,
            "sentence_boundary_policy": "unicode_sentence_then_oversized_token_window/v1",
            "reading_group_policy": READING_GROUP_POLICY,
            "body_source_policy": BODY_SOURCE_POLICY,
            "table_continuation_policy": TABLE_CONTINUATION_POLICY,
            "figure_text_policy": FIGURE_TEXT_POLICY,
            "figure_caption_policy": FIGURE_CAPTION_POLICY,
            **parser_self_description_chunk_policy(document_ir),
            **({EXCLUDED_PAGES: ocr_pages} if ocr_pages else {}),
        },
        lexical_analyzer_version=contract.LEXICAL_ANALYZER_VERSION,
        embedding_identity=embedding_identity,
        table_page_safety_hash=str((table_page_safety or {}).get("receipt_hash") or ""),
    )
    heartbeat.fence(conn)
    requests.record_incremental_request_identity(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        requested_projection_identity_hash=projection_identity,
    )

    projection_row = None
    if operation == contract.OPERATION_ENSURE:
        projection_row = _find_reusable_retrieval_projection(
            conn,
            source_document_id=doc_id,
            parse_run_id=parse_run_id,
            projection_identity_hash=projection_identity,
        )
    if projection_row:
        projection = projection_repo.load_retrieval_projection(
            dict(projection_row),
            document_ir=document_ir,
            structure_annotation=annotation,
        )
        projection_outcome = "reused"
        target_write_token = str(projection_row["write_token"])
    else:
        projection = build_kb_retrieval_projection_v3(
            document,
            document_ir,
            annotation,
            projection_id=new_projection_id(),
            embedding_identity=embedding_identity,
            table_page_safety=table_page_safety,
            ocr_excluded_pages=ocr_pages,
        )
        if str(projection.get("projection_identity_hash") or "") != projection_identity:
            raise CanonicalIngestError(
                contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
                "projection_identity_mismatch",
                str(projection.get("projection_id") or ""),
            )
        heartbeat.fence(conn)
        def identity_lookup(db: Any, source_id: str, run_id: str, identity: str):
            return _find_reusable_retrieval_projection(
                db,
                source_document_id=source_id,
                parse_run_id=run_id,
                projection_identity_hash=identity,
            )
        if operation == contract.OPERATION_PROJECTION_REPAIR:
            existing_projection_row = _find_projection_for_determinism_check(
                conn,
                source_document_id=doc_id,
                parse_run_id=parse_run_id,
                projection_identity_hash=projection_identity,
            )
            if existing_projection_row:
                existing_projection = projection_repo.load_retrieval_projection(
                    dict(existing_projection_row),
                    document_ir=document_ir,
                    structure_annotation=annotation,
                )
                if _projection_content_signature(existing_projection) != _projection_content_signature(
                    projection
                ):
                    raise CanonicalIngestError(
                        contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
                        "projection_nondeterministic",
                        projection_identity,
                    )
        projection_repo.persist_retrieval_projection(
            projection,
            projection_write_token=projection_write_token,
            conn=conn,
            # A repair intentionally mints new projection-scoped child IDs.
            # Its normalized content was checked above, so the repository's
            # raw projection-hash comparison is not the appropriate guard.
            find_by_identity=(
                None
                if operation == contract.OPERATION_PROJECTION_REPAIR
                else identity_lookup
            ),
            save_record=_insert_retrieval_projection_record,
        )
        projection_outcome = "built"
        target_write_token = projection_write_token

    requests.record_incremental_request_identity(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        target_projection_id=str(projection["projection_id"]),
    )
    projection_inputs = {
        "parse_run_id": parse_run_id,
        "annotation_id": annotation["annotation_id"],
        "annotation_hash": annotation["annotation_hash"],
        "projection_identity_hash": projection_identity,
        "embedding_identity": embedding_identity,
    }
    projection_outputs = {
        "outcome": projection_outcome,
        "projection_id": projection["projection_id"],
        "projection_hash": projection["projection_hash"],
        "projection_write_token": target_write_token,
        "chunk_count": len(projection.get("chunks") or []),
        "parent_count": len(projection.get("semantic_parents") or []),
        "schema_version": projection["schema_version"],
    }
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_RETRIEVAL_PROJECTION_BUILT,
        inputs=projection_inputs,
        outputs=projection_outputs,
    )
    conn.commit()
    return annotation, projection, {
        "annotation_outcome": annotation_outcome,
        "projection_outcome": projection_outcome,
        "projection_write_token": target_write_token,
        "annotation_inputs": annotation_inputs,
        "annotation_outputs": annotation_outputs,
        "projection_inputs": projection_inputs,
        "projection_outputs": projection_outputs,
    }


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


def _retrieval_payloads_v3(
    projection: dict[str, Any], *, write_token: str
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for chunk in projection.get("chunks") or []:
        payload = retrieval_payload_v3(
            chunk, projection_write_token=write_token, is_searchable=False
        )
        payload.update(
            {
                "window_index": chunk.get("window_index"),
                "window_count": chunk.get("window_count"),
                "section_path_json": chunk.get("section_path_json") or [],
                "structure_source_kind": chunk.get("structure_source_kind") or "unresolved",
                "lexical_analyzer_version": projection.get("lexical_analyzer_version"),
                "retrieval_tier": "canonical",
                "lifecycle_identity": None,
                "lifecycle_hash": None,
            }
        )
        payloads.append(payload)
    return payloads


def _stage_local_chunks_v3(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection: dict[str, Any],
    write_token: str,
) -> int:
    """Insert one exact v3 projection without touching another ID or epoch."""
    now = utc_now_iso()
    projection_id = str(projection["projection_id"])
    foreign = fetch_one(
        conn,
        """SELECT kb_chunk_id FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token IS DISTINCT FROM %s LIMIT 1""",
        (doc_id, parse_run_id, projection_id, write_token),
    )
    if foreign:
        raise CanonicalIngestError(
            contract.STAGE_LOCAL_PROJECTED, "stale_projection_writer", projection_id
        )
    for chunk in projection.get("chunks") or []:
        execute(
            conn,
            """INSERT INTO kb_chunks(
                 kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at,
                 parse_run_id, chunk_kind, page_order_index, unit_index, source_ref_json,
                 text_hash, projection_hash, projection_status, projection_write_token,
                 projection_id, structure_annotation_id, source_unit_id, semantic_parent_id,
                 child_order_in_parent, window_index, window_count, evidence_text, search_text,
                 evidence_text_hash, search_text_hash, section_path_json, structure_source_kind,
                 lexical_analyzer_version, retrieval_tier, lifecycle_identity, lifecycle_hash)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'staged',%s,
                      %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s)
               ON CONFLICT (kb_chunk_id) DO NOTHING""",
            (
                chunk["chunk_id"],
                doc_id,
                int(chunk["chunk_order"]),
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                chunk["evidence_text"],
                now,
                parse_run_id,
                chunk.get("chunk_kind"),
                chunk.get("page_order_index"),
                chunk.get("unit_index"),
                dumps_json(chunk.get("source_ref") or {}),
                chunk["evidence_text_hash"],
                projection["projection_hash"],
                write_token,
                projection_id,
                chunk["structure_annotation_id"],
                chunk["source_unit_id"],
                chunk.get("semantic_parent_id"),
                chunk.get("child_order_in_parent"),
                chunk.get("window_index"),
                chunk.get("window_count"),
                chunk["evidence_text"],
                chunk["search_text"],
                chunk["evidence_text_hash"],
                chunk["search_text_hash"],
                dumps_json(chunk.get("section_path_json") or []),
                chunk.get("structure_source_kind") or "unresolved",
                projection.get("lexical_analyzer_version"),
                "canonical",
                None,
                None,
            ),
        )
    row = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token = %s""",
        (doc_id, parse_run_id, projection_id, write_token),
    )
    count = int((row or {}).get("n") or 0)
    if count != len(projection.get("chunks") or []):
        raise CanonicalIngestError(
            contract.STAGE_LOCAL_PROJECTED,
            "local_staging_incomplete",
            f"{count}/{len(projection.get('chunks') or [])}",
        )
    return count


def _stage_pg_projection_v3(
    *, projection: dict[str, Any], write_token: str
) -> int:
    from app.retrieval.pg_fts import (
        list_retrieval_chunk_identities_by_run,
        upsert_retrieval_chunks,
    )

    parse_run_id = str(projection["parse_run_id"])
    projection_id = str(projection["projection_id"])
    existing = list_retrieval_chunk_identities_by_run(
        parse_run_id, source_scope="kb", projection_id=projection_id
    )
    if any(str(row.get("projection_write_token") or "") != write_token for row in existing):
        raise CanonicalIngestError(
            contract.STAGE_PG_STAGED, "stale_projection_writer", projection_id
        )
    payloads = _retrieval_payloads_v3(projection, write_token=write_token)
    written = upsert_retrieval_chunks(payloads, raise_on_error=True)
    if written != len(payloads):
        raise CanonicalIngestError(
            contract.STAGE_PG_STAGED, "pg_staging_incomplete", f"{written}/{len(payloads)}"
        )
    return written


def _stage_qdrant_projection_v3(
    *, projection: dict[str, Any], write_token: str
) -> int:
    from app.retrieval.vector_qdrant import (
        scroll_qdrant_chunk_identities_by_run,
        upsert_semantic_chunks,
    )

    parse_run_id = str(projection["parse_run_id"])
    projection_id = str(projection["projection_id"])
    existing = scroll_qdrant_chunk_identities_by_run(
        parse_run_id, projection_id=projection_id
    )
    if existing is not None and any(
        str(row.get("projection_write_token") or "") != write_token for row in existing
    ):
        raise CanonicalIngestError(
            contract.STAGE_QDRANT_STAGED, "stale_projection_writer", projection_id
        )
    payloads = _retrieval_payloads_v3(projection, write_token=write_token)
    written = upsert_semantic_chunks(payloads, raise_on_error=True)
    if existing is not None and written != len(payloads):
        raise CanonicalIngestError(
            contract.STAGE_QDRANT_STAGED,
            "qdrant_staging_incomplete",
            f"{written}/{len(payloads)}",
        )
    return written


def _source_ref_hash(value: Any) -> str:
    if isinstance(value, str):
        value = loads_json(value, {})
    return canonical_hash(value if isinstance(value, dict) else {})


def _v3_identity_tuple(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(row.get("chunk_id") or row.get("kb_chunk_id") or ""),
        str(row.get("evidence_text_hash") or row.get("text_hash") or ""),
        str(row.get("search_text_hash") or ""),
        str(row.get("source_unit_id") or ""),
        str(row.get("semantic_parent_id") or ""),
        int(row["child_order_in_parent"])
        if row.get("child_order_in_parent") is not None
        else None,
        _source_ref_hash(row.get("source_ref") or row.get("source_ref_json")),
    )


def _validate_projection_parent_membership(projection: dict[str, Any]) -> None:
    chunks = {str(chunk["chunk_id"]): chunk for chunk in projection.get("chunks") or []}
    seen: set[str] = set()
    for parent in projection.get("semantic_parents") or []:
        parent_id = str(parent.get("semantic_parent_id") or "")
        child_ids = [str(value) for value in parent.get("child_chunk_ids") or []]
        if not parent_id or len(child_ids) != len(set(child_ids)):
            raise CanonicalIngestError(
                contract.STAGE_VERIFIED, "projection_parent_membership_mismatch", parent_id
            )
        for order, chunk_id in enumerate(child_ids):
            chunk = chunks.get(chunk_id)
            if (
                chunk is None
                or str(chunk.get("semantic_parent_id") or "") != parent_id
                or int(chunk.get("child_order_in_parent") or 0) != order
            ):
                raise CanonicalIngestError(
                    contract.STAGE_VERIFIED, "projection_parent_membership_mismatch", chunk_id
                )
            seen.add(chunk_id)
    declared = {
        chunk_id
        for chunk_id, chunk in chunks.items()
        if str(chunk.get("semantic_parent_id") or "")
    }
    if seen != declared:
        raise CanonicalIngestError(
            contract.STAGE_VERIFIED, "projection_parent_membership_mismatch", "coverage"
        )


def _verify_three_way_v3(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection: dict[str, Any],
    write_token: str,
    require_active_evidence: bool = False,
    require_verified_local: bool = False,
) -> dict[str, Any]:
    """Compare exact projection identities, plus literal evidence for active reads."""
    from app.core.config import get_settings
    from app.retrieval.pg_fts import list_retrieval_chunk_identities_by_run
    from app.retrieval.vector_qdrant import scroll_qdrant_chunk_identities_by_run

    validate_document_retrieval_projection_v3(projection)
    _validate_projection_parent_membership(projection)
    projection_id = str(projection["projection_id"])
    expected = {_v3_identity_tuple(chunk) for chunk in projection.get("chunks") or []}
    active_columns = ", evidence_text, projection_status" if require_active_evidence or require_verified_local else ""
    local_rows = fetch_all(
        conn,
        f"""SELECT kb_chunk_id, evidence_text_hash, search_text_hash, source_unit_id,
                   semantic_parent_id, child_order_in_parent, source_ref_json,
                   projection_id, projection_write_token{active_columns}
              FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token = %s""",
        (doc_id, parse_run_id, projection_id, write_token),
    )
    pg_rows = list_retrieval_chunk_identities_by_run(
        parse_run_id,
        source_scope="kb",
        projection_id=projection_id,
        projection_write_token=write_token,
        conn=conn,
    )
    settings = get_settings()
    qdrant_enabled = bool(settings.vector_backend == "qdrant" and settings.qdrant_url)
    qdrant_rows = (
        scroll_qdrant_chunk_identities_by_run(
            parse_run_id,
            projection_id=projection_id,
            projection_write_token=write_token,
        )
        if qdrant_enabled
        else None
    )
    if qdrant_enabled and qdrant_rows is None:
        raise CanonicalIngestError(
            contract.STAGE_VERIFIED, "qdrant_verification_unavailable", projection_id
        )
    comparisons = {
        "local": {_v3_identity_tuple(dict(row)) for row in local_rows},
        "pg": {_v3_identity_tuple(dict(row)) for row in pg_rows},
    }
    if qdrant_enabled:
        comparisons["qdrant"] = {_v3_identity_tuple(dict(row)) for row in qdrant_rows or []}
    problems = [name for name, identities in comparisons.items() if identities != expected]
    if problems:
        raise CanonicalIngestError(
            contract.STAGE_VERIFIED,
            "three_way_mismatch",
            ";".join(f"{name}:{len(comparisons[name])}!={len(expected)}" for name in problems),
        )
    if require_active_evidence or require_verified_local:
        expected_evidence = {chunk["chunk_id"]: chunk["evidence_text"] for chunk in projection["chunks"]}
        local_evidence = {
            row["kb_chunk_id"]: row["evidence_text"]
            for row in local_rows if row["projection_status"] == "verified"
        }
        if require_verified_local and local_evidence != expected_evidence:
            raise CanonicalIngestError(contract.STAGE_VERIFIED, "rollback_target_unavailable", "local_rows")
    if require_active_evidence:
        searchable = {row["chunk_id"] for row in pg_rows if row.get("is_searchable")}
        if local_evidence != expected_evidence or searchable != set(expected_evidence):
            raise CanonicalIngestError(contract.STAGE_VERIFIED, "active_evidence_mismatch", projection_id)
    return {
        "doc_id": doc_id,
        "parse_run_id": parse_run_id,
        "projection_id": projection_id,
        "structure_annotation_id": projection["structure_annotation_id"],
        "projection_identity_hash": projection["projection_identity_hash"],
        "projection_hash": projection["projection_hash"],
        "projection_write_token": write_token,
        "chunk_count": len(expected),
        "parent_count": len(projection.get("semantic_parents") or []),
        "local_count": len(comparisons["local"]),
        "pg_count": len(comparisons["pg"]),
        "qdrant_count": len(comparisons.get("qdrant", set())) if qdrant_enabled else None,
        "qdrant_enabled": qdrant_enabled,
    }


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

    pg_rows = list_retrieval_chunk_identities_by_run(
        parse_run_id,
        source_scope="kb",
        conn=conn,
    )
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
    projection_id: str | None = None,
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
    if not str(projection_id or "").strip():
        # The compatibility v2 projection has no projection identity.  The
        # vNext graph builder deliberately refuses a parse-only scope because
        # such graph rows could be cited across projection repairs.
        return {"graph_status": "not_applicable", "reason": "projection_scope_missing"}
    try:
        from app.services.trigraph_orchestrator import build_versioned_trigraph

        result = build_versioned_trigraph(
            conn,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection_id=str(projection_id or ""),
            projection_write_token=write_token,
        )
        return {"graph_status": "verified", **result}
    except Exception as exc:  # noqa: BLE001 - optional capability
        logger.warning("Tri-Graph staging failed for doc=%s run=%s: %s", doc_id, parse_run_id, exc)
        return {"graph_status": "failed", "error": str(exc)[:300]}


# ── Activation ───────────────────────────────────────────────────────


def _v3_verification_inputs(
    projection: dict[str, Any], *, write_token: str
) -> dict[str, Any]:
    return {
        "doc_id": projection["source_document_id"],
        "parse_run_id": projection["parse_run_id"],
        "projection_id": projection["projection_id"],
        "structure_annotation_id": projection["structure_annotation_id"],
        "projection_identity_hash": projection["projection_identity_hash"],
        "projection_write_token": write_token,
    }


def _mark_v3_projection_verified(
    conn: Any,
    *,
    annotation_id: str,
    projection_id: str,
) -> None:
    """Advance only the exact staged derived records after triple verification."""
    now = utc_now_iso()
    execute(
        conn,
        """UPDATE document_structure_annotations
              SET status = 'verified', verified_at = %s, updated_at = %s
            WHERE annotation_id = %s AND status = 'staged'""",
        (now, now, annotation_id),
    )
    annotation = fetch_one(
        conn,
        "SELECT status FROM document_structure_annotations WHERE annotation_id = %s",
        (annotation_id,),
    )
    if str((annotation or {}).get("status") or "") != "verified":
        raise CanonicalIngestError(
            contract.STAGE_VERIFIED, "annotation_identity_mismatch", annotation_id
        )
    execute(
        conn,
        """UPDATE document_retrieval_projections
              SET status = 'verified', verified_at = %s, updated_at = %s
            WHERE projection_id = %s AND status = 'staged'""",
        (now, now, projection_id),
    )
    projection = fetch_one(
        conn,
        "SELECT status FROM document_retrieval_projections WHERE projection_id = %s",
        (projection_id,),
    )
    if str((projection or {}).get("status") or "") not in {
        "verified",
        "active",
    }:
        raise CanonicalIngestError(
            contract.STAGE_VERIFIED, "projection_not_verified", projection_id
        )


def _supersede_active_projection(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection_id: str,
) -> int:
    """Retire one exact active projection and its PG rows under the document lock."""
    from app.retrieval.pg_fts import (
        set_retrieval_chunks_searchable_by_run,
        summarize_retrieval_chunk_scope_by_run,
    )

    active = fetch_one(
        conn,
        """SELECT projection_id, source_document_id, parse_run_id, write_token,
                  chunk_count, status, stats_json
             FROM document_retrieval_projections
            WHERE projection_id = %s AND source_document_id = %s AND parse_run_id = %s
            FOR UPDATE""",
        (projection_id, doc_id, parse_run_id),
    )
    write_token = str((active or {}).get("write_token") or "").strip()
    if not active or str(active.get("status") or "") != "active" or not write_token:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"active_projection:{parse_run_id}/{projection_id}",
        )
    try:
        expected_count = int(active["chunk_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"active_projection_count:{parse_run_id}/{projection_id}",
        ) from exc
    zero_count_is_safe = False
    if expected_count == 0:
        try:
            from app.services.document_table_page_safety_service import (
                validate_table_page_safety_receipt,
            )

            raw_stats = active.get("stats_json")
            stats = raw_stats if isinstance(raw_stats, dict) else loads_json(raw_stats, {})
            receipt = stats.get("table_page_safety") if isinstance(stats, dict) else None
            validate_table_page_safety_receipt(receipt)
            zero_count_is_safe = str(stats.get("table_page_safety_hash") or "") == str(
                receipt.get("receipt_hash") or ""
            )
        except (TypeError, ValueError):
            zero_count_is_safe = False
    if expected_count < 0 or (expected_count == 0 and not zero_count_is_safe):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"active_projection_count:{parse_run_id}/{projection_id}",
        )

    scope_rows = summarize_retrieval_chunk_scope_by_run(
        parse_run_id,
        projection_id=projection_id,
        projection_write_token=write_token,
        source_scope="kb",
        conn=conn,
    )
    canonical_count = 0
    scoped_count = 0
    if not scope_rows and expected_count != 0:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"active_projection_pg_scope:{parse_run_id}/{projection_id}",
        )
    for row in scope_rows:
        try:
            row_count = int(row.get("row_count") or 0)
        except (TypeError, ValueError) as exc:
            raise CanonicalIngestError(
                contract.STAGE_ACTIVATED,
                "projection_scope_mismatch",
                f"active_projection_pg_count:{parse_run_id}/{projection_id}",
            ) from exc
        tier = str(row.get("retrieval_tier") or "").strip()
        if (
            str(row.get("doc_id") or "").strip() != doc_id
            or str(row.get("lifecycle_status") or "").strip() != "active"
            or row.get("is_searchable") is not True
            or row_count <= 0
            or tier not in {"canonical", "semantic_search_unit"}
        ):
            raise CanonicalIngestError(
                contract.STAGE_ACTIVATED,
                "projection_scope_mismatch",
                f"active_projection_pg_scope:{parse_run_id}/{projection_id}",
            )
        scoped_count += row_count
        if tier == "canonical":
            canonical_count += row_count
    if canonical_count != expected_count:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"active_projection_canonical_rows:{canonical_count}/{expected_count}",
        )

    updated = set_retrieval_chunks_searchable_by_run(
        parse_run_id,
        projection_id=projection_id,
        projection_write_token=write_token,
        source_scope="kb",
        searchable=False,
        lifecycle_status="superseded",
        conn=conn,
    )
    if int(updated) != scoped_count:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"superseded_pg_rows:{updated}/{scoped_count}",
        )

    now = utc_now_iso()
    retired = fetch_one(
        conn,
        """UPDATE document_retrieval_projections
              SET status = 'superseded', superseded_at = %s, updated_at = %s
            WHERE projection_id = %s AND source_document_id = %s AND parse_run_id = %s
              AND write_token = %s AND status = 'active'
        RETURNING projection_id, parse_run_id, write_token, status""",
        (now, now, projection_id, doc_id, parse_run_id, write_token),
    )
    if (
        not retired
        or str(retired.get("projection_id") or "") != projection_id
        or str(retired.get("parse_run_id") or "") != parse_run_id
        or str(retired.get("write_token") or "") != write_token
        or str(retired.get("status") or "") != "superseded"
    ):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"superseded_projection:{parse_run_id}/{projection_id}",
        )
    return int(updated)


def activate_projection_pair(
    conn: Any,
    *,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    doc_id: str,
    parse_run_id: str,
    projection: dict[str, Any],
    write_token: str,
    warning_codes: list[str],
    graph_status: str,
    graph_stats: dict[str, Any] | None = None,
    request_status: str = contract.REQUEST_SUCCESS,
) -> dict[str, Any]:
    """Atomically activate the exact parse/projection pair under its request fence."""
    from app.retrieval.pg_fts import set_retrieval_chunks_searchable_by_run

    projection_id = str(projection.get("projection_id") or "")
    if (
        str(projection.get("source_document_id") or "") != doc_id
        or str(projection.get("parse_run_id") or "") != parse_run_id
    ):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_scope_mismatch", projection_id
        )
    validate_document_retrieval_projection_v3(projection)
    document = fetch_one(
        conn,
        """SELECT doc_id, source_file_id, active_parse_run_id,
                  active_retrieval_projection_id, current_ingest_request_id
             FROM kb_documents WHERE doc_id = %s FOR UPDATE""",
        (doc_id,),
    )
    if not document:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "document_missing", doc_id)
    if str(document.get("current_ingest_request_id") or "") != request_id:
        raise requests.LeaseLost(request_id, reason="current_request_changed")
    request_row = requests.assert_lease(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
    )

    from app.services.text_supplement_service import guard_activation
    from app.services.text_supplement_contract import SupplementError

    try:
        guard_activation(
            conn, {**dict(request_row), "source_document_id": doc_id, "request_id": request_id}, parse_run_id
        )
    except SupplementError as exc:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, exc.code, dumps_json(exc.detail)) from exc

    current_parse = str(document.get("active_parse_run_id") or "")
    current_projection = str(document.get("active_retrieval_projection_id") or "")
    expected_parse = str(request_row.get("expected_old_active_parse_run_id") or "")
    expected_projection = str(
        request_row.get("expected_old_active_retrieval_projection_id") or ""
    )
    if current_parse != expected_parse or current_projection != expected_projection:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "active_pointer_changed",
            f"{current_parse}/{current_projection}",
        )
    if str(request_row.get("operation_kind") or "") == contract.OPERATION_PROJECTION_REPAIR:
        if current_parse != parse_run_id:
            raise CanonicalIngestError(
                contract.STAGE_ACTIVATED,
                "projection_repair_target_not_active",
                parse_run_id,
            )

    target = fetch_one(
        conn,
        """SELECT * FROM document_retrieval_projections
            WHERE projection_id = %s FOR UPDATE""",
        (projection_id,),
    )
    if not target:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_not_verified", projection_id
        )
    if (
        str(target.get("source_document_id") or "") != doc_id
        or str(target.get("parse_run_id") or "") != parse_run_id
        or str(target.get("structure_annotation_id") or "")
        != str(projection.get("structure_annotation_id") or "")
    ):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_scope_mismatch", projection_id
        )
    if str(target.get("write_token") or "") != write_token:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "stale_projection_writer", projection_id
        )
    if str(target.get("status") or "") not in {"verified", "active"}:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_not_verified", projection_id
        )
    if (
        str(target.get("projection_identity_hash") or "")
        != str(projection.get("projection_identity_hash") or "")
        or str(target.get("projection_hash") or "")
        != str(projection.get("projection_hash") or "")
        or int(target.get("chunk_count") or 0) != len(projection.get("chunks") or [])
        or int(target.get("parent_count") or 0)
        != len(projection.get("semantic_parents") or [])
    ):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_scope_mismatch", projection_id
        )
    annotation = fetch_one(
        conn,
        """SELECT status FROM document_structure_annotations
            WHERE annotation_id = %s AND source_document_id = %s AND parse_run_id = %s""",
        (projection["structure_annotation_id"], doc_id, parse_run_id),
    )
    if str((annotation or {}).get("status") or "") != "verified":
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "annotation_identity_mismatch",
            str(projection["structure_annotation_id"]),
        )

    verification = _verify_three_way_v3(
        conn,
        doc_id=doc_id,
        parse_run_id=parse_run_id,
        projection=projection,
        write_token=write_token,
    )
    try:
        contract.replay_stage_receipt(
            requests.load_stage_receipts(request_row).get(contract.STAGE_VERIFIED),
            stage=contract.STAGE_VERIFIED,
            request_id=request_id,
            lease_owner_token=lease_owner_token,
            lease_epoch=lease_epoch,
            inputs=_v3_verification_inputs(projection, write_token=write_token),
            outputs=verification,
        )
    except contract.ReceiptReplayError as exc:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "projection_receipt_mismatch", str(exc)
        ) from exc

    repair_meta = None
    projection_rule_replay = {}
    cell_text_readback = None
    if request_row.get("structure_repair_id"):
        repair_meta = fetch_one(
            conn,
            "SELECT * FROM document_structure_repairs WHERE repair_id=%s",
            (request_row["structure_repair_id"],),
        )
        if (repair_meta or {}).get("repair_kind") == "page_text":
            from app.services.document_page_text_repair_service import PageTextRepairError, guard_page_text_activation

            try:
                guard_page_text_activation(conn, dict(request_row), parse_run_id, projection, dict(repair_meta))
            except PageTextRepairError as exc:
                raise CanonicalIngestError(contract.STAGE_ACTIVATED, exc.code) from exc

        elif (repair_meta or {}).get("repair_kind") == "table":
            from app.services import document_local_table_repair as local

            payload = loads_json(repair_meta.get("repair_payload_json"), {})
            if local.is_local_payload(payload):
                try:
                    projection_rule_replay = local.guard_activation(
                        conn, _load_document(conn, doc_id), request_row, parse_run_id,
                        projection, repair_meta, payload,
                    )
                    if local.cell_text.is_cell_edit(payload['edit']):
                        from app.services.document_table_cell_readback import read_pair

                        old = read_pair(conn, doc_id, current_parse, current_projection, state='active')
                        new = read_pair(conn, doc_id, parse_run_id, projection_id,
                                        state='verified', expected_projection=projection)
                        if (old['projection_hash'] != payload['base']['base_projection_hash']
                                or old['ir_hash'] != payload['base']['base_document_ir_hash']
                                or old['raw_artifact_hash'] != payload['base']['raw_artifact_hash']
                                or new['raw_artifact_hash'] != old['raw_artifact_hash']
                                or new['write_token'] != write_token):
                            local.cell_text.reject('readback_pair_changed')
                        cell_text_readback = {'old': old, 'new': new}
                except local.DocumentStructureRepairError as exc:
                    raise CanonicalIngestError(contract.STAGE_ACTIVATED, exc.code) from exc

    if current_projection and current_projection != projection_id:
        _supersede_active_projection(
            conn,
            doc_id=doc_id,
            parse_run_id=current_parse,
            projection_id=current_projection,
        )
    if str(target.get("status") or "") != "active":
        execute(
            conn,
            """UPDATE document_retrieval_projections
                  SET status = 'active', activated_at = %s, updated_at = %s
                WHERE projection_id = %s AND status = 'verified'""",
            (utc_now_iso(), utc_now_iso(), projection_id),
        )
    execute(
        conn,
        """UPDATE kb_chunks SET projection_status = 'verified'
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token = %s""",
        (doc_id, parse_run_id, projection_id, write_token),
    )
    pg_searchable = set_retrieval_chunks_searchable_by_run(
        parse_run_id,
        projection_id=projection_id,
        projection_write_token=write_token,
        source_scope="kb",
        searchable=True,
        lifecycle_status="active",
        conn=conn,
    )
    local_verified = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token = %s AND projection_status = 'verified'""",
        (doc_id, parse_run_id, projection_id, write_token),
    )
    expected_count = len(projection.get("chunks") or [])
    if int((local_verified or {}).get("n") or 0) != expected_count or int(pg_searchable) != expected_count:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED,
            "projection_scope_mismatch",
            f"searchable_rows:{int((local_verified or {}).get('n') or 0)}/{pg_searchable}/{expected_count}",
        )

    availability = (
        contract.AVAILABILITY_READY_WITH_WARNINGS if warning_codes else contract.AVAILABILITY_READY
    )
    execute(
        conn,
        f"""UPDATE kb_documents
              SET active_parse_run_id = %s,
                  active_retrieval_projection_id = %s,
                  latest_parse_run_id = %s,
                  active_projection_hash = %s,
                  retrieval_tier = 'canonical',
                  lifecycle_identity = NULL,
                  lifecycle_hash = NULL,
                  index_status = 'success', parse_status = 'success', is_searchable = TRUE,
                  availability_state = %s, ingest_warning_codes_json = %s,
                  current_ingest_request_id = {'current_ingest_request_id' if cell_text_readback else 'NULL'}, active_job_id = NULL,
                  last_ingest_stage = %s, last_parse_error_text = NULL,
                  last_index_error_text = NULL,
                  graph_status = %s, graph_entity_count = COALESCE(%s, graph_entity_count),
                  graph_domain = COALESCE(%s, graph_domain), graph_domain_stale = FALSE,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            parse_run_id,
            projection_id,
            parse_run_id,
            projection["projection_hash"],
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
        "UPDATE document_parse_runs SET graph_status = %s, updated_at = %s WHERE parse_run_id = %s",
        (
            graph_status if graph_status in contract.GRAPH_STATUSES else "not_applicable",
            utc_now_iso(),
            parse_run_id,
        ),
    )
    if (repair_meta or {}).get("repair_kind") == "text_supplement":
        from app.services.text_supplement_service import audit

        frozen_ir = ir_repo.load_document_ir(conn, parse_run_id)["document_ir"]
        audit(
            conn,
            "served",
            request_row["structure_repair_id"],
            doc_id,
            {
                "parse_run_id": parse_run_id,
                "projection_id": projection_id,
                "operations": frozen_ir.get("text_supplement_operations") or [],
            },
            str(request_row.get("created_by") or "system"),
        )
    from app.services.document_identity_service import refresh_after_activation
    refresh_after_activation(conn, doc_id)
    from app.services.document_distillation_lifecycle_service import (
        reconcile_reuploaded_source_document,
    )

    reconciliation = reconcile_reuploaded_source_document(
        conn, new_source_document_id=doc_id
    )
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_ACTIVATED,
        inputs={
            "expected_old_parse_run_id": expected_parse or None,
            "expected_old_projection_id": expected_projection or None,
            "target_parse_run_id": parse_run_id,
            "target_projection_id": projection_id,
        },
        outputs={
            "projection_hash": projection["projection_hash"],
            "availability_state": availability,
            "local_searchable_count": expected_count,
            "pg_searchable_count": int(pg_searchable),
            "document_knowledge_reconciliation": reconciliation,
            **({"projection_rule_replay": projection_rule_replay} if projection_rule_replay else {}),
            **({"cell_text_pre_cutover_readback": cell_text_readback} if cell_text_readback else {}),
        },
    )
    if not cell_text_readback:
        requests.finish_request_fenced(
            conn,
            request_id=request_id,
            lease_owner_token=lease_owner_token,
            lease_epoch=lease_epoch,
            status=request_status,
        )
    return {
        "availability_state": availability,
        "active_parse_run_id": parse_run_id,
        "active_retrieval_projection_id": projection_id,
        "excluded_page_numbers": list(
            ((projection.get("stats") or {}).get("table_page_safety") or {}).get(
                "excluded_page_numbers"
            )
            or []
        ),
        "document_knowledge_reconciliation": reconciliation,
        "verification": verification,
        **({"cell_text_readback": cell_text_readback} if cell_text_readback else {}),
    }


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
                  last_parse_error_text = NULL,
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
    from app.services.document_identity_service import refresh_after_activation
    refresh_after_activation(conn, doc_id)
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
    requests.finish_request_fenced(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        status=request_status,
    )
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


def _parse_ocr_quality(conn: Any, doc_id: str, parse_run_id: str) -> dict | None:
    row = fetch_one(
        conn,
        "SELECT ocr_quality_json FROM document_parse_runs WHERE parse_run_id = %s AND source_document_id = %s",
        (parse_run_id, doc_id),
    )
    return (row or {}).get("ocr_quality_json")


def _candidate_pdf_ocr_quality(conn: Any, doc_id: str, parse_run_id: str, bundle: dict) -> dict:
    if (bundle.get("manifest") or {}).get("structure_repair_id"):
        base = fetch_one(
            conn,
            """SELECT base.ocr_quality_json
                 FROM document_parse_runs candidate
                 JOIN document_structure_repairs repair ON repair.repair_id = candidate.structure_repair_id
                     AND repair.source_document_id = candidate.source_document_id
                 JOIN document_parse_runs base ON base.parse_run_id = repair.base_parse_run_id
                     AND base.source_document_id = candidate.source_document_id
                WHERE candidate.parse_run_id = %s AND candidate.source_document_id = %s
                  AND repair.repair_kind = 'text_supplement'""",
            (parse_run_id, doc_id),
        )
        if base is not None:
            # A legacy base without a receipt served all pages. Persist that
            # decision explicitly, including when rebuilding an older supplement.
            return loads_json(base["ocr_quality_json"], None) or {"outcome": "ok", "hits": []}
    return check_document_ir(bundle["document_ir"], is_pdf=True)


def _rollback_ocr_warnings(document: dict, quality: dict | None) -> str:
    warnings = set(loads_json(document.get("ingest_warning_codes_json"), []) or [])
    warnings.discard(REJECT_CODE)
    warnings.discard(PARTIAL_CODE)
    if unreliable_pages(quality):
        warnings.add(PARTIAL_CODE)
    return dumps_json(sorted(warnings))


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
        "SELECT doc_id, active_parse_run_id, ingest_warning_codes_json FROM kb_documents WHERE doc_id = %s FOR UPDATE",
        (doc_id,),
    )
    if not document:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "document_missing", doc_id)
    if str(document.get("active_parse_run_id") or "") != str(expected_current_active_parse_run_id or ""):
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "active_pointer_changed", doc_id)
    target = fetch_one(
        conn,
        """SELECT parse_run_id, parse_status, graph_status, ocr_quality_json FROM document_parse_runs
            WHERE parse_run_id = %s AND source_document_id = %s""",
        (target_parse_run_id, doc_id),
    )
    if not target or str(target.get("parse_status")) not in {"success", "partial"}:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "rollback_target_not_verified", target_parse_run_id)
    quality = target.get("ocr_quality_json")
    if (quality or {}).get("outcome") == UNRELIABLE:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, REJECT_CODE, REPLACE_SOURCE_MESSAGE)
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
                  ingest_warning_codes_json = %s,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            target_parse_run_id,
            _document_graph_status(str(target.get("graph_status") or "not_applicable")),
            contract.AVAILABILITY_READY_WITH_WARNINGS,
            _rollback_ocr_warnings(document, quality),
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


def prepare_projection_pair_switch(
    conn: Any,
    *,
    doc_id: str,
    target_parse_run_id: str,
    target_projection_id: str,
    lock_projection: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any], dict[str, Any]]:
    """Verify artifacts and index membership before a package takes the document lock."""
    from app.services import document_retrieval_projection_repository_service as projection_repo
    from app.services import document_structure_annotation_repository_service as annotation_repo

    quality = _parse_ocr_quality(conn, doc_id, target_parse_run_id)
    if (quality or {}).get("outcome") == UNRELIABLE:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, REJECT_CODE, REPLACE_SOURCE_MESSAGE)
    target = fetch_one(
        conn,
        """SELECT * FROM document_retrieval_projections
            WHERE projection_id = %s AND source_document_id = %s AND parse_run_id = %s
              AND status IN ('verified','superseded')""" + (" FOR UPDATE" if lock_projection else ""),
        (target_projection_id, doc_id, target_parse_run_id),
    )
    if not target:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", target_projection_id
        )
    annotation_row = fetch_one(
        conn,
        """SELECT * FROM document_structure_annotations
            WHERE annotation_id = %s AND source_document_id = %s AND parse_run_id = %s
              AND status = 'verified'""",
        (target["structure_annotation_id"], doc_id, target_parse_run_id),
    )
    if not annotation_row:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", target_projection_id
        )
    try:
        annotation = annotation_repo.load_structure_annotation(dict(annotation_row))
        projection = projection_repo.load_retrieval_projection(
            dict(target), structure_annotation=annotation
        )
        if unreliable_pages(quality) != (projection.get("chunk_policy") or {}).get(EXCLUDED_PAGES, []):
            raise ValueError("projection_ocr_pages_mismatch")
    except ValueError as exc:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", str(exc)
        ) from exc
    verification = _verify_three_way_v3(
        conn,
        doc_id=doc_id,
        parse_run_id=target_parse_run_id,
        projection=projection,
        write_token=str(target["write_token"]),
        require_verified_local=True,
    )
    expected_count = int(target.get("chunk_count") or 0)
    if (
        expected_count != len(projection.get("chunks") or [])
        or int(target.get("parent_count") or 0)
        != len(projection.get("semantic_parents") or [])
    ):
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", "record_counts"
        )
    return target, quality, projection, verification


def rollback_active_projection_pair(
    conn: Any,
    *,
    doc_id: str,
    target_parse_run_id: str,
    target_projection_id: str,
    expected_current_active_parse_run_id: str,
    expected_current_active_projection_id: str,
    actor: str = "system",
    refresh_identity: bool = True,
    prepared: tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Rollback only to an exact verified projection pair; never infer a target."""
    from app.retrieval.pg_fts import set_retrieval_chunks_searchable_by_run

    document = fetch_one(
        conn,
        """SELECT doc_id, active_parse_run_id, active_retrieval_projection_id, ingest_warning_codes_json
             FROM kb_documents WHERE doc_id = %s FOR UPDATE""",
        (doc_id,),
    )
    if not document:
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "document_missing", doc_id)
    if (
        str(document.get("active_parse_run_id") or "")
        != str(expected_current_active_parse_run_id or "")
        or str(document.get("active_retrieval_projection_id") or "")
        != str(expected_current_active_projection_id or "")
    ):
        raise CanonicalIngestError(contract.STAGE_ACTIVATED, "active_pointer_changed", doc_id)
    if prepared is None:
        prepared = prepare_projection_pair_switch(
            conn, doc_id=doc_id, target_parse_run_id=target_parse_run_id,
            target_projection_id=target_projection_id, lock_projection=True,
        )
    else:
        point_in_time_target = fetch_one(
            conn,
            """SELECT * FROM document_retrieval_projections
                 WHERE projection_id=%s AND source_document_id=%s AND parse_run_id=%s
                   AND status IN ('verified','superseded') FOR UPDATE""",
            (target_projection_id, doc_id, target_parse_run_id),
        )
        if point_in_time_target != prepared[0]:
            raise CanonicalIngestError(contract.STAGE_ACTIVATED, "rollback_target_changed", target_projection_id)
    target, quality, projection, verification = prepared
    expected_count = int(target.get("chunk_count") or 0)
    local_verified = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
              AND projection_write_token = %s AND projection_status = 'verified'""",
        (doc_id, target_parse_run_id, target_projection_id, target["write_token"]),
    )
    if int((local_verified or {}).get("n") or 0) != expected_count:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", "local_rows"
        )
    current_parse = str(document.get("active_parse_run_id") or "")
    current_projection = str(document.get("active_retrieval_projection_id") or "")
    if current_projection and current_projection != target_projection_id:
        _supersede_active_projection(
            conn,
            doc_id=doc_id,
            parse_run_id=current_parse,
            projection_id=current_projection,
        )
    pg_count = set_retrieval_chunks_searchable_by_run(
        target_parse_run_id,
        projection_id=target_projection_id,
        projection_write_token=str(target["write_token"]),
        source_scope="kb",
        searchable=True,
        lifecycle_status="active",
        conn=conn,
    )
    if int(pg_count) != expected_count:
        raise CanonicalIngestError(
            contract.STAGE_ACTIVATED, "rollback_target_unavailable", "pg_rows"
        )
    # The DB trigger rejects every ordinary superseded -> active update.  Open
    # its transaction-local gate only here, after the exact rollback target has
    # passed artifact, annotation, three-way index, count, and pointer checks.
    rollback_reactivation = str(target.get("status") or "") == "superseded"
    if rollback_reactivation:
        execute(
            conn,
            "SELECT set_config('yxdp2.allow_projection_rollback_reactivation', 'on', true)",
        )
    execute(
        conn,
        """UPDATE document_retrieval_projections
              SET status = 'active', activated_at = %s, updated_at = %s
            WHERE projection_id = %s AND source_document_id = %s AND parse_run_id = %s
              AND write_token = %s AND status IN ('verified','superseded')""",
        (
            utc_now_iso(),
            utc_now_iso(),
            target_projection_id,
            doc_id,
            target_parse_run_id,
            str(target["write_token"]),
        ),
    )
    if rollback_reactivation:
        execute(
            conn,
            "SELECT set_config('yxdp2.allow_projection_rollback_reactivation', 'off', true)",
        )
    parse_row = fetch_one(
        conn,
        "SELECT graph_status FROM document_parse_runs WHERE parse_run_id = %s",
        (target_parse_run_id,),
    ) or {}
    execute(
        conn,
        """UPDATE kb_documents
              SET active_parse_run_id = %s,
                  active_retrieval_projection_id = %s,
                  active_projection_hash = %s,
                  retrieval_tier = 'canonical',
                  lifecycle_identity = NULL,
                  lifecycle_hash = NULL,
                  graph_status = %s,
                  availability_state = %s,
                  ingest_warning_codes_json = %s,
                  index_status = 'success', parse_status = 'success', is_searchable = TRUE,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (
            target_parse_run_id,
            target_projection_id,
            projection["projection_hash"],
            _document_graph_status(str(parse_row.get("graph_status") or "not_applicable")),
            contract.AVAILABILITY_READY_WITH_WARNINGS,
            _rollback_ocr_warnings(document, quality),
            doc_id,
        ),
    )
    if refresh_identity:
        from app.services.document_identity_service import refresh_after_activation

        refresh_after_activation(conn, doc_id)
    logger.info(
        "Rolled back doc=%s active pair %s/%s -> %s/%s by %s",
        doc_id,
        expected_current_active_parse_run_id,
        expected_current_active_projection_id,
        target_parse_run_id,
        target_projection_id,
        actor,
    )
    return {
        "doc_id": doc_id,
        "active_parse_run_id": target_parse_run_id,
        "active_retrieval_projection_id": target_projection_id,
        "verification": verification,
    }


def _locked_active_pair(conn, doc_id):
    row = fetch_one(conn, """SELECT active_parse_run_id, active_retrieval_projection_id
        FROM kb_documents WHERE doc_id=%s FOR UPDATE""", (doc_id,)) or {}
    return {'parse_run_id': row.get('active_parse_run_id'),
            'projection_id': row.get('active_retrieval_projection_id')}


def _cell_text_post_cutover(conn, *, doc_id, request_id, owner_token, lease_epoch):
    """Finish a committed cell edit only after independent active/retained reads.

    The pre-cutover receipt is committed with the pointer while the request is
    still running. A reclaimed request can resume here without staging again.
    """
    from app.services.document_table_cell_readback import verify_retained_pair

    fence = dict(request_id=request_id, lease_owner_token=owner_token, lease_epoch=lease_epoch)
    row = requests.assert_lease(conn, **fence)
    actual = _locked_active_pair(conn, doc_id)

    def fail(code, observed, current, rollback_status):
        failure = {'code': code, 'observed_pair': observed, 'actual_pair': current,
                   'rollback_status': rollback_status}
        requests.finish_request_fenced(conn, **fence, status=contract.REQUEST_FAILED,
                                      failure_stage=contract.STAGE_ACTIVATED, failure_code=code,
                                      failure_detail=dumps_json(failure))
        conn.commit()
        return {'status': 'failed', 'stage': contract.STAGE_ACTIVATED, **failure}

    try:
        receipt = requests.load_stage_receipts(row)[contract.STAGE_ACTIVATED]
        inputs, outputs = receipt['inputs'], receipt['outputs']
        contract.replay_stage_receipt(receipt, stage=contract.STAGE_ACTIVATED, request_id=request_id,
                                      lease_epoch=receipt['lease_epoch'], inputs=inputs, outputs=outputs)
        pre = outputs['cell_text_pre_cutover_readback']
        old, new = pre['old'], pre['new']
        old_pair = {key: old[key] for key in ('parse_run_id', 'projection_id')}
        new_pair = {key: new[key] for key in ('parse_run_id', 'projection_id')}
        if (old_pair != {'parse_run_id': row['expected_old_active_parse_run_id'],
                         'projection_id': row['expected_old_active_retrieval_projection_id']}
                or new_pair != {'parse_run_id': row['target_parse_run_id'], 'projection_id': row['target_projection_id']}):
            raise ValueError('pair_changed')
    except (KeyError, ValueError, TypeError):
        return fail('local_table_cell_readback_pair_changed', actual, actual, 'skipped_invalid_pre_cutover_receipt')

    def record(extra):
        requests.record_stage(conn, **fence, stage=contract.STAGE_ACTIVATED,
                              inputs=inputs, outputs={**outputs, **extra})

    if outputs.get('cell_text_rollback_committed_pair') == old_pair:
        prior = outputs['cell_text_cutover_failure']
        if actual != old_pair:
            return fail(prior['code'], prior['observed_pair'], actual, 'rolled_back_then_advanced')
        try:
            verify_retained_pair(conn, doc_id, old, state='active')
        except Exception as exc:
            conn.rollback()
            actual = _locked_active_pair(conn, doc_id)
            return fail(prior['code'], prior['observed_pair'], actual,
                        'rollback_or_readback_failed:' + getattr(exc, 'code', type(exc).__name__))
        return fail(prior['code'], prior['observed_pair'], actual, 'restored_and_verified')

    try:
        if actual != new_pair:
            raise CanonicalIngestError(contract.STAGE_ACTIVATED, 'active_pointer_changed')
        verify_retained_pair(conn, doc_id, new, state='active')
        verify_retained_pair(conn, doc_id, old, state='superseded')
        record({'cell_text_post_cutover_readback': pre})
        requests.finish_request_fenced(conn, **fence, status=contract.REQUEST_SUCCESS)
        conn.commit()
        return {'status': 'success', 'parse_run_id': new_pair['parse_run_id'],
                'projection_id': new_pair['projection_id'], 'chunk_count': new['chunk_count'],
                'availability_state': outputs['availability_state'], 'cell_text_readback': pre}
    except requests.LeaseLost:
        raise
    except Exception as exc:
        code = getattr(exc, 'code', 'local_table_cell_post_cutover_readback_failed')
        failed_pair = actual
        conn.rollback()

    # Re-lock after releasing the failed read transaction. Never roll back a
    # third party's publication, even if it happened during the failed read.
    actual = _locked_active_pair(conn, doc_id)
    rollback_status = 'skipped_active_pair_changed'
    if actual == new_pair:
        try:
            requests.assert_lease(conn, **fence)
            verify_retained_pair(conn, doc_id, old, state='superseded')
            rollback_active_projection_pair(
                conn, doc_id=doc_id, target_parse_run_id=old_pair['parse_run_id'],
                target_projection_id=old_pair['projection_id'],
                expected_current_active_parse_run_id=new_pair['parse_run_id'],
                expected_current_active_projection_id=new_pair['projection_id'],
            )
            verify_retained_pair(conn, doc_id, old, state='active')
            record({'cell_text_cutover_failure': {'code': code, 'observed_pair': failed_pair},
                    'cell_text_rollback_committed_pair': old_pair})
            conn.commit()
            actual = _locked_active_pair(conn, doc_id)
            if actual != old_pair:
                rollback_status = 'rolled_back_then_advanced'
            else:
                verify_retained_pair(conn, doc_id, old, state='active')
                rollback_status = 'restored_and_verified'
        except requests.LeaseLost:
            raise
        except Exception as exc:
            conn.rollback()
            actual = _locked_active_pair(conn, doc_id)
            rollback_status = 'rollback_or_readback_failed:' + getattr(exc, 'code', type(exc).__name__)

    return fail(code, failed_pair, actual, rollback_status)


# ── Failure bookkeeping (D8) ─────────────────────────────────────────


def _settle_ocr_projection(
    conn: Any, *, doc_id: str, parse_run_id: str, request_id: str,
    owner_token: str, lease_epoch: int, heartbeat: requests.LeaseHeartbeat,
    quality: dict | None, chunk_count: int, warning_codes: list[str], defer_receipt: bool,
    cutover_blocked_reason: str | None,
) -> dict | None:
    if quality is None:
        return None
    pages = unreliable_pages(quality)
    if pages and chunk_count:
        warning_codes.append(PARTIAL_CODE)
    heartbeat.fence(conn)
    if pages and not chunk_count and cutover_blocked_reason:
        if not defer_receipt:
            _persist_ocr_quality(conn, doc_id, parse_run_id, quality, chunk_count)
        requests.record_stage(
            conn, request_id=request_id, lease_owner_token=owner_token, lease_epoch=lease_epoch,
            stage=contract.STAGE_LOCAL_PROJECTED, inputs={"parse_run_id": parse_run_id},
            outputs={"outcome": "candidate_rejected", "ocr_quality": quality,
                     "blocked_reason": cutover_blocked_reason},
        )
        requests.finish_request_fenced(
            conn, request_id=request_id, lease_owner_token=owner_token, lease_epoch=lease_epoch,
            status=contract.REQUEST_FAILED, failure_stage=contract.STAGE_LOCAL_PROJECTED,
            failure_code=REJECT_CODE, failure_detail=parse_run_id,
        )
        _restore_document_state_after_shadow(conn, doc_id=doc_id)
        conn.commit()
        return {"request_id": request_id, "status": "failed", "code": REJECT_CODE,
                "parse_run_id": parse_run_id, "blocked_reason": cutover_blocked_reason}
    if not defer_receipt or pages and not chunk_count:
        _persist_ocr_quality(conn, doc_id, parse_run_id, quality, chunk_count)
    if not pages or chunk_count:
        return None
    if not _record_failure(
        conn, doc_id=doc_id, request_id=request_id, lease_owner_token=owner_token,
        lease_epoch=lease_epoch, stage=contract.STAGE_LOCAL_PROJECTED,
        code=REJECT_CODE, detail=parse_run_id,
    ):
        return {"request_id": request_id, "status": "fenced", "reason": "lease_lost"}
    conn.commit()
    return {"request_id": request_id, "status": "failed", "code": REJECT_CODE, "parse_run_id": parse_run_id}


def _persist_ocr_quality(conn: Any, doc_id: str, parse_run_id: str, quality: dict, chunk_count: int) -> None:
    if unreliable_pages(quality) and chunk_count:
        quality = {**quality, "outcome": PARTIAL}
    execute(conn, """UPDATE document_parse_runs SET ocr_quality_json=%s::jsonb
        WHERE parse_run_id=%s AND source_document_id=%s""",
        (dumps_json(quality), parse_run_id, doc_id))


def _record_failure(
    conn: Any,
    *,
    doc_id: str,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    stage: str,
    code: str,
    detail: str,
) -> bool:
    try:
        request_row = requests.assert_lease(
            conn,
            request_id=request_id,
            lease_owner_token=lease_owner_token,
            lease_epoch=lease_epoch,
        )
    except requests.LeaseLost:
        conn.rollback()
        return False
    document = fetch_one(
        conn,
        """SELECT active_parse_run_id, active_retrieval_projection_id, ingest_warning_codes_json, is_searchable
             FROM kb_documents WHERE doc_id = %s FOR UPDATE""",
        (doc_id,),
    ) or {}
    has_active = bool(str(document.get("active_parse_run_id") or "").strip())
    if code == REJECT_CODE:
        warnings = set(loads_json(document.get("ingest_warning_codes_json"), []) or [])
        warnings.add(REJECT_CODE)
        # Rejection concerns this candidate. A served legacy projection can
        # exist without an active parse-run pointer.
        serving = bool(document.get("is_searchable"))
        if serving and document.get("active_parse_run_id") == detail:
            projection_id = document.get("active_retrieval_projection_id")
            if projection_id:
                _supersede_active_projection(conn, doc_id=doc_id, parse_run_id=detail, projection_id=projection_id)
            execute(conn, """UPDATE kb_documents SET active_parse_run_id=NULL,
                active_retrieval_projection_id=NULL,active_projection_hash=NULL,latest_parse_run_id=%s
                WHERE doc_id=%s""", (detail, doc_id))
            warnings.discard(PARTIAL_CODE)
            serving = False
        execute(
            conn,
            """UPDATE kb_documents SET parse_status='success', index_status=%s,
                      availability_state=%s, is_searchable=%s, active_job_id=NULL,
                      ingest_warning_codes_json=%s, last_ingest_stage=%s,
                      last_parse_error_text=%s, last_index_error_text=%s, status_updated_at=NOW()
                WHERE doc_id=%s""",
            (
                "success" if serving else "failed",
                contract.AVAILABILITY_READY_WITH_WARNINGS if serving else contract.AVAILABILITY_FAILED,
                serving, dumps_json(sorted(warnings)), stage,
                None if serving else REPLACE_SOURCE_MESSAGE,
                REPLACE_SOURCE_MESSAGE if serving else None,
                doc_id,
            ),
        )
        requests.finish_request_fenced(
            conn, request_id=request_id, lease_owner_token=lease_owner_token,
            lease_epoch=lease_epoch, status=contract.REQUEST_FAILED,
            failure_stage=stage, failure_code=code, failure_detail=detail,
        )
        return True
    if has_active:
        warnings = loads_json(document.get("ingest_warning_codes_json"), []) or []
        if contract.WARNING_LATEST_REQUEST_FAILED not in warnings:
            warnings.append(contract.WARNING_LATEST_REQUEST_FAILED)
        # An existing active version stays fully available; only the *latest
        # attempt* failed, and that fact lives on the request row.
        execute(
            conn,
            """UPDATE kb_documents
                  SET parse_status = 'success',
                      availability_state = %s,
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
    execute(
        conn,
        """UPDATE document_retrieval_projections
              SET status = 'failed', failure_code = %s, failure_detail = %s,
                  failed_at = %s, updated_at = %s
            WHERE projection_id = %s AND write_token = %s AND status = 'staged'""",
        (
            code,
            str(detail)[:1000],
            utc_now_iso(),
            utc_now_iso(),
            request_row.get("target_projection_id"),
            contract.projection_write_token(request_id, lease_epoch),
        ),
    )
    execute(
        conn,
        """UPDATE document_structure_annotations
              SET status = 'failed', failure_code = %s, failure_detail = %s,
                  failed_at = %s, updated_at = %s
            WHERE annotation_id = %s AND status = 'staged'""",
        (
            code,
            str(detail)[:1000],
            utc_now_iso(),
            utc_now_iso(),
            request_row.get("target_structure_annotation_id"),
        ),
    )
    requests.finish_request_fenced(
        conn,
        request_id=request_id,
        lease_owner_token=lease_owner_token,
        lease_epoch=lease_epoch,
        status=contract.REQUEST_FAILED,
        failure_stage=stage,
        failure_code=code,
        failure_detail=detail,
    )
    return True


# ── Entry point ──────────────────────────────────────────────────────


def run_canonical_ingest(conn: Any, *, request_id: str, cancel_event: Any = None) -> dict[str, Any]:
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
        request_id=request_id, lease_owner_token=owner_token, lease_epoch=lease_epoch,
        **({"cancel_event": cancel_event} if cancel_event is not None else {}),
    ).start()

    try:
        # A cell edit may have committed its pointer just before a worker
        # disconnected. The receipt identifies the exact pending cutover.
        activated = requests.load_stage_receipts(claimed).get(contract.STAGE_ACTIVATED) or {}
        if (activated.get('outputs') or {}).get('cell_text_pre_cutover_readback'):
            stage = contract.STAGE_ACTIVATED
            return {'request_id': request_id, **_cell_text_post_cutover(
                conn, doc_id=doc_id, request_id=request_id, owner_token=owner_token, lease_epoch=lease_epoch,
            )}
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
        if source_path.suffix.lower() == ".doc":
            from app.parsing.anydoc_contract import ANYDOC_VERSION
            policy_snapshot = {**policy_snapshot, "binary_word_parser": f"anydoc/{ANYDOC_VERSION}/v1"}
            resolved = {**resolved, "snapshot": policy_snapshot}
        identity_hash = contract.parse_input_identity_hash(
            source_file_sha256=str(document.get("file_sha256") or ""),
            effective_parse_strategy=str(resolved["effective_strategy"]),
            parse_policy_snapshot=policy_snapshot,
        )
        parse_fact_identity_hash = contract.parse_fact_identity_hash(
            source_file_sha256=str(document.get("file_sha256") or ""),
            effective_parse_strategy=str(resolved["effective_strategy"]),
            parse_policy_snapshot=policy_snapshot,
        )

        parse_run_id, bundle, reused, parse_fact_identity_hash = _resolve_parse_run(
            conn,
            claimed=claimed,
            document=document,
            operation=operation,
            identity_hash=identity_hash,
            parse_fact_identity_hash=parse_fact_identity_hash,
            resolved_policy=resolved,
            source_path=source_path,
            owner_token=owner_token,
            lease_epoch=lease_epoch,
            write_token=write_token,
            heartbeat=heartbeat,
        )
        stage = contract.STAGE_IR_PERSISTED
        warning_codes = list(resolved["warning_codes"])
        document_ir = bundle["document_ir"]
        quality = _candidate_pdf_ocr_quality(conn, doc_id, parse_run_id, bundle) if is_pdf else None
        warning_codes.extend(
            _document_ir_warning_codes(
                document_ir,
                table_page_safety=bundle.get("table_page_safety"),
                table_page_alignment=bundle.get("table_page_alignment"),
            )
        )

        if str(document_ir.get("schema_version") or "") == "document_ir/v3":
            return _run_v3_projection_flow(
                conn,
                claimed=claimed,
                document=document,
                document_ir=document_ir,
                table_page_safety=bundle.get("table_page_safety"),
                parse_run_id=parse_run_id,
                parse_fact_identity_hash=parse_fact_identity_hash,
                operation=operation,
                owner_token=owner_token,
                lease_epoch=lease_epoch,
                request_write_token=write_token,
                heartbeat=heartbeat,
                warning_codes=warning_codes,
                resolved_policy=resolved,
                reused_parse_run=reused,
                ocr_quality=quality,
            )

        # Gate C also applies when OCR rejects every page before verification.
        # A configured disabled policy is an explicit administrator decision.
        if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
            blocked_reason = "shadow_mode_no_activation"
        elif not cutover_allowed(resolved.get("policy")):
            blocked_reason = "ocr_policy_not_configured"
        else:
            blocked_reason = None

        projection = build_document_retrieval_projection(
            filter_ir_for_ocr_quality(document_ir, unreliable_pages(quality)),
            source_document_id=doc_id,
            parse_run_id=parse_run_id,
            file_id=str(document.get("source_file_id") or ""),
            visibility_scope=str(document.get("visibility_scope") or "user"),
            owner_user_id=document.get("owner_user_id"),
            folder_id=document.get("folder_id"),
            doc_title=str(document.get("doc_title") or ""),
            doc_version=str(document.get("doc_version") or "uploaded"),
        )
        defer_ocr_receipt = bool(quality is not None and document.get("active_parse_run_id") == parse_run_id)
        failure = _settle_ocr_projection(conn, doc_id=doc_id, parse_run_id=parse_run_id,
            request_id=request_id, owner_token=owner_token, lease_epoch=lease_epoch,
            heartbeat=heartbeat, quality=quality, chunk_count=len(projection["chunks"]),
            warning_codes=warning_codes, defer_receipt=defer_ocr_receipt,
            cutover_blocked_reason=blocked_reason)
        if failure:
            return failure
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

        if blocked_reason:
            # Shadow: everything above is verified, but the pointer stays where
            # it is. Nothing rebuilt the parser a second time to get here.
            requests.finish_request_fenced(
                conn,
                request_id=request_id,
                lease_owner_token=owner_token,
                lease_epoch=lease_epoch,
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
        if defer_ocr_receipt:
            _persist_ocr_quality(conn, doc_id, parse_run_id, quality, local_count)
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
            "excluded_page_numbers": activation["excluded_page_numbers"],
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
        recorded = _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=exc.stage,
            code=exc.code,
            detail=exc.detail,
        )
        if not recorded:
            return {"request_id": request_id, "status": "fenced", "reason": "lease_lost"}
        conn.commit()
        logger.error("Canonical ingest failed doc=%s stage=%s code=%s", doc_id, exc.stage, exc.code)
        return {"request_id": request_id, "status": "failed", "stage": exc.stage, "code": exc.code}
    except EmptyProjectionError:
        conn.rollback()
        recorded = _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_LOCAL_PROJECTED,
            code=contract.FAILURE_EMPTY_PROJECTION,
            detail="",
        )
        if not recorded:
            return {"request_id": request_id, "status": "fenced", "reason": "lease_lost"}
        conn.commit()
        return {"request_id": request_id, "status": "failed", "code": contract.FAILURE_EMPTY_PROJECTION}
    except Exception as exc:  # noqa: BLE001 - any unexpected error is a terminal attempt
        conn.rollback()
        recorded = _record_failure(
            conn,
            doc_id=doc_id,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=stage,
            code=contract.FAILURE_INDEX_FAILED,
            detail=str(exc)[:500],
        )
        if not recorded:
            return {"request_id": request_id, "status": "fenced", "reason": "lease_lost"}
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


def _run_v3_projection_flow(
    conn: Any,
    *,
    claimed: dict[str, Any],
    document: dict[str, Any],
    document_ir: dict[str, Any],
    table_page_safety: dict[str, Any] | None,
    parse_run_id: str,
    parse_fact_identity_hash: str,
    operation: str,
    owner_token: str,
    lease_epoch: int,
    request_write_token: str,
    heartbeat: requests.LeaseHeartbeat,
    warning_codes: list[str],
    resolved_policy: dict[str, Any],
    reused_parse_run: bool,
    ocr_quality: dict | None = None,
) -> dict[str, Any]:
    """Continue a verified IR v3 through isolated staging and pair activation."""
    request_id = str(claimed["request_id"])
    doc_id = str(document["doc_id"])
    stage = contract.STAGE_STRUCTURE_ANNOTATED
    try:
        annotation, projection, layer = _resolve_v3_derived_layers(
            conn,
            claimed=claimed,
            document=document,
            document_ir=document_ir,
            table_page_safety=table_page_safety,
            parse_run_id=parse_run_id,
            parse_fact_identity_hash=parse_fact_identity_hash,
            operation=operation,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            projection_write_token=request_write_token,
            heartbeat=heartbeat,
            ocr_pages=unreliable_pages(ocr_quality),
        )
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=document_ir,
            structure_annotation=annotation,
        )
        defer_ocr_receipt = bool(ocr_quality is not None and document.get("active_parse_run_id") == parse_run_id)
        failure = _settle_ocr_projection(conn, doc_id=doc_id, parse_run_id=parse_run_id,
            request_id=request_id, owner_token=owner_token, lease_epoch=lease_epoch,
            heartbeat=heartbeat, quality=ocr_quality, chunk_count=len(projection.get("chunks") or []),
            warning_codes=warning_codes, defer_receipt=defer_ocr_receipt,
            cutover_blocked_reason=_projection_cutover_blocked_reason(operation, resolved_policy))
        if failure:
            return failure
        if not projection.get("chunks") and table_page_safety is None:
            raise CanonicalIngestError(
                contract.STAGE_LOCAL_PROJECTED, contract.FAILURE_EMPTY_PROJECTION, doc_id
            )
        projection_id = str(projection["projection_id"])
        write_token = str(layer["projection_write_token"])
        expected_count = len(projection.get("chunks") or [])
        stage_scope = {
            "parse_run_id": parse_run_id,
            "projection_id": projection_id,
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_write_token": write_token,
        }

        built_projection = layer["projection_outcome"] == "built"
        stage = contract.STAGE_LOCAL_PROJECTED
        heartbeat.fence(conn)
        if built_projection:
            local_count = _stage_local_chunks_v3(
                conn,
                doc_id=doc_id,
                parse_run_id=parse_run_id,
                projection=projection,
                write_token=write_token,
            )
        else:
            row = fetch_one(
                conn,
                """SELECT COUNT(*) AS n FROM kb_chunks
                    WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
                      AND projection_write_token = %s""",
                (doc_id, parse_run_id, projection_id, write_token),
            )
            local_count = int((row or {}).get("n") or 0)
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_LOCAL_PROJECTED,
            inputs=stage_scope,
            outputs={
                "outcome": "built" if built_projection else "reused",
                "chunk_count": local_count,
                "projection_hash": projection["projection_hash"],
            },
        )
        conn.commit()

        from app.retrieval.pg_fts import list_retrieval_chunk_identities_by_run

        stage = contract.STAGE_PG_STAGED
        heartbeat.fence(conn)
        if built_projection:
            pg_count = _stage_pg_projection_v3(
                projection=projection, write_token=write_token
            )
        else:
            pg_count = len(
                list_retrieval_chunk_identities_by_run(
                    parse_run_id,
                    source_scope="kb",
                    projection_id=projection_id,
                    projection_write_token=write_token,
                )
            )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_PG_STAGED,
            inputs=stage_scope,
            outputs={
                "outcome": "built" if built_projection else "reused",
                "pg_rows": pg_count,
            },
        )
        conn.commit()

        from app.retrieval.vector_qdrant import count_qdrant_points_by_run

        stage = contract.STAGE_QDRANT_STAGED
        heartbeat.fence(conn)
        if built_projection:
            qdrant_count = _stage_qdrant_projection_v3(
                projection=projection, write_token=write_token
            )
        else:
            qdrant_count = count_qdrant_points_by_run(
                parse_run_id,
                projection_id=projection_id,
                projection_write_token=write_token,
            )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_QDRANT_STAGED,
            inputs=stage_scope,
            outputs={
                "outcome": "built" if built_projection else "reused",
                "qdrant_points": qdrant_count,
            },
        )
        conn.commit()

        stage = contract.STAGE_GRAPH_STAGED
        heartbeat.fence(conn)
        if built_projection:
            graph = _stage_graph(
                conn,
                document=document,
                parse_run_id=parse_run_id,
                projection_id=projection_id,
                write_token=write_token,
                chunk_count=expected_count,
            )
            graph_outcome = "built"
        else:
            parse_graph = fetch_one(
                conn,
                "SELECT graph_status FROM document_parse_runs WHERE parse_run_id = %s",
                (parse_run_id,),
            ) or {}
            graph = {
                "graph_status": str(parse_graph.get("graph_status") or "not_applicable")
            }
            graph_outcome = "reused"
        if graph.get("graph_status") == "failed":
            warning_codes.append(contract.WARNING_GRAPH_FAILED)
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_GRAPH_STAGED,
            inputs=stage_scope,
            outputs={"outcome": graph_outcome, "graph_status": graph.get("graph_status")},
        )
        conn.commit()

        stage = contract.STAGE_VERIFIED
        heartbeat.fence(conn)
        verification = _verify_three_way_v3(
            conn,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection=projection,
            write_token=write_token,
        )
        _mark_v3_projection_verified(
            conn,
            annotation_id=str(annotation["annotation_id"]),
            projection_id=projection_id,
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_VERIFIED,
            inputs=_v3_verification_inputs(projection, write_token=write_token),
            outputs=verification,
        )
        conn.commit()

        if not structured_tables_trustworthy(resolved_policy["snapshot"]):
            warning_codes.extend(
                [contract.WARNING_OCR_NOT_AUTHORIZED, contract.WARNING_TABLE_STRUCTURE_UNVERIFIED]
                if resolved_policy["structure_capability_degraded"]
                else []
            )
        blocked_reason = _projection_cutover_blocked_reason(operation, resolved_policy)
        if blocked_reason:
            requests.finish_request_fenced(
                conn,
                request_id=request_id,
                lease_owner_token=owner_token,
                lease_epoch=lease_epoch,
                status=contract.REQUEST_PARTIAL,
                failure_stage=contract.STAGE_VERIFIED,
                failure_code=blocked_reason,
            )
            _restore_document_state_after_shadow(conn, doc_id=doc_id)
            conn.commit()
            return {
                "request_id": request_id,
                "status": "shadow_verified",
                "blocked_reason": blocked_reason,
                "parse_run_id": parse_run_id,
                "annotation_id": annotation["annotation_id"],
                "projection_id": projection_id,
                "chunk_count": expected_count,
                "verification": verification,
                "reused_parse_run": reused_parse_run,
                "annotation_outcome": layer["annotation_outcome"],
                "projection_outcome": layer["projection_outcome"],
            }

        stage = contract.STAGE_ACTIVATED
        heartbeat.fence(conn)
        if defer_ocr_receipt:
            _persist_ocr_quality(conn, doc_id, parse_run_id, ocr_quality, expected_count)
        activation = activate_projection_pair(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            doc_id=doc_id,
            parse_run_id=parse_run_id,
            projection=projection,
            write_token=write_token,
            warning_codes=warning_codes,
            graph_status=str(graph.get("graph_status") or "not_applicable"),
            graph_stats=graph,
        )
        if document.get("source_file_id"):
            execute(
                conn,
                "UPDATE files SET inline_context = NULL WHERE file_id = %s",
                (document["source_file_id"],),
            )
        conn.commit()
        post = {}
        if activation.get('cell_text_readback'):
            post = _cell_text_post_cutover(conn, doc_id=doc_id, request_id=request_id,
                                           owner_token=owner_token, lease_epoch=lease_epoch)
            if post['status'] != 'success':
                return {'request_id': request_id, **post}
        return {
            "request_id": request_id,
            "status": "success",
            "parse_run_id": parse_run_id,
            "annotation_id": annotation["annotation_id"],
            "projection_id": projection_id,
            "chunk_count": expected_count,
            "verification": activation["verification"],
            "availability_state": activation["availability_state"],
            "document_knowledge_reconciliation": activation[
                "document_knowledge_reconciliation"
            ],
            "warning_codes": sorted(set(warning_codes)),
            "reused_parse_run": reused_parse_run,
            "annotation_outcome": layer["annotation_outcome"],
            "projection_outcome": layer["projection_outcome"],
            **post,
        }
    except (CanonicalIngestError, requests.LeaseLost, EmptyProjectionError):
        raise
    except Exception as exc:  # noqa: BLE001 - retain the exact v3 stage in failure audit
        raise CanonicalIngestError(stage, contract.FAILURE_INDEX_FAILED, str(exc)[:500]) from exc


def _projection_cutover_blocked_reason(operation: str, resolved_policy: dict[str, Any]) -> str | None:
    if contract.unified_ingest_mode() != contract.MODE_ACTIVE:
        return "shadow_mode_no_activation"
    if operation != contract.OPERATION_STRUCTURE_REPAIR and not cutover_allowed(resolved_policy.get("policy")):
        return "ocr_policy_not_configured"
    return None


def _verified_projection_repair_identity(
    *, document: dict[str, Any], claimed: dict[str, Any], target_row: dict[str, Any],
    loaded: dict[str, Any], origin: dict[str, Any] | None,
) -> str:
    """Verify a pinned historical parse without changing current parse policy.

    The caller has already hash-verified the DB-pinned artifact generation and
    checked that the target is the document's active, successful parse run.
    Missing provenance is an error, never permission to guess an old version.
    """
    target = str(claimed.get("target_parse_run_id") or "")
    identity = str(target_row.get("parse_fact_identity_hash") or "")
    manifest, ir = loaded.get("manifest") or {}, loaded.get("document_ir") or {}
    source = {"source_document_id": document.get("doc_id"),
              "source_file_id": document.get("source_file_id"),
              "source_file_sha256": document.get("file_sha256")}
    requested = claimed.get("requested_parse_fact_identity_hash")
    if (not identity or (requested and requested != identity) or not origin
            or origin.get("request_id") != target_row.get("origin_ingest_request_id")
            or any(not v or manifest.get(k) != v or origin.get(k) != v for k, v in source.items())
            or any(target_row.get(k) != source[k] for k in ("source_file_id", "source_file_sha256"))
            or loaded.get("source_document_id") != source["source_document_id"]
            or ir.get("source_id") != source["source_document_id"]
            or ir.get("source_file_sha256") != source["source_file_sha256"]
            or any(value != target for value in (loaded.get("parse_run_id"), manifest.get("parse_run_id"), ir.get("parse_run_id")))
            or manifest.get("parse_plan_hash") != target_row.get("parse_plan_hash")
            or manifest.get("parse_policy_snapshot") != loads_json(target_row.get("parse_policy_snapshot_json"), {})):
        raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "projection_repair_parse_provenance_mismatch", target)
    receipt = requests.load_stage_receipts(origin).get(contract.STAGE_IR_PERSISTED) or {}
    inputs, outputs = receipt.get("inputs") or {}, receipt.get("outputs") or {}
    if (inputs.get("parse_run_id") != target or inputs.get("parse_fact_identity_hash") != identity
            or not ir.get("ir_hash") or outputs.get("document_ir_hash") != ir.get("ir_hash")
            or receipt.get("projection_write_token") != manifest.get("projection_write_token")):
        raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "projection_repair_parse_receipt_mismatch", target)
    contract.replay_stage_receipt(receipt, stage=contract.STAGE_IR_PERSISTED,
        request_id=str(origin["request_id"]), lease_epoch=int(receipt.get("lease_epoch", -1)),
        inputs=inputs, outputs=outputs)
    return identity


def _resolve_parse_run(
    conn: Any,
    *,
    claimed: dict[str, Any],
    document: dict[str, Any],
    operation: str,
    identity_hash: str,
    parse_fact_identity_hash: str,
    resolved_policy: dict[str, Any],
    source_path: Path,
    owner_token: str,
    lease_epoch: int,
    write_token: str,
    heartbeat: requests.LeaseHeartbeat,
) -> tuple[str, dict[str, Any], bool, str]:
    """Decide which parse run this request works on, parsing only when needed.

    * `projection_repair` → the pinned run; IR is loaded, never re-parsed.
    * `ensure` → re-use a verified run with the same identity when one exists.
    * `reparse` → always a brand new version, even for identical input (D2).
    """
    request_id = str(claimed["request_id"])
    doc_id = str(document["doc_id"])

    if operation == contract.OPERATION_STRUCTURE_REPAIR:
        repair_id = str(claimed.get("structure_repair_id") or "").strip()
        repair = fetch_one(
            conn,
            """SELECT repair_hash,base_parse_run_id,source_document_id,repair_kind,repair_payload_json
                 FROM document_structure_repairs WHERE repair_id=%s""",
            (repair_id,),
        )
        target = str((repair or {}).get("base_parse_run_id") or "").strip()
        expected_old = str(claimed.get("expected_old_active_parse_run_id") or "").strip()
        if (
            not repair_id
            or not target
            or str((repair or {}).get("source_document_id") or "") != doc_id
            or target != expected_old
            or target != str(document.get("active_parse_run_id") or "")
        ):
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED,
                "structure_repair_stale_active_parse",
                target,
            )
        base_run = fetch_one(
            conn,
            """SELECT parse_fact_identity_hash,base_parse_fact_identity_hash,
                      parse_plan_hash,parser_backend,parse_policy_snapshot_json,
                      source_file_id,source_file_sha256,parse_strategy
                 FROM document_parse_runs
                WHERE parse_run_id=%s AND source_document_id=%s
                  AND parse_status IN ('success','partial')""",
            (target, doc_id),
        )
        if not repair or not base_run:
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED,
                "structure_repair_stale_base",
                repair_id,
            )
        base_identity = str(
            base_run.get("base_parse_fact_identity_hash")
            or base_run.get("parse_fact_identity_hash")
            or ""
        )
        from app.services.document_local_table_repair import is_local_payload

        page_text_repair = repair.get("repair_kind") == "page_text"
        local_table = repair.get("repair_kind") == "table" and is_local_payload(
            loads_json(repair.get("repair_payload_json"), {}))
        text_supplement = repair.get("repair_kind") == "text_supplement"
        repair_outcome = "manual_structure_repair"
        repair_base_identity = base_identity
        if page_text_repair or local_table:
            from app.services.document_page_text_repair_service import REPAIR_SOURCE

            if page_text_repair:
                repair_outcome = REPAIR_SOURCE
            repair_base_identity = str(base_run.get("parse_fact_identity_hash") or "")
        if page_text_repair or local_table or text_supplement:
            frozen_policy = loads_json(base_run.get("parse_policy_snapshot_json"), {}) or {}
            frozen_strategy = base_run.get("parse_strategy")
            if (
                not base_identity or not repair_base_identity
                or base_run.get("source_file_id") != document.get("source_file_id")
                or base_run.get("source_file_sha256") != document.get("file_sha256")
                or not isinstance(frozen_policy, dict)
                or not frozen_strategy
                or frozen_policy.get("effective_strategy") != frozen_strategy
            ):
                if page_text_repair or local_table:
                    raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "page_repair_stale_base_identity")
                raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "structure_repair_stale_identity", target)
            # Successive supplements preserve the root identity of the parsed facts.
            if text_supplement and base_identity != contract.parse_fact_identity_hash(
                source_file_sha256=str(document.get("file_sha256") or ""),
                effective_parse_strategy=frozen_strategy,
                parse_policy_snapshot=frozen_policy,
            ):
                raise CanonicalIngestError(contract.STAGE_REQUEST_CREATED, "structure_repair_stale_identity", target)
            resolved_policy.update(
                snapshot=frozen_policy, effective_strategy=frozen_strategy,
                warning_codes=[], structure_capability_degraded=not structured_tables_trustworthy(frozen_policy),
            )
        elif not base_identity or base_identity != parse_fact_identity_hash:
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED,
                "structure_repair_stale_identity",
                target,
            )
        repair_identity = contract.structure_repair_parse_fact_identity_hash(
            base_parse_fact_identity_hash=repair_base_identity,
            repair_hash=str(repair.get("repair_hash") or ""),
        )
        parse_run_id = contract.new_parse_run_id()
        now = utc_now_iso()
        execute(
            conn,
            """INSERT INTO document_parse_runs(
                 parse_run_id,source_document_id,origin_ingest_request_id,
                 parse_input_identity_hash,parse_fact_identity_hash,
                 structure_repair_id,base_parse_fact_identity_hash,
                 parse_policy_snapshot_json,source_file_id,source_file_sha256,
                 parse_strategy,parser_backend,parse_plan_hash,parse_status,
                 graph_status,created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',
                      'not_applicable',%s,%s,%s)""",
            (
                parse_run_id,
                doc_id,
                request_id,
                repair_identity,
                repair_identity,
                repair_id,
                base_identity,
                dumps_json(resolved_policy["snapshot"]),
                document.get("source_file_id"),
                document.get("file_sha256"),
                str(resolved_policy["effective_strategy"]),
                str(base_run.get("parser_backend") or "unknown") + "," + repair_outcome,
                str(base_run.get("parse_plan_hash") or ""),
                str(claimed.get("created_by") or "system"),
                now,
                now,
            ),
        )
        requests.record_incremental_request_identity(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            requested_parse_fact_identity_hash=repair_identity,
            target_parse_run_id=parse_run_id,
        )
        execute(
            conn,
            "UPDATE kb_documents SET latest_parse_run_id=%s,status_updated_at=NOW() WHERE doc_id=%s",
            (parse_run_id, doc_id),
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_PARSER_COMPLETED,
            inputs={
                "parse_run_id": parse_run_id,
                "base_parse_run_id": target,
                "structure_repair_id": repair_id,
            },
            outputs={"outcome": repair_outcome, "parse_status": "success"},
        )
        conn.commit()
        try:
            from app.services.document_structure_repair_service import build_repaired_ir_bundle

            bundle = build_repaired_ir_bundle(
                conn,
                repair_id=repair_id,
                document=document,
                new_parse_run_id=parse_run_id,
            )
        except ValueError as exc:
            code = str(exc) or "structure_repair_build_failed"
            raise CanonicalIngestError(contract.STAGE_IR_PERSISTED, code, repair_id) from exc
        persisted = ir_repo.persist_document_ir(
            source_document_id=doc_id,
            parse_run_id=parse_run_id,
            projection_write_token=write_token,
            manifest=bundle["manifest"],
            source_packet=bundle["source_packet"],
            document_ir=bundle["document_ir"],
            structural_packet=bundle["structural_packet"],
            structure_map=bundle["structure_map"],
            raw_ocr_payload=bundle["raw_ocr_payload"],
            coverage_ledger=bundle["coverage_ledger"],
            visual_structure_shadow=bundle.get("visual_structure_shadow"),
            table_page_safety=bundle.get("table_page_safety"),
            table_page_alignment=bundle.get("table_page_alignment"),
        )
        from app.services.document_parse_orchestrator_service import persist_document_ir_rows, persist_page_coverage

        heartbeat.fence(conn)
        if page_text_repair or local_table:
            persist_page_coverage(conn, parse_run_id=parse_run_id, receipt=bundle["document_ir"].get("page_coverage"))
        persist_document_ir_rows(
            conn,
            parse_run_id=parse_run_id,
            document_ir=bundle["document_ir"],
            coverage_ledger=bundle["coverage_ledger"],
        )
        table_asset_hash = canonical_hash(
            [
                str(table.get("table_asset_hash") or "")
                for table in bundle["document_ir"].get("tables") or []
            ]
        )
        execute(
            conn,
            """UPDATE document_parse_runs
                  SET parse_status=%s,document_ir_hash=%s,
                      raw_artifact_hash=%s,table_asset_hash=%s,coverage_state_hash=%s,
                      artifact_paths_json=%s,updated_at=%s
                WHERE parse_run_id=%s""",
            (
                ("partial" if page_text_repair and (bundle["document_ir"].get("page_coverage") or {}).get("missing_page_numbers")
                 else "success"),
                str(bundle["document_ir"].get("ir_hash") or ""),
                persisted.get("raw_artifact_hash") or None,
                table_asset_hash,
                str(bundle["coverage_ledger"].get("coverage_state_hash") or ""),
                ir_repo.artifact_paths_json(persisted["artifact_paths"]),
                utc_now_iso(),
                parse_run_id,
            ),
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_IR_PERSISTED,
            inputs={
                "parse_run_id": parse_run_id,
                "parse_fact_identity_hash": repair_identity,
                "structure_repair_id": repair_id,
            },
            outputs={
                "outcome": "built",
                "document_ir_hash": str(bundle["document_ir"].get("ir_hash") or ""),
                "block_count": len(bundle["document_ir"].get("blocks") or []),
                "table_count": len(bundle["document_ir"].get("tables") or []),
            },
        )
        conn.commit()
        return parse_run_id, bundle, False, repair_identity

    def _record_reused_layers(
        run_id: str,
        document_ir: dict[str, Any],
        *,
        effective_identity_hash: str | None = None,
    ) -> None:
        reused_identity = str(effective_identity_hash or parse_fact_identity_hash)
        heartbeat.fence(conn)
        requests.record_incremental_request_identity(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            requested_parse_fact_identity_hash=reused_identity,
            target_parse_run_id=run_id,
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_PARSER_COMPLETED,
            inputs={
                "parse_run_id": run_id,
                "parse_fact_identity_hash": reused_identity,
            },
            outputs={"outcome": "reused", "parse_run_id": run_id},
        )
        requests.record_stage(
            conn,
            request_id=request_id,
            lease_owner_token=owner_token,
            lease_epoch=lease_epoch,
            stage=contract.STAGE_IR_PERSISTED,
            inputs={"parse_run_id": run_id, "parse_fact_identity_hash": reused_identity},
            outputs={
                "outcome": "reused",
                "document_ir_hash": str(document_ir.get("ir_hash") or ""),
            },
        )
        conn.commit()

    if operation == contract.OPERATION_PROJECTION_REPAIR:
        target = str(claimed.get("target_parse_run_id") or "").strip()
        if not target:
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED, "projection_repair_target_missing", request_id
            )
        if target != str(document.get("active_parse_run_id") or ""):
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED,
                "projection_repair_target_not_active",
                target,
            )
        target_row = fetch_one(
            conn,
            """SELECT parse_fact_identity_hash,origin_ingest_request_id,source_file_id,
                      source_file_sha256,parse_plan_hash,parse_policy_snapshot_json
                 FROM document_parse_runs
                WHERE parse_run_id = %s AND source_document_id = %s
                  AND parse_status IN ('success','partial')""",
            (target, doc_id),
        )
        if not target_row:
            raise CanonicalIngestError(
                contract.STAGE_REQUEST_CREATED, "parse_fact_identity_mismatch", target
            )
        loaded = ir_repo.load_document_ir(conn, target)
        origin = fetch_one(conn, "SELECT * FROM document_ingest_requests WHERE request_id=%s",
                           (target_row.get("origin_ingest_request_id"),))
        # A pinned repair rebuilds projections, not parse facts. The historical
        # identity is proved by its immutable IR and original ingest receipt;
        # today's parser version/configuration must not rename those facts.
        pinned_identity = _verified_projection_repair_identity(
            document=document, claimed=claimed, target_row=target_row, loaded=loaded, origin=origin,
        )
        _record_reused_layers(target, loaded["document_ir"], effective_identity_hash=pinned_identity)
        return target, loaded, True, pinned_identity

    if operation == contract.OPERATION_ENSURE:
        # A valid active manual repair is the served parse fact for this base
        # identity. Do not let a routine ensure select an older uncorrected run.
        active_repair = fetch_one(
            conn,
            """SELECT parse_run_id,parse_fact_identity_hash,base_parse_fact_identity_hash
                 FROM document_parse_runs
                WHERE parse_run_id=%s AND source_document_id=%s
                  AND structure_repair_id IS NOT NULL
                  AND parse_status IN ('success','partial')""",
            (str(document.get("active_parse_run_id") or ""), doc_id),
        )
        if (
            active_repair
            and str(active_repair.get("base_parse_fact_identity_hash") or "")
            == parse_fact_identity_hash
        ):
            loaded = ir_repo.load_document_ir(conn, str(active_repair["parse_run_id"]))
            _record_reused_layers(
                str(active_repair["parse_run_id"]),
                loaded["document_ir"],
                effective_identity_hash=str(active_repair.get("parse_fact_identity_hash") or ""),
            )
            return (
                str(active_repair["parse_run_id"]),
                loaded,
                True,
                str(active_repair.get("parse_fact_identity_hash") or ""),
            )
        if active_repair and resolved_policy.get("effective_strategy") == "mineru_table_first":
            raise CanonicalIngestError(
                contract.STAGE_PARSER_COMPLETED, "mineru_rebuild_preserve_manual_repair", doc_id
            )
        existing = fetch_one(
            conn,
            """SELECT parse_run_id, artifact_paths_json, document_ir_hash
                 FROM document_parse_runs
                WHERE source_document_id = %s
                  AND parse_fact_identity_hash = %s
                  AND parse_status IN ('success','partial')
                ORDER BY created_at DESC LIMIT 1""",
            (doc_id, parse_fact_identity_hash),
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
                _record_reused_layers(str(existing["parse_run_id"]), loaded["document_ir"])
                return (
                    str(existing["parse_run_id"]),
                    loaded,
                    True,
                    parse_fact_identity_hash,
                )

    # A request owns exactly one parse run. A recovered request (its earlier
    # attempt was killed before the run finished) resumes that run; an unfinished
    # run never has committed structure rows, so parsing into it again is safe.
    earlier = fetch_one(
        conn,
        "SELECT parse_run_id, parse_status FROM document_parse_runs WHERE origin_ingest_request_id = %s",
        (request_id,),
    )
    if earlier and earlier["parse_status"] != "queued":
        raise CanonicalIngestError(
            contract.STAGE_REQUEST_CREATED, "request_parse_run_already_finished", str(earlier["parse_run_id"])
        )
    # New version: create the row first so a crash still leaves an auditable
    # attempt, then parse, then fill in the facts.
    parse_run_id = str(earlier["parse_run_id"]) if earlier else contract.new_parse_run_id()
    now = utc_now_iso()
    if not earlier:
        execute(
            conn,
            """INSERT INTO document_parse_runs(
                 parse_run_id, source_document_id, origin_ingest_request_id, parse_input_identity_hash,
                 parse_fact_identity_hash,
                 parse_policy_snapshot_json, source_file_id, source_file_sha256, parse_strategy,
                 parse_status, graph_status, created_by, created_at, updated_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued','not_applicable',%s,%s,%s)""",
            (
                parse_run_id,
                doc_id,
                request_id,
                identity_hash,
                parse_fact_identity_hash,
                dumps_json(resolved_policy["snapshot"]),
                document.get("source_file_id"),
                document.get("file_sha256"),
                str(resolved_policy["effective_strategy"]),
                str(claimed.get("created_by") or "system"),
                now,
                now,
            ),
        )
    requests.record_incremental_request_identity(
        conn,
        request_id=request_id,
        lease_owner_token=owner_token,
        lease_epoch=lease_epoch,
        requested_parse_fact_identity_hash=parse_fact_identity_hash,
        target_parse_run_id=parse_run_id,
    )
    execute(
        conn,
        "UPDATE kb_documents SET latest_parse_run_id = %s, status_updated_at = NOW() WHERE doc_id = %s",
        (parse_run_id, doc_id),
    )
    conn.commit()

    saved = None
    if (operation == contract.OPERATION_ENSURE and resolved_policy["effective_strategy"] == "mineru_table_first"
        and document.get("active_parse_run_id")):
        previous = fetch_one(conn, "SELECT structure_repair_id, source_file_sha256 FROM document_parse_runs WHERE parse_run_id=%s AND source_document_id=%s",
                             (document["active_parse_run_id"], doc_id))
        if previous and str(previous.get("source_file_sha256") or "") == str(document.get("file_sha256") or ""):
            if previous.get("structure_repair_id"):
                raise CanonicalIngestError(contract.STAGE_PARSER_COMPLETED, "mineru_rebuild_preserve_manual_repair", doc_id)
            saved = ir_repo.load_document_ir(conn, str(document["active_parse_run_id"]))
            # An ensure only reaches parsing when the parse fact identity changed
            # (parser rules upgraded); the saved MinerU result of the same file is
            # re-read under the current rules instead of sending the file again.
            if not saved.get("raw_ocr_payload"):
                saved = None
    def record_progress(progress):
        heartbeat.check()
        requests.record_parse_progress(conn, request_id=request_id, lease_owner_token=owner_token,
                                       lease_epoch=lease_epoch, progress=progress)
        conn.commit()

    if saved is not None:
        from app.services.document_parse_orchestrator_service import replay_mineru_payload
        parsed, plan = replay_mineru_payload(source_path=source_path, raw_payload=saved["raw_ocr_payload"],
            expected_file_sha256=str(document["file_sha256"]), expected_raw_hash=str(saved["raw_artifact_hash"]))
        parsed.metadata["reused_parse_run_id"] = document["active_parse_run_id"]
    else:
        parsed, plan = _parse_source(
            source_path,
            effective_strategy=str(resolved_policy["effective_strategy"]),
            authorized=bool(resolved_policy["snapshot"].get("external_transmission_authorized")),
            trace={"doc_id": doc_id, "owner_user_id": document.get("owner_user_id")},
            progress_callback=record_progress,
            check_cancelled=heartbeat.check,
        )
    from app.services.document_parse_orchestrator_service import persist_page_coverage
    heartbeat.fence(conn)
    persist_page_coverage(conn, parse_run_id=parse_run_id,
                          receipt=(getattr(parsed, "metadata", None) or {}).get("page_coverage"))
    if parsed.parse_status == "failed" and ((getattr(parsed, "metadata", None) or {}).get("page_coverage") or {}).get("missing_page_numbers"):
        execute(conn, """UPDATE kb_documents SET total_pages=%s, parse_failed_pages=%s,
            ingest_warning_codes_json=%s WHERE doc_id=%s AND active_parse_run_id IS NULL""",
            (parsed.total_pages, parsed.parse_failed_pages, dumps_json(["page_content_missing"]), doc_id))
    conn.commit()
    if str(getattr(parsed, "parse_status", "")) == "failed" or not getattr(parsed, "pages", None):
        metadata = getattr(parsed, "metadata", None)
        failure_detail = (
            str(metadata.get("failure_reason") or metadata.get("error_code") or "")
            if isinstance(metadata, dict)
            else ""
        )
        raise CanonicalIngestError(
            contract.STAGE_PARSER_COMPLETED,
            contract.FAILURE_PARSE_FAILED,
            failure_detail or str(parsed.parse_status),
        )
    heartbeat.fence(conn)
    requests.record_stage(
        conn,
        request_id=request_id,
        lease_owner_token=owner_token,
        lease_epoch=lease_epoch,
        stage=contract.STAGE_PARSER_COMPLETED,
        inputs={
            "parse_run_id": parse_run_id,
            "identity_hash": identity_hash,
            "parse_fact_identity_hash": parse_fact_identity_hash,
        },
        outputs={
            "outcome": "built",
            "parse_status": parsed.parse_status,
            "total_pages": parsed.total_pages,
        },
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
        visual_progress_callback=heartbeat.check,
    )
    if parsed.parse_status == "failed":
        # The final IR check can discover total loss after parser admission.
        # Preserve page diagnostics, but never activate an empty replacement.
        heartbeat.fence(conn)
        persist_page_coverage(conn, parse_run_id=parse_run_id,
                              receipt=bundle["document_ir"].get("page_coverage"))
        execute(conn, """UPDATE kb_documents SET total_pages=%s, parse_failed_pages=%s,
            ingest_warning_codes_json=%s WHERE doc_id=%s AND active_parse_run_id IS NULL""",
            (parsed.total_pages, parsed.parse_failed_pages, dumps_json(["page_content_missing"]), doc_id))
        conn.commit()
        raise CanonicalIngestError(contract.STAGE_IR_PERSISTED, "page_content_missing", "document_no_usable_content")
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
        table_page_safety=bundle.get("table_page_safety"),
        table_page_alignment=bundle.get("table_page_alignment"),
    )
    from app.services.document_parse_orchestrator_service import persist_document_ir_rows

    heartbeat.fence(conn)
    persist_page_coverage(conn, parse_run_id=parse_run_id,
                          receipt=bundle["document_ir"].get("page_coverage"))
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
                  parse_fact_identity_hash = %s,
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
            parse_fact_identity_hash,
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
        inputs={"parse_run_id": parse_run_id, "parse_fact_identity_hash": parse_fact_identity_hash},
        outputs={
            "outcome": "built",
            "document_ir_hash": str(bundle["document_ir"].get("ir_hash") or ""),
            "block_count": len(bundle["document_ir"].get("blocks") or []),
            "table_count": len(bundle["document_ir"].get("tables") or []),
        },
    )
    conn.commit()
    return parse_run_id, bundle, False, parse_fact_identity_hash
