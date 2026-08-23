from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from typing import Any, Callable, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.core.database import fetch_all
from app.core.forbidden_models import ForbiddenModelError
from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.retrieval.reranker import get_reranker_status, is_reranker_ready_in_process, rerank
from app.retrieval.query_priority_terms import prioritize_candidates
from app.services.document_distillation_skill_projection_service import projection_asset_id
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RequestedScope,
    RetrievedContextBundle,
    search as search_documents,
)
from app.services.knowledge_item_service import (
    build_approved_source_grounding_candidates,
)
from app.services.document_related_evidence_service import (
    build_related_evidence_preview,
)


ANSWERABILITY_TASK = "document_rag_answerability"
# Keep retrieval recall wider than the model-visible evidence window.
SOURCE_CANDIDATE_POOL_LIMIT = 36
ANSWERABILITY_PRIMARY_GROUP_LIMIT = 8
ANSWERABILITY_PRIMARY_TEXT_LIMIT = 1200
ANSWERABILITY_RETRY_GROUP_LIMIT = 4
ANSWERABILITY_RETRY_TEXT_LIMIT = 800
MODEL_PARENT_CONTEXT_TEXT_LIMIT = 1600
EvidenceTier = Literal["approved_knowledge", "source_document"]
Answerability = Literal[
    "direct",
    "partial",
    "none",
    "needs_clarification",
    "conflict",
    "constraint_blocked",
    "source_blocked",
    "generation_error",
]
TargetRelation = Literal[
    "same",
    "same_target",
    "contextual_same",
    "instance_of",
    "related_other",
    "uncertain",
]


class DocumentRagClaimSupport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = ""
    exact_quote: str = ""
    fact_subject: str = Field(
        "",
        validation_alias=AliasChoices("fact_subject", "evidence_subject"),
    )
    subject_relation: TargetRelation = Field(
        "uncertain",
        validation_alias=AliasChoices("subject_relation", "target_relation"),
    )


class DocumentRagResolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str = ""
    text: str = ""
    question_span: str = Field(
        "",
        description="The exact smallest question clause answered by this claim.",
    )
    target_text: str = Field(
        "",
        description="One exact value from question_targets, without added modifiers.",
    )
    answered_dimensions: list[str] = Field(default_factory=list)
    supports: list[DocumentRagClaimSupport] = Field(default_factory=list)


class DocumentRagUnresolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str = ""
    text: str = ""
    question_span: str = Field(
        "",
        description="The exact smallest unanswered clause copied from the question.",
    )
    reason: str = ""


class DocumentRagComparisonItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str = ""
    kind: Literal["similarity", "difference"]
    text: str = ""
    basis_candidate_ids: list[str] = Field(default_factory=list)


class DocumentRagAnswerabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_targets: list[str] = Field(default_factory=list)
    retrieval_focus_terms: list[str] = Field(default_factory=list)
    disposition_hint: Literal["none", "needs_clarification", "conflict"] = "none"
    clarifying_question: str = ""
    resolved_claims: list[DocumentRagResolvedClaim] = Field(default_factory=list)
    unresolved_claims: list[DocumentRagUnresolvedClaim] = Field(default_factory=list)
    comparison_items: list[DocumentRagComparisonItem] = Field(default_factory=list)


class DocumentRagGenerationError(RuntimeError):
    """The answer model failed; this is not evidence that the document missed."""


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


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _candidate_id(prefix: str, value: Any) -> str:
    identity = (
        value
        if isinstance(value, str)
        else json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    )
    digest = hashlib.sha256(f"{prefix}:{identity}".encode("utf-8")).hexdigest()[:32]
    return f"rag_{prefix}_{digest}"


def _normalize_hit(hit: dict[str, Any], *, tier: EvidenceTier) -> dict[str, Any]:
    chunk_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
    prefix = "approved" if tier == "approved_knowledge" else "source"
    exact_evidence_scope = (
        dict(hit.get("exact_evidence_scope") or {})
        if isinstance(hit.get("exact_evidence_scope"), dict)
        else {}
    )
    child_identity = (
        dict(hit.get("child_identity") or {})
        if isinstance(hit.get("child_identity"), dict)
        else {}
    )
    source_identity = (
        dict(hit.get("source_identity") or {})
        if isinstance(hit.get("source_identity"), dict)
        else {}
    )
    if isinstance(source_identity.get("exact_evidence_scope"), dict):
        source_identity["exact_evidence_scope"] = dict(
            source_identity["exact_evidence_scope"]
        )
    top_doc_id = str(hit.get("doc_id") or "").strip()
    nested_doc_id = str(source_identity.get("doc_id") or "").strip()
    scope_doc_id = str(exact_evidence_scope.get("doc_id") or "").strip()
    document_ids = {value for value in (top_doc_id, nested_doc_id, scope_doc_id) if value}
    # Gateway identities are host-frozen. Promote the nested canonical id for
    # receipt minting only when every identity surface agrees; conflicts remain
    # uncitable and are rejected by the strict receipt boundary downstream.
    canonical_doc_id = next(iter(document_ids)) if len(document_ids) == 1 else None
    # A child id alone is not a retrieval identity: deterministic child ids can
    # survive a projection replacement.  Keep the gateway's exact lifecycle
    # scope in the model-facing candidate id so one support can only select the
    # precise child that the authorized request retrieved.
    candidate_identity: Any = chunk_id or json.dumps(hit, sort_keys=True, default=str)
    if chunk_id and exact_evidence_scope:
        candidate_identity = {
            "child_id": chunk_id,
            "exact_evidence_scope": exact_evidence_scope,
        }
    return {
        "candidate_id": _candidate_id(prefix, candidate_identity),
        "evidence_tier": tier,
        "review_status": "approved" if tier == "approved_knowledge" else "source_only",
        "chunk_id": chunk_id,
        "child_id": hit.get("child_id") or chunk_id,
        "child_identity": child_identity,
        "source_identity": source_identity,
        "exact_evidence_scope": exact_evidence_scope,
        "retrieval_tier": hit.get("retrieval_tier"),
        "source_scope": hit.get("source_scope"),
        "source_chunk_id": hit.get("source_chunk_id") or chunk_id,
        "ref_id": hit.get("ref_id"),
        "doc_id": canonical_doc_id,
        "doc_title": str(hit.get("doc_title") or "").strip(),
        "version_id": hit.get("version_id"),
        # Legacy approved candidates have no projected version; their only
        # owner identity is the collection they were built from.
        "collection_id": hit.get("collection_id"),
        "item_id": hit.get("item_id"),
        "run_id": hit.get("run_id"),
        "parse_run_id": hit.get("parse_run_id") or hit.get("run_id"),
        "projection_id": hit.get("projection_id"),
        "semantic_parent_id": hit.get("semantic_parent_id"),
        "child_order_in_parent": hit.get("child_order_in_parent"),
        "source_unit_id": hit.get("source_unit_id"),
        "evidence_text_hash": hit.get("evidence_text_hash"),
        "file_id": hit.get("file_id"),
        "page_no": hit.get("page_no"),
        "paragraph_id": hit.get("paragraph_id"),
        "section_path": _normalized_section_path(
            hit.get("section_path") or hit.get("section_path_json")
        ),
        "structural_ref": (
            dict(hit.get("structural_ref") or {})
            if isinstance(hit.get("structural_ref"), dict)
            else {}
        ),
        "source_type": hit.get("source_type") or (
            "table" if str(hit.get("paragraph_id") or "").startswith("table:") else "paragraph"
        ),
        # Semantic search units hydrate ordered atoms (caption -> row ->
        # footnote).  Preserve the role so ranking can use row facts without
        # projecting every footnote entity onto every row in the group.
        "membership_role": hit.get("membership_role"),
        # Candidate records are host-side evidence snapshots.  The model sees
        # only bounded extractive spans below, so preserve the gateway text
        # byte-for-byte here instead of breaking its evidence_text_hash.
        "text": str(hit.get("text") or hit.get("chunk_text") or ""),
        "source_refs": list(hit.get("source_refs") or []),
        "retrieval_scores": {
            "lexical": float(hit.get("_lexical_score") or 0.0),
            "semantic": float(hit.get("_semantic_score") or 0.0),
            "rrf": float(hit.get("_rrf_score") or 0.0),
            "hybrid": float(hit.get("retrieval_score") or 0.0),
        },
        "retrieval_mode": hit.get("_retrieval_mode"),
        "exact_clause_anchor": bool(hit.get("exact_clause_anchor")),
        "matched_clause_reference": hit.get("matched_clause_reference"),
    }


def _hydrate_approved_source_refs(conn: Any, candidates: list[dict[str, Any]]) -> None:
    wanted = {
        projection_asset_id(str(candidate.get("chunk_id") or ""))
        for candidate in candidates
        if candidate.get("evidence_tier") == "approved_knowledge" and candidate.get("chunk_id")
    }
    if not wanted:
        return
    rows = fetch_all(
        conn,
        """SELECT projection_asset_id,metadata_json
           FROM document_projection_assets
           WHERE projection_asset_id = ANY(%s)""",
        (list(wanted),),
    )
    metadata_by_id = {
        str(row.get("projection_asset_id") or ""): _loads(row.get("metadata_json"), {})
        for row in rows
    }
    for candidate in candidates:
        if candidate.get("evidence_tier") != "approved_knowledge":
            continue
        asset_id = projection_asset_id(str(candidate.get("chunk_id") or ""))
        if asset_id not in metadata_by_id:
            # A legacy collection candidate has no projection asset; it already
            # carries its own refs/item_id and must not be blanked.
            continue
        metadata = metadata_by_id[asset_id]
        candidate["source_refs"] = [
            ref for ref in metadata.get("source_refs") or [] if isinstance(ref, dict)
        ]
        candidate["item_id"] = metadata.get("item_id")


def _legacy_approved_candidates(conn: Any, collection_id: str, query: str, limit: int) -> list[dict[str, Any]]:
    if not collection_id:
        return []
    output: list[dict[str, Any]] = []
    for item in build_approved_source_grounding_candidates(conn, collection_id, query=query, limit=limit):
        refs = [ref for ref in item.get("source_refs") or [] if isinstance(ref, dict)]
        first = refs[0] if refs else {}
        text = "\n\n".join(
            value
            for value in [
                str(item.get("claim_text") or "").strip(),
                str(first.get("quote_text") or "").strip(),
            ]
            if value
        )
        output.append(
            {
                "chunk_id": f"legacy:{item.get('item_id')}",
                "collection_id": collection_id,
                "doc_title": "",
                "page_no": first.get("page_no"),
                "paragraph_id": first.get("paragraph_id") or first.get("source_chunk_id"),
                "text": text,
                "item_id": item.get("item_id"),
                "source_refs": refs,
                "source_type": "table" if first.get("table_id") else "paragraph",
                "retrieval_score": float(item.get("grounding_score") or 0.0) / 100.0,
            }
        )
    return output


def _dedupe_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_exact_source: set[tuple[str, str]] = set()
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id") or "")
        if not candidate_id or candidate_id in seen_ids:
            continue
        if candidate.get("evidence_tier") == "source_document":
            file_id = str(candidate.get("file_id") or "").strip()
            normalized = re.sub(r"\s+", "", str(candidate.get("text") or "")).lower()
            exact_key = (file_id, hashlib.sha256(normalized.encode("utf-8")).hexdigest())
            if file_id and exact_key in seen_exact_source:
                continue
            if file_id:
                seen_exact_source.add(exact_key)
        seen_ids.add(candidate_id)
        output.append(candidate)
    return output


def _build_rerank_groups(
    candidates: list[dict[str, Any]],
    gateway_bundle: RetrievedContextBundle | None,
) -> list[dict[str, Any]]:
    """Build reranker inputs at semantic-group granularity.

    Search-unit text is the retrieval/rerank representation; its ordered
    canonical atoms remain the only citable representation.  Non-unit hits
    (approved knowledge, explicit anchors and legacy/source candidates) are
    represented as one-member groups so the existing dual-layer route keeps
    its compatibility surface without mixing atomic and group quotas.
    """
    by_chunk_id = {
        str(candidate.get("chunk_id") or ""): candidate
        for candidate in candidates
        if str(candidate.get("chunk_id") or "").strip()
    }
    groups: list[dict[str, Any]] = []
    grouped_chunk_ids: set[str] = set()
    for raw_group in (gateway_bundle.candidate_groups if gateway_bundle else ()):
        match = raw_group.get("retrieval_match") or {}
        member_ids = [
            str(atom.get("chunk_id") or "")
            for atom in (raw_group.get("evidence_atoms") or [])
            if str(atom.get("chunk_id") or "").strip()
        ]
        members = [by_chunk_id[chunk_id] for chunk_id in member_ids if chunk_id in by_chunk_id]
        if not members or len(members) != len(member_ids):
            continue
        grouped_chunk_ids.update(member_ids)
        search_text = str(match.get("search_text") or "").strip()
        doc_title = str(members[0].get("doc_title") or "").strip()
        group_id = str(match.get("search_unit_id") or "").strip()
        groups.append(
            {
                "candidate_id": group_id,
                "chunk_id": group_id,
                "doc_title": doc_title,
                "text": search_text,
                "search_text": search_text,
                "retrieval_score": float(match.get("score") or 0.0),
                "_rerank_text": "\n".join(part for part in (doc_title, search_text) if part),
                "_group_members": members,
                "_semantic_search_unit": True,
            }
        )
    for candidate in candidates:
        chunk_id = str(candidate.get("chunk_id") or "")
        if chunk_id and chunk_id in grouped_chunk_ids:
            continue
        text = "\n".join(
            part
            for part in (
                str(candidate.get("doc_title") or "").strip(),
                str(candidate.get("text") or "").strip(),
            )
            if part
        )
        groups.append(
            {
                "candidate_id": f"singleton:{candidate.get('candidate_id')}",
                "chunk_id": f"singleton:{chunk_id or candidate.get('candidate_id')}",
                "doc_title": candidate.get("doc_title"),
                "text": candidate.get("text"),
                "retrieval_score": float(
                    (candidate.get("retrieval_scores") or {}).get("hybrid") or 0.0
                ),
                "_rerank_text": text,
                "_group_members": [candidate],
                "_semantic_search_unit": False,
            }
        )
    return groups


def _expand_ranked_groups(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand whole groups without applying an atomic top-k cut."""
    output: list[dict[str, Any]] = []
    seen_candidate_ids: set[str] = set()
    for group in groups:
        group_score = group.get("_rerank_score")
        group_id = str(group.get("candidate_id") or "")
        for member in group.get("_group_members") or []:
            candidate = dict(member)
            candidate_id = str(candidate.get("candidate_id") or "")
            if not candidate_id or candidate_id in seen_candidate_ids:
                continue
            seen_candidate_ids.add(candidate_id)
            candidate["retrieval_group_id"] = group_id
            if isinstance(group_score, (int, float)):
                candidate["_rerank_score"] = float(group_score)
            output.append(candidate)
    return output


def _attach_model_parent_context(
    candidates: list[dict[str, Any]],
    parent_contexts: tuple[dict[str, Any], ...] | list[dict[str, Any]],
) -> int:
    """Attach one bounded context-only parent window per returned parent.

    The retrieval gateway already authorizes and budgets these windows, but the
    raw hit remains the only citeable evidence.  Attaching the same parent to
    every sibling would waste model context, so only the highest-ranked sibling
    carries it.
    """
    context_by_parent = {
        str(item.get("semantic_parent_id") or ""): item
        for item in parent_contexts
        if str(item.get("semantic_parent_id") or "").strip()
        and str(item.get("context_text") or "").strip()
    }
    attached_parents: set[str] = set()
    for candidate in candidates:
        if candidate.get("evidence_tier") != "source_document":
            continue
        parent_id = str(candidate.get("semantic_parent_id") or "").strip()
        if not parent_id or parent_id in attached_parents:
            continue
        context = context_by_parent.get(parent_id)
        if not context:
            continue
        candidate["parent_context"] = {
            "text": str(context.get("context_text") or "")[:MODEL_PARENT_CONTEXT_TEXT_LIMIT],
            "context_is_evidence": False,
            "context_truncated": bool(context.get("context_truncated")),
        }
        attached_parents.add(parent_id)
    return len(attached_parents)


def _gateway_kb_candidates(
    conn: Any,
    *,
    query: str,
    scope: dict[str, Any],
    authorization_context: AuthorizationContext | None,
    candidate_budget: int,
    context_token_budget: int = 3200,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    query_embedding_trace: dict[str, Any] | None = None,
    semantic_enabled: bool = True,
) -> tuple[list[dict[str, Any]], RetrievedContextBundle | None]:
    doc_ids = list(
        dict.fromkeys(
            str(value)
            for value in [
                *(scope.get("ordinary_kb_doc_ids") or []),
                *(scope.get("distilled_kb_doc_ids") or []),
            ]
            if str(value or "").strip()
        )
    )
    source_run_ids = list(
        dict.fromkeys(
            str(value).strip()
            for value in (scope.get("document_source_run_ids") or [])
            if str(value or "").strip()
        )
    )
    if not doc_ids and not source_run_ids:
        return [], None
    if authorization_context is None:
        raise ValueError("document_retrieval_authorization_required")
    bundle = search_documents(
        conn,
        query=query,
        authorization_context=authorization_context,
        requested_scope=RequestedScope(
            requested_doc_ids=tuple(doc_ids),
            document_source_run_ids=tuple(source_run_ids),
        ),
        candidate_budget=candidate_budget,
        context_token_budget=context_token_budget,
        deadline_monotonic=deadline_monotonic,
        query_vector=query_vector,
        query_embedding_status=query_embedding_status,
        query_embedding_trace=query_embedding_trace,
        semantic_enabled=semantic_enabled,
    )
    return list(bundle.candidates), bundle


def retrieve_dual_layer_candidates(
    conn: Any,
    *,
    query: str,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    authorization_context: AuthorizationContext | None = None,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    query_embedding_trace: dict[str, Any] | None = None,
    semantic_enabled: bool = True,
    require_preloaded_reranker: bool = False,
    candidate_pool_limit: int = SOURCE_CANDIDATE_POOL_LIMIT,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    retrieval_started = time.monotonic()
    ordinary_ids = list(scope.get("ordinary_kb_doc_ids") or [])
    distilled_ids = list(scope.get("distilled_kb_doc_ids") or [])
    source_run_ids = list(scope.get("document_source_run_ids") or [])
    candidate_limit = max(top_k, 12)

    gateway_started = time.monotonic()
    kb_hits, gateway_bundle = _gateway_kb_candidates(
        conn,
        query=query,
        scope=scope,
        authorization_context=authorization_context,
        candidate_budget=max(top_k, int(candidate_pool_limit)),
        deadline_monotonic=deadline_monotonic,
        query_vector=query_vector,
        query_embedding_status=query_embedding_status,
        query_embedding_trace=query_embedding_trace,
        semantic_enabled=semantic_enabled,
    )
    gateway_elapsed_ms = round((time.monotonic() - gateway_started) * 1000, 1)
    approved_hits = [
        hit for hit in kb_hits
        if str(hit.get("retrieval_tier") or "") in {"approved_derived", "seed"}
    ]
    source_hits = [
        hit for hit in kb_hits
        if str(hit.get("retrieval_tier") or "") == "document_source"
    ]
    ordinary_hits = [
        hit for hit in kb_hits
        if hit not in approved_hits and hit not in source_hits
    ]
    source_meta = (
        ((gateway_bundle.trace.get("provider") or {}).get("document_source") or {})
        if gateway_bundle
        else {}
    )

    candidates = [
        *(_normalize_hit(hit, tier="approved_knowledge") for hit in approved_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in ordinary_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in source_hits),
    ]
    _hydrate_approved_source_refs(conn, candidates)
    candidates = _dedupe_candidates(candidates)
    retrieval_receipt = gateway_bundle.receipt if gateway_bundle else {}
    retrieval_status = str(retrieval_receipt.get("retrieval_status") or "complete")
    # Rerank semantic units, not their individual evidence atoms.  Atomic
    # evidence is expanded only after the selected group order is frozen.
    rerank_groups = _build_rerank_groups(candidates, gateway_bundle)
    reranker_status = get_reranker_status(load_model=False) if rerank_fn is rerank else {}
    reranker_loaded_before = (
        is_reranker_ready_in_process() if rerank_fn is rerank else None
    )
    reranker_skipped_reason: str | None = None
    if retrieval_status == "degraded":
        reranker_skipped_reason = "retrieval_degraded"
    elif (
        require_preloaded_reranker
        and rerank_fn is rerank
        and bool(reranker_status.get("enabled"))
        and not reranker_loaded_before
    ):
        reranker_skipped_reason = "not_ready"
        retrieval_status = "degraded"
    elif deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        reranker_skipped_reason = "deadline_exhausted"
        retrieval_status = "degraded"
    reranker_started = time.monotonic()
    ranked_groups = (
        rerank_groups[: max(1, int(top_k))]
        if reranker_skipped_reason is not None
        else rerank_fn(
            query,
            rerank_groups,
            top_k=max(1, int(top_k)),
            text_key="_rerank_text",
            score_key="_rerank_score",
        )
    )
    reranker_elapsed_ms = round((time.monotonic() - reranker_started) * 1000, 1)
    postprocess_started = time.monotonic()
    combined_for_priority: list[dict[str, Any]] = []
    seen_priority_ids: set[str] = set()
    for candidate in [*ranked_groups, *rerank_groups]:
        identity = str(candidate.get("candidate_id") or candidate.get("chunk_id") or "")
        if identity and identity in seen_priority_ids:
            continue
        if identity:
            seen_priority_ids.add(identity)
        combined_for_priority.append(candidate)
    ranked_groups = prioritize_candidates(
        query,
        combined_for_priority,
        max(1, int(top_k)),
        score_keys=("_rerank_score", "retrieval_score"),
        prefer_score_key="_rerank_score",
    )
    reranked = _expand_ranked_groups(ranked_groups)
    reranker_applied = reranker_skipped_reason is None and any(
        "_rerank_score" in group for group in ranked_groups
    )
    reranker_scored_count = sum(
        1 for group in ranked_groups if "_rerank_score" in group
    )
    if reranker_applied:
        for candidate in reranked:
            if "_rerank_score" in candidate:
                candidate["retrieval_scores"]["reranker"] = float(
                    candidate.get("_rerank_score") or 0.0
                )
    attached_parent_context_count = _attach_model_parent_context(
        reranked,
        list(gateway_bundle.parent_contexts) if gateway_bundle else [],
    )
    kb_modes = {
        str(candidate.get("retrieval_mode") or "")
        for candidate in reranked
        if candidate.get("retrieval_mode")
    }
    has_semantic_hit = any(
        float((candidate.get("retrieval_scores") or {}).get("semantic") or 0.0) != 0.0
        for candidate in reranked
    )
    retrieval_mode = (
        "hybrid"
        if source_meta.get("retrieval_mode") == "hybrid" or "hybrid" in kb_modes or has_semantic_hit
        else "lexical_only"
    )
    limitations = list(gateway_bundle.limitations) if gateway_bundle else []
    if reranker_skipped_reason in {"not_ready", "deadline_exhausted"}:
        limitations.append(f"reranker_{reranker_skipped_reason}_degraded")
    postprocess_elapsed_ms = round((time.monotonic() - postprocess_started) * 1000, 1)
    return reranked, {
        "retrieval_mode": retrieval_mode,
        "retrieval_status": retrieval_status,
        "deadline_exceeded": bool(retrieval_receipt.get("deadline_exceeded")),
        "deadline_stage": retrieval_receipt.get("deadline_stage"),
        "reranker_applied": reranker_applied,
        "reranker_loaded_before": reranker_loaded_before,
        "reranker_skipped_reason": reranker_skipped_reason,
        "gateway_elapsed_ms": gateway_elapsed_ms,
        "reranker_elapsed_ms": reranker_elapsed_ms,
        "postprocess_elapsed_ms": postprocess_elapsed_ms,
        "total_retrieval_elapsed_ms": round((time.monotonic() - retrieval_started) * 1000, 1),
        "reranker_coverage": (
            "complete"
            if reranker_scored_count == len(ranked_groups) and bool(ranked_groups)
            else "partial"
            if reranker_scored_count
            else "none"
        ),
        "reranker_scored_count": reranker_scored_count,
        "reranker_group_count": len(ranked_groups),
        "expanded_evidence_count": len(reranked),
        "source_embedding_status": source_meta.get("embedding_status"),
        "query_embedding_status": query_embedding_status,
        "query_embedding_trace": dict(query_embedding_trace or {}),
        "retrieval_contract_version": (
            gateway_bundle.trace.get("retrieval_contract_version") if gateway_bundle else None
        ),
        "authorization_scope_hash": (
            gateway_bundle.trace.get("authorization_scope_hash") if gateway_bundle else None
        ),
        "retrieval_receipt": retrieval_receipt if gateway_bundle else None,
        "parent_context_count": (
            len(gateway_bundle.parent_contexts) if gateway_bundle else 0
        ),
        "model_parent_context_count": attached_parent_context_count,
        "context_truncated": bool(
            gateway_bundle.trace.get("context_truncated") if gateway_bundle else False
        ),
        "explicit_clause_references": (
            list(gateway_bundle.trace.get("explicit_clause_references") or [])
            if gateway_bundle
            else []
        ),
        "explicit_clause_anchor_count": (
            int(gateway_bundle.trace.get("explicit_clause_anchor_count") or 0)
            if gateway_bundle
            else 0
        ),
        "limitations": list(dict.fromkeys(limitations)),
        "candidate_counts": {
            "approved": len(approved_hits),
            "ordinary_source": len(ordinary_hits),
            "document_source": len(source_hits),
        },
    }


def _call_answerability_model(
    context: dict[str, Any],
    *,
    response_json_schema: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=ANSWERABILITY_TASK,
        context=context,
        output_model=DocumentRagAnswerabilityResult,
        model_override=resolve_task_model(ANSWERABILITY_TASK),
        deterministic=True,
        response_json_schema=response_json_schema,
    )


def _default_answerability_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return _call_answerability_model(
        context,
        response_json_schema=DocumentRagAnswerabilityResult.model_json_schema(),
    )


def _json_answerability_retry_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return _call_answerability_model(context, response_json_schema=None)


def keep_retrieval_order(
    _query: str,
    documents: list[dict[str, Any]],
    *,
    top_k: int,
    text_key: str,
    score_key: str,
) -> list[dict[str, Any]]:
    """Keep the gateway's ranking without invoking the CPU cross-encoder."""
    del text_key, score_key
    return [dict(document) for document in documents[: max(0, int(top_k))]]


def _take_complete_retrieval_groups(
    candidates: list[dict[str, Any]],
    *,
    group_limit: int,
    atom_limit: int | None = None,
) -> list[dict[str, Any]]:
    """Bound model-visible evidence by complete retrieval groups.

    ``retrieval_group_id`` is attached when one semantic search hit hydrates to
    multiple canonical atoms.  The answerability window may omit a later group,
    but it must never expose only part of that group.  Legacy and direct hits do
    not carry a group id and therefore remain singleton groups.
    """

    limit = max(0, int(group_limit))
    if not candidates or limit <= 0:
        return []
    ordered_groups: list[list[dict[str, Any]]] = []
    group_indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        raw_group_id = str(candidate.get("retrieval_group_id") or "").strip()
        group_key = raw_group_id or f"__singleton__:{position}"
        group_index = group_indexes.get(group_key)
        if group_index is None:
            group_index = len(ordered_groups)
            group_indexes[group_key] = group_index
            ordered_groups.append([])
        ordered_groups[group_index].append(candidate)

    output: list[dict[str, Any]] = []
    max_atoms = None if atom_limit is None else max(0, int(atom_limit))
    for group in ordered_groups[:limit]:
        if max_atoms is not None and len(output) + len(group) > max_atoms:
            break
        output.extend(group)
    return output


def _drop_exclusively_conflicting_groups(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Hide groups that cannot support any constrained question unit.

    A group remains intact.  It is removed only when every member declares a
    hard-constraint conflict and no member declares a match for any unit.
    Thus one unit's conflict can never erase evidence that matches another
    unit, while models cannot choose a row the host already proved inapplicable.
    """

    groups: list[list[dict[str, Any]]] = []
    indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        raw_group_id = str(candidate.get("retrieval_group_id") or "").strip()
        key = raw_group_id or f"__singleton__:{position}"
        if key not in indexes:
            indexes[key] = len(groups)
            groups.append([])
        groups[indexes[key]].append(candidate)
    output: list[dict[str, Any]] = []
    for group in groups:
        has_match = any(item.get("constraint_matches") for item in group)
        all_conflict = all(item.get("constraint_conflicts") for item in group)
        if all_conflict and not has_match:
            continue
        output.extend(group)
    return output


def _retrieval_group_count(candidates: list[dict[str, Any]]) -> int:
    keys: set[str] = set()
    for position, candidate in enumerate(candidates):
        group_id = str(candidate.get("retrieval_group_id") or "").strip()
        keys.add(group_id or f"__singleton__:{position}")
    return len(keys)


def _candidate_groups(
    candidates: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Return retrieval groups in their frozen ranking order."""

    groups: list[list[dict[str, Any]]] = []
    indexes: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        group_id = str(candidate.get("retrieval_group_id") or "").strip()
        key = group_id or f"__singleton__:{position}"
        if key not in indexes:
            indexes[key] = len(groups)
            groups.append([])
        groups[indexes[key]].append(candidate)
    return groups


def _candidate_search_context(candidate: dict[str, Any]) -> str:
    parts = [
        str(candidate.get("text") or ""),
        " / ".join(str(item) for item in candidate.get("section_path") or []),
    ]
    if isinstance(candidate.get("parent_context"), dict):
        parts.append(str(candidate["parent_context"].get("text") or ""))
    return "\n".join(parts)


def _unit_has_constraint_conflict(
    candidate: dict[str, Any],
    unit_id: str,
) -> bool:
    return any(
        not isinstance(item, dict)
        or not str(item.get("unit_id") or "")
        or str(item.get("unit_id") or "") == unit_id
        for item in candidate.get("constraint_conflicts") or []
    )


def _literal_target_options(
    unit: dict[str, Any],
    candidates: list[dict[str, Any]],
    *,
    limit: int = 8,
) -> list[str]:
    """Offer retry targets that are literal in both question and evidence.

    These values are hints only.  They do not mutate the host plan and every
    resulting support still passes the normal quote/subject/source binder.
    """

    span = str(unit.get("question_span") or "")
    evidence = "\n".join(_candidate_search_context(item) for item in candidates)
    options: list[str] = []
    for value in [
        *list(unit.get("fact_targets") or []),
        *list(unit.get("context_qualifiers") or []),
    ]:
        text = str(value or "").strip()
        if text and text in span and text in evidence:
            options.append(text)

    # Planner fallback has no semantic axis.  Generate only question-literal
    # substrings that also occur verbatim in the focused evidence.  Longer
    # substrings rank first; interrogative/category phrases remain excluded by
    # the existing fallback target validator.
    if str(unit.get("origin") or "") == "host_semantic_fallback":
        options.extend(re.findall(r"[A-Za-z][A-Za-z0-9_.\-]{1,31}", span))
        cjk_runs = re.findall(r"[\u3400-\u9fff]{2,24}", span)
        for run in cjk_runs:
            upper = min(12, len(run))
            for size in range(upper, 1, -1):
                for start in range(0, len(run) - size + 1):
                    options.append(run[start:start + size])

    accepted: list[str] = []
    seen: set[str] = set()
    forbidden = {
        _normalize_target(value)
        for value in [
            *list(unit.get("requested_dimensions") or []),
            *[
                item.get("question_span")
                for item in [
                    *list(unit.get("source_constraints") or []),
                    *list(unit.get("hard_constraints") or []),
                ]
                if isinstance(item, dict)
            ],
        ]
        if str(value or "").strip()
    }
    for option in sorted(options, key=lambda value: (-len(str(value)), span.find(str(value)))):
        text = str(option or "").strip()
        key = _normalize_target(text)
        if (
            not text
            or key in seen
            or key in forbidden
            or text not in span
            or text not in evidence
            or _fallback_target_is_answer_category(text, span)
        ):
            continue
        seen.add(key)
        accepted.append(text)
        if len(accepted) >= max(1, int(limit)):
            break
    return accepted


def _dimension_signal_score(dimensions: list[str], normalized_context: str) -> int:
    """Rank answer-shaped evidence without treating it as proof.

    Retrieval often returns a topic paragraph ahead of the row that contains
    the requested threshold, duration, dose, or abnormal criterion.  Literal
    target overlap alone cannot distinguish them.  This generic score only
    changes the retry window; the selected quote still passes the normal
    binder and coverage checks.
    """

    score = 0
    for dimension in dimensions:
        normalized_dimension = _normalize_target(dimension)
        if not normalized_dimension:
            continue
        cjk = "".join(re.findall(r"[\u3400-\u9fff]", normalized_dimension))
        fragments = {
            cjk[index:index + 2]
            for index in range(max(0, len(cjk) - 1))
            if len(cjk[index:index + 2]) == 2
        }
        score += min(2, sum(fragment in normalized_context for fragment in fragments)) * 3
        if re.search(r"阈值|标准|剂量|疗程|比例|数值|范围|频率|时间", dimension):
            if re.search(r"(?:\d|[<>≤≥~～%％])", normalized_context):
                score += 8
    return score


def _focused_retry_candidates(
    candidates: list[dict[str, Any]],
    *,
    question_plan: dict[str, Any] | None,
    incomplete_units: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select 2-4 complete evidence groups per omitted unit.

    The first retry used to repeat the same broad evidence window.  Ranking by
    frozen unit literals makes the second attempt materially different while
    keeping source and hard-constraint boundaries host-owned.
    """

    units_by_id = {
        str(unit.get("unit_id") or ""): dict(unit)
        for unit in (question_plan or {}).get("units") or []
        if isinstance(unit, dict) and str(unit.get("unit_id") or "")
    }
    groups = _candidate_groups(candidates)
    selected_indexes: list[int] = []
    audits: list[dict[str, Any]] = []
    for incomplete in incomplete_units:
        unit_id = str(incomplete.get("unit_id") or "")
        unit = units_by_id.get(unit_id)
        if unit is None:
            continue
        required_docs = {
            str(source.get("doc_id") or "")
            for source in unit.get("source_constraints") or []
            if isinstance(source, dict) and str(source.get("doc_id") or "")
        }
        targets = [str(value) for value in unit.get("fact_targets") or [] if str(value)]
        qualifiers = [str(value) for value in unit.get("context_qualifiers") or [] if str(value)]
        dimensions = [str(value) for value in unit.get("requested_dimensions") or [] if str(value)]
        retrieval_terms = [str(value) for value in unit.get("retrieval_terms") or [] if str(value)]
        scored: list[tuple[int, int]] = []
        for index, group in enumerate(groups):
            group_docs = {str(item.get("doc_id") or "") for item in group}
            if required_docs and not (required_docs & group_docs):
                continue
            usable = [
                item for item in group
                if not _unit_has_constraint_conflict(item, unit_id)
            ]
            if not usable:
                continue
            context = _normalize_target("\n".join(
                _candidate_search_context(item) for item in usable
            ))
            target_hits = sum(_normalize_target(value) in context for value in targets)
            qualifier_hits = sum(_normalize_target(value) in context for value in qualifiers)
            dimension_hits = sum(_normalize_target(value) in context for value in dimensions)
            retrieval_hits = sum(_normalize_target(value) in context for value in retrieval_terms)
            if targets and not target_hits and not qualifier_hits:
                continue
            if not targets and retrieval_terms and retrieval_hits < min(2, len(retrieval_terms)):
                continue
            score = (
                target_hits * 20
                + qualifier_hits * 9
                + dimension_hits * 6
                + _dimension_signal_score(dimensions, context)
                + min(retrieval_hits, 8) * 2
                + (4 if required_docs & group_docs else 0)
            )
            scored.append((score, index))
        scored.sort(key=lambda item: (-item[0], item[1]))
        per_unit_limit = (
            4 if str(unit.get("answer_form") or "") in {"enumerate", "compare"}
            else 2
        )
        scored_indexes = [index for _score, index in scored]
        accepted_candidate_ids = {
            str(value) for value in incomplete.get("accepted_candidate_ids") or []
            if str(value or "")
        }
        chosen: list[int] = []

        # A semantic retry must keep the evidence already accepted by the
        # binder.  Otherwise a comparison retry can lose one side while trying
        # to fill the missing conclusion and simply repeat the same partial
        # answer with a different candidate window.
        for index in scored_indexes:
            if any(
                str(item.get("candidate_id") or "") in accepted_candidate_ids
                for item in groups[index]
            ):
                chosen.append(index)
                if len(chosen) >= per_unit_limit:
                    break

        # Source-constrained comparisons need at least one complete group from
        # every required source before the remaining ranking slots are filled.
        for required_doc_id in sorted(required_docs):
            if len(chosen) >= per_unit_limit:
                break
            if any(
                required_doc_id in {
                    str(item.get("doc_id") or "") for item in groups[index]
                }
                for index in chosen
            ):
                continue
            index = next((
                value for value in scored_indexes
                if value not in chosen
                and required_doc_id in {
                    str(item.get("doc_id") or "") for item in groups[value]
                }
            ), None)
            if index is not None:
                chosen.append(index)

        # A relation claim can require two different evidence groups from the
        # same source: one for the relation row and one for a citable
        # instance-to-class statement.  Ensure every literal participant is
        # visible per required source before filling the remaining rank slots.
        for required_doc_id in sorted(required_docs):
            for target in targets:
                if len(chosen) >= per_unit_limit:
                    break
                target_key = _normalize_target(target)
                if any(
                    required_doc_id in {
                        str(item.get("doc_id") or "") for item in groups[index]
                    }
                    and target_key in _normalize_target("\n".join(
                        _candidate_search_context(item) for item in groups[index]
                    ))
                    for index in chosen
                ):
                    continue
                index = next((
                    value for value in scored_indexes
                    if value not in chosen
                    and required_doc_id in {
                        str(item.get("doc_id") or "") for item in groups[value]
                    }
                    and target_key in _normalize_target("\n".join(
                        _candidate_search_context(item) for item in groups[value]
                    ))
                ), None)
                if index is not None:
                    chosen.append(index)

        for index in scored_indexes:
            if len(chosen) >= per_unit_limit:
                break
            if index not in chosen:
                chosen.append(index)
        for index in chosen:
            if index not in selected_indexes:
                selected_indexes.append(index)
        focused_for_unit = [item for index in chosen for item in groups[index]]
        audits.append({
            **dict(incomplete),
            "literal_target_options": _literal_target_options(
                unit,
                focused_for_unit,
            ),
            "focused_candidate_ids": [
                str(item.get("candidate_id") or "") for item in focused_for_unit
            ],
        })
    selected_indexes = selected_indexes[: max(4, min(8, len(incomplete_units) * 4))]
    return [item for index in selected_indexes for item in groups[index]], audits


_COMPOUND_CONNECTORS = frozenset("-‐‑‒–—―−/／+＋")
_FALLBACK_TARGET_OPERATOR_RE = re.compile(
    r"^(?:哪些|什么|何种|哪类|建议|差异|区别|相同点|不同点|"
    r"阈值|剂量|疗程|注意事项|要点|异常标准|高风险人群)$"
)
_FALLBACK_CONTEXT_ROLE_SUFFIX_RE = re.compile(r"(?:患者|患儿|人群|人员|个体|病例|对象)$")
_QUESTION_PREDICATE_RE = re.compile(
    r"^\s*(?:是\s*)?(?:什么|哪些|哪种|哪类|多少|如何|怎么|怎样|为何|为什么|是否|有何)"
)
_ENUMERATION_MARKER_RE = re.compile(r"(?:包括|如下|分为|有\s*[:：]|为\s*[:：])")
_CONTEXT_SENSITIVE_NUMERIC_DIMENSION_RE = re.compile(
    r"(?:阈值|标准|剂量|疗程|比例|数值|范围|频率|时间)$"
)


def _normalize_target(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = re.sub(r"\s+", " ", normalized).strip()
    # PDF/OCR text commonly inserts layout spaces at CJK/ASCII boundaries
    # (``抗 IFV 药物``).  Removing only those boundaries fixes identity
    # comparison without turning medical aliases or distinct Chinese words
    # into the same target.  The original quote remains byte-for-byte bound.
    normalized = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[a-z0-9])", "", normalized)
    normalized = re.sub(r"(?<=[a-z0-9])\s+(?=[\u3400-\u9fff])", "", normalized)
    return normalized


def _dimension_context_qualifier(dimension: str) -> str:
    text = str(dimension or "").strip()
    if not _CONTEXT_SENSITIVE_NUMERIC_DIMENSION_RE.search(text):
        return ""
    return _CONTEXT_SENSITIVE_NUMERIC_DIMENSION_RE.sub("", text).strip()


def _raw_substring(value: Any, container: Any) -> bool:
    needle = str(value or "")
    return bool(needle) and needle in str(container or "")


def _fallback_target_is_answer_category(target: str, question_span: str) -> bool:
    """Reject a literal answer slot without relying on a domain vocabulary.

    In ``药物A的适应证是什么`` the suffix ``适应证`` is immediately queried
    and another substantive phrase precedes it; it is the requested category,
    not the subject.  In ``PPI是什么`` no earlier subject exists, so ``PPI``
    remains eligible.  This grammar rule covers dosage, indications, adverse
    reactions and future categories without extending a medical blacklist.
    """

    value = str(target or "").strip()
    span = str(question_span or "")
    if not value or _FALLBACK_TARGET_OPERATOR_RE.fullmatch(value):
        return True
    start = 0
    while True:
        index = span.find(value, start)
        if index < 0:
            return False
        prefix = span[:index].strip(" ，,。；;！？?：:")
        suffix = span[index + len(value):]
        prefix = re.sub(r"^(?:请问|请说明|请列出|根据.+?[，,])", "", prefix).strip()
        if prefix and _QUESTION_PREDICATE_RE.match(suffix):
            return True
        start = index + max(1, len(value))


def _enumeration_items(value: Any) -> list[str]:
    """Extract an explicit list tail from one candidate sentence.

    This is deliberately narrow: only a visible enumeration marker plus a
    structural list delimiter creates a host completeness obligation.  Free
    prose is not guessed into a list.
    """

    text = str(value or "")
    marker = _ENUMERATION_MARKER_RE.search(text)
    if marker is None:
        return []
    sentence = re.split(r"[。！？?\n]", text[marker.end():], maxsplit=1)[0]
    parts = [
        part.strip(" ，,：:。；;、")
        for part in re.split(r"[、；;]", sentence)
        if part.strip(" ，,：:。；;、")
    ]
    return parts if len(parts) >= 2 else []


def _normalize_enumeration_coverage_text(value: Any) -> str:
    """Normalize formatting that must not create a missing-list-item signal.

    Source citations and PDF spacing are not answer content.  Removing Unicode
    punctuation also lets the host compare an item copied into prose without
    weakening the exact evidence binding used for the claim itself.
    """

    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = re.sub(r"\[[0-9\s,;\-\u2013\u2014]+\]", "", normalized)
    return "".join(
        char for char in normalized
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )


def _enumeration_item_is_covered(item: Any, claim_text: Any) -> bool:
    item_key = _normalize_enumeration_coverage_text(item)
    claim_key = _normalize_enumeration_coverage_text(claim_text)
    if not item_key:
        return True
    if item_key in claim_key:
        return True
    # Long copied list items may gain harmless grammatical particles when the
    # model turns a source fragment into a sentence (for example “基础疾病”
    # -> “基础疾病者”).  Require every source character to remain in
    # order; short labels still require exact presence, so 甲 can never be
    # satisfied by omitting it from a 甲/乙/丙 list.
    if len(item_key) < 8:
        return False
    cursor = iter(claim_key)
    return all(any(char == candidate for candidate in cursor) for char in item_key)


def _fact_subject_matches_target(subject: Any, target: Any) -> bool:
    """Prove lexical identity without aliases or domain-specific vocabulary.

    Exact normalized equality is preferred.  OCR/source wording may append a
    grammatical suffix (``PPI``/``PPIs``) or replace the tail of a compound
    noun while preserving its distinctive head (``儿童流感患儿`` /
    ``儿童流感高危人群``).  We accept only a long contiguous overlap covering
    most of the shorter phrase; semantic similarity alone never passes.
    """

    left = re.sub(r"[^\w\u3400-\u9fff]", "", _normalize_target(subject))
    right = re.sub(r"[^\w\u3400-\u9fff]", "", _normalize_target(target))
    if not left or not right:
        return False
    if left == right:
        return True
    previous = [0] * (len(right) + 1)
    longest = 0
    for left_char in left:
        current = [0]
        for index, right_char in enumerate(right, start=1):
            value = previous[index - 1] + 1 if left_char == right_char else 0
            current.append(value)
            longest = max(longest, value)
        previous = current
    shared_minimum = 4 if re.search(r"[\u3400-\u9fff]", left + right) else 3
    # A shared category head may legitimately be followed by a more specific
    # phrase, but a short common prefix must not collapse distinct compounds
    # (for example ``X药物`` and ``X联合制剂``).  Require the overlap to cover
    # nearly all of the shorter identity; explicit instance/context relations
    # handle the remaining cases.
    return longest >= shared_minimum and longest / min(len(left), len(right)) >= 0.8


def _classification_quote_proves_instance(subject: Any, target: Any, quote: Any) -> bool:
    """Require an explicit, citable class-membership statement."""

    subject_key = _normalize_target(subject)
    target_key = _normalize_target(target)
    quote_key = _normalize_target(quote)
    if not subject_key or not target_key or subject_key not in quote_key or target_key not in quote_key:
        return False
    left = min(quote_key.find(subject_key), quote_key.find(target_key))
    right = max(
        quote_key.find(subject_key) + len(subject_key),
        quote_key.find(target_key) + len(target_key),
    )
    bridge = quote_key[left:right]
    return bool(re.search(r"包括|包含|属于|分为|之一|例如|如[:：]", bridge))


def _expand_ordered_quote_span(value: Any, container: Any) -> str:
    """Recover one continuous source span from ordered table-field excerpts.

    Models sometimes omit unrelated middle columns while copying fields from
    one flattened table row.  Expansion is allowed only when every proposed
    semicolon-delimited fragment occurs verbatim and in order in the same
    candidate.  The returned value is therefore still a literal substring.
    """
    quote = str(value or "")
    source = str(container or "")
    if not quote or not source or quote in source:
        return quote
    fragments = [
        part.strip()
        for part in re.split(r"(?:[；;\n]+|\.{3,}|…+)", quote)
        if part.strip()
    ]
    if len(fragments) < 2:
        return quote
    cursor = 0
    first = -1
    end = -1
    for fragment in fragments:
        index = source.find(fragment, cursor)
        if index < 0:
            return quote
        if first < 0:
            first = index
        end = index + len(fragment)
        cursor = end
    return source[first:end] if first >= 0 and end > first else quote


def _recover_fragment_cover_span(value: Any, container: Any) -> str:
    """Recover one exact source span when a model reorders row-field excerpts.

    Flattened table rows often place the entity column after dosage columns,
    while a model naturally writes the entity first.  If every proposed field
    fragment occurs verbatim in the same candidate, the host returns the one
    continuous source slice covering all of them.  Missing or rewritten
    fragments are never accepted.
    """

    quote = str(value or "")
    source = str(container or "")
    if not quote or not source or quote in source:
        return quote
    fragments = [
        part.strip()
        for part in re.split(r"(?:[；;\n]+|\.{3,}|…+)", quote)
        if part.strip()
    ]
    if len(fragments) < 2:
        return quote
    locations: list[tuple[int, int]] = []
    for fragment in fragments:
        index = source.find(fragment)
        if index < 0:
            return quote
        locations.append((index, index + len(fragment)))
    return source[min(start for start, _end in locations):max(end for _start, end in locations)]


def _recover_layout_whitespace_quote(value: Any, container: Any) -> str:
    """Return the exact source span when only OCR/layout whitespace differs.

    The recovered value is always sliced from ``container``.  No punctuation,
    spelling, unit, or synonym normalization is allowed, so citation fidelity
    stays byte-for-byte auditable while PDF line wrapping no longer creates a
    false negative.
    """

    quote = str(value or "")
    source = str(container or "")
    if not quote or not source or quote in source:
        return quote
    compact_quote = "".join(char for char in quote if not char.isspace())
    if not compact_quote:
        return quote
    compact_source_chars: list[str] = []
    source_indexes: list[int] = []
    for index, char in enumerate(source):
        if char.isspace():
            continue
        compact_source_chars.append(char)
        source_indexes.append(index)
    compact_source = "".join(compact_source_chars)
    compact_start = compact_source.find(compact_quote)
    if compact_start < 0:
        return quote
    compact_end = compact_start + len(compact_quote) - 1
    return source[source_indexes[compact_start]:source_indexes[compact_end] + 1]


def _subject_is_compound_member(quote: str, subject: str) -> bool:
    """Reject a subject that is joined to another name through -, / or +."""

    start = 0
    while True:
        index = quote.find(subject, start)
        if index < 0:
            return False
        before = quote[:index].rstrip()
        after = quote[index + len(subject):].lstrip()
        if before and before[-1] in _COMPOUND_CONNECTORS and before[:-1].rstrip():
            return True
        if after and after[0] in _COMPOUND_CONNECTORS and after[1:].lstrip():
            return True
        start = index + max(1, len(subject))


def _dedupe_texts(values: list[str], *, container: str | None = None) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        key = _normalize_target(text)
        if not text or not key or key in seen:
            continue
        if container is not None and text not in container:
            continue
        seen.add(key)
        output.append(text)
    return output


def _validate_answerability_result(
    raw_result: dict[str, Any],
    *,
    question: str,
    visible_candidates: list[dict[str, Any]],
    question_plan: dict[str, Any] | None = None,
    constraint_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Bind claims to host-owned units, sources, constraints and exact text."""

    plan_units = [
        dict(item)
        for item in (question_plan or {}).get("units") or []
        if isinstance(item, dict) and str(item.get("unit_id") or "")
    ]
    if not plan_units:
        legacy_targets = _dedupe_texts(
            list(raw_result.get("question_targets") or []),
            container=question,
        )
        legacy_spans = list(dict.fromkeys(
            str(claim.get("question_span") or "").strip()
            for claim in [
                *list(raw_result.get("resolved_claims") or []),
                *list(raw_result.get("unresolved_claims") or []),
            ]
            if str(claim.get("question_span") or "").strip()
            and str(claim.get("question_span") or "").strip() in question
        ))
        if not legacy_spans:
            legacy_spans = [question]
        plan_units = []
        for index, span in enumerate(legacy_spans, start=1):
            span_targets = _dedupe_texts([
                str(claim.get("target_text") or "")
                for claim in list(raw_result.get("resolved_claims") or [])
                if (
                    str(claim.get("question_span") or "").strip() == span
                    or (
                        len(legacy_spans) == 1
                        and str(claim.get("target_text") or "") in span
                    )
                )
            ], container=span)
            plan_units.append({
                "unit_id": f"unit_{index}",
                "question_span": span,
                "start_offset": question.find(span),
                "end_offset": question.find(span) + len(span),
                "source_constraints": [],
                "fact_targets": span_targets or [
                    target for target in legacy_targets if target in span
                ] or legacy_targets or [span],
                "hard_constraints": [],
                "requested_dimensions": [],
                "origin": "legacy_fallback",
            })
    units_by_id = {str(item["unit_id"]): item for item in plan_units}
    unit_ids_by_span = {
        str(item.get("question_span") or ""): str(item["unit_id"])
        for item in plan_units
        if str(item.get("question_span") or "")
    }
    question_targets = _dedupe_texts([
        str(target)
        for unit in plan_units
        for target in unit.get("fact_targets") or []
    ])
    focus_terms = _dedupe_texts(
        list(raw_result.get("retrieval_focus_terms") or []),
        container=question,
    )
    candidates_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in visible_candidates
        if str(candidate.get("candidate_id") or "")
    }
    page_context_by_key: dict[tuple[str, Any], str] = {}
    for candidate in visible_candidates:
        page_key = (str(candidate.get("doc_id") or ""), candidate.get("page_no"))
        context_parts = [
            str(candidate.get("text") or ""),
            " / ".join(str(item) for item in candidate.get("section_path") or []),
        ]
        if isinstance(candidate.get("parent_context"), dict):
            context_parts.append(str(candidate["parent_context"].get("text") or ""))
        page_context_by_key[page_key] = _normalize_target("\n".join((
            page_context_by_key.get(page_key, ""),
            *context_parts,
        )))
    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, str]] = []
    selected_candidate_ids: list[str] = []
    seen_claims: set[str] = set()
    relation_counts = {
        "same": 0,
        "instance_of": 0,
        "related_other": 0,
        "uncertain": 0,
    }
    support_rejection_codes: list[str] = []
    unit_claims: dict[str, list[dict[str, Any]]] = {
        unit_id: [] for unit_id in units_by_id
    }
    unit_unresolved: dict[str, list[dict[str, Any]]] = {
        unit_id: [] for unit_id in units_by_id
    }

    def reject(code: str) -> None:
        if code and code not in support_rejection_codes:
            support_rejection_codes.append(code)

    for claim in list(raw_result.get("resolved_claims") or []):
        claim_text = str(claim.get("text") or "").strip()
        claim_key = _normalize_target(claim_text)
        if not claim_text or not claim_key or claim_key in seen_claims:
            continue
        seen_claims.add(claim_key)
        proposed_unit_id = str(claim.get("unit_id") or "").strip()
        question_span = str(claim.get("question_span") or "").strip()
        unit_id = proposed_unit_id if proposed_unit_id in units_by_id else unit_ids_by_span.get(question_span, "")
        if not unit_id and len(plan_units) == 1:
            unit_id = str(plan_units[0]["unit_id"])
        unit = units_by_id.get(unit_id)
        if unit is None:
            reject("question_unit_unknown")
            continue
        question_span = str(unit.get("question_span") or "")
        fact_targets = _dedupe_texts([
            str(value) for value in unit.get("fact_targets") or []
        ])
        # The semantic planner may fail independently of retrieval.  In the
        # explicit host fallback mode, the answer model may identify one
        # minimal target copied literally from this frozen question unit.  It
        # still has to pass the same exact-subject, exact-quote, source and
        # hard-constraint checks below; no alias or model-only entity is
        # trusted.  Normal planned units remain closed to model-added targets.
        is_semantic_fallback = (
            str(unit.get("origin") or "") == "host_semantic_fallback"
        )
        proposed_targets = _dedupe_texts(
            [str(claim.get("target_text") or "")],
            container=question_span,
        )
        if is_semantic_fallback:
            forbidden_literals = [
                str(item.get("question_span") or "")
                for item in [
                    *list(unit.get("source_constraints") or []),
                    *list(unit.get("hard_constraints") or []),
                ]
                if isinstance(item, dict) and str(item.get("question_span") or "")
            ]
            accepted_targets: list[str] = []
            for proposed_target in proposed_targets:
                if _fallback_target_is_answer_category(proposed_target, question_span):
                    reject("answer_category_as_target")
                    continue
                if any(
                    proposed_target in literal or literal in proposed_target
                    for literal in forbidden_literals
                ):
                    continue
                accepted_targets.append(proposed_target)
                role_stripped = _FALLBACK_CONTEXT_ROLE_SUFFIX_RE.sub("", proposed_target).strip()
                if len(role_stripped) >= 2 and role_stripped in question_span:
                    accepted_targets.append(role_stripped)
            fact_targets = _dedupe_texts([*fact_targets, *accepted_targets])
        proposed_target_key = _normalize_target(str(claim.get("target_text") or ""))
        claim_target = next(
            (
                target for target in fact_targets
                if _normalize_target(target) == proposed_target_key
            ),
            "",
        )
        if not claim_target and len(fact_targets) == 1 and not proposed_target_key:
            claim_target = fact_targets[0]
        if fact_targets and not claim_target:
            reject("claim_target_unbound")
            unresolved_item = {
                "unit_id": unit_id,
                "text": claim_text,
                "question_span": question_span,
                "reason": "回答未绑定到宿主计划中的明确事实对象",
            }
            unresolved.append(unresolved_item)
            unit_unresolved[unit_id].append(unresolved_item)
            continue
        context_qualifiers = _dedupe_texts([
            str(value) for value in unit.get("context_qualifiers") or []
        ])
        binding_targets = [claim_target] if claim_target else fact_targets
        if is_semantic_fallback and claim_target:
            role_stripped_target = _FALLBACK_CONTEXT_ROLE_SUFFIX_RE.sub("", claim_target).strip()
            if len(role_stripped_target) >= 2 and role_stripped_target in question_span:
                binding_targets = _dedupe_texts([*binding_targets, role_stripped_target])
        target_keys = {_normalize_target(value) for value in binding_targets}
        requested_dimensions = _dedupe_texts([
            str(value) for value in unit.get("requested_dimensions") or []
        ])
        answered_dimensions = [
            value
            for value in _dedupe_texts([
                str(item) for item in claim.get("answered_dimensions") or []
            ])
            if _normalize_target(value) in {
                _normalize_target(item) for item in requested_dimensions
            }
        ]
        valid_supports: list[dict[str, Any]] = []
        proposed_supports = list(claim.get("supports") or [])
        for support in proposed_supports:
            relation = str(support.get("subject_relation") or "uncertain")
            relation = "same" if relation == "same_target" else relation
            if relation not in {*relation_counts, "contextual_same"}:
                relation = "uncertain"
            candidate_id = str(support.get("candidate_id") or "")
            quote = str(support.get("exact_quote") or "")
            subject = str(support.get("fact_subject") or "")
            candidate = candidates_by_id.get(candidate_id)
            host_relation = relation
            if candidate is None:
                reject("candidate_unknown_or_not_visible")
                host_relation = "uncertain"
            else:
                quote = _expand_ordered_quote_span(quote, candidate.get("text"))
                quote = _recover_fragment_cover_span(quote, candidate.get("text"))
                quote = _recover_layout_whitespace_quote(quote, candidate.get("text"))
            if is_semantic_fallback and candidate is not None:
                literal_target = next(
                    (
                        target for target in binding_targets
                        if _raw_substring(target, quote)
                    ),
                    "",
                )
                if literal_target and not any(
                    _fact_subject_matches_target(subject, target)
                    for target in binding_targets
                ):
                    subject = literal_target
                    relation = "same"
                    host_relation = "same"
            required_doc_ids = {
                str(item.get("doc_id") or "")
                for item in unit.get("source_constraints") or []
                if isinstance(item, dict) and str(item.get("doc_id") or "")
            }
            if (
                candidate is not None
                and required_doc_ids
                and str(candidate.get("doc_id") or "") not in required_doc_ids
            ):
                reject("source_constraint_mismatch")
                host_relation = "uncertain"
            conflicts = list((candidate or {}).get("constraint_conflicts") or [])
            if any(
                not isinstance(item, dict)
                or not str(item.get("unit_id") or "")
                or str(item.get("unit_id")) == unit_id
                for item in conflicts
            ):
                reject("hard_constraint_violation")
                host_relation = "uncertain"
            if candidate is not None and not _raw_substring(quote, candidate.get("text")):
                reject("quote_not_found")
                host_relation = "uncertain"
            elif candidate is not None and not _raw_substring(subject, quote):
                reject("subject_not_in_quote")
                host_relation = "uncertain"
            elif candidate is not None and _subject_is_compound_member(quote, subject):
                reject("compound_subject_mismatch")
                host_relation = "related_other"
            elif candidate is not None and relation == "contextual_same":
                qualifier_matches = any(
                    _fact_subject_matches_target(subject, qualifier)
                    for qualifier in context_qualifiers
                )
                page_context = page_context_by_key.get(
                    (str(candidate.get("doc_id") or ""), candidate.get("page_no")),
                    "",
                )
                target_is_locally_bound = any(
                    target_key and target_key in page_context
                    for target_key in target_keys
                )
                if qualifier_matches and target_is_locally_bound:
                    host_relation = "same"
                else:
                    reject("contextual_subject_unproven")
                    host_relation = "uncertain"
            elif candidate is not None and relation == "same":
                if not any(
                    _fact_subject_matches_target(subject, target)
                    for target in binding_targets
                ):
                    reject("fact_subject_not_same")
                    host_relation = "uncertain"
            elif candidate is not None and relation == "instance_of":
                context_parts = [
                    str(candidate.get("text") or ""),
                    " / ".join(str(item) for item in candidate.get("section_path") or []),
                ]
                if isinstance(candidate.get("parent_context"), dict):
                    context_parts.append(str(candidate["parent_context"].get("text") or ""))
                normalized_context = _normalize_target("\n".join(context_parts))
                same_source_classification = any(
                    (
                        (other_candidate := candidates_by_id.get(
                            str(other_support.get("candidate_id") or "")
                        )) is not None
                        and str(other_candidate.get("doc_id") or "")
                        == str(candidate.get("doc_id") or "")
                        and _raw_substring(
                            str(other_support.get("exact_quote") or ""),
                            other_candidate.get("text"),
                        )
                        and any(
                            _classification_quote_proves_instance(
                                subject,
                                target,
                                other_support.get("exact_quote"),
                            )
                            for target in binding_targets
                        )
                    )
                    for other_support in proposed_supports
                    if isinstance(other_support, dict)
                )
                linked_classification = next(
                    (
                        (other_candidate, target)
                        for other_candidate in candidates_by_id.values()
                        if str(other_candidate.get("doc_id") or "")
                        == str(candidate.get("doc_id") or "")
                        for target in binding_targets
                        if _classification_quote_proves_instance(
                            subject,
                            target,
                            other_candidate.get("text"),
                        )
                    ),
                    None,
                )
                classification_proven = (
                    same_source_classification
                    or linked_classification is not None
                )
                context_proven = any(
                    target and target in normalized_context for target in target_keys
                )
                if (
                    bool(unit.get("relation_frames"))
                    and not classification_proven
                ) or (
                    not unit.get("relation_frames")
                    and not context_proven
                    and not classification_proven
                ):
                    reject("instance_relation_unproven")
                    host_relation = "uncertain"
            elif candidate is not None and relation in {"related_other", "uncertain"}:
                reject("fact_subject_relation_unusable")
            relation_counts[host_relation] += 1
            if host_relation not in {"same", "instance_of"}:
                continue
            if relation == "instance_of" and linked_classification is not None:
                classification_candidate, classification_target = linked_classification
                classification_id = str(classification_candidate.get("candidate_id") or "")
                if classification_id and all(
                    str(item.get("candidate_id") or "") != classification_id
                    for item in valid_supports
                ):
                    valid_supports.append({
                        "candidate_id": classification_id,
                        "exact_quote": str(classification_candidate.get("text") or ""),
                        "fact_subject": classification_target,
                        "subject_relation": "same",
                    })
                    if classification_id not in selected_candidate_ids:
                        selected_candidate_ids.append(classification_id)
            valid_supports.append(
                {
                    "candidate_id": candidate_id,
                    "exact_quote": quote,
                    "fact_subject": subject,
                    "subject_relation": host_relation,
                }
            )
            if candidate_id not in selected_candidate_ids:
                selected_candidate_ids.append(candidate_id)
        if valid_supports:
            support_context = _normalize_target("\n".join(
                str(item.get("exact_quote") or "") for item in valid_supports
            ))
            grounded_dimensions: list[str] = []
            for dimension in answered_dimensions:
                qualifier = _dimension_context_qualifier(dimension)
                if qualifier and _normalize_target(qualifier) not in support_context:
                    reject("dimension_context_unproven")
                    continue
                grounded_dimensions.append(dimension)
            answered_dimensions = grounded_dimensions
            claim_id = hashlib.sha256(
                f"{unit_id}\n{claim_text}".encode("utf-8")
            ).hexdigest()[:16]
            resolved_claim = {
                "claim_id": claim_id,
                "unit_id": unit_id,
                "text": claim_text,
                "question_span": question_span,
                "fact_targets": [claim_target] if claim_target else [],
                "target_text": claim_target,
                "answered_dimensions": answered_dimensions,
                "supports": valid_supports,
            }
            resolved.append(resolved_claim)
            unit_claims[unit_id].append(resolved_claim)
        else:
            missing = {
                "unit_id": unit_id,
                "text": claim_text,
                "question_span": question_span,
                "reason": "未找到可逐字回查且满足来源与条件约束的证据",
            }
            unresolved.append(missing)
            unit_unresolved[unit_id].append(missing)

    for claim in list(raw_result.get("unresolved_claims") or []):
        text = str(claim.get("text") or "").strip()
        key = _normalize_target(text)
        if not text or not key or key in seen_claims:
            continue
        seen_claims.add(key)
        proposed_unit_id = str(claim.get("unit_id") or "").strip()
        question_span = str(claim.get("question_span") or "").strip()
        unit_id = proposed_unit_id if proposed_unit_id in units_by_id else unit_ids_by_span.get(question_span, "")
        if not unit_id and len(plan_units) == 1:
            unit_id = str(plan_units[0]["unit_id"])
        unit = units_by_id.get(unit_id)
        if unit is None:
            reject("question_unit_unknown")
            continue
        item = {
            "unit_id": unit_id,
            "text": text,
            "question_span": str(unit.get("question_span") or ""),
            "reason": str(claim.get("reason") or "文献候选未充分支持").strip(),
        }
        unresolved.append(item)
        unit_unresolved[unit_id].append(item)

    comparison_items: list[dict[str, Any]] = []
    for item in list(raw_result.get("comparison_items") or []):
        unit_id = str(item.get("unit_id") or "")
        unit = units_by_id.get(unit_id)
        kind = str(item.get("kind") or "")
        text = str(item.get("text") or "").strip()
        basis_ids = list(dict.fromkeys(
            str(value) for value in item.get("basis_candidate_ids") or []
            if str(value or "")
        ))
        valid_unit_candidate_ids = {
            str(support.get("candidate_id") or "")
            for claim in unit_claims.get(unit_id, [])
            for support in claim.get("supports") or []
        }
        required_doc_ids = {
            str(source.get("doc_id") or "")
            for source in (unit or {}).get("source_constraints") or []
            if isinstance(source, dict) and str(source.get("doc_id") or "")
        }
        basis_doc_ids = {
            str(candidates_by_id.get(candidate_id, {}).get("doc_id") or "")
            for candidate_id in basis_ids
        }
        requested_modes = {
            str(mode)
            for frame in (unit or {}).get("relation_frames") or []
            if isinstance(frame, dict)
            for mode in frame.get("comparison_modes") or []
        }
        basis_instance_subjects = {
            str(support.get("fact_subject") or "")
            for claim in unit_claims.get(unit_id, [])
            for support in claim.get("supports") or []
            if str(support.get("candidate_id") or "") in basis_ids
            and str(support.get("subject_relation") or "") == "instance_of"
            and str(support.get("fact_subject") or "")
        }
        normalized_comparison_text = _normalize_target(text)
        normalized_targets = [
            re.escape(_normalize_target(value))
            for value in (unit or {}).get("fact_targets") or []
            if _normalize_target(value)
        ]
        target_pattern = "(?:" + "|".join(normalized_targets) + ")" if normalized_targets else r"(?!)"
        # Quantifiers over the compared sources (for example, "两份来源均认为")
        # do not widen an instance into its parent class.  Only quantifiers
        # syntactically attached to a fact target are class-scope claims.
        has_universal_scope = bool(
            re.search(
                rf"(?:所有|全部|任何|每(?:个|种|项|一)?)\s*(?:的)?[^，。；;]{{0,8}}{target_pattern}",
                normalized_comparison_text,
            )
            or re.search(
                rf"{target_pattern}[^，。；;]{{0,8}}(?:均|全部|一律|都)",
                normalized_comparison_text,
            )
        )
        has_existential_scope = bool(
            re.search(r"至少|存在|部分|并非所有|未一概|并非一概", text)
        )
        has_explicit_scope_contrast = bool(
            re.search(r"(?:而|但|相比|范围不同|分别|仅|具体实例)", text)
            and all(subject in text for subject in basis_instance_subjects)
        )
        preserves_instance_scope = (
            not basis_instance_subjects
            or (
                (
                    all(subject in text for subject in basis_instance_subjects)
                    or has_existential_scope
                )
                and (
                    not has_universal_scope
                    or has_explicit_scope_contrast
                )
            )
        )
        source_aggregate = bool(
            re.search(r"(?:两|二|2)\s*份?.{0,12}(?:都|均)", text)
        )
        topic_only_predicate = bool(
            re.search(r"关注|涉及|讨论|评估|评价|给出|提供|描述|说明", text)
        )
        substantive_shared_action = bool(
            re.search(
                r"无需|不必|不需要|不推荐|不鼓励|避免|禁止|禁用|慎用|"
                r"允许|可以|不可|不能|不得|应当|必须|调整|监测|选择|"
                r"维持|停用|启用",
                text,
            )
        )
        shared_topic_only = bool(
            kind == "similarity"
            and source_aggregate
            and topic_only_predicate
            and not substantive_shared_action
        )
        if (
            unit is None
            or kind not in {"similarity", "difference"}
            or (requested_modes and kind not in requested_modes)
            or not text
            or not basis_ids
            or not set(basis_ids).issubset(valid_unit_candidate_ids)
            or (required_doc_ids and not required_doc_ids.issubset(basis_doc_ids))
            or not preserves_instance_scope
            or shared_topic_only
        ):
            reject(
                "comparison_shared_topic_only"
                if shared_topic_only else "comparison_basis_unproven"
            )
            continue
        basis_claim_ids = list(dict.fromkeys(
            str(claim.get("claim_id") or "")
            for claim in unit_claims.get(unit_id, [])
            if str(claim.get("claim_id") or "")
            and any(
                str(support.get("candidate_id") or "") in basis_ids
                for support in claim.get("supports") or []
            )
        ))
        comparison_items.append({
            "unit_id": unit_id,
            "kind": kind,
            "text": text,
            "basis_candidate_ids": basis_ids,
            "basis_claim_ids": basis_claim_ids,
        })

    unit_outcomes: list[dict[str, Any]] = []
    for unit in plan_units:
        unit_id = str(unit["unit_id"])
        claims = unit_claims[unit_id]
        fact_targets = _dedupe_texts([
            str(value) for value in unit.get("fact_targets") or []
        ])
        if not fact_targets and str(unit.get("origin") or "") == "host_semantic_fallback":
            fact_targets = _dedupe_texts([
                str(claim.get("target_text") or "") for claim in claims
            ])
        dimensions = _dedupe_texts([
            str(value) for value in unit.get("requested_dimensions") or []
        ])
        candidate_pool = list(constraint_candidates or candidates_by_id.values())
        required_doc_ids = {
            str(item.get("doc_id") or "")
            for item in unit.get("source_constraints") or []
            if isinstance(item, dict) and str(item.get("doc_id") or "")
        }
        has_required_source = not required_doc_ids or all(
            any(str(candidate.get("doc_id") or "") == doc_id for candidate in candidate_pool)
            for doc_id in required_doc_ids
        )
        adopted_doc_ids = {
            str(candidates_by_id.get(str(support.get("candidate_id") or ""), {}).get("doc_id") or "")
            for claim in claims
            for support in claim.get("supports") or []
        }
        has_required_source_support = not required_doc_ids or required_doc_ids.issubset(adopted_doc_ids)

        relation_frames = [
            dict(frame) for frame in unit.get("relation_frames") or []
            if isinstance(frame, dict) and str(frame.get("relation_id") or "")
        ]
        target_axis = (
            [str(frame["relation_id"]) for frame in relation_frames]
            if relation_frames else (fact_targets or ["__unit__"])
        )
        dimension_axis = dimensions or ["__fact__"]
        source_axis = sorted(required_doc_ids) or ["__any_source__"]
        required_cells = {
            (_normalize_target(target), _normalize_target(dimension), source_id)
            for target in target_axis
            for dimension in dimension_axis
            for source_id in source_axis
        }
        covered_cells: set[tuple[str, str, str]] = set()
        for claim in claims:
            claim_target = str(claim.get("target_text") or "") or "__unit__"
            claim_dimensions = list(claim.get("answered_dimensions") or []) or (
                ["__fact__"] if not dimensions else []
            )
            claim_doc_ids = {
                str(candidates_by_id.get(str(support.get("candidate_id") or ""), {}).get("doc_id") or "")
                for support in claim.get("supports") or []
            }
            claim_sources = (
                sorted(required_doc_ids & claim_doc_ids)
                if required_doc_ids
                else (["__any_source__"] if claim.get("supports") else [])
            )
            for dimension in claim_dimensions:
                for source_id in claim_sources:
                    if not relation_frames:
                        covered_cells.add((
                            _normalize_target(claim_target),
                            _normalize_target(dimension),
                            source_id,
                        ))
                        continue
                    source_supports = [
                        support for support in claim.get("supports") or []
                        if source_id == "__any_source__"
                        or str(candidates_by_id.get(
                            str(support.get("candidate_id") or ""), {}
                        ).get("doc_id") or "") == source_id
                    ]
                    for frame in relation_frames:
                        participants = [
                            str(value) for value in frame.get("participants") or []
                            if str(value or "")
                        ]
                        participants_bound = all(
                            any(
                                _fact_subject_matches_target(
                                    support.get("fact_subject"), participant
                                )
                                or _normalize_target(participant) in _normalize_target(
                                    support.get("exact_quote")
                                )
                                for support in source_supports
                            )
                            for participant in participants
                        )
                        if participants_bound:
                            covered_cells.add((
                                _normalize_target(frame["relation_id"]),
                                _normalize_target(dimension),
                                source_id,
                            ))
        missing_cells = sorted(required_cells - covered_cells)
        answered_dimension_keys = {
            dimension_key
            for _target_key, dimension_key, _source_id in required_cells
            if all(
                (target_key, dimension_key, source_id) in covered_cells
                for target_key, candidate_dimension, source_id in required_cells
                if candidate_dimension == dimension_key
            )
        }
        dimension_outcomes = [
            {
                "dimension": dimension,
                "status": "answered"
                if _normalize_target(dimension) in answered_dimension_keys
                else "unsupported",
            }
            for dimension in dimensions
        ]

        enumeration_candidates: list[dict[str, Any]] = []
        if str(unit.get("answer_form") or "") == "enumerate":
            for candidate in candidates_by_id.values():
                doc_id = str(candidate.get("doc_id") or "")
                if required_doc_ids and doc_id not in required_doc_ids:
                    continue
                if _unit_has_constraint_conflict(candidate, unit_id):
                    continue
                context = _normalize_target(_candidate_search_context(candidate))
                target_hit = any(
                    _normalize_target(value) in context for value in fact_targets
                )
                qualifier_hit = any(
                    _normalize_target(value) in context
                    for value in unit.get("context_qualifiers") or []
                    if str(value or "")
                )
                dimension_hit = any(
                    _normalize_target(value) in context for value in dimensions
                )
                has_list_marker = bool(
                    _ENUMERATION_MARKER_RE.search(str(candidate.get("text") or ""))
                )
                if target_hit and (
                    qualifier_hit
                    or dimension_hit
                    or has_list_marker
                    or not (unit.get("context_qualifiers") or dimensions)
                ):
                    enumeration_candidates.append(candidate)
        enumeration_items = _dedupe_texts([
            item
            for candidate in enumeration_candidates
            for item in _enumeration_items(candidate.get("text"))
        ])
        combined_claim_text = "\n".join(
            str(claim.get("text") or "") for claim in claims
        )
        missing_enumeration_items = [
            item for item in enumeration_items
            if not _enumeration_item_is_covered(item, combined_claim_text)
        ]
        enumeration_complete = (
            str(unit.get("answer_form") or "") != "enumerate"
            or not enumeration_items
            or not missing_enumeration_items
        )
        comparison_complete = True
        if str(unit.get("answer_form") or "") == "compare":
            combined_comparison_text = "\n".join(
                str(claim.get("text") or "") for claim in claims
            )
            requested_modes = {
                str(mode)
                for frame in relation_frames
                for mode in frame.get("comparison_modes") or []
            }
            has_similarity = bool(re.search(r"相同|一致|共同|均|都|同样", combined_comparison_text))
            has_difference = bool(re.search(r"不同|差异|但|而|相比|较|分别", combined_comparison_text))
            if relation_frames:
                proven_modes = {
                    str(item.get("kind") or "")
                    for item in comparison_items
                    if str(item.get("unit_id") or "") == unit_id
                }
                comparison_complete = (
                    has_required_source_support
                    and requested_modes.issubset(proven_modes)
                )
            else:
                comparison_complete = (
                    has_required_source_support
                    and ("similarity" not in requested_modes or has_similarity)
                    and ("difference" not in requested_modes or has_difference)
                    and (bool(requested_modes) or has_similarity or has_difference)
                )
        constraint_evidence = [
            candidate
            for candidate in candidate_pool
            if any(
                isinstance(match, dict)
                and str(match.get("unit_id") or "") == unit_id
                for match in candidate.get("constraint_matches") or []
            )
            or any(
                not isinstance(conflict, dict)
                or not str(conflict.get("unit_id") or "")
                or str(conflict.get("unit_id")) == unit_id
                for conflict in candidate.get("constraint_conflicts") or []
            )
        ]
        has_constraint_match = any(
            any(
                isinstance(match, dict)
                and str(match.get("unit_id") or "") == unit_id
                for match in candidate.get("constraint_matches") or []
            )
            for candidate in constraint_evidence
        )
        all_constraint_evidence_conflicts = bool(constraint_evidence) and not has_constraint_match
        completion_reason_codes: list[str] = []
        if missing_cells:
            completion_reason_codes.append("coverage_cell_unanswered")
        if not has_required_source_support:
            completion_reason_codes.append("required_source_no_support")
        if not enumeration_complete:
            completion_reason_codes.append("enumeration_incomplete")
        if not comparison_complete:
            completion_reason_codes.append("comparison_conclusion_missing")
        if claims and not completion_reason_codes:
            status = "answered"
            reason_codes = []
        elif claims:
            status = "partial"
            reason_codes = completion_reason_codes or ["requested_dimension_unanswered"]
        elif not has_required_source:
            status = "source_blocked"
            reason_codes = ["required_source_no_support"]
        elif all_constraint_evidence_conflicts:
            status = "constraint_blocked"
            reason_codes = ["hard_constraint_violation"]
        else:
            status = "unsupported"
            reason_codes = ["unit_not_supported"]
        unit_outcomes.append({
            "unit_id": unit_id,
            "question_span": str(unit.get("question_span") or ""),
            "status": status,
            "claim_ids": [
                hashlib.sha256(str(claim.get("text") or "").encode("utf-8")).hexdigest()[:16]
                for claim in claims
            ],
            "dimension_outcomes": dimension_outcomes,
            "coverage": {
                "required_cell_count": len(required_cells),
                "covered_cell_count": len(required_cells & covered_cells),
                "missing_cells": [
                    {"target": target, "dimension": dimension, "doc_id": source_id}
                    for target, dimension, source_id in missing_cells
                ],
                "missing_enumeration_items": missing_enumeration_items,
                "comparison_complete": comparison_complete,
            },
            "reason_codes": reason_codes,
        })

    statuses = [str(item.get("status") or "unsupported") for item in unit_outcomes]
    answered_unit_ids = {
        str(item.get("unit_id") or "")
        for item in unit_outcomes
        if str(item.get("status") or "") == "answered"
    }
    unresolved = [
        item for item in unresolved
        if str(item.get("unit_id") or "") not in answered_unit_ids
    ]
    hint = str(raw_result.get("disposition_hint") or "none")
    if hint == "needs_clarification":
        answerability: Answerability = "needs_clarification"
    elif hint == "conflict" and resolved:
        answerability = "conflict"
    elif statuses and all(status == "answered" for status in statuses):
        answerability = "direct"
    elif any(status in {"answered", "partial"} for status in statuses):
        answerability = "partial"
    elif "constraint_blocked" in statuses:
        answerability = "constraint_blocked"
    elif "source_blocked" in statuses:
        answerability = "source_blocked"
    else:
        if not list(raw_result.get("resolved_claims") or []):
            reject("model_returned_no_support")
        answerability = "none"
    claim_texts = [
        *[item["text"] for item in comparison_items],
        *[item["text"] for item in resolved],
    ]
    answer_text = (
        claim_texts[0]
        if len(claim_texts) == 1
        else "\n".join(f"{index}. {text}" for index, text in enumerate(claim_texts, start=1))
    )
    unanswered_spans = [
        str(item.get("question_span") or "")
        for item in unit_outcomes
        if str(item.get("status") or "") != "answered"
    ]
    missing_information = "；".join(dict.fromkeys(unanswered_spans))[:2000]
    question_targets = _dedupe_texts([
        *question_targets,
        *[
            str(target)
            for claim in resolved
            for target in claim.get("fact_targets") or []
        ],
    ])
    return {
        "answerability": answerability,
        "answer_text": answer_text,
        "selected_candidate_ids": selected_candidate_ids,
        "missing_information": missing_information,
        "clarifying_question": (
            str(raw_result.get("clarifying_question") or "").strip()
            if answerability == "needs_clarification"
            else ""
        ),
        "question_targets": question_targets,
        "retrieval_focus_terms": focus_terms,
        "resolved_claims": resolved,
        "unresolved_claims": unresolved,
        "comparison_items": comparison_items,
        "unit_outcomes": unit_outcomes,
        "unanswered_question_spans": list(dict.fromkeys(unanswered_spans)),
        "object_relation_counts": relation_counts,
        "support_rejection_codes": support_rejection_codes[:8],
    }


def _incomplete_units_with_visible_signal(
    decision: dict[str, Any],
    *,
    visible_candidates: list[dict[str, Any]],
    question_plan: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Find omitted units for which the current evidence window has anchors.

    This is only a retry trigger, never proof that a claim is true.  The second
    model result still passes the full quote/subject/source/constraint binder.
    """

    units_by_id = {
        str(unit.get("unit_id") or ""): unit
        for unit in (question_plan or {}).get("units") or []
        if isinstance(unit, dict) and str(unit.get("unit_id") or "")
    }
    incomplete = {
        str(outcome.get("unit_id") or ""): outcome
        for outcome in decision.get("unit_outcomes") or []
        if isinstance(outcome, dict)
        and str(outcome.get("status") or "") != "answered"
        and str(outcome.get("unit_id") or "")
    }
    output: list[dict[str, Any]] = []
    for unit_id, outcome in incomplete.items():
        unit = units_by_id.get(unit_id)
        if unit is None:
            continue
        required_doc_ids = {
            str(source.get("doc_id") or "")
            for source in unit.get("source_constraints") or []
            if isinstance(source, dict) and str(source.get("doc_id") or "")
        }
        anchors = [
            str(value).strip()
            for value in (
                unit.get("fact_targets")
                or unit.get("retrieval_terms")
                or []
            )
            if str(value).strip()
        ]
        if not anchors:
            continue
        signaled_doc_ids: set[str] = set()
        for candidate in visible_candidates:
            doc_id = str(candidate.get("doc_id") or "")
            if required_doc_ids and doc_id not in required_doc_ids:
                continue
            if any(
                not isinstance(conflict, dict)
                or not str(conflict.get("unit_id") or "")
                or str(conflict.get("unit_id") or "") == unit_id
                for conflict in candidate.get("constraint_conflicts") or []
            ):
                continue
            normalized_text = _normalize_target(candidate.get("text"))
            hit_count = sum(
                1 for anchor in anchors
                if _normalize_target(anchor) in normalized_text
            )
            required_hits = 1 if unit.get("fact_targets") else min(2, len(anchors))
            if hit_count >= required_hits:
                signaled_doc_ids.add(doc_id)
        if signaled_doc_ids and (
            not required_doc_ids or bool(required_doc_ids & signaled_doc_ids)
        ):
            requested_comparison_modes = {
                str(mode)
                for frame in unit.get("relation_frames") or []
                if isinstance(frame, dict)
                for mode in frame.get("comparison_modes") or []
                if str(mode or "")
            }
            proven_comparison_modes = {
                str(item.get("kind") or "")
                for item in decision.get("comparison_items") or []
                if isinstance(item, dict)
                and str(item.get("unit_id") or "") == unit_id
                and str(item.get("kind") or "")
            }
            output.append({
                "unit_id": unit_id,
                "question_span": str(unit.get("question_span") or ""),
                "reason_codes": list(outcome.get("reason_codes") or []),
                "missing_dimensions": [
                    str(item.get("dimension") or "")
                    for item in outcome.get("dimension_outcomes") or []
                    if isinstance(item, dict)
                    and str(item.get("status") or "") != "answered"
                    and str(item.get("dimension") or "")
                ],
                "missing_cells": list(
                    (outcome.get("coverage") or {}).get("missing_cells") or []
                ),
                "required_source_doc_ids": sorted(required_doc_ids),
                "signaled_source_doc_ids": sorted(signaled_doc_ids),
                "missing_comparison_modes": sorted(
                    requested_comparison_modes - proven_comparison_modes
                ),
                "accepted_candidate_ids": list(dict.fromkeys(
                    str(support.get("candidate_id") or "")
                    for claim in decision.get("resolved_claims") or []
                    if isinstance(claim, dict)
                    and str(claim.get("unit_id") or "") == unit_id
                    for support in claim.get("supports") or []
                    if isinstance(support, dict)
                    and str(support.get("candidate_id") or "")
                )),
            })
    return output


def _literal_evidence_span(
    text: str,
    literal: str,
    *,
    max_chars: int = 700,
) -> str:
    """Return one continuous source span containing the frozen literal."""

    source = str(text or "")
    index = source.find(str(literal or ""))
    if index < 0:
        return ""
    left = max(0, index - max_chars // 3)
    right = min(len(source), left + max_chars)
    for boundary in ("\n", "。", "；", ";"):
        found = source.rfind(boundary, left, index)
        if found >= left:
            left = found + 1
            break
    for boundary in ("\n", "。", "；", ";"):
        found = source.find(boundary, index + len(literal), right)
        if found >= 0:
            right = found + 1
            break
    return source[left:right].strip()


def _evidence_only_partial_decision(
    *,
    prior_decision: dict[str, Any],
    question: str,
    focused_candidates: list[dict[str, Any]],
    question_plan: dict[str, Any] | None,
    retry_units: list[dict[str, Any]],
    constraint_candidates: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Fail safely with bound quotes when two semantic attempts stay empty.

    The host does not synthesize a medical conclusion here.  It exposes a
    continuous evidence excerpt, runs it through the same binder, and forces
    the affected unit to ``partial`` so a quote can never masquerade as a
    complete answer.
    """

    units_by_id = {
        str(unit.get("unit_id") or ""): dict(unit)
        for unit in (question_plan or {}).get("units") or []
        if isinstance(unit, dict) and str(unit.get("unit_id") or "")
    }
    candidates_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in focused_candidates
        if str(candidate.get("candidate_id") or "")
    }
    claims: list[dict[str, Any]] = [
        dict(claim) for claim in prior_decision.get("resolved_claims") or []
        if isinstance(claim, dict)
    ]
    prior_claim_count = len(claims)
    fallback_unit_ids: set[str] = set()
    for retry_unit in retry_units:
        unit_id = str(retry_unit.get("unit_id") or "")
        unit = units_by_id.get(unit_id)
        if unit is None:
            continue
        options = [
            str(value) for value in retry_unit.get("literal_target_options") or []
            if str(value or "")
        ]
        for candidate_id in retry_unit.get("focused_candidate_ids") or []:
            candidate = candidates_by_id.get(str(candidate_id))
            if candidate is None:
                continue
            source = str(candidate.get("text") or "")
            target = next((value for value in options if value in source), "")
            if not target:
                continue
            quote = _literal_evidence_span(source, target)
            if not quote or target not in quote:
                continue
            claims.append({
                "unit_id": unit_id,
                "text": f"可核对的原文证据摘录：{quote}",
                "question_span": str(unit.get("question_span") or ""),
                "target_text": target,
                "answered_dimensions": [],
                "supports": [{
                    "candidate_id": str(candidate_id),
                    "exact_quote": quote,
                    "fact_subject": target,
                    "subject_relation": "same",
                }],
            })
            fallback_unit_ids.add(unit_id)
            break
    if len(claims) == prior_claim_count:
        return None
    raw = {
        "question_targets": list(prior_decision.get("question_targets") or []),
        "retrieval_focus_terms": list(prior_decision.get("retrieval_focus_terms") or []),
        "disposition_hint": "none",
        "clarifying_question": "",
        "resolved_claims": claims,
        "unresolved_claims": list(prior_decision.get("unresolved_claims") or []),
        "comparison_items": list(prior_decision.get("comparison_items") or []),
    }
    decision = _validate_answerability_result(
        raw,
        question=question,
        visible_candidates=focused_candidates,
        question_plan=question_plan,
        constraint_candidates=constraint_candidates,
    )
    accepted_unit_ids = {
        str(claim.get("unit_id") or "")
        for claim in decision.get("resolved_claims") or []
    }
    fallback_unit_ids &= accepted_unit_ids
    if not fallback_unit_ids:
        return None
    for outcome in decision.get("unit_outcomes") or []:
        if str(outcome.get("unit_id") or "") not in fallback_unit_ids:
            continue
        outcome["status"] = "partial"
        outcome["reason_codes"] = list(dict.fromkeys([
            *list(outcome.get("reason_codes") or []),
            "evidence_only_fallback",
        ]))
    decision["answerability"] = "partial"
    decision["unanswered_question_spans"] = list(dict.fromkeys([
        *list(decision.get("unanswered_question_spans") or []),
        *[
            str(units_by_id[unit_id].get("question_span") or "")
            for unit_id in fallback_unit_ids
        ],
    ]))
    decision["missing_information"] = "；".join(
        value for value in decision["unanswered_question_spans"] if value
    )[:2000]
    decision["host_fallback_codes"] = ["evidence_only_partial"]
    return decision


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
    retry_call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    allow_retry: bool = True,
    question_plan: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not candidates:
        empty_units = [
            {
                "unit_id": str(item.get("unit_id") or ""),
                "question_span": str(item.get("question_span") or ""),
                "status": "source_blocked"
                if item.get("source_constraints") else "unsupported",
                "claim_ids": [],
                "dimension_outcomes": [
                    {"dimension": str(value), "status": "unsupported"}
                    for value in item.get("requested_dimensions") or []
                ],
                "reason_codes": [
                    "required_source_no_support"
                    if item.get("source_constraints") else "unit_not_supported"
                ],
            }
            for item in (question_plan or {}).get("units") or []
            if isinstance(item, dict)
        ]
        empty_answerability = (
            "source_blocked"
            if any(item.get("status") == "source_blocked" for item in empty_units)
            else "none"
        )
        return {
            "answerability": empty_answerability,
            "answer_text": "",
            "selected_candidate_ids": [],
            "missing_information": "本轮候选未覆盖该问题",
            "clarifying_question": "",
            "question_targets": [],
            "retrieval_focus_terms": [],
            "resolved_claims": [],
            "unresolved_claims": [],
            "unit_outcomes": empty_units,
            "unanswered_question_spans": [
                str(item.get("question_span") or "") for item in empty_units
            ],
            "object_relation_counts": {
                "same": 0,
                "instance_of": 0,
                "related_other": 0,
                "uncertain": 0,
            },
            "support_rejection_codes": ["model_returned_no_support"],
        }, {
            "llm_mode": "not_called",
            "answerability_call_count": 0,
            "structured_retry_count": 0,
            "visible_candidate_count": 0,
            "visible_group_count": 0,
        }
    attempts = [
        (ANSWERABILITY_PRIMARY_GROUP_LIMIT, ANSWERABILITY_PRIMARY_TEXT_LIMIT),
    ]
    if allow_retry:
        attempts.append(
            (ANSWERABILITY_RETRY_GROUP_LIMIT, ANSWERABILITY_RETRY_TEXT_LIMIT)
        )
    last_error: Exception | None = None
    result: dict[str, Any] | None = None
    meta: dict[str, Any] = {}
    visible_candidate_ids: set[str] = set()
    attempt_modes: list[str] = []
    best_decision: dict[str, Any] | None = None
    best_score: tuple[int, int, int] = (-1, -1, -10**6)
    best_meta: dict[str, Any] = {}
    semantic_retry_units: list[dict[str, Any]] = []
    focused_retry_units: list[dict[str, Any]] = []
    primary_visible_candidates: list[dict[str, Any]] = []
    last_focused_candidates: list[dict[str, Any]] = []
    attempt_candidate_ids: list[list[str]] = []
    attempt_rejection_codes: list[list[str]] = []
    attempt_proposed_comparison_items: list[list[dict[str, Any]]] = []
    retry_prior_decision: dict[str, Any] | None = None
    for attempt_index, (group_limit, text_limit) in enumerate(attempts):
        model_candidate_pool = _drop_exclusively_conflicting_groups(candidates)
        if semantic_retry_units:
            focused_pool, focused_retry_units = _focused_retry_candidates(
                model_candidate_pool,
                question_plan=question_plan,
                incomplete_units=semantic_retry_units,
            )
            if focused_pool:
                model_candidate_pool = focused_pool
                group_limit = max(1, _retrieval_group_count(focused_pool))
                text_limit = ANSWERABILITY_PRIMARY_TEXT_LIMIT
                semantic_retry_units = focused_retry_units
        visible_candidates = _take_complete_retrieval_groups(
            model_candidate_pool,
            group_limit=group_limit,
        )
        if attempt_index == 0:
            primary_visible_candidates = list(visible_candidates)
        elif semantic_retry_units:
            last_focused_candidates = list(visible_candidates)
        bounded = [
            {
                "candidate_id": candidate["candidate_id"],
                "doc_id": candidate.get("doc_id"),
                "evidence_tier": candidate["evidence_tier"],
                "doc_title": candidate.get("doc_title"),
                "page_no": candidate.get("page_no"),
                "source_type": candidate.get("source_type"),
                "section_path": list(candidate.get("section_path") or []),
                "text": str(candidate.get("text") or "")[:text_limit],
                "constraint_conflicts": list(candidate.get("constraint_conflicts") or []),
                "constraint_matches": list(candidate.get("constraint_matches") or []),
                **(
                    {
                        "parent_context": {
                            **dict(candidate["parent_context"]),
                            "text": str(candidate["parent_context"].get("text") or "")[:text_limit],
                        }
                    }
                    if isinstance(candidate.get("parent_context"), dict)
                    else {}
                ),
            }
            for candidate in visible_candidates
        ]
        attempt_candidate_ids.append([
            str(candidate.get("candidate_id") or "") for candidate in bounded
        ])
        try:
            call_context = {
                "source_kind": "document_rag",
                "source_id": "document-rag-answerability",
                "question": str(question or "").strip(),
                "candidates": bounded,
            }
            if question_plan is not None:
                call_context["question_plan"] = question_plan
            if semantic_retry_units:
                bounded_ids = {
                    str(candidate.get("candidate_id") or "")
                    for candidate in bounded
                }
                accepted_claims = []
                for claim in (retry_prior_decision or {}).get("resolved_claims") or []:
                    if not isinstance(claim, dict):
                        continue
                    supports = [
                        {
                            "candidate_id": str(support.get("candidate_id") or ""),
                            "fact_subject": str(support.get("fact_subject") or ""),
                            "subject_relation": str(support.get("subject_relation") or ""),
                        }
                        for support in claim.get("supports") or []
                        if isinstance(support, dict)
                        and str(support.get("candidate_id") or "") in bounded_ids
                    ]
                    if not supports:
                        continue
                    accepted_claims.append({
                        "unit_id": str(claim.get("unit_id") or ""),
                        "claim_id": str(claim.get("claim_id") or ""),
                        "text": str(claim.get("text") or ""),
                        "target_text": str(claim.get("target_text") or ""),
                        "supports": supports,
                    })
                allowed_comparison_basis_candidate_ids = list(dict.fromkeys(
                    str(support.get("candidate_id") or "")
                    for claim in accepted_claims
                    for support in claim.get("supports") or []
                    if str(support.get("candidate_id") or "")
                ))
                call_context["retry_feedback"] = {
                    "reason": "host_unit_coverage_incomplete",
                    "unanswered_units": semantic_retry_units,
                    "accepted_claims": accepted_claims,
                    "allowed_comparison_basis_candidate_ids": (
                        allowed_comparison_basis_candidate_ids
                    ),
                    "instruction": (
                        "Re-check every listed unit against all visible candidates. "
                        "Preserve accepted_claims and use their candidate IDs as "
                        "comparison bases when the missing comparison modes can "
                        "be proven. comparison_items.basis_candidate_ids must "
                        "be a subset of allowed_comparison_basis_candidate_ids; "
                        "do not base a comparison on newly proposed claims in "
                        "the same retry. "
                        "In host_semantic_fallback, target_text must be a literal "
                        "minimal fact object copied from question_span."
                    ),
                }
            # A semantic-completeness retry already produced valid structured
            # output; keep the primary schema-constrained route.  The looser
            # JSON fallback is only for an actual schema/call failure.  Mixing
            # the two previously turned a fast partial answer into a 60s+
            # unstructured retry that exceeded the host tool deadline.
            active_call_fn = (
                call_fn
                if attempt_index == 0 or semantic_retry_units
                else (retry_call_fn or call_fn)
            )
            raw, current_meta = active_call_fn(call_context)
            current_result = DocumentRagAnswerabilityResult.model_validate(raw).model_dump()
            attempt_proposed_comparison_items.append([
                {
                    "unit_id": str(item.get("unit_id") or ""),
                    "kind": str(item.get("kind") or ""),
                    "text": str(item.get("text") or "")[:1000],
                    "basis_candidate_ids": [
                        str(value) for value in item.get("basis_candidate_ids") or []
                        if str(value or "")
                    ],
                }
                for item in current_result.get("comparison_items") or []
                if isinstance(item, dict)
            ])
        except Exception as exc:  # noqa: BLE001 - one bounded retry is intentional
            last_error = exc
            attempt_modes.append("exception")
            if attempt_index + 1 < len(attempts):
                continue
            break
        current_mode = str(current_meta.get("llm_mode") or "")
        attempt_modes.append(current_mode or "unknown")
        if current_mode in {"remote", "mock"} and not current_meta.get(
            "validation_error"
        ):
            current_decision = _validate_answerability_result(
                current_result,
                question=str(question or "").strip(),
                visible_candidates=visible_candidates,
                question_plan=question_plan,
                constraint_candidates=candidates,
            )
            statuses = [
                str(item.get("status") or "")
                for item in current_decision.get("unit_outcomes") or []
                if isinstance(item, dict)
            ]
            current_score = (
                sum(status == "answered" for status in statuses),
                sum(status == "partial" for status in statuses),
                -sum(status not in {"answered", "partial"} for status in statuses),
            )
            current_attempt_meta = dict(current_meta)
            current_attempt_meta["structured_retry_count"] = attempt_index
            current_attempt_meta["structured_attempt_modes"] = list(attempt_modes)
            current_attempt_meta["answerability_call_count"] = attempt_index + 1
            current_attempt_meta["visible_candidate_count"] = len(bounded)
            current_attempt_meta["visible_group_count"] = _retrieval_group_count(visible_candidates)
            attempt_rejection_codes.append(
                list(current_decision.get("support_rejection_codes") or [])
            )
            current_attempt_meta["attempt_candidate_ids"] = list(attempt_candidate_ids)
            current_attempt_meta["attempt_rejection_codes"] = list(attempt_rejection_codes)
            current_attempt_meta["attempt_proposed_comparison_items"] = list(
                attempt_proposed_comparison_items
            )
            if current_score > best_score:
                best_score = current_score
                best_decision = current_decision
                best_meta = current_attempt_meta
            semantic_retry_units = (
                _incomplete_units_with_visible_signal(
                    current_decision,
                    visible_candidates=visible_candidates,
                    question_plan=question_plan,
                )
                if attempt_index == 0 and allow_retry else []
            )
            if semantic_retry_units and attempt_index + 1 < len(attempts):
                retry_prior_decision = current_decision
                continue
            result = current_result
            meta = current_attempt_meta
            visible_candidate_ids = {
                str(candidate["candidate_id"]) for candidate in bounded
            }
            break
        last_error = DocumentRagGenerationError(
            "document_answer_generation_failed"
        )
    if best_decision is None:
        raise DocumentRagGenerationError("document_answer_generation_failed") from last_error
    if (
        focused_retry_units
        and not best_decision.get("resolved_claims")
        and last_focused_candidates
    ):
        combined_visible = list(primary_visible_candidates)
        known_ids = {
            str(candidate.get("candidate_id") or "")
            for candidate in combined_visible
        }
        combined_visible.extend(
            candidate for candidate in last_focused_candidates
            if str(candidate.get("candidate_id") or "") not in known_ids
        )
        fallback_decision = _evidence_only_partial_decision(
            prior_decision=best_decision,
            question=str(question or "").strip(),
            focused_candidates=combined_visible,
            question_plan=question_plan,
            retry_units=focused_retry_units,
            constraint_candidates=candidates,
        )
        if fallback_decision is not None:
            best_decision = fallback_decision
            best_meta["evidence_only_fallback"] = True
    if int(best_meta.get("answerability_call_count") or 0) < len(attempt_modes):
        best_meta["answerability_call_count"] = len(attempt_modes)
        best_meta["structured_retry_count"] = max(0, len(attempt_modes) - 1)
        best_meta["structured_attempt_modes"] = list(attempt_modes)
    best_meta["attempt_candidate_ids"] = list(attempt_candidate_ids)
    best_meta["attempt_rejection_codes"] = list(attempt_rejection_codes)
    best_meta["attempt_proposed_comparison_items"] = list(
        attempt_proposed_comparison_items
    )
    return best_decision, best_meta


def run_dual_layer_rag(
    conn: Any,
    *,
    question: str,
    retrieval_query: str | None = None,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
    authorization_context: AuthorizationContext | None = None,
) -> dict[str, Any]:
    initial_query = str(retrieval_query or question)
    candidates, retrieval_meta = retrieve_dual_layer_candidates(
        conn,
        query=initial_query,
        scope=scope,
        collection_id=collection_id,
        top_k=top_k,
        rerank_fn=rerank_fn,
        authorization_context=authorization_context,
    )
    decision, model_meta = assess_answerability(
        question=question,
        candidates=candidates,
        call_fn=answerability_call,
        retry_call_fn=(
            _json_answerability_retry_call
            if answerability_call is _default_answerability_call
            else answerability_call
        ),
    )
    winning_candidates = candidates
    winning_retrieval_meta = retrieval_meta
    winning_model_meta = model_meta
    target_rescue_applied = False
    target_rescue_added_count = 0
    rescue_skip_reason = ""
    rescue_query = " ".join(decision.get("retrieval_focus_terms") or []).strip()
    question_targets = list(decision.get("question_targets") or [])
    rescue_eligible = (
        os.getenv("DOCUMENT_RAG_TARGET_RESCUE_ENABLED", "true").lower()
        in {"1", "true", "yes", "on"}
        and decision.get("answerability") == "none"
        and int(model_meta.get("structured_retry_count") or 0) == 0
        and bool(rescue_query)
        and _normalize_target(rescue_query) != _normalize_target(initial_query)
        and any(target in rescue_query for target in question_targets)
    )
    initial_visible_group_count = int(model_meta.get("visible_group_count") or 0)
    if rescue_eligible and initial_visible_group_count >= ANSWERABILITY_PRIMARY_GROUP_LIMIT:
        rescue_skip_reason = "window_full"
    elif rescue_eligible:
        try:
            rescue_candidates, rescue_retrieval_meta = retrieve_dual_layer_candidates(
                conn,
                query=rescue_query,
                scope=scope,
                collection_id=collection_id,
                top_k=top_k,
                rerank_fn=rerank_fn,
                authorization_context=authorization_context,
                deadline_monotonic=time.monotonic() + 1.2,
                semantic_enabled=False,
            )
            initial_ids = {
                str(candidate.get("candidate_id") or "") for candidate in candidates
            }
            new_rescue_candidates = [
                candidate
                for candidate in rescue_candidates
                if str(candidate.get("candidate_id") or "") not in initial_ids
            ]
            target_rescue_added_count = len(new_rescue_candidates)
            remaining_visible_slots = max(
                0, ANSWERABILITY_PRIMARY_GROUP_LIMIT - initial_visible_group_count
            )
            initial_visible_candidates = _take_complete_retrieval_groups(
                candidates,
                group_limit=ANSWERABILITY_PRIMARY_GROUP_LIMIT,
            )
            visible_rescue_candidates = _take_complete_retrieval_groups(
                new_rescue_candidates,
                group_limit=remaining_visible_slots,
            )
            combined_candidates = [
                *initial_visible_candidates,
                *visible_rescue_candidates,
            ]
            target_rescue_added_count = len(visible_rescue_candidates)
            rescue_decision, rescue_model_meta = assess_answerability(
                question=question,
                candidates=combined_candidates,
                call_fn=answerability_call,
                retry_call_fn=None,
                allow_retry=False,
            )
            target_rescue_applied = True
            initial_score = (
                len(decision.get("resolved_claims") or []),
                {"direct": 2, "partial": 1, "none": 0}.get(
                    str(decision.get("answerability") or "none"), 0
                ),
            )
            rescue_score = (
                len(rescue_decision.get("resolved_claims") or []),
                {"direct": 2, "partial": 1, "none": 0}.get(
                    str(rescue_decision.get("answerability") or "none"), 0
                ),
            )
            if rescue_score > initial_score:
                decision = rescue_decision
                winning_candidates = combined_candidates
                winning_model_meta = rescue_model_meta
            retrieval_meta = {
                **retrieval_meta,
                "initial_candidate_ids": [
                    str(candidate.get("candidate_id") or "") for candidate in candidates
                ],
                "rescue_candidate_ids": [
                    str(candidate.get("candidate_id") or "")
                    for candidate in rescue_candidates
                ],
                "rescue_retrieval_mode": rescue_retrieval_meta.get("retrieval_mode"),
            }
            model_meta["answerability_call_count"] = int(
                model_meta.get("answerability_call_count") or 0
            ) + int(rescue_model_meta.get("answerability_call_count") or 0)
        except ForbiddenModelError:
            raise
        except Exception as exc:  # noqa: BLE001 - rescue is bounded and optional
            rescue_skip_reason = type(exc).__name__
    elif decision.get("answerability") == "none":
        rescue_skip_reason = "ineligible_focus_or_retry"

    by_id = {
        candidate["candidate_id"]: candidate for candidate in winning_candidates
    }
    selected = [by_id[value] for value in decision["selected_candidate_ids"] if value in by_id]
    tiers = {candidate["evidence_tier"] for candidate in selected}
    evidence_tier = (
        "mixed"
        if len(tiers) > 1
        else next(iter(tiers))
        if tiers
        else "none"
    )
    answerability = decision["answerability"]
    if answerability == "direct":
        answer_status = "answered"
    elif answerability == "partial":
        answer_status = "partial"
    elif answerability == "needs_clarification":
        answer_status = "needs_clarification"
    elif answerability == "conflict":
        answer_status = "evidence_conflict"
    else:
        answer_status = "not_found_in_document"
    settings = get_settings()
    related_evidence, related_evidence_audit = build_related_evidence_preview(
        enabled=settings.document_rag_related_evidence_preview_enabled,
        final_route="prose_rag",
        answerability=answerability,
        resolved_claims=decision.get("resolved_claims") or [],
        winning_candidates=winning_candidates,
        max_items=settings.document_rag_related_evidence_preview_max_items,
        max_chars=settings.document_rag_related_evidence_preview_max_chars,
    )
    return {
        "answer_status": answer_status,
        "answerability": answerability,
        "answer_text": decision["answer_text"],
        "clarifying_question": decision["clarifying_question"],
        "missing_information": decision["missing_information"],
        "evidence_tier": evidence_tier,
        "selected_candidates": selected,
        "related_evidence": related_evidence,
        "retrieval_mode": winning_retrieval_meta.get("retrieval_mode", "lexical_only"),
        "reranker_applied": bool(winning_retrieval_meta.get("reranker_applied")),
        "retrieval_meta": {
            **winning_retrieval_meta,
            **{
                key: value
                for key, value in retrieval_meta.items()
                if key in {"initial_candidate_ids", "rescue_candidate_ids"}
            },
            "target_rescue_applied": target_rescue_applied,
            "target_rescue_added_count": target_rescue_added_count,
            "target_rescue_skip_reason": rescue_skip_reason or None,
            "retrieved_candidate_count": len(candidates) + target_rescue_added_count,
            "visible_candidate_count": int(
                winning_model_meta.get("visible_candidate_count") or 0
            ),
            "initial_query_hash": hashlib.sha256(initial_query.encode("utf-8")).hexdigest(),
            "rescue_query_hash": (
                hashlib.sha256(rescue_query.encode("utf-8")).hexdigest()
                if rescue_query
                else None
            ),
            "object_relation_counts": decision.get("object_relation_counts") or {},
            "support_rejection_codes": list(
                decision.get("support_rejection_codes") or []
            )[:8],
            "answerability_call_count": int(model_meta.get("answerability_call_count") or 0),
            "structured_retry_count": int(model_meta.get("structured_retry_count") or 0),
            "related_evidence_preview": related_evidence_audit,
        },
        "answerability_model_mode": winning_model_meta.get("llm_mode"),
        "routing_trace": {
            "retrieved_candidate_count": len(candidates) + target_rescue_added_count,
            "visible_candidate_count": int(
                winning_model_meta.get("visible_candidate_count") or 0
            ),
            "support_outcome": answerability,
            "support_reason_codes": list(
                decision.get("support_rejection_codes") or []
            )[:8],
            "target_rescue_attempted": target_rescue_applied,
            "target_rescue_added_count": target_rescue_added_count,
            "target_rescue_skip_reason": rescue_skip_reason or None,
        },
    }
