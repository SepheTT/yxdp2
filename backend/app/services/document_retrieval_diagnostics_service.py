"""Verified read models for document structure and retrieval diagnostics.

Both surfaces pin the active document/parse/annotation/projection tuple, load
only repository-owned artifacts, and re-check the tuple after validation. The
preview path delegates ranking to the retrieval gateway and never calls an
answer model.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one
from app.llm.embedding import embed_texts_with_status
from app.services.document_ir_repository_service import (
    DocumentIrRepositoryError,
    load_document_ir,
)
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    DocumentRetrievalGatewayError,
    RequestedScope,
    search as search_documents,
)
from app.services.document_retrieval_projection_repository_service import (
    RetrievalProjectionRepositoryError,
    load_retrieval_projection,
)
from app.services.document_structure_annotation_repository_service import (
    StructureAnnotationRepositoryError,
    load_structure_annotation,
)


DIAGNOSTICS_CONTRACT_VERSION = "document_retrieval_diagnostics/v1"
MAX_DIAGNOSTICS_LIMIT = 100
MAX_PREVIEW_QUERY_LENGTH = 2000
PREVIEW_CANDIDATE_BUDGET = 36
PREVIEW_CONTEXT_TOKEN_BUDGET = 3200
PREVIEW_DEADLINE_SECONDS = 3.5


class DocumentRetrievalDiagnosticsError(ValueError):
    def __init__(self, code: str, *, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def _cursor_secret() -> bytes:
    secret = str(get_settings().jwt_secret or "").strip()
    if not secret:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_cursor_secret_unavailable", status=503
        )
    return secret.encode("utf-8")


def _encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    signature = hmac.new(_cursor_secret(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + b"." + signature).decode("ascii").rstrip("=")


def _decode_cursor(value: str) -> dict[str, Any]:
    try:
        padded = str(value or "") + "=" * (-len(str(value or "")) % 4)
        encoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(encoded) < 33 or encoded[-33:-32] != b".":
            raise ValueError
        raw, signature = encoded[:-33], encoded[-32:]
        expected = hmac.new(_cursor_secret(), raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        return payload
    except (
        ValueError,
        TypeError,
        UnicodeError,
        binascii.Error,
        json.JSONDecodeError,
    ) as exc:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_cursor_invalid", status=400
        ) from exc


def _active_row(conn: Any, doc_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """SELECT d.doc_id AS source_document_id,d.doc_title,d.source_file_id,
                  d.active_parse_run_id AS parse_run_id,
                  d.active_retrieval_projection_id AS projection_id,
                  a.annotation_id,a.document_ir_hash,a.schema_version AS annotation_schema_version,
                  a.ruleset_version,a.annotation_identity_hash,a.annotation_hash,
                  a.artifact_path AS annotation_artifact_path,a.metrics_json,
                  p.schema_version AS projection_schema_version,
                  p.structure_annotation_id,p.projection_identity_hash,p.projection_hash,
                  p.artifact_path AS projection_artifact_path,p.write_token,
                  p.chunk_count,p.parent_count,p.stats_json
             FROM kb_documents d
             JOIN document_retrieval_projections p
               ON p.projection_id=d.active_retrieval_projection_id
              AND p.source_document_id=d.doc_id
              AND p.parse_run_id=d.active_parse_run_id
              AND p.status='active'
             JOIN document_structure_annotations a
               ON a.annotation_id=p.structure_annotation_id
              AND a.source_document_id=d.doc_id
              AND a.parse_run_id=d.active_parse_run_id
              AND a.status='verified'
            WHERE d.doc_id=%s""",
        (str(doc_id or "").strip(),),
    )


def _snapshot_identity(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        str(row.get(field) or "")
        for field in (
            "source_document_id",
            "parse_run_id",
            "annotation_id",
            "annotation_hash",
            "projection_id",
            "projection_hash",
        )
    )


def load_active_structural_snapshot(
    conn: Any,
    doc_id: str,
    *,
    verify_index: bool = False,
) -> dict[str, Any]:
    """Load one exact active tuple and reject artifact or pointer drift."""
    row = _active_row(conn, doc_id)
    if not row:
        exists = fetch_one(
            conn,
            "SELECT doc_id FROM kb_documents WHERE doc_id=%s",
            (str(doc_id or "").strip(),),
        )
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_active_projection_unavailable" if exists else "retrieval_diagnostics_document_not_found",
            status=409 if exists else 404,
        )
    try:
        loaded = load_document_ir(conn, str(row["parse_run_id"]))
        document_ir = loaded.get("document_ir") or {}
        annotation = load_structure_annotation(
            {
                "annotation_id": row.get("annotation_id"),
                "annotation_identity_hash": row.get("annotation_identity_hash"),
                "annotation_hash": row.get("annotation_hash"),
                "artifact_path": row.get("annotation_artifact_path"),
            },
            document_ir=document_ir,
        )
        projection = load_retrieval_projection(
            {
                "projection_id": row.get("projection_id"),
                "projection_identity_hash": row.get("projection_identity_hash"),
                "projection_hash": row.get("projection_hash"),
                "artifact_path": row.get("projection_artifact_path"),
            },
            document_ir=document_ir,
            structure_annotation=annotation,
        )
    except (
        DocumentIrRepositoryError,
        StructureAnnotationRepositoryError,
        RetrievalProjectionRepositoryError,
        ValueError,
    ) as exc:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_artifact_verification_failed", status=409
        ) from exc
    if (
        str(loaded.get("source_document_id") or "") != str(row["source_document_id"])
        or str(document_ir.get("parse_run_id") or row["parse_run_id"])
        != str(row["parse_run_id"])
        or str(document_ir.get("ir_hash") or "") != str(row["document_ir_hash"])
        or str(annotation.get("annotation_id") or "") != str(row["annotation_id"])
        or str(annotation.get("annotation_hash") or "") != str(row["annotation_hash"])
        or str(projection.get("projection_id") or "") != str(row["projection_id"])
        or str(projection.get("projection_hash") or "") != str(row["projection_hash"])
    ):
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_active_scope_mismatch", status=409
        )
    repeated = _active_row(conn, doc_id)
    if not repeated or _snapshot_identity(repeated) != _snapshot_identity(row):
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_version_changed", status=409
        )

    parity: dict[str, Any] | None = None
    if verify_index:
        try:
            from app.services.canonical_ingest_service import _verify_three_way_v3

            parity = _verify_three_way_v3(
                conn,
                doc_id=str(row["source_document_id"]),
                parse_run_id=str(row["parse_run_id"]),
                projection=projection,
                write_token=str(row.get("write_token") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - diagnostics must not return partial parity
            raise DocumentRetrievalDiagnosticsError(
                "retrieval_diagnostics_index_parity_failed", status=409
            ) from exc
    return {
        "row": dict(row),
        "document_ir": document_ir,
        "raw_ocr_payload": loaded.get("raw_ocr_payload"),
        "raw_artifact_hash": loaded.get("raw_artifact_hash"),
        "annotation": annotation,
        "projection": projection,
        "parity": parity,
    }


def _identity_payload(snapshot: dict[str, Any]) -> dict[str, str]:
    row = snapshot["row"]
    return {
        "source_document_id": str(row["source_document_id"]),
        "parse_run_id": str(row["parse_run_id"]),
        "annotation_id": str(row["annotation_id"]),
        "projection_id": str(row["projection_id"]),
        "document_ir_hash": str(row["document_ir_hash"]),
        "annotation_hash": str(row["annotation_hash"]),
        "projection_hash": str(row["projection_hash"]),
    }


def _cursor_offset(
    cursor: str | None,
    *,
    snapshot: dict[str, Any],
    view: str,
) -> int:
    if not cursor:
        return 0
    payload = _decode_cursor(cursor)
    if (
        payload.get("identity") != _identity_payload(snapshot)
        or str(payload.get("view") or "") != view
    ):
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_version_changed", status=409
        )
    return max(0, int(payload.get("offset") or 0))


def _next_cursor(
    *,
    snapshot: dict[str, Any],
    view: str,
    next_offset: int,
    total: int,
) -> str | None:
    if next_offset >= total:
        return None
    return _encode_cursor(
        {
            "identity": _identity_payload(snapshot),
            "view": view,
            "offset": next_offset,
        }
    )


def _safe_source_ref(value: Any) -> dict[str, Any]:
    ref = value if isinstance(value, dict) else {}
    return {
        key: ref.get(key)
        for key in (
            "unit_kind",
            "block_id",
            "table_id",
            "row_id",
            "caption_index",
            "footnote_index",
            "source_item_id",
            "page_no",
            "page_order_index",
            "locator",
            "bbox",
            "char_start",
            "char_end",
            "window_index",
            "window_count",
            "source_unit_id",
        )
        if ref.get(key) is not None
    }


def _safe_section_path(value: Any) -> list[str]:
    parsed = value
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, (list, tuple)):
        return []
    return [str(item) for item in parsed if str(item or "").strip()]


def get_retrieval_diagnostics(
    conn: Any,
    doc_id: str,
    *,
    view: str = "summary",
    cursor: str | None = None,
    limit: int = 50,
    section: str | None = None,
    node_id: str | None = None,
) -> dict[str, Any]:
    normalized_view = str(view or "summary").strip().lower()
    if normalized_view not in {"summary", "children", "parents", "excluded"}:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_view_invalid", status=422
        )
    if limit < 1 or limit > MAX_DIAGNOSTICS_LIMIT:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_limit_invalid", status=422
        )
    snapshot = load_active_structural_snapshot(
        conn, doc_id, verify_index=normalized_view == "summary"
    )
    row = snapshot["row"]
    annotation = snapshot["annotation"]
    projection = snapshot["projection"]
    identity = _identity_payload(snapshot)
    base = {
        "contract_version": DIAGNOSTICS_CONTRACT_VERSION,
        **identity,
        "doc_title": str(row.get("doc_title") or ""),
        "schema_versions": {
            "document_ir": snapshot["document_ir"].get("schema_version"),
            "annotation": annotation.get("schema_version"),
            "ruleset": annotation.get("ruleset_version"),
            "projection": projection.get("schema_version"),
        },
        "view": normalized_view,
    }
    if normalized_view == "summary":
        parity = snapshot.get("parity") or {}
        return {
            **base,
            "metrics": {
                "structure": dict(annotation.get("metrics") or {}),
                "projection": dict(projection.get("stats") or {}),
            },
            "parity": {
                "status": "matched",
                "local_count": parity.get("local_count"),
                "pg_count": parity.get("pg_count"),
                "qdrant_count": parity.get("qdrant_count"),
                "qdrant_enabled": parity.get("qdrant_enabled"),
            },
            "next_cursor": None,
        }

    if normalized_view == "children":
        values = [dict(item) for item in projection.get("chunks") or []]
        section_query = str(section or "").strip().casefold()
        if section_query:
            values = [
                item
                for item in values
                if section_query
                in " > ".join(str(value) for value in item.get("section_path_json") or []).casefold()
            ]
        if node_id:
            allowed_units = {
                str(item.get("source_unit_id") or "")
                for item in annotation.get("unit_annotations") or []
                if str(item.get("section_node_id") or "") == str(node_id)
                or str(item.get("semantic_group_node_id") or "") == str(node_id)
            }
            values = [
                item for item in values if str(item.get("source_unit_id") or "") in allowed_units
            ]
        values.sort(key=lambda item: (int(item.get("chunk_order") or 0), str(item.get("chunk_id") or "")))
        safe_values = [
            {
                "chunk_id": item.get("chunk_id"),
                "chunk_kind": item.get("chunk_kind"),
                "chunk_order": item.get("chunk_order"),
                "page_no": item.get("page_no"),
                "page_order_index": item.get("page_order_index"),
                "section_path": _safe_section_path(item.get("section_path_json")),
                "resolution_status": item.get("resolution_status"),
                "structure_source_kind": item.get("structure_source_kind"),
                "semantic_parent_id": item.get("semantic_parent_id"),
                "child_order_in_parent": item.get("child_order_in_parent"),
                "window_index": item.get("window_index"),
                "window_count": item.get("window_count"),
                "evidence_text": item.get("evidence_text"),
                "search_context": item.get("search_context"),
                "search_text": item.get("search_text"),
                "evidence_text_hash": item.get("evidence_text_hash"),
                "search_text_hash": item.get("search_text_hash"),
                "source_ref": _safe_source_ref(item.get("source_ref")),
            }
            for item in values
        ]
    elif normalized_view == "parents":
        child_order = {
            str(item.get("chunk_id") or ""): int(item.get("chunk_order") or 0)
            for item in projection.get("chunks") or []
        }
        values = sorted(
            [dict(item) for item in projection.get("semantic_parents") or []],
            key=lambda item: (
                min(
                    (child_order.get(str(value), 1 << 30) for value in item.get("child_chunk_ids") or []),
                    default=1 << 30,
                ),
                str(item.get("semantic_parent_id") or ""),
            ),
        )
        safe_values = [
            {
                "semantic_parent_id": item.get("semantic_parent_id"),
                "structure_identity": item.get("structure_identity"),
                "structure_kind": item.get("structure_kind"),
                "parent_window_index": item.get("parent_window_index"),
                "child_chunk_ids": list(item.get("child_chunk_ids") or []),
                "token_count": item.get("token_count"),
                "context_is_evidence": False,
            }
            for item in values
        ]
    else:
        unit_order = {
            (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")): int(
                item.get("unit_order") or 0
            )
            for item in annotation.get("unit_annotations") or []
        }
        values = sorted(
            [dict(item) for item in projection.get("excluded_units") or []],
            key=lambda item: (
                unit_order.get(
                    (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")),
                    1 << 30,
                ),
                str(item.get("source_unit_id") or ""),
            ),
        )
        safe_values = [
            {
                "unit_kind": item.get("unit_kind"),
                "unit_id": item.get("unit_id"),
                "source_unit_id": item.get("source_unit_id"),
                "unit_order": unit_order.get(
                    (str(item.get("unit_kind") or ""), str(item.get("unit_id") or ""))
                ),
                "reason": item.get("reason"),
            }
            for item in values
        ]
    offset = _cursor_offset(cursor, snapshot=snapshot, view=normalized_view)
    page = safe_values[offset : offset + limit]
    return {
        **base,
        "total": len(safe_values),
        "items": page,
        "next_cursor": _next_cursor(
            snapshot=snapshot,
            view=normalized_view,
            next_offset=offset + len(page),
            total=len(safe_values),
        ),
    }


def _safe_preview_candidate(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "chunk_id": item.get("chunk_id") or item.get("child_id"),
        "rank": item.get("rank"),
        "retrieval_score": item.get("retrieval_score"),
        "provider": item.get("provider"),
        "chunk_kind": item.get("chunk_kind"),
        "page_no": item.get("page_no"),
        "page_order_index": item.get("page_order_index"),
        "section_path": _safe_section_path(item.get("section_path_json")),
        "semantic_parent_id": item.get("semantic_parent_id"),
        "child_order_in_parent": item.get("child_order_in_parent"),
        "evidence_text": item.get("evidence_text") or item.get("text"),
        "source_ref": _safe_source_ref(item.get("source_ref")),
    }


def preview_retrieval(
    conn: Any,
    doc_id: str,
    *,
    actor_user_id: str,
    query: str,
    display_limit: int = 12,
) -> dict[str, Any]:
    normalized_query = str(query or "").strip()
    if not normalized_query:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_query_required", status=422
        )
    if len(normalized_query) > MAX_PREVIEW_QUERY_LENGTH:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_query_too_long", status=422
        )
    if display_limit < 1 or display_limit > PREVIEW_CANDIDATE_BUDGET:
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_display_limit_invalid", status=422
        )
    # Validate the exact active artifact tuple before spending an embedding.
    snapshot = load_active_structural_snapshot(conn, doc_id, verify_index=False)
    started = time.monotonic()
    deadline = started + PREVIEW_DEADLINE_SECONDS
    settings = get_settings()
    configured_timeout = float(
        getattr(
            settings,
            "default_agent_kb_query_embedding_timeout_seconds",
            PREVIEW_DEADLINE_SECONDS,
        )
    )
    timeout = max(
        0.05,
        min(
            float(settings.embedding_timeout_seconds),
            configured_timeout,
            PREVIEW_DEADLINE_SECONDS,
        ),
    )
    vectors, embedding_status = embed_texts_with_status(
        [normalized_query],
        model=settings.embedding_model_name,
        timeout=timeout,
    )
    query_vector = (
        vectors[0]
        if embedding_status == "remote_ok"
        and len(vectors) == 1
        and len(vectors[0]) == int(settings.embedding_dim)
        else None
    )
    if embedding_status == "remote_ok" and query_vector is None:
        embedding_status = "dimension_mismatch"
    try:
        bundle = search_documents(
            conn,
            query=normalized_query,
            authorization_context=AuthorizationContext(
                kind="admin_diagnostic", actor_user_id=str(actor_user_id or "").strip()
            ),
            requested_scope=RequestedScope(requested_doc_ids=(str(doc_id),)),
            intent="semantic",
            candidate_budget=PREVIEW_CANDIDATE_BUDGET,
            context_token_budget=PREVIEW_CONTEXT_TOKEN_BUDGET,
            deadline_monotonic=deadline,
            query_vector=query_vector,
            query_embedding_status=str(embedding_status or "embedding_failed"),
            semantic_enabled=query_vector is not None,
        )
    except DocumentRetrievalGatewayError as exc:
        status = 403 if str(exc) == "admin_diagnostic_forbidden" else 409
        raise DocumentRetrievalDiagnosticsError(str(exc), status=status) from exc
    if (
        bundle.resolved_scope is None
        or tuple(bundle.resolved_scope.doc_ids) != (str(doc_id),)
    ):
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_scope_mismatch", status=409
        )
    current = _active_row(conn, doc_id)
    if not current or _snapshot_identity(current) != _snapshot_identity(snapshot["row"]):
        raise DocumentRetrievalDiagnosticsError(
            "retrieval_diagnostics_version_changed", status=409
        )
    candidates = [_safe_preview_candidate(dict(item)) for item in bundle.candidates]
    parents = [
        {
            "semantic_parent_id": item.get("semantic_parent_id"),
            "included_child_ids": list(item.get("included_child_ids") or item.get("child_chunk_ids") or []),
            "omitted_child_ids": list(item.get("omitted_child_ids") or []),
            "token_count": item.get("token_count"),
            "context_text": item.get("context_text") or item.get("text"),
            "context_is_evidence": False,
        }
        for item in bundle.parent_contexts
    ]
    return {
        "contract_version": DIAGNOSTICS_CONTRACT_VERSION,
        **_identity_payload(snapshot),
        "query": normalized_query,
        "query_embedding_status": str(embedding_status or "embedding_failed"),
        "semantic_enabled": query_vector is not None,
        "candidate_budget": PREVIEW_CANDIDATE_BUDGET,
        "context_token_budget": PREVIEW_CONTEXT_TOKEN_BUDGET,
        "display_limit": display_limit,
        "total_candidates": len(candidates),
        "candidates": candidates[:display_limit],
        "parents": parents,
        "trace": dict(bundle.trace),
        "limitations": list(bundle.limitations),
        "context_truncated": bool(bundle.trace.get("context_truncated")),
    }


__all__ = [
    "DocumentRetrievalDiagnosticsError",
    "get_retrieval_diagnostics",
    "load_active_structural_snapshot",
    "preview_retrieval",
]
