from __future__ import annotations

import re
from typing import Any, Iterable


RELATED_EVIDENCE_MESSAGE = (
    "未能从文献中形成可验证答案。以下为检索到的相关原文片段，仅供核对，"
    "不代表完整医学结论。"
)

_PROSE_SOURCE_TYPES = {"paragraph", "prose", "text"}
_STRUCTURAL_TOKENS = {
    "table",
    "footnote",
    "figure",
    "graph",
    "flow",
    "flowchart",
    "chart",
    "image",
    "visual",
    "caption",
    "header",
    "cell",
    "row",
    "column",
}
_PREFERRED_BOUNDARIES = ("\n", "。", "；", ".", ";")
_ALLOWED_EMPTY_ANSWER_STATUSES = {
    "evidence_review_required",
    "not_found_in_document",
    "not_found_in_selected_documents",
}


def _none_preview() -> dict[str, Any]:
    return {
        "status": "none",
        "message": RELATED_EVIDENCE_MESSAGE,
        "items": [],
    }


def _audit(
    *,
    status: str,
    candidate_count: int,
    item_count: int = 0,
    skip_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "candidate_count": max(0, int(candidate_count)),
        "item_count": max(0, int(item_count)),
        "skip_reason": skip_reason,
    }


def _identity_value(*values: Any) -> tuple[bool, str | None]:
    present: set[str] = set()
    for value in values:
        if value in (None, ""):
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return False, None
        text = str(value).strip()
        if text:
            present.add(text)
    if len(present) > 1:
        return False, None
    return True, next(iter(present), None)


def _page_value(*values: Any) -> tuple[bool, Any | None]:
    present = [value for value in values if value not in (None, "")]
    if any(
        isinstance(value, bool) or not isinstance(value, (str, int))
        for value in present
    ):
        return False, None
    if len({str(value) for value in present}) > 1:
        return False, None
    return True, present[0] if present else None


def _public_string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_structural_candidate(candidate: dict[str, Any]) -> bool:
    if isinstance(candidate.get("structural_ref"), dict) and candidate["structural_ref"]:
        return True
    source_type = str(candidate.get("source_type") or "").strip().lower()
    if source_type not in _PROSE_SOURCE_TYPES:
        return True
    for field in ("membership_role", "paragraph_id", "source_unit_id"):
        value = str(candidate.get(field) or "").strip().lower()
        parts = {part for part in re.split(r"[^a-z0-9]+", value) if part}
        if parts & _STRUCTURAL_TOKENS:
            return True
    return False


def _validated_public_source_identity(
    candidate: dict[str, Any],
) -> tuple[str, Any, dict[str, Any], str | None] | None:
    internal_identity = (
        candidate.get("source_identity")
        if isinstance(candidate.get("source_identity"), dict)
        else {}
    )
    exact_scope = (
        candidate.get("exact_evidence_scope")
        if isinstance(candidate.get("exact_evidence_scope"), dict)
        else {}
    )
    nested_scope = internal_identity.get("exact_evidence_scope")
    if isinstance(nested_scope, dict):
        if exact_scope and nested_scope != exact_scope:
            return None
        exact_scope = nested_scope

    doc_ok, doc_id = _identity_value(
        candidate.get("doc_id"),
        internal_identity.get("doc_id"),
        exact_scope.get("doc_id"),
    )
    page_ok, page_no = _page_value(
        candidate.get("page_no"),
        internal_identity.get("page_no"),
    )
    file_ok, file_id = _identity_value(
        candidate.get("file_id"),
        internal_identity.get("file_id"),
    )
    version_ok, version_id = _identity_value(
        candidate.get("version_id"),
        internal_identity.get("version_id"),
        exact_scope.get("version_id"),
    )
    parse_ok, active_parse_run_id = _identity_value(
        candidate.get("active_parse_run_id"),
        candidate.get("parse_run_id"),
        internal_identity.get("active_parse_run_id"),
        exact_scope.get("active_parse_run_id"),
    )
    projection_ok, active_projection_id = _identity_value(
        candidate.get("active_projection_id"),
        candidate.get("projection_id"),
        internal_identity.get("active_projection_id"),
        exact_scope.get("active_projection_id"),
    )
    hash_ok, evidence_text_hash = _identity_value(
        candidate.get("evidence_text_hash"),
        internal_identity.get("evidence_text_hash"),
    )
    if not all((doc_ok, page_ok, file_ok, version_ok, parse_ok, projection_ok, hash_ok)):
        return None
    if not doc_id or page_no is None:
        return None
    # A version id is sufficient on versioned sources. Canonical projections
    # otherwise require both active identities; a legacy run id is deliberately
    # not relabelled as an active parse id merely to make it pass this gate.
    if not version_id and not (active_parse_run_id and active_projection_id):
        return None

    # Construct the public object from a fixed allowlist. Never copy the
    # internal source identity or its nested scope into the response.
    public_identity = {
        "doc_id": doc_id,
        "file_id": file_id,
        "page_no": page_no,
        "version_id": version_id,
        "active_parse_run_id": active_parse_run_id,
        "active_projection_id": active_projection_id,
    }
    return doc_id, page_no, public_identity, evidence_text_hash


def _bounded_exact_excerpt(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    prefix = text[:max_chars]
    boundary = max(prefix.rfind(value) for value in _PREFERRED_BOUNDARIES)
    if boundary >= max_chars // 2:
        excerpt = prefix[: boundary + (0 if prefix[boundary] == "\n" else 1)]
    else:
        excerpt = prefix
    return excerpt, True


def build_related_evidence_preview(
    *,
    enabled: bool,
    final_route: str,
    answerability: str,
    answer_status: str,
    answer_text: str,
    resolved_claim_count: int,
    winning_candidates: Iterable[dict[str, Any]] | None,
    max_items: int = 3,
    max_chars: int = 600,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build an extractive locator preview without changing answer semantics."""

    candidates = [item for item in (winning_candidates or []) if isinstance(item, dict)]
    candidate_count = len(candidates)
    if not enabled:
        return _none_preview(), _audit(
            status="disabled",
            candidate_count=candidate_count,
            skip_reason="preview_disabled",
        )
    if str(final_route or "") != "prose_rag":
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="final_route_not_prose_rag",
        )
    if str(answerability or "") != "none":
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="answerability_not_none",
        )
    if str(answer_status or "") not in _ALLOWED_EMPTY_ANSWER_STATUSES:
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="answer_status_not_unanswered",
        )
    if str(answer_text or "").strip():
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="formal_answer_present",
        )
    if int(resolved_claim_count or 0) > 0:
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="resolved_claims_present",
        )

    item_limit = min(3, max(0, int(max_items)))
    char_limit = min(600, max(1, int(max_chars)))
    items: list[dict[str, Any]] = []
    seen_candidate_ids: set[str] = set()
    seen_source_texts: set[tuple[tuple[Any, ...], str]] = set()
    seen_excerpts: set[tuple[tuple[Any, ...], str]] = set()
    for candidate in candidates:
        if len(items) >= item_limit:
            break
        candidate_id = _public_string(candidate.get("candidate_id"))
        text = candidate.get("text") if isinstance(candidate.get("text"), str) else ""
        if not candidate_id or candidate_id in seen_candidate_ids:
            continue
        seen_candidate_ids.add(candidate_id)
        if (
            not text.strip()
            or str(candidate.get("evidence_tier") or "") != "source_document"
            or _is_structural_candidate(candidate)
        ):
            continue
        identity = _validated_public_source_identity(candidate)
        if identity is None:
            continue
        doc_id, page_no, public_identity, evidence_text_hash = identity
        source_identity_key = (
            public_identity["doc_id"],
            public_identity["file_id"],
            public_identity["page_no"],
            public_identity["version_id"],
            public_identity["active_parse_run_id"],
            public_identity["active_projection_id"],
        )
        source_text_key = (source_identity_key, text)
        if source_text_key in seen_source_texts:
            continue
        excerpt, truncated = _bounded_exact_excerpt(text, char_limit)
        source_excerpt_key = (source_identity_key, excerpt)
        if not excerpt or source_excerpt_key in seen_excerpts:
            continue
        seen_source_texts.add(source_text_key)
        seen_excerpts.add(source_excerpt_key)
        items.append(
            {
                "candidate_id": candidate_id,
                "exact_excerpt": excerpt,
                "excerpt_truncated": truncated,
                "doc_id": doc_id,
                "doc_title": _public_string(candidate.get("doc_title")),
                "page_no": page_no,
                "source_type": "prose",
                "source_identity": public_identity,
                "evidence_text_hash": evidence_text_hash,
            }
        )

    if not items:
        return _none_preview(), _audit(
            status="empty",
            candidate_count=candidate_count,
            skip_reason="no_eligible_prose_candidate",
        )
    return {
        "status": "available",
        "message": RELATED_EVIDENCE_MESSAGE,
        "items": items,
    }, _audit(
        status="available",
        candidate_count=candidate_count,
        item_count=len(items),
    )
