from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.database import fetch_all
from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.retrieval.pg_qdrant_stack import search_document_source_hybrid, search_kb_hybrid
from app.retrieval.reranker import rerank
from app.services.document_distillation_skill_projection_service import projection_asset_id
from app.services.knowledge_item_service import build_approved_source_grounding_candidates


ANSWERABILITY_TASK = "document_rag_answerability"
EvidenceTier = Literal["approved_knowledge", "source_document"]
Answerability = Literal["direct", "partial", "none", "needs_clarification", "conflict"]
_AGE_RANGE_QUERY_RE = re.compile(r"(?:适用|使用)?年龄(?:范围|范畴|限制)|多大年龄|几岁(?:以上|以下)?")


class DocumentRagAnswerabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerability: Answerability = "none"
    answer_text: str = ""
    selected_candidate_ids: list[str] = Field(default_factory=list)
    missing_information: str = ""
    clarifying_question: str = ""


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
    digest = hashlib.sha256(f"{prefix}:{value}".encode("utf-8")).hexdigest()[:32]
    return f"rag_{prefix}_{digest}"


def _normalize_hit(hit: dict[str, Any], *, tier: EvidenceTier) -> dict[str, Any]:
    chunk_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
    prefix = "approved" if tier == "approved_knowledge" else "source"
    return {
        "candidate_id": _candidate_id(prefix, chunk_id or json.dumps(hit, sort_keys=True, default=str)),
        "evidence_tier": tier,
        "review_status": "approved" if tier == "approved_knowledge" else "source_only",
        "chunk_id": chunk_id,
        "source_scope": hit.get("source_scope"),
        "source_chunk_id": hit.get("source_chunk_id") or chunk_id,
        "ref_id": hit.get("ref_id"),
        "doc_id": hit.get("doc_id"),
        "doc_title": str(hit.get("doc_title") or "").strip(),
        "version_id": hit.get("version_id"),
        "run_id": hit.get("run_id"),
        "file_id": hit.get("file_id"),
        "page_no": hit.get("page_no"),
        "paragraph_id": hit.get("paragraph_id"),
        "source_type": hit.get("source_type") or (
            "table" if str(hit.get("paragraph_id") or "").startswith("table:") else "paragraph"
        ),
        "text": str(hit.get("text") or hit.get("chunk_text") or "").strip()[:1600],
        "source_refs": list(hit.get("source_refs") or []),
        "retrieval_scores": {
            "lexical": float(hit.get("_lexical_score") or 0.0),
            "semantic": float(hit.get("_semantic_score") or 0.0),
            "rrf": float(hit.get("_rrf_score") or 0.0),
            "hybrid": float(hit.get("retrieval_score") or 0.0),
        },
        "retrieval_mode": hit.get("_retrieval_mode"),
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
        metadata = metadata_by_id.get(projection_asset_id(str(candidate.get("chunk_id") or "")), {})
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


def retrieve_dual_layer_candidates(
    conn: Any,
    *,
    query: str,
    scope: dict[str, list[str]],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ordinary_ids = list(scope.get("ordinary_kb_doc_ids") or [])
    distilled_ids = list(scope.get("distilled_kb_doc_ids") or [])
    source_run_ids = list(scope.get("document_source_run_ids") or [])
    legacy_collection_ids = list(scope.get("legacy_collection_ids") or [])
    candidate_limit = max(top_k, 12)

    ordinary_hits = search_kb_hybrid(
        query=query,
        doc_ids=ordinary_ids,
        top_k=candidate_limit,
        conn=conn,
    ) if ordinary_ids else []
    approved_hits = search_kb_hybrid(
        query=query,
        doc_ids=distilled_ids,
        top_k=candidate_limit,
        conn=conn,
    ) if distilled_ids else []
    if not approved_hits and collection_id:
        legacy_collection_ids.insert(0, collection_id)
    for legacy_collection_id in dict.fromkeys(legacy_collection_ids):
        approved_hits.extend(
            _legacy_approved_candidates(conn, legacy_collection_id, query, candidate_limit)
        )
    source_hits, source_meta = search_document_source_hybrid(
        run_ids=source_run_ids,
        query=query,
        top_k=candidate_limit,
        conn=conn,
    ) if source_run_ids else ([], {"retrieval_mode": "lexical_only", "semantic_ready": False})

    candidates = [
        *(_normalize_hit(hit, tier="approved_knowledge") for hit in approved_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in ordinary_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in source_hits),
    ]
    _hydrate_approved_source_refs(conn, candidates)
    candidates = _dedupe_candidates(candidates)
    reranked = rerank_fn(
        query,
        candidates,
        top_k=max(1, int(top_k)),
        text_key="text",
        score_key="_rerank_score",
    )
    reranker_applied = bool(reranked) and all("_rerank_score" in candidate for candidate in reranked)
    for candidate in reranked:
        candidate["retrieval_scores"]["reranker"] = float(candidate.get("_rerank_score") or 0.0)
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
        "candidate_counts": {
            "approved": len(approved_hits),
            "ordinary_source": len(ordinary_hits),
            "document_source": len(source_hits),
        },
    }


def _default_answerability_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=ANSWERABILITY_TASK,
        context=context,
        output_model=DocumentRagAnswerabilityResult,
        model_override=resolve_task_model(ANSWERABILITY_TASK),
        deterministic=True,
    )


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not candidates:
        return DocumentRagAnswerabilityResult().model_dump(), {"llm_mode": "not_called"}
    bounded = [
        {
            "candidate_id": candidate["candidate_id"],
            "evidence_tier": candidate["evidence_tier"],
            "doc_title": candidate.get("doc_title"),
            "page_no": candidate.get("page_no"),
            "source_type": candidate.get("source_type"),
            "text": str(candidate.get("text") or "")[:1600],
        }
        for candidate in candidates[:12]
    ]
    try:
        raw, meta = call_fn(
            {
                "source_kind": "document_rag",
                "source_id": "document-rag-answerability",
                "question": str(question or "").strip(),
                "candidates": bounded,
            }
        )
        result = DocumentRagAnswerabilityResult.model_validate(raw).model_dump()
    except Exception as exc:  # noqa: BLE001 - retrieval must fail closed on model errors
        return DocumentRagAnswerabilityResult().model_dump(), {
            "llm_mode": "error",
            "error_kind": type(exc).__name__,
        }
    if str(meta.get("llm_mode") or "") not in {"remote", "mock"}:
        return DocumentRagAnswerabilityResult().model_dump(), meta

    candidate_ids = {candidate["candidate_id"] for candidate in candidates}
    selected = list(dict.fromkeys(str(value or "") for value in result["selected_candidate_ids"] if str(value or "")))
    if any(candidate_id not in candidate_ids for candidate_id in selected):
        return DocumentRagAnswerabilityResult().model_dump(), {**meta, "invalid_selected_candidate": True}
    if result["answerability"] in {"direct", "partial"} and not selected:
        return DocumentRagAnswerabilityResult().model_dump(), {**meta, "missing_selected_candidate": True}
    if result["answerability"] in {"none", "needs_clarification", "conflict"}:
        result["answer_text"] = ""
        result["selected_candidate_ids"] = []
    else:
        result["selected_candidate_ids"] = selected
    if result["answerability"] == "none" and _AGE_RANGE_QUERY_RE.search(str(question or "")):
        result["answerability"] = "needs_clarification"
        result["missing_information"] = result["missing_information"] or "缺少具体药物和目标人群"
        result["clarifying_question"] = "请明确具体抗癫痫药物，以及关注儿童、成人、孕妇还是老年人。"
    return result, meta


def run_dual_layer_rag(
    conn: Any,
    *,
    question: str,
    retrieval_query: str | None = None,
    scope: dict[str, list[str]],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
) -> dict[str, Any]:
    candidates, retrieval_meta = retrieve_dual_layer_candidates(
        conn,
        query=str(retrieval_query or question),
        scope=scope,
        collection_id=collection_id,
        top_k=top_k,
        rerank_fn=rerank_fn,
    )
    decision, model_meta = assess_answerability(
        question=question,
        candidates=candidates,
        call_fn=answerability_call,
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
        answer_status = "possible_distillation_gap" if tiers == {"source_document"} else "answered"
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
