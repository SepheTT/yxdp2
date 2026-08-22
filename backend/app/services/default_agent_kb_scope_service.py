"""Default Agent readable-KB scope resolver.

The hidden ``platform-default-agent-chat`` substrate is a general chat agent,
not a normal skill. A normal skill's ``search_skill_kb`` is bounded by
``skill_kb_bindings`` (user-readable AND bound to that skill). That binding
boundary is wrong for the Default Agent: users distill literature into the KB
but never bind it to a hidden skill, so the Default Agent could never retrieve
it.

This resolver gives the Default Agent its own scope instead of the binding
table:

- Default (no explicit context): every doc the user may read that comes from a
  *formal* KB channel (see :data:`DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS`).
- Explicit context (explicit ``kb_scope`` doc/collection ids, or referenced
  runtime files): narrow to exactly those docs. An explicitly referenced
  non-formal doc (e.g. a chat upload) IS allowed in this path.
- Document-bound session (``chat_sessions.document_context_json`` set): the
  session is scoped to one distilled document handled by a separate retrieval
  path — do NOT fall back to the full KB. Return an empty scope so
  ``search_skill_kb`` is hidden and the turn cannot silently degrade into a
  full-library search.
- Empty/unreadable explicit scope: return ``no_readable_kb`` — never silently
  fall back to the full library.

Permission is always enforced by delegating to
:func:`app.services.library_access_service.resolve_readable_doc_ids` first; this
resolver only ever *narrows* that readable set. It never widens it.

Formal-source policy is an **allow list**, not a block list. The set of formal
channels is small and well-defined (library uploads, KB uploads/submissions,
distillation outputs, seeds, the API channel). A block list would leak whatever
new/ad-hoc/test channel appears next (verified against a live DB:
``harness_stage1_demo`` and ``user_uploaded_flowchart`` both leak through a
block list). Channels dropped by the allow list are reported per-channel in the
scope summary's ``excluded_reason_counts`` so operators can see exactly what was
withheld and extend the list when a genuinely-formal channel is added.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import psycopg

from app.core.database import fetch_all, fetch_one
from app.services.library_access_service import resolve_readable_doc_ids

logger = logging.getLogger(__name__)

# Formal KB document channels allowed into the Default Agent's default
# (no-context) scope. Anything not listed here is withheld from the default
# corpus and reported by channel name in the scope summary.
DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS: frozenset[str] = frozenset(
    {
        "library_upload",
        "kb_upload",
        "kb_submission",
        "system_kb_upload",
        # System KB rows repaired/restored from seed assets keep doc_channel='api'
        # but can have files.source_channel='system_kb_repair'. They are formal
        # system knowledge, not ad-hoc user uploads.
        "system_kb_repair",
        "document_distillation",
        "distillation",
        "manual_distillation",
        "seed",
        "codex_db_seed",
        "api",
    }
)

# Backing file channels that prove the source is ambient, temporary, generated,
# or test-only. This is intentionally a denylist: once kb_documents.source_channel
# is formal, an unknown future file provenance must not silently exclude the doc
# like system_kb_repair did. Known transient/proxy channels are still blocked as
# defense in depth when a formal doc_channel is accidentally paired with them.
DEFAULT_AGENT_BLOCKED_BACKING_FILE_CHANNELS: frozenset[str] = frozenset(
    {
        "chat_upload",
        "chat_artifact",
        "external_facade",
        "harness_stage1_demo",
        "user_uploaded_flowchart",
    }
)

DOCUMENT_CONTEXT_KB_SOURCE_CHANNELS: frozenset[str] = frozenset(
    {
        "document_distillation",
        "distillation",
        "manual_distillation",
    }
)

MODE_ALL_READABLE_FORMAL_KB = "all_readable_formal_kb"
MODE_EXPLICIT_DOCS = "explicit_docs"
MODE_DOCUMENT_CONTEXT_KB_DOCS = "document_context_kb_docs"
MODE_DOCUMENT_CONTEXT_SESSION = "document_context_session"
MODE_NO_READABLE_KB = "no_readable_kb"

_SAMPLE_TITLE_LIMIT = 5
_DOCUMENT_CONTEXT_READ_FAILED = object()


def _normalize_id_list(values: Any) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in values or []:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _scope_summary(
    *,
    mode: str,
    doc_ids: list[str],
    sample_titles: list[str],
    excluded_reason_counts: dict[str, int],
) -> dict[str, Any]:
    """Allowlisted trace metadata. No chunk text, no full doc-id list."""
    return {
        "mode": mode,
        "doc_count": len(doc_ids),
        "sample_doc_titles": list(sample_titles[:_SAMPLE_TITLE_LIMIT]),
        "excluded_reason_counts": {
            key: value for key, value in sorted(excluded_reason_counts.items()) if value
        },
    }


def _titles_for(conn: Any, doc_ids: list[str]) -> list[str]:
    if not doc_ids:
        return []
    # Only need a small sample; cap the lookup so large scopes stay cheap.
    lookup_ids = doc_ids[: _SAMPLE_TITLE_LIMIT * 4]
    rows = fetch_all(
        conn,
        "SELECT doc_id, doc_title FROM kb_documents WHERE doc_id = ANY(%s)",
        (list(lookup_ids),),
    )
    title_by_id = {str(row.get("doc_id") or ""): str(row.get("doc_title") or "") for row in rows}
    return [title_by_id[doc_id] for doc_id in lookup_ids if doc_id in title_by_id][:_SAMPLE_TITLE_LIMIT]


def _docs_for_files(conn: Any, readable: set[str], file_ids: list[str]) -> set[str]:
    """Searchable KB docs backed by the given files, intersected with readable."""
    if not file_ids or not readable:
        return set()
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id
        FROM kb_documents d
        WHERE d.source_file_id = ANY(%s)
          AND d.is_searchable IS TRUE
        """,
        (list(file_ids),),
    )
    return {
        str(row.get("doc_id") or "")
        for row in rows
        if str(row.get("doc_id") or "") in readable
    }


def _docs_in_collections(conn: Any, readable: set[str], collection_ids: list[str]) -> set[str]:
    """Searchable KB docs whose backing file sits in one of the folders/collections."""
    if not collection_ids or not readable:
        return set()
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE f.folder_id = ANY(%s)
          AND d.is_searchable IS TRUE
        """,
        (list(collection_ids),),
    )
    return {
        str(row.get("doc_id") or "")
        for row in rows
        if str(row.get("doc_id") or "") in readable
    }


def _rollback_after_probe_error(conn: Any) -> None:
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001 - fake/test connections may not expose rollback
        pass


def _filter_formal_sources(
    conn: Any, readable: list[str]
) -> tuple[list[str], list[str], dict[str, int]]:
    """Split the readable set into formal-KB docs and withheld docs by reason.

    Returns ``(kept_doc_ids, sample_titles, excluded_reason_counts)``. Order of
    ``kept_doc_ids`` follows ``readable`` for determinism. The document channel
    is the positive formal-source boundary. The backing file channel is only a
    negative defense against known transient/proxy sources; it must not be a
    second formal allowlist, or future legitimate file provenance will be
    silently dropped.
    """
    if not readable:
        return [], [], {}

    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id,
               d.doc_title,
               d.index_status,
               d.source_channel AS doc_channel,
               f.source_channel AS file_channel
        FROM kb_documents d
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = ANY(%s)
        """,
        (list(readable),),
    )
    by_id = {str(row.get("doc_id") or ""): row for row in rows}

    kept_ids: list[str] = []
    titles: list[str] = []
    excluded: dict[str, int] = {}

    for doc_id in readable:
        row = by_id.get(doc_id)
        if row is None:
            # Readable resolver returned a doc that no longer joins here; surface
            # it in the trace rather than dropping it silently.
            excluded["missing_row"] = excluded.get("missing_row", 0) + 1
            continue
        if str(row.get("index_status") or "").strip() != "success":
            excluded["not_indexed"] = excluded.get("not_indexed", 0) + 1
            continue
        doc_channel = str(row.get("doc_channel") or "").strip().lower()
        file_channel = str(row.get("file_channel") or "").strip().lower()
        if doc_channel not in DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS:
            excluded[doc_channel or "unknown"] = excluded.get(doc_channel or "unknown", 0) + 1
            continue
        # Defense in depth: a backing file whose channel is known transient/proxy
        # wins even if the doc channel drifted to a formal value.
        if file_channel in DEFAULT_AGENT_BLOCKED_BACKING_FILE_CHANNELS:
            excluded[file_channel] = excluded.get(file_channel, 0) + 1
            continue
        kept_ids.append(doc_id)
        if len(titles) < _SAMPLE_TITLE_LIMIT:
            titles.append(str(row.get("doc_title") or ""))
    return kept_ids, titles, excluded


def _canonicalize_duplicate_sources(
    conn: Any,
    doc_ids: list[str],
) -> tuple[list[str], dict[str, int]]:
    """Collapse byte-identical source documents after authorization filtering.

    A SHA group is collapsed only when at least one member has persisted
    retrieval chunks.  This prevents a newer, searchable-looking shell row
    from replacing an older document that can actually be retrieved.  Missing
    hashes are treated as unknown identity and are never collapsed together.
    """
    if len(doc_ids) < 2:
        return list(doc_ids), {}
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id,
               f.file_sha256,
               d.created_at AS doc_created_at,
               f.created_at AS file_created_at,
               (SELECT COUNT(*) FROM retrieval_chunks c WHERE c.doc_id=d.doc_id) AS chunk_count
        FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id
        WHERE d.doc_id = ANY(%s)
        """,
        (list(doc_ids),),
    )
    by_id = {str(row.get("doc_id") or ""): row for row in rows}
    sha_groups: dict[str, list[str]] = {}
    for doc_id in doc_ids:
        digest = str((by_id.get(doc_id) or {}).get("file_sha256") or "").strip().lower()
        if digest:
            sha_groups.setdefault(digest, []).append(doc_id)

    selected_by_sha: dict[str, str] = {}
    for digest, members in sha_groups.items():
        if len(members) < 2:
            continue
        retrievable = [
            doc_id
            for doc_id in members
            if int((by_id.get(doc_id) or {}).get("chunk_count") or 0) > 0
        ]
        if not retrievable:
            # No member can currently satisfy retrieval. Preserve the set so
            # operators can repair it without an arbitrary canonical choice.
            continue
        selected_by_sha[digest] = max(
            retrievable,
            key=lambda doc_id: (
                str((by_id.get(doc_id) or {}).get("doc_created_at") or ""),
                str((by_id.get(doc_id) or {}).get("file_created_at") or ""),
                doc_id,
            ),
        )

    output: list[str] = []
    dropped = 0
    for doc_id in doc_ids:
        digest = str((by_id.get(doc_id) or {}).get("file_sha256") or "").strip().lower()
        selected = selected_by_sha.get(digest) if digest else None
        if selected and doc_id != selected:
            dropped += 1
            continue
        output.append(doc_id)
    return output, ({"duplicate_source_sha": dropped} if dropped else {})


def _merge_reason_counts(*values: dict[str, int]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for value in values:
        for key, count in value.items():
            merged[key] = merged.get(key, 0) + int(count or 0)
    return merged


def _chat_sessions_has_document_context_column(conn: Any) -> bool | None:
    """True when chat_sessions.document_context_json exists on this database.

    The column is created by the (separately shipped) document-distillation
    chat feature. It may be absent on a database provisioned only from this
    branch's schema, so we probe information_schema first and never let a
    missing column abort the caller's transaction.
    """
    try:
        row = fetch_one(
            conn,
            """
            SELECT 1 AS present
            FROM information_schema.columns
            WHERE table_name = 'chat_sessions'
              AND column_name = 'document_context_json'
            LIMIT 1
            """,
        )
    except psycopg.Error:
        _rollback_after_probe_error(conn)
        logger.warning(
            "document_context_json column probe failed; failing document-scoped chat closed",
            exc_info=True,
        )
        return None
    except Exception:
        _rollback_after_probe_error(conn)
        logger.warning("unexpected document_context_json column probe failure", exc_info=True)
        raise
    return row is not None


def _load_session_document_context(conn: Any, chat_session_id: str | None) -> Any | None:
    """Return parsed document_context_json, a read-failed sentinel, or None.

    A document-bound session (e.g. "问某一篇蒸馏文献") is scoped to one distilled
    document. Its document_id is usually NOT a kb_documents row, so the resolver
    must either map the context to a readable distilled KB doc or fail closed.
    """
    if not chat_session_id:
        return None
    column_exists = _chat_sessions_has_document_context_column(conn)
    if column_exists is None:
        return _DOCUMENT_CONTEXT_READ_FAILED
    if not column_exists:
        return None
    try:
        row = fetch_one(
            conn,
            "SELECT document_context_json FROM chat_sessions WHERE session_id = %s",
            (chat_session_id,),
        )
    except psycopg.Error:
        _rollback_after_probe_error(conn)
        logger.warning(
            "document_context_json read failed; failing document-scoped chat closed",
            exc_info=True,
        )
        return _DOCUMENT_CONTEXT_READ_FAILED
    except Exception:
        _rollback_after_probe_error(conn)
        logger.warning("unexpected document_context_json read failure", exc_info=True)
        raise
    raw = (row or {}).get("document_context_json")
    if not raw or not str(raw).strip():
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        # Non-JSON but present → still treat as bound (fail safe: suppress full KB).
        return str(raw)


def _append_text(out: list[str], seen: set[str], value: Any) -> None:
    text = str(value or "").strip()
    if text and text not in seen:
        seen.add(text)
        out.append(text)


def _collect_document_context_fields(context: Any) -> tuple[list[str], list[str]]:
    """Return explicit KB doc ids and human titles from a document context."""
    doc_ids: list[str] = []
    titles: list[str] = []
    seen_ids: set[str] = set()
    seen_titles: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key in (
                "kb_doc_id",
                "kb_document_id",
                "kbDocumentId",
                "kb_doc_ids",
                "kb_document_ids",
                "kbDocumentIds",
            ):
                raw = value.get(key)
                if isinstance(raw, list):
                    for item in raw:
                        _append_text(doc_ids, seen_ids, item)
                else:
                    _append_text(doc_ids, seen_ids, raw)
            for key in ("document_title", "source_title", "title", "doc_title"):
                _append_text(titles, seen_titles, value.get(key))
            for item in value.get("documents") or []:
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(context)
    return doc_ids, titles


def _docs_for_document_context(
    conn: Any,
    readable: set[str],
    context: Any,
) -> tuple[list[str], list[str]]:
    """Best-effort map a document_context_json payload to readable distilled KB docs."""
    if not readable or context is _DOCUMENT_CONTEXT_READ_FAILED:
        return [], []
    explicit_doc_ids, titles = _collect_document_context_fields(context)
    normalized_titles = [title.lower() for title in titles]
    if not explicit_doc_ids and not normalized_titles:
        return [], []
    if explicit_doc_ids:
        rows = fetch_all(
            conn,
            """SELECT doc_id, doc_title
               FROM kb_documents
               WHERE is_searchable IS TRUE AND index_status='success'
                 AND doc_id = ANY(%s::text[])
               ORDER BY doc_title,doc_id""",
            (explicit_doc_ids,),
        )
    else:
        rows = fetch_all(
            conn,
            """SELECT doc_id,doc_title
               FROM kb_documents
               WHERE is_searchable IS TRUE AND index_status='success'
                 AND (
                   doc_id = ANY(%s::text[])
                   OR (
                     lower(doc_title) = ANY(%s::text[])
                     AND lower(source_channel) = ANY(%s::text[])
                   )
                 )
               ORDER BY doc_title,doc_id""",
            ([], normalized_titles, list(DOCUMENT_CONTEXT_KB_SOURCE_CHANNELS)),
        )
    doc_ids: list[str] = []
    sample_titles: list[str] = []
    seen: set[str] = set()
    for row in rows:
        doc_id = str(row.get("doc_id") or "")
        if not doc_id or doc_id not in readable or doc_id in seen:
            continue
        seen.add(doc_id)
        doc_ids.append(doc_id)
        if len(sample_titles) < _SAMPLE_TITLE_LIMIT:
            sample_titles.append(str(row.get("doc_title") or ""))
    return doc_ids, sample_titles


def resolve_default_agent_kb_doc_ids(
    conn: Any,
    *,
    user_id: str,
    is_admin: bool,
    kb_scope: dict[str, Any] | None = None,
    runtime_file_ids: list[str] | None = None,
    chat_session_id: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Resolve the Default Agent's searchable KB doc ids for one chat turn.

    Returns ``(doc_ids, scope_summary)``. ``doc_ids`` is empty when there is no
    readable formal KB, the explicit scope resolved to nothing readable, or the
    session is document-bound; the caller then hides ``search_skill_kb`` and
    keeps the existing ``no_readable_kb`` posture. ``scope_summary`` is
    allowlisted trace metadata.
    """
    # 1. Permission base — never bypass the readable resolver.
    readable = _normalize_id_list(
        resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin)
    )
    readable_set = set(readable)

    scope = kb_scope if isinstance(kb_scope, dict) else {}
    explicit_doc_ids = _normalize_id_list(scope.get("doc_ids"))
    explicit_collection_ids = _normalize_id_list(scope.get("collection_ids"))
    file_ids = _normalize_id_list(runtime_file_ids)
    has_explicit = bool(explicit_doc_ids or explicit_collection_ids or file_ids)

    # 2. Current-turn explicit references win (deliberate per-turn signal), even
    #    inside a document-bound session. Narrows; never widens beyond readable.
    if has_explicit:
        candidate: set[str] = set()
        candidate |= {doc_id for doc_id in explicit_doc_ids if doc_id in readable_set}
        candidate |= _docs_in_collections(conn, readable_set, explicit_collection_ids)
        candidate |= _docs_for_files(conn, readable_set, file_ids)
        scoped, dedupe_reasons = _canonicalize_duplicate_sources(conn, sorted(candidate))
        if not scoped:
            requested = len(explicit_doc_ids) + len(explicit_collection_ids) + len(file_ids)
            return [], _scope_summary(
                mode=MODE_NO_READABLE_KB,
                doc_ids=[],
                sample_titles=[],
                excluded_reason_counts={"explicit_scope_unreadable": requested},
            )
        return scoped, _scope_summary(
            mode=MODE_EXPLICIT_DOCS,
            doc_ids=scoped,
            sample_titles=_titles_for(conn, scoped),
            excluded_reason_counts=dedupe_reasons,
        )

    # 3. Document-bound session: first try to target a readable distilled KB doc
    #    for this context. If no mapping exists, fail closed; never degrade to a
    #    full-KB search.
    document_context = _load_session_document_context(conn, chat_session_id)
    if document_context is not None:
        context_doc_ids, context_titles = _docs_for_document_context(conn, readable_set, document_context)
        if context_doc_ids:
            context_doc_ids, dedupe_reasons = _canonicalize_duplicate_sources(
                conn, context_doc_ids
            )
            context_titles = _titles_for(conn, context_doc_ids)
            return context_doc_ids, _scope_summary(
                mode=MODE_DOCUMENT_CONTEXT_KB_DOCS,
                doc_ids=context_doc_ids,
                sample_titles=context_titles,
                excluded_reason_counts=dedupe_reasons,
            )
        return [], _scope_summary(
            mode=MODE_DOCUMENT_CONTEXT_SESSION,
            doc_ids=[],
            sample_titles=[],
            excluded_reason_counts={
                (
                    "document_context_read_failed"
                    if document_context is _DOCUMENT_CONTEXT_READ_FAILED
                    else "document_context_unmapped"
                ): 1
            },
        )

    # 4. Default: all readable formal KB.
    if not readable_set:
        return [], _scope_summary(
            mode=MODE_NO_READABLE_KB,
            doc_ids=[],
            sample_titles=[],
            excluded_reason_counts={},
        )
    formal_ids, sample_titles, excluded = _filter_formal_sources(conn, readable)
    if not formal_ids:
        return [], _scope_summary(
            mode=MODE_NO_READABLE_KB,
            doc_ids=[],
            sample_titles=[],
            excluded_reason_counts=excluded,
        )
    formal_ids, dedupe_reasons = _canonicalize_duplicate_sources(conn, formal_ids)
    sample_titles = _titles_for(conn, formal_ids)
    return formal_ids, _scope_summary(
        mode=MODE_ALL_READABLE_FORMAL_KB,
        doc_ids=formal_ids,
        sample_titles=sample_titles,
        excluded_reason_counts=_merge_reason_counts(excluded, dedupe_reasons),
    )


def resolve_default_agent_retrieval_scope(
    conn: Any,
    *,
    user_id: str,
    is_admin: bool,
    kb_scope: dict[str, Any] | None = None,
    runtime_file_ids: list[str] | None = None,
    chat_session_id: str | None = None,
) -> tuple[dict[str, list[str]], dict[str, Any]]:
    """Resolve ordinary KB, distilled KB, and exact readable source-run scopes."""
    doc_ids, summary = resolve_default_agent_kb_doc_ids(
        conn,
        user_id=user_id,
        is_admin=is_admin,
        kb_scope=kb_scope,
        runtime_file_ids=runtime_file_ids,
        chat_session_id=chat_session_id,
    )
    if not doc_ids:
        return {
            "ordinary_kb_doc_ids": [],
            "distilled_kb_doc_ids": [],
            "document_source_run_ids": [],
        }, {**summary, "ordinary_doc_count": 0, "distilled_doc_count": 0, "source_run_count": 0}

    rows = fetch_all(
        conn,
        "SELECT doc_id,source_channel FROM kb_documents WHERE doc_id = ANY(%s)",
        (doc_ids,),
    )
    channel_by_id = {
        str(row.get("doc_id") or ""): str(row.get("source_channel") or "").strip().lower()
        for row in rows
    }
    distilled_doc_ids = [doc_id for doc_id in doc_ids if channel_by_id.get(doc_id) == "distillation"]
    ordinary_doc_ids = [doc_id for doc_id in doc_ids if doc_id not in set(distilled_doc_ids)]

    source_run_ids: list[str] = []
    if distilled_doc_ids:
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        distilled_set = set(distilled_doc_ids)
        versions = fetch_all(
            conn,
            """SELECT version_id,run_id
               FROM distilled_document_versions
               WHERE lifecycle_status='current' AND run_id IS NOT NULL""",
        )
        source_run_ids = list(
            dict.fromkeys(
                str(row.get("run_id") or "").strip()
                for row in versions
                if projected_kb_doc_id(str(row.get("version_id") or "")) in distilled_set
                and str(row.get("run_id") or "").strip()
            )
        )

    scope = {
        "ordinary_kb_doc_ids": ordinary_doc_ids,
        "distilled_kb_doc_ids": distilled_doc_ids,
        "document_source_run_ids": source_run_ids,
    }
    return scope, {
        **summary,
        "ordinary_doc_count": len(ordinary_doc_ids),
        "distilled_doc_count": len(distilled_doc_ids),
        "source_run_count": len(source_run_ids),
    }
