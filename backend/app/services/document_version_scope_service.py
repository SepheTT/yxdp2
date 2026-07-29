"""Version-safe scope resolution for KB reads (D9 mixed-migration contract).

Every retrieval path resolves `doc_id → active_parse_run_id` here *first*, then
queries by exact version:

* canonical document (`active_parse_run_id IS NOT NULL`) → `(doc_id, run_id)` pair
* legacy / derived document (pointer NULL) → `doc_id` + `run_id IS NULL`
* anything else (staged, superseded) → invisible to ordinary queries

This is a permanent safety contract, not a migration flag: it stays in force
whatever `DOCUMENT_IR_UNIFIED_INGEST_MODE` is set to, because once versioned rows
exist a doc-only query would mix them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass(frozen=True)
class DocumentVersionScope:
    """Grouped, exact-version query scope for a set of documents."""

    canonical_pairs: tuple[tuple[str, str], ...] = ()
    legacy_doc_ids: tuple[str, ...] = ()
    unknown_doc_ids: tuple[str, ...] = ()

    @property
    def canonical_doc_ids(self) -> tuple[str, ...]:
        return tuple(doc_id for doc_id, _ in self.canonical_pairs)

    @property
    def active_run_by_doc(self) -> dict[str, str]:
        return {doc_id: run_id for doc_id, run_id in self.canonical_pairs}

    def is_empty(self) -> bool:
        return not self.canonical_pairs and not self.legacy_doc_ids

    def as_query_kwargs(self) -> dict[str, Any]:
        return {
            "doc_run_pairs": list(self.canonical_pairs),
            "legacy_doc_ids": list(self.legacy_doc_ids),
        }


@dataclass
class _Resolution:
    canonical: list[tuple[str, str]] = field(default_factory=list)
    legacy: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)


def _clean_ids(doc_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(str(item).strip() for item in doc_ids if str(item or "").strip()))


def resolve_document_version_scope(conn: Any, doc_ids: Iterable[str]) -> DocumentVersionScope:
    """Snapshot each document's active version before querying any index.

    A request that resolved the old pointer keeps reading the old verified
    projection even if activation commits mid-flight, because the old rows are
    not un-searchable'd during the switch (D9 concurrency guarantee).
    """
    # Resolved per call rather than bound at import time: this helper is invoked
    # from many modules and must always see the connection helper that is
    # actually installed, not the one that happened to be present on first import.
    from app.core.database import fetch_all

    ids = _clean_ids(doc_ids)
    if not ids:
        return DocumentVersionScope()
    rows = fetch_all(
        conn,
        "SELECT doc_id, active_parse_run_id FROM kb_documents WHERE doc_id = ANY(%s)",
        (ids,),
    )
    resolution = _Resolution()
    seen: set[str] = set()
    for row in rows:
        doc_id = str(row.get("doc_id") or "").strip()
        if not doc_id:
            continue
        seen.add(doc_id)
        active_run = str(row.get("active_parse_run_id") or "").strip()
        if active_run:
            resolution.canonical.append((doc_id, active_run))
        else:
            resolution.legacy.append(doc_id)
    resolution.unknown = [doc_id for doc_id in ids if doc_id not in seen]
    return DocumentVersionScope(
        canonical_pairs=tuple(resolution.canonical),
        legacy_doc_ids=tuple(resolution.legacy),
        unknown_doc_ids=tuple(resolution.unknown),
    )


def resolve_active_parse_run(conn: Any, doc_id: str) -> str | None:
    scope = resolve_document_version_scope(conn, [doc_id])
    return scope.active_run_by_doc.get(str(doc_id).strip())


def kb_chunk_version_filter(scope: DocumentVersionScope, *, alias: str = "kc") -> tuple[str, list[Any]]:
    """SQL predicate selecting exactly the active version of each document.

    Returns ``("FALSE", [])`` for an empty scope so a caller cannot accidentally
    widen to every row by concatenating an empty string.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if scope.canonical_pairs:
        clauses.append(
            f"(({alias}.doc_id, {alias}.parse_run_id) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[])))"
        )
        params.append([doc_id for doc_id, _ in scope.canonical_pairs])
        params.append([run_id for _, run_id in scope.canonical_pairs])
    if scope.legacy_doc_ids:
        clauses.append(f"({alias}.doc_id = ANY(%s) AND {alias}.parse_run_id IS NULL)")
        params.append(list(scope.legacy_doc_ids))
    if not clauses:
        return "FALSE", []
    return "(" + " OR ".join(clauses) + ")", params


def active_version_predicate(*, alias: str = "kc", run_column: str = "parse_run_id") -> str:
    """Self-contained active-version predicate for a single-table query.

    `IS NOT DISTINCT FROM` covers both cases in one comparison: a canonical row
    must equal the document's active pointer, and a legacy/derived row must be
    NULL when the pointer is NULL. Staged and superseded versions match neither.
    """
    return (
        f"{alias}.{run_column} IS NOT DISTINCT FROM "
        f"(SELECT dv.active_parse_run_id FROM kb_documents dv WHERE dv.doc_id = {alias}.doc_id)"
    )


def active_kb_chunk_filter(*, alias: str = "kc", doc_alias: str = "d") -> str:
    """Correlated predicate for queries that already join kb_documents.

    Used where the query cannot pre-resolve a document list (list/count/recency
    paths): a row belongs to the active version, or the document has no
    canonical pointer and the row is a legacy null-run row.
    """
    return (
        f"(({doc_alias}.active_parse_run_id IS NOT NULL "
        f"  AND {alias}.parse_run_id = {doc_alias}.active_parse_run_id) "
        f" OR ({doc_alias}.active_parse_run_id IS NULL AND {alias}.parse_run_id IS NULL))"
    )
