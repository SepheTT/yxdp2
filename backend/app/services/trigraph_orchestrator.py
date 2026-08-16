"""Unified tri-graph build orchestration.

Centralises the trigraph build logic previously inlined in kb_worker.py
and kb_service.py.  All callers should use ``maybe_build_trigraph()`` as
the single entry-point.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain helpers
# ---------------------------------------------------------------------------

def _normalize_domain(raw: str | None) -> str:
    """Normalise a graph_domain value for query-side routing.

    NULL / 'medical' / 'medical_v*' -> 'medical'
    'general' / 'general_v*' -> 'general'
    """
    if not raw:
        return "medical"
    raw = raw.lower().strip()
    if raw.startswith("medical"):
        return "medical"
    if raw.startswith("general"):
        return "general"
    return "medical"


def _infer_domain_from_bindings(conn: Any, doc_id: str) -> str | None:
    """Infer the target graph domain from a document's active bindings.

    Returns:
        'medical' - at least one medical_strict binding
        'general' - bindings exist but none is medical_strict
        None      - no active bindings (cannot infer)
    """
    rows = fetch_all(
        conn,
        "SELECT DISTINCT s.execution_profile "
        "FROM skill_kb_bindings skb "
        "JOIN skills s ON s.skill_id = skb.skill_id "
        "WHERE skb.doc_id = %s AND skb.enabled IS TRUE",
        (doc_id,),
    )
    if not rows:
        return None
    profiles = {r["execution_profile"] for r in rows}
    if "medical_strict" in profiles:
        return "medical"
    return "general"


# ---------------------------------------------------------------------------
# Graph status persistence
# ---------------------------------------------------------------------------

def _update_graph_status(
    conn: Any,
    doc_id: str,
    status: str,
    *,
    domain: str | None = None,
    entity_count: int | None = None,
) -> None:
    """Persist graph build outcome to kb_documents."""
    if status == "failed":
        entity_count = 0  # force zero on failure

    fields = ["graph_status = %s"]
    params: list[Any] = [status]

    if domain is not None:
        fields.append("graph_domain = %s")
        params.append(domain)
    if entity_count is not None:
        fields.append("graph_entity_count = %s")
        params.append(entity_count)
    if status == "success":
        fields.append("graph_built_at = NOW()")
        fields.append("graph_domain_stale = FALSE")

    params.append(doc_id)
    execute(
        conn,
        f"UPDATE kb_documents SET {', '.join(fields)} WHERE doc_id = %s",
        tuple(params),
    )


# ---------------------------------------------------------------------------
# Main entry-point
# ---------------------------------------------------------------------------

def build_versioned_trigraph(
    conn: Any,
    *,
    doc_id: str,
    parse_run_id: str,
    projection_id: str,
    projection_write_token: str,
) -> dict:
    """Build the graph for exactly one parse run, fenced by its write token.

    Raises on failure. The caller (canonical ingest) degrades the *document* to
    `ready_with_warnings(graph_failed)` rather than blocking the base
    projection, and the old graph keeps serving the old active run until the
    pointer moves (D14).
    """
    from app.core.config import get_settings
    from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

    settings = get_settings()
    if not settings.feature_linearrag:
        return {"entities": 0, "contain_edges": 0, "mention_edges": 0, "skipped": "disabled"}
    domain = (
        (_infer_domain_from_bindings(conn, doc_id) or "medical")
        if settings.feature_linearrag_general_enabled
        else "medical"
    )
    execute(conn, "SAVEPOINT trigraph_versioned_build", ())
    try:
        result = build_trigraph_for_document(
            conn,
            doc_id=doc_id,
            domain=domain,
            parse_run_id=parse_run_id,
            projection_id=projection_id,
            projection_write_token=projection_write_token,
        )
    except Exception:
        execute(conn, "ROLLBACK TO SAVEPOINT trigraph_versioned_build", ())
        raise
    execute(conn, "RELEASE SAVEPOINT trigraph_versioned_build", ())
    return {**result, "domain": domain}


def maybe_build_trigraph(
    conn: Any,
    *,
    doc_id: str,
    doc_type: str,
    chunk_count: int,
    is_skill_bound: bool,
    source_channel: str | None = None,
    parse_run_id: str | None = None,
    projection_id: str | None = None,
    projection_write_token: str | None = None,
) -> dict | None:
    """Unified tri-graph build entry-point.

    Returns the build result dict on success, or *None* when skipped /
    disabled / failed.  Graph status is persisted as a side-effect.
    """
    s = get_settings()
    if not s.feature_linearrag:
        _update_graph_status(conn, doc_id, "disabled")
        return None

    from app.services.ingest_service import should_build_trigraph

    if not should_build_trigraph(
        doc_type=doc_type,
        chunk_count=chunk_count,
        is_skill_bound=is_skill_bound,
        source_channel=source_channel,
    ):
        _update_graph_status(conn, doc_id, "skipped")
        return None

    # Determine domain
    if s.feature_linearrag_general_enabled:
        domain = _infer_domain_from_bindings(conn, doc_id) or "medical"
    else:
        domain = "medical"

    try:
        execute(conn, "SAVEPOINT trigraph_build", ())
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

        result = build_trigraph_for_document(
            conn,
            doc_id=doc_id,
            domain=domain,
            parse_run_id=parse_run_id,
            projection_id=projection_id,
            projection_write_token=projection_write_token,
        )
        execute(conn, "RELEASE SAVEPOINT trigraph_build", ())
        _update_graph_status(
            conn, doc_id, "success",
            domain=domain,
            entity_count=result.get("entities", 0),
        )
        return result
    except Exception as exc:
        execute(conn, "ROLLBACK TO SAVEPOINT trigraph_build", ())
        logger.warning("trigraph build failed for %s: %s", doc_id, exc)
        _update_graph_status(conn, doc_id, "failed")
        return None


# ---------------------------------------------------------------------------
# Drift detection (binding change -> graph_domain may be stale)
# ---------------------------------------------------------------------------

def _check_graph_domain_drift(conn: Any, doc_id: str) -> None:
    """Check if binding changes caused graph_domain to diverge from expected.

    Called after bind_existing_doc / update_binding / delete_binding.
    """
    if not get_settings().feature_linearrag_general_enabled:
        return

    current = fetch_one(
        conn,
        "SELECT graph_domain, graph_status, graph_domain_stale "
        "FROM kb_documents WHERE doc_id = %s",
        (doc_id,),
    )
    if not current or current["graph_status"] not in ("success", "failed"):
        return

    expected = _infer_domain_from_bindings(conn, doc_id)
    if expected is None:
        # No active bindings — skip stale judgement
        return

    actual = _normalize_domain(current["graph_domain"])
    if expected != actual:
        if not current.get("graph_domain_stale"):
            execute(
                conn,
                "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
                (doc_id,),
            )
            logger.info(
                "graph_domain drift: doc=%s actual=%s expected=%s",
                doc_id, actual, expected,
            )
    elif current.get("graph_domain_stale"):
        # Back in sync — clear stale flag
        execute(
            conn,
            "UPDATE kb_documents SET graph_domain_stale = FALSE WHERE doc_id = %s",
            (doc_id,),
        )


# ---------------------------------------------------------------------------
# Stale scanning (CLI / admin)
# ---------------------------------------------------------------------------

def scan_stale_domains(conn: Any) -> dict:
    """Scan all graph-ready documents and symmetrically update stale flags."""
    rows = fetch_all(
        conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain "
        "FROM kb_documents "
        "WHERE graph_status = 'success' AND graph_entity_count > 0",
        (),
    )
    marked_stale = 0
    cleared_stale = 0
    skipped_no_binding = 0
    for r in rows:
        expected = _infer_domain_from_bindings(conn, r["doc_id"])
        if expected is None:
            skipped_no_binding += 1
            continue
        actual = _normalize_domain(r["domain"])
        if expected != actual:
            execute(
                conn,
                "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
                (r["doc_id"],),
            )
            marked_stale += 1
        else:
            execute(
                conn,
                "UPDATE kb_documents SET graph_domain_stale = FALSE WHERE doc_id = %s",
                (r["doc_id"],),
            )
            cleared_stale += 1
    return {
        "scanned": len(rows),
        "marked_stale": marked_stale,
        "cleared_stale": cleared_stale,
        "skipped_no_binding": skipped_no_binding,
    }


# ---------------------------------------------------------------------------
# Readiness check (CLI / admin)
# ---------------------------------------------------------------------------

def check_general_readiness(conn: Any, *, skill_ids: list[str] | None = None) -> dict:
    """Check general-domain readiness.  Mirrors runtime-visible doc set."""
    if skill_ids:
        placeholders = ",".join(["%s"] * len(skill_ids))
        query = f"""
            SELECT
                COUNT(DISTINCT skb.doc_id) as total_bound,
                COUNT(DISTINCT CASE
                    WHEN COALESCE(kb.graph_domain, 'medical') = 'general'
                     AND kb.graph_status = 'success'
                     AND kb.graph_entity_count > 0
                    THEN skb.doc_id END) as general_ready,
                COUNT(DISTINCT CASE
                    WHEN kb.graph_domain_stale = TRUE
                    THEN skb.doc_id END) as stale
            FROM skill_kb_bindings skb
            JOIN kb_documents kb ON kb.doc_id = skb.doc_id
            WHERE (skb.binding_scope = 'global'
                   OR skb.skill_id IN ({placeholders}))
              AND skb.enabled = TRUE
        """
        row = fetch_one(conn, query, tuple(skill_ids))
    else:
        query = """
            SELECT
                COUNT(*) as total_bound,
                COUNT(CASE
                    WHEN COALESCE(graph_domain, 'medical') = 'general'
                     AND graph_status = 'success'
                     AND graph_entity_count > 0
                    THEN 1 END) as general_ready,
                COUNT(CASE WHEN graph_domain_stale = TRUE THEN 1 END) as stale
            FROM kb_documents
            WHERE graph_status IN ('success', 'failed', 'pending')
        """
        row = fetch_one(conn, query, ())

    total = row["total_bound"] if row else 0
    ready = row["general_ready"] if row else 0
    stale = row["stale"] if row else 0
    coverage = ready / total if total > 0 else 0.0

    return {
        "total_documents": total,
        "general_ready": ready,
        "stale": stale,
        "coverage_pct": round(coverage * 100, 1),
        "recommendation": (
            "ready" if coverage >= 0.8
            else "partial" if coverage >= 0.3
            else "not_ready"
        ),
    }
