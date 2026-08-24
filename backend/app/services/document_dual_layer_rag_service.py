from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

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


ANSWERABILITY_TASK = "document_rag_answerability"
# Keep retrieval recall wider than the model-visible evidence window.
SOURCE_CANDIDATE_POOL_LIMIT = 36
ANSWERABILITY_PRIMARY_GROUP_LIMIT = 8
ANSWERABILITY_PRIMARY_TEXT_LIMIT = 1200
ANSWERABILITY_RETRY_GROUP_LIMIT = 4
ANSWERABILITY_RETRY_TEXT_LIMIT = 800
ANSWERABILITY_ATOM_LIMIT = SOURCE_CANDIDATE_POOL_LIMIT
MODEL_PARENT_CONTEXT_TEXT_LIMIT = 1600
EvidenceTier = Literal["approved_knowledge", "source_document"]
Answerability = Literal["direct", "partial", "none", "needs_clarification", "conflict"]
TargetRelation = Literal["same_target", "related_other", "uncertain"]


class DocumentRagClaimSupport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = ""
    exact_quote: str = ""
    evidence_subject: str = Field(
        "",
        description=(
            "The smallest complete subject copied from exact_quote. "
            "For same_target it must be layout-equivalent to claim target_text; "
            "only Unicode width, case, repeated whitespace, and whitespace "
            "between CJK and ASCII letters or digits may differ. "
            "leading and trailing modifiers stay only in exact_quote."
        ),
    )
    target_relation: TargetRelation = "uncertain"


class DocumentRagResolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    question_span: str = Field(
        "",
        description="The exact smallest question clause answered by this claim.",
    )
    target_text: str = Field(
        "",
        description="One exact value from question_targets, without added modifiers.",
    )
    supports: list[DocumentRagClaimSupport] = Field(default_factory=list)


class DocumentRagUnresolvedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    question_span: str = Field(
        "",
        description="The exact smallest unanswered clause copied from the question.",
    )
    reason: str = ""


class DocumentRagAnswerabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_targets: list[str] = Field(default_factory=list)
    retrieval_focus_terms: list[str] = Field(default_factory=list)
    disposition_hint: Literal["none", "needs_clarification", "conflict"] = "none"
    clarifying_question: str = ""
    resolved_claims: list[DocumentRagResolvedClaim] = Field(default_factory=list)
    unresolved_claims: list[DocumentRagUnresolvedClaim] = Field(default_factory=list)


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


def _candidate_group_identity(candidate: dict[str, Any]) -> str:
    return str(
        candidate.get("retrieval_group_id")
        or candidate.get("candidate_id")
        or ""
    )


def _ordered_candidate_groups(
    candidates: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    groups: list[tuple[str, list[dict[str, Any]]]] = []
    index_by_id: dict[str, int] = {}
    for candidate in candidates:
        group_id = _candidate_group_identity(candidate)
        if not group_id:
            continue
        if group_id not in index_by_id:
            index_by_id[group_id] = len(groups)
            groups.append((group_id, []))
        groups[index_by_id[group_id]][1].append(candidate)
    for _group_id, members in groups:
        members.sort(
            key=lambda item: int(item.get("retrieval_group_order") or 0)
        )
    return groups


def _select_complete_candidate_groups(
    candidates: list[dict[str, Any]],
    *,
    group_limit: int,
    atom_limit: int = ANSWERABILITY_ATOM_LIMIT,
) -> tuple[list[dict[str, Any]], int, int]:
    selected: list[dict[str, Any]] = []
    selected_group_count = 0
    skipped_complete_group_count = 0
    for _group_id, members in _ordered_candidate_groups(candidates):
        if selected_group_count >= max(0, int(group_limit)):
            break
        if len(selected) + len(members) > max(0, int(atom_limit)):
            skipped_complete_group_count += 1
            continue
        selected.extend(members)
        selected_group_count += 1
    return selected, selected_group_count, skipped_complete_group_count


def _semantic_group_id(search_unit_id: str, membership_hash: str) -> str:
    return _candidate_id(
        "group",
        {
            "search_unit_id": str(search_unit_id or ""),
            "membership_hash": str(membership_hash or ""),
        },
    )


def _singleton_rerank_group(candidate: dict[str, Any]) -> dict[str, Any]:
    group_id = str(candidate.get("candidate_id") or "")
    member = {**candidate, "retrieval_group_id": group_id, "retrieval_group_order": 0}
    rerank_text = "\n".join(
        part
        for part in (
            str(candidate.get("doc_title") or "").strip(),
            str(candidate.get("text") or "").strip(),
        )
        if part
    )
    return {
        "candidate_id": group_id,
        "chunk_id": group_id,
        "text": rerank_text,
        "_rerank_text": rerank_text,
        "_group_members": [member],
        "retrieval_score": float(
            (candidate.get("retrieval_scores") or {}).get("hybrid") or 0.0
        ),
        "exact_clause_anchor": bool(candidate.get("exact_clause_anchor")),
    }


def _semantic_rerank_groups(
    gateway_bundle: RetrievedContextBundle | None,
    normalized_by_chunk_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[str]]:
    groups: list[dict[str, Any]] = []
    member_candidate_ids: set[str] = set()
    if gateway_bundle is None:
        return groups, member_candidate_ids
    for raw_group in gateway_bundle.candidate_groups:
        retrieval_match = (
            raw_group.get("retrieval_match")
            if isinstance(raw_group.get("retrieval_match"), dict)
            else {}
        )
        search_unit_id = str(retrieval_match.get("search_unit_id") or "")
        membership_hash = str(raw_group.get("membership_hash") or "")
        internal_text = str(raw_group.get("_internal_rerank_text") or "")
        if not search_unit_id or not membership_hash or not internal_text:
            raise DocumentRagGenerationError(
                "semantic_search_unit_rerank_group_invalid"
            )
        group_id = _semantic_group_id(search_unit_id, membership_hash)
        members: list[dict[str, Any]] = []
        for order, atom in enumerate(raw_group.get("evidence_atoms") or []):
            chunk_id = str(atom.get("chunk_id") or "")
            candidate = normalized_by_chunk_id.get(chunk_id)
            if candidate is None:
                raise DocumentRagGenerationError(
                    "semantic_search_unit_group_member_missing"
                )
            member = {
                **candidate,
                "retrieval_group_id": group_id,
                "retrieval_group_order": order,
            }
            candidate_id = str(member.get("candidate_id") or "")
            if not candidate_id or candidate_id in member_candidate_ids:
                raise DocumentRagGenerationError(
                    "semantic_search_unit_group_overlap"
                )
            member_candidate_ids.add(candidate_id)
            members.append(member)
        if not members:
            raise DocumentRagGenerationError(
                "semantic_search_unit_group_member_missing"
            )
        groups.append(
            {
                "candidate_id": group_id,
                "chunk_id": group_id,
                "text": internal_text,
                "_rerank_text": internal_text,
                "_group_members": members,
                "retrieval_score": float(retrieval_match.get("score") or 0.0),
                "exact_clause_anchor": False,
            }
        )
    return groups, member_candidate_ids


def _preserve_exact_anchor_groups(
    ranked_groups: list[dict[str, Any]],
    all_groups: list[dict[str, Any]],
    *,
    group_limit: int,
) -> list[dict[str, Any]]:
    limit = max(0, int(group_limit))
    if limit <= 0:
        return []
    ranked_by_id = {
        str(group.get("candidate_id") or ""): group for group in ranked_groups
    }
    exact_groups = [
        ranked_by_id.get(str(group.get("candidate_id") or ""), group)
        for group in all_groups
        if group.get("exact_clause_anchor")
    ]
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in [*exact_groups, *ranked_groups, *all_groups]:
        group_id = str(group.get("candidate_id") or "")
        if not group_id or group_id in seen:
            continue
        seen.add(group_id)
        selected.append(group)
        if len(selected) >= limit:
            break
    return selected


def _expand_reranked_groups(
    groups: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    candidates: list[dict[str, Any]] = []
    seen_candidate_ids: set[str] = set()
    skipped_complete_group_count = 0
    for group in groups:
        members = list(group.get("_group_members") or [])
        member_ids = [str(member.get("candidate_id") or "") for member in members]
        if (
            not members
            or any(not member_id for member_id in member_ids)
            or any(member_id in seen_candidate_ids for member_id in member_ids)
        ):
            skipped_complete_group_count += 1
            continue
        group_score = group.get("_rerank_score")
        for member, member_id in zip(members, member_ids):
            expanded = dict(member)
            if group_score is not None:
                expanded["_rerank_score"] = float(group_score)
                expanded["retrieval_scores"] = {
                    **dict(expanded.get("retrieval_scores") or {}),
                    "reranker": float(group_score),
                }
            seen_candidate_ids.add(member_id)
            candidates.append(expanded)
    return candidates, skipped_complete_group_count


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

    normalized_candidates = [
        *(_normalize_hit(hit, tier="approved_knowledge") for hit in approved_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in ordinary_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in source_hits),
    ]
    _hydrate_approved_source_refs(conn, normalized_candidates)
    normalized_by_chunk_id = {
        str(candidate.get("chunk_id") or ""): candidate
        for candidate in normalized_candidates
        if str(candidate.get("chunk_id") or "")
    }
    semantic_groups, semantic_member_candidate_ids = _semantic_rerank_groups(
        gateway_bundle,
        normalized_by_chunk_id,
    )
    singleton_candidates = _dedupe_candidates(
        [
            candidate
            for candidate in normalized_candidates
            if str(candidate.get("candidate_id") or "")
            not in semantic_member_candidate_ids
        ]
    )
    exact_singleton_groups = [
        _singleton_rerank_group(candidate)
        for candidate in singleton_candidates
        if candidate.get("exact_clause_anchor")
    ]
    other_singleton_groups = [
        _singleton_rerank_group(candidate)
        for candidate in singleton_candidates
        if not candidate.get("exact_clause_anchor")
    ]
    rerank_groups = [
        *exact_singleton_groups,
        *semantic_groups,
        *other_singleton_groups,
    ]
    retrieval_receipt = gateway_bundle.receipt if gateway_bundle else {}
    retrieval_status = str(retrieval_receipt.get("retrieval_status") or "complete")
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
    reranked_groups = (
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
    for group in [*reranked_groups, *rerank_groups]:
        identity = str(group.get("candidate_id") or group.get("chunk_id") or "")
        if identity and identity in seen_priority_ids:
            continue
        if identity:
            seen_priority_ids.add(identity)
        combined_for_priority.append(group)
    prioritized_groups = prioritize_candidates(
        query,
        combined_for_priority,
        max(1, int(top_k)),
        score_keys=("_rerank_score", "retrieval_score"),
        prefer_score_key="_rerank_score",
    )
    selected_groups = _preserve_exact_anchor_groups(
        prioritized_groups,
        rerank_groups,
        group_limit=max(1, int(top_k)),
    )
    reranker_applied = reranker_skipped_reason is None and any(
        "_rerank_score" in group for group in selected_groups
    )
    reranker_scored_count = sum(
        1 for group in selected_groups if "_rerank_score" in group
    )
    candidates, group_split_count = _expand_reranked_groups(selected_groups)
    attached_parent_context_count = _attach_model_parent_context(
        candidates,
        list(gateway_bundle.parent_contexts) if gateway_bundle else [],
    )
    kb_modes = {
        str(candidate.get("retrieval_mode") or "")
        for candidate in candidates
        if candidate.get("retrieval_mode")
    }
    has_semantic_hit = any(
        float((candidate.get("retrieval_scores") or {}).get("semantic") or 0.0) != 0.0
        for candidate in candidates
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
    return candidates, {
        "retrieval_mode": retrieval_mode,
        "retrieval_status": retrieval_status,
        "deadline_exceeded": bool(retrieval_receipt.get("deadline_exceeded")),
        "deadline_stage": retrieval_receipt.get("deadline_stage"),
        "reranker_applied": reranker_applied,
        "reranker_loaded_before": reranker_loaded_before,
        "reranker_skipped_reason": reranker_skipped_reason,
        "gateway_elapsed_ms": gateway_elapsed_ms,
        "gateway_stage_elapsed_ms": (
            dict(gateway_bundle.trace.get("stage_elapsed_ms") or {})
            if gateway_bundle
            else {}
        ),
        "reranker_elapsed_ms": reranker_elapsed_ms,
        "postprocess_elapsed_ms": postprocess_elapsed_ms,
        "total_retrieval_elapsed_ms": round((time.monotonic() - retrieval_started) * 1000, 1),
        "reranker_coverage": (
            "complete"
            if reranker_scored_count == len(selected_groups) and bool(selected_groups)
            else "partial"
            if reranker_scored_count
            else "none"
        ),
        "reranker_scored_count": reranker_scored_count,
        "reranked_group_count": len(selected_groups),
        "semantic_group_count": len(semantic_groups),
        "direct_singleton_group_count": len(exact_singleton_groups)
        + len(other_singleton_groups),
        "group_split_count": group_split_count,
        "skipped_complete_group_count": int(
            gateway_bundle.trace.get("skipped_complete_group_count") or 0
        )
        if gateway_bundle
        else 0,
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


_COMPOUND_CONNECTORS = frozenset("-‐‑‒–—―−/／+＋")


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


def _raw_substring(value: Any, container: Any) -> bool:
    needle = str(value or "")
    return bool(needle) and needle in str(container or "")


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
) -> dict[str, Any]:
    """Turn model-proposed claims into a host-owned, extractively bound answer."""

    question_targets = _dedupe_texts(
        list(raw_result.get("question_targets") or []),
        container=question,
    )
    focus_terms = _dedupe_texts(
        list(raw_result.get("retrieval_focus_terms") or []),
        container=question,
    )
    targets_by_normalized = {
        _normalize_target(value): value for value in question_targets
    }
    candidates_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in visible_candidates
        if str(candidate.get("candidate_id") or "")
    }
    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, str]] = []
    selected_candidate_ids: list[str] = []
    seen_claims: set[str] = set()
    relation_counts = {"same_target": 0, "related_other": 0, "uncertain": 0}
    support_rejection_codes: list[str] = []

    def reject(code: str) -> None:
        if code and code not in support_rejection_codes:
            support_rejection_codes.append(code)

    for claim in list(raw_result.get("resolved_claims") or []):
        claim_text = str(claim.get("text") or "").strip()
        claim_key = _normalize_target(claim_text)
        if not claim_text or not claim_key or claim_key in seen_claims:
            continue
        seen_claims.add(claim_key)
        question_span = str(claim.get("question_span") or "").strip()
        if question_span not in question:
            question_span = ""
        target_text = str(claim.get("target_text") or "").strip()
        target_key = _normalize_target(target_text)
        valid_target = targets_by_normalized.get(target_key)
        valid_supports: list[dict[str, Any]] = []
        proposed_supports = list(claim.get("supports") or [])
        for support in proposed_supports:
            relation = str(support.get("target_relation") or "uncertain")
            if relation not in relation_counts:
                relation = "uncertain"
            candidate_id = str(support.get("candidate_id") or "")
            quote = str(support.get("exact_quote") or "")
            subject = str(support.get("evidence_subject") or "")
            candidate = candidates_by_id.get(candidate_id)
            host_relation = relation
            if not valid_target:
                reject("subject_identity_mismatch")
                host_relation = "uncertain"
            elif candidate is None:
                reject("candidate_unknown_or_not_visible")
                host_relation = "uncertain"
            elif not _raw_substring(quote, candidate.get("text")):
                reject("quote_not_found")
                host_relation = "uncertain"
            elif not _raw_substring(subject, quote):
                reject("subject_not_in_quote")
                host_relation = "uncertain"
            elif relation != "same_target":
                reject("subject_identity_mismatch")
                host_relation = "related_other" if relation == "related_other" else "uncertain"
            elif _normalize_target(subject) != target_key:
                reject("subject_identity_mismatch")
                host_relation = "uncertain"
            elif _subject_is_compound_member(quote, subject):
                reject("compound_subject_mismatch")
                host_relation = "related_other"
            relation_counts[host_relation] += 1
            if host_relation != "same_target":
                continue
            valid_supports.append(
                {
                    "candidate_id": candidate_id,
                    "exact_quote": quote,
                    "evidence_subject": subject,
                    "target_relation": "same_target",
                }
            )
            if candidate_id not in selected_candidate_ids:
                selected_candidate_ids.append(candidate_id)
        if valid_supports:
            resolved.append(
                {
                    "text": claim_text,
                    "question_span": question_span,
                    "target_text": valid_target,
                    "supports": valid_supports,
                }
            )
        else:
            unresolved.append(
                {
                    "text": claim_text,
                    "question_span": question_span,
                    "reason": "未找到可逐字回查的同对象证据",
                }
            )

    for claim in list(raw_result.get("unresolved_claims") or []):
        text = str(claim.get("text") or "").strip()
        key = _normalize_target(text)
        if not text or not key or key in seen_claims:
            continue
        seen_claims.add(key)
        question_span = str(claim.get("question_span") or "").strip()
        if question_span not in question:
            question_span = ""
        unresolved.append(
            {
                "text": text,
                "question_span": question_span,
                "reason": str(claim.get("reason") or "文献候选未充分支持").strip(),
            }
        )

    # Completeness is owned by question units, not by every background claim
    # proposed by the model. An unresolved proposal may not downgrade a unit
    # that already has extractively validated support, while a distinct
    # unanswered question clause remains visible as partial.
    resolved_question_spans = {
        _normalize_target(claim.get("question_span"))
        for claim in resolved
        if str(claim.get("question_span") or "")
    }
    if resolved_question_spans:
        unresolved = [
            claim
            for claim in unresolved
            if not str(claim.get("question_span") or "")
            or _normalize_target(claim.get("question_span"))
            not in resolved_question_spans
        ]

    if resolved:
        answerability: Answerability = "partial" if unresolved else "direct"
    else:
        if not list(raw_result.get("resolved_claims") or []):
            reject("model_returned_no_support")
        hint = str(raw_result.get("disposition_hint") or "none")
        answerability = hint if hint in {"needs_clarification", "conflict"} else "none"
    claim_texts = [item["text"] for item in resolved]
    answer_text = (
        claim_texts[0]
        if len(claim_texts) == 1
        else "\n".join(f"{index}. {text}" for index, text in enumerate(claim_texts, start=1))
    )
    missing_information = "；".join(
        item["text"] for item in unresolved
    )[:2000]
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
        "object_relation_counts": relation_counts,
        "support_rejection_codes": support_rejection_codes[:8],
    }


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
    retry_call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    allow_retry: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not candidates:
        return {
            "answerability": "none",
            "answer_text": "",
            "selected_candidate_ids": [],
            "missing_information": "本轮候选未覆盖该问题",
            "clarifying_question": "",
            "question_targets": [],
            "retrieval_focus_terms": [],
            "resolved_claims": [],
            "unresolved_claims": [],
            "object_relation_counts": {"same_target": 0, "related_other": 0, "uncertain": 0},
            "support_rejection_codes": ["model_returned_no_support"],
        }, {
            "llm_mode": "not_called",
            "answerability_call_count": 0,
            "structured_retry_count": 0,
            "visible_candidate_count": 0,
            "visible_group_count": 0,
            "group_split_count": 0,
            "skipped_complete_group_count": 0,
            "answerability_model_elapsed_ms": 0.0,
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
    answerability_model_elapsed_ms = 0.0
    for attempt_index, (group_limit, text_limit) in enumerate(attempts):
        (
            bounded_candidates,
            visible_group_count,
            skipped_complete_group_count,
        ) = _select_complete_candidate_groups(
            candidates,
            group_limit=group_limit,
            atom_limit=ANSWERABILITY_ATOM_LIMIT,
        )
        bounded = [
            {
                "candidate_id": candidate["candidate_id"],
                **(
                    {"retrieval_group_id": candidate["retrieval_group_id"]}
                    if candidate.get("retrieval_group_id")
                    else {}
                ),
                "evidence_tier": candidate["evidence_tier"],
                "doc_title": candidate.get("doc_title"),
                "page_no": candidate.get("page_no"),
                "source_type": candidate.get("source_type"),
                "section_path": list(candidate.get("section_path") or []),
                "text": str(candidate.get("text") or "")[:text_limit],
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
            for candidate in bounded_candidates
        ]
        attempt_started = time.monotonic()
        try:
            call_context = {
                "source_kind": "document_rag",
                "source_id": "document-rag-answerability",
                "question": str(question or "").strip(),
                "candidates": bounded,
            }
            active_call_fn = call_fn if attempt_index == 0 else (retry_call_fn or call_fn)
            raw, current_meta = active_call_fn(call_context)
            current_result = DocumentRagAnswerabilityResult.model_validate(raw).model_dump()
        except Exception as exc:  # noqa: BLE001 - one bounded retry is intentional
            answerability_model_elapsed_ms += (
                time.monotonic() - attempt_started
            ) * 1000
            last_error = exc
            attempt_modes.append("exception")
            if attempt_index + 1 < len(attempts):
                continue
            break
        answerability_model_elapsed_ms += (
            time.monotonic() - attempt_started
        ) * 1000
        current_mode = str(current_meta.get("llm_mode") or "")
        attempt_modes.append(current_mode or "unknown")
        if current_mode in {"remote", "mock"} and not current_meta.get(
            "validation_error"
        ):
            result = current_result
            meta = dict(current_meta)
            visible_candidate_ids = {
                str(candidate["candidate_id"]) for candidate in bounded
            }
            meta["structured_retry_count"] = attempt_index
            meta["structured_attempt_modes"] = list(attempt_modes)
            meta["answerability_call_count"] = attempt_index + 1
            meta["visible_candidate_count"] = len(bounded)
            meta["visible_group_count"] = visible_group_count
            meta["group_split_count"] = 0
            meta["skipped_complete_group_count"] = skipped_complete_group_count
            meta["answerability_model_elapsed_ms"] = round(
                answerability_model_elapsed_ms, 1
            )
            break
        last_error = DocumentRagGenerationError(
            "document_answer_generation_failed"
        )
    if result is None:
        raise DocumentRagGenerationError("document_answer_generation_failed") from last_error

    visible_candidates = [
        candidate
        for candidate in candidates
        if str(candidate.get("candidate_id") or "") in visible_candidate_ids
    ]
    return _validate_answerability_result(
        result,
        question=str(question or "").strip(),
        visible_candidates=visible_candidates,
    ), meta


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
    target_rescue_added_group_count = 0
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
    (
        initial_visible_candidates,
        initial_visible_group_count,
        _initial_skipped_complete_group_count,
    ) = _select_complete_candidate_groups(
        candidates,
        group_limit=ANSWERABILITY_PRIMARY_GROUP_LIMIT,
        atom_limit=ANSWERABILITY_ATOM_LIMIT,
    )
    initial_visible_count = len(initial_visible_candidates)
    if (
        rescue_eligible
        and initial_visible_group_count >= ANSWERABILITY_PRIMARY_GROUP_LIMIT
    ):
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
            initial_group_ids = {
                group_id
                for group_id, _members in _ordered_candidate_groups(
                    initial_visible_candidates
                )
            }
            initial_candidate_ids = {
                str(candidate.get("candidate_id") or "")
                for candidate in initial_visible_candidates
            }
            eligible_rescue_candidates: list[dict[str, Any]] = []
            for group_id, members in _ordered_candidate_groups(rescue_candidates):
                member_ids = {
                    str(candidate.get("candidate_id") or "")
                    for candidate in members
                }
                if group_id in initial_group_ids or member_ids & initial_candidate_ids:
                    continue
                eligible_rescue_candidates.extend(members)
            remaining_group_slots = max(
                0,
                ANSWERABILITY_PRIMARY_GROUP_LIMIT - initial_visible_group_count,
            )
            remaining_atom_slots = max(
                0,
                ANSWERABILITY_ATOM_LIMIT - initial_visible_count,
            )
            (
                new_rescue_candidates,
                target_rescue_added_group_count,
                rescue_skipped_complete_group_count,
            ) = _select_complete_candidate_groups(
                eligible_rescue_candidates,
                group_limit=remaining_group_slots,
                atom_limit=remaining_atom_slots,
            )
            target_rescue_added_count = len(new_rescue_candidates)
            combined_candidates = [
                *initial_visible_candidates,
                *new_rescue_candidates,
            ]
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
            model_meta["answerability_model_elapsed_ms"] = round(
                float(model_meta.get("answerability_model_elapsed_ms") or 0.0)
                + float(
                    rescue_model_meta.get("answerability_model_elapsed_ms") or 0.0
                ),
                1,
            )
            model_meta["skipped_complete_group_count"] = (
                int(model_meta.get("skipped_complete_group_count") or 0)
                + rescue_skipped_complete_group_count
            )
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
    selected = [
        {
            key: value
            for key, value in candidate.items()
            if key not in {"retrieval_group_id", "retrieval_group_order"}
        }
        for candidate in selected
    ]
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
    return {
        "answer_status": answer_status,
        "answerability": answerability,
        "answer_text": decision["answer_text"],
        "clarifying_question": decision["clarifying_question"],
        "missing_information": decision["missing_information"],
        "evidence_tier": evidence_tier,
        "selected_candidates": selected,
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
            "target_rescue_added_group_count": target_rescue_added_group_count,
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
            "answerability_model_elapsed_ms": float(
                model_meta.get("answerability_model_elapsed_ms") or 0.0
            ),
            "visible_group_count": int(
                winning_model_meta.get("visible_group_count") or 0
            ),
            "group_split_count": int(
                model_meta.get("group_split_count") or 0
            )
            + int(winning_retrieval_meta.get("group_split_count") or 0),
            "skipped_complete_group_count": int(
                model_meta.get("skipped_complete_group_count") or 0
            )
            + int(
                winning_retrieval_meta.get("skipped_complete_group_count") or 0
            ),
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
            "target_rescue_count": 1 if target_rescue_applied else 0,
            "target_rescue_added_count": target_rescue_added_count,
            "target_rescue_added_group_count": target_rescue_added_group_count,
            "target_rescue_skip_reason": rescue_skip_reason or None,
            "group_split_count": int(
                model_meta.get("group_split_count") or 0
            )
            + int(winning_retrieval_meta.get("group_split_count") or 0),
            "skipped_complete_group_count": int(
                model_meta.get("skipped_complete_group_count") or 0
            )
            + int(
                winning_retrieval_meta.get("skipped_complete_group_count") or 0
            ),
        },
    }
