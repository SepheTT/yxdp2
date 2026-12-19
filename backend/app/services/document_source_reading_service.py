"""Bound Query/Find/Open primitives for controlled document-source reading.

The service keeps navigation text and publishable evidence separate. Query may
return already-complete canonical children. Find only returns bounded previews
and opaque Open references. Open re-resolves authorization and the active
document version, then returns complete canonical children or fails closed.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Any, Callable

from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.services.document_find_text import find_source_span, layout_find_key


READING_CONTRACT_VERSION = "document-source-reading/v1"
BOUNDED_READING_CONTRACT_VERSION = "document-source-reading/v2"
QUERY_RECEIPT_VERSION = "document_retrieval_receipt/v1"
OPEN_REF_VERSION = "document-source-open-ref/v1"
BROWSE_CURSOR_VERSION = "document-source-browse-cursor/v1"
ANCHOR_CURSOR_VERSION = "document-source-anchor-window/v1"
MAX_QUERY_UNITS = 5
MAX_FIND_UNITS = 8
MAX_OPEN_UNITS = 4
MAX_FIND_KEYWORD_BYTES = 256
MAX_QUERY_BYTES = 12_000
MAX_FIND_PREVIEW_BYTES = 4_000
MAX_OPEN_BYTES = 12_000
MAX_BROWSE_UNITS = 8
MAX_BROWSE_BYTES = 12_000
MAX_SMALL_DOCUMENT_UNITS = 8
MAX_SMALL_DOCUMENT_BYTES = 24_000
BROWSE_PAGE_UNITS = 9  # browse_canonical_children never returns more per call
MAX_TURN_BYTES = 24_000
MAX_READING_ACTIONS = 3
PER_FIND_PREVIEW_BYTES = 768


class DocumentSourceReadingError(ValueError):
    """Stable fail-closed reading error with a non-semantic reason code."""

    def __init__(self, code: str):
        self.code = str(code or "reading_failed")
        super().__init__(self.code)


@dataclass
class ReadingBudget:
    """Host-owned byte/action budget for one answer turn."""

    max_total_bytes: int = MAX_TURN_BYTES
    max_actions: int = MAX_READING_ACTIONS
    consumed_bytes: int = 0
    action_count: int = 0

    @property
    def remaining_bytes(self) -> int:
        return max(0, int(self.max_total_bytes) - int(self.consumed_bytes))

    def begin(self) -> None:
        if self.action_count >= self.max_actions:
            raise DocumentSourceReadingError("reading_action_budget_exhausted")
        self.action_count += 1

    def consume(self, byte_count: int, *, per_call_remaining: int) -> int:
        amount = max(0, int(byte_count))
        if amount > per_call_remaining or amount > self.remaining_bytes:
            raise DocumentSourceReadingError("reading_text_budget_exhausted")
        self.consumed_bytes += amount
        return per_call_remaining - amount


def _hash_payload(value: Any) -> str:
    serialized = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(serialized).hexdigest()


def _text_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _byte_len(value: Any) -> int:
    return len(str(value or "").encode("utf-8"))


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return list(parsed) if isinstance(parsed, list) else []


def _utf8_prefix(value: str, limit: int) -> tuple[str, bool]:
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value, False
    return raw[: max(0, int(limit))].decode("utf-8", errors="ignore"), True


def _expected_scope(context: dict[str, Any]) -> dict[str, str]:
    return {
        "doc_id": str(context.get("source_document_id") or ""),
        "active_parse_run_id": str(context.get("parse_run_id") or ""),
        "active_projection_id": str(context.get("retrieval_projection_id") or ""),
        "retrieval_tier": "canonical",
    }


def _authorization_session_id(authorization_context: Any) -> str:
    session_id = str(getattr(authorization_context, "session_id", "") or "")
    if str(getattr(authorization_context, "kind", "") or "") != "agent_run":
        return session_id
    return ":".join(
        (
            "agent_run",
            str(getattr(authorization_context, "persisted_run_id", "") or ""),
            str(getattr(authorization_context, "attempt_id", "") or ""),
            str(getattr(authorization_context, "invocation_id", "") or ""),
            session_id,
        )
    )


def authorization_run_binding_id(authorization_context: Any) -> str:
    """Stable authorization identity for refs that survive tool invocations."""

    session_id = str(getattr(authorization_context, "session_id", "") or "")
    if str(getattr(authorization_context, "kind", "") or "") != "agent_run":
        return session_id
    return ":".join(
        (
            "agent_run",
            str(getattr(authorization_context, "persisted_run_id", "") or ""),
            str(getattr(authorization_context, "attempt_id", "") or ""),
            session_id,
        )
    )


def _browse_cursor_payload(
    *,
    context: dict[str, Any],
    exact: Any,
    authorization_binding_id: str,
    after_chunk_order: int,
) -> dict[str, Any]:
    return {
        "schema_version": BROWSE_CURSOR_VERSION,
        "authorization_binding_id": str(authorization_binding_id or ""),
        "exact_evidence_scope": asdict(exact),
        "source_file_id": str(context.get("source_file_id") or ""),
        "source_file_sha256": str(context.get("source_file_sha256") or ""),
        "document_ir_hash": str(context.get("document_ir_hash") or ""),
        "after_chunk_order": int(after_chunk_order),
    }


def issue_browse_start(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    authorization_binding_id: str,
    resolve_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Issue an opaque start cursor without reading or prefetching any unit."""

    _resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    expected_binding = authorization_run_binding_id(authorization_context)
    if not expected_binding or authorization_binding_id != expected_binding:
        raise DocumentSourceReadingError("browse_cursor_authorization_invalid")
    payload = _browse_cursor_payload(
        context=context,
        exact=exact,
        authorization_binding_id=authorization_binding_id,
        after_chunk_order=-1,
    )
    return {
        "cursor_ref": _hash_payload(payload),
        "evidence_role": "navigation_only",
        "complete_unit": False,
        "_host_identity": payload,
    }


def read_bound_projection_availability(
    conn: Any, *, context: dict[str, Any], authorization_context: Any,
    resolve_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Navigation facts from the authorized *exact* projection, not evidence.

    Never re-resolve a pinned version as the latest, or mistake excluded pages
    for proof that a question has no answer.
    """
    from app.core.database import fetch_one, loads_json
    from app.services.document_table_page_safety_service import (
        validate_table_page_safety_receipt,
    )
    _resolve_bound_canonical_scope(conn, context=context, authorization_context=authorization_context, resolve_fn=resolve_fn)
    scope = _expected_scope(context)
    row = fetch_one(conn, """SELECT stats_json FROM document_retrieval_projections
        WHERE source_document_id=%s AND parse_run_id=%s AND projection_id=%s AND status='active'""",
        (scope['doc_id'], scope['active_parse_run_id'], scope['active_projection_id']))
    if not row:
        raise DocumentSourceReadingError('reading_projection_availability_unknown')
    stats = row.get('stats_json')
    stats = stats if isinstance(stats, dict) else loads_json(stats, {})
    receipt = (stats or {}).get('table_page_safety')
    if receipt is not None:
        try:
            validate_table_page_safety_receipt(receipt)
            if stats.get('table_page_safety_hash') != receipt['receipt_hash']:
                raise ValueError('projection receipt mismatch')
        except ValueError as exc:
            raise DocumentSourceReadingError('reading_projection_availability_invalid') from exc
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    ocr_pages = (stats or {}).get(EXCLUDED_PAGES) or []
    return {
        'schema_version': 'bound-projection-availability/v1',
        **scope,
        'evidence_role': 'availability_only',
        'excluded_page_numbers': sorted(set((receipt or {}).get('excluded_page_numbers', [])) | set(ocr_pages)),
        **({EXCLUDED_PAGES: ocr_pages} if ocr_pages else {}),
        'reason_codes': list(receipt['reason_codes']) if receipt else [],
        'receipt_hash': receipt['receipt_hash'] if receipt else None,
        'projected_unit_count': int(stats.get('chunk_count') or 0),
        'excluded_unit_count': int(stats.get('excluded_unit_count') or 0),
        'unresolved_projected_unit_count': int(stats.get('unresolved_chunk_count') or 0),
        'whole_source_coverage_proven': False,
        'confirmed_table_ids': [entry['table_id'] for entry in (receipt or {}).get('confirmed_tables', [])],
        'verified_prose_page_numbers': sorted({entry['page_no'] for entry in (receipt or {}).get('verified_prose', [])}),
        'instruction': ('On isolated pages only explicitly image-confirmed tables and verified prose are readable. Other excluded content remains unavailable; this does not prove full page or source coverage.' if (receipt or {}).get('confirmed_tables') else 'Failed table content remains excluded; only independently verified prose explicitly retained in this projection is readable. This does not establish full page or table coverage.' if (receipt or {}).get('verified_prose') else 'Excluded pages are absent from this fixed retrieval projection. Find/Read cannot recover them in this session. This is not proof of absence in the document; do not repeatedly search to bypass the exclusion. No excluded pages does not prove task completeness.'),
    }


def query_scope_resolver(conn: Any, contexts: list[dict[str, Any]], authorization_context: Any):
    """One fresh ACL/version snapshot per Query stage; consumers check their pins.

    This cache never survives a tool call and never replaces publication revalidation.
    """
    from app.services.document_retrieval_gateway import RequestedScope, resolve_retrieval_scope
    resolved = None

    def resolve(current_conn, current_auth, requested_scope):
        nonlocal resolved
        if current_conn is not conn or current_auth != authorization_context:
            raise DocumentSourceReadingError("reading_authorization_scope_invalid")
        if resolved is None:
            resolved = resolve_retrieval_scope(conn, authorization_context, RequestedScope(
                requested_doc_ids=tuple(str(item.get("source_document_id") or "") for item in contexts)))
        return resolved

    return resolve


def _resolve_bound_canonical_scope(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    resolve_fn: Callable[..., Any] | None = None,
    cited_version: bool = False,
) -> tuple[Any, Any]:
    if resolve_fn is None:
        from app.services.document_retrieval_gateway import (
            RequestedScope,
            resolve_retrieval_scope,
        )

        resolve_fn = resolve_retrieval_scope
        requested_scope = RequestedScope(
            requested_doc_ids=(str(context.get("source_document_id") or ""),),
        )
    else:
        requested_scope = {
            "requested_doc_ids": (str(context.get("source_document_id") or ""),),
        }
    try:
        resolved = resolve_fn(conn, authorization_context, requested_scope)
    except (DocumentSourceReadingError, RetrievalDeadlineExceeded):
        raise
    except Exception as exc:
        raise DocumentSourceReadingError("reading_scope_resolution_failed") from exc
    expected = _expected_scope(context)
    denied = {
        str(item or "") for item in getattr(resolved, "denied_requested_ids", ())
    }
    if expected["doc_id"] in denied:
        raise DocumentSourceReadingError("reading_permission_denied")
    matches = [
        item
        for item in getattr(resolved, "canonical_scopes", ())
        if str(getattr(item, "doc_id", "") or "") == expected["doc_id"]
    ]
    if len(matches) != 1:
        raise DocumentSourceReadingError("reading_source_unavailable")
    exact = matches[0]
    if asdict(exact) != expected:
        from app.services.document_version_scope_service import CanonicalDocumentScope, was_live_projection
        # Showing an earlier answer's source: the version it cited, if a rebuild
        # superseded a live version. Answering always requires the current one.
        if not (cited_version and was_live_projection(conn, expected["doc_id"], expected["active_parse_run_id"],
                                                      expected["active_projection_id"])):
            raise DocumentSourceReadingError("reading_version_changed")
        exact = CanonicalDocumentScope(**expected)
    try:
        current_title = str(resolved.authoritative_doc_title(expected["doc_id"]) or "")
    except Exception as exc:
        raise DocumentSourceReadingError("reading_source_identity_invalid") from exc
    if not current_title or current_title != str(context.get("document_title") or ""):
        raise DocumentSourceReadingError("reading_source_identity_changed")
    scope_hash = str(getattr(resolved, "authorization_scope_hash", "") or "")
    if not scope_hash:
        raise DocumentSourceReadingError("reading_authorization_scope_invalid")
    return resolved, exact


def _validate_query_receipt(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    retrieval_meta: dict[str, Any],
    context: dict[str, Any],
    accepted_retrieval_statuses: set[str] | None = None,
) -> None:
    receipt = retrieval_meta.get("retrieval_receipt")
    if not isinstance(receipt, dict):
        raise DocumentSourceReadingError("query_receipt_missing")
    scope_hash = str(retrieval_meta.get("authorization_scope_hash") or "")
    payload = {key: value for key, value in receipt.items() if key != "receipt_hash"}
    if receipt.get("contract_version") != QUERY_RECEIPT_VERSION:
        raise DocumentSourceReadingError("query_receipt_contract_invalid")
    if (
        not scope_hash
        or str(receipt.get("authorization_scope_hash") or "") != scope_hash
    ):
        raise DocumentSourceReadingError("query_receipt_authorization_scope_invalid")
    expected_query_hash = _hash_payload(str(question or ""))
    actual_query_hash = str(receipt.get("query_hash") or "")
    if actual_query_hash != expected_query_hash:
        raise DocumentSourceReadingError("query_receipt_query_hash_invalid")
    if str(receipt.get("receipt_hash") or "") != _hash_payload(payload):
        raise DocumentSourceReadingError("query_receipt_hash_invalid")
    accepted_statuses = accepted_retrieval_statuses or {"complete"}
    receipt_status = str(receipt.get("retrieval_status") or "")
    if (
        receipt_status not in accepted_statuses
        or str(retrieval_meta.get("retrieval_status") or "") != receipt_status
    ):
        raise DocumentSourceReadingError("query_receipt_status_invalid")
    ids = receipt.get("candidate_ids")
    scope_hashes = receipt.get("candidate_scope_hashes")
    if (
        not isinstance(ids, list)
        or not isinstance(scope_hashes, list)
        or len(ids) != len(scope_hashes)
    ):
        raise DocumentSourceReadingError("query_receipt_candidate_index_invalid")
    receipt_index: dict[str, str] = {}
    for raw_id, raw_hash in zip(ids, scope_hashes):
        chunk_id = str(raw_id or "")
        evidence_scope_hash = str(raw_hash or "")
        if not chunk_id or not evidence_scope_hash:
            raise DocumentSourceReadingError("query_receipt_candidate_index_invalid")
        if chunk_id in receipt_index and receipt_index[chunk_id] != evidence_scope_hash:
            raise DocumentSourceReadingError("query_receipt_candidate_index_invalid")
        receipt_index[chunk_id] = evidence_scope_hash
    expected = _expected_scope(context)
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise DocumentSourceReadingError("query_candidate_invalid")
        chunk_id = str(candidate.get("chunk_id") or "")
        exact_scope = candidate.get("exact_evidence_scope")
        if (
            not chunk_id
            or exact_scope != expected
            or receipt_index.get(chunk_id) != _hash_payload(exact_scope)
        ):
            raise DocumentSourceReadingError("query_receipt_coverage_invalid")


def _verified_caption_navigation(conn, *, context, exact, row, next_row):
    """Recognize redundant table metadata inside this already-authorized window.

    No evidence type, citation, cursor or extra scan is granted. Only a complete
    IR-bound caption immediately before a hydrated row of the same table may be
    crossed. Actual row delivery still performs the normal structural checks.
    """
    source_ref = row.get("source_ref") or {}
    if isinstance(source_ref, str):
        try:
            source_ref = json.loads(source_ref)
        except (ValueError, TypeError):
            return None
    if (not isinstance(source_ref, dict) or source_ref.get("unit_kind") != "table_caption"
            or source_ref.get("serialized_evidence_kind") != "table_caption/v1"
            or not next_row or not _medical_evidence_contract_v2(context)):
        return None
    expected = {"doc_id": exact.doc_id, "parse_run_id": exact.active_parse_run_id,
                "projection_id": exact.active_projection_id}
    if any(item.get(k) != v for item in (row, next_row) for k, v in expected.items()):
        return None
    table_id = source_ref.get("table_id")
    structural = next_row.get("structural_ref") or {}
    if (not table_id or next_row.get("source_unit_type") != "table_row"
            or structural.get("unit_kind") != "table_row" or structural.get("table_id") != table_id
            or structural.get("structure_hydration_status") != "exact"):
        return None
    from app.services.document_ir_repository_service import load_document_ir_view, DocumentIrRepositoryError
    from app.services.document_retrieval_projection_service import _compact
    try:
        ir = load_document_ir_view(conn, exact.active_parse_run_id)["document_ir"]
    except DocumentIrRepositoryError:
        return None
    if (not context.get("source_file_sha256") or not context.get("document_ir_hash")
            or ir.get("source_file_sha256") != context["source_file_sha256"]
            or ir.get("ir_hash") != context["document_ir_hash"]
            or ir.get("parse_run_id") != exact.active_parse_run_id):
        return None
    table = next((t for t in ir.get("tables", []) if t.get("table_id") == table_id), None)
    index = source_ref.get("caption_index")
    if not table or type(index) is not int or not 0 < index <= len(table.get("caption") or []):
        return None
    text = "表题：" + _compact(table["caption"][index - 1])
    if (not table.get("structure_html_hash")
            or source_ref.get("paired_structure_hash") != table["structure_html_hash"]
            or row.get("page_no") != table.get("page_no")
            or row.get("evidence_text") != text or row.get("evidence_text_hash") != _text_hash(text)
            or source_ref.get("source_unit_id") != row.get("source_unit_id")
            or source_ref.get("window_count") != 1 or source_ref.get("window_index") != 1
            or source_ref.get("char_start") != 0 or source_ref.get("char_end") != len(text)):
        return None
    return {**expected, "chunk_id": row["kb_chunk_id"], "source_unit_id": row["source_unit_id"],
            "evidence_text_hash": row["evidence_text_hash"], "table_id": table_id,
            "following_row_chunk_id": next_row["kb_chunk_id"], "role": "navigation_only"}


def needs_following_content(unit: dict[str, Any], next_unit: dict[str, Any] | None = None) -> bool:
    text = str(unit.get("text") or "").strip()
    if not text or unit.get("source_type") not in {"paragraph", "heading"}:
        return False
    if unit.get("source_type") == "heading" or re.fullmatch(r"【[^】]+】", text) or text.endswith((":", "：")):
        return True
    if sentence_complete(text) or not next_unit or next_unit.get('source_type') != 'paragraph':
        return False
    if any(unit.get(k) != next_unit.get(k) for k in ('doc_id', 'parse_run_id', 'projection_id')):
        return False
    if (unit.get('source_identity') or {}).get('section_path_json') != (next_unit.get('source_identity') or {}).get('section_path_json'):
        return False
    # The immediate canonical successor proves a page boundary or another
    # window of the same source block. Missing punctuation alone proves neither.
    return bool(next_unit.get('page_no', 0) > unit.get('page_no', 0)
        or unit.get('source_unit_id') and unit['source_unit_id'] == next_unit.get('source_unit_id'))


def _within_section(unit: dict[str, Any], anchor: dict[str, Any]) -> bool:
    """A following unit still belongs to the anchor's section, including its
    sub-sections ("孕妇及哺乳期妇女用药 › 风险总结："); a new heading at the
    anchor's own level or above ends it. An unsectioned anchor keeps the
    original rule: same (empty) path and no heading."""
    path = list(anchor["source_identity"].get("section_path_json") or [])
    unit_path = list(unit["source_identity"].get("section_path_json") or [])
    if not path:
        return unit["source_type"] != "heading" and not unit_path
    return unit_path[:len(path)] == path and (unit["source_type"] != "heading" or len(unit_path) > len(path))


def sentence_complete(text: str) -> bool:
    return bool(re.search(r"[。！？.!?；;][\s\"'”’）)\]]*$", text))


def prepare_query_read(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    retrieval_meta: dict[str, Any],
    context: dict[str, Any],
    budget: ReadingBudget,
    supported_source_types: set[str] | None = None,
    accepted_retrieval_statuses: set[str] | None = None,
    conn: Any = None,
    authorization_context: Any = None,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., Any] | None = None,
    max_units: int = MAX_QUERY_UNITS,
    include_following_context: bool = False,
    complete_intro_context: bool = False,
    navigate_table_captions: bool = False,
) -> dict[str, Any]:
    """Validate Query provenance and expose bounded complete units/context."""

    budget.begin()
    _validate_query_receipt(
        question=question,
        candidates=candidates,
        retrieval_meta=retrieval_meta,
        context=context,
        accepted_retrieval_statuses=accepted_retrieval_statuses,
    )
    per_call_remaining = min(MAX_QUERY_BYTES, budget.remaining_bytes)
    visible: list[dict[str, Any]] = []
    omitted_for_bytes = 0
    omitted_for_type = 0
    omitted_for_group = 0
    allowed_types = supported_source_types or {"paragraph"}
    max_units = max(0, min(MAX_QUERY_UNITS, max_units))
    reader = _ReadingGroups(conn, context, authorization_context, resolve_fn=resolve_fn, fetch_fn=fetch_fn, max_members=MAX_QUERY_UNITS,
                            supported_source_types=allowed_types)
    seen: set[str] = set()
    for raw_candidate in candidates[:max_units]:
        candidate = _materialize_structured_source_context(context, raw_candidate)
        if candidate.get("chunk_id") in seen:
            continue
        if candidate.get("source_type") not in allowed_types:
            omitted_for_type += 1
            continue
        _require_structural_identity(candidate)
        text = candidate.get("text")
        if not isinstance(text, str) or not text:
            raise DocumentSourceReadingError("query_candidate_invalid")
        package = reader.expand(candidate)
        seen.update(unit.get("chunk_id") for unit in package)
        if len(visible) + len(package) > max_units:
            omitted_for_group += len(package)
            continue
        size = sum(_byte_len(unit["text"]) for unit in package)
        if size > per_call_remaining or size > budget.remaining_bytes:
            omitted_for_bytes += 1
            continue
        per_call_remaining = budget.consume(size, per_call_remaining=per_call_remaining)
        visible.extend(package)
    omitted_for_limit = max(0, len(candidates) - max_units)
    omitted_units = omitted_for_bytes + omitted_for_type + omitted_for_limit + omitted_for_group

    following_scope = None
    intro_anchors = []
    if complete_intro_context and include_following_context:
        for unit in visible:
            if needs_following_content(unit):
                intro_anchors.append(unit)
            elif (unit.get('source_type') == 'paragraph' and not sentence_complete(unit['text'])):
                # Check just the immediate successor before granting a forward
                # window; every row is still opened under the exact fresh scope.
                resolved, exact = _resolve_bound_canonical_scope(conn, context=context,
                    authorization_context=authorization_context, resolve_fn=resolve_fn)
                anchor = _load_rows_by_chunk_ids(conn, resolved=resolved, exact=exact,
                    chunk_ids=[unit['chunk_id']], fetch_fn=fetch_fn).get(unit['chunk_id'])
                if anchor is None:
                    raise DocumentSourceReadingError('open_source_unit_missing')
                current = _candidate_from_row(context=context, exact=exact, row=anchor, unit_ref='')
                if any(current.get(k) != unit.get(k) for k in (
                        'text', 'source_identity', 'structural_ref', 'exact_evidence_scope')):
                    raise DocumentSourceReadingError('query_candidate_changed')
                from app.services.document_retrieval_gateway import browse_canonical_children
                following = browse_canonical_children(conn, resolved_scope=resolved, exact_scope=exact,
                    after_chunk_order=anchor['chunk_order'], limit=1)
                if following and following[0]['chunk_order'] <= anchor['chunk_order']:
                    raise DocumentSourceReadingError('browse_projection_order_invalid')
                next_unit = (_candidate_from_row(context=context, exact=exact, row=following[0], unit_ref='')
                             if following and not following[0].get("_structurally_unusable") else None)
                if needs_following_content(unit, next_unit):
                    intro_anchors.append(unit)
    following_scopes = []
    if include_following_context and visible and (not complete_intro_context or intro_anchors):
        # Keep every selected anchor ahead of optional neighbouring text. A
        # bounded forward window reaches list items following a retrieved
        # introduction even when ingestion split them into another parent.
        # Adjacency is a reading relation only, never semantic entailment.
        resolved, exact = _resolve_bound_canonical_scope(
            conn, context=context, authorization_context=authorization_context, resolve_fn=resolve_fn)
        from app.services.document_retrieval_gateway import browse_canonical_children
        anchors = intro_anchors or [visible[0]]
        for anchor in anchors:
            list_intro = (anchor.get("source_type") == "heading"
                or bool(re.fullmatch(r"【[^】]+】", anchor["text"].strip()))
                or anchor["text"].rstrip().endswith((":", "：")))
            anchor_rows = _load_rows_by_chunk_ids(conn, resolved=resolved, exact=exact,
                chunk_ids=[anchor["chunk_id"]], fetch_fn=fetch_fn)
            anchor_row = anchor_rows.get(anchor["chunk_id"])
            if anchor_row is None:
                raise DocumentSourceReadingError("open_source_unit_missing")
            current_anchor = _candidate_from_row(context=context, exact=exact, row=anchor_row, unit_ref="")
            if any(current_anchor.get(k) != anchor.get(k) for k in (
                    "text", "source_identity", "structural_ref", "exact_evidence_scope")):
                raise DocumentSourceReadingError("query_candidate_changed")
            order = anchor_row.get("chunk_order")
            if type(order) is not int or order < 0:
                raise DocumentSourceReadingError("browse_projection_order_invalid")
            rows = browse_canonical_children(conn, resolved_scope=resolved, exact_scope=exact,
                                            after_chunk_order=order, limit=MAX_BROWSE_UNITS)
            previous = order
            for row in rows:
                current = row.get("chunk_order")
                if type(current) is not int or current <= previous:
                    raise DocumentSourceReadingError("browse_projection_order_invalid")
                previous = current
            if len(rows) > MAX_BROWSE_UNITS:
                raise DocumentSourceReadingError("browse_projection_order_invalid")
            context_reader = _ReadingGroups(conn, context, authorization_context,
                resolved=resolved, exact=exact, fetch_fn=fetch_fn, max_members=MAX_BROWSE_UNITS,
                supported_source_types=allowed_types)
            delivered_context = []
            navigation_captions = []
            known = {u["chunk_id"] for u in visible}
            stop = "window_end"
            for index, row in enumerate(rows):
                if row.get("_structurally_unusable"):
                    stop = "unsupported_unit"
                    break
                unit = _candidate_from_row(context=context, exact=exact, row=row, unit_ref="")
                if intro_anchors and not _within_section(unit, anchor):
                    stop = "section_boundary"
                    break
                if row["kb_chunk_id"] in known:
                    if intro_anchors and not list_intro and sentence_complete(unit["text"]):
                        stop = "sentence_complete"
                        break
                    continue
                if unit["source_type"] not in allowed_types:
                    navigation = (_verified_caption_navigation(conn, context=context, exact=exact,
                        row=row, next_row=rows[index + 1] if index + 1 < len(rows) else None)
                        if navigate_table_captions and "table_row" in allowed_types else None)
                    if navigation is not None:
                        navigation_captions.append(navigation)
                        continue
                    stop = "unsupported_unit"
                    break
                _require_structural_identity(unit)
                package = [u for u in context_reader.expand(unit) if u["chunk_id"] not in known]
                size = sum(_byte_len(u["text"]) for u in package)
                if len(visible) + len(package) > MAX_BROWSE_UNITS:
                    stop = "unit_limit"
                    break
                if size > min(per_call_remaining, budget.remaining_bytes):
                    stop = "byte_limit"
                    break
                per_call_remaining = budget.consume(size, per_call_remaining=per_call_remaining)
                visible.extend(package)
                known.update(u["chunk_id"] for u in package)
                delivered_context.extend(u["chunk_id"] for u in package)
                if intro_anchors and not list_intro and package and sentence_complete(package[-1]["text"]):
                    stop = "sentence_complete"
                    break
            following_scope = {"kind": "following_units", "anchor_chunk_id": anchor["chunk_id"],
                "delivered_chunk_ids": delivered_context, "stop_reason": stop,
                "complete_section": False, "absence_inference_allowed": False}
            following_scopes.append(following_scope)
            if navigate_table_captions:
                following_scope["navigation_caption_chunk_ids"] = [r["chunk_id"] for r in navigation_captions]
                following_scope["navigation_captions"] = navigation_captions

    navigation: list[dict[str, Any]] = []
    seen_parents: set[str] = set()
    for candidate in candidates[:MAX_QUERY_UNITS]:
        parent = candidate.get("parent_context")
        parent_id = str(candidate.get("semantic_parent_id") or "")
        if not isinstance(parent, dict) or not parent_id or parent_id in seen_parents:
            continue
        if parent.get("context_is_evidence") is not False:
            raise DocumentSourceReadingError("query_parent_role_invalid")
        text = str(parent.get("text") or "")
        if not text:
            continue
        allowed = min(per_call_remaining, budget.remaining_bytes, PER_FIND_PREVIEW_BYTES)
        if allowed <= 0:
            break
        preview, byte_truncated = _utf8_prefix(text, allowed)
        if not preview:
            break
        per_call_remaining = budget.consume(
            _byte_len(preview), per_call_remaining=per_call_remaining
        )
        navigation.append(
            {
                "navigation_ref": "query_parent:" + parent_id,
                "evidence_role": "navigation_only",
                "complete_unit": False,
                "preview": preview,
                "truncated": bool(parent.get("context_truncated")) or byte_truncated,
            }
        )
        seen_parents.add(parent_id)
    return {
        "contract_version": READING_CONTRACT_VERSION,
        "action": "query",
        "status": "ok" if visible else "empty",
        "citeable_units": visible,
        "navigation_contexts": navigation,
        "omitted_complete_unit_count": omitted_units,
        "unsupported_unit_count": omitted_for_type,
        "candidate_limit_truncated": bool(omitted_for_limit or omitted_for_group),
        "group_not_fully_read": bool(omitted_for_group or (reader.has_groups and omitted_for_bytes) or any(u.get("reading_status") == "group_not_fully_read" for u in visible)),
        "text_budget_exhausted": bool(omitted_for_bytes),
        "consumed_bytes": budget.consumed_bytes,
        "action_count": budget.action_count,
        **({"following_context": following_scope, "following_contexts": following_scopes} if following_scope is not None else {}),
    }


def prepare_small_document_query_read(
    conn: Any,
    *,
    question: str,
    candidates: list[dict[str, Any]],
    retrieval_meta: dict[str, Any],
    context: dict[str, Any],
    authorization_context: Any,
    budget: ReadingBudget,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    supported_source_types: set[str] | None = None,
    accepted_retrieval_statuses: set[str] | None = None,
    max_units: int = MAX_SMALL_DOCUMENT_UNITS,
    max_bytes: int = MAX_SMALL_DOCUMENT_BYTES,
    fits: Callable[[list[dict[str, Any]]], bool] | None = None,
    source_accounting: bool = False,
    decision: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return every ordinary paragraph only when the bound document is small.

    ``max_units``/``max_bytes`` widen "small" for a document the request is
    explicitly about; the all-or-nothing rule and every check stay the same.
    ``fits`` may reject the complete read before anything is charged.

    The probe is authoritative and ACL/version checked.  It is all-or-nothing:
    long documents, mixed structure, oversized units, or a 33rd row fall back
    to ordinary bounded Query plus cursored Open.  No partial full-document
    claim is emitted.
    """

    _validate_query_receipt(
        question=question,
        candidates=candidates,
        retrieval_meta=retrieval_meta,
        context=context,
        accepted_retrieval_statuses=accepted_retrieval_statuses,
    )
    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    if fetch_fn is None:
        from app.services.document_retrieval_gateway import browse_canonical_children

        # One Browse returns at most nine units; page until the document ends
        # or exceeds the cap, so "complete" really means every unit.
        rows, after = [], -1
        while len(rows) <= max_units:
            want = max_units + 1 - len(rows)
            batch = browse_canonical_children(
                conn,
                resolved_scope=resolved,
                exact_scope=exact,
                after_chunk_order=after,
                limit=want,
            )
            rows.extend(batch)
            last = batch[-1].get("chunk_order") if batch else None
            if len(batch) < min(want, BROWSE_PAGE_UNITS) or not isinstance(last, int) or last <= after:
                break
            after = last
    else:
        rows = fetch_fn(
            conn, resolved, exact, -1, max_units + 1
        )
    audit = decision if decision is not None else {}
    audit.update(attempted=True, unit_count=len(rows), inventory_complete=len(rows) <= max_units, source_bytes=sum(
        _byte_len(str(r.get('evidence_text') or '')) for r in rows),
        expanded_bytes=0, delivered_bytes=0, delivered_unit_count=0,
        unsupported_unit_count=0, unsupported_units=[])
    def reject(reason):
        audit['rejection_reason'] = reason
        return None
    if not rows or len(rows) > max_units:
        return reject('unit_count_exceeded' if rows else 'empty_document')
    units: list[dict[str, Any]] = []
    prior_order = -1
    total_bytes = 0
    allowed_types = supported_source_types or {"paragraph"}
    # A widened (whole target document) read skips units this reader cannot
    # cite (e.g. table footnotes) and reports them; the ordinary small read
    # stays all-or-nothing over every unit.
    skip_unsupported = source_accounting or max_units > MAX_SMALL_DOCUMENT_UNITS
    unsupported = 0
    for row in rows:
        order = row.get("chunk_order")
        if not isinstance(order, int) or isinstance(order, bool) or order <= prior_order:
            raise DocumentSourceReadingError("small_document_projection_order_invalid")
        prior_order = order
        if row.get("_structurally_unusable"):
            return reject('table_row_context_invalid')
        unit = _candidate_from_row(
            context=context, exact=exact, row=row, unit_ref=""
        )
        if unit["source_type"] not in allowed_types:
            if not skip_unsupported:
                return None
            unsupported += 1
            source_ref = row.get('source_ref') or {}
            if isinstance(source_ref, str):
                source_ref = json.loads(source_ref)  # already validated by _candidate_from_row
            audit['unsupported_units'].append({'chunk_id': unit['chunk_id'],
                'source_type': row.get('chunk_kind') or source_ref.get('unit_kind') or row.get('source_unit_type') or unit['source_type'],
                'chunk_order': order, 'text': str(row.get('evidence_text') or '')})
            continue
        _require_structural_identity(unit)
        size = _byte_len(unit["text"])
        audit['expanded_bytes'] += size
        if not source_accounting and size > max_bytes:
            return reject('expanded_read_bytes_exceeded')
        total_bytes += size
        if not source_accounting and total_bytes > min(max_bytes, budget.remaining_bytes):
            return reject('expanded_read_bytes_exceeded')
        units.append(unit)
    audit['unsupported_unit_count'] = unsupported
    if source_accounting and audit['source_bytes'] > min(max_bytes, budget.remaining_bytes):
        return reject('source_bytes_exceeded')
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact, max_bytes=max_bytes,
                            supported_source_types=allowed_types)
    units = reader.expand_all(units)
    if source_accounting:
        order_by_chunk = {r['kb_chunk_id']: r['chunk_order'] for r in rows}
        units.sort(key=lambda u: order_by_chunk[u['chunk_id']])
        for unit in units:
            unit['_whole_document_view'] = True
    total_bytes = sum(_byte_len(unit["text"]) for unit in units)
    audit['expanded_bytes'] = total_bytes
    if len(units) > max_units or (not source_accounting and total_bytes > min(max_bytes, budget.remaining_bytes)):
        return reject('unit_count_exceeded' if len(units) > max_units else 'expanded_read_bytes_exceeded')
    if source_accounting and units:
        # Context is delivered but does not gain a citable ID or authority hash.
        units[0]['_whole_document_context'] = [dict(u) for u in audit['unsupported_units']]
    # The caller's own check (e.g. the model input the units would become)
    # runs before any budget is charged.
    if fits is not None and not fits(units):
        return reject('model_input_exceeded')
    budget.begin()
    remaining = min(max_bytes, budget.remaining_bytes)
    charges = [audit['source_bytes']] if source_accounting else [_byte_len(u['text']) for u in units]
    for size in charges:
        remaining = budget.consume(
            size, per_call_remaining=remaining
        )
    audit.update(rejection_reason=None, delivered_bytes=total_bytes, delivered_unit_count=len(units),
                 unsupported_context_delivered=unsupported if source_accounting else 0)
    return {
        "contract_version": BOUNDED_READING_CONTRACT_VERSION,
        "action": "query",
        "status": "complete_document" if not unsupported else "document_supported_units",
        "citeable_units": units,
        "navigation_contexts": [],
        "omitted_complete_unit_count": 0,
        "unsupported_unit_count": unsupported,
        "candidate_limit_truncated": False,
        "text_budget_exhausted": False,
        "small_document_full_read": not unsupported,
        "absence_inference_allowed": False,
        "consumed_bytes": budget.consumed_bytes,
        "action_count": budget.action_count,
    }


def _find_preview(text: str, keyword: str) -> tuple[str, int, int, bool]:
    span = find_source_span(text, keyword)
    if span is None:
        raise DocumentSourceReadingError("find_match_inconsistent")
    start, end, _kind = span
    left = max(0, start - 180)
    right = min(len(text), end + 180)
    preview = text[left:right]
    preview, byte_truncated = _utf8_prefix(preview, PER_FIND_PREVIEW_BYTES)
    return preview, start, end, bool(left or right < len(text) or byte_truncated)


def _open_ref_payload(
    *,
    exact_scope: Any,
    scope_hash: str,
    session_id: str,
    row: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": OPEN_REF_VERSION,
        "authorization_scope_hash": scope_hash,
        "session_id": session_id,
        "exact_evidence_scope": asdict(exact_scope),
        "chunk_id": str(row.get("kb_chunk_id") or ""),
        "source_unit_id": str(row.get("source_unit_id") or ""),
        "page_no": row.get("page_no"),
        "paragraph_id": str(row.get("paragraph_id") or ""),
        "evidence_text_hash": str(row.get("evidence_text_hash") or ""),
    }


def find_bound_units(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    keyword: str,
    budget: ReadingBudget,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    authorization_binding_id: str | None = None,
    supported_source_types: set[str] | None = None,
    max_units: int = MAX_FIND_UNITS,
    ranking_query: str = "",
    exclude_chunk_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Find text allowing layout whitespace; issue navigation, never evidence."""

    budget.begin()
    unit_limit = max(1, min(int(max_units), MAX_FIND_UNITS))
    literal = str(keyword or "")
    if (
        not layout_find_key(literal)
        or "\x00" in literal
        or _byte_len(literal) > MAX_FIND_KEYWORD_BYTES
    ):
        raise DocumentSourceReadingError("find_keyword_invalid")
    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    if fetch_fn is None:
        from app.services.document_retrieval_gateway import (
            find_canonical_children_literal,
        )

        rows = find_canonical_children_literal(
            conn,
            resolved_scope=resolved,
            exact_scope=exact,
            literal_keyword=literal,
            limit=unit_limit + 1,
            ranking_query=ranking_query,
            exclude_chunk_ids=exclude_chunk_ids,
        )
    else:
        rows = fetch_fn(conn, resolved, exact, literal, unit_limit + 1)
    total = int(rows[0].get("total_unit_matches") or len(rows)) if rows else 0
    per_call_remaining = min(MAX_FIND_PREVIEW_BYTES, budget.remaining_bytes)
    matches: list[dict[str, Any]] = []
    unsupported_unit_count = 0
    structurally_unusable_unit_count = 0
    filtered_nonmember_match_count = 0
    scope_hash = str(resolved.authorization_scope_hash)
    session_id = (
        str(authorization_binding_id)
        if authorization_binding_id is not None
        else _authorization_session_id(authorization_context)
    )
    if authorization_binding_id is not None and session_id != authorization_run_binding_id(
        authorization_context
    ):
        raise DocumentSourceReadingError("open_ref_authorization_invalid")
    allowed_types = supported_source_types or {"paragraph"}
    window = rows[:unit_limit]
    preview_budget_exhausted = False
    scanned_chunk_ids: list[str] = []
    for row in window:
        scanned_chunk_ids.append(str(row["kb_chunk_id"]))
        if row.get("_structurally_unusable"):
            structurally_unusable_unit_count += 1
            continue
        if str(row.get("source_unit_type") or "unknown") not in allowed_types:
            # Find previews are navigation only. Withhold unsupported units but
            # keep scanning for independently valid paragraph/table matches.
            unsupported_unit_count += 1
            continue
        try:
            unit = _candidate_from_row(
                context=context,
                exact=exact,
                row=row,
                unit_ref="",
            )
            if _medical_evidence_contract_v2(context):
                _require_structural_identity(unit)
        except DocumentSourceReadingError as exc:
            # Find previews are navigation only.  A structurally incomplete
            # table hit must not poison independently valid matches from the
            # same document (or from the remaining documents in a KB scope).
            # Keep the row unavailable for Open/publication and surface the
            # omission explicitly; all other identity failures remain fatal.
            if exc.code in {"table_row_context_missing", "table_row_context_invalid"}:
                structurally_unusable_unit_count += 1
                continue
            raise
        text = str(unit.get("text") or "")
        # Literal SQL searches the immutable projection row.  A v2 table view
        # may intentionally remove a table-level note that is not linked to
        # this row.  Such a raw hit remains an audit fact, but it must not be
        # exposed to the model as if the note applied to the row.
        match_span = find_source_span(text, literal)
        if match_span is None:
            filtered_nonmember_match_count += 1
            continue
        preview, match_start, match_end, preview_truncated = _find_preview(text, literal)
        preview_size = _byte_len(preview)
        if preview_size > per_call_remaining or preview_size > budget.remaining_bytes:
            scanned_chunk_ids.pop()  # Retry this undelivered row on the next page.
            preview_budget_exhausted = True
            break
        per_call_remaining = budget.consume(
            preview_size, per_call_remaining=per_call_remaining
        )
        payload = _open_ref_payload(
            exact_scope=exact,
            scope_hash=scope_hash,
            session_id=session_id,
            row=row,
        )
        matches.append(
            {
                "open_ref": _hash_payload(payload),
                "evidence_role": "navigation_only",
                "complete_unit": False,
                "page_no": row.get("page_no"),
                "locator": str(row.get("paragraph_id") or ""),
                "match_start": match_start,
                "match_end": match_end,
                "match_kind": match_span[2],
                "preview": preview,
                "preview_truncated": preview_truncated,
                "_host_identity": payload,
            }
        )
    withheld_count = (
        unsupported_unit_count
        + structurally_unusable_unit_count
        + filtered_nonmember_match_count
    )
    # The extra fetched row is lookahead, not an attempted preview. Only a
    # real preview that cannot fit can exhaust the byte budget. Classify
    # withheld rows against the bounded window we actually examined.
    budget_exhausted = preview_budget_exhausted and not matches
    unsupported_only = bool(
        rows
        and not matches
        and unsupported_unit_count + structurally_unusable_unit_count == len(window)
    )
    filtered_only = bool(
        rows
        and not matches
        and filtered_nonmember_match_count > 0
        and withheld_count == len(window)
    )
    return {
        "contract_version": READING_CONTRACT_VERSION,
        "action": "find",
        "status": (
            "no_match"
            if not rows or filtered_only
            else "unsupported_only"
            if unsupported_only
            else "budget_exhausted"
            if budget_exhausted
            else "matched"
        ),
        "literal_keyword": literal,
        "matches": matches,
        "unsupported_unit_count": unsupported_unit_count,
        "structurally_unusable_unit_count": structurally_unusable_unit_count,
        "filtered_nonmember_match_count": filtered_nonmember_match_count,
        "returned_unit_count": len(matches),
        "total_unit_matches": total,
        "truncated": len(matches) < total,
        "has_more": len(scanned_chunk_ids) < total,
        "_scanned_chunk_ids": scanned_chunk_ids,
        # Only the Host may persist progress and authorize a subsequent page.
        "continuation_available": False,
        "absence_inference_allowed": False,
        "consumed_bytes": budget.consumed_bytes,
        "action_count": budget.action_count,
    }


def _load_rows_by_chunk_ids(
    conn: Any,
    *,
    resolved: Any,
    exact: Any,
    chunk_ids: list[str],
    fetch_fn: Callable[..., list[dict[str, Any]]] | None,
) -> dict[str, dict[str, Any]]:
    if fetch_fn is None:
        from app.services.document_retrieval_gateway import open_canonical_children, open_cited_children

        current = exact in resolved.canonical_scopes  # else a cited version a rebuild superseded
        rows = []
        # The gateway deliberately caps one exact Open at eight units. Query
        # receipts can contain more than eight candidates, so pre-model type
        # hydration must preserve that bound while covering the whole receipt.
        for offset in range(0, len(chunk_ids), 8):
            batch = chunk_ids[offset : offset + 8]
            rows.extend(
                open_canonical_children(conn, resolved_scope=resolved, exact_scope=exact, chunk_ids=batch)
                if current else
                open_cited_children(conn, resolved_scope=resolved, cited_scope=exact, chunk_ids=batch)
            )
    else:
        rows = fetch_fn(conn, resolved, exact, chunk_ids)
    return {
        str(row.get("kb_chunk_id") or ""): row
        for row in rows
        if str(row.get("kb_chunk_id") or "")
    }


def _candidate_from_row(
    *,
    context: dict[str, Any],
    exact: Any,
    row: dict[str, Any],
    unit_ref: str,
) -> dict[str, Any]:
    return _materialize_structured_source_context(
        context,
        _raw_candidate_from_row(
            context=context,
            exact=exact,
            row=row,
            unit_ref=unit_ref,
        ),
    )


def read_bound_parent_siblings(
    conn: Any, *, context: dict[str, Any], authorization_context: Any,
    seeds: list[dict[str, Any]], budget: ReadingBudget,
    check_execution: Callable[[], None], previously_read: list[dict[str, Any]] = (),
    resolve_fn: Callable[..., Any] | None = None,
    list_fn: Callable[..., list[dict[str, Any]]] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    max_delivered_per_parent: int | None = None,
    max_bytes_per_parent: int | None = None,
    reserve_actions: int = 0,
    reserve_bytes: int = 0,
    skip_invalid_parents: bool = False,
    charge_actions: bool = True,
) -> dict[str, Any]:
    """Open actual siblings of delivered paragraph anchors, in anchor rank order.

    ``charge_actions=False`` bounds sibling Opens by bytes and per-parent caps
    only, so a delivered anchor's own section is not cut off once the turn's
    query actions are spent.

    Parent-navigation text is never an input here. Enumeration supplies only
    identities; each deliverable child must pass the normal canonical Open and
    source-hash checks under the current authorization/version binding.
    """
    from app.core.database import fetch_all

    relevant = [s for s in seeds if s.get("source_type") in {"paragraph", "heading"}
                and s.get("semantic_parent_id")]
    if not relevant:
        return {"action": "open_parent_siblings", "citeable_units": [],
                "unread_siblings": [], "consumed_bytes": budget.consumed_bytes,
                "action_count": budget.action_count}
    check_execution()
    resolved, exact = _resolve_bound_canonical_scope(
        conn, context=context, authorization_context=authorization_context,
        resolve_fn=resolve_fn)
    identity = (exact.doc_id, exact.active_parse_run_id, exact.active_projection_id)
    for seed in relevant:
        if tuple(seed.get(k) for k in ("doc_id", "parse_run_id", "projection_id")) != identity:
            raise DocumentSourceReadingError("parent_sibling_seed_scope_invalid")

    known = {s.get("chunk_id") for s in [*seeds, *previously_read]
             if tuple(s.get(k) for k in ("doc_id", "parse_run_id", "projection_id")) == identity}
    visible: list[dict[str, Any]] = []
    unread: list[dict[str, Any]] = []
    visited_parents: set[str] = set()
    for seed in relevant:
        parent = str(seed["semantic_parent_id"])
        if parent in visited_parents:
            continue
        visited_parents.add(parent)
        check_execution()
        members = []
        try:
            if list_fn is None:
                members = fetch_all(conn, """SELECT kb_chunk_id,child_order_in_parent FROM kb_chunks
                    WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
                      AND semantic_parent_id=%s
                    ORDER BY child_order_in_parent,kb_chunk_id""",
                    (*identity, parent))
            else:
                members = list_fn(conn, exact, parent)
            if not members:
                raise DocumentSourceReadingError("parent_sibling_members_missing")
            orders: set[int] = set()
            ids: set[str] = set()
            for member in members:
                member_id = str(member.get("kb_chunk_id") or "")
                order = member.get("child_order_in_parent")
                if (not member_id or not isinstance(order, int) or isinstance(order, bool)
                        or order < 0 or order in orders or member_id in ids):
                    raise DocumentSourceReadingError("parent_sibling_members_invalid")
                orders.add(order)
                ids.add(member_id)
            if (seed.get("chunk_id") not in ids or
                    next(m["child_order_in_parent"] for m in members
                         if m["kb_chunk_id"] == seed["chunk_id"]) != seed.get("child_order_in_parent")):
                raise DocumentSourceReadingError("parent_sibling_seed_changed")
        except DocumentSourceReadingError as exc:
            if not skip_invalid_parents or not exc.code.startswith("parent_sibling_"):
                raise
            # Unknown membership cannot become evidence. Do not mark an anchor
            # that Query already delivered as unread; empty lists record a
            # parent-level gap because their child identities are unknowable.
            missing = list(dict.fromkeys(str(m.get("kb_chunk_id") or "") for m in members
                                         if str(m.get("kb_chunk_id") or "") not in known))
            for chunk_id in missing or [None]:
                unread.append({"parent_id": parent, "chunk_id": chunk_id, "reason": exc.code})
            continue
        anchor_order = seed["child_order_in_parent"]
        pending = sorted((m for m in members if m["kb_chunk_id"] not in known),
                         key=lambda m: (abs(m["child_order_in_parent"] - anchor_order),
                                        m["child_order_in_parent"])) if max_delivered_per_parent is not None else [m for m in members if m["kb_chunk_id"] not in known]
        parent_delivered = parent_bytes = offset = 0
        while offset < len(pending):
            if max_delivered_per_parent is not None and parent_delivered >= max_delivered_per_parent:
                unread.extend({"parent_id": parent, "chunk_id": m["kb_chunk_id"],
                               "reason": "parent_sibling_parent_limit"} for m in pending[offset:])
                break
            if max_bytes_per_parent is not None and parent_bytes >= max_bytes_per_parent:
                unread.extend({"parent_id": parent, "chunk_id": m["kb_chunk_id"],
                               "reason": "parent_sibling_byte_limit"} for m in pending[offset:])
                break
            if ((charge_actions and budget.action_count >= budget.max_actions - reserve_actions)
                    or budget.remaining_bytes <= reserve_bytes):
                unread.extend({"parent_id": parent, "chunk_id": m["kb_chunk_id"],
                               "reason": "reading_budget_reserved_for_lookup" if reserve_actions or reserve_bytes else "reading_budget_exhausted"} for m in pending[offset:])
                break
            take = min(MAX_OPEN_UNITS, (max_delivered_per_parent - parent_delivered)
                       if max_delivered_per_parent is not None else MAX_OPEN_UNITS)
            batch = pending[offset:offset + take]
            offset += len(batch)
            check_execution()
            if charge_actions:
                budget.begin()
            per_call_remaining = min(MAX_OPEN_BYTES, budget.remaining_bytes - reserve_bytes,
                                     (max_bytes_per_parent - parent_bytes)
                                     if max_bytes_per_parent is not None else MAX_OPEN_BYTES)
            selected = [m["kb_chunk_id"] for m in batch]
            rows = _load_rows_by_chunk_ids(conn, resolved=resolved, exact=exact,
                                           chunk_ids=selected, fetch_fn=fetch_fn)
            for member in batch:
                check_execution()
                chunk_id = member["kb_chunk_id"]
                row = rows.get(chunk_id)
                if row is None:
                    unread.append({"parent_id": parent, "chunk_id": chunk_id,
                                   "reason": "source_unit_missing"})
                    continue
                try:
                    unit = _candidate_from_row(context=context, exact=exact, row=row, unit_ref="")
                    if (unit.get("semantic_parent_id") != parent
                            or unit.get("child_order_in_parent") != member["child_order_in_parent"]
                            or unit.get("source_type") not in {"paragraph", "heading"}
                            or unit.get("reading_status") == "group_not_fully_read"):
                        raise DocumentSourceReadingError("parent_sibling_identity_invalid")
                except DocumentSourceReadingError as exc:
                    unread.append({"parent_id": parent, "chunk_id": chunk_id,
                                   "reason": exc.code})
                    continue
                size = _byte_len(unit["text"])
                if size > per_call_remaining or size > budget.remaining_bytes:
                    unread.append({"parent_id": parent, "chunk_id": chunk_id,
                                   "reason": "reading_text_budget_exhausted"})
                    continue
                per_call_remaining = budget.consume(size, per_call_remaining=per_call_remaining)
                parent_bytes += size
                parent_delivered += 1
                visible.append(unit)
                known.add(chunk_id)
    return {"action": "open_parent_siblings", "citeable_units": visible,
            "unread_siblings": unread, "consumed_bytes": budget.consumed_bytes,
            "action_count": budget.action_count}


class _ReadingGroups:
    """Request-local exact projection/IR membership; lazy for ordinary units."""

    def __init__(self, conn, context, auth, *, resolved=None, exact=None, resolve_fn=None, fetch_fn=None,
                 max_members=MAX_BROWSE_UNITS, max_bytes=MAX_BROWSE_BYTES, supported_source_types=None):
        self.conn, self.context, self.auth = conn, context, auth
        self.resolved, self.exact = resolved, exact
        self.resolve_fn, self.fetch_fn = resolve_fn, fetch_fn
        self.projection = None
        self.groups = {}
        self.continuation_by_chunk = {}
        self.packages = {}
        self.has_groups = False
        self.max_members, self.max_bytes = max_members, max_bytes
        self.supported_source_types = supported_source_types

    def _figure_text_windows(self, unit):
        from app.services.document_structure_contract import FIGURE_TEXT_POLICY
        from app.services.document_retrieval_projection_service import _v3_chunk_id
        ref = unit["structural_ref"]
        count = ref["window_count"]
        if (self.context.get("figure_text_policy") != FIGURE_TEXT_POLICY or count == 1
                or count > self.max_members):
            return [unit]
        if self.resolved is None:
            self.resolved, self.exact = _resolve_bound_canonical_scope(
                self.conn, context=self.context, authorization_context=self.auth, resolve_fn=self.resolve_fn)
        ids = [_v3_chunk_id(unit["projection_id"], unit["source_unit_id"], i) for i in range(1, count + 1)]
        rows = _load_rows_by_chunk_ids(self.conn, resolved=self.resolved, exact=self.exact,
                                      chunk_ids=ids, fetch_fn=self.fetch_fn)
        package = []
        for index, chunk_id in enumerate(ids, 1):
            if chunk_id not in rows:
                raise DocumentSourceReadingError("figure_text_window_missing")
            member = _candidate_from_row(context=self.context, exact=self.exact, row=rows[chunk_id],
                                         unit_ref=unit.get("candidate_id", "") if chunk_id == unit["chunk_id"] else "")
            mref = member.get("structural_ref") or {}
            if (member["source_type"] != "figure_text" or member["source_unit_id"] != unit["source_unit_id"]
                    or mref.get("source_boundary_receipt") != ref["source_boundary_receipt"]
                    or mref.get("window_index") != index or mref.get("window_count") != count):
                raise DocumentSourceReadingError("figure_text_window_changed")
            package.append(member)
        if sum(_byte_len(m["text"]) for m in package) > self.max_bytes:
            return [unit]
        return package

    def expand(self, unit):
        if unit.get("source_type") == "figure_text":
            return self._figure_text_windows(unit)
        group_id = unit.get("reading_group_id")
        continuation = bool(unit.get("_source_continuation_candidate"))
        if not group_id and not continuation:
            return [unit]
        if self.resolved is None:
            self.resolved, self.exact = _resolve_bound_canonical_scope(
                self.conn, context=self.context, authorization_context=self.auth, resolve_fn=self.resolve_fn)
        if self.projection is None:
            from app.core.database import fetch_one
            from app.services.document_ir_repository_service import load_document_ir_view
            from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
            record = fetch_one(self.conn, "SELECT * FROM document_retrieval_projections WHERE projection_id=%s", (self.exact.active_projection_id,))
            if (not record or record.get("source_document_id") != self.exact.doc_id
                    or record.get("parse_run_id") != self.exact.active_parse_run_id):
                raise DocumentSourceReadingError("reading_group_projection_identity_invalid")
            ir = load_document_ir_view(self.conn, self.exact.active_parse_run_id)["document_ir"]
            if (ir.get("source_file_sha256") != self.context.get("source_file_sha256")
                    or ir.get("ir_hash") != self.context.get("document_ir_hash")):
                raise DocumentSourceReadingError("reading_group_source_identity_invalid")
            self.projection = load_retrieval_projection(record, document_ir=ir)
            self.groups = {group["group_id"]: group for group in self.projection.get("reading_groups", [])}
            from app.services.document_source_continuation_service import build_source_continuations, VERSION as CONTINUATION_VERSION
            if self.context.get("source_continuation_policy") == CONTINUATION_VERSION:
                for group in build_source_continuations(self.projection, ir):
                    self.groups[group["group_id"]] = group
                    for member in group["members"]:
                        self.continuation_by_chunk[member["chunk_id"]] = group["group_id"]
        if not group_id:
            group_id = self.continuation_by_chunk.get(unit["chunk_id"])
            if not group_id:
                return [unit]
        self.has_groups = True
        group = self.groups.get(group_id)
        if not group or unit.get("chunk_id") not in {m["chunk_id"] for m in group["members"]}:
            raise DocumentSourceReadingError("reading_group_membership_invalid")
        member_ids = {m["chunk_id"] for m in group["members"]}
        if ((group.get("schema_version") == "verified-cross-page-reading/v2" and self.supported_source_types is not None and any(
                    m.get("source_type", "paragraph") not in self.supported_source_types for m in group["members"]))
                or len(group["members"]) > self.max_members
                or sum(_byte_len(c["evidence_text"]) for c in self.projection["chunks"]
                       if c["chunk_id"] in member_ids) > self.max_bytes):
            # No extra database reads for a group this interface cannot deliver.
            # The seed remains ordinary evidence, explicitly not a complete group.
            return [{**unit, "reading_group": group, "reading_status": "group_not_fully_read"}]
        if group_id not in self.packages:
            ids = [m["chunk_id"] for m in group["members"]]
            rows = _load_rows_by_chunk_ids(self.conn, resolved=self.resolved, exact=self.exact, chunk_ids=ids, fetch_fn=self.fetch_fn)
            package = []
            for member in group["members"]:
                row = rows.get(member["chunk_id"])
                if not row:
                    raise DocumentSourceReadingError("reading_group_member_missing")
                current = _candidate_from_row(context=self.context, exact=self.exact, row=row, unit_ref="")
                derived_member = self.continuation_by_chunk.get(member["chunk_id"]) == group_id
                if derived_member:
                    from app.services.document_distillation_scope import canonical_hash
                    raw_ref = row.get("source_ref") or {}
                    if isinstance(raw_ref, str):
                        raw_ref = json.loads(raw_ref)
                    if canonical_hash(raw_ref) != member["source_ref_hash"]:
                        raise DocumentSourceReadingError("reading_group_member_changed")
                if ((not derived_member and current.get("reading_group_id") != group_id)
                        or current["source_type"] != member.get("source_type", "paragraph")
                        or current["source_unit_id"] != member["source_unit_id"]
                        or current["evidence_text_hash"] != member["text_hash"]
                        or current.get("_chunk_order") != member["chunk_order"]
                        or current["page_no"] != member["page_no"] or current["paragraph_id"] != member["locator"]):
                    raise DocumentSourceReadingError("reading_group_member_changed")
                current["reading_group"] = group
                current.pop("reading_status", None)
                package.append(current)
            self.packages[group_id] = package
        package = [dict(member) for member in self.packages[group_id]]
        current = next(m for m in package if m["chunk_id"] == unit["chunk_id"])
        if any(current.get(k) != unit.get(k) for k in ("text", "page_no", "paragraph_id", "source_unit_id", "evidence_text_hash", "exact_evidence_scope")):
            raise DocumentSourceReadingError("reading_group_seed_changed")
        current["candidate_id"] = unit.get("candidate_id", "")
        return package

    def expand_all(self, units):
        result, seen = [], set()
        for unit in units:
            if unit.get("chunk_id") in seen:
                continue
            for member in self.expand(unit):
                if member.get("chunk_id") not in seen:
                    seen.add(member.get("chunk_id"))
                    result.append(member)
        return result


def _raw_candidate_from_row(
    *,
    context: dict[str, Any],
    exact: Any,
    row: dict[str, Any],
    unit_ref: str,
) -> dict[str, Any]:
    """Build the immutable projection identity before structured assembly.

    Query receipts contain the retrieval projection row, not the temporary
    Host ``table_context`` produced by an authoritative IR read.  Keeping this
    layer separate lets Query verify the raw row first and then use exactly the
    same structured materialization as Open and commit-time revalidation.
    """

    text = str(row.get("evidence_text") or "")
    chunk_id = str(row.get("kb_chunk_id") or "")
    source_unit_id = str(row.get("source_unit_id") or "")
    paragraph_id = str(row.get("paragraph_id") or "")
    evidence_hash = str(row.get("evidence_text_hash") or "")
    page_no = row.get("page_no")
    source_type = str(row.get("source_unit_type") or "unknown")
    if source_type not in {"paragraph", "heading", "table_row", "figure", "figure_text", "unknown"}:
        source_type = "unknown"
    if (
        not text
        or not chunk_id
        or not source_unit_id
        or not paragraph_id
        or not isinstance(page_no, int)
        or isinstance(page_no, bool)
        or page_no < 1
        or evidence_hash != _text_hash(text)
    ):
        raise DocumentSourceReadingError("open_source_unit_invalid")
    exact_scope = asdict(exact)
    structural_ref = row.get("structural_ref")
    candidate = {
        "candidate_id": unit_ref,
        "evidence_tier": "source_document",
        "retrieval_tier": "canonical",
        "doc_id": exact.doc_id,
        "parse_run_id": exact.active_parse_run_id,
        "projection_id": exact.active_projection_id,
        "chunk_id": chunk_id,
        "child_id": chunk_id,
        "semantic_parent_id": row.get("semantic_parent_id"),
        "child_order_in_parent": row.get("child_order_in_parent"),
        "source_unit_id": source_unit_id,
        "evidence_text_hash": evidence_hash,
        "doc_title": str(context.get("document_title") or ""),
        "page_no": page_no,
        "paragraph_id": paragraph_id,
        "source_type": source_type,
        **({"structural_ref": dict(structural_ref)} if isinstance(structural_ref, dict) else {}),
        "text": text,
        "exact_evidence_scope": exact_scope,
        "child_identity": {
            "child_id": chunk_id,
            "semantic_parent_id": row.get("semantic_parent_id"),
            "child_order_in_parent": row.get("child_order_in_parent"),
        },
        "source_identity": {
            "doc_id": exact.doc_id,
            "source_unit_id": source_unit_id,
            "page_no": page_no,
            "paragraph_id": paragraph_id,
            "evidence_text_hash": evidence_hash,
            "section_path_json": _json_list(row.get("section_path_json")),
            "exact_evidence_scope": exact_scope,
            **({"structural_ref": dict(structural_ref)} if isinstance(structural_ref, dict) else {}),
        },
    }
    if isinstance(row.get("table_context"), dict):
        candidate["table_context"] = dict(row["table_context"])
    if isinstance(row.get("_table_model_view"), dict):
        candidate["_table_model_view"] = row["_table_model_view"]
    source_ref = row.get("source_ref")
    if source_ref is None:
        source_ref = {}
    if isinstance(source_ref, str):
        try:
            source_ref = json.loads(source_ref)
        except (ValueError, TypeError) as exc:
            raise DocumentSourceReadingError("open_source_ref_invalid") from exc
    if not isinstance(source_ref, dict):
        raise DocumentSourceReadingError("open_source_ref_invalid")
    if source_ref.get("reading_group_id"):
        candidate["reading_group_id"] = source_ref["reading_group_id"]
        candidate["_chunk_order"] = row.get("chunk_order")
    else:
        receipt = source_ref.get("source_boundary_receipt") or {}
        if not isinstance(receipt, dict):
            raise DocumentSourceReadingError("open_source_ref_invalid")
        if (receipt.get("repair_kind") in {"page_continuation", "column_and_page_split"}
                and type(receipt.get("fragment_count")) is int and receipt["fragment_count"] > 1):
            candidate["reading_status"] = "group_not_fully_read"
            from app.services.document_source_continuation_service import VERSION as CONTINUATION_VERSION
            if context.get("source_continuation_policy") == CONTINUATION_VERSION:
                candidate["_source_continuation_candidate"] = True
                candidate["_chunk_order"] = row.get("chunk_order")
    if (source_type == "figure_text" or _medical_evidence_contract_v2(context)) and isinstance(row.get("evidence_recognition"), dict):
        candidate["evidence_recognition"] = dict(row["evidence_recognition"])
    receipt = source_ref.get("source_boundary_receipt") or {}
    if not isinstance(receipt, dict):
        raise DocumentSourceReadingError("open_source_ref_invalid")
    if context.get("require_complete_source_excerpt") and source_type in {"paragraph", "heading"}:
        candidate["source_identity"]["complete_excerpt_window"] = (
            source_ref.get("window_count") == 1 and source_ref.get("window_index") == 1
            and not candidate.get("reading_group_id") and candidate.get("reading_status") != "group_not_fully_read")
        if context.get("require_complete_source_excerpt_context"):
            candidate["source_identity"]["excerpt_order"] = row.get("chunk_order")
    if _medical_evidence_contract_v2(context) and (
        receipt.get("contract_version") == "mineru_source_bound/v1"
        or source_ref.get("program_recognition") == "binary_word_anydoc/v1"
    ):
        from app.services.document_evidence_status_service import block_snapshot
        candidate["evidence_recognition"] = block_snapshot(candidate, receipt)
    return candidate


def _require_figure_text_identity(unit: dict[str, Any]) -> None:
    from app.services.document_structure_contract import FIGURE_TEXT_KIND, FIGURE_TEXT_POLICY
    ref = unit.get("structural_ref") or {}
    binding = ref.get("source_boundary_receipt") or {}
    identity = unit.get("source_identity") or {}
    if (ref.get("unit_kind") != FIGURE_TEXT_KIND or ref.get("figure_text_policy") != FIGURE_TEXT_POLICY
            or ref.get("text_only") is not True or ref.get("structure_hydration_status") != "exact"
            or binding.get("contract_version") != FIGURE_TEXT_POLICY
            or binding.get("status") != "ocr_accepted" or binding.get("human_review") != "unreviewed"
            or binding.get("text_layer_verified") is not False
            or any(binding.get(key) != unit.get(target) for key, target in (
                ("document_id", "doc_id"), ("parse_run_id", "parse_run_id"), ("page_no", "page_no")))
            or ref.get("projection_id") != unit.get("projection_id")
            or any(binding.get(key) != ref.get(key) for key in ("figure_id", "node_id", "page_no"))
            or identity.get("structural_ref") != ref
            or _text_hash(str(unit.get("text") or "")) != unit.get("evidence_text_hash")):
        raise DocumentSourceReadingError("open_figure_text_identity_invalid")
    from app.services.document_evidence_status_service import validate_figure_text_snapshot
    try:
        validate_figure_text_snapshot(unit.get("evidence_recognition"), unit, ref)
    except ValueError as exc:
        raise DocumentSourceReadingError(str(exc)) from exc


def _medical_evidence_contract_v2(context: dict[str, Any]) -> bool:
    return context.get("medical_evidence_contract") == {
        "schema_version": "medical-document-evidence-contract/v2",
        "supported_source_types": ["paragraph", "heading", "table_row"],
        "table_context_schema_version": "document-table-row-context/v1",
        "source_explicit_dosage": True,
        "patient_specific_decisions": False,
        "patient_applicability": "not_evaluated",
    }


def _materialize_structured_source_context(
    context: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    """Use the Host-built table view only for the versioned v2 contract."""

    result = dict(candidate)
    source_identity = result.get("source_identity")
    if isinstance(source_identity, dict):
        result["source_identity"] = dict(source_identity)
    structural_ref = result.get("structural_ref")
    if isinstance(structural_ref, dict):
        result["structural_ref"] = dict(structural_ref)
    if result.get("source_type") == "figure_text":
        _require_figure_text_identity(result)
        # A window is a quote, not proof that the whole node was read.
        if structural_ref.get("window_count", 0) > 1:
            result["reading_status"] = "figure_node_not_fully_read"
        return result
    if result.get("source_type") != "table_row" or not _medical_evidence_contract_v2(context):
        return result
    table_context = result.get("table_context")
    if not isinstance(table_context, dict):
        # Query/Open strips the private rendered_text after issuing the public
        # unit and retains a Host-bound table_context_binding.  Commit-time
        # revalidation must accept that already-materialized form while the
        # freshly re-read projection below independently rebuilds the context.
        public_structural_ref = result.get("structural_ref")
        binding = (
            public_structural_ref.get("table_context_binding")
            if isinstance(public_structural_ref, dict)
            else None
        )
        if (
            isinstance(binding, dict)
            and binding.get("schema_version") == "document-table-row-context/v1"
            and binding.get("rendered_text_hash") == result.get("evidence_text_hash")
            and str(binding.get("target_row_id") or "")
            == str((public_structural_ref or {}).get("row_id") or "")
            and isinstance(binding.get("component_cell_ids"), list)
            and binding.get("component_cell_ids")
            and _text_hash(str(result.get("text") or ""))
            == result.get("evidence_text_hash")
        ):
            return result
        raise DocumentSourceReadingError("table_row_context_missing")
    rendered_text = str(table_context.get("rendered_text") or "")
    rendered_hash = str(table_context.get("rendered_text_hash") or "")
    binding = {
        key: value
        for key, value in table_context.items()
        if key not in {"rendered_text"}
    }
    if (
        table_context.get("schema_version") != "document-table-row-context/v1"
        or not rendered_text
        or rendered_hash != _text_hash(rendered_text)
        or str(table_context.get("target_row_id") or "")
        != str((result.get("structural_ref") or {}).get("row_id") or "")
        or not isinstance(table_context.get("component_cell_ids"), list)
        or not table_context.get("component_cell_ids")
    ):
        raise DocumentSourceReadingError("table_row_context_invalid")
    public_structural_ref = dict(result.get("structural_ref") or {})
    public_structural_ref["table_context_binding"] = binding
    # Preserve the exact raw projection mapping separately from the Host
    # composite.  The public evidence hash continues to bind the actual text
    # shown to the model and user; this pair proves which immutable projection
    # row was assembled without rewriting that row's historical hash.
    result["projection_evidence_text"] = str(result.get("text") or "")
    result["projection_evidence_text_hash"] = result.get("evidence_text_hash")
    result["text"] = rendered_text
    result["evidence_text"] = rendered_text
    result["evidence_text_hash"] = rendered_hash
    result["structural_ref"] = public_structural_ref
    result.pop("table_context", None)
    identity = result.get("source_identity")
    if isinstance(identity, dict):
        identity["evidence_text_hash"] = rendered_hash
        identity["structural_ref"] = dict(public_structural_ref)
    return result


def _require_structural_identity(unit: dict[str, Any]) -> None:
    if unit.get("source_type") == "figure_text":
        _require_figure_text_identity(unit)
        return
    if unit.get("source_type") != "table_row":
        return
    structural_ref = unit.get("structural_ref")
    source_identity = unit.get("source_identity")
    if (
        not isinstance(structural_ref, dict)
        or structural_ref.get("unit_kind") != "table_row"
        or structural_ref.get("structure_hydration_status") != "exact"
        or not isinstance(source_identity, dict)
        or source_identity.get("structural_ref") != structural_ref
    ):
        raise DocumentSourceReadingError("open_structural_identity_invalid")


def _validate_open_descriptor(
    *, descriptor: dict[str, Any], ref: str, row: dict[str, Any],
    exact: Any, scope_hash: str, session_id: str, expected_issuer: str,
) -> None:
    payload = _open_ref_payload(exact_scope=exact, scope_hash=scope_hash, session_id=session_id, row=row)
    issued = descriptor.get("_host_identity")
    keys = {"schema_version", "exact_evidence_scope", "chunk_id", "source_unit_id", "page_no", "paragraph_id", "evidence_text_hash"}
    if (
        not isinstance(issued, dict) or ref != _hash_payload(issued)
        or str(issued.get("session_id") or "") != expected_issuer
        or {key: issued.get(key) for key in keys} != {key: payload.get(key) for key in keys}
    ):
        raise DocumentSourceReadingError("open_ref_identity_changed")


def issue_anchor_window(
    *, context: dict[str, Any], descriptor: dict[str, Any], authorization_binding_id: str,
) -> dict[str, Any]:
    """Navigation issuance only; the anchor is re-read on every window read."""
    anchor = descriptor.get("_host_identity")
    if (not isinstance(anchor, dict) or descriptor.get("open_ref") != _hash_payload(anchor)
            or anchor.get("session_id") != authorization_binding_id):
        raise DocumentSourceReadingError("anchor_identity_invalid")
    payload = {
        "schema_version": ANCHOR_CURSOR_VERSION,
        "authorization_binding_id": authorization_binding_id,
        "source_file_id": str(context.get("source_file_id") or ""),
        "source_file_sha256": str(context.get("source_file_sha256") or ""),
        "document_ir_hash": str(context.get("document_ir_hash") or ""),
        "anchor_identity": dict(anchor), "direction": "around", "boundary_order": None,
    }
    return _anchor_descriptor(payload, descriptor)


def _anchor_descriptor(payload: dict[str, Any], location: dict[str, Any]) -> dict[str, Any]:
    direction = payload["direction"]
    return {
        "cursor_ref": _hash_payload(payload), "evidence_role": "navigation_only", "complete_unit": False,
        "read_kind": {"around": "anchor_window", "before": "previous_window", "after": "next_window"}[direction],
        "page_no": location.get("page_no"), "locator": location.get("locator"),
        "preview": location.get("preview", ""), "preview_truncated": location.get("preview_truncated", False),
        "_host_identity": payload,
    }


def browse_anchor_window(
    conn: Any, *, context: dict[str, Any], authorization_context: Any,
    descriptor: dict[str, Any], selected_cursor_ref: str, authorization_binding_id: str,
    budget: ReadingBudget, supported_source_types: set[str] | None = None,
    resolve_fn: Callable[..., Any] | None = None, fetch_fn: Callable[..., Any] | None = None,
    browse_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """At most eight full units, anchor-first bytes, separate side barriers.

    All lookahead rows remain internal. Only complete_units enter the existing
    delivery ledger; no semantic inference is made from physical proximity.
    """
    budget.begin()
    issued = descriptor.get("_host_identity")
    if not isinstance(issued, dict) or selected_cursor_ref != _hash_payload(issued):
        raise DocumentSourceReadingError("browse_cursor_identity_invalid")
    if issued.get("schema_version") != ANCHOR_CURSOR_VERSION:
        raise DocumentSourceReadingError("browse_cursor_identity_invalid")
    expected_binding = authorization_run_binding_id(authorization_context)
    if not expected_binding or issued.get("authorization_binding_id") != expected_binding or authorization_binding_id != expected_binding:
        raise DocumentSourceReadingError("browse_cursor_authorization_invalid")
    for key in ("source_file_id", "source_file_sha256", "document_ir_hash"):
        if issued.get(key) != str(context.get(key) or ""):
            raise DocumentSourceReadingError("browse_cursor_identity_changed")
    resolved, exact = _resolve_bound_canonical_scope(conn, context=context, authorization_context=authorization_context, resolve_fn=resolve_fn)
    anchor = issued.get("anchor_identity")
    if not isinstance(anchor, dict):
        raise DocumentSourceReadingError("anchor_identity_invalid")
    anchor_id = str(anchor.get("chunk_id") or "")
    rows_by_id = _load_rows_by_chunk_ids(conn, resolved=resolved, exact=exact, chunk_ids=[anchor_id], fetch_fn=fetch_fn)
    anchor_row = rows_by_id.get(anchor_id)
    if anchor_row is None:
        raise DocumentSourceReadingError("open_source_unit_missing")
    _validate_open_descriptor(descriptor={"_host_identity": anchor}, ref=_hash_payload(anchor), row=anchor_row,
                              exact=exact, scope_hash=resolved.authorization_scope_hash,
                              session_id=expected_binding, expected_issuer=expected_binding)
    # Every direction validates actual anchor bytes and structure, not just the
    # stored hash field. Validation-only reads are never delivered/charged as evidence.
    allowed = supported_source_types or {"paragraph"}
    anchor_unit = _candidate_from_row(context=context, exact=exact, row=anchor_row, unit_ref="")
    if anchor_unit["source_type"] not in allowed:
        raise DocumentSourceReadingError("anchor_unsupported_unit")
    _require_structural_identity(anchor_unit)
    anchor_order = anchor_row.get("chunk_order")
    if not isinstance(anchor_order, int) or isinstance(anchor_order, bool) or anchor_order < 0:
        raise DocumentSourceReadingError("browse_projection_order_invalid")
    direction, boundary = issued.get("direction"), issued.get("boundary_order")
    if direction not in {"around", "before", "after"} or (
        direction == "around" and boundary is not None
    ) or (direction != "around" and (not isinstance(boundary, int) or isinstance(boundary, bool) or boundary < 0)):
        raise DocumentSourceReadingError("browse_cursor_position_invalid")
    if browse_fn is None:
        from app.services.document_retrieval_gateway import browse_canonical_children
        browse_fn = browse_canonical_children

    def load(side: str, order: int, limit: int) -> list[dict[str, Any]]:
        kwargs = {"after_chunk_order": order if side == "after" else -1}
        if side == "before":
            kwargs["before_chunk_order"] = order
        values = browse_fn(conn, resolved_scope=resolved, exact_scope=exact, limit=limit, **kwargs)
        orders = [r.get("chunk_order") for r in values]
        if (len(values) > limit or any(not isinstance(o, int) or isinstance(o, bool) or o < 0 for o in orders)
                or any(a >= b for a, b in zip(orders, orders[1:]))
                or any(o >= order if side == "before" else o <= order for o in orders)):
            raise DocumentSourceReadingError("browse_projection_order_invalid")
        return values

    around = direction == "around"
    if around:
        before, after = load("before", anchor_order, 5), load("after", anchor_order, 4)
        selected = {"before": list(reversed(before[-4:])), "after": after[:3]}
    elif direction == "before":
        before, after = load("before", boundary, 9), []
        selected = {"before": list(reversed(before[-8:])), "after": []}
    else:
        before, after = [], load("after", boundary, 9)
        selected = {"before": [], "after": after[:8]}
    remaining = min(MAX_BROWSE_BYTES, budget.remaining_bytes)
    delivered: list[tuple[int, dict[str, Any]]] = []
    blocked: dict[str, str] = {}
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact, fetch_fn=fetch_fn,
                            supported_source_types=allowed)
    delivered_ids: set[str] = set()

    def add(row: dict[str, Any]) -> str | None:
        nonlocal remaining
        if row["kb_chunk_id"] in delivered_ids:
            return None
        if row.get("_structurally_unusable"):
            return "structural_identity_invalid"
        unit = _candidate_from_row(context=context, exact=exact, row=row, unit_ref="")
        if unit["source_type"] not in allowed:
            return "unsupported_unit"
        try:
            _require_structural_identity(unit)
        except DocumentSourceReadingError as exc:
            if str(exc) != "open_structural_identity_invalid":
                raise
            return "structural_identity_invalid"
        package = [m for m in reader.expand(unit) if m["chunk_id"] not in delivered_ids]
        if len(delivered) + len(package) > MAX_BROWSE_UNITS:
            return "window_truncated"
        size = sum(_byte_len(m["text"]) for m in package)
        if size > MAX_BROWSE_BYTES:
            return "oversized_unit"
        if size > remaining or size > budget.remaining_bytes:
            return "window_truncated"
        remaining = budget.consume(size, per_call_remaining=remaining)
        for member in package:
            order = member.get("_chunk_order", row["chunk_order"])
            if type(order) is not int or order < 0:
                raise DocumentSourceReadingError("reading_group_order_invalid")
            delivered.append((order, member))
            delivered_ids.add(member["chunk_id"])
        return None

    if around:
        error = add(anchor_row)
        if error:
            raise DocumentSourceReadingError("anchor_" + error)
    accepted = {"before": 0, "after": 0}
    for side in ("before", "after"):
        for row in selected[side]:
            error = add(row)
            if error:
                blocked[side] = error
                break
            accepted[side] += 1
    delivered.sort(key=lambda entry: entry[0])
    more_before = len(before) > accepted["before"]
    more_after = len(after) > accepted["after"]
    cursors: dict[str, Any] = {"previous_cursor": None, "next_cursor": None}
    if delivered:
        if not around and direction == "after":
            more_before = bool(load("before", delivered[0][0], 1))
        if not around and direction == "before":
            more_after = bool(load("after", delivered[-1][0], 1))
        for side, more, (order, unit), key in (
            ("before", more_before, delivered[0], "previous_cursor"),
            ("after", more_after, delivered[-1], "next_cursor"),
        ):
            if more and blocked.get(side) not in {"unsupported_unit", "oversized_unit", "structural_identity_invalid"}:
                cursors[key] = _anchor_descriptor({**issued, "direction": side, "boundary_order": order},
                    {"page_no": unit["page_no"], "locator": unit["paragraph_id"]})
    return {
        "contract_version": "document-source-reading/v3", "action": "open", "open_kind": "anchor_window" if around else direction + "_window",
        "status": ("window_truncated" if "window_truncated" in blocked.values() else "window_blocked") if blocked else "opened" if delivered else "end_of_document",
        "complete_units": [unit for _, unit in delivered], "returned_unit_count": len(delivered),
        "anchor_delivered": any(unit["chunk_id"] == anchor_id for _, unit in delivered),
        "has_more": more_before or more_after, "has_more_before": more_before, "has_more_after": more_after,
        "blocked_directions": blocked, "absence_inference_allowed": False,
        "consumed_bytes": budget.consumed_bytes, "action_count": budget.action_count, **cursors,
    }


def open_bound_units(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    descriptors: list[dict[str, Any]],
    selected_open_refs: list[str],
    budget: ReadingBudget,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    issued_authorization_session_id: str | None = None,
    authorization_binding_id: str | None = None,
    supported_source_types: set[str] | None = None,
) -> dict[str, Any]:
    """Open complete units from Find under a fresh ACL/version snapshot."""

    budget.begin()
    if (
        not selected_open_refs
        or len(selected_open_refs) > MAX_OPEN_UNITS
        or len(set(selected_open_refs)) != len(selected_open_refs)
    ):
        raise DocumentSourceReadingError("open_selection_invalid")
    by_ref = {
        str(item.get("open_ref") or ""): item
        for item in descriptors
        if isinstance(item, dict) and str(item.get("open_ref") or "")
    }
    if any(ref not in by_ref for ref in selected_open_refs):
        raise DocumentSourceReadingError("open_ref_not_issued")
    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    selected_descriptors = [by_ref[ref] for ref in selected_open_refs]
    chunk_ids = [
        str(item.get("_host_identity", {}).get("chunk_id") or "")
        for item in selected_descriptors
    ]
    rows = _load_rows_by_chunk_ids(
        conn,
        resolved=resolved,
        exact=exact,
        chunk_ids=chunk_ids,
        fetch_fn=fetch_fn,
    )
    per_call_remaining = min(MAX_OPEN_BYTES, budget.remaining_bytes)
    units: list[dict[str, Any]] = []
    scope_hash = str(resolved.authorization_scope_hash)
    session_id = (
        str(authorization_binding_id)
        if authorization_binding_id is not None
        else _authorization_session_id(authorization_context)
    )
    if authorization_binding_id is not None and session_id != authorization_run_binding_id(
        authorization_context
    ):
        raise DocumentSourceReadingError("open_ref_authorization_invalid")
    allowed_types = supported_source_types or {"paragraph"}
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact, fetch_fn=fetch_fn, max_members=MAX_OPEN_UNITS,
                            supported_source_types=allowed_types)
    seen: set[str] = set()
    for ref, descriptor, chunk_id in zip(
        selected_open_refs, selected_descriptors, chunk_ids
    ):
        row = rows.get(chunk_id)
        if row is None:
            raise DocumentSourceReadingError("open_source_unit_missing")
        _validate_open_descriptor(descriptor=descriptor, ref=ref, row=row, exact=exact,
            scope_hash=scope_hash, session_id=session_id,
            expected_issuer=issued_authorization_session_id or session_id)
        if chunk_id in seen:
            continue
        unit = _candidate_from_row(
            context=context,
            exact=exact,
            row=row,
            unit_ref=ref,
        )
        if unit["source_type"] not in allowed_types:
            raise DocumentSourceReadingError("open_source_unit_type_unsupported")
        _require_structural_identity(unit)
        package = reader.expand(unit)
        size = sum(_byte_len(m["text"]) for m in package)
        if len(units) + len(package) > MAX_OPEN_UNITS:
            raise DocumentSourceReadingError("group_not_fully_read:unit_budget")
        if size > per_call_remaining or size > budget.remaining_bytes:
            raise DocumentSourceReadingError("open_complete_unit_budget_exhausted")
        per_call_remaining = budget.consume(size, per_call_remaining=per_call_remaining)
        units.extend(package)
        seen.update(m["chunk_id"] for m in package)
    return {
        "contract_version": READING_CONTRACT_VERSION,
        "action": "open",
        "status": "opened",
        "complete_units": units,
        "returned_unit_count": len(units),
        "truncated": False,
        "consumed_bytes": budget.consumed_bytes,
        "action_count": budget.action_count,
    }


def browse_bound_units(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    cursor_descriptors: list[dict[str, Any]],
    selected_cursor_ref: str,
    authorization_binding_id: str,
    budget: ReadingBudget,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    supported_source_types: set[str] | None = None,
) -> dict[str, Any]:
    """Open one bounded projection-order window under a fresh ACL snapshot."""

    budget.begin()
    by_ref = {
        str(item.get("cursor_ref") or ""): item
        for item in cursor_descriptors
        if isinstance(item, dict) and str(item.get("cursor_ref") or "")
    }
    descriptor = by_ref.get(str(selected_cursor_ref or ""))
    if descriptor is None:
        raise DocumentSourceReadingError("browse_cursor_not_issued")
    issued = descriptor.get("_host_identity")
    if not isinstance(issued, dict) or selected_cursor_ref != _hash_payload(issued):
        raise DocumentSourceReadingError("browse_cursor_identity_invalid")
    expected_binding = authorization_run_binding_id(authorization_context)
    if (
        not expected_binding
        or authorization_binding_id != expected_binding
        or str(issued.get("authorization_binding_id") or "") != expected_binding
    ):
        raise DocumentSourceReadingError("browse_cursor_authorization_invalid")
    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    try:
        after_order = int(issued.get("after_chunk_order"))
    except (TypeError, ValueError) as exc:
        raise DocumentSourceReadingError("browse_cursor_position_invalid") from exc
    expected_payload = _browse_cursor_payload(
        context=context,
        exact=exact,
        authorization_binding_id=authorization_binding_id,
        after_chunk_order=after_order,
    )
    if issued != expected_payload:
        raise DocumentSourceReadingError("browse_cursor_identity_changed")
    if fetch_fn is None:
        from app.services.document_retrieval_gateway import browse_canonical_children

        rows = browse_canonical_children(
            conn,
            resolved_scope=resolved,
            exact_scope=exact,
            after_chunk_order=after_order,
            limit=MAX_BROWSE_UNITS + 1,
        )
    else:
        rows = fetch_fn(
            conn, resolved, exact, after_order, MAX_BROWSE_UNITS + 1
        )
    previous_order = after_order
    for row in rows:
        order = row.get("chunk_order")
        if (
            not isinstance(order, int)
            or isinstance(order, bool)
            or order <= previous_order
        ):
            raise DocumentSourceReadingError("browse_projection_order_invalid")
        previous_order = order

    per_call_remaining = min(MAX_BROWSE_BYTES, budget.remaining_bytes)
    units: list[dict[str, Any]] = []
    status = "opened"
    blocked_kind: str | None = None
    last_order = after_order
    considered = rows[:MAX_BROWSE_UNITS]
    allowed_types = supported_source_types or {"paragraph"}
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact, supported_source_types=allowed_types)
    seen: set[str] = set()
    for row in considered:
        if row["kb_chunk_id"] in seen:
            continue
        if row.get("_structurally_unusable"):
            status = "unsupported_unit"
            blocked_kind = "table_row"
            break
        unit = _candidate_from_row(
            context=context,
            exact=exact,
            row=row,
            unit_ref="",
        )
        if unit["source_type"] not in allowed_types:
            status = "unsupported_unit"
            blocked_kind = unit["source_type"]
            break
        _require_structural_identity(unit)
        package = reader.expand(unit)
        if len(units) + len(package) > MAX_BROWSE_UNITS:
            status = "window_truncated"
            break
        size = sum(_byte_len(m["text"]) for m in package)
        if size > MAX_BROWSE_BYTES:
            status = "oversized_unit"
            blocked_kind = "paragraph"
            break
        if size > per_call_remaining or size > budget.remaining_bytes:
            status = "window_truncated" if units else "budget_exhausted"
            break
        per_call_remaining = budget.consume(
            size, per_call_remaining=per_call_remaining
        )
        units.extend(package)
        seen.update(m["chunk_id"] for m in package)
        last_order = max(int(m.get("_chunk_order", row["chunk_order"])) for m in package)

    has_more = False
    next_cursor: dict[str, Any] | None = None
    if status not in {"unsupported_unit", "oversized_unit", "budget_exhausted"}:
        has_more = len(rows) > len(units)
        if has_more and units:
            next_payload = _browse_cursor_payload(
                context=context,
                exact=exact,
                authorization_binding_id=authorization_binding_id,
                after_chunk_order=last_order,
            )
            next_cursor = {
                "cursor_ref": _hash_payload(next_payload),
                "evidence_role": "navigation_only",
                "complete_unit": False,
                "_host_identity": next_payload,
            }
    return {
        "contract_version": BOUNDED_READING_CONTRACT_VERSION,
        "action": "open",
        "open_kind": "sequential_window",
        "status": status if rows else "end_of_document",
        "complete_units": units,
        "returned_unit_count": len(units),
        "has_more": has_more,
        "next_cursor": next_cursor,
        "blocked_unit_type": blocked_kind,
        "absence_inference_allowed": False,
        "consumed_bytes": budget.consumed_bytes,
        "action_count": budget.action_count,
    }


def _search_copy_as_canonical(candidate: dict[str, Any], canonical: dict[str, Any]) -> dict[str, Any]:
    """Reconcile legacy search previews only; canonical slices are always exact."""
    if candidate.get("projection_id"):
        return candidate
    text, current = candidate.get("text"), canonical.get("text")
    if (isinstance(text, str) and isinstance(current, str) and text != current and text == current.strip()
            and candidate.get("evidence_text_hash") == canonical.get("evidence_text_hash")):
        reconciled = {**candidate, "text": current}
        if "projection_evidence_text" in candidate and isinstance(canonical.get("projection_evidence_text"), str):
            reconciled["projection_evidence_text"] = canonical["projection_evidence_text"]
        return reconciled
    return candidate


def revalidate_query_candidates_before_model(
    conn: Any,
    *,
    question: str,
    retrieval_meta: dict[str, Any],
    context: dict[str, Any],
    authorization_context: Any,
    candidates: list[dict[str, Any]],
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    accepted_retrieval_statuses: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Recover authoritative unit types before any Query candidate reaches a model."""

    _validate_query_receipt(
        question=question,
        candidates=candidates,
        retrieval_meta=retrieval_meta,
        context=context,
        accepted_retrieval_statuses=accepted_retrieval_statuses,
    )
    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
    )
    chunk_ids = [str(item.get("chunk_id") or "") for item in candidates]
    rows = _load_rows_by_chunk_ids(
        conn,
        resolved=resolved,
        exact=exact,
        chunk_ids=chunk_ids,
        fetch_fn=fetch_fn,
    )
    hydrated: list[dict[str, Any]] = []
    compared_fields = (
        "doc_id",
        "parse_run_id",
        "projection_id",
        "chunk_id",
        "child_id",
        "source_unit_id",
        "page_no",
        "paragraph_id",
        "exact_evidence_scope",
        "child_identity",
    )

    def projection_view(candidate: dict[str, Any]) -> dict[str, Any]:
        """Normalize raw and already-materialized candidates to one identity."""

        raw_hash = str(
            candidate.get("projection_evidence_text_hash")
            or candidate.get("evidence_text_hash")
            or ""
        )
        raw_text_value = candidate.get("projection_evidence_text")
        raw_text = (
            str(raw_text_value)
            if isinstance(raw_text_value, str)
            else str(candidate.get("text") or "")
        )
        # An already-materialized legacy in-memory candidate may predate the
        # explicit raw text field.  Its projection hash remains authoritative;
        # its public composite is still self-hash checked below.
        raw_text_known = bool(
            isinstance(raw_text_value, str)
            or not candidate.get("projection_evidence_text_hash")
        )
        if not raw_hash or (raw_text_known and _text_hash(raw_text) != raw_hash):
            raise DocumentSourceReadingError("query_candidate_changed")
        public_text = str(candidate.get("text") or "")
        public_hash = str(candidate.get("evidence_text_hash") or "")
        if not public_text or _text_hash(public_text) != public_hash:
            raise DocumentSourceReadingError("query_candidate_changed")
        structural = candidate.get("structural_ref")
        raw_structural = (
            dict(structural) if isinstance(structural, dict) and structural else None
        )
        if raw_structural is not None:
            raw_structural.pop("table_context_binding", None)
            if not raw_structural:
                raw_structural = None
        identity = candidate.get("source_identity")
        raw_identity = dict(identity) if isinstance(identity, dict) else identity
        if isinstance(raw_identity, dict):
            raw_identity["evidence_text_hash"] = raw_hash
            if raw_structural is not None:
                raw_identity["structural_ref"] = raw_structural
            else:
                # An empty provider structural_ref and an omitted canonical
                # structural_ref both mean that no structural claim exists.
                raw_identity.pop("structural_ref", None)
        return {
            **{field: candidate.get(field) for field in compared_fields},
            "projection_evidence_text_hash": raw_hash,
            "projection_evidence_text": raw_text if raw_text_known else None,
            "source_identity": raw_identity,
            "structural_ref": raw_structural,
        }

    for original, chunk_id in zip(candidates, chunk_ids):
        row = rows.get(chunk_id)
        if row is None:
            raise DocumentSourceReadingError("query_candidate_missing")
        try:
            current_raw = _raw_candidate_from_row(
                context=context,
                exact=exact,
                row=row,
                # Query candidates have not received a Host publication ref at
                # this boundary.  ``candidate_id`` is an issued capability,
                # not part of the immutable projection identity, so its
                # missing-vs-empty representation must not invalidate an
                # otherwise exact authoritative re-read.
                unit_ref=str(original.get("candidate_id") or ""),
            )
            original = _search_copy_as_canonical(original, current_raw)
            original_view = projection_view(original)
            current_view = projection_view(current_raw)
        except DocumentSourceReadingError as exc:
            # Structurally incomplete table rows are not publishable evidence,
            # but one such retrieval hit must not invalidate unrelated complete
            # paragraph/heading/table candidates in the same Query response.
            if exc.code in {"table_row_context_missing", "table_row_context_invalid"}:
                continue
            raise
        if any(
            original_view.get(field) != current_view.get(field)
            for field in (*compared_fields, "projection_evidence_text_hash", "source_identity", "structural_ref")
        ) or (
            original_view.get("projection_evidence_text") is not None
            and original_view.get("projection_evidence_text")
            != current_view.get("projection_evidence_text")
        ):
            raise DocumentSourceReadingError("query_candidate_changed")
        try:
            hydrated.append(_materialize_structured_source_context(context, current_raw))
        except DocumentSourceReadingError as exc:
            # A valid retrieval hit can still be structurally unusable.  Keep
            # that distinct from "no retrieval result" while allowing other
            # complete candidates to remain available.
            if exc.code in {"table_row_context_missing", "table_row_context_invalid"}:
                continue
            raise
    return hydrated


def revalidate_selected_query_units(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    selected_candidates: list[dict[str, Any]],
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    cited_version: bool = False,
) -> list[dict[str, Any]]:
    """Re-read Query-selected units before constructing the publication.

    ``cited_version`` (showing an earlier answer's sources) reads the version the
    units were cited from when a rebuild superseded it; the comparison is the same.
    """

    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
        cited_version=cited_version,
    )
    chunk_ids = [str(item.get("chunk_id") or "") for item in selected_candidates]
    rows = _load_rows_by_chunk_ids(
        conn,
        resolved=resolved,
        exact=exact,
        chunk_ids=chunk_ids,
        fetch_fn=fetch_fn,
    )
    verified: list[dict[str, Any]] = []
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact, fetch_fn=fetch_fn)
    for original, chunk_id in zip(selected_candidates, chunk_ids):
        original = _materialize_structured_source_context(context, original)
        row = rows.get(chunk_id)
        if row is None:
            raise DocumentSourceReadingError("query_selected_unit_missing")
        current = _candidate_from_row(
            context=context,
            exact=exact,
            row=row,
            unit_ref=str(original.get("candidate_id") or ""),
        )
        if original.get("reading_group") is not None and exact in resolved.canonical_scopes:
            current = next(member for member in reader.expand(current) if member["chunk_id"] == chunk_id)
            if original["reading_group"] != current.get("reading_group"):
                raise DocumentSourceReadingError("reading_group_changed_after_delivery")
        compared_fields = (
            "candidate_id",
            "doc_id",
            "parse_run_id",
            "projection_id",
            "chunk_id",
            "child_id",
            "source_unit_id",
            "evidence_text_hash",
            "page_no",
            "paragraph_id",
            "text",
            "exact_evidence_scope",
            "child_identity",
            "source_identity",
            "source_type",
            "evidence_recognition",
            "reading_group_id",
        )
        if any(original.get(field) != current.get(field) for field in compared_fields):
            raise DocumentSourceReadingError("query_selected_unit_changed")
        verified.append(current)
    return verified


def revalidate_publication_excerpts(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: Any,
    excerpts: list[dict[str, Any]],
    evidence_status_by_source_ref: dict[str, Any] | None = None,
    resolve_fn: Callable[..., Any] | None = None,
    fetch_fn: Callable[..., list[dict[str, Any]]] | None = None,
    cited_version: bool = False,
) -> None:
    """Re-read every exact unit immediately before the existing commit outlet.

    ``cited_version`` (showing an already committed answer's sources) reads the
    version the units were cited from when a later activation superseded it;
    the comparison is the same. Committing a new answer never passes it.
    """

    medical_contract = context.get("medical_evidence_contract")
    supported_source_types = (
        {"paragraph", "heading", "table_row"}
        if _medical_evidence_contract_v2(context)
        else {"paragraph", "table_row"}
        if medical_contract == {
            "schema_version": "medical-document-evidence-contract/v1",
            "supported_source_types": ["paragraph", "table_row"],
            "source_explicit_dosage": True,
            "patient_specific_decisions": False,
            "patient_applicability": "not_evaluated",
        }
        else {"paragraph"}
    )
    from app.services.document_structure_contract import FIGURE_TEXT_POLICY
    if context.get("figure_text_policy") == FIGURE_TEXT_POLICY:
        # Only the owning document's frozen context grants figure text. The
        # re-read below verifies it with _require_figure_text_identity.
        supported_source_types = supported_source_types | {"figure_text"}

    resolved, exact = _resolve_bound_canonical_scope(
        conn,
        context=context,
        authorization_context=authorization_context,
        resolve_fn=resolve_fn,
        cited_version=cited_version,
    )
    chunk_ids = [str(item.get("chunk_id") or "") for item in excerpts]
    rows = _load_rows_by_chunk_ids(
        conn,
        resolved=resolved,
        exact=exact,
        chunk_ids=chunk_ids,
        fetch_fn=fetch_fn,
    )
    for excerpt, chunk_id in zip(excerpts, chunk_ids):
        row = rows.get(chunk_id)
        if row is None:
            raise DocumentSourceReadingError("commit_source_unit_missing")
        current = _candidate_from_row(
            context=context,
            exact=exact,
            row=row,
            unit_ref=str(excerpt.get("unit_ref") or ""),
        )
        if (
            current["source_type"] not in supported_source_types
            or excerpt.get("source_unit_id") != current["source_unit_id"]
            or excerpt.get("page_no") != current["page_no"]
            or excerpt.get("locator") != current["paragraph_id"]
            or excerpt.get("text") != current["text"]
            or excerpt.get("content_hash") != current["evidence_text_hash"]
            or excerpt.get("source_type", "paragraph") != current["source_type"]
            or excerpt.get("structural_ref") != current.get("structural_ref")
            or (
                evidence_status_by_source_ref is not None
                and excerpt.get("source_ref") in evidence_status_by_source_ref
                and evidence_status_by_source_ref.get(excerpt.get("source_ref")) != current.get("evidence_recognition")
            )
        ):
            raise DocumentSourceReadingError("commit_source_unit_changed")


def read_exact_source_pages(conn, *, context, authorization_context, pages, budget,
                            check_execution, query=""):
    """Bounded complete units on explicit pages, through the canonical loader.

    The returned completeness concerns only admitted page members, never answer
    support. Incomplete pages remain explicitly incomplete; no evidence prefix
    is cut to fit capacity. Other readers and old frozen policies are unchanged.
    """
    if not pages or any(type(p) is not int or p < 1 for p in pages):
        raise DocumentSourceReadingError("source_pages_invalid")
    check_execution()
    budget.begin()
    resolved, exact = _resolve_bound_canonical_scope(conn, context=context,
        authorization_context=authorization_context)
    from app.core.database import fetch_one
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    record = fetch_one(conn, "SELECT * FROM document_retrieval_projections WHERE projection_id=%s", (exact.active_projection_id,))
    if not record or record["source_document_id"] != exact.doc_id or record["parse_run_id"] != exact.active_parse_run_id:
        raise DocumentSourceReadingError("source_pages_identity_invalid")
    ir = load_document_ir_view(conn, exact.active_parse_run_id)["document_ir"]
    if ir.get("ir_hash") != context.get("document_ir_hash") or ir.get("source_file_sha256") != context.get("source_file_sha256"):
        raise DocumentSourceReadingError("source_pages_identity_invalid")
    projection = load_retrieval_projection(record, document_ir=ir)
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    excluded = set((projection.get("chunk_policy") or {}).get(EXCLUDED_PAGES, []))
    members = [c for c in projection["chunks"] if c.get("page_no") in pages and c.get("retrieval_tier") == "canonical"]
    from app.services.document_ingest_contract import analyze_search_text
    terms = list(dict.fromkeys(t for t in analyze_search_text(query).split() if len(t) > 1))[:64]
    # Same deterministic terms as existing literal navigation; scoped only to
    # explicitly named pages. Projection text here is navigation, not delivery.
    members.sort(key=lambda c: (-sum(t in analyze_search_text(c.get("evidence_text", "")).split()
        for t in terms), c["chunk_order"]))
    # Resolve only the bounded page window, not every document row.
    ids = [c["chunk_id"] for c in members[:MAX_BROWSE_UNITS]]
    rows = _load_rows_by_chunk_ids(conn, resolved=resolved, exact=exact, chunk_ids=ids, fetch_fn=None) if ids else {}
    from app.services.document_structure_contract import FIGURE_TEXT_POLICY
    allowed_types = {"paragraph", "heading", "table_row"}
    if context.get("figure_text_policy") == FIGURE_TEXT_POLICY:
        allowed_types.add("figure_text")
    reader = _ReadingGroups(conn, context, authorization_context, resolved=resolved, exact=exact,
        max_members=MAX_BROWSE_UNITS, supported_source_types=allowed_types)
    units, seen = [], set()
    remaining = min(MAX_BROWSE_BYTES, budget.remaining_bytes)
    for chunk_id in ids:
        check_execution()
        if chunk_id in seen:
            continue
        if chunk_id not in rows:
            raise DocumentSourceReadingError("source_pages_member_missing")
        unit = _candidate_from_row(context=context, exact=exact, row=rows[chunk_id], unit_ref="")
        _require_structural_identity(unit)
        if unit["source_type"] not in allowed_types:
            continue
        package = [u for u in reader.expand(unit) if u["chunk_id"] not in seen]
        size = sum(_byte_len(u["text"]) for u in package)
        if len(units)+len(package) > MAX_BROWSE_UNITS or size > remaining:
            break
        remaining = budget.consume(size, per_call_remaining=remaining)
        units.extend(package)
        seen.update(u["chunk_id"] for u in package)
    check_execution()
    missing = [p for p in pages if not any(c["page_no"] == p for c in members)]
    complete = not missing and all(c["chunk_id"] in seen for c in members)
    return {"citeable_units": units, "action": "exact_pages", "requested_pages": pages,
        "status": "complete_page_members" if complete else "partial_page_members",
        "missing_pages": missing, **({EXCLUDED_PAGES: sorted(excluded.intersection(pages))} if excluded else {}),
        "omitted_complete_unit_count": len([c for c in members if c["chunk_id"] not in seen]),
        "group_not_fully_read": any(u.get("reading_status") == "group_not_fully_read" for u in units),
        "absence_inference_allowed": False, "consumed_bytes": budget.consumed_bytes, "action_count": budget.action_count}
