"""Whether a library file's document knowledge can actually answer a question.

`available` here means exactly one thing: `resolve_chat_context` would succeed for
that document right now. Anything looser produces a library row that offers 问答
and then fails on click — the failure this module exists to prevent.

The chat context has two branches and the second one has three gates, none of
which can be reduced to a single SQL predicate:

  * no current version — the parse identity must be valid *and*
    `source_chunk_count > 0`; a successful parse whose 原文 index is empty is not
    answerable (`document_source_index_unavailable`).
  * a current version — `_validate_binding(..., require_consumable=True)`, then,
    when the version carries a `parse_run_id`, `_source_for_version` plus a
    projected `kb_documents` row that is
    `source_channel='distillation' AND index_status='success' AND is_searchable IS TRUE`.

The consumable gate walks每个 knowledge item, recomputes `source_refs_hash` and
loads evidence capsules, so it is Python, not SQL. Rather than re-derive any of
that here — which is how a second, looser definition of "ready" gets born — this
calls the real resolver and treats a raised `ValueError` as "not available".

That is affordable because it is keyed on documents, not files: the resolution
runs once per request over the active distilled documents, and the library list
consults the resulting map. It is never called per row.
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.database import fetch_all
from app.services.document_distillation_lifecycle_service import (
    resolve_chat_context,
    resolve_current_source_run,
)

logger = logging.getLogger(__name__)

AVAILABILITY_NONE = "none"
AVAILABILITY_BUILDING = "building"
AVAILABILITY_AVAILABLE = "available"
AVAILABILITY_FAILED = "failed"

DOCUMENT_KNOWLEDGE_ALL = "all"
DOCUMENT_KNOWLEDGE_AVAILABLE = "available"
DOCUMENT_KNOWLEDGE_NONE = "none"
VALID_DOCUMENT_KNOWLEDGE_FILTERS = {
    DOCUMENT_KNOWLEDGE_ALL,
    DOCUMENT_KNOWLEDGE_AVAILABLE,
    DOCUMENT_KNOWLEDGE_NONE,
}

# Reasons that mean "a background job is still working on it".
#
# Membership is decided by one question: is anything going to advance this on its
# own? 原文 ingest has a worker, so an empty slice index is genuinely 构建中.
#
# `distilled_document_projection_unavailable` is deliberately *not* here. That
# projection is written inside the same transaction as
# `stage_version_projection → activate_version`; if the row is missing, or its
# `index_status`/`is_searchable` have since gone bad, nothing is going to fix it
# by itself. Classifying it as 构建中 put an unactionable document in 进行中 and
# made the task page poll every five seconds for a job that does not exist.
_BUILDING_REASONS = {
    "document_source_index_unavailable",
    "source_run_not_ready",
}


def _active_documents(conn: Any) -> list[dict[str, Any]]:
    """Active distilled documents, keyed by the files *exactly bound* to them.

    The binding is either the legacy `document_parse_runs.source_file_id` or the
    canonical `distilled_documents.source_document_id → kb_documents.source_file_id`
    link, never a content digest. Matching on `file_sha256` would make any
    re-upload of the same bytes inherit another file's document — precisely what
    the relationship resolver refuses as `identity_unproven`
    (`_exact_document_bindings` in document_distillation_workspace_service.py,
    and test_document_knowledge_file_resolver.py::
    test_identity_already_owned_by_another_file_is_unproven). A library row must
    not claim 具备文档知识 on the strength of someone else's parse.

    Manifest evidence is deliberately not consulted here: it only matters during
    the initial-intake window, before any parse row exists, and a document with
    no successful parse cannot be answerable anyway. Reading it would also mean
    walking the workbench directory, which the library list must never do.
    """
    # Keep both identity eras in one projection. Canonical parse rows do not
    # populate the legacy p.document_id, so joining only that column makes a
    # healthy canonical document disappear from the library summary.
    return fetch_all(
        conn,
        """SELECT DISTINCT document_id, file_id
             FROM (
               SELECT p.document_id, p.source_file_id AS file_id
                 FROM document_parse_runs p
                 JOIN distilled_documents d
                   ON d.document_id = p.document_id AND d.status = 'active'
                WHERE NULLIF(BTRIM(COALESCE(p.source_file_id, '')), '') IS NOT NULL
                  AND NULLIF(BTRIM(COALESCE(p.document_id, '')), '') IS NOT NULL
               UNION
               SELECT d.document_id, k.source_file_id AS file_id
                 FROM distilled_documents d
                 JOIN kb_documents k ON k.doc_id = d.source_document_id
                WHERE d.status = 'active'
                  AND NULLIF(BTRIM(COALESCE(d.source_document_id, '')), '') IS NOT NULL
                  AND NULLIF(BTRIM(COALESCE(k.source_file_id, '')), '') IS NOT NULL
             ) bound_documents""",
    )


def classify_document_availability(conn: Any, document_id: str) -> tuple[str, str]:
    """Return `(availability, chat_status)` for one document.

    `chat_status` carries the resolver's own reason string so the row can explain
    itself without the caller inventing its own vocabulary.
    """
    try:
        resolve_chat_context(conn, document_id, lock=False)
        return AVAILABILITY_AVAILABLE, "ready"
    except ValueError as exc:
        reason = str(exc)
    except Exception as exc:  # noqa: BLE001 - one bad document must not blank the page
        logger.warning("document knowledge availability probe failed for %s: %s", document_id, exc)
        return AVAILABILITY_FAILED, "probe_failed"

    if reason in _BUILDING_REASONS:
        # Distinguish "still indexing" from "parse never succeeded": only the
        # latter is a failure the user has to act on.
        try:
            resolve_current_source_run(conn, document_id, lock=False)
        except Exception:  # noqa: BLE001
            return AVAILABILITY_FAILED, reason
        return AVAILABILITY_BUILDING, reason
    return AVAILABILITY_FAILED, reason


def resolve_document_knowledge_availability(conn: Any) -> dict[str, dict[str, Any]]:
    """Availability of every active distilled document, keyed by `source_file_id`.

    One pass per request. The library list joins against this map instead of
    probing per row, and never scans the workbench directory to build it.
    """
    availability: dict[str, dict[str, Any]] = {}
    classified: dict[str, tuple[str, str]] = {}
    for row in _active_documents(conn):
        file_id = str(row.get("file_id") or "")
        document_id = str(row.get("document_id") or "")
        if not file_id or not document_id:
            continue
        # Classify each document once even when several files share it.
        if document_id not in classified:
            classified[document_id] = classify_document_availability(conn, document_id)
        state, chat_status = classified[document_id]
        existing = availability.get(file_id)
        # A file can back more than one document row; the answerable one wins so
        # the library does not hide a working entry behind a stale sibling.
        if existing and existing["availability"] == AVAILABILITY_AVAILABLE:
            continue
        availability[file_id] = {
            "document_id": document_id,
            "availability": state,
            "chat_status": chat_status,
        }
    return availability


def available_file_ids(availability: dict[str, dict[str, Any]]) -> set[str]:
    return {
        file_id
        for file_id, entry in availability.items()
        if entry.get("availability") == AVAILABILITY_AVAILABLE
    }


def normalize_document_knowledge_filter(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized:
        return DOCUMENT_KNOWLEDGE_ALL
    if normalized not in VALID_DOCUMENT_KNOWLEDGE_FILTERS:
        raise ValueError("INVALID_DOCUMENT_KNOWLEDGE_FILTER")
    return normalized
