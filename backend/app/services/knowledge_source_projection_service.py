"""Host receipt registry + the public `knowledge_grounding` display projection.

Why this module exists
----------------------
A model may write any string it likes into its answer. If a source identifier can
enter the grounding projection from a model-owned field, a hallucinated document
becomes an auditable-looking citation. So identity never comes from the model:

1. Only the **host** mints receipts, and only for knowledge it actually served in
   this request/run (`HostReceiptRegistry.mint`). A receipt carries the host-owned
   document identity, locator, excerpt and origin.
2. A citation read back from the model contributes **only** a pointer — either the
   opaque `source_ref` (`parse_citation_claims`) or, for generic chat, a visible
   document title plus optional page (`parse_visible_citations`). Every other key
   the model writes is dropped.
3. `project_knowledge_grounding` builds the public payload **entirely** from the
   matched receipts. No model-supplied string is ever copied into a source entry.

Public schema (frozen)
----------------------
```
{
  "status": "used" | "not_used" | "unavailable" | "error",
  "scope": "system_kb" | "skill_kb" | "case_and_skill_kb",
  "sources": [{
      "source_ref", "source_kind": "kb", "document_id", "document_name",
      "chunk_id": str|None, "page_no": int|None,
      "retrieval_tier": "canonical"|"approved_derived"|"seed"|None,
      "parse_run_id": str|None, "projection_id": str|None,
      "lifecycle_identity": str|None, "lifecycle_hash": str|None,
      "locator_kind": "chunk"|"page"|"reference_file",
      "excerpt": str|None,          # host text, <= 4000 chars
      "evidence_text_hash": str|None,
      "usage": "citation"|"formal_evidence"|"deterministic",
      "runtime_owner": "chat"|"general_prompt"|"tool_runtime"|"clinical_graph"|"workflow",
      "origin_run_id": str|None,
      "receipt_seal_version": "hmac-sha256:v1",
      "receipt_seal": str,          # server HMAC over the immutable receipt
  }]
}
```

Historical source shapes remain valid for display. Opening a persisted source is
stricter: only the versioned sealed shape is replayable.

Status semantics — resolved in this order, first match wins:

- ``used``        — at least one served source was adopted into the answer.
- ``error``       — nothing adopted and at least one access attempt failed.
- ``unavailable`` — nothing adopted, attempts were made and nothing was served.
- ``not_used``    — everything else, including "sources were served but the answer
                    adopted none of them". There is deliberately no ``ungrounded``
                    status: the display layer states adoption, not suspicion.

Diagnostics (registry id, access attempts/errors, rejected claims, dropped model
fields, served-but-unadopted counts) are host-only and live in
`build_grounding_trace`. They must never be merged into the display projection.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
import threading
from functools import wraps
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.core.config import get_settings
from app.graph.evidence_utils import is_valid_evidence_item, normalize_evidence_source_scope
from app.services.document_version_scope_service import (
    ApprovedDerivedScope,
    CanonicalDocumentScope,
    ExactEvidenceScope,
    SeedScope,
)

STATUS_USED = "used"
STATUS_NOT_USED = "not_used"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ERROR = "error"
KNOWLEDGE_GROUNDING_STATUSES = frozenset(
    {STATUS_USED, STATUS_NOT_USED, STATUS_UNAVAILABLE, STATUS_ERROR}
)

SCOPE_SYSTEM_KB = "system_kb"
SCOPE_SKILL_KB = "skill_kb"
SCOPE_CASE_AND_SKILL_KB = "case_and_skill_kb"
KNOWLEDGE_GROUNDING_SCOPES = frozenset(
    {SCOPE_SYSTEM_KB, SCOPE_SKILL_KB, SCOPE_CASE_AND_SKILL_KB}
)

# There is exactly one output source kind. A reference file is *not* a separate
# kind; it is distinguished solely by locator_kind.
SOURCE_KIND_KB = "kb"

LOCATOR_KIND_CHUNK = "chunk"
LOCATOR_KIND_PAGE = "page"
LOCATOR_KIND_REFERENCE_FILE = "reference_file"
LOCATOR_KIND_FILE_UNIT = "file_unit"
LOCATOR_KINDS = frozenset(
    {LOCATOR_KIND_CHUNK, LOCATOR_KIND_PAGE, LOCATOR_KIND_REFERENCE_FILE, LOCATOR_KIND_FILE_UNIT}
)

USAGE_CITATION = "citation"
USAGE_FORMAL_EVIDENCE = "formal_evidence"
USAGE_DETERMINISTIC = "deterministic"
USAGES = frozenset({USAGE_CITATION, USAGE_FORMAL_EVIDENCE, USAGE_DETERMINISTIC})

RUNTIME_OWNER_CHAT = "chat"
RUNTIME_OWNER_GENERAL_PROMPT = "general_prompt"
RUNTIME_OWNER_TOOL_RUNTIME = "tool_runtime"
RUNTIME_OWNER_CLINICAL_GRAPH = "clinical_graph"
RUNTIME_OWNER_WORKFLOW = "workflow"
RUNTIME_OWNERS = frozenset(
    {
        RUNTIME_OWNER_CHAT,
        RUNTIME_OWNER_GENERAL_PROMPT,
        RUNTIME_OWNER_TOOL_RUNTIME,
        RUNTIME_OWNER_CLINICAL_GRAPH,
        RUNTIME_OWNER_WORKFLOW,
    }
)

from app.services.tool_runtime.kb_delivery import MAX_KB_CHUNK_CHARS
EXCERPT_MAX_CHARS = MAX_KB_CHUNK_CHARS

# Persisted source receipts are later used to authorize the stronger act of
# opening document bytes.  The projection stays display-compatible with old
# rows, but every newly minted receipt carries a server-only seal.  The domain
# and version are deliberately independent from JWT/cursor formats even though
# they derive key material from the same deployment-stable secret.
RECEIPT_SEAL_VERSION = "hmac-sha256:v1"
_RECEIPT_SEAL_DOMAIN = b"yxdp2:knowledge-source-receipt:hmac-sha256:v1\x00"
_RECEIPT_SEAL_HEX_CHARS = 64

ACCESS_STATUS_SUCCESS = "success"
ACCESS_STATUS_EMPTY = "empty"
ACCESS_STATUS_ERROR = "error"
ACCESS_STATUSES = frozenset({ACCESS_STATUS_SUCCESS, ACCESS_STATUS_EMPTY, ACCESS_STATUS_ERROR})

# Rejection reasons. Host-only: they belong to the trace, never to the display.
REJECT_MISSING_SOURCE_REF = "missing_source_ref"
REJECT_UNKNOWN_SOURCE_REF = "unknown_source_ref"
REJECT_CROSS_REGISTRY_SOURCE_REF = "cross_registry_source_ref"
REJECT_UNKNOWN_DOCUMENT_NAME = "unknown_document_name"
REJECT_AMBIGUOUS_DOCUMENT_NAME = "ambiguous_document_name"
REJECT_PAGE_NOT_SERVED = "page_not_served"

# The only key a model-authored citation object may contribute. Locators,
# excerpts and titles are host-owned and are read off the receipt.
_CLAIM_ALLOWED_KEYS = frozenset({"source_ref"})
_VISIBLE_CLAIM_ALLOWED_KEYS = frozenset({"document_name", "page_no"})

_SOURCE_REF_PREFIX = "src"
_SOURCE_REF_SEP = "-"

# Private adoption marker for non-streamed answers (general `prompt` runtime).
# The model writes `[[source:<ref>]]` inline; the host reads the refs, validates
# them against its own registry and deletes every marker before display. The
# marker is never part of the user-visible contract, so an unmatched or forged
# one is dropped exactly like a matched one — it can only ever cost a source.
_SOURCE_MARKER_RE = re.compile(r"\[\[\s*source\s*:\s*([^\]\r\n]{0,160}?)\s*\]\]", re.IGNORECASE)
_MARKER_LEFTOVER_SPACE_RE = re.compile(r"[ \t　]{2,}")
_MARKER_TRAILING_SPACE_RE = re.compile(r"[ \t　]+$", re.MULTILINE)


def _text(value: Any, *, max_chars: int = 400) -> str:
    collapsed = " ".join(str(value or "").split()).strip()
    return collapsed[:max_chars]


def _page_no(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        page = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return page if page > 0 else None


def _normalize_name(value: Any) -> str:
    """Fold a visible document title for host-side matching only."""
    return _text(value, max_chars=200).casefold()


def _receipt_seal_secret() -> bytes:
    secret = str(get_settings().jwt_secret or "").strip()
    if not secret:
        raise ValueError("host_receipt_seal_secret_unavailable")
    return secret.encode("utf-8")


def validate_delivery_snapshot(payload, run_id):
    body = {k:v for k,v in payload.items() if k != 'seal'}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode()
    expected = hmac.new(_receipt_seal_secret(), b'document-delivery/v1:' + raw, hashlib.sha256).hexdigest()
    if (body.get('schema_version') != 'document_delivery/v1' or body.get('run_id') != run_id
            or not hmac.compare_digest(str(payload.get('seal') or ''), expected)):
        raise ValueError('host_delivery_restore_invalid')
    return body


def _persisted_exact_scope(source: Mapping[str, Any]) -> dict[str, Any] | None:
    """Canonicalize only the typed scope fields persisted in the receipt."""
    tier = source.get("retrieval_tier")
    if tier == "canonical":
        return {
            "retrieval_tier": "canonical",
            "doc_id": source.get("document_id"),
            "active_parse_run_id": source.get("parse_run_id"),
            "active_projection_id": source.get("projection_id"),
        }
    if tier in {"approved_derived", "seed"}:
        return {
            "retrieval_tier": tier,
            "doc_id": source.get("document_id"),
            "lifecycle_identity": source.get("lifecycle_identity"),
            "lifecycle_hash": source.get("lifecycle_hash"),
        }
    if source.get("parse_run_id") is not None or source.get("projection_id") is not None:
        return {
            "retrieval_tier": "canonical",
            "doc_id": source.get("document_id"),
            "active_parse_run_id": source.get("parse_run_id"),
            "active_projection_id": source.get("projection_id"),
        }
    return None


def _receipt_seal_body(source: Mapping[str, Any]) -> bytes:
    """Serialize every persisted host-owned immutable field deterministically.

    ``document_name`` is sealed as the historical display value, but resolvers
    never treat it as the current title.  They hydrate the live name from the
    current KB document/file row after the seal and ACL checks succeed.
    """
    body = {
        "source_ref": source.get("source_ref"),
        "source_kind": source.get("source_kind"),
        "document_id": source.get("document_id"),
        "document_name": source.get("document_name"),
        "exact_evidence_scope": _persisted_exact_scope(source),
        "locator_kind": source.get("locator_kind"),
        "chunk_id": source.get("chunk_id"),
        "page_no": source.get("page_no"),
        "excerpt": source.get("excerpt"),
        "evidence_text_hash": source.get("evidence_text_hash"),
        "usage": source.get("usage"),
        "runtime_owner": source.get("runtime_owner"),
        "origin_run_id": source.get("origin_run_id"),
    }
    if 'delivery_window' in source:
        body['delivery_window'] = source['delivery_window']
    if 'sent_window' in source:
        body['sent_window'] = source['sent_window']
    if 'file_locator' in source:
        body['file_locator'] = source['file_locator']
    return json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def seal_persisted_source_receipt(source: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy carrying the current versioned server HMAC seal."""
    payload = dict(source)
    payload["receipt_seal_version"] = RECEIPT_SEAL_VERSION
    payload["receipt_seal"] = hmac.new(
        _receipt_seal_secret(),
        _RECEIPT_SEAL_DOMAIN + _receipt_seal_body(payload),
        hashlib.sha256,
    ).hexdigest()
    return payload


def verify_persisted_source_receipt_seal(source: Mapping[str, Any]) -> bool:
    """True only for a current, server-sealed receipt with unchanged fields."""
    if source.get("receipt_seal_version") != RECEIPT_SEAL_VERSION:
        return False
    provided = source.get("receipt_seal")
    if not isinstance(provided, str) or len(provided) != _RECEIPT_SEAL_HEX_CHARS:
        return False
    expected = hmac.new(
        _receipt_seal_secret(),
        _RECEIPT_SEAL_DOMAIN + _receipt_seal_body(source),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided, expected)


def valid_sent_window(source):
    window, sent, excerpt = (source.get(key) for key in ('delivery_window', 'sent_window', 'excerpt'))
    return bool(isinstance(window, list) and isinstance(sent, list) and len(window) == len(sent) == 2
        and all(type(value) is int for value in (*window, *sent))
        and 0 <= sent[0] <= window[0] < window[1] <= sent[1]
        and isinstance(excerpt, str) and len(excerpt) == window[1] - window[0])


def _file_locator(value, *, start, end, text):
    error = 'host_receipt_file_location_invalid'
    if not isinstance(value, Mapping) or set(value) != {
        'file_id', 'file_sha256', 'material_revision', 'parser_revision', 'unit_key',
        'ordinal', 'start', 'end', 'window_hash',
    }:
        raise ValueError(error)
    if (not all(isinstance(value[k], str) and 0 < len(value[k]) <= 200
            for k in ('file_id', 'parser_revision', 'unit_key'))
            or not all(isinstance(value[k], str) and re.fullmatch(r'[0-9a-f]{64}', value[k])
                for k in ('file_sha256', 'material_revision', 'window_hash'))
            or type(value['ordinal']) is not int or value['ordinal'] < 1
            or type(value['start']) is not int or type(value['end']) is not int
            or start != value['start'] or end != value['end']
            or value['window_hash'] != hashlib.sha256(text.encode()).hexdigest()):
        raise ValueError(error)
    return dict(value)


def _normalize_exact_evidence_scope(
    *,
    document_id: str,
    exact_evidence_scope: Mapping[str, Any] | ExactEvidenceScope | None,
    parse_run_id: Any,
    projection_id: Any,
) -> ExactEvidenceScope | None:
    """Validate the gateway's typed evidence identity without widening it.

    Gateway candidates already carry the exact scope that passed retrieval ACL
    and lifecycle validation. Receipt minters forward that object verbatim to
    this boundary; they must not reconstruct a canonical pair from unrelated
    hit fields. The legacy ``parse_run_id``/``projection_id`` parameters remain
    for non-gateway callers and are normalized to a canonical scope.
    """
    clean_parse_run_id = _text(parse_run_id, max_chars=200) or None
    clean_projection_id = _text(projection_id, max_chars=200) or None
    if (clean_parse_run_id is None) != (clean_projection_id is None):
        raise ValueError("host_receipt_projection_pair_required")

    if exact_evidence_scope is None:
        if clean_parse_run_id is None:
            return None
        return CanonicalDocumentScope(
            doc_id=document_id,
            active_parse_run_id=clean_parse_run_id,
            active_projection_id=clean_projection_id or "",
        )

    if clean_parse_run_id is not None or clean_projection_id is not None:
        raise ValueError("host_receipt_mixed_evidence_scope")

    if isinstance(
        exact_evidence_scope,
        (CanonicalDocumentScope, ApprovedDerivedScope, SeedScope),
    ):
        raw = {
            key: value
            for key, value in vars(exact_evidence_scope).items()
        }
    elif isinstance(exact_evidence_scope, Mapping):
        raw = dict(exact_evidence_scope)
    else:
        raise ValueError("host_receipt_exact_evidence_scope_invalid")

    tier = _text(raw.get("retrieval_tier"), max_chars=40).lower().replace("-", "_")
    scope_doc_id = _text(raw.get("doc_id"), max_chars=200)
    if not scope_doc_id or scope_doc_id != document_id:
        raise ValueError("host_receipt_scope_document_mismatch")

    if tier == "canonical":
        allowed = {
            "doc_id",
            "active_parse_run_id",
            "active_projection_id",
            "retrieval_tier",
        }
        if set(raw) != allowed:
            raise ValueError("host_receipt_canonical_scope_invalid")
        active_parse_run_id = _text(raw.get("active_parse_run_id"), max_chars=200)
        active_projection_id = _text(raw.get("active_projection_id"), max_chars=200)
        if not active_parse_run_id or not active_projection_id:
            raise ValueError("host_receipt_canonical_scope_invalid")
        return CanonicalDocumentScope(
            doc_id=document_id,
            active_parse_run_id=active_parse_run_id,
            active_projection_id=active_projection_id,
        )

    if tier in {"approved_derived", "seed"}:
        allowed = {
            "doc_id",
            "lifecycle_identity",
            "lifecycle_hash",
            "retrieval_tier",
        }
        if set(raw) != allowed:
            raise ValueError("host_receipt_lifecycle_scope_invalid")
        lifecycle_identity = _text(raw.get("lifecycle_identity"), max_chars=300)
        lifecycle_hash = _text(raw.get("lifecycle_hash"), max_chars=300)
        if not lifecycle_identity or not lifecycle_hash:
            raise ValueError("host_receipt_lifecycle_scope_invalid")
        scope_type = ApprovedDerivedScope if tier == "approved_derived" else SeedScope
        return scope_type(
            doc_id=document_id,
            lifecycle_identity=lifecycle_identity,
            lifecycle_hash=lifecycle_hash,
        )

    raise ValueError("host_receipt_evidence_tier_invalid")


@dataclass(frozen=True)
class SourceReceipt:
    """Proof that the host served this exact source+locator in this request/run."""

    source_ref: str
    registry_id: str
    document_id: str | None
    document_name: str
    locator_kind: str
    usage: str
    runtime_owner: str
    chunk_id: str | None = None
    page_no: int | None = None
    exact_evidence_scope: ExactEvidenceScope | None = None
    excerpt: str | None = None
    evidence_text_hash: str | None = None
    origin_run_id: str | None = None
    channel: str = ""
    delivery_window: tuple[int, int] | None = None
    file_locator: dict[str, Any] | None = None
    sent_window: tuple[int, int] | None = None

    @property
    def retrieval_tier(self) -> str | None:
        return (
            str(self.exact_evidence_scope.retrieval_tier)
            if self.exact_evidence_scope is not None
            else None
        )

    @property
    def parse_run_id(self) -> str | None:
        scope = self.exact_evidence_scope
        return (
            scope.active_parse_run_id
            if isinstance(scope, CanonicalDocumentScope)
            else None
        )

    @property
    def projection_id(self) -> str | None:
        scope = self.exact_evidence_scope
        return (
            scope.active_projection_id
            if isinstance(scope, CanonicalDocumentScope)
            else None
        )

    @property
    def lifecycle_identity(self) -> str | None:
        scope = self.exact_evidence_scope
        return (
            scope.lifecycle_identity
            if isinstance(scope, (ApprovedDerivedScope, SeedScope))
            else None
        )

    @property
    def lifecycle_hash(self) -> str | None:
        scope = self.exact_evidence_scope
        return (
            scope.lifecycle_hash
            if isinstance(scope, (ApprovedDerivedScope, SeedScope))
            else None
        )

    def to_public(self) -> dict[str, Any]:
        """The frozen display shape. Every value is host-owned."""
        payload = {
            "source_ref": self.source_ref,
            "source_kind": SOURCE_KIND_KB,
            "document_id": self.document_id,
            "document_name": self.document_name,
            "chunk_id": self.chunk_id,
            "page_no": self.page_no,
            "parse_run_id": self.parse_run_id,
            "projection_id": self.projection_id,
            "locator_kind": self.locator_kind,
            "excerpt": self.excerpt,
            "evidence_text_hash": self.evidence_text_hash,
            "usage": self.usage,
            "runtime_owner": self.runtime_owner,
            "origin_run_id": self.origin_run_id,
        }
        if self.exact_evidence_scope is not None:
            payload.update(
                {
                    "retrieval_tier": self.retrieval_tier,
                    "lifecycle_identity": self.lifecycle_identity,
                    "lifecycle_hash": self.lifecycle_hash,
                }
            )
        if self.delivery_window is not None:
            payload['delivery_window'] = list(self.delivery_window)
        if self.file_locator is not None:
            payload['file_locator'] = dict(self.file_locator)
        if self.sent_window is not None:
            payload['sent_window'] = list(self.sent_window)
        return seal_persisted_source_receipt(payload)


@dataclass(frozen=True)
class CitationClaim:
    """What the model asked to cite, stripped to the one host-checkable pointer."""

    source_ref: str = ""
    document_name: str = ""
    page_no: int | None = None
    ignored_model_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class CitationValidation:
    """Adopted receipts plus host-only diagnostics."""

    accepted: tuple[SourceReceipt, ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    ignored_model_fields: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.rejected


def _registry_synchronized(method):
    @wraps(method)
    def synchronized(self, *args, **kwargs):
        with self._registry_lock:
            return method(self, *args, **kwargs)
    return synchronized


class HostReceiptRegistry:
    """Request/run-local registry of everything the host served to the model.

    One registry per model turn. `registry_token` scopes every minted
    `source_ref`, so a ref minted by another request cannot resolve here even if
    the two registries minted the same ordinal.
    """

    def __init__(
        self,
        *,
        request_id: str,
        scope: str = SCOPE_SYSTEM_KB,
        run_id: str | None = None,
        registry_token: str | None = None,
    ) -> None:
        self.request_id = _text(request_id, max_chars=120)
        if not self.request_id:
            raise ValueError("host_receipt_registry_request_id_required")
        clean_scope = _text(scope, max_chars=40)
        if clean_scope not in KNOWLEDGE_GROUNDING_SCOPES:
            raise ValueError(f"unsupported_grounding_scope:{clean_scope or '<empty>'}")
        self.scope = clean_scope
        self.run_id = _text(run_id, max_chars=120) or None
        self.registry_token = _text(registry_token, max_chars=32) or uuid.uuid4().hex[:12]
        self._registry_lock = threading.RLock()
        self._receipts: dict[str, SourceReceipt] = {}
        self._aliases: dict[str, SourceReceipt] = {}
        self._identity_index: dict[tuple[Any, ...], str] = {}
        self._accesses: list[dict[str, Any]] = []
        self.windowed_delivery = False
        # Window state is shared by all bound-document readers and the actual
        # transport observer; legacy receipts retain their existing semantics.
        self.delivery_windows: dict[str, dict[str, Any]] = {}

    @property
    def registry_id(self) -> str:
        parts = [self.request_id]
        if self.run_id:
            parts.append(self.run_id)
        parts.append(self.registry_token)
        return ":".join(parts)

    # -- minting -----------------------------------------------------------

    @_registry_synchronized
    def mint(
        self,
        *,
        document_id: str | None,
        document_name: str,
        usage: str,
        runtime_owner: str,
        locator_kind: str = LOCATOR_KIND_CHUNK,
        chunk_id: Any = None,
        page_no: Any = None,
        parse_run_id: Any = None,
        projection_id: Any = None,
        exact_evidence_scope: Mapping[str, Any] | ExactEvidenceScope | None = None,
        excerpt: Any = None,
        evidence_text_hash: Any = None,
        origin_run_id: Any = None,
        channel: str = "",
        delivery_window: tuple[int, int] | None = None,
        file_locator: Mapping[str, Any] | None = None,
        window_role: str = 'reference',
    ) -> SourceReceipt:
        """Record one served source. Callers must pass host-owned values only.

        Idempotent on `(document_id, locator_kind, chunk_id, page_no)`: serving the
        same passage twice yields one receipt, so a `source_ref` identifies a
        served source rather than a retrieval hit.
        """
        clean_document_id = _text(document_id, max_chars=200) or None
        if not clean_document_id and locator_kind != LOCATOR_KIND_FILE_UNIT:
            raise ValueError("host_receipt_document_id_required")
        clean_name = _text(document_name, max_chars=200)
        if not clean_name:
            raise ValueError("host_receipt_document_name_required")

        clean_usage = _text(usage, max_chars=40)
        if clean_usage not in USAGES:
            raise ValueError(f"unsupported_usage:{clean_usage or '<empty>'}")
        clean_owner = _text(runtime_owner, max_chars=40)
        if clean_owner not in RUNTIME_OWNERS:
            raise ValueError(f"unsupported_runtime_owner:{clean_owner or '<empty>'}")
        clean_locator_kind = _text(locator_kind, max_chars=40)
        if clean_locator_kind not in LOCATOR_KINDS:
            raise ValueError(f"unsupported_locator_kind:{clean_locator_kind or '<empty>'}")

        clean_chunk_id = _text(chunk_id, max_chars=120) or None
        clean_page_no = _page_no(page_no)
        if delivery_window is not None:
            start, end = delivery_window
            if (type(start) is not int or type(end) is not int or not 0 <= start < end
                    or not isinstance(excerpt, str) or len(excerpt) != end - start
                    or window_role not in ('reference', 'object')):
                raise ValueError('host_receipt_window_invalid')
            clean_excerpt = excerpt
        else:
            clean_excerpt = _text(excerpt, max_chars=EXCERPT_MAX_CHARS) or None
        clean_evidence_text_hash = _text(evidence_text_hash, max_chars=200) or None
        clean_exact_scope = _normalize_exact_evidence_scope(
            document_id=clean_document_id,
            exact_evidence_scope=exact_evidence_scope,
            parse_run_id=parse_run_id,
            projection_id=projection_id,
        ) if clean_document_id else None

        if clean_locator_kind == LOCATOR_KIND_FILE_UNIT:
            if (any(value is not None for value in (clean_document_id, chunk_id, page_no, parse_run_id,
                    projection_id, exact_evidence_scope)) or window_role != 'object'
                    or not origin_run_id or origin_run_id != self.run_id or delivery_window is None):
                raise ValueError('host_receipt_file_location_invalid')
            file_locator = _file_locator(file_locator, start=start, end=end, text=clean_excerpt)
            if clean_evidence_text_hash != file_locator['window_hash']:
                raise ValueError('host_receipt_file_location_invalid')
        elif file_locator is not None:
            raise ValueError('host_receipt_file_location_invalid')

        if clean_locator_kind == LOCATOR_KIND_REFERENCE_FILE:
            # A reference file is a whole-document handle. It has no pinpoint, so
            # chunk/page/excerpt are nulled rather than invented.
            clean_chunk_id = None
            clean_page_no = None
            clean_excerpt = None
            clean_evidence_text_hash = None
        elif clean_locator_kind == LOCATOR_KIND_CHUNK and clean_chunk_id is None:
            raise ValueError("host_receipt_chunk_id_required")
        elif clean_locator_kind == LOCATOR_KIND_PAGE:
            if clean_page_no is None:
                raise ValueError("host_receipt_page_no_required")
            clean_chunk_id = None

        identity = (
            clean_document_id,
            clean_locator_kind,
            clean_chunk_id,
            clean_page_no,
            clean_exact_scope,
        )
        if delivery_window is not None:
            identity += (delivery_window, hashlib.sha256(clean_excerpt.encode()).hexdigest())
        if file_locator is not None:
            identity += (json.dumps(file_locator, sort_keys=True),)
        existing_ref = self._identity_index.get(identity)
        if existing_ref is not None:
            return self._receipts[existing_ref]

        source_ref = self._next_source_ref()
        receipt = SourceReceipt(
            source_ref=source_ref,
            registry_id=self.registry_id,
            document_id=clean_document_id,
            document_name=clean_name,
            locator_kind=clean_locator_kind,
            usage=clean_usage,
            runtime_owner=clean_owner,
            chunk_id=clean_chunk_id,
            page_no=clean_page_no,
            exact_evidence_scope=clean_exact_scope,
            excerpt=clean_excerpt,
            evidence_text_hash=clean_evidence_text_hash,
            origin_run_id=_text(origin_run_id, max_chars=120) or None,
            channel=_text(channel, max_chars=60),
            delivery_window=delivery_window,
            file_locator=file_locator,
        )
        self._receipts[source_ref] = receipt
        self._identity_index[identity] = source_ref
        if delivery_window is not None:
            self.prepare_window(source_ref, start=start, end=end, text=clean_excerpt,
                source={**receipt.to_public(), 'source_role':window_role,
                        'source_kind':'file_unit' if file_locator is not None else 'reference',
                        'channel':receipt.channel})
        return receipt

    @_registry_synchronized
    def prepare_window(self, source_ref, *, start, end, text, source):
        """Host-only staging; neither preparation nor tool return grants a citation."""
        if (type(start) is not int or type(end) is not int or not 0 <= start < end
                or not isinstance(text, str) or len(text) != end - start
                or source.get('general_run_id', source.get('origin_run_id')) != self.run_id):
            raise ValueError('host_delivery_window_invalid')
        window = dict(source_ref=source_ref, start=start, end=end, text=text,
            text_hash=hashlib.sha256(text.encode()).hexdigest(), source=dict(source),
            prepared=True, returned=False, actually_sent=False, sent_ranges=[])
        previous = self.delivery_windows.get(source_ref)
        if previous is not None:
            if any(previous[k] != window[k] for k in ('start','end','text_hash','source')):
                raise ValueError('host_delivery_window_identity_conflict')
            return previous
        self.delivery_windows[source_ref] = window
        return window

    @_registry_synchronized
    def return_window(self, source_ref):
        self.delivery_windows[source_ref]['returned'] = True

    @_registry_synchronized
    def send_window(self, source_ref, start, text):
        window = self.delivery_windows.get(source_ref)
        if not window or not window['returned'] or not isinstance(text, str) or not text:
            return False
        end = start + len(text)
        if not window['start'] <= start < end <= window['end']:
            return False
        if text != window['text'][start-window['start']:end-window['start']]:
            return False
        if [start,end] not in window['sent_ranges']:
            window['sent_ranges'].append([start,end])
        window['actually_sent'] = True
        return True

    def window_allows(self, source_ref, start, end):
        window = self.delivery_windows.get(source_ref)
        if not window or not window['actually_sent'] or not start < end:
            return False
        cursor = start
        for lo, hi in sorted(window['sent_ranges']):
            if lo <= cursor < hi:
                cursor = max(cursor, hi)
        return end <= cursor

    def resolve_window(self, source_ref, *, start=None, end=None, quote=None, role=None):
        """Resolve only sent bytes. The source owner still rechecks live authority."""
        window = self.delivery_windows.get(source_ref)
        if not window or not window['actually_sent']:
            return None, 'source_not_actually_sent'
        if role is not None and window['source'].get('source_role') != role:
            return None, 'source_role_mismatch'
        start = window['start'] if start is None else start
        end = window['end'] if end is None else end
        if type(start) is not int or type(end) is not int or not self.window_allows(source_ref, start, end):
            return None, 'source_range_not_actually_sent'
        text = window['text'][start-window['start']:end-window['start']]
        if quote is not None and quote not in text:
            return None, 'quote_not_literal_in_sent_range'
        return dict(window['source'], source_ref=source_ref, start=start, end=end,
                    excerpt=text, content_hash=hashlib.sha256(text.encode()).hexdigest(),
                    actually_sent=True), None

    def export_delivery_windows(self):
        # Full originals and exact sent intervals survive prompt compression.
        payload = dict(schema_version='document_delivery/v1', run_id=self.run_id,
                       windows=list(self.delivery_windows.values()))
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode()
        return dict(payload, seal=hmac.new(_receipt_seal_secret(), b'document-delivery/v1:' + raw,
                                         hashlib.sha256).hexdigest())

    @_registry_synchronized
    def restore_delivery_windows(self, payload):
        body = validate_delivery_snapshot(payload, self.run_id)
        from copy import deepcopy
        self.delivery_windows.update({w['source_ref']:deepcopy(w) for w in body['windows']})

    @_registry_synchronized
    def restore_public(self, payload: Mapping[str, Any]) -> SourceReceipt:
        """Restore one host-owned durable receipt without trusting model fields."""

        if not verify_persisted_source_receipt_seal(payload):
            raise ValueError("host_receipt_restore_seal_invalid")
        legacy_expected = frozenset(SourceReceipt(
            source_ref="x", registry_id="x", document_id="x", document_name="x",
            locator_kind=LOCATOR_KIND_CHUNK, usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME, chunk_id="x",
        ).to_public())
        typed_expected = legacy_expected | {
            "retrieval_tier", "lifecycle_identity", "lifecycle_hash",
        }
        window = payload.get('delivery_window')
        file_locator = payload.get('file_locator')
        sent = payload.get('sent_window')
        extra = {key for key in ('delivery_window', 'file_locator', 'sent_window') if payload.get(key) is not None}
        payload_keys = frozenset(payload) - extra
        if payload_keys not in {legacy_expected, typed_expected}:
            raise ValueError("host_receipt_restore_shape_invalid")
        if sent is not None and (payload.get('locator_kind') != LOCATOR_KIND_CHUNK
                                 or payload_keys != typed_expected or not valid_sent_window(payload)):
            raise ValueError("host_receipt_restore_window_invalid")
        exact_evidence_scope = _persisted_exact_scope(payload)
        if payload_keys == typed_expected and exact_evidence_scope is None:
            raise ValueError("host_receipt_restore_exact_scope_invalid")
        if payload_keys == legacy_expected and exact_evidence_scope is not None:
            raise ValueError("host_receipt_restore_mixed_scope")
        source_ref = _text(payload.get("source_ref"), max_chars=120)
        if not re.fullmatch(r"src[1-9][0-9]*-[A-Za-z0-9]{1,32}", source_ref):
            raise ValueError("host_receipt_restore_ref_invalid")
        probe = HostReceiptRegistry(request_id="restore-validation", scope=self.scope, run_id=self.run_id)
        normalized = probe.mint(
            document_id=str(payload.get("document_id") or ""),
            document_name=str(payload.get("document_name") or ""),
            usage=str(payload.get("usage") or ""),
            runtime_owner=str(payload.get("runtime_owner") or ""),
            locator_kind=str(payload.get("locator_kind") or ""),
            chunk_id=payload.get("chunk_id"), page_no=payload.get("page_no"),
            exact_evidence_scope=exact_evidence_scope,
            excerpt=payload.get("excerpt"), origin_run_id=payload.get("origin_run_id"),
            evidence_text_hash=payload.get("evidence_text_hash"),
            delivery_window=tuple(window) if window is not None else None,
            file_locator=file_locator,
            window_role='object' if file_locator is not None else 'reference',
        )
        identity = (
            normalized.document_id, normalized.locator_kind,
            normalized.chunk_id, normalized.page_no,
            normalized.exact_evidence_scope,
        )
        if normalized.delivery_window is not None:
            identity += (normalized.delivery_window, hashlib.sha256(normalized.excerpt.encode()).hexdigest())
        if normalized.file_locator is not None:
            identity += (json.dumps(normalized.file_locator, sort_keys=True),)
        if sent is not None:
            identity += (tuple(sent),)
        existing_ref = self._identity_index.get(identity)
        if existing_ref is not None:
            existing = self._receipts[existing_ref]
            if (
                existing.document_name != normalized.document_name
                or existing.usage != normalized.usage
                or existing.runtime_owner != normalized.runtime_owner
                or existing.excerpt != normalized.excerpt
                or existing.evidence_text_hash != normalized.evidence_text_hash
                or existing.origin_run_id != normalized.origin_run_id
            ):
                raise ValueError("host_receipt_restore_identity_conflict")
            if source_ref in self._receipts or source_ref in self._aliases:
                if self.get(source_ref) is not existing:
                    raise ValueError("host_receipt_restore_ref_conflict")
                return existing
            self._aliases[source_ref] = existing
            return existing
        if source_ref in self._receipts or source_ref in self._aliases:
            raise ValueError("host_receipt_restore_ref_conflict")
        receipt = SourceReceipt(
            source_ref=source_ref, registry_id=self.registry_id,
            document_id=normalized.document_id, document_name=normalized.document_name,
            locator_kind=normalized.locator_kind, usage=normalized.usage,
            runtime_owner=normalized.runtime_owner, chunk_id=normalized.chunk_id,
            page_no=normalized.page_no, excerpt=normalized.excerpt,
            exact_evidence_scope=normalized.exact_evidence_scope,
            evidence_text_hash=normalized.evidence_text_hash,
            origin_run_id=normalized.origin_run_id,
            delivery_window=normalized.delivery_window,
            file_locator=normalized.file_locator,
            sent_window=tuple(sent) if sent is not None else None,
        )
        self._receipts[source_ref] = receipt
        self._identity_index[identity] = source_ref
        return receipt

    def _next_source_ref(self) -> str:
        return f"{_SOURCE_REF_PREFIX}{len(self._receipts) + 1}{_SOURCE_REF_SEP}{self.registry_token}"

    @_registry_synchronized
    def record_access(self, *, channel: str, status: str, detail: str = "") -> dict[str, Any]:
        """Log one knowledge-access attempt. Host-only: feeds status + trace."""
        clean_status = _text(status, max_chars=20)
        if clean_status not in ACCESS_STATUSES:
            raise ValueError(f"unsupported_access_status:{clean_status or '<empty>'}")
        entry = {
            "channel": _text(channel, max_chars=60),
            "status": clean_status,
            "detail": _text(detail, max_chars=300),
        }
        self._accesses.append(entry)
        return entry

    # -- reads -------------------------------------------------------------

    @property
    def receipts(self) -> tuple[SourceReceipt, ...]:
        with self._registry_lock:
            return tuple(self._receipts.values())

    @property
    def accesses(self) -> tuple[dict[str, Any], ...]:
        with self._registry_lock:
            return tuple(dict(entry) for entry in self._accesses)

    def get(self, source_ref: Any) -> SourceReceipt | None:
        ref = _text(source_ref, max_chars=120)
        return self._receipts.get(ref) or self._aliases.get(ref)

    def is_foreign_ref(self, source_ref: Any) -> bool:
        """True when the ref is well-formed but minted by a *different* registry."""
        ref = _text(source_ref, max_chars=120)
        head, sep, token = ref.rpartition(_SOURCE_REF_SEP)
        return bool(sep) and head.startswith(_SOURCE_REF_PREFIX) and token != self.registry_token

    def find_by_document_name(
        self, document_name: Any, page_no: Any = None
    ) -> tuple[SourceReceipt | None, str]:
        """Resolve a *visible* citation (title + optional page) to a receipt.

        Generic chat asks the model for a human-readable citation, not for an
        opaque ref, so the host has to do the matching itself. A visible citation
        resolves only when it lands on **exactly one** served receipt:

        - Title the host never served, or an explicit page the host never served:
          no receipt. A cited page that was not served makes the whole citation
          unverifiable, so it is rejected rather than widened to a document-level
          source — widening would assert an adoption the model never wrote.
        - Title matching several served receipts (two documents sharing a title,
          or several passages of one document): no receipt. Picking one would make
          the host invent the pinpoint the model failed to give.

        Returns `(receipt, reason)`; `reason` is empty only when a receipt matched.
        """
        name = _normalize_name(document_name)
        if not name:
            return None, REJECT_UNKNOWN_DOCUMENT_NAME
        candidates = [
            receipt
            for receipt in self._receipts.values()
            if _normalize_name(receipt.document_name) == name
        ]
        if not candidates:
            return None, REJECT_UNKNOWN_DOCUMENT_NAME
        page = _page_no(page_no)
        if page is not None:
            candidates = [receipt for receipt in candidates if receipt.page_no == page]
            if not candidates:
                return None, REJECT_PAGE_NOT_SERVED
            if len(candidates) > 1:
                page_scope = {
                    (
                        receipt.document_id,
                        receipt.document_name,
                        receipt.exact_evidence_scope,
                        receipt.usage,
                        receipt.runtime_owner,
                        receipt.origin_run_id,
                    )
                    for receipt in candidates
                }
                if len(page_scope) == 1:
                    representative = candidates[0]
                    return self.mint(
                        document_id=representative.document_id,
                        document_name=representative.document_name,
                        usage=representative.usage,
                        runtime_owner=representative.runtime_owner,
                        locator_kind=LOCATOR_KIND_PAGE,
                        page_no=page,
                        exact_evidence_scope=representative.exact_evidence_scope,
                        origin_run_id=representative.origin_run_id,
                    ), ""
        if len(candidates) > 1:
            return None, REJECT_AMBIGUOUS_DOCUMENT_NAME
        (receipt,) = candidates
        return receipt, ""

    def access_counts(self) -> dict[str, int]:
        counts = {status: 0 for status in sorted(ACCESS_STATUSES)}
        for entry in self._accesses:
            counts[entry["status"]] += 1
        counts["attempts"] = len(self._accesses)
        return counts


def build_model_source_catalog(registry: HostReceiptRegistry) -> list[dict[str, Any]]:
    """What the model may see: the ref plus the visible locator. No host origin."""
    return [
        {
            "source_ref": receipt.source_ref,
            "document_name": receipt.document_name,
            "page_no": receipt.page_no,
            "locator_kind": receipt.locator_kind,
        }
        for receipt in registry.receipts
    ]


def parse_citation_claims(raw: Any) -> tuple[list[CitationClaim], list[str]]:
    """Read model-authored `source_ref` citations. Every other key is dropped."""
    claims: list[CitationClaim] = []
    ignored: set[str] = set()
    for item in _as_items(raw):
        if isinstance(item, str):
            claims.append(CitationClaim(source_ref=_text(item, max_chars=120)))
            continue
        if not isinstance(item, Mapping):
            continue
        dropped = tuple(
            sorted(str(key) for key in item.keys() if str(key) not in _CLAIM_ALLOWED_KEYS)
        )
        ignored.update(dropped)
        claims.append(
            CitationClaim(
                source_ref=_text(item.get("source_ref"), max_chars=120),
                ignored_model_fields=dropped,
            )
        )
    return claims, sorted(ignored)


def normalize_source_marker_syntax(text: str) -> str:
    """Normalize a receipt-shaped shorthand; admission still requires its receipt."""
    return re.sub(r'\[\[\s*(src[1-9][0-9]*(?:-[A-Za-z0-9]{1,32})?)\s*\]\]',
                  r'[[source:\1]]', text)


def extract_source_markers(text: Any) -> tuple[str, list[str]]:
    """Split a final answer into `(display_text, cited_refs)`.

    Every `[[source:<ref>]]` occurrence is removed from the text — including refs
    the host will end up rejecting — so no internal marker can reach a user, a
    stored answer or an export. Refs are returned in first-appearance order and
    deduplicated; validation against the run's registry happens separately.
    """
    raw = normalize_source_marker_syntax(text if isinstance(text, str) else ("" if text is None else str(text)))
    if "[[" not in raw:
        return raw, []

    refs: list[str] = []
    seen: set[str] = set()
    for match in _SOURCE_MARKER_RE.finditer(raw):
        ref = _text(match.group(1), max_chars=120)
        if ref and ref not in seen:
            seen.add(ref)
            refs.append(ref)

    stripped = _SOURCE_MARKER_RE.sub("", raw)
    # Deleting a marker leaves the whitespace that separated it from the
    # sentence; collapse it so the answer reads as if it was never marked.
    stripped = _MARKER_LEFTOVER_SPACE_RE.sub(" ", stripped)
    stripped = _MARKER_TRAILING_SPACE_RE.sub("", stripped)
    return stripped, refs


def parse_visible_citations(raw: Any) -> tuple[list[CitationClaim], list[str]]:
    """Read model-authored `document_name` (+ optional `page_no`) citations."""
    claims: list[CitationClaim] = []
    ignored: set[str] = set()
    for item in _as_items(raw):
        if isinstance(item, str):
            claims.append(CitationClaim(document_name=_text(item, max_chars=200)))
            continue
        if not isinstance(item, Mapping):
            continue
        dropped = tuple(
            sorted(str(key) for key in item.keys() if str(key) not in _VISIBLE_CLAIM_ALLOWED_KEYS)
        )
        ignored.update(dropped)
        claims.append(
            CitationClaim(
                document_name=_text(item.get("document_name"), max_chars=200),
                page_no=_page_no(item.get("page_no")),
                ignored_model_fields=dropped,
            )
        )
    return claims, sorted(ignored)


def _as_items(raw: Any) -> list[Any]:
    if isinstance(raw, Mapping):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return []


def validate_citation_claims(
    registry: HostReceiptRegistry,
    claims: Iterable[CitationClaim],
) -> CitationValidation:
    """Map claims onto receipts of `registry`. Unmatched claims are rejected.

    A claim carrying a `source_ref` resolves by ref; otherwise it resolves by
    visible document name. Either way the adopted value is the receipt itself.
    """
    accepted: list[SourceReceipt] = []
    accepted_refs: set[str] = set()
    rejected: list[dict[str, Any]] = []
    ignored: set[str] = set()

    for claim in claims or ():
        ignored.update(claim.ignored_model_fields)
        ref = _text(claim.source_ref, max_chars=120)
        if ref:
            receipt = registry.get(ref)
            if receipt is None:
                reason = (
                    REJECT_CROSS_REGISTRY_SOURCE_REF
                    if registry.is_foreign_ref(ref)
                    else REJECT_UNKNOWN_SOURCE_REF
                )
                rejected.append({"source_ref": ref, "reason": reason})
                continue
        elif claim.document_name:
            receipt, reason = registry.find_by_document_name(claim.document_name, claim.page_no)
            if receipt is None:
                # A visible citation is all-or-nothing: no partial adoption.
                rejected.append(
                    {
                        "document_name": claim.document_name,
                        "page_no": claim.page_no,
                        "reason": reason,
                    }
                )
                continue
        else:
            rejected.append({"source_ref": "", "reason": REJECT_MISSING_SOURCE_REF})
            continue

        if receipt.source_ref not in accepted_refs:
            accepted_refs.add(receipt.source_ref)
            accepted.append(receipt)

    return CitationValidation(
        accepted=tuple(accepted),
        rejected=tuple(rejected),
        ignored_model_fields=tuple(sorted(ignored)),
    )


def resolve_grounding_status(
    *,
    adopted_count: int,
    receipt_count: int,
    access_counts: Mapping[str, int],
) -> str:
    """See the module docstring for what each status asserts."""
    if adopted_count > 0:
        return STATUS_USED
    if int(access_counts.get(ACCESS_STATUS_ERROR) or 0) > 0:
        return STATUS_ERROR
    if int(access_counts.get("attempts") or 0) > 0 and receipt_count == 0:
        return STATUS_UNAVAILABLE
    return STATUS_NOT_USED


def _grounding_receipt(receipt: SourceReceipt, *, usage: str | None = None) -> dict[str, Any]:
    # Delivery/restore keeps the full receipt. The frozen display schema has no
    # transport window; seal the final display body after removing that field.
    public = receipt.to_public()
    if receipt.file_locator is None:
        public.pop('delivery_window', None)
    if usage is not None:
        public['usage'] = usage
    return seal_persisted_source_receipt(public)


def project_knowledge_grounding(
    registry: HostReceiptRegistry,
    validation: CitationValidation | None = None,
) -> dict[str, Any]:
    """Build the public `knowledge_grounding` payload from adopted receipts only.

    Exactly three keys: `status`, `scope`, `sources`. Diagnostics stay in
    `build_grounding_trace`. When nothing was adopted, `sources` is empty even if
    the registry holds receipts — the display states adoption, not retrieval.
    """
    result = validation or CitationValidation()
    return {
        "status": resolve_grounding_status(
            adopted_count=len(result.accepted),
            receipt_count=len(registry.receipts),
            access_counts=registry.access_counts(),
        ),
        "scope": registry.scope,
        "sources": [_grounding_receipt(receipt) for receipt in result.accepted],
    }


def project_receipt_refs_with_usage(
    registry: HostReceiptRegistry,
    source_refs: Iterable[Any],
    *,
    usage: str,
    base: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project already-host-verified receipts under a forced `usage`.

    For adoption paths that are not model citations — e.g. structured Evidence
    Tokens the final result really referenced — the host already knows which
    served passages were used. It hands their `source_ref`s here; identity is
    still read off the receipt, never off the caller's payload, so a ref that
    does not resolve in *this* registry (unknown, or minted by another run)
    contributes nothing.

    `base` is an existing projection (typically the marker/citation pass of the
    same turn). Its sources are carried over in order, and a `source_ref` that
    appears in both stays **one** entry: the one this pass re-projects, so its
    `usage` becomes the forced one. That is deliberate — a source the host can
    prove the validated structured result referenced is more strongly grounded
    than the same source merely marked in prose, and the display must state the
    stronger fact rather than duplicate the source under two usages. Base sources
    this pass does not touch keep their own usage verbatim.
    """
    clean_usage = _text(usage, max_chars=40)
    if clean_usage not in USAGES:
        raise ValueError(f"unsupported_usage:{clean_usage or '<empty>'}")

    sources: list[dict[str, Any]] = []
    position_by_ref: dict[str, int] = {}
    for entry in (base or {}).get("sources") or ():
        if not isinstance(entry, Mapping):
            continue
        ref = str(entry.get("source_ref") or "")
        if ref:
            position_by_ref.setdefault(ref, len(sources))
        sources.append(dict(entry))

    for raw_ref in source_refs or ():
        receipt = registry.get(raw_ref)
        if receipt is None:
            continue
        public = _grounding_receipt(receipt, usage=clean_usage)
        position = position_by_ref.get(receipt.source_ref)
        if position is not None:
            # Same served source, stronger evidence of adoption: overwrite in
            # place so the entry keeps its display order and stays unique.
            sources[position] = public
            continue
        position_by_ref[receipt.source_ref] = len(sources)
        sources.append(public)

    return {
        "status": resolve_grounding_status(
            adopted_count=len(sources),
            receipt_count=len(registry.receipts),
            access_counts=registry.access_counts(),
        ),
        "scope": registry.scope,
        "sources": sources,
    }


def build_grounding_trace(
    registry: HostReceiptRegistry,
    validation: CitationValidation | None = None,
) -> dict[str, Any]:
    """Host-only diagnostics. Never merge this into the display projection."""
    result = validation or CitationValidation()
    counts = registry.access_counts()
    return {
        "registry_id": registry.registry_id,
        "scope": registry.scope,
        "served_source_count": len(registry.receipts),
        "adopted_source_count": len(result.accepted),
        "rejected_citations": [dict(item) for item in result.rejected],
        "ignored_model_fields": list(result.ignored_model_fields),
        "access": {
            "attempts": counts["attempts"],
            "success": counts[ACCESS_STATUS_SUCCESS],
            "empty": counts[ACCESS_STATUS_EMPTY],
            "error": counts[ACCESS_STATUS_ERROR],
            "channels": sorted({entry["channel"] for entry in registry.accesses if entry["channel"]}),
        },
    }


def project_model_citations(
    registry: HostReceiptRegistry,
    raw_citations: Any,
) -> dict[str, Any]:
    """One-call path: model `source_ref` output → display projection."""
    claims, _ = parse_citation_claims(raw_citations)
    return project_knowledge_grounding(registry, validate_citation_claims(registry, claims))


def project_visible_citations(
    registry: HostReceiptRegistry,
    raw_citations: Any,
) -> dict[str, Any]:
    """One-call path for generic chat: visible title/page output → projection."""
    claims, _ = parse_visible_citations(raw_citations)
    return project_knowledge_grounding(registry, validate_citation_claims(registry, claims))


def project_marker_citations(
    registry: HostReceiptRegistry,
    text: Any,
    *, allowed_source_refs: set[str] | None = None,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """One-call marker path: final text → (display text, projection, host trace).

    Used by non-streamed runtimes, where the whole answer is available before
    anything is shown, so markers can be validated and erased in one pass.
    """
    display_text, refs = extract_source_markers(text)
    claims, _ = parse_citation_claims(refs)
    validation = validate_citation_claims(registry, claims)
    if allowed_source_refs is not None:
        withheld = [r for r in validation.accepted if r.source_ref not in allowed_source_refs]
        validation = CitationValidation(
            accepted=tuple(r for r in validation.accepted if r.source_ref in allowed_source_refs),
            rejected=(*validation.rejected, *(dict(source_ref=r.source_ref, reason='source_not_actually_sent') for r in withheld)),
            ignored_model_fields=validation.ignored_model_fields)
    return (
        display_text,
        project_knowledge_grounding(registry, validation),
        build_grounding_trace(registry, validation),
    )


def project_clinical_evidence_grounding(
    findings: Iterable[Any],
    *,
    run_id: Any = None,
) -> dict[str, Any]:
    """One-call path for the clinical review detail: persisted evidence → display.

    The clinical graph has no model citation step to read back. A finding's final
    persisted evidence collection *is* the adopted set — the graph's own evidence
    binding/validation already decided it — so this path mints a receipt per
    admissible KB evidence row and projects all of them. Identity, locator and
    excerpt come only from host-persisted columns; nothing here reads a model
    string, and no gate, status or query is consulted or changed.

    A row is admissible only when it passes the graph's shared validity check, is
    KB-scoped, names a document (`source_id` + `doc_title`) and carries a locator
    a reader can open: a chunk id (`source_chunk_id`, else `kb_chunk_id`),
    otherwise a page number. Case/table evidence, cross-domain rows and rows whose
    locator cannot be resolved contribute nothing — an unopenable row is not a
    knowledge source.

    Read-only: the supplied findings and evidence rows are never mutated. Returns
    the frozen three-key payload; `sources` is empty when nothing is admissible.
    """
    clean_run_id = _text(run_id, max_chars=120)
    registry = HostReceiptRegistry(
        request_id=clean_run_id or "clinical_review",
        scope=SCOPE_CASE_AND_SKILL_KB,
        run_id=clean_run_id or None,
    )
    for finding in findings or ():
        if not isinstance(finding, Mapping):
            continue
        for row in finding.get("evidence") or ():
            if not isinstance(row, Mapping):
                continue
            # Copy before inspecting: the shared checks take a plain dict, and the
            # caller's persisted rows must come back out untouched.
            item = dict(row)
            if not is_valid_evidence_item(item):
                continue
            if normalize_evidence_source_scope(item) != "kb":
                continue
            document_id = _text(item.get("source_id"), max_chars=200)
            document_name = _text(item.get("doc_title"), max_chars=200)
            if not document_id or not document_name:
                continue
            chunk_id = _text(item.get("source_chunk_id"), max_chars=120) or _text(
                item.get("kb_chunk_id"), max_chars=120
            )
            page_no = _page_no(item.get("page_no"))
            parse_run_id = _text(
                item.get("source_parse_run_id") or item.get("parse_run_id"),
                max_chars=200,
            )
            projection_id = _text(
                item.get("source_projection_id") or item.get("projection_id"),
                max_chars=200,
            )
            if not parse_run_id or not projection_id:
                continue
            if chunk_id:
                locator_kind = LOCATOR_KIND_CHUNK
            elif page_no is not None:
                locator_kind = LOCATOR_KIND_PAGE
            else:
                continue
            registry.mint(
                document_id=document_id,
                document_name=document_name,
                usage=USAGE_FORMAL_EVIDENCE,
                runtime_owner=RUNTIME_OWNER_CLINICAL_GRAPH,
                locator_kind=locator_kind,
                chunk_id=chunk_id or None,
                page_no=page_no,
                parse_run_id=parse_run_id,
                projection_id=projection_id,
                excerpt=item.get("quote_text"),
                evidence_text_hash=item.get("evidence_text_hash") or item.get("text_hash"),
                origin_run_id=clean_run_id or None,
                channel="clinical_evidence",
            )
    # Every minted receipt is adopted here, and identity is still read off the
    # receipt — so the same passage cited by two findings stays one source.
    return project_receipt_refs_with_usage(
        registry,
        [receipt.source_ref for receipt in registry.receipts],
        usage=USAGE_FORMAL_EVIDENCE,
    )
