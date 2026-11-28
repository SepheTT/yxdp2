"""Document RAG vNext retrieval gateway.

This module owns authorization-to-scope resolution, one immutable scope
snapshot per request, exact evidence-tier validation, child retrieval, and
bounded parent context expansion. It intentionally does not perform LLM
answerability or relax the runtime's one-child evidence validator.
"""
from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
import hashlib
import json
import logging
import math
import re
import time
import unicodedata
from typing import Any, Iterator, Literal

import psycopg

from app.core.database import fetch_all, fetch_one
from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.services.document_source_version_service import filter_default_doc_ids, persisted_history_doc_ids
from app.services.document_version_scope_service import (
    ApprovedDerivedScope,
    CanonicalDocumentScope,
    DocumentScopeError,
    DocumentVersionScope,
    ExactEvidenceScope,
    SeedScope,
    resolve_document_version_scope,
)
from app.services.library_access_service import (
    resolve_readable_doc_ids,
    resolve_readable_doc_ids_for_skill,
)
from app.services.document_ingest_contract import unicode_tokenizer_v1
from app.services.document_find_text import LAYOUT_WHITESPACE, layout_find_key
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir_view
from app.services.document_retrieval_projection_service import build_table_row_context, table_row_context_view
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_structure_contract import graph_qa_eligible, FIGURE_TEXT_KIND, FIGURE_TEXT_POLICY, figure_text_from_ref
from app.retrieval.query_priority_terms import (
    prioritize_candidates,
    select_lexical_dimension_facets,
    select_lexical_entity_facets,
    select_lexical_query_facets,
    select_lexical_residual_relation_facets,
)


RETRIEVAL_CONTRACT_VERSION = "document_retrieval_gateway/v3"
RETRIEVAL_RECEIPT_VERSION = "document_retrieval_receipt/v1"
UNSUPPORTED_SEARCH_UNIT_TIER = "semantic_search_unit"
UNSUPPORTED_SEARCH_UNIT_LIMITATION = "unsupported_semantic_search_unit_ignored"
MAX_CANDIDATE_BUDGET = 36
MAX_PROVIDER_RECALL_BUDGET = 90
MAX_CONTEXT_TOKEN_BUDGET = 3200
DEFAULT_RETRIEVAL_DEADLINE_SECONDS = 3.5
# Must cover DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS: ~1000-document scopes
# need 7-8s when index pages are out of the OS cache.
MAX_RETRIEVAL_DEADLINE_SECONDS = 15.0
# Lazy provider imports and analyzer initialization are synchronous. A caller
# deadline below this floor cannot safely start any ranked provider, so fail
# closed before doing work that cannot be cancelled. Normal requests retain
# the full hybrid/LinearRAG routes.
MIN_PROVIDER_START_BUDGET_SECONDS = 1.9
_SHA256_URI_RE = re.compile(r"sha256:[0-9a-f]{64}")
# A host-declared lexical-only fallback performs no embedding and never enters
# LinearRAG, so it can safely use the remaining request budget after a slow or
# failed primary embedding attempt.
MIN_LEXICAL_PROVIDER_START_BUDGET_SECONDS = 0.1
_AUTH_KINDS = {
    "user_chat",
    "mcp_user",
    "skill_run",
    "review_run",
    "content_validation",
    "admin_diagnostic",
    "agent_run",
}
_INTENTS = {
    "semantic",
    "section_enumeration",
    "list_enumeration",
    "table_lookup",
    "table_matrix",
    "flow_path",
    "mixed",
    "unknown",
}
_RESOLVED_SCOPE_SEAL = object()
_CLAUSE_CONTEXT_PATTERN = re.compile(
    r"(?:共识意见|共识建议|意见|建议|推荐|条款|章节|"
    r"statement|section|clause)\s*[:：#第]?\s*(\d+(?:\.\d+)+)",
    re.IGNORECASE,
)
_CLAUSE_PREFIX_PATTERN = re.compile(
    r"(?:第\s*)?(\d+(?:\.\d+)+)\s*(?:条|节|章节|章|款|项)",
    re.IGNORECASE,
)
_CLAUSE_LEADING_DEEP_PATTERN = re.compile(
    r"^\s*(\d+(?:\.\d+){2,})\s*(?=[\u3400-\u9fff])",
    re.IGNORECASE,
)
_TITLE_EXTENSION_RE = re.compile(r"\.(?:pdf|docx?|md|txt)$", re.IGNORECASE)
_TITLE_COPY_SUFFIX_RE = re.compile(
    r"(?:[\s_\-‐‑‒–—―]*)?(?:副本|加水印|copy)$",
    re.IGNORECASE,
)
_TITLE_NUMBER_SUFFIX_RE = re.compile(r"(?:[\s_\-‐‑‒–—―]*)?\(\d+\)$")
_TITLE_SEPARATOR_RE = re.compile(r"[\s_\-‐‑‒–—―]+")
_NUMERIC_RANGE_RE = re.compile(
    r"(?P<lower_op>[>≥]?)\s*(?P<lower>\d+(?:\.\d+)?)\s*"
    r"(?:~|～|至|[-–—])\s*"
    r"(?P<upper_op>[<≤]?)\s*(?P<upper>\d+(?:\.\d+)?)"
)
_NUMERIC_UNIT_FACET_RE = re.compile(
    r"^(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>mg\s*/\s*kg|kg|公斤|千克|mg|g|ml|毫升|岁|月龄|个月|天|日|周|次)$",
    re.IGNORECASE,
)
_RANGE_UNIT_RE = re.compile(
    r"^\s*(?P<unit>mg\s*/\s*kg|kg|公斤|千克|mg|g|ml|毫升|岁|月龄|个月|天|日|周|次)"
    r"(?![a-z0-9.])",
    re.IGNORECASE,
)


class DocumentRetrievalGatewayError(ValueError):
    """Stable fail-closed gateway error."""


_RetrievalDeadlineExceeded = RetrievalDeadlineExceeded


@dataclass
class _DeadlineBudget:
    deadline_monotonic: float
    stage: str = "initialization"
    resolved_scope: ResolvedRetrievalScope | None = None
    cancelled_stage: str | None = None

    def check(self, stage: str | None = None) -> None:
        effective_stage = str(stage or self.cancelled_stage or self.stage or "unknown")
        if self.cancelled_stage is not None:
            raise _RetrievalDeadlineExceeded(self.cancelled_stage)
        if time.monotonic() >= self.deadline_monotonic:
            raise _RetrievalDeadlineExceeded(effective_stage)

    def remaining_statement_ms(self) -> int:
        self.check()
        remaining_ms = int((self.deadline_monotonic - time.monotonic()) * 1000)
        # PostgreSQL interprets zero as "no timeout". Sacrifice the final
        # sub-millisecond rather than accidentally disabling cancellation.
        if remaining_ms < 1:
            raise _RetrievalDeadlineExceeded(self.stage)
        return remaining_ms

    @contextmanager
    def in_stage(self, stage: str) -> Iterator[None]:
        previous = self.stage
        self.stage = str(stage or "unknown")
        try:
            self.check()
            yield
            self.check()
        finally:
            self.stage = previous


_PG_TIMEOUT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|min|h|d)?\s*$", re.I)


def _postgres_timeout_ms(value: Any) -> int | None:
    match = _PG_TIMEOUT_RE.match(str(value or ""))
    if not match:
        return None
    amount = float(match.group(1))
    unit = str(match.group(2) or "ms").lower()
    multiplier = {"ms": 1, "s": 1000, "min": 60_000, "h": 3_600_000, "d": 86_400_000}[unit]
    timeout_ms = int(amount * multiplier)
    return timeout_ms if timeout_ms > 0 else None


# Original production replay: structure hydration 0.861 s plus cold query
# segmentation 0.843 s. Reserve 2 s (1.704 s observed + ~0.3 s headroom)
# for candidate selection/hydration; this shortens SQL, never the total budget.
STRUCTURAL_HYDRATION_RESERVE_SECONDS = 2.0


class _PostgresDeadlineCursor:
    def __init__(self, owner: "_PostgresDeadlineConnection", cursor: Any):
        self._owner = owner
        self._cursor = cursor

    def __enter__(self) -> "_PostgresDeadlineCursor":
        entered = self._cursor.__enter__()
        if entered is not None:
            self._cursor = entered
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> Any:
        return self._cursor.__exit__(exc_type, exc, traceback)

    def execute(self, query: Any, params: Any = None, **kwargs: Any) -> "_PostgresDeadlineCursor":
        self._owner._run_statement(
            lambda: self._cursor.execute(query, params, **kwargs)
        )
        return self

    def __iter__(self):
        return iter(self._cursor)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)


class _PostgresDeadlineConnection:
    """Read-only connection proxy enforcing one absolute gateway deadline.

    Every SQL statement receives the *current* remaining budget. A savepoint
    contains PostgreSQL's transaction-aborted state after QueryCanceled, and
    rolling back to it also restores the caller's prior transaction-local
    statement_timeout. The gateway never commits or rolls back the outer
    transaction.
    """

    def __init__(self, conn: Any, budget: _DeadlineBudget):
        self._conn = conn
        self._budget = budget
        self._savepoint_counter = 0

    def _current_statement_timeout_ms(self) -> int | None:
        self._budget.check()
        row = self._conn.execute(
            "SELECT current_setting('statement_timeout') AS statement_timeout"
        ).fetchone()
        self._budget.check()
        if isinstance(row, dict):
            value = row.get("statement_timeout")
        elif isinstance(row, (tuple, list)) and row:
            value = row[0]
        else:
            value = None
        return _postgres_timeout_ms(value)

    def _inside_savepoint(self, operation: Any) -> Any:
        self._budget.check()
        self._savepoint_counter += 1
        savepoint = f"document_retrieval_deadline_{id(self):x}_{self._savepoint_counter}"
        self._conn.execute(f"SAVEPOINT {savepoint}")
        try:
            # Read the caller's configuration *inside* the recovery boundary:
            # even an unusually small pre-existing timeout cannot leave the
            # outer transaction aborted while we inspect it.
            existing_timeout_ms = self._current_statement_timeout_ms()
            gateway_timeout_ms = self._budget.remaining_statement_ms()
            effective_timeout_ms = min(
                gateway_timeout_ms,
                existing_timeout_ms
                if existing_timeout_ms is not None
                else gateway_timeout_ms,
            )
            self._conn.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (f"{effective_timeout_ms}ms",),
            )
            result = operation()
        except psycopg.errors.QueryCanceled as exc:
            self._budget.cancelled_stage = self._budget.stage
            self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise _RetrievalDeadlineExceeded(self._budget.stage) from exc
        except BaseException:
            self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise
        else:
            # All gateway SQL is read-only. Rolling back the savepoint restores
            # the exact prior SET/SET LOCAL value without touching outer work.
            self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            self._budget.check()
            return result

    def _run_statement(self, operation: Any) -> Any:
        if bool(getattr(self._conn, "autocommit", False)):
            # There is no caller transaction to preserve in autocommit mode;
            # create one only for SET LOCAL/savepoint lifetime.
            with self._conn.transaction():
                return self._inside_savepoint(operation)
        return self._inside_savepoint(operation)

    def execute(self, query: Any, params: Any = None, **kwargs: Any) -> Any:
        return self._run_statement(
            lambda: self._conn.execute(query, params, **kwargs)
        )

    def cursor(self, *args: Any, **kwargs: Any) -> _PostgresDeadlineCursor:
        return _PostgresDeadlineCursor(self, self._conn.cursor(*args, **kwargs))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def _deadline_connection(conn: Any, budget: _DeadlineBudget) -> Any:
    # Compose absolute deadlines without nesting SQL proxies or shortening the
    # caller's budget: the outer connection remains usable after this scope.
    while isinstance(conn, _PostgresDeadlineConnection):
        budget.deadline_monotonic = min(
            budget.deadline_monotonic, conn._budget.deadline_monotonic
        )
        if conn._budget.cancelled_stage is not None:
            budget.cancelled_stage = conn._budget.cancelled_stage
        conn = conn._conn
    return (
        _PostgresDeadlineConnection(conn, budget)
        if isinstance(conn, psycopg.Connection)
        else conn
    )


@dataclass(frozen=True)
class AuthorizationContext:
    kind: Literal[
        "patient_record",
        "user_chat",
        "mcp_user",
        "skill_run",
        "review_run",
        "content_validation",
        "admin_diagnostic",
        "agent_run",
    ]
    actor_user_id: str = ""
    persisted_run_id: str | None = None
    skill_version_id: str | None = None
    deployment_id: str | None = None
    generation: int | None = None
    owner_token: str | None = None
    session_id: str | None = None
    attempt_id: str | None = None
    invocation_id: str | None = None
    patient_record_context: dict | None = None


@dataclass(frozen=True)
class RequestedScope:
    requested_doc_ids: tuple[str, ...] = ()
    folder_ids: tuple[str, ...] = ()
    all_readable: bool = False
    document_source_run_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocumentSourceRunScope:
    run_id: str
    retrieval_tier: Literal["document_source"] = "document_source"


@dataclass(frozen=True)
class _DocumentDisplayMetadata:
    """Mutable library display data frozen beside an immutable evidence scope.

    A document title is deliberately not part of evidence identity: renaming a
    library file must not invalidate its parse/projection or lifecycle hashes.
    It is nevertheless authoritative presentation data, so retrieval results
    must read it from ``kb_documents`` for every request instead of trusting a
    stale title copied into a projection or search index.
    """

    doc_id: str
    doc_title: str


@dataclass(frozen=True)
class ResolvedRetrievalScope:
    authorization_scope_hash: str
    authorization_kind: str
    actor_user_id: str
    canonical_scopes: tuple[CanonicalDocumentScope, ...]
    approved_derived_scopes: tuple[ApprovedDerivedScope, ...]
    seed_scopes: tuple[SeedScope, ...]
    document_source_scopes: tuple[DocumentSourceRunScope, ...]
    denied_requested_ids: tuple[str, ...]
    denied_source_run_ids: tuple[str, ...]
    persisted_run_id: str | None = None
    skill_version_id: str | None = None
    deployment_id: str | None = None
    generation: int | None = None
    _historical_doc_ids: frozenset[str] = field(repr=False, compare=False, default_factory=frozenset)
    _source_excluded_reason_counts: dict[str, int] = field(repr=False, compare=False, default_factory=dict)
    _version_scope: DocumentVersionScope = field(repr=False, compare=False, default_factory=DocumentVersionScope)
    _display_metadata: tuple[_DocumentDisplayMetadata, ...] = field(
        repr=False,
        compare=False,
        default=(),
    )
    _seal: object = field(repr=False, compare=False, default=None)

    @property
    def document_version_scope(self) -> DocumentVersionScope:
        if self._seal is not _RESOLVED_SCOPE_SEAL:
            raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
        return self._version_scope

    def authoritative_doc_title(self, doc_id: str) -> str:
        if self._seal is not _RESOLVED_SCOPE_SEAL:
            raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
        key = str(doc_id or "").strip()
        matches = [
            item.doc_title for item in self._display_metadata if item.doc_id == key
        ]
        if len(matches) != 1:
            raise DocumentRetrievalGatewayError("document_display_metadata_missing")
        return matches[0]

    @property
    def doc_ids(self) -> tuple[str, ...]:
        return tuple(
            item.doc_id
            for item in (
                *self.canonical_scopes,
                *self.approved_derived_scopes,
                *self.seed_scopes,
            )
        )

    def is_empty(self) -> bool:
        return not self.doc_ids and not self.document_source_scopes


@dataclass(frozen=True)
class RetrievedContextBundle:
    candidates: tuple[dict[str, Any], ...]
    parent_contexts: tuple[dict[str, Any], ...]
    resolved_scope: ResolvedRetrievalScope | None
    trace: dict[str, Any]
    receipt: dict[str, Any]
    limitations: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract_version": RETRIEVAL_CONTRACT_VERSION,
            "candidates": [dict(item) for item in self.candidates],
            "parent_contexts": [dict(item) for item in self.parent_contexts],
            "resolved_scope": _public_scope(self.resolved_scope),
            "trace": dict(self.trace),
            "receipt": dict(self.receipt),
            "limitations": list(self.limitations),
        }


def _clean_ids(values: Any) -> list[str]:
    return list(
        dict.fromkeys(
            str(value or "").strip()
            for value in (values or [])
            if str(value or "").strip()
        )
    )


def _v3_only_version_scope(scope: DocumentVersionScope) -> DocumentVersionScope:
    """Keep only complete typed identities from an implicit scope."""
    canonical_scopes = scope.canonical_scopes
    return DocumentVersionScope(
        canonical_pairs=tuple(
            (item.doc_id, item.active_parse_run_id) for item in canonical_scopes
        ),
        canonical_scopes=canonical_scopes,
        approved_derived_scopes=scope.approved_derived_scopes,
        seed_scopes=scope.seed_scopes,
    )


def _assert_explicit_v3_complete(
    scope: DocumentVersionScope,
    explicit_doc_ids: set[str],
) -> None:
    """Retain fail-closed errors for explicit members of an implicit scope."""
    if not explicit_doc_ids:
        return
    DocumentVersionScope(
        unknown_doc_ids=tuple(
            doc_id for doc_id in scope.unknown_doc_ids if doc_id in explicit_doc_ids
        ),
        missing_projection_doc_ids=tuple(
            doc_id
            for doc_id in scope.missing_projection_doc_ids
            if doc_id in explicit_doc_ids
        ),
        unclassified_doc_ids=tuple(
            doc_id
            for doc_id in scope.unclassified_doc_ids
            if doc_id in explicit_doc_ids
        ),
        legacy_doc_ids=tuple(
            doc_id for doc_id in scope.legacy_doc_ids if doc_id in explicit_doc_ids
        ),
    ).assert_v3_complete()


def _normalized_retrieval_tier(value: Any) -> str:
    tier = str(value or "").strip().lower().replace("-", "_")
    return {
        "canonical_document": "canonical",
        "approved": "approved_derived",
        "approved_knowledge": "approved_derived",
        "derived": "approved_derived",
    }.get(tier, tier)


def _resolve_authoritative_display_metadata(
    conn: Any,
    version_scope: DocumentVersionScope,
) -> tuple[_DocumentDisplayMetadata, ...]:
    """Freeze current DB titles without adding presentation data to identity.

    The second read repeats every exact identity column and compares it with the
    already-resolved scope. Under PostgreSQL READ COMMITTED this prevents a
    title from a newer document version being paired with an older frozen
    parse/projection (or lifecycle) identity if activation races this request.
    """

    exact_scopes = version_scope.exact_evidence_scopes
    if not exact_scopes:
        return ()
    doc_ids = [item.doc_id for item in exact_scopes]
    rows = fetch_all(
        conn,
        """SELECT doc_id,doc_title,active_parse_run_id,
                  active_retrieval_projection_id,retrieval_tier,
                  lifecycle_identity,lifecycle_hash
             FROM kb_documents
            WHERE doc_id=ANY(%s)
            ORDER BY doc_id""",
        (doc_ids,),
    )
    row_by_doc = {
        str(row.get("doc_id") or "").strip(): row
        for row in rows
        if str(row.get("doc_id") or "").strip()
    }
    metadata: list[_DocumentDisplayMetadata] = []
    for exact_scope in exact_scopes:
        row = row_by_doc.get(exact_scope.doc_id)
        title = str((row or {}).get("doc_title") or "").strip()
        if not row or not title:
            raise DocumentRetrievalGatewayError("document_display_metadata_missing")
        tier = _normalized_retrieval_tier(row.get("retrieval_tier"))
        if isinstance(exact_scope, CanonicalDocumentScope):
            identity_matches = (
                tier == "canonical"
                and str(row.get("active_parse_run_id") or "").strip()
                == exact_scope.active_parse_run_id
                and str(row.get("active_retrieval_projection_id") or "").strip()
                == exact_scope.active_projection_id
            )
        else:
            identity_matches = (
                tier == exact_scope.retrieval_tier
                and not str(row.get("active_parse_run_id") or "").strip()
                and not str(row.get("active_retrieval_projection_id") or "").strip()
                and str(row.get("lifecycle_identity") or "").strip()
                == exact_scope.lifecycle_identity
                and str(row.get("lifecycle_hash") or "").strip()
                == exact_scope.lifecycle_hash
            )
        if not identity_matches:
            raise DocumentRetrievalGatewayError(
                "document_scope_changed_during_resolution"
            )
        metadata.append(_DocumentDisplayMetadata(exact_scope.doc_id, title))
    return tuple(metadata)


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _stable_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _explicit_clause_references(query: str) -> tuple[str, ...]:
    """Return contextual, dotted clause references without guessing decimals."""
    text = str(query or "")
    references: list[str] = []
    for pattern in (
        _CLAUSE_CONTEXT_PATTERN,
        _CLAUSE_PREFIX_PATTERN,
        _CLAUSE_LEADING_DEEP_PATTERN,
    ):
        references.extend(match.group(1) for match in pattern.finditer(text))
    return tuple(dict.fromkeys(references))


def _normalized_section_path(value: Any) -> list[str]:
    parsed = value
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
    if not isinstance(parsed, (list, tuple)):
        return []
    return [str(item) for item in parsed if str(item or "").strip()]


def _is_exact_clause_prefix(text: Any, reference: str) -> bool:
    # A requested 6.3 must not match 6.3.1 or 6.30. The prefix is accepted
    # only when the next character cannot continue a numbered/alphanumeric ID.
    return bool(
        re.match(
            rf"^\s*{re.escape(reference)}(?![\dA-Za-z.])",
            str(text or ""),
            flags=re.IGNORECASE,
        )
    )


def _explicit_clause_anchor_hits(
    conn: Any,
    *,
    query: str,
    scope: ResolvedRetrievalScope,
    limit: int,
) -> tuple[list[dict[str, Any]], tuple[str, ...]]:
    """Load exact current-projection children for explicit clause references."""
    references = _explicit_clause_references(query)
    if not references or not scope.canonical_scopes or limit <= 0:
        return [], references
    triples = [
        (item.doc_id, item.active_parse_run_id, item.active_projection_id)
        for item in scope.canonical_scopes
    ]
    rows = fetch_all(
        conn,
        f"""SELECT kb_chunk_id AS chunk_id,doc_id,parse_run_id,projection_id,
                  retrieval_tier,semantic_parent_id,child_order_in_parent,
                  COALESCE(evidence_text,chunk_text) AS evidence_text,
                  source_unit_id,page_no,paragraph_id,evidence_text_hash,
                  section_path_json
             FROM kb_chunks
            WHERE (doc_id,parse_run_id,projection_id) IN
                  (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
              AND {exclude_figure_text_sql("source_ref_json")}
              AND BTRIM(COALESCE(evidence_text,chunk_text)) LIKE ANY(%s)
            ORDER BY doc_id,page_no,child_order_in_parent,kb_chunk_id
            LIMIT %s""",
        (
            [item[0] for item in triples],
            [item[1] for item in triples],
            [item[2] for item in triples],
            [f"{reference}%" for reference in references],
            max(1, int(limit) * 2),
        ),
    )
    anchors: list[dict[str, Any]] = []
    for row in rows:
        evidence_text = str(row.get("evidence_text") or "")
        matched = next(
            (
                reference
                for reference in references
                if _is_exact_clause_prefix(evidence_text, reference)
            ),
            None,
        )
        if not matched:
            continue
        anchors.append(
            {
                **row,
                "retrieval_score": 1.0,
                "exact_clause_anchor": True,
                "matched_clause_reference": matched,
            }
        )
        if len(anchors) >= limit:
            break
    return anchors, references


def _public_scope(scope: ResolvedRetrievalScope | None) -> dict[str, Any] | None:
    if scope is None:
        return None
    return {
        "authorization_scope_hash": scope.authorization_scope_hash,
        "canonical_scopes": [asdict(item) for item in scope.canonical_scopes],
        "approved_derived_scopes": [asdict(item) for item in scope.approved_derived_scopes],
        "seed_scopes": [asdict(item) for item in scope.seed_scopes],
        "document_source_scopes": [asdict(item) for item in scope.document_source_scopes],
        "denied_requested_ids": list(scope.denied_requested_ids),
        "denied_source_run_ids": list(scope.denied_source_run_ids),
    }


def _authenticated_actor(conn: Any, context: AuthorizationContext) -> tuple[str, bool]:
    kind = str(context.kind or "").strip()
    if kind not in _AUTH_KINDS:
        raise DocumentRetrievalGatewayError("authorization_context_invalid")
    if kind == "content_validation":
        deployment_id = str(context.deployment_id or "").strip()
        owner_token = str(context.owner_token or "").strip()
        try:
            generation = int(context.generation) if context.generation is not None else -1
        except (TypeError, ValueError):
            generation = -1
        if not deployment_id or not owner_token or generation < 0:
            raise DocumentRetrievalGatewayError("content_validation_identity_invalid")
        deployment = fetch_one(
            conn,
            """SELECT import_id,status,job_generation,job_id,created_by
                 FROM skill_asset_imports
                WHERE import_id=%s""",
            (deployment_id,),
        )
        if not deployment:
            raise DocumentRetrievalGatewayError("content_validation_deployment_not_found")
        if int(deployment.get("job_generation") or 0) != generation:
            raise DocumentRetrievalGatewayError("content_validation_generation_mismatch")
        if str(deployment.get("job_id") or "") != owner_token:
            raise DocumentRetrievalGatewayError("content_validation_owner_mismatch")
        if str(deployment.get("status") or "") not in {
            "indexing",
            "validation_required",
            "validation_failed",
            "ready_to_activate",
        }:
            raise DocumentRetrievalGatewayError("content_validation_state_invalid")
        # The deployment row, not a worker payload, owns actor identity.
        actor_user_id = str(deployment.get("created_by") or "").strip()
    else:
        actor_user_id = str(context.actor_user_id or "").strip()
    if not actor_user_id:
        raise DocumentRetrievalGatewayError("authorization_context_invalid")
    row = fetch_one(
        conn,
        "SELECT user_id, role, is_active FROM users WHERE user_id=%s",
        (actor_user_id,),
    )
    if not row or row.get("is_active") is not True:
        raise DocumentRetrievalGatewayError("actor_not_authenticated")
    is_admin = str(row.get("role") or "").strip().lower() == "admin"
    if kind == "admin_diagnostic" and not is_admin:
        raise DocumentRetrievalGatewayError("admin_diagnostic_forbidden")
    session_id = str(context.session_id or "").strip()
    if session_id:
        if kind not in {"user_chat", "agent_run"}:
            raise DocumentRetrievalGatewayError("unexpected_session_identity")
        session = fetch_one(conn, "SELECT user_id FROM chat_sessions WHERE session_id=%s", (session_id,))
        if not session or str(session.get("user_id") or "").strip() != actor_user_id:
            raise DocumentRetrievalGatewayError("persisted_session_actor_mismatch")
    return actor_user_id, is_admin


def _persisted_session_source_runs(conn: Any, session_id: str) -> set[str]:
    if not session_id:
        return set()
    row = fetch_one(
        conn,
        "SELECT document_context_json FROM chat_sessions WHERE session_id=%s",
        (session_id,),
    )
    payload = _json_dict((row or {}).get("document_context_json"))
    runs: list[str] = []
    source_run_id = payload.get("source_run_id")
    if isinstance(source_run_id, str) and source_run_id.strip():
        runs.append(source_run_id.strip())
    # Pre-projection document sessions stored the source workbench identity as
    # ``run_id``.  It is trusted only because this payload was reloaded from the
    # persisted session after actor/session ownership was checked above.
    legacy_run_id = payload.get("run_id")
    if isinstance(legacy_run_id, str) and legacy_run_id.strip():
        runs.append(legacy_run_id.strip())
    documents = payload.get("documents")
    for document in documents if isinstance(documents, list) else []:
        if not isinstance(document, dict):
            continue
        value = document.get("source_run_id")
        if isinstance(value, str) and value.strip():
            runs.append(value.strip())
        legacy_value = document.get("run_id")
        if isinstance(legacy_value, str) and legacy_value.strip():
            runs.append(legacy_value.strip())
    return set(runs)


def _document_source_associated_doc_ids(
    conn: Any,
    requested_run_ids: set[str],
) -> dict[str, set[str]]:
    """Resolve durable KB owners for legacy source runs.

    A persisted chat-session membership is sufficient only for temporary
    source runs which have no KB owner.  Once a run is associated with a
    library document, current library ACL must also authorize that document;
    otherwise an old session could repair/read an index after access was
    revoked.
    """
    if not requested_run_ids:
        return {}
    associated: dict[str, set[str]] = {
        run_id: set() for run_id in requested_run_ids
    }
    parse_rows = fetch_all(
        conn,
        """SELECT distillation_run_id,source_document_id
             FROM document_parse_runs
            WHERE distillation_run_id=ANY(%s)
              AND NULLIF(BTRIM(source_document_id),'') IS NOT NULL""",
        (sorted(requested_run_ids),),
    )
    for row in parse_rows:
        run_id = str(row.get("distillation_run_id") or "").strip()
        doc_id = str(row.get("source_document_id") or "").strip()
        if run_id in associated and doc_id:
            associated[run_id].add(doc_id)

    # Distilled source runs may be authorized through their projected,
    # currently readable KB document.  Keep this mapping independent from the
    # mutable lifecycle status; unreadable/superseded projections are removed
    # by the current readable-doc intersection below.
    from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

    version_rows = fetch_all(
        conn,
        """SELECT version_id,run_id
             FROM distilled_document_versions
            WHERE run_id=ANY(%s)""",
        (sorted(requested_run_ids),),
    )
    for row in version_rows:
        run_id = str(row.get("run_id") or "").strip()
        version_id = str(row.get("version_id") or "").strip()
        if run_id in associated and version_id:
            associated[run_id].add(projected_kb_doc_id(version_id))
    return associated


def _resolve_document_source_scopes(
    conn: Any,
    context: AuthorizationContext,
    *,
    requested_run_ids: set[str],
    readable_doc_ids: set[str],
    effective_doc_ids: set[str],
    is_admin: bool,
) -> tuple[tuple[DocumentSourceRunScope, ...], tuple[str, ...]]:
    if not requested_run_ids:
        return (), ()
    allowed: set[str] = set()
    associated_doc_ids = _document_source_associated_doc_ids(
        conn, requested_run_ids
    )
    if context.kind == "user_chat" and context.session_id:
        persisted_members = (
            requested_run_ids
            & _persisted_session_source_runs(conn, str(context.session_id))
        )
        for run_id in persisted_members:
            owners = associated_doc_ids.get(run_id) or set()
            # A run with a durable library owner inherits current library ACL.
            # Only a truly temporary/unmapped source may rely on frozen-session
            # membership alone.
            if not owners or owners & readable_doc_ids:
                allowed.add(run_id)

    # Default-agent source runs are owned by the current approved-derived
    # version. The projected KB document must already be inside the frozen,
    # readable run scope before its source run can be consumed.
    if effective_doc_ids and not (
        context.kind == "user_chat" and context.session_id
    ):
        allowed.update(
            run_id
            for run_id, owners in associated_doc_ids.items()
            if owners & effective_doc_ids
        )

    # The targeted-scope preview is admin-only at its API boundary. The
    # gateway re-resolves that role from PostgreSQL and accepts only successful
    # persisted parse runs; a caller-provided admin boolean is never trusted.
    if is_admin and (
        context.kind == "admin_diagnostic"
        or (context.kind == "user_chat" and not context.session_id)
    ):
        rows = fetch_all(
            conn,
            """SELECT DISTINCT distillation_run_id
                 FROM document_parse_runs
                WHERE distillation_run_id=ANY(%s)
                  AND parse_status='success'
                  AND NULLIF(BTRIM(document_ir_hash),'') IS NOT NULL""",
            (sorted(requested_run_ids),),
        )
        allowed.update(
            str(row.get("distillation_run_id") or "").strip()
            for row in rows
        )
    exact = tuple(
        DocumentSourceRunScope(run_id)
        for run_id in sorted(requested_run_ids & allowed)
    )
    denied = tuple(sorted(requested_run_ids - allowed))
    return exact, denied


def _folder_doc_ids(conn: Any, folder_ids: tuple[str, ...]) -> list[str]:
    clean = _clean_ids(folder_ids)
    if not clean:
        return []
    rows = fetch_all(
        conn,
        """SELECT DISTINCT d.doc_id
             FROM kb_documents d
             JOIN files f ON f.file_id=d.source_file_id
            WHERE f.folder_id=ANY(%s)""",
        (clean,),
    )
    return _clean_ids(row.get("doc_id") for row in rows)


def _nested_kb_scope(payload: dict[str, Any]) -> dict[str, Any]:
    direct = payload.get("kb_scope")
    if isinstance(direct, dict):
        return direct
    run_context = payload.get("skill_run_context")
    if isinstance(run_context, dict) and isinstance(run_context.get("kb_scope"), dict):
        return run_context["kb_scope"]
    return {}


def _strict_persisted_doc_ids(value: Any, *, error: str) -> set[str]:
    if not isinstance(value, list):
        raise DocumentRetrievalGatewayError(error)
    output: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise DocumentRetrievalGatewayError(error)
        doc_id = item.strip()
        if not doc_id or len(doc_id) > 256 or any(ord(char) < 32 for char in doc_id):
            raise DocumentRetrievalGatewayError(error)
        output.append(doc_id)
    if len(output) != len(set(output)):
        raise DocumentRetrievalGatewayError(error)
    return set(output)


def _resolve_run_constraints(
    conn: Any,
    context: AuthorizationContext,
    *,
    actor_user_id: str,
    is_admin: bool,
) -> tuple[set[str] | None, str | None]:
    """Return (pinned doc ids, DB-authoritative skill version id)."""
    run_id = str(context.persisted_run_id or "").strip()
    if context.kind not in {"skill_run", "review_run", "agent_run"}:
        if run_id:
            raise DocumentRetrievalGatewayError("unexpected_persisted_run")
        return None, None
    if not run_id:
        raise DocumentRetrievalGatewayError("persisted_run_required")

    if context.kind == "agent_run":
        attempt_id = str(context.attempt_id or "").strip()
        session_id = str(context.session_id or "").strip()
        invocation_id = str(context.invocation_id or "").strip()
        if not attempt_id or not session_id or not invocation_id:
            raise DocumentRetrievalGatewayError("agent_run_identity_incomplete")
        row = fetch_one(
            conn,
            """SELECT run.attempt_id,run.state AS run_state,
                      session.subject_user_id,session.resource_kind,
                      session.resource_id AS chat_session_id,
                      session.state AS session_state,
                      host.attempt_id AS host_attempt_id,host.state AS host_state,
                      host.frozen_target_json,invocation.tool_name
                 FROM agent_run_bindings run
                 JOIN agent_session_bindings session ON session.session_id=run.session_id
                 JOIN agent_host_runs host ON host.runtime_run_id=run.run_id
                 JOIN domain_tool_invocations invocation
                   ON invocation.run_id=run.run_id
                  AND invocation.attempt_id=run.attempt_id
                  AND invocation.invocation_id=%s
                WHERE run.run_id=%s""",
            (invocation_id, run_id),
        )
        if not row:
            raise DocumentRetrievalGatewayError("agent_run_not_found")
        if (
            str(row.get("attempt_id") or "") != attempt_id
            or str(row.get("host_attempt_id") or "") != attempt_id
            or str(row.get("subject_user_id") or "") != actor_user_id
            or row.get("resource_kind") != "chat_session"
            or str(row.get("chat_session_id") or "") != session_id
            or row.get("run_state") != "active"
            or row.get("session_state") != "active"
            or row.get("host_state") != "active"
            or row.get("tool_name") != "document_source_quote"
        ):
            raise DocumentRetrievalGatewayError("agent_run_identity_mismatch")
        frozen = row.get("frozen_target_json")
        contract = None
        contract_hash = ""
        if isinstance(frozen, dict):
            dedicated = frozen.get("controlled_publication_contract")
            composable = frozen.get("composable_qfo_contract")
            if isinstance(dedicated, dict):
                contract = dedicated
                contract_hash = str(
                    frozen.get("controlled_publication_contract_hash") or ""
                )
            elif (
                frozen.get("composable_qfo_enabled") is True
                and isinstance(composable, dict)
            ):
                contract = composable
                contract_hash = str(
                    frozen.get("composable_qfo_contract_hash") or ""
                )
        if (
            not isinstance(contract, dict)
            or canonical_sha256(contract) != contract_hash
            or str(contract.get("actor_user_id") or "") != actor_user_id
            or str(contract.get("chat_session_id") or "") != session_id
        ):
            raise DocumentRetrievalGatewayError("agent_run_contract_invalid")
        document_context = contract.get("document_context")
        if not isinstance(document_context, dict):
            raise DocumentRetrievalGatewayError("agent_run_scope_unavailable")
        try:
            # Import locally because the publication service also consumes the
            # retrieval gateway.  The frozen publication contract is the
            # authority for both single-document and bounded multi-document
            # agent runs; request arguments must not widen it.
            from app.services.document_source_quote_publication_service import (
                controlled_scope_documents,
            )

            documents = controlled_scope_documents(document_context)
        except (TypeError, ValueError):
            raise DocumentRetrievalGatewayError(
                "agent_run_scope_unavailable"
            ) from None
        doc_ids = {
            str(item.get("source_document_id") or "").strip()
            for item in documents
        }
        if not doc_ids or "" in doc_ids:
            raise DocumentRetrievalGatewayError("agent_run_scope_unavailable")
        return doc_ids, None

    if context.kind == "skill_run":
        raw = fetch_one(
            conn,
            "SELECT to_jsonb(gr) AS run_state FROM general_runs gr WHERE gr.run_id=%s",
            (run_id,),
        )
        run = (raw or {}).get("run_state") if isinstance((raw or {}).get("run_state"), dict) else (raw or {})
        if not run:
            raise DocumentRetrievalGatewayError("persisted_run_not_found")
        if str(run.get("user_id") or "").strip() != actor_user_id and not is_admin:
            raise DocumentRetrievalGatewayError("persisted_run_actor_mismatch")
        db_skill_version_id = str(run.get("skill_version_id") or "").strip() or None
        skill_id = str(run.get("skill_id") or "").strip()
        if not db_skill_version_id or not skill_id:
            raise DocumentRetrievalGatewayError("skill_version_identity_unavailable")
        if context.skill_version_id and str(context.skill_version_id) != str(db_skill_version_id or ""):
            raise DocumentRetrievalGatewayError("skill_version_identity_mismatch")
        version = fetch_one(
            conn,
            """SELECT skill_version_id,skill_id,is_published
                 FROM skill_versions WHERE skill_version_id=%s""",
            (db_skill_version_id,),
        )
        # A Studio trial run exercises one exact draft version before it may be
        # published (the encounter publish gate requires such a run), so it reads
        # the same frozen, actor-ACL-checked scope below. Every other skill run
        # still requires a published version.
        trial_run = str(run.get("run_purpose") or "").strip() == "studio_eval"
        if (
            not version
            or str(version.get("skill_id") or "").strip() != skill_id
            or (int(version.get("is_published") or 0) != 1 and not trial_run)
        ):
            raise DocumentRetrievalGatewayError("published_skill_version_required")
        payload = {
            **_json_dict(run.get("inputs_json")),
            **_json_dict(run.get("options_json")),
        }
        # Private host purpose, not an AuthorizationContext/tool argument.
        # Ordinary search still uses the frozen binding intersection below.
        from app.services.material_blocks.label_catalog import purpose_pins
        label_pins = purpose_pins(conn, run_id, actor_user_id)
        if label_pins is not None:
            return label_pins, db_skill_version_id
        frozen_scope = _nested_kb_scope(payload)
        if not frozen_scope or "doc_ids" not in frozen_scope:
            raise DocumentRetrievalGatewayError("run_scope_unavailable")
        pinned = _strict_persisted_doc_ids(
            frozen_scope.get("doc_ids"),
            error="run_scope_malformed",
        )
        from app.services.skill_reference_scope_service import trial_doc_ids
        try:
            trial_docs = trial_doc_ids(conn, run_id=run_id, user_id=actor_user_id,
                skill_id=skill_id, version_id=db_skill_version_id) if '_reference_trial' in payload else None
        except ValueError as exc:
            raise DocumentRetrievalGatewayError(str(exc)) from exc
        if trial_docs is not None:
            return pinned & set(trial_docs), db_skill_version_id
        readable_bound = set(
            resolve_readable_doc_ids_for_skill(
                conn,
                user_id=actor_user_id,
                is_admin=is_admin,
                skill_id=skill_id,
            )
        ) if skill_id else set()
        return pinned & readable_bound, db_skill_version_id

    raw = fetch_one(
        conn,
        "SELECT to_jsonb(rr) AS run_state FROM review_runs rr WHERE rr.run_id=%s",
        (run_id,),
    )
    run = (raw or {}).get("run_state") if isinstance((raw or {}).get("run_state"), dict) else (raw or {})
    if not run:
        raise DocumentRetrievalGatewayError("persisted_run_not_found")
    owner = str(run.get("owner_user_id") or "").strip()
    if not owner:
        raise DocumentRetrievalGatewayError("persisted_run_actor_unavailable")
    if owner != actor_user_id and not is_admin:
        raise DocumentRetrievalGatewayError("persisted_run_actor_mismatch")
    payload = _json_dict(run.get("runtime_options_json"))
    frozen_scope = _nested_kb_scope(payload)
    current_ids: set[str] | None = None
    if frozen_scope:
        if "doc_ids" not in frozen_scope:
            raise DocumentRetrievalGatewayError("run_scope_malformed")
        current_ids = _strict_persisted_doc_ids(
            frozen_scope.get("doc_ids"),
            error="run_scope_malformed",
        )
    legacy_ids: set[str] | None = None
    if "_accessible_kb_doc_ids" in payload:
        legacy_ids = _strict_persisted_doc_ids(
            payload.get("_accessible_kb_doc_ids"),
            error="legacy_run_scope_malformed",
        )
    if current_ids is not None and legacy_ids is not None and current_ids != legacy_ids:
        raise DocumentRetrievalGatewayError("persisted_run_scope_conflict")
    if current_ids is None and legacy_ids is None:
        raise DocumentRetrievalGatewayError("run_scope_unavailable")
    pinned = current_ids if current_ids is not None else legacy_ids
    assert pinned is not None
    # Review runs may use multiple frozen skill snapshots. Their already-frozen
    # KB scope is authoritative; do not re-expand it from today's bindings or
    # trust an unverified caller field as a version identity.
    return pinned, None


def resolve_retrieval_scope(
    conn: Any,
    authorization_context: AuthorizationContext,
    requested_scope: RequestedScope,
) -> ResolvedRetrievalScope:
    """Resolve ACL and exact evidence identities exactly once for one request."""
    actor_user_id, is_admin = _authenticated_actor(conn, authorization_context)
    readable = set(
        _clean_ids(
            resolve_readable_doc_ids(
                conn,
                user_id=actor_user_id,
                is_admin=is_admin,
            )
        )
    )
    explicit_requested = set(_clean_ids(requested_scope.requested_doc_ids))
    strict_requested = set(explicit_requested)
    strict_requested.update(_folder_doc_ids(conn, requested_scope.folder_ids))
    requested_ids = set(strict_requested)
    if requested_scope.all_readable:
        requested_ids.update(readable)
    run_pins, db_skill_version_id = _resolve_run_constraints(
        conn,
        authorization_context,
        actor_user_id=actor_user_id,
        is_admin=is_admin,
    )
    historical_ids = persisted_history_doc_ids(conn, authorization_context, actor_user_id)
    source_readable, source_excluded = filter_default_doc_ids(conn, sorted(readable), historical_doc_ids=historical_ids)
    if historical_ids:
        # An explicitly bound historical question cannot expand to the rest of KB.
        source_readable = [d for d in source_readable if d in historical_ids]
    readable &= set(source_readable)
    effective = requested_ids & readable
    if run_pins is not None:
        effective &= run_pins
    strict_requested &= effective
    # Folder expansion may discover unreadable documents. Never echo those
    # identities; only report denied IDs the caller explicitly supplied.
    denied = tuple(sorted(explicit_requested - effective))
    requested_source_run_ids = _strict_persisted_doc_ids(
        list(requested_scope.document_source_run_ids),
        error="document_source_scope_malformed",
    )
    document_source_scopes, denied_source_run_ids = _resolve_document_source_scopes(
        conn,
        authorization_context,
        requested_run_ids=requested_source_run_ids,
        readable_doc_ids=readable,
        effective_doc_ids=effective,
        is_admin=is_admin,
    )

    try:
        if requested_scope.all_readable:
            # Explicit document/folder selections retain the strict v3
            # contract. The implicit all-readable remainder is best-effort:
            # historical/unclassified rows are not frozen into the request,
            # while every retained row still carries one complete typed v3
            # identity. Run pins have already constrained both sets above.
            candidate_scope = resolve_document_version_scope(
                conn,
                sorted(effective),
                require_projection=False,
                **({"historical_doc_ids": historical_ids} if historical_ids else {}),
            )
            _assert_explicit_v3_complete(candidate_scope, strict_requested)
            version_scope = _v3_only_version_scope(candidate_scope)
        else:
            version_scope = resolve_document_version_scope(
                conn,
                sorted(effective),
                require_projection=True,
                **({"historical_doc_ids": historical_ids} if historical_ids else {}),
            )
    except DocumentScopeError as exc:
        raise DocumentRetrievalGatewayError(str(exc)) from exc
    display_metadata = _resolve_authoritative_display_metadata(conn, version_scope)
    scope_payload = {
        "contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_kind": authorization_context.kind,
        "actor_user_id": actor_user_id,
        "persisted_run_id": authorization_context.persisted_run_id,
        "skill_version_id": db_skill_version_id,
        "deployment_id": authorization_context.deployment_id,
        "generation": authorization_context.generation,
        "owner_token_hash": (
            _stable_hash(str(authorization_context.owner_token))
            if authorization_context.owner_token
            else None
        ),
        "session_id": str(authorization_context.session_id or "") or None,
        "attempt_id": str(authorization_context.attempt_id or "") or None,
        "invocation_id": str(authorization_context.invocation_id or "") or None,
        "canonical": [asdict(item) for item in version_scope.canonical_scopes],
        "approved_derived": [asdict(item) for item in version_scope.approved_derived_scopes],
        "seed": [asdict(item) for item in version_scope.seed_scopes],
        "document_source": [asdict(item) for item in document_source_scopes],
        "denied_requested_ids": denied,
        "denied_source_run_ids": denied_source_run_ids,
    }
    return ResolvedRetrievalScope(
        authorization_scope_hash=_stable_hash(scope_payload),
        authorization_kind=str(authorization_context.kind),
        actor_user_id=actor_user_id,
        canonical_scopes=version_scope.canonical_scopes,
        approved_derived_scopes=version_scope.approved_derived_scopes,
        seed_scopes=version_scope.seed_scopes,
        document_source_scopes=document_source_scopes,
        denied_requested_ids=denied,
        denied_source_run_ids=denied_source_run_ids,
        persisted_run_id=str(authorization_context.persisted_run_id or "") or None,
        skill_version_id=db_skill_version_id,
        deployment_id=str(authorization_context.deployment_id or "") or None,
        generation=(
            int(authorization_context.generation)
            if authorization_context.generation is not None
            else None
        ),
        _historical_doc_ids=historical_ids,
        _source_excluded_reason_counts=source_excluded,
        _version_scope=version_scope,
        _display_metadata=display_metadata,
        _seal=_RESOLVED_SCOPE_SEAL,
    )


def _literal_relevance_rank(query: str) -> tuple[str, list[Any]]:
    """Find's existing generic term-overlap ranking within a selected document."""
    if not query:
        return "0", []
    from app.services.document_ingest_contract import analyze_search_text

    terms = list(dict.fromkeys(
        term for term in analyze_search_text(query).split() if len(term) > 1
    ))[:64]
    return (
        "(SELECT COUNT(*) FROM unnest(%s::text[]) term "
        "WHERE POSITION(term IN LOWER(COALESCE(c.search_text,c.evidence_text,c.chunk_text))) > 0)",
        [terms],
    )


def discover_canonical_documents_literal(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    exact_scopes: tuple[CanonicalDocumentScope, ...],
    literal_keyword: str,
    limit: int,
    exclude_chunk_ids: list[str] | None = None,
    preferred_doc_ids: list[str] | None = None,
    scanned_doc_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Find document identities in an authorized frozen scope; return no evidence."""

    if resolved_scope._seal is not _RESOLVED_SCOPE_SEAL or any(
        item not in resolved_scope.canonical_scopes for item in exact_scopes
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    keyword = str(literal_keyword or "")
    key = layout_find_key(keyword)
    if not key or "\x00" in keyword or len(keyword.encode("utf-8")) > 256:
        raise DocumentRetrievalGatewayError("literal_keyword_invalid")
    if not exact_scopes:
        return []
    # Keep the whole authorized frozen scope in the same bounded SQL pass.
    # Least-visited documents advance continuation before Query preference: a large
    # early document cannot monopolize every batch, and its remaining units
    # stay reachable after the other documents have had a turn.
    return fetch_all(
        conn,
        f"""SELECT c.doc_id,
                  BOOL_OR(POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0) AS exact_match,
                  COUNT(*) OVER() AS total_document_matches
             FROM kb_chunks c
            WHERE (c.doc_id,c.parse_run_id,c.projection_id) IN
                  (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
              AND (POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0
                   OR POSITION(%s IN TRANSLATE(COALESCE(c.evidence_text,c.chunk_text),%s,'')) > 0)
              AND NOT (c.kb_chunk_id = ANY(%s::text[]))
            GROUP BY c.doc_id
            ORDER BY (SELECT COUNT(*) FROM unnest(%s::text[]) visited(doc_id)
                       WHERE visited.doc_id=c.doc_id),
                     (c.doc_id=ANY(%s::text[])) DESC,exact_match DESC,c.doc_id
            LIMIT %s""",
        (
            keyword,
            [item.doc_id for item in exact_scopes],
            [item.active_parse_run_id for item in exact_scopes],
            [item.active_projection_id for item in exact_scopes],
            keyword, key, LAYOUT_WHITESPACE, exclude_chunk_ids or [],
            scanned_doc_ids or [], preferred_doc_ids or [], max(1, min(int(limit), 64)),
        ),
    )


def find_canonical_children_literal(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    exact_scope: CanonicalDocumentScope,
    literal_keyword: str,
    limit: int,
    ranking_query: str = "",
    exclude_chunk_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Locate literal/layout variants; preview hits never prove source support."""

    if (
        resolved_scope._seal is not _RESOLVED_SCOPE_SEAL
        or exact_scope not in resolved_scope.canonical_scopes
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    keyword = str(literal_keyword or "")
    if not keyword or "\x00" in keyword:
        raise DocumentRetrievalGatewayError("literal_keyword_invalid")
    bounded_limit = max(1, min(int(limit), 64))
    return fetch_evidence(
        conn,
        exact_chunk_ids=[],
        exact_evidence_scope=exact_scope,
        historical_doc_ids=resolved_scope._historical_doc_ids,
        literal_keyword=keyword,
        literal_limit=bounded_limit,
        literal_layout_whitespace=True,
        literal_ranking_query=ranking_query,
        literal_exclude_chunk_ids=exclude_chunk_ids,
    )


def open_canonical_children(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    exact_scope: CanonicalDocumentScope,
    chunk_ids: list[str],
) -> list[dict[str, Any]]:
    """Read exact complete children from one already-authorized current scope."""

    if (
        resolved_scope._seal is not _RESOLVED_SCOPE_SEAL
        or exact_scope not in resolved_scope.canonical_scopes
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    ids = _clean_ids(chunk_ids)
    if not ids or len(ids) != len(chunk_ids) or len(ids) > 8:
        raise DocumentRetrievalGatewayError("canonical_child_selection_invalid")
    return fetch_evidence(
        conn,
        exact_chunk_ids=ids,
        exact_evidence_scope=exact_scope,
        historical_doc_ids=resolved_scope._historical_doc_ids,
    )


def open_cited_children(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    cited_scope: CanonicalDocumentScope,
    chunk_ids: list[str],
) -> list[dict[str, Any]]:
    """Read exact children of the version an earlier answer cited, when a rebuild has
    since superseded it. Authorization still comes from the current sealed scope; the
    cited version must have been live for this document (its rows are retained)."""
    from app.services.document_version_scope_service import was_live_projection

    if (
        resolved_scope._seal is not _RESOLVED_SCOPE_SEAL
        or cited_scope.doc_id not in {scope.doc_id for scope in resolved_scope.canonical_scopes}
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    if not was_live_projection(conn, cited_scope.doc_id, cited_scope.active_parse_run_id,
                               cited_scope.active_projection_id):
        raise DocumentRetrievalGatewayError("cited_version_not_live")
    ids = _clean_ids(chunk_ids)
    if not ids or len(ids) != len(chunk_ids) or len(ids) > 8:
        raise DocumentRetrievalGatewayError("canonical_child_selection_invalid")
    return fetch_evidence(
        conn,
        exact_chunk_ids=ids,
        exact_evidence_scope=cited_scope,
        historical_doc_ids=resolved_scope._historical_doc_ids,
    )


def browse_canonical_children(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    exact_scope: CanonicalDocumentScope,
    after_chunk_order: int,
    limit: int,
    before_chunk_order: int | None = None,
) -> list[dict[str, Any]]:
    """Read a bounded projection-order window from one authorized version.

    ``chunk_order`` is assigned by the canonical projection builder from the
    authoritative ordered IR units.  The opaque cursor carries only the last
    accepted order; callers never sort or advance by a hash identifier.
    """

    if (
        resolved_scope._seal is not _RESOLVED_SCOPE_SEAL
        or exact_scope not in resolved_scope.canonical_scopes
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    if (
        not isinstance(after_chunk_order, int)
        or isinstance(after_chunk_order, bool)
        or after_chunk_order < -1
    ):
        raise DocumentRetrievalGatewayError("canonical_browse_cursor_invalid")
    bounded_limit = max(1, min(int(limit), 9))
    if before_chunk_order is not None and (
        not isinstance(before_chunk_order, int) or isinstance(before_chunk_order, bool)
        or before_chunk_order < 0 or after_chunk_order != -1
    ):
        raise DocumentRetrievalGatewayError("canonical_browse_cursor_invalid")
    # Only Host-bound cursors use the reverse branch; SQL direction is never
    # supplied by the model. Return canonical order in both directions.
    reverse = before_chunk_order is not None
    rows = fetch_all(
        conn,
        f"""SELECT kb_chunk_id,chunk_order FROM kb_chunks
            WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
              AND chunk_order{'<' if reverse else '>'}%s
            ORDER BY chunk_order {'DESC' if reverse else 'ASC'}
            LIMIT %s""",
        (
            exact_scope.doc_id,
            exact_scope.active_parse_run_id,
            exact_scope.active_projection_id,
            before_chunk_order if reverse else after_chunk_order,
            bounded_limit,
        ),
    )
    if reverse:
        rows.reverse()
    chunk_ids = [str(row.get("kb_chunk_id") or "") for row in rows]
    opened = fetch_evidence(
        conn,
        exact_chunk_ids=chunk_ids,
        exact_evidence_scope=exact_scope,
        historical_doc_ids=resolved_scope._historical_doc_ids,
        keep_unusable_table_rows=True,
    )
    by_id = {str(row.get("kb_chunk_id") or ""): row for row in opened}
    if any(not chunk_id or chunk_id not in by_id for chunk_id in chunk_ids):
        raise DocumentRetrievalGatewayError("canonical_browse_unit_missing")
    return [
        {**by_id[chunk_id], "chunk_order": int(row["chunk_order"])}
        for row, chunk_id in zip(rows, chunk_ids)
        if chunk_id in by_id
    ]


def authorize_document_source_index_runs(
    conn: Any,
    *,
    authorization_context: AuthorizationContext,
    requested_scope: RequestedScope,
) -> tuple[str, ...]:
    """Authorize every requested legacy index mutation before artifact access.

    This is deliberately an all-or-nothing side-effect gate.  It delegates all
    actor, persisted session/run, current readable/binding, and source-owner
    resolution to the same gateway contract used by retrieval.  Callers may
    invoke legacy ``ensure_*`` only with the returned run IDs.
    """
    requested_run_ids = tuple(_clean_ids(requested_scope.document_source_run_ids))
    _strict_persisted_doc_ids(
        list(requested_run_ids),
        error="document_source_scope_malformed",
    )
    if not requested_run_ids:
        return ()
    resolved = resolve_retrieval_scope(
        conn,
        authorization_context,
        requested_scope,
    )
    authorized = {item.run_id for item in resolved.document_source_scopes}
    if set(requested_run_ids) != authorized:
        raise DocumentRetrievalGatewayError(
            "document_source_index_authorization_required"
        )
    return tuple(run_id for run_id in requested_run_ids if run_id in authorized)


def _scope_for_hit(hit: dict[str, Any], scope: ResolvedRetrievalScope) -> ExactEvidenceScope:
    doc_id = str(hit.get("doc_id") or "").strip()
    parse_run_id = str(hit.get("parse_run_id") or hit.get("run_id") or "").strip()
    projection_id = str(hit.get("projection_id") or "").strip()
    tier = str(hit.get("retrieval_tier") or "").strip().lower().replace("-", "_")
    matches: list[ExactEvidenceScope] = []
    for item in scope.canonical_scopes:
        if (
            doc_id == item.doc_id
            and parse_run_id == item.active_parse_run_id
            and projection_id == item.active_projection_id
            and tier in {"canonical", "canonical_document"}
        ):
            matches.append(item)
    for item in (*scope.approved_derived_scopes, *scope.seed_scopes):
        expected_tier = item.retrieval_tier
        if tier == "approved_knowledge":
            tier = "approved_derived"
        if (
            doc_id == item.doc_id
            and not parse_run_id
            and not projection_id
            and tier == expected_tier
            and str(hit.get("lifecycle_identity") or "") == item.lifecycle_identity
            and str(hit.get("lifecycle_hash") or "") == item.lifecycle_hash
        ):
            matches.append(item)
    if len(matches) != 1:
        if projection_id and tier in {"approved_derived", "approved_knowledge", "seed"}:
            raise DocumentRetrievalGatewayError("unexpected_projection_for_noncanonical")
        if tier in {"approved_derived", "approved_knowledge", "seed"}:
            raise DocumentRetrievalGatewayError("lifecycle_identity_mismatch")
        if not tier and not projection_id:
            raise DocumentRetrievalGatewayError("unclassified_evidence_tier")
        raise DocumentRetrievalGatewayError("tier_scope_mismatch")
    return matches[0]


def _partition_unsupported_search_unit_hits(
    hits: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Remove valid unsupported units before evidence-scope validation.

    A Search Unit is never evidence. Any citation-bearing or malformed object
    using that tier is rejected instead of being silently laundered into the
    canonical candidate path.
    """

    direct_hits: list[dict[str, Any]] = []
    ignored_count = 0
    for hit in hits:
        tier = str(hit.get("retrieval_tier") or "").strip().lower().replace("-", "_")
        if tier != UNSUPPORTED_SEARCH_UNIT_TIER:
            direct_hits.append(hit)
            continue

        source_ref = hit.get("source_ref")
        source_ref_is_empty = (
            source_ref is None
            or (isinstance(source_ref, str) and not source_ref.strip())
            or (isinstance(source_ref, (dict, list, tuple)) and not source_ref)
        )
        evidence_text = hit.get("evidence_text")
        evidence_text_is_empty = evidence_text is None or (
            isinstance(evidence_text, str) and not evidence_text.strip()
        )
        identifiers_are_complete = all(
            isinstance(value, str) and bool(value.strip())
            for value in (
                hit.get("doc_id"),
                hit.get("parse_run_id") or hit.get("run_id"),
                hit.get("projection_id"),
            )
        )
        if (
            hit.get("is_citable") is not False
            or not source_ref_is_empty
            or not evidence_text_is_empty
            or not identifiers_are_complete
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_citation_leak"
            )
        ignored_count += 1
    return direct_hits, ignored_count


def _trusted_structural_ref(hit: dict[str, Any]) -> dict[str, Any]:
    """Bind projection-owned table/graph identity to an immutable child."""

    # ``kb_chunks.source_ref_json`` is intentionally stored as TEXT, while
    # semantic retrieval adapters may already return a decoded object.  Treat
    # both representations identically; a malformed/non-object value remains
    # fail-closed and can never be promoted into structural evidence.
    raw = _json_dict(hit.get("source_ref"))
    if not raw:
        return {}
    unit_kind = str(raw.get("unit_kind") or "").strip()
    paragraph_id = str(hit.get("paragraph_id") or "")
    if "figure_text_policy" in raw and unit_kind != FIGURE_TEXT_KIND:
        return {}
    if raw.get("page_no") != hit.get("page_no"):
        return {}
    paired_kind = str(raw.get("paired_structure_kind") or "").strip()
    paired_hash = str(raw.get("paired_structure_hash") or "").strip()
    if unit_kind == FIGURE_TEXT_KIND:
        if (raw.get("figure_text_policy") != FIGURE_TEXT_POLICY or raw.get("text_only") is not True
                or not raw.get("figure_id") or not raw.get("node_id")
                or not paragraph_id.startswith(f"figure:{raw['figure_id']}:node:{raw['node_id']}:")
                or not isinstance(raw.get("source_boundary_receipt"), dict)):
            return {}
        return {key: raw[key] for key in (
            "unit_kind", "figure_text_policy", "text_only", "figure_id", "node_id", "page_no",
            "projection_id", "source_boundary_receipt", "source_unit_id", "char_start", "char_end",
            "window_index", "window_count", "window_policy") if key in raw}
    if unit_kind == "table_row":
        table_id = str(raw.get("table_id") or "").strip()
        row_id = str(raw.get("row_id") or "").strip()
        cell_ids = [
            str(value).strip()
            for value in raw.get("cell_ids") or []
            if str(value or "").strip()
        ][:128]
        if (
            not table_id
            or not row_id
            or not cell_ids
            or not paragraph_id.startswith(f"table:{table_id}:row:{row_id}:")
            or paired_kind != "html"
            or not _SHA256_URI_RE.fullmatch(paired_hash)
        ):
            return {}
        return {
            "unit_kind": unit_kind,
            "table_id": table_id,
            "row_id": row_id,
            "cell_ids": cell_ids,
            "row_index": raw.get("row_index"),
            "page_no": raw.get("page_no"),
            "paired_structure_kind": paired_kind,
            "paired_structure_hash": paired_hash,
            "linearization_hash": raw.get("linearization_hash"),
            # Only continuation-v2 rows render from the continuation view; older
            # references keep their stored shape so revalidation still matches.
            **({"serialized_evidence_kind": raw["serialized_evidence_kind"]}
               if raw.get("serialized_evidence_kind") == "table_row/continuation-v2" else {}),
        }
    if unit_kind not in {"figure_node", "figure_edge"}:
        return {}
    figure_id = str(raw.get("figure_id") or "").strip()
    member_key = "node_id" if unit_kind == "figure_node" else "edge_id"
    member_id = str(raw.get(member_key) or "").strip()
    expected_prefix = f"figure:{figure_id}:{'node' if unit_kind == 'figure_node' else 'edge'}:{member_id}:"
    graph_hash = str(raw.get("graph_hash") or "").strip()
    if (
        not figure_id
        or not member_id
        or not paragraph_id.startswith(expected_prefix)
        or paired_kind != "mermaid"
        or not _SHA256_URI_RE.fullmatch(paired_hash)
        or not _SHA256_URI_RE.fullmatch(graph_hash)
    ):
        return {}
    trusted = {
        "unit_kind": unit_kind,
        "figure_id": figure_id,
        member_key: member_id,
        "page_no": raw.get("page_no"),
        "graph_hash": graph_hash,
        "asset_hash": raw.get("asset_hash"),
        "paired_structure_kind": paired_kind,
        "paired_structure_hash": paired_hash,
        "linearization_hash": raw.get("linearization_hash"),
    }
    if unit_kind == "figure_edge":
        trusted["from_node_id"] = raw.get("from_node_id")
        trusted["to_node_id"] = raw.get("to_node_id")
    return trusted


def _hydrate_structural_refs(
    conn: Any, candidates: list[dict[str, Any]], *, keep_unusable_table_rows: bool = False
) -> None:
    """Attach exact syntax and drop only structurally unverifiable candidates."""
    from app.services.text_supplement_service import verify_served_body_sources
    from app.services.text_supplement_contract import SupplementError

    body_doc_ids = list({
        c.get("doc_id") for c in candidates
        if "figure_text_policy" not in _json_dict(c.get("source_ref"))
        and (c.get("source_type") in {"paragraph", "heading"}
             or c.get("source_unit_type") in {"paragraph", "heading"}
             or _json_dict(c.get("source_ref")).get("unit_kind") == "block")
    })
    if body_doc_ids:
        touched = fetch_one(conn, """SELECT array_agg(DISTINCT source_document_id) AS body_doc_ids
            FROM document_structure_repairs
            WHERE source_document_id=ANY(%s) AND repair_kind='text_supplement'""", (body_doc_ids,))
        try:
            verify_served_body_sources(conn, candidates,
                touched_doc_ids=set((touched or {}).get("body_doc_ids") or []))
        except SupplementError as exc:
            # The ledger is private proof. All callers see the same existing
            # source-verification failure, independent of how text was formed.
            logging.getLogger(__name__).warning("Body source verification failed: %s", exc)
            from app.services.document_source_reading_service import DocumentSourceReadingError
            raise DocumentSourceReadingError("reading_source_identity_invalid") from exc
    loaded_by_parse: dict[str, dict[str, Any] | None] = {}
    reviews_by_parse: dict[str, dict[str, dict[str, Any]]] = {}
    failed_review_scans: set[str] = set()

    def load_reviews(parse_run_id):
        if parse_run_id not in reviews_by_parse:
            try:
                review_rows = fetch_all(
                    conn,
                    """SELECT review_id,figure_id,graph_hash,decision,reviewer_user_id,reviewed_at
                         FROM document_figure_structure_reviews
                        WHERE parse_run_id=%s
                        ORDER BY reviewed_at DESC,review_id DESC""",
                    (parse_run_id,),
                )
            except Exception:  # noqa: BLE001 - drop graph evidence, keep unrelated prose
                review_rows = []
                failed_review_scans.add(parse_run_id)
            latest: dict[str, dict[str, Any]] = {}
            for review_row in review_rows:
                review_figure_id = str(review_row.get("figure_id") or "")
                if review_figure_id and review_figure_id not in latest:
                    latest[review_figure_id] = dict(review_row)
            reviews_by_parse[parse_run_id] = latest

    verified: list[dict[str, Any]] = []
    for candidate in candidates:
        structural_ref = candidate.get("structural_ref")
        raw_ref = _json_dict(candidate.get("source_ref"))
        is_figure_text = (raw_ref.get("unit_kind") == FIGURE_TEXT_KIND
                          or "figure_text_policy" in raw_ref)
        if is_figure_text and (not isinstance(structural_ref, dict)
                               or structural_ref.get("unit_kind") != FIGURE_TEXT_KIND):
            continue  # Never downgrade malformed figure text into prose.
        if not isinstance(structural_ref, dict) or not structural_ref:
            verified.append(candidate)
            continue
        exact_scope = candidate.get("exact_evidence_scope")
        scope_parse_run_id = ""
        if isinstance(exact_scope, dict):
            scope_parse_run_id = str(
                exact_scope.get("active_parse_run_id")
                or exact_scope.get("parse_run_id")
                or ""
            ).strip()
        parse_run_id = scope_parse_run_id or str(candidate.get("parse_run_id") or "").strip()
        if not parse_run_id:
            continue
        if parse_run_id not in loaded_by_parse:
            try:
                loaded_by_parse[parse_run_id] = load_document_ir_view(conn, parse_run_id, shared=True)
            except DocumentIrRepositoryError:
                loaded_by_parse[parse_run_id] = None
        loaded = loaded_by_parse[parse_run_id]
        if loaded is None:
            continue
        if str(loaded.get("source_document_id") or "") != str(candidate.get("doc_id") or ""):
            continue
        ir = loaded.get("document_ir") or {}
        unit_kind = str(structural_ref.get("unit_kind") or "")
        if unit_kind == FIGURE_TEXT_KIND:
            load_reviews(parse_run_id)
            if parse_run_id in failed_review_scans:
                continue
            latest = reviews_by_parse[parse_run_id].get(structural_ref.get("figure_id"))
            if latest and latest.get("decision") == "rejected":
                continue
            try:
                text = figure_text_from_ref(ir, structural_ref)
                scope = candidate.get("exact_evidence_scope") or {}
                projection_id = scope.get("active_projection_id") or candidate.get("projection_id")
                from app.services.document_retrieval_projection_service import _v3_source_unit_id, _v3_chunk_id, chunk_text_hash
                if (structural_ref.get("projection_id") != projection_id
                        or candidate.get("parse_run_id", parse_run_id) != parse_run_id
                        or structural_ref["source_boundary_receipt"]["parse_run_id"] != parse_run_id
                        or structural_ref["source_boundary_receipt"]["document_id"] != candidate.get("doc_id")
                        or structural_ref["page_no"] != candidate.get("page_no")
                        or text != str(candidate.get("evidence_text") or candidate.get("text") or "")
                        or chunk_text_hash(text) != candidate.get("evidence_text_hash")
                        or (candidate.get("chunk_id") or candidate.get("kb_chunk_id")) != _v3_chunk_id(
                            projection_id, structural_ref.get("source_unit_id"), structural_ref["window_index"])
                        or candidate.get("source_unit_id") != structural_ref.get("source_unit_id")
                        or candidate.get("source_unit_id") != _v3_source_unit_id(
                            FIGURE_TEXT_KIND, structural_ref["figure_id"], structural_ref["node_id"])):
                    continue
            except (ValueError, KeyError, TypeError):
                continue
            structural_ref["structure_hydration_status"] = "exact"
            candidate["source_type"] = candidate["source_unit_type"] = "figure_text"
            from app.services.document_evidence_status_service import figure_text_snapshot
            candidate["evidence_recognition"] = figure_text_snapshot(candidate, structural_ref)
            if isinstance(candidate.get("source_identity"), dict):
                candidate["source_identity"]["structural_ref"] = dict(structural_ref)
            verified.append(candidate)
            continue
        if unit_kind == "table_row":
            unit_id = str(structural_ref.get("table_id") or "")
            # The shared view memoises its continuation view per evidence kind.
            context_views = loaded.setdefault("table_row_context_views", {})
            view_kind = str(structural_ref.get("serialized_evidence_kind") or "")
            if view_kind not in context_views:
                context_views[view_kind] = table_row_context_view(ir, structural_ref)
            row_ir = context_views[view_kind]
            table = next(
                (value for value in row_ir.get("tables") or [] if str(value.get("table_id") or "") == unit_id),
                None,
            )
            row_id = str(structural_ref.get("row_id") or "")
            table_rows = [
                value
                for value in row_ir.get("table_rows") or []
                if str(value.get("table_id") or "") == unit_id
            ]
            row = next(
                (value for value in table_rows if str(value.get("row_id") or "") == row_id),
                None,
            )
            cells_by_id = {
                str(value.get("cell_id") or ""): value
                for value in row_ir.get("table_cells") or []
                if str(value.get("table_id") or "") == unit_id
                and str(value.get("cell_id") or "")
            }
            raw_structure = str((table or {}).get("structure_html") or "")
            actual_hash = str((table or {}).get("structure_html_hash") or "")
        else:
            unit_id = str(structural_ref.get("figure_id") or "")
            figure = next(
                (value for value in ir.get("figures") or [] if str(value.get("figure_id") or "") == unit_id),
                None,
            )
            if not figure or not graph_qa_eligible(figure):
                continue
            load_reviews(parse_run_id)
            if parse_run_id in failed_review_scans:
                continue
            persisted_review = reviews_by_parse[parse_run_id].get(unit_id)
            if persisted_review and (
                str(persisted_review.get("decision") or "") != "accepted"
                or str(persisted_review.get("graph_hash") or "")
                != str(figure.get("graph_hash") or "")
                or not str(persisted_review.get("reviewer_user_id") or "").strip()
            ):
                continue
            if str(figure.get("graph_hash") or "") != str(structural_ref.get("graph_hash") or ""):
                continue
            raw_structure = str(figure.get("structure_mermaid") or "")
            actual_hash = str(figure.get("structure_mermaid_hash") or "")
        expected_hash = str(structural_ref.get("paired_structure_hash") or "")
        if not raw_structure or not actual_hash or actual_hash != expected_hash:
            continue
        if unit_kind == "table_row":
            if table is not None and row is not None and cells_by_id:
                table_context = build_table_row_context(table, row, table_rows, cells_by_id)
                if (
                    str(table_context.get("rendered_text") or "")
                    and _SHA256_URI_RE.fullmatch(
                        str(table_context.get("rendered_text_hash") or "")
                    )
                ):
                    candidate["table_context"] = table_context
                    from app.services.source_qa_table_view import table_view
                    model_view = table_view(table, row, table_rows, cells_by_id, table_context)
                    if model_view is not None:
                        candidate["_table_model_view"] = model_view
                    from app.services.document_evidence_status_service import EvidenceRecognitionScopeError, table_snapshot
                    try:
                        candidate["evidence_recognition"] = table_snapshot(candidate, table, row, cells_by_id)
                    except EvidenceRecognitionScopeError:
                        logging.getLogger(__name__).warning(
                            "Withheld table row with unverifiable recognition scope: doc=%s row=%s",
                            candidate.get("doc_id"), structural_ref.get("row_id"),
                        )
                        if keep_unusable_table_rows:
                            # Find and Browse need the scan position. Omit the
                            # row text and proof so it cannot be used as evidence.
                            withheld = {"kb_chunk_id": candidate["kb_chunk_id"], "_structurally_unusable": True}
                            if "total_unit_matches" in candidate:
                                withheld["total_unit_matches"] = candidate["total_unit_matches"]
                            verified.append(withheld)
                        continue
        structural_ref["structure_raw"] = raw_structure
        structural_ref["structure_hydration_status"] = "exact"
        source_identity = candidate.get("source_identity")
        if isinstance(source_identity, dict):
            source_identity["structural_ref"] = dict(structural_ref)
        verified.append(candidate)
    candidates[:] = verified


def _freeze_public_structural_refs(candidates: list[dict[str, Any]]) -> None:
    """Keep verified identity while excluding the private full structure blob.

    ``structure_raw`` is used only while proving the paired immutable artifact.
    It is not a citable unit and must not make Query differ from an exact Open
    re-read (or inflate the model context with a whole table/graph).
    """
    for candidate in candidates:
        structural = candidate.get("structural_ref")
        if not isinstance(structural, dict):
            continue
        structural.pop("structure_raw", None)
        source_identity = candidate.get("source_identity")
        if isinstance(source_identity, dict):
            source_identity["structural_ref"] = dict(structural)


def _drop_unhydrated_structural_candidates(candidates: list[dict[str, Any]]) -> None:
    """Keep prose and exact structural evidence when a deadline interrupts hydration."""
    candidates[:] = [
        candidate
        for candidate in candidates
        if not isinstance(candidate.get("structural_ref"), dict)
        or not candidate.get("structural_ref")
        or str(candidate["structural_ref"].get("structure_hydration_status") or "")
        == "exact"
    ]
    # Hydration may have stopped before the public freeze; a kept candidate
    # must look exactly like its later Open re-read.
    _freeze_public_structural_refs(candidates)


def _validated_candidates(
    hits: list[dict[str, Any]],
    scope: ResolvedRetrievalScope,
    *,
    limit: int | None = None,
    allow_figure_text: bool = False,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen_child_ids: set[str] = set()
    for hit in hits:
        exact_scope = _scope_for_hit(hit, scope)
        child_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
        evidence_text = str(hit.get("evidence_text") or hit.get("text") or "")
        if not child_id or not evidence_text or child_id in seen_child_ids:
            continue
        seen_child_ids.add(child_id)
        exact_scope_dict = asdict(exact_scope)
        structural_ref = _trusted_structural_ref(hit)
        raw_ref = _json_dict(hit.get("source_ref"))
        # Only Source QA requests frozen with the figure-text policy opt in.
        if not allow_figure_text and raw_ref.get("unit_kind") == FIGURE_TEXT_KIND:
            continue
        if (raw_ref.get("unit_kind") == FIGURE_TEXT_KIND or "figure_text_policy" in raw_ref) and not structural_ref:
            continue  # Also closed if the deadline prevents subsequent hydration.
        candidates.append(
            {
                **hit,
                # Index/projection titles are denormalized retrieval data and
                # may predate a library rename. Presentation always comes from
                # the DB snapshot frozen with this exact evidence scope.
                "doc_title": scope.authoritative_doc_title(exact_scope.doc_id),
                "chunk_id": child_id,
                "child_id": child_id,
                "text": evidence_text,
                "evidence_text": evidence_text,
                "retrieval_score": float(hit.get("retrieval_score") or hit.get("score") or 0.0),
                "retrieval_tier": exact_scope.retrieval_tier,
                "section_path_json": _normalized_section_path(
                    hit.get("section_path_json")
                ),
                **({"structural_ref": structural_ref} if structural_ref else {}),
                "source_type": (
                    structural_ref.get("unit_kind")
                    or hit.get("source_type")
                    or "paragraph"
                ),
                "child_identity": {
                    "child_id": child_id,
                    "semantic_parent_id": str(hit.get("semantic_parent_id") or "") or None,
                    "child_order_in_parent": hit.get("child_order_in_parent"),
                },
                "source_identity": {
                    "doc_id": exact_scope.doc_id,
                    "source_unit_id": str(hit.get("source_unit_id") or "") or None,
                    "page_no": hit.get("page_no"),
                    "paragraph_id": hit.get("paragraph_id"),
                    "evidence_text_hash": hit.get("evidence_text_hash"),
                    "section_path_json": _normalized_section_path(
                        hit.get("section_path_json")
                    ),
                    **({"structural_ref": structural_ref} if structural_ref else {}),
                    "exact_evidence_scope": exact_scope_dict,
                },
                "exact_evidence_scope": exact_scope_dict,
            }
        )
    candidates.sort(
        key=lambda item: (
            0 if item.get("exact_clause_anchor") else 1,
            -float(item.get("retrieval_score") or 0.0),
            str(item.get("child_id") or ""),
        )
    )
    return candidates[: max(0, int(limit))] if limit is not None else candidates


def _validated_document_source_candidates(
    hits: list[dict[str, Any]],
    scope: ResolvedRetrievalScope,
) -> list[dict[str, Any]]:
    allowed_runs = {item.run_id for item in scope.document_source_scopes}
    candidates: list[dict[str, Any]] = []
    seen_child_ids: set[str] = set()
    for hit in hits:
        run_id = str(hit.get("run_id") or "").strip()
        if run_id not in allowed_runs:
            raise DocumentRetrievalGatewayError("document_source_scope_mismatch")
        child_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
        evidence_text = str(hit.get("evidence_text") or hit.get("text") or "")
        if not child_id or not evidence_text or child_id in seen_child_ids:
            continue
        seen_child_ids.add(child_id)
        exact_scope = asdict(DocumentSourceRunScope(run_id))
        candidates.append(
            {
                **hit,
                "chunk_id": child_id,
                "child_id": child_id,
                "text": evidence_text,
                "evidence_text": evidence_text,
                "retrieval_score": float(
                    hit.get("retrieval_score") or hit.get("score") or 0.0
                ),
                "retrieval_tier": "document_source",
                "child_identity": {
                    "child_id": child_id,
                    "semantic_parent_id": None,
                    "child_order_in_parent": None,
                },
                "source_identity": {
                    "run_id": run_id,
                    "file_id": str(hit.get("file_id") or "") or None,
                    "block_id": str(hit.get("block_id") or "") or None,
                    "page_no": hit.get("page_no"),
                    "paragraph_id": hit.get("paragraph_id"),
                    "raw_text_hash": hit.get("raw_text_hash"),
                    "exact_evidence_scope": exact_scope,
                },
                "exact_evidence_scope": exact_scope,
            }
        )
    return candidates


def _token_count(text: Any) -> int:
    return len(unicode_tokenizer_v1(str(text or "")))


def _expand_parent_contexts(
    conn: Any,
    candidates: list[dict[str, Any]],
    scope: ResolvedRetrievalScope,
    *,
    context_token_budget: int,
    deadline_monotonic: float | None = None,
    max_expanded_parents: int = 4,
) -> tuple[list[dict[str, Any]], bool, list[str]]:
    budget = max(0, int(context_token_budget))
    parent_ids = _clean_ids(item.get("semantic_parent_id") for item in candidates)
    if not parent_ids or budget <= 0 or not scope.canonical_scopes:
        omitted = parent_ids if parent_ids and budget <= 0 else []
        return [], bool(omitted), omitted
    parent_limit = max(0, int(max_expanded_parents))
    omitted_parent_ids = parent_ids[parent_limit:]
    parent_ids = parent_ids[:parent_limit]
    triples = [
        (item.doc_id, item.active_parse_run_id, item.active_projection_id)
        for item in scope.canonical_scopes
    ]
    rows = fetch_all(
        conn,
        """SELECT kb_chunk_id,doc_id,parse_run_id,projection_id,semantic_parent_id,
                  child_order_in_parent,COALESCE(evidence_text,chunk_text) AS evidence_text
             FROM kb_chunks
            WHERE semantic_parent_id=ANY(%s)
              AND (doc_id,parse_run_id,projection_id) IN
                  (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
            ORDER BY semantic_parent_id,child_order_in_parent,kb_chunk_id""",
        (
            parent_ids,
            [item[0] for item in triples],
            [item[1] for item in triples],
            [item[2] for item in triples],
        ),
    )
    by_parent: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_parent.setdefault(str(row.get("semantic_parent_id") or ""), []).append(row)
    hit_by_parent: dict[str, list[str]] = {}
    for candidate in candidates:
        parent_id = str(candidate.get("semantic_parent_id") or "")
        if parent_id:
            hit_by_parent.setdefault(parent_id, []).append(str(candidate["chunk_id"]))

    result: list[dict[str, Any]] = []
    truncated_any = False
    consumed = 0
    for parent_index, parent_id in enumerate(parent_ids):
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            omitted_parent_ids.extend(parent_ids[parent_index:])
            truncated_any = True
            break
        siblings = by_parent.get(parent_id) or []
        if not siblings:
            continue
        remaining = max(0, budget - consumed)
        token_costs = [_token_count(item.get("evidence_text")) for item in siblings]
        included_indexes: set[int] = set()
        if sum(token_costs) <= remaining:
            included_indexes.update(range(len(siblings)))
        else:
            # Parent overflow returns a deterministic structural window around
            # the hit child, never an unrelated prefix of the parent.
            hit_ids = set(hit_by_parent.get(parent_id, []))
            hit_indexes = [
                index
                for index, item in enumerate(siblings)
                if str(item.get("kb_chunk_id") or "") in hit_ids
            ]
            center = hit_indexes[0] if hit_indexes else 0
            order = sorted(range(len(siblings)), key=lambda index: (abs(index - center), index))
            for index in order:
                cost = token_costs[index]
                if cost <= remaining:
                    included_indexes.add(index)
                    remaining -= cost
        included = [item for index, item in enumerate(siblings) if index in included_indexes]
        consumed += sum(token_costs[index] for index in included_indexes)
        omitted_ids = [
            str(item.get("kb_chunk_id") or "")
            for index, item in enumerate(siblings)
            if index not in included_indexes
        ]
        context_truncated = bool(omitted_ids)
        truncated_any = truncated_any or context_truncated
        result.append(
            {
                "semantic_parent_id": parent_id,
                "context_text": "\n".join(str(item.get("evidence_text") or "") for item in included),
                "included_child_ids": [str(item.get("kb_chunk_id") or "") for item in included],
                "omitted_child_ids": omitted_ids,
                "hit_child_ids": hit_by_parent.get(parent_id, []),
                "context_truncated": context_truncated,
                "context_is_evidence": False,
            }
        )
        if consumed >= budget:
            # Parent contexts not yet visited are omitted by the same global
            # budget and must be reflected in the receipt limitation.
            truncated_any = truncated_any or parent_index < len(parent_ids) - 1
            omitted_parent_ids.extend(parent_ids[parent_index + 1 :])
            break
    omitted_parent_ids = list(dict.fromkeys(omitted_parent_ids))
    return result, truncated_any or bool(omitted_parent_ids), omitted_parent_ids


def _empty_bundle(
    *,
    scope: ResolvedRetrievalScope | None,
    limitation: str,
    started: float,
) -> RetrievedContextBundle:
    trace = {
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash if scope else None,
        "candidate_count": 0,
        "ignored_unsupported_search_unit_count": 0,
        "retrieval_status": "failed",
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": trace["authorization_scope_hash"],
        "candidate_ids": [],
        "candidate_scope_hashes": [],
        "complete": False,
        "retrieval_status": "failed",
        "limitation": limitation,
        "limitations": [limitation],
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle((), (), scope, trace, receipt, (limitation,))


def _deadline_limitations(stage: str, metrics: dict[str, Any]) -> list[str]:
    result = ["retrieval_deadline_exceeded"]
    if metrics.get("qdrant_timed_out"):
        result.append("qdrant_timeout_degraded")
    elif metrics.get("semantic_attempted") is False and stage in {"lexical_sql", "provider_retrieval"}:
        result.append("semantic_not_attempted_deadline")
    return result


@contextmanager
def _measure_retrieval_stage(metrics: dict[str, Any], name: str) -> Iterator[None]:
    started = time.monotonic()
    try:
        yield
    finally:
        metrics[name] = round((time.monotonic() - started) * 1000, 1)


def _deadline_bundle(
    *,
    scope: ResolvedRetrievalScope | None,
    started: float,
    effective_deadline: float,
    stage: str,
    ignored_unsupported_search_unit_count: int = 0,
    retrieval_trace: dict[str, Any] | None = None,
) -> RetrievedContextBundle:
    limitations = _deadline_limitations(stage, retrieval_trace or {})
    if ignored_unsupported_search_unit_count:
        limitations.append(UNSUPPORTED_SEARCH_UNIT_LIMITATION)
    trace = {
        **(retrieval_trace or {}),
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash if scope else None,
        "candidate_count": 0,
        "ignored_unsupported_search_unit_count": ignored_unsupported_search_unit_count,
        "parent_context_count": 0,
        "deadline_ms": max(0, int((effective_deadline - started) * 1000)),
        "deadline_exceeded": True,
        "deadline_stage": str(stage or "unknown"),
        "retrieval_status": "failed",
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": trace["authorization_scope_hash"],
        "candidate_ids": [],
        "complete": False,
        "deadline_exceeded": True,
        "deadline_stage": trace["deadline_stage"],
        "retrieval_status": "failed",
        "limitations": limitations,
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle((), (), scope, trace, receipt, tuple(limitations))


def _degraded_deadline_bundle(
    *,
    query: str,
    scope: ResolvedRetrievalScope,
    candidates: list[dict[str, Any]],
    started: float,
    effective_deadline: float,
    stage: str,
    provider_meta: dict[str, Any],
    provider_recall_budget: int,
    provider_candidate_count: int,
    candidate_budget: int,
    context_token_budget: int,
    explicit_clause_references: tuple[str, ...],
    explicit_clause_anchor_count: int,
    ignored_unsupported_search_unit_count: int = 0,
    retrieval_trace: dict[str, Any] | None = None,
) -> RetrievedContextBundle:
    limitations = _deadline_limitations(stage, retrieval_trace or {})
    if ignored_unsupported_search_unit_count:
        limitations.append(UNSUPPORTED_SEARCH_UNIT_LIMITATION)
    trace = {
        **(retrieval_trace or {}),
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "provider_recall_budget": provider_recall_budget,
        "provider_candidate_count": provider_candidate_count,
        "candidate_budget": candidate_budget,
        "context_token_budget": context_token_budget,
        "candidate_count": len(candidates),
        "ignored_unsupported_search_unit_count": ignored_unsupported_search_unit_count,
        "parent_context_count": 0,
        "context_truncated": False,
        "omitted_parent_ids": [],
        "deadline_ms": max(0, int((effective_deadline - started) * 1000)),
        "deadline_exceeded": True,
        "deadline_stage": str(stage or "unknown"),
        "retrieval_status": "degraded",
        "provider": dict(provider_meta),
        "explicit_clause_references": list(explicit_clause_references),
        "explicit_clause_anchor_count": explicit_clause_anchor_count,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "query_hash": _stable_hash(str(query or "")),
        "candidate_ids": [str(item["chunk_id"]) for item in candidates],
        "candidate_scope_hashes": [
            _stable_hash(item["exact_evidence_scope"]) for item in candidates
        ],
        "complete": False,
        "context_truncated": False,
        "omitted_parent_ids": [],
        "deadline_exceeded": True,
        "deadline_stage": trace["deadline_stage"],
        "retrieval_status": "degraded",
        "limitations": list(limitations),
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle(
        tuple(candidates), (), scope, trace, receipt, tuple(limitations)
    )


def _candidate_score_order(candidate: dict[str, Any]) -> tuple[int, float, str]:
    reranker_scored = "_rerank_score" in candidate
    raw_score = (
        candidate.get("_rerank_score")
        if reranker_scored
        else candidate.get("retrieval_score")
    )
    return (
        0 if reranker_scored else 1,
        -float(raw_score or 0.0),
        str(candidate.get("child_id") or candidate.get("chunk_id") or ""),
    )


def _normalize_source_title(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    normalized = normalized.strip("《》<>\"'“”‘’")
    while normalized:
        previous = normalized
        normalized = _TITLE_EXTENSION_RE.sub("", normalized).strip()
        normalized = _TITLE_NUMBER_SUFFIX_RE.sub("", normalized).strip()
        normalized = _TITLE_COPY_SUFFIX_RE.sub("", normalized).strip()
        normalized = normalized.rstrip(" _-‐‑‒–—―")
        if normalized == previous:
            break
    return _TITLE_SEPARATOR_RE.sub("", normalized)


def _named_source_doc_ids(
    query: str,
    scope: ResolvedRetrievalScope,
) -> list[str]:
    normalized_query = _normalize_source_title(query)
    return [
        doc_id
        for doc_id in scope.doc_ids
        if (
            len(_normalize_source_title(scope.authoritative_doc_title(doc_id))) >= 4
            and _normalize_source_title(scope.authoritative_doc_title(doc_id))
            in normalized_query
        )
    ]


def _document_title_stem(title: str) -> str:
    title = unicodedata.normalize('NFKC', title).casefold().strip()
    title = re.sub(r'^\d+[ _.-]+', '', title)
    title = re.sub(r'[(（]?\d{4}\s*(?:年)?(?:版|修订版|更新版)?[)）]?', '', title)
    title = _normalize_source_title(title)
    # Document genres and dosage forms identify presentation, not the subject.
    suffixes = r'(?:说明书|专家共识|共识|指南|管理手册|手册|(?:皮下|静脉|肌内)?注射(?:液|剂)?|片及口服溶液|片|胶囊|guide|guideline|manual|handbook)$'
    while True:
        stem = re.sub(suffixes, '', title)
        if stem == title:
            return stem
        title = stem


def _named_document_fragments(query: str, titles: dict[str, str]) -> dict[str, str]:
    """Literal title fragments only; no drug aliases or inferred document IDs.

    Keep the longest checkable title subject, bounded to two matching documents.
    Generic fragments shared by more documents cannot authorize a reserve.
    """
    normalized = _normalize_source_title(query)
    matches = {}
    for doc_id, title in titles.items():
        title = _document_title_stem(title)
        match = SequenceMatcher(None, normalized, title, autojunk=False).find_longest_match()
        fragment = normalized[match.a:match.a + match.size]
        # Four characters alone often name a common phrase. Require at least
        # 80% of the subject: at most one fifth may be omitted, never a minority.
        if len(fragment) < 4 or len(fragment) < 0.8 * len(title):
            continue
        # Keep a more specific literal presentation when the question names
        # it (e.g. injection versus tablets). Qualification still comes only
        # from coverage of the subject, never from a shared genre suffix.
        original_title = _normalize_source_title(titles[doc_id])
        literal = SequenceMatcher(None, normalized, original_title, autojunk=False).find_longest_match()
        full_fragment = normalized[literal.a:literal.a + literal.size]
        if fragment in full_fragment:
            fragment = full_fragment
        if fragment.isascii():
            # Title normalization removes separators. Check identifier bounds
            # on the original question, so "Crestor indications" remains a
            # literal match while "Captopril" cannot name a CAP document.
            literal_pattern = r"[\s_\-‐‑‒–—―]*".join(re.escape(c) for c in fragment)
            literal_query = unicodedata.normalize("NFKC", query).casefold()
            if not re.search(r"(?<![a-z0-9])" + literal_pattern + r"(?![a-z0-9])", literal_query):
                continue
        matches[doc_id] = fragment
    longest = max(map(len, matches.values()), default=0)
    matches = {d: f for d, f in matches.items() if len(f) == longest}
    return matches if len(matches) <= 2 else {}


def _requested_section_label(residual: str, label: str) -> bool:
    label = _normalize_source_title(label).strip('【】')
    if len(label) < 2:
        return False
    residual = re.sub(r'^(?:请)?(?:介绍|列出|查询|查找|说明(?!书))', '', residual)
    residual = re.sub(r'^(?:根据|依据)?(?:说明书|专家共识|共识|指南|管理手册|手册|manual|guideline|guide)*', '', residual)
    return bool(re.search(r'(?:^|的|中|[【，,:：;；和及与、])' + re.escape(label)
        + r'(?:$|】|是什么|有哪些|有什么|分别|的(?:内容|要求|规定|原文)|章节|部分|[和及与、，?？])', residual))


def _named_document_topic_hits(conn: Any, *, query: str, scope: ResolvedRetrievalScope,
                               named_doc_ids: tuple[str, ...] = (), paths_only: bool = False) -> list[dict[str, Any]]:
    """Locate named-document chapters inside exact authorized projection triples.

    ``named_doc_ids`` are documents the caller already resolved from the
    question (a label named by product, whose upload title also carries the
    maker and strength); they need no title-coverage match here.
    """
    named = _named_document_fragments(query, {d: scope.authoritative_doc_title(d) for d in scope.doc_ids})
    normalized = _normalize_source_title(query)
    for doc_id in set(named_doc_ids) & set(scope.doc_ids) - set(named):
        stem = _document_title_stem(scope.authoritative_doc_title(doc_id))
        match = SequenceMatcher(None, normalized, stem, autojunk=False).find_longest_match()
        named[doc_id] = normalized[match.a:match.a + match.size]
    exact = [s for s in scope.canonical_scopes if s.doc_id in named]
    if not exact:
        return []
    triples = ([s.doc_id for s in exact], [s.active_parse_run_id for s in exact], [s.active_projection_id for s in exact])
    paths = fetch_all(conn, """SELECT DISTINCT c.doc_id,c.section_path_json,n.label
        FROM kb_chunks c JOIN document_retrieval_projections p ON p.projection_id=c.projection_id
        JOIN document_structure_annotations a ON a.annotation_id=p.structure_annotation_id AND a.status='verified'
        JOIN document_structure_nodes n ON n.annotation_id=a.annotation_id
          AND n.node_kind='section' AND n.heading_block_id IS NOT NULL
          AND n.path_json::jsonb=c.section_path_json::jsonb
        WHERE (c.doc_id,c.parse_run_id,c.projection_id) IN
              (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))""", triples)
    matched = []
    for row in paths:
        full_title = _normalize_source_title(scope.authoritative_doc_title(row['doc_id']))
        residual = normalized.replace(full_title if full_title in normalized else named[row['doc_id']], '', 1)
        path = _normalized_section_path(row.get('section_path_json'))
        label = str(row.get('label') or '')
        if _requested_section_label(residual, label) or (
                paths_only and len(label) >= 2 and label in residual):
            matched.append((row['doc_id'], json.dumps(path, ensure_ascii=False)))
    if paths_only:
        return [{'doc_id': doc_id, 'section_path_json': json.loads(path)}
                for doc_id, path in dict.fromkeys(matched) if json.loads(path)]
    if not matched:
        return []
    rows = fetch_all(conn, f"""SELECT * FROM (
        SELECT kb_chunk_id AS chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
               semantic_parent_id,child_order_in_parent,source_unit_id,page_no,paragraph_id,
               evidence_text_hash,section_path_json,source_ref_json AS source_ref,chunk_order,
               COALESCE(evidence_text,chunk_text) AS evidence_text,
               ROW_NUMBER() OVER(PARTITION BY doc_id,section_path_json::jsonb ORDER BY chunk_order,kb_chunk_id) AS topic_order
        FROM kb_chunks WHERE (doc_id,parse_run_id,projection_id) IN
               (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
          AND (doc_id,section_path_json::jsonb) IN
               (SELECT doc_id,path::jsonb FROM unnest(%s::text[],%s::text[]) AS wanted(doc_id,path))
          AND {exclude_figure_text_sql('source_ref_json')}
        ) AS located WHERE topic_order <= 2 ORDER BY topic_order,doc_id,section_path_json::text,chunk_order LIMIT 4""",
        (*triples, [m[0] for m in matched], [m[1] for m in matched]))
    return [{**row, 'retrieval_score': 0.0, 'named_document_topic_anchor': True,
             'matched_document_fragment': named[row['doc_id']]} for row in rows]


def named_topic_reserves(candidates: list[dict[str, Any]], limit: int = 2) -> list[dict[str, Any]]:
    """Give each matched document/chapter its first slot before a second unit."""
    anchors = [c for c in candidates if c.get('named_document_topic_anchor')]
    first, rest, seen = [], [], set()
    for c in anchors:
        path = c.get('section_path_json') or c.get('section_path') or (c.get('source_identity') or {}).get('section_path_json')
        key = (c.get('doc_id'), c.get('parse_run_id'), c.get('projection_id'),
               tuple(_normalized_section_path(path)))
        if key in seen:
            rest.append(c)
        else:
            first.append(c)
            seen.add(key)
    return [*first, *rest][:limit]


def _candidate_query_signal(
    query_facets: tuple[str, ...],
    candidate: dict[str, Any],
) -> tuple[int, int, int]:
    raw_text = str(candidate.get("evidence_text") or candidate.get("text") or "")
    core_text = re.split(r"表注\s*[:：]", raw_text, maxsplit=1)[0]
    text = unicodedata.normalize("NFKC", core_text).casefold()

    def normalize_unit(value: str) -> str:
        unit = value.casefold()
        return {
            "公斤": "kg",
            "千克": "kg",
            "毫升": "ml",
            "月龄": "个月",
        }.get(unit, unit)

    def range_contains(value: float, *, required_unit: str | None = None) -> bool:
        for match in _NUMERIC_RANGE_RE.finditer(text):
            if required_unit is not None:
                unit_match = _RANGE_UNIT_RE.match(text[match.end() :])
                if (
                    unit_match is None
                    or normalize_unit(unit_match.group("unit")) != required_unit
                ):
                    continue
            lower = float(match.group("lower"))
            upper = float(match.group("upper"))
            lower_ok = value > lower if match.group("lower_op") == ">" else value >= lower
            upper_ok = value < upper if match.group("upper_op") == "<" else value <= upper
            if lower_ok and upper_ok:
                return True
        return False

    def numeric_unit_occurs(value: str, unit: str) -> bool:
        canonical_unit = normalize_unit(unit)
        aliases = {
            "kg": ("kg", "公斤", "千克"),
            "ml": ("ml", "毫升"),
            "个月": ("月龄", "个月"),
        }.get(canonical_unit, (canonical_unit,))
        unit_pattern = "|".join(re.escape(alias) for alias in aliases)
        return bool(
            re.search(
                rf"(?<![\d.]){re.escape(value)}\s*(?:{unit_pattern})(?![a-z0-9.])",
                text,
                re.IGNORECASE,
            )
        )

    def matches(facet: str) -> bool:
        numeric_unit = _NUMERIC_UNIT_FACET_RE.fullmatch(facet)
        if numeric_unit is not None:
            if numeric_unit_occurs(
                numeric_unit.group("value"),
                numeric_unit.group("unit"),
            ):
                return True
            return range_contains(
                float(numeric_unit.group("value")),
                required_unit=normalize_unit(numeric_unit.group("unit")),
            )
        if not facet.isdigit():
            # Latin identifiers must match a whole identifier, including when
            # surrounded by Chinese prose. CAP is not Captopril or CAPD.
            if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", facet, re.IGNORECASE):
                return bool(re.search(rf"(?<![a-z0-9_]){re.escape(facet)}(?![a-z0-9_])", text))
            return facet in text
        if re.search(rf"(?<![\d.]){re.escape(facet)}(?![\d.])", text):
            return True
        return range_contains(float(facet))

    matched = [
        (index, len(facet))
        for index, facet in enumerate(query_facets, start=1)
        if facet and matches(facet)
    ]
    return (
        sum(length * max(17 - index, 1) for index, length in matched),
        sum(length for _index, length in matched),
        len(matched),
    )


def _structural_group_identity(candidate: dict[str, Any]) -> tuple[str, ...] | None:
    structural_ref = candidate.get("structural_ref")
    if not isinstance(structural_ref, dict) or not structural_ref:
        return None
    unit_kind = str(structural_ref.get("unit_kind") or "").strip()
    structure_id = str(
        structural_ref.get("table_id") or structural_ref.get("figure_id") or ""
    ).strip()
    if not unit_kind or not structure_id:
        return None
    return (str(candidate.get("doc_id") or ""), unit_kind, structure_id)


def _select_validated_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    limit: int,
    *, exact_identity: bool = False, selection_audit: dict | None = None,
    qualified_reserves: bool = False,
) -> list[dict[str, Any]]:
    """Converge only validated direct evidence to the v3 receipt budget."""

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    ordered = sorted(
        candidates,
        key=lambda item: (
            0 if item.get("exact_clause_anchor") else 1,
            *_candidate_score_order(item),
        ),
    )
    anchors = [item for item in ordered if item.get("exact_clause_anchor")]
    regular = [item for item in ordered if not item.get("exact_clause_anchor")]
    query_facets = tuple(select_lexical_query_facets(query))
    dimension_facets = tuple(select_lexical_dimension_facets(query))
    entity_facets = tuple(select_lexical_entity_facets(query))
    def reserve_eligible(candidate: dict[str, Any]) -> bool:
        if not qualified_reserves:
            return True
        # Facets are literal hints, not an entity recognizer. Absence of a
        # checkable object match grants no extra priority; rank_fill still uses
        # every legal candidate. Validated table evidence_text already includes
        # its same-version header/title context; never inherit a sibling row.
        if entity_facets:
            return _candidate_query_signal(entity_facets, candidate)[0] > 0
        # A complete literal query occurrence is checkable without guessing
        # Chinese noun boundaries. This is not numeric-token overlap.
        literal = unicodedata.normalize("NFKC", query).casefold().strip()
        if len(literal) >= 4 and _candidate_query_signal((literal,), candidate)[0] > 0:
            return True
        normalized_title = _normalize_source_title(candidate.get("doc_title"))
        return bool(len(normalized_title) >= 4 and
                    normalized_title in _normalize_source_title(query))

    selected: list[dict[str, Any]] = []
    selected_ids: set = set()
    stage = "exact_clause_anchor"
    if selection_audit is not None:
        selection_audit["reserves"] = []
        selection_audit["final_ids"] = []

    def add(candidate: dict[str, Any]) -> None:
        child_id = str(candidate.get("child_id") or candidate.get("chunk_id") or "")
        scope = candidate.get("exact_evidence_scope") or {}
        identity = (candidate.get("doc_id"), candidate.get("parse_run_id") or scope.get("active_parse_run_id"),
                    candidate.get("projection_id") or scope.get("active_projection_id"), child_id) if exact_identity else child_id
        if not child_id or identity in selected_ids or len(selected) >= maximum:
            return
        selected_ids.add(identity)
        selected.append(candidate)
        if selection_audit is not None:
            selection_audit["final_ids"].append(candidate["candidate_id"])
            if stage != "rank_fill":
                selection_audit["reserves"].append({"candidate_id": candidate["candidate_id"], "reason": stage})

    for candidate in anchors:
        add(candidate)

    stage = "named_source"
    normalized_query = _normalize_source_title(query)
    named_groups: dict[str, list[dict[str, Any]]] = {}
    for candidate in regular:
        if not reserve_eligible(candidate):
            continue
        normalized_title = _normalize_source_title(candidate.get("doc_title"))
        if (
            len(normalized_title) >= 4
            and normalized_title in normalized_query
        ):
            named_groups.setdefault((normalized_title, candidate.get("doc_id")) if exact_identity else normalized_title, []).append(candidate)

    named_reserves: list[dict[str, Any]] = []
    for normalized_title, grouped in named_groups.items():
        best_by_doc: dict[str, dict[str, Any]] = {}
        for candidate in grouped:
            doc_id = str(candidate.get("doc_id") or "")
            current = best_by_doc.get(doc_id)
            if current is None or (
                tuple(-value for value in _candidate_query_signal(entity_facets, candidate)),
                tuple(-value for value in _candidate_query_signal(query_facets, candidate)),
                *_candidate_score_order(candidate),
            ) < (
                tuple(-value for value in _candidate_query_signal(entity_facets, current)),
                tuple(-value for value in _candidate_query_signal(query_facets, current)),
                *_candidate_score_order(current),
            ):
                best_by_doc[doc_id] = candidate
        named_reserves.append(
            min(
                best_by_doc.values(),
                key=lambda item: (
                    *_candidate_score_order(item),
                    str(item.get("doc_id") or ""),
                    str(item.get("child_id") or ""),
                    normalized_title,
                ),
            )
        )
    for candidate in sorted(named_reserves, key=_candidate_score_order):
        add(candidate)

    stage = "query_dimension"
    for dimension in dimension_facets:
        matching = [
            candidate
            for candidate in regular
            if reserve_eligible(candidate) and _candidate_query_signal((dimension,), candidate)[0] > 0
        ]
        if not matching:
            continue
        add(
            min(
                matching,
                key=lambda item: (
                    *(
                        -value
                        for value in _candidate_query_signal(
                            dimension_facets,
                            item,
                        )
                    ),
                    *(-value for value in _candidate_query_signal(query_facets, item)),
                    *_candidate_score_order(item),
                ),
            )
        )

    stage = "structural_query_signal"
    structural_by_group: dict[tuple[str, ...], dict[str, Any]] = {}
    for candidate in regular:
        identity = _structural_group_identity(candidate)
        if identity is not None and exact_identity:
            scope = candidate.get("exact_evidence_scope") or {}
            identity = (*identity, candidate.get("parse_run_id") or scope.get("active_parse_run_id"),
                        candidate.get("projection_id") or scope.get("active_projection_id"))
        signal = _candidate_query_signal(query_facets, candidate)
        if identity is None or signal[0] <= 0 or not reserve_eligible(candidate):
            continue
        current = structural_by_group.get(identity)
        if current is None or (
            tuple(-value for value in signal),
            *_candidate_score_order(candidate),
        ) < (
            tuple(-value for value in _candidate_query_signal(query_facets, current)),
            *_candidate_score_order(current),
        ):
            structural_by_group[identity] = candidate
    structural_reserves = sorted(
        structural_by_group.values(),
        key=lambda item: (
            *(-value for value in _candidate_query_signal(query_facets, item)),
            *_candidate_score_order(item),
        ),
    )
    for candidate in structural_reserves:
        add(candidate)

    stage = "document_query_diversity"
    represented_docs = {
        str(candidate.get("doc_id") or "") for candidate in selected
    }
    diversity_by_doc: dict[str, dict[str, Any]] = {}
    for candidate in regular:
        doc_id = str(candidate.get("doc_id") or "")
        signal = _candidate_query_signal(query_facets, candidate)
        if not doc_id or doc_id in represented_docs or signal[0] <= 0 or not reserve_eligible(candidate):
            continue
        current = diversity_by_doc.get(doc_id)
        if current is None or (
            *(-value for value in signal),
            *_candidate_score_order(candidate),
        ) < (
            *(-value for value in _candidate_query_signal(query_facets, current)),
            *_candidate_score_order(current),
        ):
            diversity_by_doc[doc_id] = candidate
    diversity_reserves = sorted(
        diversity_by_doc.values(),
        key=lambda item: (
            *(-value for value in _candidate_query_signal(query_facets, item)),
            *_candidate_score_order(item),
            str(item.get("doc_id") or ""),
        ),
    )
    for candidate in diversity_reserves:
        add(candidate)

    stage = "rank_fill"
    for candidate in regular:
        add(candidate)
    return selected


def rank_validated_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    limit: int,
    *, exact_identity: bool = False, selection_audit: dict | None = None,
    qualified_reserves: bool = False,
) -> list[dict[str, Any]]:
    return _select_validated_candidates(query, candidates, limit, exact_identity=exact_identity, selection_audit=selection_audit, qualified_reserves=qualified_reserves)


# Backward-compatible private alias for the existing Gateway call sites and
# focused unit tests.  The public name is also reused after cross-encoder
# scoring, where every input has already passed this Gateway's exact-scope
# validation.
_rank_validated_candidates = rank_validated_candidates


def _baseline_rank_validated_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """Preserve the v3 Gateway membership/order contract for ordinary callers."""

    ordered = sorted(
        candidates,
        key=lambda item: (
            0 if item.get("exact_clause_anchor") else 1,
            -float(item.get("retrieval_score") or 0.0),
            str(item.get("child_id") or ""),
        ),
    )
    anchors = [item for item in ordered if item.get("exact_clause_anchor")]
    regular = [item for item in ordered if not item.get("exact_clause_anchor")]
    remaining = max(0, int(limit) - len(anchors))
    return [
        *anchors[: int(limit)],
        *prioritize_candidates(
            query,
            regular,
            remaining,
            score_keys=("retrieval_score", "_semantic_score", "_lexical_score"),
        ),
    ][: int(limit)]


def _rank_gateway_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    limit: int,
    *,
    expanded_recall: bool,
) -> list[dict[str, Any]]:
    anchors = named_topic_reserves(candidates)
    regular = [c for c in candidates if c not in anchors]
    rank = rank_validated_candidates if expanded_recall else _baseline_rank_validated_candidates
    return [*anchors, *rank(query, regular, max(0, limit-len(anchors)))]


def _bound_provider_candidates(
    hits: list[dict[str, Any]],
    source_hits: list[dict[str, Any]],
    *,
    provider_limit: int,
    candidate_limit: int,
    expanded_recall: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bound the opt-in combined provider pool without changing legacy calls."""

    if not expanded_recall:
        return hits[:provider_limit], source_hits
    bounded_source = source_hits[: min(candidate_limit, provider_limit)]
    kb_slots = max(0, provider_limit - len(bounded_source))
    return hits[:kb_slots], bounded_source


def search(
    conn: Any,
    *,
    query: str,
    authorization_context: AuthorizationContext,
    requested_scope: RequestedScope,
    intent: str = "semantic",
    provider_recall_budget: int | None = None,
    candidate_budget: int = 36,
    context_token_budget: int = 3200,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    query_embedding_trace: dict[str, Any] | None = None,
    semantic_enabled: bool = True,
    prioritize_query_terms: bool = False,
    query_title_context: bool = False,
    named_doc_ids: tuple[str, ...] = (),
    rank_only_fusion: bool = False,
    allow_figure_text: bool = False,
    allow_linearrag: bool = True,
) -> RetrievedContextBundle:
    """Retrieve evidence children and optional parent context under one scope.

    Callers requiring general hybrid retrieval can disable graph selection
    without changing global flags, embedding ownership, or authorization.
    """
    if authorization_context.kind == "patient_record":
        from app.services.patient_record_sourceqa_index import search as patient_search
        return patient_search(conn, query=query, authorization_context=authorization_context,
            requested_scope=requested_scope, candidate_budget=candidate_budget,
            provider_recall_budget=provider_recall_budget, deadline_monotonic=deadline_monotonic,
            query_vector=query_vector, semantic_enabled=semantic_enabled)
    retrieval_trace: dict[str, Any] = {
        "lexical_ms": 0.0, "semantic_attempted": False,
        "qdrant_ms": 0.0, "hydration_ms": 0.0,
    }
    started = time.monotonic()
    default_deadline = started + DEFAULT_RETRIEVAL_DEADLINE_SECONDS
    maximum_deadline = started + MAX_RETRIEVAL_DEADLINE_SECONDS
    if deadline_monotonic is None:
        effective_deadline = default_deadline
    else:
        try:
            requested_deadline = float(deadline_monotonic)
        except (TypeError, ValueError):
            requested_deadline = started
        if math.isfinite(requested_deadline):
            effective_deadline = min(requested_deadline, maximum_deadline)
        else:
            # Positive infinity means "no caller cap" and is still clamped to
            # 3.5s. NaN / negative infinity are invalid and fail closed now.
            effective_deadline = (
                maximum_deadline if requested_deadline > 0 else started
            )
    deadline_budget = _DeadlineBudget(effective_deadline)
    guarded_conn = _deadline_connection(conn, deadline_budget)
    effective_deadline = deadline_budget.deadline_monotonic
    normalized_intent = str(intent or "unknown").strip().lower()
    if normalized_intent not in _INTENTS:
        normalized_intent = "unknown"
    try:
        with deadline_budget.in_stage("scope_acl_sql"):
            scope = resolve_retrieval_scope(
                guarded_conn, authorization_context, requested_scope
            )
            deadline_budget.resolved_scope = scope
    except _RetrievalDeadlineExceeded as exc:
        return _deadline_bundle(
            scope=deadline_budget.resolved_scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            retrieval_trace=retrieval_trace,
        )
    if scope.is_empty():
        return _empty_bundle(scope=scope, limitation="no_readable_scope", started=started)

    candidate_limit = max(1, min(int(candidate_budget), MAX_CANDIDATE_BUDGET))
    provider_limit = candidate_limit
    if provider_recall_budget is not None:
        provider_limit = max(
            candidate_limit,
            min(int(provider_recall_budget), MAX_PROVIDER_RECALL_BUDGET),
        )
    defer_provider_selection = provider_limit > candidate_limit
    residual_relation_facets = tuple(
        select_lexical_residual_relation_facets(query)
    )
    query_facet_ranking = bool(
        defer_provider_selection
        or (prioritize_query_terms and residual_relation_facets)
    )
    named_source_doc_ids = _named_source_doc_ids(query, scope)
    context_budget = max(
        0,
        min(int(context_token_budget), MAX_CONTEXT_TOKEN_BUDGET),
    )
    canonical_doc_ids = [item.doc_id for item in scope.canonical_scopes]
    lifecycle_doc_ids = [
        item.doc_id for item in (*scope.approved_derived_scopes, *scope.seed_scopes)
    ]
    document_source_run_ids = [item.run_id for item in scope.document_source_scopes]
    limitations: list[str] = []
    hits: list[dict[str, Any]] = []
    source_hits: list[dict[str, Any]] = []
    clause_anchor_hits: list[dict[str, Any]] = []
    clause_references: tuple[str, ...] = ()
    provider_meta: dict[str, Any] = {"provider": "none"}
    provider_candidate_count = 0
    ignored_unsupported_search_unit_count = 0

    try:
        with deadline_budget.in_stage("exact_clause_anchor_sql"):
            clause_anchor_hits, clause_references = _explicit_clause_anchor_hits(
                guarded_conn,
                query=query,
                scope=scope,
                limit=candidate_limit,
            )
            if query_title_context:
                clause_anchor_hits.extend(_named_document_topic_hits(
                    guarded_conn, query=query, scope=scope, named_doc_ids=named_doc_ids))
        provider_start_floor = (
            MIN_LEXICAL_PROVIDER_START_BUDGET_SECONDS
            if not semantic_enabled and query_embedding_status is not None
            else MIN_PROVIDER_START_BUDGET_SECONDS
        )
        if (
            canonical_doc_ids
            or lifecycle_doc_ids
            or document_source_run_ids
        ) and (
            effective_deadline - time.monotonic()
            < provider_start_floor
        ):
            raise _RetrievalDeadlineExceeded("provider_retrieval")
        with deadline_budget.in_stage("provider_retrieval"):
            if canonical_doc_ids or lifecycle_doc_ids or document_source_run_ids:
                from app.core.config import get_settings
                from app.retrieval.pg_qdrant_stack import (
                    search_document_source_hybrid,
                    search_kb_hybrid,
                    search_kb_linearrag_with_meta,
                )

                settings = get_settings()
                authoritative_query_embedding = query_embedding_status is not None
                # LinearRAG activation owns a separate embedding call. Interactive
                # dual-layer retrieval supplies one already-attempted query embedding,
                # so it must stay on the hybrid provider to preserve one-embedding and
                # one-deadline semantics. Lexical-only supplemental passes also never
                # enter semantic graph activation.
                use_linearrag = (
                    allow_linearrag
                    and bool(getattr(settings, "feature_linearrag", False))
                    and not authoritative_query_embedding
                    and bool(semantic_enabled)
                )
                hybrid_embedding_kwargs = {
                    "retrieval_trace": retrieval_trace,
                    "query_vector": query_vector,
                    "query_vector_is_authoritative": authoritative_query_embedding,
                    "query_embedding_status": query_embedding_status,
                    "semantic_enabled": bool(semantic_enabled),
                    **({"rank_only_fusion": True} if rank_only_fusion else {}),
                }
                if authoritative_query_embedding:
                    lexical_deadline = effective_deadline - STRUCTURAL_HYDRATION_RESERVE_SECONDS
                    hybrid_embedding_kwargs.update({
                        "parallel_retrieval": True,
                        "lexical_conn": _deadline_connection(
                            guarded_conn, _DeadlineBudget(lexical_deadline)
                        ),
                        "lexical_deadline_monotonic": lexical_deadline,
                    })
                    retrieval_trace["hydration_reserve_ms"] = int(STRUCTURAL_HYDRATION_RESERVE_SECONDS * 1000)
                if use_linearrag and (canonical_doc_ids or lifecycle_doc_ids):
                    # This provider owns its own semantic stages; absence of
                    # hybrid metrics is unknown, not proof that it was skipped.
                    retrieval_trace["semantic_attempted"] = None
                    linearrag_meta: dict[str, Any] = {}
                    if canonical_doc_ids:
                        hits, linearrag_meta = search_kb_linearrag_with_meta(
                            query=query,
                            doc_ids=canonical_doc_ids,
                            top_k=candidate_limit,
                            domain="medical",
                            mode="live",
                            conn=guarded_conn,
                            **({"historical_doc_ids": scope._historical_doc_ids} if scope._historical_doc_ids else {}),
                            resolved_scope=scope.document_version_scope,
                            deadline_monotonic=effective_deadline,
                            prioritize_query_terms=bool(
                                prioritize_query_terms
                                or defer_provider_selection
                            ),
                            query_facet_ranking=query_facet_ranking,
                            query_facet_doc_ids=named_source_doc_ids,
                        )
                        if bool(linearrag_meta.get("deadline_exceeded")):
                            provider_meta = {"provider": "linearrag", **linearrag_meta}
                            raise _RetrievalDeadlineExceeded("provider_retrieval")
                    if lifecycle_doc_ids and not linearrag_meta.get("fallback_reason"):
                        hits.extend(
                            search_kb_hybrid(
                                query=query,
                                doc_ids=lifecycle_doc_ids,
                                **({"historical_doc_ids": scope._historical_doc_ids} if scope._historical_doc_ids else {}),
                                lifecycle_scopes=list(
                                    scope.document_version_scope.lifecycle_scopes
                                ),
                                top_k=candidate_limit,
                                conn=guarded_conn,
                                deadline_monotonic=effective_deadline,
                                candidate_postprocessor=prioritize_candidates,
                                defer_candidate_selection=defer_provider_selection,
                                deferred_candidate_limit=provider_limit,
                                prioritize_query_terms=bool(
                                    prioritize_query_terms
                                    or defer_provider_selection
                                ),
                                query_facet_ranking=query_facet_ranking,
                                query_facet_doc_ids=named_source_doc_ids,
                                **({"query_title_context": True} if query_title_context else {}),
                                **hybrid_embedding_kwargs,
                            )
                        )
                    provider_meta = {
                        "provider": (
                            "linearrag+hybrid"
                            if canonical_doc_ids and lifecycle_doc_ids
                            else "linearrag"
                            if canonical_doc_ids
                            else "hybrid"
                        ),
                        **linearrag_meta,
                    }
                elif canonical_doc_ids or lifecycle_doc_ids:
                    hits = search_kb_hybrid(
                        query=query,
                        doc_ids=canonical_doc_ids + lifecycle_doc_ids,
                        **({"historical_doc_ids": scope._historical_doc_ids} if scope._historical_doc_ids else {}),
                        doc_projection_triples=list(
                            scope.document_version_scope.canonical_triples
                        ),
                        lifecycle_scopes=list(
                            scope.document_version_scope.lifecycle_scopes
                        ),
                        top_k=candidate_limit,
                        conn=guarded_conn,
                        deadline_monotonic=effective_deadline,
                        candidate_postprocessor=prioritize_candidates,
                        defer_candidate_selection=defer_provider_selection,
                        deferred_candidate_limit=provider_limit,
                        prioritize_query_terms=bool(
                            prioritize_query_terms
                            or defer_provider_selection
                        ),
                        query_facet_ranking=query_facet_ranking,
                        query_facet_doc_ids=named_source_doc_ids,
                        **({"query_title_context": True} if query_title_context else {}),
                        **hybrid_embedding_kwargs,
                    )
                    provider_meta = {"provider": "hybrid"}
                if document_source_run_ids:
                    source_hits, source_meta = search_document_source_hybrid(
                        run_ids=document_source_run_ids,
                        query=query,
                        top_k=candidate_limit,
                        conn=guarded_conn,
                        query_vector=query_vector,
                        query_vector_is_authoritative=authoritative_query_embedding,
                        query_embedding_status=query_embedding_status,
                        deadline_monotonic=effective_deadline,
                        semantic_enabled=bool(semantic_enabled),
                    )
                    provider_meta = {
                        **provider_meta,
                        "provider": (
                            f"{provider_meta.get('provider')}+document_source"
                            if provider_meta.get("provider") not in {None, "none"}
                            else "document_source"
                        ),
                        "document_source": dict(source_meta),
                    }
                if query_embedding_trace:
                    provider_meta["query_embedding"] = dict(query_embedding_trace)
    except _RetrievalDeadlineExceeded as exc:
        if retrieval_trace.get("qdrant_timed_out"):
            exc = _RetrievalDeadlineExceeded("qdrant_query")
        hits, source_hits = _bound_provider_candidates(
            hits,
            source_hits,
            provider_limit=provider_limit,
            candidate_limit=candidate_limit,
            expanded_recall=defer_provider_selection,
        )
        provider_candidate_count = len(hits) + len(source_hits)
        hits, ignored_unsupported_search_unit_count = (
            _partition_unsupported_search_unit_hits(hits)
        )
        if authorization_context.kind in {"user_chat", "admin_diagnostic"}:
            candidates = [
                *_validated_candidates([*clause_anchor_hits, *hits], scope, allow_figure_text=allow_figure_text),
                *_validated_document_source_candidates(source_hits, scope),
            ]
            candidates = _rank_gateway_candidates(
                query,
                candidates,
                candidate_limit,
                expanded_recall=defer_provider_selection,
            )
            _drop_unhydrated_structural_candidates(candidates)
            if candidates:
                return _degraded_deadline_bundle(
                    query=query,
                    scope=scope,
                    candidates=candidates,
                    started=started,
                    effective_deadline=effective_deadline,
                    stage=exc.stage,
                    retrieval_trace=retrieval_trace,
                    provider_meta=provider_meta,
                    provider_recall_budget=provider_limit,
                    provider_candidate_count=provider_candidate_count,
                    candidate_budget=candidate_limit,
                    context_token_budget=context_budget,
                    explicit_clause_references=clause_references,
                    explicit_clause_anchor_count=sum(bool(h.get("exact_clause_anchor")) for h in clause_anchor_hits),
                    ignored_unsupported_search_unit_count=(
                        ignored_unsupported_search_unit_count
                    ),
                )
        return _deadline_bundle(
            scope=scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            retrieval_trace=retrieval_trace,
            ignored_unsupported_search_unit_count=(
                ignored_unsupported_search_unit_count
            ),
        )

    hits, source_hits = _bound_provider_candidates(
        hits,
        source_hits,
        provider_limit=provider_limit,
        candidate_limit=candidate_limit,
        expanded_recall=defer_provider_selection,
    )
    provider_candidate_count = len(hits) + len(source_hits)
    hits, ignored_unsupported_search_unit_count = (
        _partition_unsupported_search_unit_hits(hits)
    )
    if ignored_unsupported_search_unit_count:
        limitations.append(UNSUPPORTED_SEARCH_UNIT_LIMITATION)
    delivery_ids, delivery_excluded = filter_default_doc_ids(guarded_conn, list(scope.doc_ids), historical_doc_ids=scope._historical_doc_ids)
    hits = [h for h in hits if h.get('doc_id') in delivery_ids]
    clause_anchor_hits = [h for h in clause_anchor_hits if h.get('doc_id') in delivery_ids]
    if delivery_excluded:
        limitations.append('original_source_changed')
    candidates = [
        *_validated_candidates([*clause_anchor_hits, *hits], scope, allow_figure_text=allow_figure_text),
        *_validated_document_source_candidates(source_hits, scope),
    ]
    candidates = _rank_gateway_candidates(
        query,
        candidates,
        candidate_limit,
        expanded_recall=defer_provider_selection,
    )
    try:
        with _measure_retrieval_stage(retrieval_trace, "hydration_ms"), deadline_budget.in_stage("structure_hydration"):
            _hydrate_structural_refs(guarded_conn, candidates)
            _freeze_public_structural_refs(candidates)
        with _measure_retrieval_stage(retrieval_trace, "parent_hydration_ms"), deadline_budget.in_stage("parent_hydration_sql"):
            parent_contexts, context_truncated, omitted_parent_ids = _expand_parent_contexts(
                guarded_conn,
                candidates,
                scope,
                context_token_budget=context_budget,
                deadline_monotonic=effective_deadline,
                max_expanded_parents=4,
            )
    except _RetrievalDeadlineExceeded as exc:
        _drop_unhydrated_structural_candidates(candidates)
        if (
            authorization_context.kind in {"user_chat", "admin_diagnostic"}
            and candidates
        ):
            return _degraded_deadline_bundle(
                query=query,
                scope=scope,
                candidates=candidates,
                started=started,
                effective_deadline=effective_deadline,
                stage=exc.stage,
                retrieval_trace=retrieval_trace,
                provider_meta=provider_meta,
                provider_recall_budget=provider_limit,
                provider_candidate_count=provider_candidate_count,
                candidate_budget=candidate_limit,
                context_token_budget=context_budget,
                explicit_clause_references=clause_references,
                explicit_clause_anchor_count=sum(bool(h.get("exact_clause_anchor")) for h in clause_anchor_hits),
                ignored_unsupported_search_unit_count=(
                    ignored_unsupported_search_unit_count
                ),
            )
        return _deadline_bundle(
            scope=scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            retrieval_trace=retrieval_trace,
            ignored_unsupported_search_unit_count=(
                ignored_unsupported_search_unit_count
            ),
        )
    if context_truncated:
        limitations.append("context_truncated")
    deadline_exceeded = False
    embedding_status = str(query_embedding_status or "")
    semantic_degraded = bool(retrieval_trace.get("qdrant_timed_out") or retrieval_trace.get("semantic_error")) or bool(embedding_status) and embedding_status not in {
        "remote_ok",
        "skipped_supplemental_lexical",
    }
    channel_degraded = semantic_degraded or bool(
        retrieval_trace.get("lexical_deadline_exceeded") or retrieval_trace.get("lexical_error")
    )
    if retrieval_trace.get("lexical_deadline_exceeded"):
        limitations.append("lexical_deadline_exceeded")
    if retrieval_trace.get("lexical_error"):
        limitations.append("lexical_error_degraded")
    retrieval_status = (
        "degraded"
        if channel_degraded and candidates
        else "failed"
        if channel_degraded
        else "complete"
    )
    if semantic_degraded:
        semantic_limitation = {
            "timeout": "semantic_timeout_degraded",
            "budget_exhausted": "semantic_budget_exhausted_degraded",
            "error": "semantic_error_degraded",
            "dimension_mismatch": "semantic_dimension_mismatch_degraded",
            "invalid_vectors": "semantic_invalid_vectors_degraded",
            "placeholder": "semantic_placeholder_degraded",
        }.get(embedding_status, "semantic_unavailable_degraded")
        limitations.append(
            "qdrant_timeout_degraded" if retrieval_trace.get("qdrant_timed_out")
            else semantic_limitation
        )

    trace = {
        **retrieval_trace,
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "intent": normalized_intent,
        "provider_recall_budget": provider_limit,
        "provider_candidate_count": provider_candidate_count,
        "candidate_budget": candidate_limit,
        "context_token_budget": context_budget,
        "source_excluded_reason_counts": scope._source_excluded_reason_counts,
        "historical_doc_ids": sorted(scope._historical_doc_ids),
        "candidate_count": len(candidates),
        "ignored_unsupported_search_unit_count": ignored_unsupported_search_unit_count,
        "parent_context_count": len(parent_contexts),
        "context_truncated": context_truncated,
        "omitted_parent_ids": omitted_parent_ids,
        "deadline_ms": int(DEFAULT_RETRIEVAL_DEADLINE_SECONDS * 1000) if deadline_monotonic is None else max(
            0, int((effective_deadline - started) * 1000)
        ),
        "deadline_exceeded": deadline_exceeded,
        "retrieval_status": retrieval_status,
        "provider": provider_meta,
        "explicit_clause_references": list(clause_references),
        "explicit_clause_anchor_count": sum(bool(h.get("exact_clause_anchor")) for h in clause_anchor_hits),
        "named_document_topic_anchor_count": sum(bool(h.get("named_document_topic_anchor")) for h in clause_anchor_hits),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "query_hash": _stable_hash(str(query or "")),
        "candidate_ids": [str(item["chunk_id"]) for item in candidates],
        "candidate_scope_hashes": [
            _stable_hash(item["exact_evidence_scope"]) for item in candidates
        ],
        # This is a replayable retrieval receipt, never a structural
        # completeness claim.
        "complete": False,
        "context_truncated": context_truncated,
        "omitted_parent_ids": omitted_parent_ids,
        "deadline_exceeded": deadline_exceeded,
        "retrieval_status": retrieval_status,
        "limitations": list(dict.fromkeys(limitations)),
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle(
        tuple(candidates),
        tuple(parent_contexts),
        scope,
        trace,
        receipt,
        tuple(dict.fromkeys(limitations)),
    )


_source_span_cache: ContextVar[dict | None] = ContextVar('source_span_cache', default=None)


@contextmanager
def source_span_read_request():
    """Cache immutable artifact replay only; ACL/current-version reads stay fresh."""
    reset = _source_span_cache.set({})
    try:
        yield
    finally:
        _source_span_cache.reset(reset)


def _hydrate_source_span_types(conn: Any, rows: list[dict[str, Any]]) -> None:
    """Replay new structural spans through the existing verified projection.

    Old SQL recognises only IR block IDs. Derived span IDs and titles recovered
    from body blocks need their exact projection artifact, not a relaxed SQL
    block-kind guess. No authorization or evidence-text check is bypassed.
    """
    projections = _source_span_cache.get()
    if projections is None:
        projections = {}
    for row in rows:
        ref = _json_dict(row.get('source_ref'))
        from app.services.document_label_heading_service import POLICY, STANDARD_HEADINGS
        span = ref.get('label_heading_span') or {}
        if not isinstance(span, dict):
            continue
        marker = re.fullmatch(r'【([^】]+)】', str(row.get('evidence_text') or '').strip())
        if not (span.get('policy') == POLICY or marker and marker[1] in STANDARD_HEADINGS):
            continue
        if (row.get('source_unit_type') != 'unknown' or ref.get('unit_kind') != 'block'
                or not str(row.get('paragraph_id') or '').startswith('block:')):
            continue
        key = (row.get('doc_id'), row.get('parse_run_id'), row.get('projection_id'))
        if key not in projections:
            record = fetch_one(conn, '''SELECT p.*,a.ruleset_version FROM document_retrieval_projections p
                JOIN document_structure_annotations a ON a.annotation_id=p.structure_annotation_id
                WHERE p.projection_id=%s AND a.status='verified' ''', (key[2],))
            if (not record or (record.get('source_document_id'), record.get('parse_run_id')) != key[:2]
                    or record.get('ruleset_version') not in {'document_structure_rules/v13', 'document_structure_rules/v14', 'document_structure_rules/v15', 'document_structure_rules/v16'}):
                projections[key] = {}
                continue
            from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
            ir = load_document_ir_view(conn, key[1])['document_ir']
            projection = load_retrieval_projection(record, document_ir=ir)
            projections[key] = {c['chunk_id']: c for c in projection['chunks']}
        chunk = projections[key].get(row.get('kb_chunk_id'))
        if not chunk or any(row.get(k) != chunk.get(k) for k in (
                'source_unit_id', 'paragraph_id', 'page_no', 'evidence_text', 'evidence_text_hash')) or ref != chunk.get('source_ref'):
            continue
        if chunk.get('chunk_kind') in {'body', 'heading'}:
            row['source_unit_type'] = 'heading' if chunk['chunk_kind'] == 'heading' else 'paragraph'


def fetch_evidence(
    conn: Any,
    *,
    exact_chunk_ids: list[str],
    exact_evidence_scope: ExactEvidenceScope,
    historical_doc_ids: frozenset[str] = frozenset(),
    literal_keyword: str | None = None,
    literal_limit: int = 0,
    literal_layout_whitespace: bool = False,
    literal_ranking_query: str = "",
    literal_exclude_chunk_ids: list[str] | None = None,
    keep_unusable_table_rows: bool = False,
) -> list[dict[str, Any]]:
    """Reload exact evidence text under one typed lifecycle identity."""
    allowed, _ = filter_default_doc_ids(conn, [exact_evidence_scope.doc_id], historical_doc_ids=historical_doc_ids)
    if not allowed:
        raise DocumentRetrievalGatewayError('original_source_changed')
    canonical_unit_type_sql = """CASE
        WHEN c.chunk_kind='body'
         AND split_part(c.paragraph_id,':',1)='block'
         AND split_part(c.paragraph_id,':',3)='window'
         AND split_part(c.paragraph_id,':',4) ~ '^(0|[1-9][0-9]*)$'
         AND EXISTS (
               SELECT 1 FROM document_blocks b
                WHERE b.parse_run_id=c.parse_run_id
                  AND b.block_id=split_part(c.paragraph_id,':',2)
             )
          THEN 'paragraph'
        WHEN c.chunk_kind='heading'
         AND split_part(c.paragraph_id,':',1)='block'
         AND split_part(c.paragraph_id,':',3)='window'
         AND split_part(c.paragraph_id,':',4) ~ '^(0|[1-9][0-9]*)$'
         AND EXISTS (
               SELECT 1 FROM document_blocks b
                WHERE b.parse_run_id=c.parse_run_id
                  AND b.block_id=split_part(c.paragraph_id,':',2)
                  AND b.block_kind='section_heading'
                  AND b.role_hint='heading'
             )
          THEN 'heading'
        WHEN c.chunk_kind='table_row'
         AND split_part(c.paragraph_id,':',1)='table'
         AND split_part(c.paragraph_id,':',3)='row'
         AND EXISTS (
               SELECT 1 FROM document_tables t
                WHERE t.parse_run_id=c.parse_run_id
                  AND t.table_id=split_part(c.paragraph_id,':',2)
             )
         AND EXISTS (
               SELECT 1 FROM document_table_cells tc
                WHERE tc.parse_run_id=c.parse_run_id
                  AND tc.table_id=split_part(c.paragraph_id,':',2)
                  AND tc.row_id=split_part(c.paragraph_id,':',4)
             )
          THEN 'table_row'
        WHEN c.chunk_kind IN ('figure_node','figure_edge')
         AND split_part(c.paragraph_id,':',1)='figure'
         AND EXISTS (
               SELECT 1 FROM document_figures f
                WHERE f.parse_run_id=c.parse_run_id
                  AND f.figure_id=split_part(c.paragraph_id,':',2)
             )
          THEN 'figure'
        ELSE 'unknown'
      END"""
    if literal_keyword is not None:
        if not isinstance(exact_evidence_scope, CanonicalDocumentScope):
            raise DocumentRetrievalGatewayError(
                "literal_find_requires_canonical_document"
            )
        keyword = str(literal_keyword or "")
        if not keyword or "\x00" in keyword:
            raise DocumentRetrievalGatewayError("literal_keyword_invalid")
        limit = max(1, min(int(literal_limit), 64))
        match_sql = "POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0"
        match_params: list[Any] = [keyword]
        order_sql = ""
        order_params: list[Any] = []
        if literal_layout_whitespace:
            key = layout_find_key(keyword)
            if not key:
                raise DocumentRetrievalGatewayError("literal_keyword_invalid")
            # Comparison only: SELECT still returns unmodified source text and
            # its original hash. The reader returns original character offsets.
            match_sql = f"({match_sql} OR POSITION(%s IN TRANSLATE(COALESCE(c.evidence_text,c.chunk_text),%s,'')) > 0)"
            match_params.extend([key, LAYOUT_WHITESPACE])
            order_sql = "(POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0) DESC,"
            order_params = [keyword]
        if literal_ranking_query:
            relevance_sql, relevance_params = _literal_relevance_rank(literal_ranking_query)
            order_sql += relevance_sql + " DESC,"
            order_params.extend(relevance_params)
        rows = fetch_all(
            conn,
            f"""SELECT c.kb_chunk_id,c.doc_id,c.parse_run_id,c.projection_id,c.source_unit_id,
                      c.page_no,c.paragraph_id,c.semantic_parent_id,c.child_order_in_parent,
                      COALESCE(c.evidence_text,c.chunk_text) AS evidence_text,
                      c.evidence_text_hash,c.section_path_json,c.source_ref_json AS source_ref,
                      {canonical_unit_type_sql} AS source_unit_type,
                      COUNT(*) OVER() AS total_unit_matches
                 FROM kb_chunks c
                WHERE c.doc_id=%s AND c.parse_run_id=%s AND c.projection_id=%s
                  AND {match_sql}
                  AND NOT (c.kb_chunk_id = ANY(%s::text[]))
                ORDER BY {order_sql} c.page_no,c.child_order_in_parent,c.kb_chunk_id
                LIMIT %s""",
            (
                exact_evidence_scope.doc_id,
                exact_evidence_scope.active_parse_run_id,
                exact_evidence_scope.active_projection_id,
                *match_params,
                literal_exclude_chunk_ids or [],
                *order_params,
                limit,
            ),
        )
        _hydrate_source_span_types(conn, rows)
        for row in rows:
            structural_ref = _trusted_structural_ref(row)
            if structural_ref:
                row["structural_ref"] = structural_ref
        _hydrate_structural_refs(conn, rows, keep_unusable_table_rows=True)
        _freeze_public_structural_refs(rows)
        allowed, _ = filter_default_doc_ids(conn, [exact_evidence_scope.doc_id], historical_doc_ids=historical_doc_ids)
        if not allowed:
            raise DocumentRetrievalGatewayError('original_source_changed')
        return rows
    chunk_ids = _clean_ids(exact_chunk_ids)
    if not chunk_ids:
        return []
    params: list[Any] = [chunk_ids, exact_evidence_scope.doc_id]
    if isinstance(exact_evidence_scope, CanonicalDocumentScope):
        predicate = "c.parse_run_id=%s AND c.projection_id=%s"
        params.extend(
            [
                exact_evidence_scope.active_parse_run_id,
                exact_evidence_scope.active_projection_id,
            ]
        )
    elif isinstance(exact_evidence_scope, ApprovedDerivedScope):
        predicate = (
            "c.parse_run_id IS NULL AND c.projection_id IS NULL "
            "AND c.retrieval_tier='approved_derived' AND c.lifecycle_identity=%s AND c.lifecycle_hash=%s"
        )
        params.extend(
            [exact_evidence_scope.lifecycle_identity, exact_evidence_scope.lifecycle_hash]
        )
    elif isinstance(exact_evidence_scope, SeedScope):
        predicate = (
            "c.parse_run_id IS NULL AND c.projection_id IS NULL "
            "AND c.retrieval_tier='seed' AND c.lifecycle_identity=%s AND c.lifecycle_hash=%s"
        )
        params.extend(
            [exact_evidence_scope.lifecycle_identity, exact_evidence_scope.lifecycle_hash]
        )
    else:
        raise DocumentRetrievalGatewayError("exact_evidence_scope_invalid")
    rows = fetch_all(
        conn,
        f"""SELECT c.kb_chunk_id,c.doc_id,c.parse_run_id,c.projection_id,c.retrieval_tier,
                  c.lifecycle_identity,c.lifecycle_hash,c.source_unit_id,c.page_no,c.paragraph_id,
                  c.chunk_order,c.semantic_parent_id,c.child_order_in_parent,
                  c.evidence_text,c.evidence_text_hash,c.section_path_json,
                  c.source_ref_json AS source_ref,
                  {canonical_unit_type_sql} AS source_unit_type
             FROM kb_chunks c
            WHERE c.kb_chunk_id=ANY(%s) AND c.doc_id=%s AND {predicate}""",
        tuple(params),
    )
    _hydrate_source_span_types(conn, rows)
    by_id = {str(row.get("kb_chunk_id") or ""): row for row in rows}
    candidates = [
        {
            **by_id[chunk_id],
            "chunk_id": chunk_id,
            "child_id": chunk_id,
            "text": str(by_id[chunk_id].get("evidence_text") or ""),
            "child_identity": {
                "child_id": chunk_id,
                "semantic_parent_id": by_id[chunk_id].get("semantic_parent_id"),
                "child_order_in_parent": by_id[chunk_id].get("child_order_in_parent"),
            },
            "source_identity": {
                "doc_id": exact_evidence_scope.doc_id,
                "source_unit_id": by_id[chunk_id].get("source_unit_id"),
                "page_no": by_id[chunk_id].get("page_no"),
                "paragraph_id": by_id[chunk_id].get("paragraph_id"),
                "evidence_text_hash": by_id[chunk_id].get("evidence_text_hash"),
                "section_path_json": _normalized_section_path(
                    by_id[chunk_id].get("section_path_json")
                ),
                "exact_evidence_scope": asdict(exact_evidence_scope),
            },
            "exact_evidence_scope": asdict(exact_evidence_scope),
            **(
                {"structural_ref": _trusted_structural_ref(by_id[chunk_id])}
                if _trusted_structural_ref(by_id[chunk_id])
                else {}
            ),
        }
        for chunk_id in chunk_ids
        if chunk_id in by_id and str(by_id[chunk_id].get("evidence_text") or "")
    ]
    _hydrate_structural_refs(conn, candidates, keep_unusable_table_rows=keep_unusable_table_rows)
    _freeze_public_structural_refs(candidates)
    allowed, _ = filter_default_doc_ids(conn, [exact_evidence_scope.doc_id], historical_doc_ids=historical_doc_ids)
    if not allowed:
        raise DocumentRetrievalGatewayError('original_source_changed')
    return candidates


def traverse_structure(
    conn: Any,
    *,
    selector: dict[str, Any],
    exact_document_scope: CanonicalDocumentScope,
) -> dict[str, Any]:
    """Traverse one exact canonical section/list without issuing a completeness claim."""
    if not isinstance(exact_document_scope, CanonicalDocumentScope):
        raise DocumentRetrievalGatewayError("structural_scope_requires_canonical_document")
    node_id = str(selector.get("structure_node_id") or "").strip()
    kind = str(selector.get("kind") or "").strip()
    if kind not in {"section", "list_group"}:
        raise DocumentRetrievalGatewayError("structural_selector_invalid")
    projection = fetch_one(
        conn,
        """SELECT projection_id,structure_annotation_id
             FROM document_retrieval_projections
            WHERE source_document_id=%s AND parse_run_id=%s AND projection_id=%s
              AND status='active'""",
        (
            exact_document_scope.doc_id,
            exact_document_scope.active_parse_run_id,
            exact_document_scope.active_projection_id,
        ),
    )
    annotation_id = str((projection or {}).get("structure_annotation_id") or "")
    if not annotation_id:
        raise DocumentRetrievalGatewayError("projection_scope_mismatch")
    clauses = [
        "annotation_id=%s",
        "node_kind=%s",
        "eligibility IN ('parent_expandable','exhaustive_eligible')",
    ]
    params: list[Any] = [annotation_id, kind]
    if node_id:
        clauses.append("structure_node_id=%s")
        params.append(node_id)
    else:
        label = str(selector.get("label") or "").strip()
        if not label:
            raise DocumentRetrievalGatewayError("structural_selector_invalid")
        clauses.append("label=%s")
        params.append(label)
    nodes = fetch_all(
        conn,
        "SELECT * FROM document_structure_nodes WHERE " + " AND ".join(clauses),
        tuple(params),
    )
    if len(nodes) != 1:
        return {
            "contract_version": "document_structural_traversal/v1",
            "status": "needs_clarification" if len(nodes) > 1 else "unresolved",
            "limitation": "ambiguous_structure_anchor" if len(nodes) > 1 else "structure_anchor_not_found",
            "complete": False,
            "records": [],
        }
    node = nodes[0]
    node_id = str(node.get("structure_node_id") or "")
    rows = fetch_all(
        conn,
        """SELECT kb_chunk_id,doc_id,parse_run_id,projection_id,source_unit_id,
                  child_order_in_parent,evidence_text,evidence_text_hash,page_no,
                  page_order_index,paragraph_id
             FROM kb_chunks
            WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
              AND page_order_index BETWEEN %s AND %s
            ORDER BY page_order_index,unit_index,window_index,kb_chunk_id""",
        (
            exact_document_scope.doc_id,
            exact_document_scope.active_parse_run_id,
            exact_document_scope.active_projection_id,
            int(node["start_page_order_index"]),
            int(node["end_page_order_index"]),
        ),
    )
    records = [
        {
            **row,
            "chunk_id": str(row.get("kb_chunk_id") or ""),
            "child_id": str(row.get("kb_chunk_id") or ""),
            "text": str(row.get("evidence_text") or ""),
            "exact_evidence_scope": asdict(exact_document_scope),
        }
        for row in rows
        if str(row.get("kb_chunk_id") or "") and str(row.get("evidence_text") or "")
    ]
    return {
        "contract_version": "document_structural_traversal/v1",
        "status": "ok",
        "structure_node_id": node_id,
        "records": records,
        # The Phase-5 replay service owns complete=true receipts. This gateway
        # never upgrades a traversal result into completeness by itself.
        "complete": False,
        "limitation": "completeness_receipt_not_requested",
    }
