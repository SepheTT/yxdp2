"""Document RAG vNext retrieval gateway.

This module owns authorization-to-scope resolution, one immutable scope
snapshot per request, exact evidence-tier validation, child retrieval, and
bounded parent context expansion. It intentionally does not perform LLM
answerability or relax the runtime's one-child evidence validator.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import re
import time
from typing import Any, Iterator, Literal

import psycopg

from app.core.database import fetch_all, fetch_one
from app.retrieval.deadline import RetrievalDeadlineExceeded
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
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir_view
from app.services.document_structure_contract import graph_qa_eligible
from app.retrieval.query_priority_terms import prioritize_candidates


RETRIEVAL_CONTRACT_VERSION = "document_retrieval_gateway/v4"
RETRIEVAL_RECEIPT_VERSION = "document_retrieval_receipt/v2"
MAX_CANDIDATE_BUDGET = 36
MAX_CONTEXT_TOKEN_BUDGET = 3200
DEFAULT_RETRIEVAL_DEADLINE_SECONDS = 3.5
MAX_RETRIEVAL_DEADLINE_SECONDS = 8.0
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


class DocumentRetrievalGatewayError(ValueError):
    """Stable fail-closed gateway error."""


_RetrievalDeadlineExceeded = RetrievalDeadlineExceeded


@dataclass
class _DeadlineBudget:
    deadline_monotonic: float
    stage: str = "initialization"
    resolved_scope: ResolvedRetrievalScope | None = None
    cancelled_stage: str | None = None
    stage_elapsed_ms: dict[str, float] = field(default_factory=dict)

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
        stage_started = time.perf_counter()
        try:
            self.check()
            yield
            self.check()
        finally:
            elapsed_ms = (time.perf_counter() - stage_started) * 1000
            self.stage_elapsed_ms[self.stage] = (
                self.stage_elapsed_ms.get(self.stage, 0.0) + elapsed_ms
            )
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
        savepoint = f"document_retrieval_deadline_{self._savepoint_counter}"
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
    return (
        _PostgresDeadlineConnection(conn, budget)
        if isinstance(conn, psycopg.Connection)
        else conn
    )


@dataclass(frozen=True)
class AuthorizationContext:
    kind: Literal[
        "user_chat",
        "mcp_user",
        "skill_run",
        "review_run",
        "content_validation",
        "admin_diagnostic",
    ]
    actor_user_id: str = ""
    persisted_run_id: str | None = None
    skill_version_id: str | None = None
    deployment_id: str | None = None
    generation: int | None = None
    owner_token: str | None = None
    session_id: str | None = None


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


def _public_candidate_group(group: dict[str, Any]) -> dict[str, Any]:
    """Project an internal rerank group to replay-safe public identities."""
    retrieval_match = (
        group.get("retrieval_match")
        if isinstance(group.get("retrieval_match"), dict)
        else {}
    )
    return {
        "search_unit_id": retrieval_match.get("search_unit_id"),
        "search_text_hash": retrieval_match.get("search_text_hash"),
        "membership_hash": group.get("membership_hash"),
        "member_chunk_ids": [
            str(item.get("chunk_id") or "")
            for item in group.get("evidence_atoms") or []
            if isinstance(item, dict) and str(item.get("chunk_id") or "")
        ],
    }


@dataclass(frozen=True)
class RetrievedContextBundle:
    candidates: tuple[dict[str, Any], ...]
    parent_contexts: tuple[dict[str, Any], ...]
    resolved_scope: ResolvedRetrievalScope | None
    trace: dict[str, Any]
    receipt: dict[str, Any]
    limitations: tuple[str, ...] = ()
    candidate_groups: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract_version": RETRIEVAL_CONTRACT_VERSION,
            "candidates": [dict(item) for item in self.candidates],
            "candidate_groups": [
                _public_candidate_group(item) for item in self.candidate_groups
            ],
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
        """SELECT kb_chunk_id AS chunk_id,doc_id,parse_run_id,projection_id,
                  retrieval_tier,semantic_parent_id,child_order_in_parent,
                  COALESCE(evidence_text,chunk_text) AS evidence_text,
                  source_unit_id,page_no,paragraph_id,evidence_text_hash,
                  section_path_json
             FROM kb_chunks
            WHERE (doc_id,parse_run_id,projection_id) IN
                  (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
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
        if kind != "user_chat":
            raise DocumentRetrievalGatewayError("unexpected_session_identity")
        session = fetch_one(
            conn,
            "SELECT user_id FROM chat_sessions WHERE session_id=%s",
            (session_id,),
        )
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
    if context.kind not in {"skill_run", "review_run"}:
        if run_id:
            raise DocumentRetrievalGatewayError("unexpected_persisted_run")
        return None, None
    if not run_id:
        raise DocumentRetrievalGatewayError("persisted_run_required")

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
        if (
            not version
            or str(version.get("skill_id") or "").strip() != skill_id
            or int(version.get("is_published") or 0) != 1
        ):
            raise DocumentRetrievalGatewayError("published_skill_version_required")
        payload = {
            **_json_dict(run.get("inputs_json")),
            **_json_dict(run.get("options_json")),
        }
        frozen_scope = _nested_kb_scope(payload)
        if not frozen_scope or "doc_ids" not in frozen_scope:
            raise DocumentRetrievalGatewayError("run_scope_unavailable")
        pinned = _strict_persisted_doc_ids(
            frozen_scope.get("doc_ids"),
            error="run_scope_malformed",
        )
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
            )
            _assert_explicit_v3_complete(candidate_scope, strict_requested)
            version_scope = _v3_only_version_scope(candidate_scope)
        else:
            version_scope = resolve_document_version_scope(
                conn,
                sorted(effective),
                require_projection=True,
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
        _version_scope=version_scope,
        _display_metadata=display_metadata,
        _seal=_RESOLVED_SCOPE_SEAL,
    )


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


def _trusted_structural_ref(hit: dict[str, Any]) -> dict[str, Any]:
    """Bind projection-owned table/graph identity to an immutable child."""

    raw = hit.get("source_ref")
    if not isinstance(raw, dict):
        return {}
    unit_kind = str(raw.get("unit_kind") or "").strip()
    paragraph_id = str(hit.get("paragraph_id") or "")
    if raw.get("page_no") != hit.get("page_no"):
        return {}
    paired_kind = str(raw.get("paired_structure_kind") or "").strip()
    paired_hash = str(raw.get("paired_structure_hash") or "").strip()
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


def _hydrate_structural_refs(conn: Any, candidates: list[dict[str, Any]]) -> None:
    """Attach exact syntax and drop only structurally unverifiable candidates."""
    loaded_by_parse: dict[str, dict[str, Any] | None] = {}
    reviews_by_parse: dict[str, dict[str, dict[str, Any]]] = {}
    failed_review_scans: set[str] = set()
    verified: list[dict[str, Any]] = []
    for candidate in candidates:
        structural_ref = candidate.get("structural_ref")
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
                loaded_by_parse[parse_run_id] = load_document_ir_view(conn, parse_run_id)
            except DocumentIrRepositoryError:
                loaded_by_parse[parse_run_id] = None
        loaded = loaded_by_parse[parse_run_id]
        if loaded is None:
            continue
        if str(loaded.get("source_document_id") or "") != str(candidate.get("doc_id") or ""):
            continue
        ir = loaded.get("document_ir") or {}
        unit_kind = str(structural_ref.get("unit_kind") or "")
        if unit_kind == "table_row":
            unit_id = str(structural_ref.get("table_id") or "")
            table = next(
                (value for value in ir.get("tables") or [] if str(value.get("table_id") or "") == unit_id),
                None,
            )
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
        structural_ref["structure_raw"] = raw_structure
        structural_ref["structure_hydration_status"] = "exact"
        source_identity = candidate.get("source_identity")
        if isinstance(source_identity, dict):
            source_identity["structural_ref"] = dict(structural_ref)
        verified.append(candidate)
    candidates[:] = verified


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


def _validated_candidates(
    hits: list[dict[str, Any]],
    scope: ResolvedRetrievalScope,
    *,
    limit: int | None = None,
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


def _empty_source_ref(value: Any) -> bool:
    if value in (None, "", {}):
        return True
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
    return value == {}


def _evidence_text_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _canonical_scope_for_search_unit(
    hit: dict[str, Any], scope: ResolvedRetrievalScope
) -> CanonicalDocumentScope:
    """Validate one retrieval-only hit without reclassifying its tier."""
    doc_id = str(hit.get("doc_id") or "").strip()
    parse_run_id = str(hit.get("parse_run_id") or hit.get("run_id") or "").strip()
    projection_id = str(hit.get("projection_id") or "").strip()
    matches = [
        item
        for item in scope.canonical_scopes
        if item.doc_id == doc_id
        and item.active_parse_run_id == parse_run_id
        and item.active_projection_id == projection_id
    ]
    if len(matches) != 1:
        raise DocumentRetrievalGatewayError("semantic_search_unit_scope_mismatch")
    if (
        str(hit.get("retrieval_tier") or "").strip() != "semantic_search_unit"
        or hit.get("is_citable") is not False
        or not _empty_source_ref(hit.get("source_ref"))
        or hit.get("evidence_text") not in (None, "")
    ):
        raise DocumentRetrievalGatewayError("semantic_search_unit_citation_leak")
    return matches[0]


def _semantic_search_unit_tables() -> tuple[str, str]:
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    chunks_table = get_retrieval_chunks_table()
    schema_name, separator, _table_name = chunks_table.rpartition(".")
    if not separator or not schema_name:
        raise DocumentRetrievalGatewayError(
            "semantic_search_unit_membership_unavailable"
        )
    return (
        chunks_table,
        f"{schema_name}.document_semantic_search_unit_members",
    )


def _hydrate_search_unit_groups(
    conn: Any,
    *,
    unit_hits: list[dict[str, Any]],
    scope: ResolvedRetrievalScope,
) -> tuple[list[dict[str, Any]], int]:
    """Hydrate retrieval-only matches into ordered, exact canonical atoms.

    The unit's authoritative search text remains private in memory for group
    reranking. Only membership identities and canonical evidence rows cross
    the public/citable boundary.
    """
    if not unit_hits:
        return [], 0
    selected: list[tuple[dict[str, Any], CanonicalDocumentScope]] = []
    seen_unit_ids: set[str] = set()
    ignored_count = 0
    for hit in unit_hits:
        unit_id = str(hit.get("chunk_id") or "").strip()
        if not unit_id:
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_identity_missing"
            )
        exact_scope = _canonical_scope_for_search_unit(hit, scope)
        if unit_id in seen_unit_ids:
            ignored_count += 1
            continue
        seen_unit_ids.add(unit_id)
        selected.append((hit, exact_scope))

    chunks_table, members_table = _semantic_search_unit_tables()
    try:
        rows = fetch_all(
            conn,
            f"""SELECT m.projection_id AS membership_projection_id,
                      m.search_unit_id,m.member_chunk_id,m.member_order,
                      m.membership_role,m.member_evidence_text_hash,
                      m.projection_write_token AS membership_write_token,
                      u.doc_id AS unit_doc_id,u.run_id AS unit_run_id,
                      u.projection_id AS unit_projection_id,
                      u.retrieval_tier AS unit_retrieval_tier,
                      u.is_citable AS unit_is_citable,
                      u.source_ref_json AS unit_source_ref,
                      u.evidence_text AS unit_evidence_text,
                      u.search_text AS unit_search_text,
                      u.search_text_hash AS unit_search_text_hash,
                      u.semantic_unit_kind AS unit_kind,
                      u.page_start AS unit_page_start,u.page_end AS unit_page_end,
                      u.member_count AS unit_member_count,
                      u.lifecycle_status AS unit_lifecycle_status,
                      u.is_searchable AS unit_is_searchable,
                      u.projection_write_token AS unit_write_token,
                      c.chunk_id,c.doc_id,c.run_id AS parse_run_id,c.run_id,
                      c.projection_id,c.retrieval_tier,c.doc_title,c.doc_version,
                      c.page_no,c.paragraph_id,c.file_id,c.evidence_text,
                      c.evidence_text_hash,c.structure_annotation_id,
                      c.source_unit_id,c.semantic_parent_id,c.child_order_in_parent,
                      c.window_index,c.window_count,c.section_path_json,
                      c.structure_source_kind,c.source_ref_json,c.is_citable,
                      c.projection_write_token AS atom_write_token
                 FROM {members_table} m
                 JOIN {chunks_table} u ON u.chunk_id=m.search_unit_id
                 LEFT JOIN {chunks_table} c ON c.chunk_id=m.member_chunk_id
                WHERE m.search_unit_id=ANY(%s)
                ORDER BY m.search_unit_id,m.member_order""",
            ([str(hit.get("chunk_id") or "") for hit, _exact_scope in selected],),
        )
    except (psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable):
        return [], ignored_count + len(selected)

    rows_by_unit: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_unit.setdefault(str(row.get("search_unit_id") or ""), []).append(
            dict(row)
        )

    groups: list[dict[str, Any]] = []
    for hit, exact_scope in selected:
        unit_id = str(hit.get("chunk_id") or "")
        member_rows = rows_by_unit.get(unit_id, [])
        if not member_rows:
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_missing"
            )
        first = member_rows[0]
        unit_identity = (
            str(first.get("unit_doc_id") or ""),
            str(first.get("unit_run_id") or ""),
            str(first.get("unit_projection_id") or ""),
        )
        expected_identity = (
            exact_scope.doc_id,
            exact_scope.active_parse_run_id,
            exact_scope.active_projection_id,
        )
        if unit_identity != expected_identity or any(
            (
                str(row.get("unit_doc_id") or ""),
                str(row.get("unit_run_id") or ""),
                str(row.get("unit_projection_id") or ""),
            )
            != expected_identity
            for row in member_rows
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_scope_mismatch"
            )
        if (
            str(first.get("unit_retrieval_tier") or "")
            != "semantic_search_unit"
            or first.get("unit_is_citable") is not False
            or not _empty_source_ref(first.get("unit_source_ref"))
            or first.get("unit_evidence_text") not in (None, "")
            or str(first.get("unit_lifecycle_status") or "") != "active"
            or first.get("unit_is_searchable") is not True
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_citation_leak"
            )
        authoritative_search_hash = str(
            first.get("unit_search_text_hash") or ""
        ).strip()
        authoritative_search_text = str(
            first.get("unit_search_text") or ""
        )
        if (
            not authoritative_search_text
            or not authoritative_search_hash
            or _evidence_text_hash(authoritative_search_text)
            != authoritative_search_hash
            or str(hit.get("search_text_hash") or "").strip()
            != authoritative_search_hash
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_identity_mismatch"
            )
        hit_member_count = hit.get("member_count")
        try:
            expected_member_count = int(first.get("unit_member_count") or 0)
            normalized_hit_member_count = (
                int(hit_member_count) if hit_member_count is not None else None
            )
            member_orders = [int(row.get("member_order")) for row in member_rows]
        except (TypeError, ValueError):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_mismatch"
            ) from None
        if (
            expected_member_count <= 0
            or expected_member_count != len(member_rows)
            or (
                normalized_hit_member_count is not None
                and normalized_hit_member_count != expected_member_count
            )
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_mismatch"
            )
        member_ids = [str(row.get("member_chunk_id") or "") for row in member_rows]
        if (
            member_orders != list(range(expected_member_count))
            or any(not member_id for member_id in member_ids)
            or len(member_ids) != len(set(member_ids))
        ):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_mismatch"
            )

        unit_write_token = str(first.get("unit_write_token") or "").strip()
        raw_atoms: list[dict[str, Any]] = []
        for row in member_rows:
            source_ref = _json_dict(row.get("source_ref_json"))
            evidence_text = str(row.get("evidence_text") or "")
            evidence_hash = str(row.get("evidence_text_hash") or "").strip()
            if (
                str(row.get("membership_projection_id") or "")
                != exact_scope.active_projection_id
                or str(row.get("doc_id") or "") != exact_scope.doc_id
                or str(row.get("parse_run_id") or "")
                != exact_scope.active_parse_run_id
                or str(row.get("projection_id") or "")
                != exact_scope.active_projection_id
                or str(row.get("retrieval_tier") or "") != "canonical"
                or row.get("is_citable") is not True
                or not source_ref
                or not evidence_text
                or not evidence_hash
                or evidence_hash != _evidence_text_hash(evidence_text)
                or str(row.get("member_evidence_text_hash") or "")
                != evidence_hash
                or not unit_write_token
                or str(row.get("membership_write_token") or "").strip()
                != unit_write_token
                or str(row.get("atom_write_token") or "").strip()
                != unit_write_token
            ):
                raise DocumentRetrievalGatewayError(
                    "semantic_search_unit_membership_mismatch"
                )
            atom_row = {
                key: value
                for key, value in row.items()
                if not key.startswith(("unit_", "membership_", "member_"))
                and key != "search_unit_id"
            }
            raw_atoms.append(
                {
                    **atom_row,
                    "source_ref": source_ref,
                    "retrieval_score": float(
                        hit.get("retrieval_score") or hit.get("score") or 0.0
                    ),
                }
            )

        validated_atoms = _validated_candidates(raw_atoms, scope)
        atoms_by_id = {
            str(atom.get("chunk_id") or ""): atom for atom in validated_atoms
        }
        evidence_atoms = [atoms_by_id[member_id] for member_id in member_ids if member_id in atoms_by_id]
        if len(evidence_atoms) != len(member_rows):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_mismatch"
            )
        groups.append(
            {
                "retrieval_match": {
                    "search_unit_id": unit_id,
                    "unit_kind": first.get("unit_kind"),
                    "search_text_hash": authoritative_search_hash,
                    "score": float(
                        hit.get("retrieval_score") or hit.get("score") or 0.0
                    ),
                    "is_citable": False,
                    "page_start": first.get("unit_page_start"),
                    "page_end": first.get("unit_page_end"),
                },
                "evidence_atoms": evidence_atoms,
                "_internal_rerank_text": authoritative_search_text,
                "membership_hash": _stable_hash(
                    [
                        [
                            row.get("member_chunk_id"),
                            row.get("member_order"),
                            row.get("membership_role"),
                            row.get("member_evidence_text_hash"),
                        ]
                        for row in member_rows
                    ]
                ),
            }
        )
    return groups, ignored_count


def _select_complete_search_unit_groups(
    groups: list[dict[str, Any]],
    *,
    candidate_limit: int,
    blocked_atom_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str], int, int]:
    selected_groups: list[dict[str, Any]] = []
    selected_atoms: list[dict[str, Any]] = []
    selected_ids: set[str] = set()
    blocked_ids = set(blocked_atom_ids or set())
    ignored_group_count = 0
    duplicate_count = 0
    for group in groups:
        atoms = list(group.get("evidence_atoms") or [])
        atom_ids = [str(atom.get("chunk_id") or "") for atom in atoms]
        if not atoms or any(not atom_id for atom_id in atom_ids):
            raise DocumentRetrievalGatewayError(
                "semantic_search_unit_membership_mismatch"
            )
        overlapping_ids = (set(atom_ids) & blocked_ids) | (
            set(atom_ids) & selected_ids
        )
        if overlapping_ids:
            duplicate_count += len(overlapping_ids)
            ignored_group_count += 1
            continue
        if len(selected_atoms) + len(atom_ids) > candidate_limit:
            ignored_group_count += 1
            continue
        selected_groups.append(group)
        for atom, atom_id in zip(atoms, atom_ids):
            selected_ids.add(atom_id)
            selected_atoms.append(atom)
    return (
        selected_groups,
        selected_atoms,
        selected_ids,
        ignored_group_count,
        duplicate_count,
    )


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
        "semantic_search_unit_hit_count": 0,
        "hydrated_search_unit_group_count": 0,
        "hydrated_atomic_evidence_count": 0,
        "ignored_non_citable_unit_count": 0,
        "duplicate_atomic_evidence_count": 0,
        "preserved_exact_anchor_count": 0,
        "skipped_complete_group_count": 0,
        "direct_singleton_count": 0,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": trace["authorization_scope_hash"],
        "candidate_ids": [],
        "complete": False,
        "limitation": limitation,
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle((), (), scope, trace, receipt, (limitation,))


def _deadline_bundle(
    *,
    scope: ResolvedRetrievalScope | None,
    started: float,
    effective_deadline: float,
    stage: str,
    semantic_search_unit_hit_count: int = 0,
    hydrated_search_unit_group_count: int = 0,
    hydrated_atomic_evidence_count: int = 0,
    ignored_non_citable_unit_count: int = 0,
    duplicate_atomic_evidence_count: int = 0,
    preserved_exact_anchor_count: int = 0,
    skipped_complete_group_count: int = 0,
    direct_singleton_count: int = 0,
) -> RetrievedContextBundle:
    limitation = "retrieval_deadline_exceeded"
    trace = {
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash if scope else None,
        "candidate_count": 0,
        "semantic_search_unit_hit_count": semantic_search_unit_hit_count,
        "hydrated_search_unit_group_count": hydrated_search_unit_group_count,
        "hydrated_atomic_evidence_count": hydrated_atomic_evidence_count,
        "ignored_non_citable_unit_count": ignored_non_citable_unit_count,
        "duplicate_atomic_evidence_count": duplicate_atomic_evidence_count,
        "preserved_exact_anchor_count": preserved_exact_anchor_count,
        "skipped_complete_group_count": skipped_complete_group_count,
        "direct_singleton_count": direct_singleton_count,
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
        "limitations": [limitation],
    }
    receipt["receipt_hash"] = _stable_hash(receipt)
    return RetrievedContextBundle((), (), scope, trace, receipt, (limitation,))


def _degraded_deadline_bundle(
    *,
    scope: ResolvedRetrievalScope,
    candidates: list[dict[str, Any]],
    started: float,
    effective_deadline: float,
    stage: str,
    provider_meta: dict[str, Any],
    candidate_budget: int,
    context_token_budget: int,
    explicit_clause_references: tuple[str, ...],
    explicit_clause_anchor_count: int,
    semantic_search_unit_hit_count: int = 0,
    hydrated_search_unit_group_count: int = 0,
    hydrated_atomic_evidence_count: int = 0,
    ignored_non_citable_unit_count: int = 0,
    duplicate_atomic_evidence_count: int = 0,
    preserved_exact_anchor_count: int = 0,
    skipped_complete_group_count: int = 0,
    direct_singleton_count: int = 0,
    candidate_groups: list[dict[str, Any]] | None = None,
) -> RetrievedContextBundle:
    limitations = ("retrieval_deadline_exceeded", "semantic_timeout_degraded")
    trace = {
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "candidate_budget": candidate_budget,
        "context_token_budget": context_token_budget,
        "candidate_count": len(candidates),
        "semantic_search_unit_hit_count": semantic_search_unit_hit_count,
        "hydrated_search_unit_group_count": hydrated_search_unit_group_count,
        "hydrated_atomic_evidence_count": hydrated_atomic_evidence_count,
        "ignored_non_citable_unit_count": ignored_non_citable_unit_count,
        "duplicate_atomic_evidence_count": duplicate_atomic_evidence_count,
        "preserved_exact_anchor_count": preserved_exact_anchor_count,
        "skipped_complete_group_count": skipped_complete_group_count,
        "direct_singleton_count": direct_singleton_count,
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
        "candidate_ids": [str(item["chunk_id"]) for item in candidates],
        "matched_search_units": [
            {
                "search_unit_id": group["retrieval_match"]["search_unit_id"],
                "search_text_hash": group["retrieval_match"].get(
                    "search_text_hash"
                ),
                "membership_hash": group.get("membership_hash"),
                "member_chunk_ids": [
                    str(item.get("chunk_id") or "")
                    for item in group.get("evidence_atoms") or []
                ],
            }
            for group in candidate_groups or []
        ],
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
        tuple(candidates),
        (),
        scope,
        trace,
        receipt,
        limitations,
        tuple(candidate_groups or []),
    )


def _rank_validated_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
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


def search(
    conn: Any,
    *,
    query: str,
    authorization_context: AuthorizationContext,
    requested_scope: RequestedScope,
    intent: str = "semantic",
    candidate_budget: int = 36,
    context_token_budget: int = 3200,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    query_embedding_trace: dict[str, Any] | None = None,
    semantic_enabled: bool = True,
) -> RetrievedContextBundle:
    """Retrieve evidence children and optional parent context under one scope."""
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
        )
    if scope.is_empty():
        return _empty_bundle(scope=scope, limitation="no_readable_scope", started=started)

    candidate_limit = max(1, min(int(candidate_budget), MAX_CANDIDATE_BUDGET))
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

    try:
        with deadline_budget.in_stage("exact_clause_anchor_sql"):
            clause_anchor_hits, clause_references = _explicit_clause_anchor_hits(
                guarded_conn,
                query=query,
                scope=scope,
                limit=candidate_limit,
            )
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
                    bool(getattr(settings, "feature_linearrag", False))
                    and not authoritative_query_embedding
                    and bool(semantic_enabled)
                )
                hybrid_embedding_kwargs = {
                    "query_vector": query_vector,
                    "query_vector_is_authoritative": authoritative_query_embedding,
                    "query_embedding_status": query_embedding_status,
                    "semantic_enabled": bool(semantic_enabled),
                }
                if use_linearrag and (canonical_doc_ids or lifecycle_doc_ids):
                    linearrag_meta: dict[str, Any] = {}
                    if canonical_doc_ids:
                        hits, linearrag_meta = search_kb_linearrag_with_meta(
                            query=query,
                            doc_ids=canonical_doc_ids,
                            top_k=candidate_limit,
                            domain="medical",
                            mode="live",
                            conn=guarded_conn,
                            resolved_scope=scope.document_version_scope,
                            deadline_monotonic=effective_deadline,
                        )
                        if bool(linearrag_meta.get("deadline_exceeded")):
                            provider_meta = {"provider": "linearrag", **linearrag_meta}
                            raise _RetrievalDeadlineExceeded("provider_retrieval")
                    if lifecycle_doc_ids and not linearrag_meta.get("fallback_reason"):
                        hits.extend(
                            search_kb_hybrid(
                                query=query,
                                doc_ids=lifecycle_doc_ids,
                                lifecycle_scopes=list(
                                    scope.document_version_scope.lifecycle_scopes
                                ),
                                top_k=candidate_limit,
                                conn=guarded_conn,
                                deadline_monotonic=effective_deadline,
                                candidate_postprocessor=prioritize_candidates,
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
        deadline_unit_hits = [
            item
            for item in hits
            if str(item.get("retrieval_tier") or "") == "semantic_search_unit"
        ]
        deadline_direct_hits = [
            item
            for item in [*clause_anchor_hits, *hits]
            if str(item.get("retrieval_tier") or "") != "semantic_search_unit"
        ]
        if authorization_context.kind in {"user_chat", "admin_diagnostic"}:
            candidates = [
                *_validated_candidates(deadline_direct_hits, scope),
                *_validated_document_source_candidates(source_hits, scope),
            ]
            candidates = _rank_validated_candidates(query, candidates, candidate_limit)
            _drop_unhydrated_structural_candidates(candidates)
            if candidates:
                return _degraded_deadline_bundle(
                    scope=scope,
                    candidates=candidates,
                    started=started,
                    effective_deadline=effective_deadline,
                    stage=exc.stage,
                    provider_meta=provider_meta,
                    candidate_budget=candidate_limit,
                    context_token_budget=context_budget,
                    explicit_clause_references=clause_references,
                    explicit_clause_anchor_count=len(clause_anchor_hits),
                    semantic_search_unit_hit_count=len(deadline_unit_hits),
                    ignored_non_citable_unit_count=len(deadline_unit_hits),
                )
        return _deadline_bundle(
            scope=scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            semantic_search_unit_hit_count=len(deadline_unit_hits),
            ignored_non_citable_unit_count=len(deadline_unit_hits),
        )

    unit_hits = [
        item
        for item in hits
        if str(item.get("retrieval_tier") or "") == "semantic_search_unit"
    ]
    direct_hits = [
        item
        for item in [*clause_anchor_hits, *hits]
        if str(item.get("retrieval_tier") or "") != "semantic_search_unit"
    ]
    direct_candidates = [
        *_validated_candidates(direct_hits, scope),
        *_validated_document_source_candidates(source_hits, scope),
    ]
    direct_candidates = _rank_validated_candidates(
        query, direct_candidates, candidate_limit
    )
    try:
        with deadline_budget.in_stage("search_unit_membership_hydration"):
            hydrated_groups, ignored_unit_count = _hydrate_search_unit_groups(
                guarded_conn,
                unit_hits=unit_hits,
                scope=scope,
            )
    except _RetrievalDeadlineExceeded as exc:
        _drop_unhydrated_structural_candidates(direct_candidates)
        if (
            authorization_context.kind in {"user_chat", "admin_diagnostic"}
            and direct_candidates
        ):
            return _degraded_deadline_bundle(
                scope=scope,
                candidates=direct_candidates,
                started=started,
                effective_deadline=effective_deadline,
                stage=exc.stage,
                provider_meta=provider_meta,
                candidate_budget=candidate_limit,
                context_token_budget=context_budget,
                explicit_clause_references=clause_references,
                explicit_clause_anchor_count=len(clause_anchor_hits),
                semantic_search_unit_hit_count=len(unit_hits),
                ignored_non_citable_unit_count=len(unit_hits),
                preserved_exact_anchor_count=sum(
                    1
                    for candidate in direct_candidates
                    if candidate.get("exact_clause_anchor")
                ),
                direct_singleton_count=len(direct_candidates),
            )
        return _deadline_bundle(
            scope=scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            semantic_search_unit_hit_count=len(unit_hits),
            ignored_non_citable_unit_count=len(unit_hits),
        )

    candidates: list[dict[str, Any]] = []
    candidate_groups: list[dict[str, Any]] = []
    grouped_ids: set[str] = set()
    duplicate_atomic_evidence_count = 0
    preserved_exact_anchor_count = 0
    skipped_complete_group_count = 0
    direct_singleton_count = 0
    try:
        with deadline_budget.in_stage("structure_hydration"):
            _hydrate_structural_refs(guarded_conn, direct_candidates)
            structurally_complete_groups: list[dict[str, Any]] = []
            for group in hydrated_groups:
                atoms = list(group.get("evidence_atoms") or [])
                expected_ids = [str(atom.get("chunk_id") or "") for atom in atoms]
                _hydrate_structural_refs(guarded_conn, atoms)
                if [str(atom.get("chunk_id") or "") for atom in atoms] != expected_ids:
                    ignored_unit_count += 1
                    skipped_complete_group_count += 1
                    continue
                group["evidence_atoms"] = atoms
                structurally_complete_groups.append(group)
            exact_anchor_candidates = [
                candidate
                for candidate in direct_candidates
                if candidate.get("exact_clause_anchor")
            ][:candidate_limit]
            exact_anchor_ids = {
                str(candidate.get("chunk_id") or "")
                for candidate in exact_anchor_candidates
                if str(candidate.get("chunk_id") or "")
            }
            other_direct_candidates = [
                candidate
                for candidate in direct_candidates
                if str(candidate.get("chunk_id") or "") not in exact_anchor_ids
            ]
            all_group_member_ids = {
                str(atom.get("chunk_id") or "")
                for group in structurally_complete_groups
                for atom in group.get("evidence_atoms") or []
                if str(atom.get("chunk_id") or "")
            }
            has_unique_direct_singleton = any(
                str(candidate.get("chunk_id") or "")
                not in all_group_member_ids
                for candidate in other_direct_candidates
            )
            reserved_direct_slots = (
                1
                if has_unique_direct_singleton
                and len(exact_anchor_candidates) < candidate_limit
                else 0
            )
            group_atom_budget = max(
                0,
                candidate_limit
                - len(exact_anchor_candidates)
                - reserved_direct_slots,
            )
            (
                candidate_groups,
                grouped_candidates,
                grouped_ids,
                budget_ignored_group_count,
                duplicate_atomic_evidence_count,
            ) = _select_complete_search_unit_groups(
                structurally_complete_groups,
                candidate_limit=group_atom_budget,
                blocked_atom_ids=exact_anchor_ids,
            )
            ignored_unit_count += budget_ignored_group_count
            skipped_complete_group_count += budget_ignored_group_count
            candidates.extend(exact_anchor_candidates)
            candidates.extend(grouped_candidates)
            for candidate in other_direct_candidates:
                candidate_id = str(candidate.get("chunk_id") or "")
                if candidate_id in grouped_ids:
                    duplicate_atomic_evidence_count += 1
                    continue
                if len(candidates) >= candidate_limit:
                    break
                candidates.append(candidate)
            preserved_exact_anchor_count = len(exact_anchor_candidates)
            direct_singleton_count = len(candidates) - len(grouped_candidates)
        with deadline_budget.in_stage("parent_hydration_sql"):
            parent_contexts, context_truncated, omitted_parent_ids = _expand_parent_contexts(
                guarded_conn,
                candidates,
                scope,
                context_token_budget=context_budget,
                deadline_monotonic=effective_deadline,
                max_expanded_parents=4,
            )
    except _RetrievalDeadlineExceeded as exc:
        if not candidates:
            candidates = direct_candidates[:candidate_limit]
            ignored_unit_count = len(unit_hits)
            candidate_groups = []
            grouped_ids = set()
            preserved_exact_anchor_count = sum(
                1 for candidate in candidates if candidate.get("exact_clause_anchor")
            )
            skipped_complete_group_count = len(hydrated_groups)
            direct_singleton_count = len(candidates)
        _drop_unhydrated_structural_candidates(candidates)
        if (
            authorization_context.kind in {"user_chat", "admin_diagnostic"}
            and candidates
        ):
            return _degraded_deadline_bundle(
                scope=scope,
                candidates=candidates,
                started=started,
                effective_deadline=effective_deadline,
                stage=exc.stage,
                provider_meta=provider_meta,
                candidate_budget=candidate_limit,
                context_token_budget=context_budget,
                explicit_clause_references=clause_references,
                explicit_clause_anchor_count=len(clause_anchor_hits),
                semantic_search_unit_hit_count=len(unit_hits),
                hydrated_search_unit_group_count=len(candidate_groups),
                hydrated_atomic_evidence_count=len(grouped_ids),
                ignored_non_citable_unit_count=ignored_unit_count,
                duplicate_atomic_evidence_count=duplicate_atomic_evidence_count,
                preserved_exact_anchor_count=preserved_exact_anchor_count,
                skipped_complete_group_count=skipped_complete_group_count,
                direct_singleton_count=direct_singleton_count,
                candidate_groups=candidate_groups,
            )
        return _deadline_bundle(
            scope=scope,
            started=started,
            effective_deadline=effective_deadline,
            stage=exc.stage,
            semantic_search_unit_hit_count=len(unit_hits),
            hydrated_search_unit_group_count=len(candidate_groups),
            hydrated_atomic_evidence_count=len(grouped_ids),
            ignored_non_citable_unit_count=ignored_unit_count,
            duplicate_atomic_evidence_count=duplicate_atomic_evidence_count,
            preserved_exact_anchor_count=preserved_exact_anchor_count,
            skipped_complete_group_count=skipped_complete_group_count,
            direct_singleton_count=direct_singleton_count,
        )
    if context_truncated:
        limitations.append("context_truncated")
    deadline_exceeded = False
    embedding_status = str(query_embedding_status or "")
    semantic_degraded = bool(embedding_status) and embedding_status not in {
        "remote_ok",
        "skipped_supplemental_lexical",
    }
    retrieval_status = (
        "degraded"
        if semantic_degraded and candidates
        else "failed"
        if semantic_degraded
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
        limitations.append(semantic_limitation)

    trace = {
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "intent": normalized_intent,
        "candidate_budget": candidate_limit,
        "context_token_budget": context_budget,
        "candidate_count": len(candidates),
        "semantic_search_unit_hit_count": len(unit_hits),
        "hydrated_search_unit_group_count": len(candidate_groups),
        "hydrated_atomic_evidence_count": len(grouped_ids),
        "ignored_non_citable_unit_count": ignored_unit_count,
        "duplicate_atomic_evidence_count": duplicate_atomic_evidence_count,
        "preserved_exact_anchor_count": preserved_exact_anchor_count,
        "skipped_complete_group_count": skipped_complete_group_count,
        "direct_singleton_count": direct_singleton_count,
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
        "explicit_clause_anchor_count": len(clause_anchor_hits),
        "stage_elapsed_ms": {
            stage: round(deadline_budget.stage_elapsed_ms.get(stage, 0.0), 1)
            for stage in (
                "scope_acl_sql",
                "provider_retrieval",
                "search_unit_membership_hydration",
                "structure_hydration",
                "parent_hydration_sql",
            )
        },
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    receipt = {
        "contract_version": RETRIEVAL_RECEIPT_VERSION,
        "authorization_scope_hash": scope.authorization_scope_hash,
        "query_hash": _stable_hash(str(query or "")),
        "candidate_ids": [str(item["chunk_id"]) for item in candidates],
        "matched_search_units": [
            {
                "search_unit_id": group["retrieval_match"]["search_unit_id"],
                "search_text_hash": group["retrieval_match"].get(
                    "search_text_hash"
                ),
                "membership_hash": group.get("membership_hash"),
                "member_chunk_ids": [
                    str(item.get("chunk_id") or "")
                    for item in group.get("evidence_atoms") or []
                ],
            }
            for group in candidate_groups
        ],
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
        tuple(candidate_groups),
    )


def fetch_evidence(
    conn: Any,
    *,
    exact_chunk_ids: list[str],
    exact_evidence_scope: ExactEvidenceScope,
) -> list[dict[str, Any]]:
    """Reload exact evidence text under one typed lifecycle identity."""
    chunk_ids = _clean_ids(exact_chunk_ids)
    if not chunk_ids:
        return []
    params: list[Any] = [chunk_ids, exact_evidence_scope.doc_id]
    if isinstance(exact_evidence_scope, CanonicalDocumentScope):
        predicate = "parse_run_id=%s AND projection_id=%s"
        params.extend(
            [
                exact_evidence_scope.active_parse_run_id,
                exact_evidence_scope.active_projection_id,
            ]
        )
    elif isinstance(exact_evidence_scope, ApprovedDerivedScope):
        predicate = (
            "parse_run_id IS NULL AND projection_id IS NULL "
            "AND retrieval_tier='approved_derived' AND lifecycle_identity=%s AND lifecycle_hash=%s"
        )
        params.extend(
            [exact_evidence_scope.lifecycle_identity, exact_evidence_scope.lifecycle_hash]
        )
    elif isinstance(exact_evidence_scope, SeedScope):
        predicate = (
            "parse_run_id IS NULL AND projection_id IS NULL "
            "AND retrieval_tier='seed' AND lifecycle_identity=%s AND lifecycle_hash=%s"
        )
        params.extend(
            [exact_evidence_scope.lifecycle_identity, exact_evidence_scope.lifecycle_hash]
        )
    else:
        raise DocumentRetrievalGatewayError("exact_evidence_scope_invalid")
    rows = fetch_all(
        conn,
        f"""SELECT kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
                  lifecycle_identity,lifecycle_hash,source_unit_id,page_no,paragraph_id,
                  evidence_text,evidence_text_hash,section_path_json
             FROM kb_chunks
            WHERE kb_chunk_id=ANY(%s) AND doc_id=%s AND {predicate}""",
        tuple(params),
    )
    by_id = {str(row.get("kb_chunk_id") or ""): row for row in rows}
    return [
        {
            **by_id[chunk_id],
            "chunk_id": chunk_id,
            "child_id": chunk_id,
            "text": str(by_id[chunk_id].get("evidence_text") or ""),
            "child_identity": {"child_id": chunk_id},
            "source_identity": {
                "doc_id": exact_evidence_scope.doc_id,
                "source_unit_id": by_id[chunk_id].get("source_unit_id"),
                "page_no": by_id[chunk_id].get("page_no"),
                "paragraph_id": by_id[chunk_id].get("paragraph_id"),
                "evidence_text_hash": by_id[chunk_id].get("evidence_text_hash"),
                "exact_evidence_scope": asdict(exact_evidence_scope),
            },
            "exact_evidence_scope": asdict(exact_evidence_scope),
        }
        for chunk_id in chunk_ids
        if chunk_id in by_id and str(by_id[chunk_id].get("evidence_text") or "")
    ]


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
