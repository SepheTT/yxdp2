from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.database import fetch_all
from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.retrieval.reranker import rerank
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
ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT = 8
ANSWERABILITY_PRIMARY_TEXT_LIMIT = 1200
ANSWERABILITY_RETRY_CANDIDATE_LIMIT = 4
ANSWERABILITY_RETRY_TEXT_LIMIT = 800
MODEL_PARENT_CONTEXT_TEXT_LIMIT = 1600
EvidenceTier = Literal["approved_knowledge", "source_document"]
Answerability = Literal["direct", "partial", "none", "needs_clarification", "conflict"]


class DocumentRagAnswerabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerability: Answerability = "none"
    answer_text: str = ""
    selected_candidate_ids: list[str] = Field(default_factory=list)
    missing_information: str = ""
    clarifying_question: str = ""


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
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ordinary_ids = list(scope.get("ordinary_kb_doc_ids") or [])
    distilled_ids = list(scope.get("distilled_kb_doc_ids") or [])
    source_run_ids = list(scope.get("document_source_run_ids") or [])
    candidate_limit = max(top_k, 12)

    kb_hits, gateway_bundle = _gateway_kb_candidates(
        conn,
        query=query,
        scope=scope,
        authorization_context=authorization_context,
        candidate_budget=SOURCE_CANDIDATE_POOL_LIMIT,
    )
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
    # Preserve document-title context through reranking. Named-document
    # questions otherwise lose the metadata signal after lexical recall because
    # the cross-encoder used to see only the chunk body.
    rerank_candidates = [
        {
            **candidate,
            "_rerank_text": "\n".join(
                part
                for part in (
                    str(candidate.get("doc_title") or "").strip(),
                    str(candidate.get("text") or "").strip(),
                )
                if part
            ),
        }
        for candidate in candidates
    ]
    reranked = rerank_fn(
        query,
        rerank_candidates,
        top_k=max(1, int(top_k)),
        text_key="_rerank_text",
        score_key="_rerank_score",
    )
    for candidate in reranked:
        candidate.pop("_rerank_text", None)
    reranker_applied = bool(reranked) and all("_rerank_score" in candidate for candidate in reranked)
    if reranker_applied:
        for candidate in reranked:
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
    return reranked, {
        "retrieval_mode": retrieval_mode,
        "reranker_applied": reranker_applied,
        "source_embedding_status": source_meta.get("embedding_status"),
        "retrieval_contract_version": (
            gateway_bundle.trace.get("retrieval_contract_version") if gateway_bundle else None
        ),
        "authorization_scope_hash": (
            gateway_bundle.trace.get("authorization_scope_hash") if gateway_bundle else None
        ),
        "retrieval_receipt": gateway_bundle.receipt if gateway_bundle else None,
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
        "limitations": list(gateway_bundle.limitations) if gateway_bundle else [],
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


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
    retry_call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not candidates:
        return DocumentRagAnswerabilityResult().model_dump(), {"llm_mode": "not_called"}
    attempts = (
        (ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT, ANSWERABILITY_PRIMARY_TEXT_LIMIT),
        (ANSWERABILITY_RETRY_CANDIDATE_LIMIT, ANSWERABILITY_RETRY_TEXT_LIMIT),
    )
    last_error: Exception | None = None
    result: dict[str, Any] | None = None
    meta: dict[str, Any] = {}
    visible_candidate_ids: set[str] = set()
    attempt_modes: list[str] = []
    for attempt_index, (candidate_limit, text_limit) in enumerate(attempts):
        bounded = [
            {
                "candidate_id": candidate["candidate_id"],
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
            for candidate in candidates[:candidate_limit]
        ]
        try:
            call_context = {
                "source_kind": "document_rag",
                "source_id": "document-rag-answerability",
                "question": str(question or "").strip(),
                "candidates": bounded,
            }
            active_call_fn = call_fn if attempt_index == 0 else (retry_call_fn or call_fn)
            raw, current_meta = active_call_fn(call_context)
            current_result = DocumentRagAnswerabilityResult.model_validate(
                raw
            ).model_dump()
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
            result = current_result
            meta = dict(current_meta)
            visible_candidate_ids = {
                str(candidate["candidate_id"]) for candidate in bounded
            }
            meta["structured_retry_count"] = attempt_index
            meta["structured_attempt_modes"] = list(attempt_modes)
            break
        last_error = DocumentRagGenerationError(
            "document_answer_generation_failed"
        )
    if result is None:
        raise DocumentRagGenerationError("document_answer_generation_failed") from last_error

    selected = list(
        dict.fromkeys(
            str(value or "")
            for value in result["selected_candidate_ids"]
            if str(value or "") in visible_candidate_ids
        )
    )
    if result["answerability"] in {"none", "needs_clarification", "conflict"}:
        result["answer_text"] = ""
        result["selected_candidate_ids"] = []
    else:
        result["selected_candidate_ids"] = selected
        if not selected:
            raise DocumentRagGenerationError("document_answer_missing_source_selection")
    return result, meta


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
    candidates, retrieval_meta = retrieve_dual_layer_candidates(
        conn,
        query=str(retrieval_query or question),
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
    by_id = {candidate["candidate_id"]: candidate for candidate in candidates}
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
    return {
        "answer_status": answer_status,
        "answerability": answerability,
        "answer_text": decision["answer_text"],
        "clarifying_question": decision["clarifying_question"],
        "missing_information": decision["missing_information"],
        "evidence_tier": evidence_tier,
        "selected_candidates": selected,
        "retrieval_mode": retrieval_meta["retrieval_mode"],
        "reranker_applied": retrieval_meta["reranker_applied"],
        "retrieval_meta": retrieval_meta,
        "answerability_model_mode": model_meta.get("llm_mode"),
    }
