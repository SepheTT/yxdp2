"""Freeze exact document retrieval identities before touching an index.

The v2 compatibility contract pins canonical documents to ``(doc, parse)`` and
legacy rows to ``doc + parse IS NULL``. Document RAG vNext adds a stricter
typed union:

* canonical source documents use ``(doc, parse, projection)``;
* approved-derived and seed evidence use their own lifecycle identity/hash and
  never pretend to own a parse/projection;
* an unclassified or projection-less canonical document is not a valid v3
  scope.

``DocumentVersionScope`` deliberately keeps the old pair/null-run fields. This
lets existing v2 readers remain unchanged while the gateway opts into the v3
fail-closed contract with ``require_projection=True``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, TypeAlias

from app.core.database import fetch_one


class DocumentScopeError(ValueError):
    """Stable fail-closed error raised while resolving a v3 retrieval scope."""


@dataclass(frozen=True)
class CanonicalDocumentScope:
    doc_id: str
    active_parse_run_id: str
    active_projection_id: str
    retrieval_tier: str = "canonical"


@dataclass(frozen=True)
class ApprovedDerivedScope:
    doc_id: str
    lifecycle_identity: str
    lifecycle_hash: str
    retrieval_tier: str = "approved_derived"


@dataclass(frozen=True)
class SeedScope:
    doc_id: str
    lifecycle_identity: str
    lifecycle_hash: str
    retrieval_tier: str = "seed"


ExactEvidenceScope: TypeAlias = CanonicalDocumentScope | ApprovedDerivedScope | SeedScope


@dataclass(frozen=True)
class DocumentVersionScope:
    """One immutable snapshot shared by every reader in a retrieval request."""

    # Compatibility surfaces used by the existing v2 readers.
    canonical_pairs: tuple[tuple[str, str], ...] = ()
    legacy_doc_ids: tuple[str, ...] = ()
    unknown_doc_ids: tuple[str, ...] = ()

    # vNext typed identities.
    canonical_scopes: tuple[CanonicalDocumentScope, ...] = ()
    approved_derived_scopes: tuple[ApprovedDerivedScope, ...] = ()
    seed_scopes: tuple[SeedScope, ...] = ()
    missing_projection_doc_ids: tuple[str, ...] = ()
    unclassified_doc_ids: tuple[str, ...] = ()

    @property
    def canonical_doc_ids(self) -> tuple[str, ...]:
        return tuple(doc_id for doc_id, _ in self.canonical_pairs)

    @property
    def active_run_by_doc(self) -> dict[str, str]:
        return {doc_id: run_id for doc_id, run_id in self.canonical_pairs}

    @property
    def active_projection_by_doc(self) -> dict[str, str]:
        return {
            item.doc_id: item.active_projection_id
            for item in self.canonical_scopes
        }

    @property
    def canonical_triples(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (item.doc_id, item.active_parse_run_id, item.active_projection_id)
            for item in self.canonical_scopes
        )

    @property
    def lifecycle_scopes(self) -> tuple[tuple[str, str, str, str], ...]:
        return tuple(
            (item.doc_id, item.retrieval_tier, item.lifecycle_identity, item.lifecycle_hash)
            for item in (*self.approved_derived_scopes, *self.seed_scopes)
        )

    @property
    def exact_evidence_scopes(self) -> tuple[ExactEvidenceScope, ...]:
        return (*self.canonical_scopes, *self.approved_derived_scopes, *self.seed_scopes)

    @property
    def resolved_doc_ids(self) -> tuple[str, ...]:
        return tuple(item.doc_id for item in self.exact_evidence_scopes)

    def is_empty(self) -> bool:
        return not (
            self.canonical_pairs
            or self.canonical_scopes
            or self.legacy_doc_ids
            or self.approved_derived_scopes
            or self.seed_scopes
        )

    def is_v3_empty(self) -> bool:
        return not self.exact_evidence_scopes

    def assert_v3_complete(self) -> None:
        if self.unknown_doc_ids:
            raise DocumentScopeError("document_scope_unknown")
        if self.missing_projection_doc_ids:
            raise DocumentScopeError("projection_scope_missing")
        if self.unclassified_doc_ids or self.legacy_doc_ids:
            raise DocumentScopeError("unclassified_evidence_tier")

    def as_query_kwargs(self) -> dict[str, Any]:
        return {
            "doc_run_pairs": list(self.canonical_pairs),
            "doc_projection_triples": list(self.canonical_triples),
            "lifecycle_scopes": list(self.lifecycle_scopes),
            "legacy_doc_ids": list(self.legacy_doc_ids),
        }


@dataclass
class _Resolution:
    canonical_pairs: list[tuple[str, str]] = field(default_factory=list)
    canonical_scopes: list[CanonicalDocumentScope] = field(default_factory=list)
    approved: list[ApprovedDerivedScope] = field(default_factory=list)
    seed: list[SeedScope] = field(default_factory=list)
    legacy: list[str] = field(default_factory=list)
    missing_projection: list[str] = field(default_factory=list)
    unclassified: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)


def _clean_ids(doc_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(str(item).strip() for item in doc_ids if str(item or "").strip()))


def _document_state(row: dict[str, Any]) -> dict[str, Any]:
    """Accept both the production JSON snapshot and simple unit-test rows."""
    nested = row.get("document_state")
    return nested if isinstance(nested, dict) else row


def _clean_tier(value: Any) -> str:
    tier = str(value or "").strip().lower().replace("-", "_")
    aliases = {
        "canonical_document": "canonical",
        "approved": "approved_derived",
        "approved_knowledge": "approved_derived",
        "derived": "approved_derived",
    }
    return aliases.get(tier, tier)


def resolve_document_version_scope(
    conn: Any,
    doc_ids: Iterable[str],
    *,
    require_projection: bool = False,
    historical_doc_ids: Iterable[str] = (),
) -> DocumentVersionScope:
    """Resolve the requested documents once into an immutable exact snapshot.

    ``to_jsonb`` keeps this resolver rolling-upgrade safe: an old database row
    simply lacks the additive vNext keys instead of making the SELECT itself
    fail before migrations have landed. The v3 gateway still rejects a
    canonical row without an active projection.
    """
    from app.core.database import fetch_all

    ids = _clean_ids(doc_ids)
    if not ids:
        return DocumentVersionScope()
    # Serialize only the fields used below and by eligibility_reason. Large
    # unrelated document payloads must not be toasted or sent on every search.
    # Catalog discovery retains the old rolling-upgrade behavior: absent
    # additive fields become JSON null, with the same row.get() semantics.
    state_columns = (
        "doc_id", "active_parse_run_id", "active_retrieval_projection_id",
        "retrieval_tier", "lifecycle_identity", "lifecycle_hash",
        "source_version_state", "default_retrieval_excluded",
    )
    present = {row["attname"] for row in fetch_all(
        conn, """SELECT attname FROM pg_attribute
                  WHERE attrelid = to_regclass('kb_documents')
                    AND attname = ANY(%s) AND NOT attisdropped""", (list(state_columns),))
        if row.get("attname")}
    projected = ", ".join(
        column if column in present or column in {"doc_id", "active_parse_run_id"}
        else f"NULL AS {column}" for column in state_columns)
    rows = fetch_all(
        conn,
        f"""SELECT d.doc_id,d.active_parse_run_id,to_jsonb(d) AS document_state
             FROM (SELECT {projected} FROM kb_documents WHERE doc_id = ANY(%s)) AS d
             ORDER BY d.doc_id""",
        (ids,),
    )
    resolution = _Resolution()
    seen: set[str] = set()
    for raw_row in rows:
        row = _document_state(raw_row)
        doc_id = str(row.get("doc_id") or "").strip()
        if not doc_id:
            continue
        seen.add(doc_id)
        from app.services.document_source_version_service import eligibility_reason
        reason = eligibility_reason(row)
        if reason and (doc_id not in historical_doc_ids or reason not in {'source_superseded', 'source_default_excluded'}):
            continue
        active_run = str(row.get("active_parse_run_id") or "").strip()
        active_projection = str(row.get("active_retrieval_projection_id") or "").strip()
        tier = _clean_tier(row.get("retrieval_tier"))
        lifecycle_identity = str(row.get("lifecycle_identity") or "").strip()
        lifecycle_hash = str(row.get("lifecycle_hash") or "").strip()

        if active_run:
            resolution.canonical_pairs.append((doc_id, active_run))
            if tier != "canonical":
                # V2 keeps the parse pair, but v3 never guesses a tier merely
                # because the document has an active parse pointer.
                resolution.unclassified.append(doc_id)
            elif active_projection:
                resolution.canonical_scopes.append(
                    CanonicalDocumentScope(doc_id, active_run, active_projection)
                )
            else:
                resolution.missing_projection.append(doc_id)
            continue

        if tier == "approved_derived":
            if lifecycle_identity and lifecycle_hash:
                resolution.approved.append(
                    ApprovedDerivedScope(doc_id, lifecycle_identity, lifecycle_hash)
                )
            else:
                resolution.unclassified.append(doc_id)
            continue
        if tier == "seed":
            if lifecycle_identity and lifecycle_hash:
                resolution.seed.append(SeedScope(doc_id, lifecycle_identity, lifecycle_hash))
            else:
                resolution.unclassified.append(doc_id)
            continue

        if tier:
            resolution.unclassified.append(doc_id)
        # V2 compatibility only. A v3 caller rejects this below.
        resolution.legacy.append(doc_id)

    resolution.unknown = [doc_id for doc_id in ids if doc_id not in seen]
    scope = DocumentVersionScope(
        canonical_pairs=tuple(resolution.canonical_pairs),
        legacy_doc_ids=tuple(resolution.legacy),
        unknown_doc_ids=tuple(resolution.unknown),
        canonical_scopes=tuple(resolution.canonical_scopes),
        approved_derived_scopes=tuple(resolution.approved),
        seed_scopes=tuple(resolution.seed),
        missing_projection_doc_ids=tuple(resolution.missing_projection),
        unclassified_doc_ids=tuple(resolution.unclassified),
    )
    if require_projection:
        scope.assert_v3_complete()
    return scope


def was_live_projection(conn: Any, doc_id: str, parse_run_id: str, projection_id: str) -> bool:
    """A projection that was active for this document until a rebuild superseded it.

    Its rows are retained (never edited), so an answer that cited it can still show
    exactly what it cited. A version that never went live does not qualify.
    """
    return bool(fetch_one(
        conn,
        """SELECT 1 FROM document_retrieval_projections
            WHERE projection_id = %s AND source_document_id = %s AND parse_run_id = %s
              AND status = 'superseded' AND activated_at IS NOT NULL""",
        (projection_id, doc_id, parse_run_id),
    ))


def resolve_active_parse_run(conn: Any, doc_id: str) -> str | None:
    scope = resolve_document_version_scope(conn, [doc_id])
    return scope.active_run_by_doc.get(str(doc_id).strip())


def kb_chunk_version_filter(
    scope: DocumentVersionScope,
    *,
    alias: str = "kc",
    require_projection: bool = False,
    historical_doc_ids: Iterable[str] = (),
) -> tuple[str, list[Any]]:
    """SQL predicate selecting exact active rows without widening on empty scope."""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.canonical_scopes:
        clauses.append(
            f"(({alias}.doc_id, {alias}.parse_run_id, {alias}.projection_id) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[])))"
        )
        params.extend(
            [
                [item.doc_id for item in scope.canonical_scopes],
                [item.active_parse_run_id for item in scope.canonical_scopes],
                [item.active_projection_id for item in scope.canonical_scopes],
            ]
        )
    projected_pairs = {
        (item.doc_id, item.active_parse_run_id) for item in scope.canonical_scopes
    }
    compatibility_pairs = tuple(pair for pair in scope.canonical_pairs if pair not in projected_pairs)
    if compatibility_pairs and not require_projection:
        clauses.append(
            f"(({alias}.doc_id, {alias}.parse_run_id) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[])))"
        )
        params.append([doc_id for doc_id, _ in compatibility_pairs])
        params.append([run_id for _, run_id in compatibility_pairs])
    if scope.approved_derived_scopes:
        clauses.append(
            f"(({alias}.doc_id, {alias}.lifecycle_identity, {alias}.lifecycle_hash) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[])) "
            f"AND {alias}.retrieval_tier = 'approved_derived' "
            f"AND {alias}.parse_run_id IS NULL AND {alias}.projection_id IS NULL)"
        )
        params.extend(
            [
                [item.doc_id for item in scope.approved_derived_scopes],
                [item.lifecycle_identity for item in scope.approved_derived_scopes],
                [item.lifecycle_hash for item in scope.approved_derived_scopes],
            ]
        )
    if scope.seed_scopes:
        clauses.append(
            f"(({alias}.doc_id, {alias}.lifecycle_identity, {alias}.lifecycle_hash) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[])) "
            f"AND {alias}.retrieval_tier = 'seed' "
            f"AND {alias}.parse_run_id IS NULL AND {alias}.projection_id IS NULL)"
        )
        params.extend(
            [
                [item.doc_id for item in scope.seed_scopes],
                [item.lifecycle_identity for item in scope.seed_scopes],
                [item.lifecycle_hash for item in scope.seed_scopes],
            ]
        )
    if scope.legacy_doc_ids and not require_projection:
        clauses.append(f"({alias}.doc_id = ANY(%s) AND {alias}.parse_run_id IS NULL)")
        params.append(list(scope.legacy_doc_ids))
    if not clauses:
        return "FALSE", []
    return "(" + " OR ".join(clauses) + ")", params


def linearrag_projection_filter(
    scope: DocumentVersionScope,
    *,
    alias: str,
) -> tuple[str, list[Any]]:
    """Exact graph scope: canonical triples plus explicit legacy null rows only."""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.canonical_scopes:
        clauses.append(
            f"(({alias}.doc_id, {alias}.parse_run_id, {alias}.projection_id) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[])))"
        )
        params.extend(
            [
                [item.doc_id for item in scope.canonical_scopes],
                [item.active_parse_run_id for item in scope.canonical_scopes],
                [item.active_projection_id for item in scope.canonical_scopes],
            ]
        )
    projected_pairs = {
        (item.doc_id, item.active_parse_run_id) for item in scope.canonical_scopes
    }
    compatibility_pairs = tuple(
        pair for pair in scope.canonical_pairs if pair not in projected_pairs
    )
    if compatibility_pairs:
        clauses.append(
            f"(({alias}.doc_id, {alias}.parse_run_id) IN "
            "(SELECT * FROM unnest(%s::text[], %s::text[])) "
            f"AND {alias}.projection_id IS NULL)"
        )
        params.extend(
            [
                [doc_id for doc_id, _run_id in compatibility_pairs],
                [run_id for _doc_id, run_id in compatibility_pairs],
            ]
        )
    if scope.legacy_doc_ids:
        clauses.append(
            f"({alias}.doc_id = ANY(%s) AND {alias}.parse_run_id IS NULL "
            f"AND {alias}.projection_id IS NULL)"
        )
        params.append(list(scope.legacy_doc_ids))
    return ("(" + " OR ".join(clauses) + ")", params) if clauses else ("FALSE", [])


def active_version_predicate(
    *,
    alias: str = "kc",
    run_column: str = "parse_run_id",
    projection_column: str = "projection_id",
) -> str:
    """Pin a chunk row to the document's active parse/projection pair.

    ``IS NOT DISTINCT FROM`` intentionally preserves the legacy pair where
    both active pointers and both denormalized chunk fields are NULL.  A
    canonical v3 row must match both pointers; matching the parse run alone
    could expose a superseded projection rebuilt for the same parse.
    """
    return (
        f"({alias}.{run_column} IS NOT DISTINCT FROM "
        f"(SELECT dv.active_parse_run_id FROM kb_documents dv WHERE dv.doc_id = {alias}.doc_id) "
        f"AND {alias}.{projection_column} IS NOT DISTINCT FROM "
        f"(SELECT dv.active_retrieval_projection_id FROM kb_documents dv "
        f"WHERE dv.doc_id = {alias}.doc_id))"
    )


def active_kb_chunk_filter(*, alias: str = "kc", doc_alias: str = "d") -> str:
    return (
        f"({alias}.parse_run_id IS NOT DISTINCT FROM {doc_alias}.active_parse_run_id "
        f"AND {alias}.projection_id IS NOT DISTINCT FROM "
        f"{doc_alias}.active_retrieval_projection_id)"
    )
