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


def _clean_text(value: Any) -> str:
    return str(value or "")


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


def _page_identity(candidate: dict[str, Any], source_identity: dict[str, Any]) -> Any | None:
    candidate_page = candidate.get("page_no")
    identity_page = source_identity.get("page_no")
    if candidate_page not in (None, "") and identity_page not in (None, ""):
        if str(candidate_page) != str(identity_page):
            return None
    page = candidate_page if candidate_page not in (None, "") else identity_page
    if page in (None, ""):
        return None
    return page


def _has_version_identity(
    candidate: dict[str, Any],
    source_identity: dict[str, Any],
    exact_scope: dict[str, Any],
) -> bool:
    if str(candidate.get("version_id") or source_identity.get("version_id") or "").strip():
        return True
    if (
        str(exact_scope.get("active_parse_run_id") or "").strip()
        and str(exact_scope.get("active_projection_id") or "").strip()
    ):
        return True
    if (
        str(exact_scope.get("lifecycle_identity") or "").strip()
        and str(exact_scope.get("lifecycle_hash") or "").strip()
    ):
        return True
    run_id = str(
        source_identity.get("run_id")
        or exact_scope.get("run_id")
        or candidate.get("parse_run_id")
        or candidate.get("run_id")
        or ""
    ).strip()
    file_id = str(source_identity.get("file_id") or candidate.get("file_id") or "").strip()
    return bool(run_id and file_id)


def _validated_source_identity(candidate: dict[str, Any]) -> tuple[str, Any, dict[str, Any]] | None:
    source_identity = (
        dict(candidate.get("source_identity") or {})
        if isinstance(candidate.get("source_identity"), dict)
        else {}
    )
    exact_scope = (
        dict(candidate.get("exact_evidence_scope") or {})
        if isinstance(candidate.get("exact_evidence_scope"), dict)
        else {}
    )
    nested_scope = source_identity.get("exact_evidence_scope")
    if isinstance(nested_scope, dict):
        if exact_scope and nested_scope != exact_scope:
            return None
        exact_scope = dict(nested_scope)

    doc_ids = {
        str(value).strip()
        for value in (
            candidate.get("doc_id"),
            source_identity.get("doc_id"),
            exact_scope.get("doc_id"),
        )
        if str(value or "").strip()
    }
    if len(doc_ids) != 1:
        return None
    doc_id = next(iter(doc_ids))
    page_no = _page_identity(candidate, source_identity)
    if page_no is None or not _has_version_identity(candidate, source_identity, exact_scope):
        return None

    output_identity = dict(source_identity)
    output_identity["doc_id"] = doc_id
    output_identity["page_no"] = page_no
    if exact_scope:
        output_identity["exact_evidence_scope"] = exact_scope
    version_id = str(candidate.get("version_id") or output_identity.get("version_id") or "").strip()
    if version_id:
        output_identity["version_id"] = version_id
    return doc_id, page_no, output_identity


def _bounded_exact_excerpt(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    prefix = text[:max_chars]
    boundary = max(prefix.rfind(value) for value in _PREFERRED_BOUNDARIES)
    # Avoid returning only a short heading merely because it is followed by a
    # newline. A boundary near the end remains preferable to a mid-sentence cut.
    if boundary >= max_chars // 2:
        return prefix[: boundary + (0 if prefix[boundary] == "\n" else 1)]
    return prefix


def build_related_evidence_preview(
    *,
    enabled: bool,
    final_route: str,
    answerability: str,
    resolved_claims: Iterable[dict[str, Any]] | None,
    winning_candidates: Iterable[dict[str, Any]] | None,
    max_items: int = 3,
    max_chars: int = 600,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a host-only locator preview without changing answer semantics."""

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
    if any(isinstance(item, dict) for item in (resolved_claims or [])):
        return _none_preview(), _audit(
            status="not_eligible",
            candidate_count=candidate_count,
            skip_reason="resolved_claims_present",
        )

    # Configuration may lower these limits, but cannot widen the public
    # contract beyond three items or 600 source characters.
    item_limit = min(3, max(0, int(max_items)))
    char_limit = min(600, max(1, int(max_chars)))
    items: list[dict[str, Any]] = []
    seen_candidate_ids: set[str] = set()
    seen_excerpts: set[str] = set()
    for candidate in candidates:
        if len(items) >= item_limit:
            break
        candidate_id = str(candidate.get("candidate_id") or "").strip()
        text = _clean_text(candidate.get("text"))
        if (
            not candidate_id
            or candidate_id in seen_candidate_ids
        ):
            continue
        seen_candidate_ids.add(candidate_id)
        if (
            not text.strip()
            or str(candidate.get("evidence_tier") or "") != "source_document"
            or _is_structural_candidate(candidate)
        ):
            continue
        identity = _validated_source_identity(candidate)
        if identity is None:
            continue
        doc_id, page_no, source_identity = identity
        excerpt = _bounded_exact_excerpt(text, char_limit)
        if not excerpt or excerpt in seen_excerpts:
            continue
        seen_excerpts.add(excerpt)
        items.append(
            {
                "candidate_id": candidate_id,
                "exact_excerpt": excerpt,
                "doc_id": doc_id,
                "doc_title": str(candidate.get("doc_title") or "").strip(),
                "page_no": page_no,
                "source_type": "prose",
                "source_identity": source_identity,
                "evidence_text_hash": candidate.get("evidence_text_hash") or None,
            }
        )

    if not items:
        return _none_preview(), _audit(
            status="empty",
            candidate_count=candidate_count,
            skip_reason="no_eligible_prose_candidate",
        )
    preview = {
        "status": "available",
        "message": RELATED_EVIDENCE_MESSAGE,
        "items": items,
    }
    return preview, _audit(
        status="available",
        candidate_count=candidate_count,
        item_count=len(items),
    )
