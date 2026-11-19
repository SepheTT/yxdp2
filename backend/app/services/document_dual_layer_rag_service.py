from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.core.database import fetch_all
from app.core.forbidden_models import ForbiddenModelError
from app.llm.client import get_llm_client
from app.llm.embedding import embed_texts_with_diagnostics
from app.llm.model_router import resolve_task_model
from app.retrieval.reranker import get_reranker_status, is_reranker_ready_in_process, rerank, rerank_before_deadline
from app.retrieval.query_priority_terms import prioritize_candidates
from app.services.document_distillation_skill_projection_service import projection_asset_id
from app.services.document_rag_answerability_runtime import (
    AnswerabilityRuntimeSession,
    DocumentRagAnswerabilityUnavailable,
    build_answerability_snapshot,
    open_answerability_runtime_session,
    resolve_qualified_answerability_profile,
)
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RETRIEVAL_RECEIPT_VERSION,
    RequestedScope,
    RetrievedContextBundle,
    rank_validated_candidates,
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


class RetrievalProvenanceError(RuntimeError):
    """Final Document RAG provenance is missing or self-contradictory."""


def resolve_authoritative_retrieval_provenance(
    retrieval_meta: dict[str, Any] | None,
    *,
    selected_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the one authoritative provenance object for a final RAG answer.

    A missing mode preserves the historical single-receipt interpretation.  An
    explicit chain mode is fail-closed: callers must never silently fall back to
    the initial receipt when the chain that covers final selected evidence is
    missing or contradictory.
    """

    if not isinstance(retrieval_meta, dict):
        return None
    mode = str(retrieval_meta.get("retrieval_provenance_mode") or "").strip()
    if mode in {"", "single_receipt"}:
        if (
            "retrieval_receipt_chain" in retrieval_meta
            or "retrieval_receipt_role" in retrieval_meta
        ):
            raise RetrievalProvenanceError("single_retrieval_provenance_conflict")
        receipt = retrieval_meta.get("retrieval_receipt")
        if isinstance(receipt, dict):
            return receipt
        if mode == "single_receipt":
            raise RetrievalProvenanceError("single_retrieval_receipt_missing")
        return None
    if mode != "receipt_chain":
        raise RetrievalProvenanceError("retrieval_provenance_mode_unknown")
    if selected_candidates is None or selected_candidates == []:
        raise RetrievalProvenanceError(
            "retrieval_provenance_selected_candidates_missing"
        )
    if not isinstance(selected_candidates, list):
        raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
    if str(retrieval_meta.get("retrieval_receipt_role") or "") != "initial_stage":
        raise RetrievalProvenanceError("retrieval_receipt_role_invalid")

    initial_receipt = retrieval_meta.get("retrieval_receipt")
    chain = retrieval_meta.get("retrieval_receipt_chain")
    if not isinstance(initial_receipt, dict) or not isinstance(chain, dict):
        raise RetrievalProvenanceError("retrieval_receipt_chain_missing")
    if str(chain.get("mode") or "") != "receipt_chain":
        raise RetrievalProvenanceError("retrieval_receipt_chain_mode_invalid")
    coverage = chain.get("selected_candidate_coverage")
    receipts = chain.get("receipts")
    if not isinstance(coverage, list) or not isinstance(receipts, list):
        raise RetrievalProvenanceError("retrieval_receipt_chain_shape_invalid")
    if not coverage:
        raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")

    receipts_by_stage: dict[str, dict[str, Any]] = {}
    for entry in receipts:
        if not isinstance(entry, dict) or not isinstance(entry.get("receipt"), dict):
            raise RetrievalProvenanceError("retrieval_receipt_chain_entry_invalid")
        stage = str(entry.get("retrieval_stage") or "").strip()
        if not stage or stage in receipts_by_stage:
            raise RetrievalProvenanceError("retrieval_receipt_chain_stage_invalid")
        receipts_by_stage[stage] = entry["receipt"]
    if set(receipts_by_stage) != {"initial", "target_rescue"}:
        raise RetrievalProvenanceError("retrieval_receipt_chain_stage_missing")
    if receipts_by_stage["initial"] != initial_receipt:
        raise RetrievalProvenanceError("initial_retrieval_receipt_conflict")
    chain_scope_hash = str(chain.get("authorization_scope_hash") or "").strip()
    if not chain_scope_hash:
        raise RetrievalProvenanceError("retrieval_receipt_chain_scope_missing")
    receipt_indexes: dict[str, dict[str, str]] = {}
    receipt_hashes: dict[str, str] = {}
    combined_receipt_scopes: dict[str, str] = {}
    for stage, receipt in receipts_by_stage.items():
        if (
            str(receipt.get("authorization_scope_hash") or "").strip()
            != chain_scope_hash
        ):
            raise RetrievalProvenanceError("retrieval_receipt_chain_scope_conflict")
        if str(receipt.get("contract_version") or "") != RETRIEVAL_RECEIPT_VERSION:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        receipt_hash = str(receipt.get("receipt_hash") or "").strip()
        receipt_payload = {
            key: value for key, value in receipt.items() if key != "receipt_hash"
        }
        if not receipt_hash or _stable_payload_hash(receipt_payload) != receipt_hash:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        candidate_ids = receipt.get("candidate_ids")
        candidate_scope_hashes = receipt.get("candidate_scope_hashes")
        if (
            not isinstance(candidate_ids, list)
            or not isinstance(candidate_scope_hashes, list)
            or len(candidate_ids) != len(candidate_scope_hashes)
        ):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        stage_index: dict[str, str] = {}
        for raw_candidate_id, raw_scope_hash in zip(
            candidate_ids,
            candidate_scope_hashes,
        ):
            retrieval_candidate_id = str(raw_candidate_id or "").strip()
            candidate_scope_hash = str(raw_scope_hash or "").strip()
            if not retrieval_candidate_id or not candidate_scope_hash:
                raise RetrievalProvenanceError(
                    "retrieval_provenance_coverage_invalid"
                )
            existing_stage_scope = stage_index.get(retrieval_candidate_id)
            if (
                existing_stage_scope is not None
                and existing_stage_scope != candidate_scope_hash
            ):
                raise RetrievalProvenanceError(
                    "retrieval_provenance_coverage_invalid"
                )
            existing_chain_scope = combined_receipt_scopes.get(
                retrieval_candidate_id
            )
            if (
                existing_chain_scope is not None
                and existing_chain_scope != candidate_scope_hash
            ):
                raise RetrievalProvenanceError(
                    "retrieval_provenance_coverage_invalid"
                )
            stage_index.setdefault(retrieval_candidate_id, candidate_scope_hash)
            combined_receipt_scopes.setdefault(
                retrieval_candidate_id,
                candidate_scope_hash,
            )
        receipt_indexes[stage] = stage_index
        receipt_hashes[stage] = receipt_hash

    expected_candidates: dict[str, dict[str, str]] = {}
    for candidate in selected_candidates:
        if not isinstance(candidate, dict):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        candidate_id = str(candidate.get("candidate_id") or "").strip()
        retrieval_candidate_id = str(candidate.get("chunk_id") or "").strip()
        exact_evidence_scope = candidate.get("exact_evidence_scope")
        if (
            not candidate_id
            or candidate_id in expected_candidates
            or not retrieval_candidate_id
            or not isinstance(exact_evidence_scope, dict)
            or not exact_evidence_scope
        ):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        expected_candidates[candidate_id] = {
            "retrieval_candidate_id": retrieval_candidate_id,
            "candidate_scope_hash": _stable_payload_hash(exact_evidence_scope),
        }

    coverage_by_candidate_id: dict[str, dict[str, str]] = {}
    required_coverage_fields = (
        "candidate_id",
        "retrieval_candidate_id",
        "candidate_scope_hash",
        "receipt_hash",
        "retrieval_stage",
    )
    for entry in coverage:
        if not isinstance(entry, dict):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        normalized = {
            field: str(entry.get(field) or "").strip()
            for field in required_coverage_fields
        }
        if not all(normalized.values()):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        candidate_id = normalized["candidate_id"]
        stage = normalized["retrieval_stage"]
        retrieval_candidate_id = normalized["retrieval_candidate_id"]
        candidate_scope_hash = normalized["candidate_scope_hash"]
        if candidate_id in coverage_by_candidate_id:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        if stage not in {"initial", "target_rescue"}:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        if normalized["receipt_hash"] != receipt_hashes[stage]:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        if receipt_indexes[stage].get(retrieval_candidate_id) != candidate_scope_hash:
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
        coverage_by_candidate_id[candidate_id] = normalized

    if set(coverage_by_candidate_id) != set(expected_candidates):
        raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
    for candidate_id, expected in expected_candidates.items():
        covered = coverage_by_candidate_id[candidate_id]
        if (
            covered["retrieval_candidate_id"]
            != expected["retrieval_candidate_id"]
            or covered["candidate_scope_hash"]
            != expected["candidate_scope_hash"]
        ):
            raise RetrievalProvenanceError("retrieval_provenance_coverage_invalid")
    return chain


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


def _stable_payload_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validated_receipt_candidate_index(
    retrieval_meta: dict[str, Any],
    *,
    stage: str,
    expected_query: str,
) -> tuple[dict[str, dict[str, str]], dict[str, Any]] | None:
    """Validate one real gateway receipt without changing its v1 contract."""

    receipt = retrieval_meta.get("retrieval_receipt")
    if not isinstance(receipt, dict):
        return None
    if str(receipt.get("contract_version") or "") != RETRIEVAL_RECEIPT_VERSION:
        return None
    receipt_scope_hash = str(receipt.get("authorization_scope_hash") or "").strip()
    meta_scope_hash = str(retrieval_meta.get("authorization_scope_hash") or "").strip()
    query_hash = str(receipt.get("query_hash") or "").strip()
    receipt_hash = str(receipt.get("receipt_hash") or "").strip()
    if (
        not receipt_scope_hash
        or not meta_scope_hash
        or receipt_scope_hash != meta_scope_hash
        or query_hash != _stable_payload_hash(expected_query)
        or not receipt_hash
    ):
        return None
    receipt_payload = {
        key: value for key, value in receipt.items() if key != "receipt_hash"
    }
    if _stable_payload_hash(receipt_payload) != receipt_hash:
        return None
    candidate_ids = receipt.get("candidate_ids")
    candidate_scope_hashes = receipt.get("candidate_scope_hashes")
    if not isinstance(candidate_ids, list) or not isinstance(candidate_scope_hashes, list):
        return None
    if len(candidate_ids) != len(candidate_scope_hashes):
        return None
    index: dict[str, dict[str, str]] = {}
    for candidate_id, candidate_scope_hash in zip(
        candidate_ids,
        candidate_scope_hashes,
    ):
        retrieval_candidate_id = str(candidate_id or "").strip()
        scope_hash = str(candidate_scope_hash or "").strip()
        if not retrieval_candidate_id or not scope_hash:
            return None
        existing = index.get(retrieval_candidate_id)
        if existing is not None and existing["candidate_scope_hash"] != scope_hash:
            return None
        index.setdefault(
            retrieval_candidate_id,
            {
                "retrieval_stage": stage,
                "receipt_hash": receipt_hash,
                "candidate_scope_hash": scope_hash,
            },
        )
    return index, dict(receipt)


def _build_target_rescue_receipt_chain(
    *,
    initial_retrieval_meta: dict[str, Any],
    rescue_retrieval_meta: dict[str, Any],
    selected_candidate_ids: list[str],
    combined_candidates: list[dict[str, Any]],
    initial_query: str,
    rescue_query: str,
) -> dict[str, Any] | None:
    """Bind every selected model candidate to an unchanged real receipt."""

    initial_validated = _validated_receipt_candidate_index(
        initial_retrieval_meta,
        stage="initial",
        expected_query=initial_query,
    )
    rescue_validated = _validated_receipt_candidate_index(
        rescue_retrieval_meta,
        stage="target_rescue",
        expected_query=rescue_query,
    )
    if initial_validated is None or rescue_validated is None:
        return None
    initial_index, initial_receipt = initial_validated
    rescue_index, rescue_receipt = rescue_validated
    initial_scope_hash = str(initial_receipt.get("authorization_scope_hash") or "")
    rescue_scope_hash = str(rescue_receipt.get("authorization_scope_hash") or "")
    if initial_scope_hash != rescue_scope_hash:
        return None

    receipt_index = dict(initial_index)
    for retrieval_candidate_id, rescue_identity in rescue_index.items():
        existing = receipt_index.get(retrieval_candidate_id)
        if (
            existing is not None
            and existing["candidate_scope_hash"]
            != rescue_identity["candidate_scope_hash"]
        ):
            return None
        receipt_index.setdefault(retrieval_candidate_id, rescue_identity)

    candidates_by_id: dict[str, dict[str, Any]] = {}
    for candidate in combined_candidates:
        candidate_id = str(candidate.get("candidate_id") or "").strip()
        if not candidate_id:
            continue
        existing = candidates_by_id.get(candidate_id)
        if existing is not None and existing != candidate:
            return None
        candidates_by_id[candidate_id] = candidate

    coverage: list[dict[str, str]] = []
    seen_selected: set[str] = set()
    for selected_candidate_id in selected_candidate_ids:
        candidate_id = str(selected_candidate_id or "").strip()
        if not candidate_id or candidate_id in seen_selected:
            return None
        seen_selected.add(candidate_id)
        candidate = candidates_by_id.get(candidate_id)
        if candidate is None:
            return None
        retrieval_candidate_id = str(candidate.get("chunk_id") or "").strip()
        exact_evidence_scope = candidate.get("exact_evidence_scope")
        if not retrieval_candidate_id or not isinstance(exact_evidence_scope, dict):
            return None
        receipt_identity = receipt_index.get(retrieval_candidate_id)
        candidate_scope_hash = _stable_payload_hash(exact_evidence_scope)
        if (
            receipt_identity is None
            or receipt_identity["candidate_scope_hash"] != candidate_scope_hash
        ):
            return None
        coverage.append(
            {
                "candidate_id": candidate_id,
                "retrieval_candidate_id": retrieval_candidate_id,
                "candidate_scope_hash": candidate_scope_hash,
                "receipt_hash": receipt_identity["receipt_hash"],
                "retrieval_stage": receipt_identity["retrieval_stage"],
            }
        )

    if len(coverage) != len(selected_candidate_ids):
        return None
    return {
        "mode": "receipt_chain",
        "authorization_scope_hash": initial_scope_hash,
        "receipts": [
            {"retrieval_stage": "initial", "receipt": initial_receipt},
            {"retrieval_stage": "target_rescue", "receipt": rescue_receipt},
        ],
        "selected_candidate_coverage": coverage,
    }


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
        **({"named_document_topic_anchor": True,
            "matched_document_fragment": hit.get("matched_document_fragment")}
           if hit.get("named_document_topic_anchor") else {}),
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
    provider_recall_budget: int | None,
    candidate_budget: int,
    context_token_budget: int = 3200,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    query_embedding_trace: dict[str, Any] | None = None,
    semantic_enabled: bool = True,
    rank_only_fusion: bool = False,
    prioritize_query_terms: bool = False,
    query_title_context: bool = False,
    named_doc_ids: tuple[str, ...] = (),
    allow_figure_text: bool = False,
) -> tuple[list[dict[str, Any]], RetrievedContextBundle | None]:
    patient_ids = scope.get("patient_record_doc_ids")
    if patient_ids is not None:
        if (authorization_context is None or authorization_context.kind != "patient_record" or
            any(scope.get(k) for k in ("ordinary_kb_doc_ids", "distilled_kb_doc_ids", "document_source_run_ids"))):
            raise ValueError("PATIENT_RECORD_EXACT_SCOPE_REQUIRED")
        bundle = search_documents(conn, query=query, authorization_context=authorization_context,
            requested_scope=RequestedScope(requested_doc_ids=tuple(patient_ids)),
            provider_recall_budget=provider_recall_budget, candidate_budget=candidate_budget,
            deadline_monotonic=deadline_monotonic, query_vector=query_vector, semantic_enabled=semantic_enabled)
        return list(bundle.candidates), bundle
    if authorization_context is not None and authorization_context.kind == "patient_record":
        raise ValueError("PATIENT_RECORD_EXACT_SCOPE_REQUIRED")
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
        provider_recall_budget=provider_recall_budget,
        candidate_budget=candidate_budget,
        context_token_budget=context_token_budget,
        deadline_monotonic=deadline_monotonic,
        query_vector=query_vector,
        query_embedding_status=query_embedding_status,
        query_embedding_trace=query_embedding_trace,
        semantic_enabled=semantic_enabled,
        **({"rank_only_fusion": True} if rank_only_fusion else {}),
        **({"allow_figure_text": True} if allow_figure_text else {}),
        **({"prioritize_query_terms": True} if prioritize_query_terms else {}),
        **({"query_title_context": True} if query_title_context else {}),
        **({"named_doc_ids": tuple(named_doc_ids)} if named_doc_ids else {}),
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
    prepare_query_embedding: bool = False,
    require_preloaded_reranker: bool = False,
    provider_recall_budget: int | None = None,
    candidate_pool_limit: int = SOURCE_CANDIDATE_POOL_LIMIT,
    rank_only_fusion: bool = False,
    prioritize_query_terms: bool = False,
    preserve_query_reserves: bool = False,
    ranking_execution: dict | None = None,
    scoring_execution: dict | None = None,
    cross_document_read: bool = False,
    allow_figure_text: bool = False,
    ranking_policy: str | None = None,
    named_doc_ids: tuple[str, ...] = (),
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from app.services.source_qa_retrieval_policy import VERSION as QA_CURRENT_RANKING, SUPPORTED_VERSIONS as QA_RANKINGS, select_ranking, COMBINED_POLICY, COMBINED_POLICIES
    from app.services.source_qa_contract import CPU_PROBE_REUSE_POLICY
    if ranking_policy is not None and ranking_policy not in QA_RANKINGS:
        raise ValueError("source_qa_ranking_policy_invalid")
    if ranking_execution is not None and (ranking_execution not in [{"version": v, "reuse_probe": True} for v in COMBINED_POLICIES] or ranking_policy not in QA_RANKINGS or not preserve_query_reserves):
        raise ValueError("source_qa_ranking_execution_invalid")
    if scoring_execution is not None and (scoring_execution != {"version": CPU_PROBE_REUSE_POLICY, "reuse_probe": True} or ranking_policy not in QA_RANKINGS):
        raise ValueError("source_qa_scoring_execution_invalid")
    if cross_document_read and (ranking_policy != QA_CURRENT_RANKING or not preserve_query_reserves):
        raise ValueError("source_qa_cross_document_read_policy_invalid")
    retrieval_started = time.monotonic()
    embedding_elapsed_ms = 0.0
    if prepare_query_embedding and query_embedding_status is None:
        embedding_started = time.monotonic()
        vectors, query_embedding_status, diagnostic = embed_texts_with_diagnostics(
            [str(query or "")],
            timeout=3.0,
        )
        embedding_elapsed_ms = round(
            (time.monotonic() - embedding_started) * 1000,
            1,
        )
        query_embedding_trace = {
            "status": query_embedding_status,
            "failure_kind": diagnostic.get("failure_kind"),
            "http_status": diagnostic.get("http_status"),
            "elapsed_ms": embedding_elapsed_ms,
        }
        if query_embedding_status == "remote_ok" and vectors and vectors[0]:
            query_vector = vectors[0]
        else:
            query_vector = None
            semantic_enabled = False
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
        provider_recall_budget=provider_recall_budget,
        candidate_budget=max(top_k, int(candidate_pool_limit)),
        deadline_monotonic=deadline_monotonic,
        query_vector=query_vector,
        query_embedding_status=query_embedding_status,
        query_embedding_trace=query_embedding_trace,
        semantic_enabled=semantic_enabled,
        rank_only_fusion=rank_only_fusion,
        **({"allow_figure_text": True} if allow_figure_text else {}),
        **({"prioritize_query_terms": True} if prioritize_query_terms else {}),
        **({"query_title_context": True} if ranking_policy == QA_CURRENT_RANKING else {}),
        **({"named_doc_ids": tuple(named_doc_ids)} if named_doc_ids and ranking_policy == QA_CURRENT_RANKING else {}),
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
    gateway_candidate_count = len(rerank_candidates)
    # Retain the available scores for cross-document admission even when the
    # scorer uses its ordinary path. Single-source pools need no new reserves.
    cross_document_reserves = cross_document_read and len({
        c["doc_id"] for c in rerank_candidates if c.get("doc_id")
    }) > 1
    common_reserves = ranking_execution is not None or cross_document_reserves
    qualified_reserves = cross_document_reserves or (
        ranking_execution is not None and ranking_execution["version"] == COMBINED_POLICY
    )
    selection_audit = {} if common_reserves or ranking_policy == QA_CURRENT_RANKING else None
    runtime_settings = None
    if rerank_fn is rerank:
        from app.services.reranker_settings_service import resolve_reranker_settings
        runtime_settings = resolve_reranker_settings()
    reranker_status = get_reranker_status(load_model=False, runtime_settings=runtime_settings) if rerank_fn is rerank else {}
    reranker_loaded_before = (
        is_reranker_ready_in_process(runtime_settings=runtime_settings) if rerank_fn is rerank else None
    )
    reranker_skipped_reason: str | None = None
    if retrieval_status == "degraded":
        reranker_skipped_reason = "retrieval_degraded"
    elif (
        require_preloaded_reranker
        and rerank_fn is rerank
        and bool(reranker_status.get("enabled"))
        and not reranker_loaded_before
        and reranker_status.get("backend") != "remote"
        and not reranker_status.get("config_version")
    ):
        reranker_skipped_reason = "not_ready"
    elif deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        reranker_skipped_reason = "deadline_exhausted"
    reranker_started = time.monotonic()
    rank_kwargs = {"top_k": max(1, int(top_k)), "text_key": "_rerank_text", "score_key": "_rerank_score"}
    if runtime_settings is not None:
        rank_kwargs["runtime_settings"] = runtime_settings
    if common_reserves:
        rank_kwargs["top_k"] = len(rerank_candidates)
    if ranking_execution is not None or scoring_execution is not None:
        rank_kwargs["reuse_probe"] = True
    raw_reranked = None
    try:
        if reranker_skipped_reason is None:
            if deadline_monotonic is not None:
                raw_reranked, reranker_skipped_reason = rerank_before_deadline(
                    query, rerank_candidates, deadline_monotonic=deadline_monotonic,
                    rerank_fn=rerank_fn, **rank_kwargs,
                )
            else:
                raw_reranked = rerank_fn(query, rerank_candidates, **rank_kwargs)
    except (TimeoutError, OSError, RuntimeError):
        if ranking_policy is None:
            raise
        reranker_skipped_reason = "unavailable"
    ranking_basis = None
    if ranking_policy in QA_RANKINGS:
        raw_reranked, reranker_skipped_reason, ranking_basis = select_ranking(
            rerank_candidates, raw_reranked, limit=max(1, int(top_k)), reason=reranker_skipped_reason,
            **({"query": query} if preserve_query_reserves else {}), common_reserves=common_reserves,
            audit=selection_audit, qualified_reserves=qualified_reserves, policy_version=ranking_policy)
        if ranking_policy == QA_CURRENT_RANKING:
            selection_audit["ranking_inputs"] = [{k: c.get(k) for k in (
                "candidate_id", "doc_id", "parse_run_id", "projection_id", "retrieval_scores")}
                for c in rerank_candidates]
            selection_audit["final_ids"] = [c["candidate_id"] for c in raw_reranked]
    if raw_reranked is None:
        raw_reranked = rerank_candidates[: max(1, int(top_k))]
    reranker_input_count = (
        len(rerank_candidates) if reranker_skipped_reason is None else 0
    )
    reranker_output_count = (
        len(raw_reranked) if reranker_skipped_reason is None else 0
    )
    reranker_elapsed_ms = round((time.monotonic() - reranker_started) * 1000, 1)
    postprocess_started = time.monotonic()
    reranked = list(raw_reranked)
    if ranking_policy is None and reranker_skipped_reason is None and provider_recall_budget is not None:
        # The expanded-recall reserve may reorder the reranker's accepted set,
        # but it must never reintroduce one of the eight rejected candidates.
        reranked = rank_validated_candidates(
            query,
            raw_reranked,
            max(1, int(top_k)),
        )
    elif ranking_policy is None and provider_recall_budget is None:
        combined_for_priority: list[dict[str, Any]] = []
        seen_priority_ids: set[str] = set()
        for candidate in [*raw_reranked, *rerank_candidates]:
            identity = str(
                candidate.get("candidate_id") or candidate.get("chunk_id") or ""
            )
            if identity and identity in seen_priority_ids:
                continue
            if identity:
                seen_priority_ids.add(identity)
            combined_for_priority.append(candidate)
        # Keep the established document-grounded path byte-for-byte in ranking
        # semantics.  The validated reserve selector belongs only to the
        # Default Agent's explicit expanded-recall pipeline.
        reranked = prioritize_candidates(
            query,
            combined_for_priority,
            max(1, int(top_k)),
            score_keys=("_rerank_score", "retrieval_score"),
            prefer_score_key="_rerank_score",
        )
    for candidate in reranked:
        candidate.pop("_rerank_text", None)
    reranker_applied = reranker_skipped_reason is None and any(
        "_rerank_score" in candidate for candidate in reranked
    )
    reranker_scored_count = sum(
        1 for candidate in reranked if "_rerank_score" in candidate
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
    if reranker_skipped_reason in {"not_ready", "deadline_exhausted", "busy", "unavailable"} or (ranking_policy and reranker_skipped_reason):
        limitations.append(f"reranker_{reranker_skipped_reason}_degraded")
    postprocess_elapsed_ms = round((time.monotonic() - postprocess_started) * 1000, 1)
    retrieval_meta = {
        **({key: gateway_bundle.trace.get(key) for key in (
            "lexical_ms", "semantic_attempted", "qdrant_ms", "hydration_ms", "parent_hydration_ms",
            "lexical_deadline_exceeded", "lexical_error", "semantic_error",
            "parallel_retrieval", "hydration_reserve_ms"
        )} if gateway_bundle else {}),
        "retrieval_mode": retrieval_mode,
        "retrieval_status": retrieval_status,
        # The retrieval receipt proves the source lookup, not optional ranking.
        # Changing this status without changing its signed receipt made a cold
        # reranker turn valid source identities into query_receipt_status_invalid.
        "ranking_degraded": bool(reranker_skipped_reason) if ranking_policy else reranker_skipped_reason in {"not_ready", "deadline_exhausted", "busy", "unavailable"},
        **({"ranking_policy": ranking_policy, "ranking_basis": ranking_basis, "ranking_execution": ranking_execution, "selection_audit": selection_audit} if ranking_policy else {}),
        "deadline_exceeded": bool(retrieval_receipt.get("deadline_exceeded")),
        "deadline_stage": retrieval_receipt.get("deadline_stage"),
        "reranker_applied": reranker_applied,
        "reranker_backend": reranker_status.get("backend") if rerank_fn is rerank else None,
        "reranker_loaded_before": reranker_loaded_before,
        "reranker_skipped_reason": reranker_skipped_reason,
        "gateway_elapsed_ms": gateway_elapsed_ms,
        "reranker_elapsed_ms": reranker_elapsed_ms,
        "postprocess_elapsed_ms": postprocess_elapsed_ms,
        "total_retrieval_elapsed_ms": round((time.monotonic() - retrieval_started) * 1000, 1),
        "reranker_coverage": (
            "complete"
            if reranker_scored_count == len(reranked) and bool(reranked)
            else "partial"
            if reranker_scored_count
            else "none"
        ),
        "reranker_scored_count": reranker_scored_count,
        "gateway_candidate_count": gateway_candidate_count,
        "reranker_input_count": reranker_input_count,
        "reranker_output_count": reranker_output_count,
        "selected_candidate_count": len(reranked),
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
    if prepare_query_embedding:
        retrieval_meta["embedding_elapsed_ms"] = embedding_elapsed_ms
    return reranked, retrieval_meta


def _call_legacy_answerability_model(
    context: dict[str, Any],
    *,
    response_json_schema: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The unchanged mainline Answerability transport used by legacy mode."""

    return get_llm_client().call_structured(
        task_name=ANSWERABILITY_TASK,
        context=context,
        output_model=DocumentRagAnswerabilityResult,
        model_override=resolve_task_model(ANSWERABILITY_TASK),
        deterministic=True,
        response_json_schema=response_json_schema,
    )


def _default_legacy_answerability_call(
    context: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    return _call_legacy_answerability_model(
        context,
        response_json_schema=DocumentRagAnswerabilityResult.model_json_schema(),
    )


def _json_legacy_answerability_retry_call(
    context: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    return _call_legacy_answerability_model(context, response_json_schema=None)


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


def _assess_answerability_legacy(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[
        [dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]
    ] = _default_legacy_answerability_call,
    retry_call_fn: Callable[
        [dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]
    ]
    | None = None,
    allow_retry: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Preserve the base mainline Answerability behavior byte-for-byte."""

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
            "object_relation_counts": {
                "same_target": 0,
                "related_other": 0,
                "uncertain": 0,
            },
            "support_rejection_codes": ["model_returned_no_support"],
        }, {
            "llm_mode": "not_called",
            "answerability_call_count": 0,
            "structured_retry_count": 0,
            "visible_candidate_count": 0,
        }
    attempts = [
        (ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT, ANSWERABILITY_PRIMARY_TEXT_LIMIT),
    ]
    if allow_retry:
        attempts.append(
            (ANSWERABILITY_RETRY_CANDIDATE_LIMIT, ANSWERABILITY_RETRY_TEXT_LIMIT)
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
                            "text": str(
                                candidate["parent_context"].get("text") or ""
                            )[:text_limit],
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
            active_call_fn = (
                call_fn if attempt_index == 0 else (retry_call_fn or call_fn)
            )
            raw, current_meta = active_call_fn(call_context)
            current_result = DocumentRagAnswerabilityResult.model_validate(
                raw
            ).model_dump()
        except Exception as exc:  # noqa: BLE001 - compatibility behavior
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
            meta["answerability_call_count"] = attempt_index + 1
            meta["visible_candidate_count"] = len(bounded)
            from app.services.runtime_limit_visibility import safe_candidate_window_hits as candidate_window_hits
            meta['limit_hits'] = candidate_window_hits(candidates, bounded,
                candidate_limit=candidate_limit, text_limit=text_limit)
            break
        last_error = DocumentRagGenerationError(
            "document_answer_generation_failed"
        )
    if result is None:
        raise DocumentRagGenerationError(
            "document_answer_generation_failed"
        ) from last_error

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


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    runtime_session: AnswerabilityRuntimeSession | None = None,
    runtime_stage: str = "initial",
    enforce_host_validation: bool | None = None,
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
        }
    snapshot, bounded = build_answerability_model_snapshot(
        question=question,
        candidates=candidates,
    )
    try:
        if runtime_session is not None:
            raw, meta = runtime_session.call_snapshot(snapshot, stage=runtime_stage)
        elif call_fn is not None:
            raw, meta = call_fn(dict(snapshot["context"]))
        else:
            session = open_answerability_runtime_session(
                output_model=DocumentRagAnswerabilityResult,
            )
            raw, meta = session.call_snapshot(snapshot, stage=runtime_stage)
        result = DocumentRagAnswerabilityResult.model_validate(raw).model_dump()
    except DocumentRagAnswerabilityUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - injected callers still fail as generation errors
        raise DocumentRagGenerationError("document_answer_generation_failed") from exc
    current_mode = str(meta.get("llm_mode") or "")
    if current_mode not in {"remote", "mock"} or meta.get("validation_error"):
        raise DocumentRagGenerationError("document_answer_generation_failed")

    validated = _validate_answerability_result(
        result,
        question=str(question or "").strip(),
        visible_candidates=candidates[:ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT],
    )
    rejection_codes = list(validated.get("support_rejection_codes") or [])
    host_validation_failures = [
        code for code in rejection_codes if code != "model_returned_no_support"
    ]
    validated_meta = {
        **meta,
        "structured_retry_count": int(meta.get("structured_retry_count") or 0),
        "answerability_call_count": int(meta.get("answerability_call_count") or 1),
        "visible_candidate_count": len(bounded),
        "model_visible_candidate_snapshot_hash": snapshot["candidate_snapshot_hash"],
        "model_visible_snapshot_hash": snapshot["model_visible_snapshot_hash"],
        "schema_success": True,
        "host_validation_success": not host_validation_failures,
        "host_validation_rejection_codes": host_validation_failures,
    }
    from app.services.runtime_limit_visibility import safe_candidate_window_hits as candidate_window_hits
    validated_meta['limit_hits'] = candidate_window_hits(candidates, bounded,
        candidate_limit=ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT, text_limit=ANSWERABILITY_PRIMARY_TEXT_LIMIT)
    fail_closed_on_host_validation = (
        runtime_session is not None
        if enforce_host_validation is None
        else bool(enforce_host_validation)
    )
    if fail_closed_on_host_validation and host_validation_failures:
        raise DocumentRagAnswerabilityUnavailable(
            "answerability_host_validation_failed",
            telemetry={
                **validated_meta,
                "failure_kind": "host_validation",
            },
        )
    return validated, validated_meta


def build_answerability_model_snapshot(
    *,
    question: str,
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    bounded = [
        {
            "candidate_id": candidate["candidate_id"],
            "evidence_tier": candidate["evidence_tier"],
            "doc_title": candidate.get("doc_title"),
            "page_no": candidate.get("page_no"),
            "source_type": candidate.get("source_type"),
            "section_path": list(candidate.get("section_path") or []),
            "text": str(candidate.get("text") or "")[:ANSWERABILITY_PRIMARY_TEXT_LIMIT],
            **(
                {
                    "parent_context": {
                        **dict(candidate["parent_context"]),
                        "text": str(candidate["parent_context"].get("text") or "")[
                            :ANSWERABILITY_PRIMARY_TEXT_LIMIT
                        ],
                    }
                }
                if isinstance(candidate.get("parent_context"), dict)
                else {}
            ),
        }
        for candidate in candidates[:ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT]
    ]
    snapshot = build_answerability_snapshot(
        question=str(question or "").strip(),
        candidates=bounded,
    )
    return snapshot, bounded


_PHASE1_RETRIEVAL_META_FIELDS = frozenset(
    {
        "answerability_runtime_mode",
        "answerability_profile_status",
        "answerability_fallback_reason",
        "schema_success",
        "host_validation_success",
        "host_validation_rejection_codes",
        "answerability_transport",
        "answerability_profile_version",
        "model_visible_candidate_snapshot_hash",
        "model_visible_snapshot_hash",
        "embedding_elapsed_ms",
        "retrieval_elapsed_ms",
        "answerability_elapsed_ms",
        "answerability_retry_elapsed_ms",
        "total_pipeline_elapsed_ms",
        "answerability_failure_kind",
        "answerability_attempts",
        "answerability_requested_model",
    }
)


def _formal_retrieval_meta(value: dict[str, Any]) -> dict[str, Any]:
    """Keep Phase 1 diagnostics outside the formal RAG answer contract."""

    return {
        key: item
        for key, item in value.items()
        if key not in _PHASE1_RETRIEVAL_META_FIELDS
    }


def _safe_answerability_attempts(value: Any) -> list[dict[str, Any]]:
    allowed = {
        "stage",
        "attempt_index",
        "interface_retry",
        "status",
        "failure_kind",
        "schema_success",
        "timeout_seconds",
        "elapsed_ms",
        "http_status",
        "finish_reason",
        "prompt_tokens",
        "completion_tokens",
        "actual_model",
        "response_content_state",
        "retry_suppressed_reason",
    }
    return [
        {key: item.get(key) for key in allowed if key in item}
        for item in value or []
        if isinstance(item, dict)
    ]


def _set_answerability_runtime_context(
    context: dict[str, Any] | None,
    *,
    mode: str,
    profile_status: str,
    fallback_reason: str | None,
    retrieval_meta: dict[str, Any] | None,
    model_meta: dict[str, Any] | None,
    winning_model_meta: dict[str, Any] | None = None,
    pipeline_started: float,
) -> None:
    """Publish only bounded, non-content diagnostics to a private overlay context."""

    if context is None:
        return
    context.clear()
    if mode == "legacy":
        context["mode"] = "legacy"
        if (winning_model_meta or model_meta or {}).get('limit_hits'):
            context['limit_hits'] = (winning_model_meta or model_meta)['limit_hits']
        return
    aggregate = dict(model_meta or {})
    winning = dict(winning_model_meta or aggregate)
    retrieval = dict(retrieval_meta or {})
    values = {
        "mode": mode,
        "profile_status": profile_status,
        "fallback_reason": fallback_reason,
        "transport": winning.get("answerability_transport"),
        "profile_version": winning.get("answerability_profile_version"),
        "schema_success": winning.get("schema_success"),
        "host_validation_success": winning.get("host_validation_success"),
        "host_validation_rejection_codes": list(
            winning.get("host_validation_rejection_codes") or []
        )[:8],
        "failure_kind": aggregate.get("failure_kind"),
        "call_count": int(aggregate.get("answerability_call_count") or 0),
        "retry_count": int(aggregate.get("structured_retry_count") or 0),
        "elapsed_ms": float(aggregate.get("answerability_elapsed_ms") or 0),
        "retry_elapsed_ms": float(
            aggregate.get("answerability_retry_elapsed_ms") or 0
        ),
        "embedding_elapsed_ms": float(retrieval.get("embedding_elapsed_ms") or 0),
        "retrieval_elapsed_ms": float(
            retrieval.get("total_retrieval_elapsed_ms") or 0
        ),
        "total_pipeline_elapsed_ms": round(
            (time.monotonic() - pipeline_started) * 1000,
            1,
        ),
        "snapshot_hash": winning.get("model_visible_snapshot_hash"),
        "candidate_snapshot_hash": winning.get(
            "model_visible_candidate_snapshot_hash"
        ),
        "requested_model": aggregate.get("requested_model"),
        "attempts": _safe_answerability_attempts(
            aggregate.get("answerability_attempts")
        ),
        "limit_hits": winning.get('limit_hits') or [],
    }
    context.update(values)


def _runtime_failure_result(
    *,
    answer_status: str,
    decision_status: str,
    failure_kind: str,
    retrieval_meta: dict[str, Any],
    pipeline_started: float,
    related_evidence_context: dict[str, Any] | None,
    answerability_runtime_context: dict[str, Any] | None,
    runtime_mode: str,
    profile_status: str,
    fallback_reason: str | None,
    model_meta: dict[str, Any] | None = None,
    target_rescue_attempted: bool = False,
    target_rescue_applied: bool = False,
    target_rescue_added_count: int = 0,
    target_rescue_skip_reason: str | None = "upstream_runtime_failure",
) -> dict[str, Any]:
    if related_evidence_context is not None:
        related_evidence_context.clear()
        related_evidence_context.update(
            {
                "winning_candidates": [],
                "resolved_claim_count": 0,
                "skip_preview": True,
            }
        )
    answerability_meta = dict(model_meta or {})
    answerability_meta["failure_kind"] = failure_kind
    _set_answerability_runtime_context(
        answerability_runtime_context,
        mode=runtime_mode,
        profile_status=profile_status,
        fallback_reason=fallback_reason,
        retrieval_meta=retrieval_meta,
        model_meta=answerability_meta,
        pipeline_started=pipeline_started,
    )
    rescue_state = {
        "target_rescue_attempted": bool(target_rescue_attempted),
        "target_rescue_applied": bool(target_rescue_applied),
        "target_rescue_added_count": int(target_rescue_added_count),
        "target_rescue_skip_reason": target_rescue_skip_reason,
    }
    public_retrieval_meta = {
        **_formal_retrieval_meta(retrieval_meta),
        **rescue_state,
        'limit_hits': answerability_meta.get('limit_hits') or [],
    }
    return {
        "decision_status": decision_status,
        "answer_status": answer_status,
        "answerability": "none",
        "answer_text": "",
        "clarifying_question": "",
        "missing_information": "",
        "evidence_tier": "none",
        "selected_candidates": [],
        "resolved_claims": [],
        "unresolved_claims": [],
        "retrieval_mode": retrieval_meta.get("retrieval_mode", "lexical_only"),
        "reranker_applied": bool(retrieval_meta.get("reranker_applied")),
        "retrieval_meta": public_retrieval_meta,
        "answerability_model_mode": answerability_meta.get("llm_mode"),
        "routing_trace": {
            "retrieved_candidate_count": int(
                (retrieval_meta.get("candidate_counts") or {}).get("ordinary_source")
                or 0
            ),
            "visible_candidate_count": 0,
            "support_outcome": "generation_error",
            "support_reason_codes": [failure_kind],
            **rescue_state,
        },
    }


def run_dual_layer_rag(
    conn: Any,
    *,
    question: str,
    retrieval_query: str | None = None,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    answerability_runtime_session: AnswerabilityRuntimeSession | None = None,
    authorization_context: AuthorizationContext | None = None,
    related_evidence_context: dict[str, Any] | None = None,
    answerability_runtime_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    pipeline_started = time.monotonic()
    initial_query = str(retrieval_query or question)
    settings = get_settings()
    prose_response_mode = str(
        getattr(settings, "document_rag_prose_response_mode", "legacy")
        or "legacy"
    ).strip().lower()
    if prose_response_mode not in {"legacy", "evidence_only"}:
        prose_response_mode = "legacy"
    evidence_only = prose_response_mode == "evidence_only"
    runtime_mode = str(
        getattr(
            settings,
            "document_rag_answerability_runtime_mode",
            "legacy",
        )
        or "legacy"
    )
    runtime_session = answerability_runtime_session
    qualified_resolved: Any | None = None
    qualified_profile: Any | None = None
    use_qualified_runtime = False
    profile_status = "not_required"
    fallback_reason: str | None = None
    if evidence_only:
        profile_status = "not_attempted_evidence_only"
        fallback_reason = "prose_response_mode_evidence_only"
    elif runtime_mode != "legacy":
        if runtime_session is not None:
            use_qualified_runtime = True
            profile_status = "qualified"
        else:
            try:
                qualified_resolved, qualified_profile = (
                    resolve_qualified_answerability_profile(conn)
                )
                use_qualified_runtime = True
                profile_status = "qualified"
            except ForbiddenModelError:
                raise
            except Exception:  # noqa: BLE001 - rollout mode owns safe fallback
                profile_status = "unavailable"
                fallback_reason = "qualified_profile_unavailable"
                if runtime_mode == "enforce":
                    return _runtime_failure_result(
                        answer_status="generation_error",
                        decision_status="model_error",
                        failure_kind="model_route",
                        retrieval_meta={
                            "retrieval_mode": "lexical_only",
                            "candidate_counts": {},
                        },
                        pipeline_started=pipeline_started,
                        related_evidence_context=related_evidence_context,
                        answerability_runtime_context=answerability_runtime_context,
                        runtime_mode=runtime_mode,
                        profile_status=profile_status,
                        fallback_reason=fallback_reason,
                        model_meta={"failure_kind": "model_route"},
                    )
    elif runtime_mode == "legacy":
        fallback_reason = "runtime_mode_legacy"

    candidates, retrieval_meta = retrieve_dual_layer_candidates(
        conn,
        query=initial_query,
        scope=scope,
        collection_id=collection_id,
        top_k=top_k,
        rerank_fn=rerank_fn,
        authorization_context=authorization_context,
        prepare_query_embedding=use_qualified_runtime,
    )
    if evidence_only:
        if related_evidence_context is not None:
            related_evidence_context.clear()
            related_evidence_context.update(
                {
                    "winning_candidates": list(candidates),
                    "resolved_claim_count": 0,
                }
            )
        if answerability_runtime_context is not None:
            answerability_runtime_context.clear()
            answerability_runtime_context.update(
                {
                    "mode": "evidence_only",
                    "profile_status": "not_attempted_evidence_only",
                    "call_count": 0,
                    "retry_count": 0,
                }
            )
        rescue_state = {
            "target_rescue_attempted": False,
            "target_rescue_applied": False,
            "target_rescue_added_count": 0,
            "target_rescue_skip_reason": "prose_response_mode_evidence_only",
        }
        total_elapsed_ms = round((time.monotonic() - pipeline_started) * 1000, 1)
        retrieval_elapsed_ms = float(
            retrieval_meta.get("total_retrieval_elapsed_ms") or 0
        )
        missing_information = (
            "已检索到相关文献原文，但当前模式未生成结论性答案，请核对下方节选。"
            if candidates
            else "当前模式未生成结论性答案，且没有可供展示的普通正文节选；"
            "请调整问题范围后重试。"
        )
        return {
            "decision_status": "ok",
            "answer_status": "evidence_review_required",
            "answerability": "none",
            "answer_text": "",
            "answer_markdown": "",
            "clarifying_question": "",
            "missing_information": missing_information,
            "evidence_tier": "none",
            "selected_candidates": [],
            "resolved_claims": [],
            "unresolved_claims": [],
            "retrieval_mode": retrieval_meta.get(
                "retrieval_mode", "lexical_only"
            ),
            "reranker_applied": bool(retrieval_meta.get("reranker_applied")),
            "retrieval_meta": {
                **dict(retrieval_meta),
                **rescue_state,
                "prose_response_mode": "evidence_only",
                "retrieved_candidate_count": len(candidates),
                "visible_candidate_count": 0,
                "answerability_call_count": 0,
                "structured_retry_count": 0,
                "initial_query_hash": hashlib.sha256(
                    initial_query.encode("utf-8")
                ).hexdigest(),
                "rescue_query_hash": None,
            },
            "answerability_model_mode": "disabled",
            "absence_proven": False,
            "answer_interpretation": "related_evidence_only",
            "limitations": [
                "generative_answer_disabled",
                "evidence_requires_user_review",
            ],
            "safe_actions": [
                "review_related_evidence",
                "open_source_document",
                "refine_question",
            ],
            "routing_trace": {
                "retrieved_candidate_count": len(candidates),
                "visible_candidate_count": 0,
                "support_outcome": "none",
                "support_reason_codes": ["generative_answer_disabled"],
                **rescue_state,
                "prose_response_mode": "evidence_only",
                "answerability_model_attempted": False,
                "answerability_call_count": 0,
                "structured_retry_count": 0,
                "retrieval_elapsed_ms": retrieval_elapsed_ms,
                "total_elapsed_ms": total_elapsed_ms,
            },
        }
    embedding_status = str(retrieval_meta.get("query_embedding_status") or "")
    if (
        use_qualified_runtime
        and not candidates
        and embedding_status in {"timeout", "error", "placeholder"}
    ):
        return _runtime_failure_result(
            answer_status="retrieval_error",
            decision_status="retrieval_error",
            failure_kind=f"embedding_{embedding_status}",
            retrieval_meta=retrieval_meta,
            pipeline_started=pipeline_started,
            related_evidence_context=related_evidence_context,
            answerability_runtime_context=answerability_runtime_context,
            runtime_mode=runtime_mode,
            profile_status=profile_status,
            fallback_reason=fallback_reason,
        )
    if (
        use_qualified_runtime
        and answerability_call is None
        and candidates
        and runtime_session is None
    ):
        try:
            runtime_session = open_answerability_runtime_session(
                output_model=DocumentRagAnswerabilityResult,
                profile_override=qualified_profile,
                resolved_override=qualified_resolved,
            )
        except DocumentRagAnswerabilityUnavailable as exc:
            return _runtime_failure_result(
                answer_status="generation_error",
                decision_status="model_error",
                failure_kind=exc.telemetry.get("failure_kind") or "model_route",
                retrieval_meta=retrieval_meta,
                pipeline_started=pipeline_started,
                related_evidence_context=related_evidence_context,
                answerability_runtime_context=answerability_runtime_context,
                runtime_mode=runtime_mode,
                profile_status=profile_status,
                fallback_reason=fallback_reason,
                model_meta=exc.telemetry,
            )
    try:
        if use_qualified_runtime:
            decision, model_meta = assess_answerability(
                question=question,
                candidates=candidates,
                call_fn=answerability_call,
                runtime_session=runtime_session,
                runtime_stage="initial",
                enforce_host_validation=True,
            )
        else:
            legacy_call = answerability_call or _default_legacy_answerability_call
            decision, model_meta = _assess_answerability_legacy(
                question=question,
                candidates=candidates,
                call_fn=legacy_call,
                retry_call_fn=(
                    _json_legacy_answerability_retry_call
                    if answerability_call is None
                    else legacy_call
                ),
            )
    except DocumentRagAnswerabilityUnavailable as exc:
        return _runtime_failure_result(
            answer_status="generation_error",
            decision_status="model_error",
            failure_kind=exc.telemetry.get("failure_kind") or "model_runtime",
            retrieval_meta=retrieval_meta,
            pipeline_started=pipeline_started,
            related_evidence_context=related_evidence_context,
            answerability_runtime_context=answerability_runtime_context,
            runtime_mode=runtime_mode,
            profile_status=profile_status,
            fallback_reason=fallback_reason,
            model_meta=exc.telemetry,
        )
    winning_candidates = candidates
    winning_retrieval_meta = retrieval_meta
    winning_model_meta = model_meta
    target_rescue_attempted = False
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
    initial_visible_count = int(model_meta.get("visible_candidate_count") or 0)
    if rescue_eligible and initial_visible_count >= ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT:
        rescue_skip_reason = "window_full"
    elif rescue_eligible:
        target_rescue_attempted = True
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
                0, ANSWERABILITY_PRIMARY_CANDIDATE_LIMIT - initial_visible_count
            )
            combined_candidates = [
                *candidates[:initial_visible_count],
                *new_rescue_candidates[:remaining_visible_slots],
            ]
            rescue_attempt_retrieval_meta = {
                **retrieval_meta,
                "initial_candidate_ids": [
                    str(candidate.get("candidate_id") or "")
                    for candidate in candidates
                ],
                "rescue_candidate_ids": [
                    str(candidate.get("candidate_id") or "")
                    for candidate in rescue_candidates
                ],
                "rescue_retrieval_mode": rescue_retrieval_meta.get(
                    "retrieval_mode"
                ),
            }
            retrieval_meta = rescue_attempt_retrieval_meta
            if use_qualified_runtime:
                rescue_decision, rescue_model_meta = assess_answerability(
                    question=question,
                    candidates=combined_candidates,
                    call_fn=answerability_call,
                    runtime_session=runtime_session,
                    runtime_stage="target_rescue",
                    enforce_host_validation=True,
                )
            else:
                rescue_decision, rescue_model_meta = _assess_answerability_legacy(
                    question=question,
                    candidates=combined_candidates,
                    call_fn=answerability_call
                    or _default_legacy_answerability_call,
                    retry_call_fn=None,
                    allow_retry=False,
                )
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
                receipt_chain = _build_target_rescue_receipt_chain(
                    initial_retrieval_meta=retrieval_meta,
                    rescue_retrieval_meta=rescue_retrieval_meta,
                    selected_candidate_ids=list(
                        rescue_decision.get("selected_candidate_ids") or []
                    ),
                    combined_candidates=combined_candidates,
                    initial_query=initial_query,
                    rescue_query=rescue_query,
                )
                if receipt_chain is None:
                    rescue_skip_reason = (
                        "target_rescue_not_adopted_receipt_unavailable"
                    )
                else:
                    decision = rescue_decision
                    winning_candidates = combined_candidates
                    winning_model_meta = rescue_model_meta
                    winning_retrieval_meta = {
                        **retrieval_meta,
                        "retrieval_provenance_mode": "receipt_chain",
                        "retrieval_receipt_role": "initial_stage",
                        "retrieval_receipt_chain": receipt_chain,
                    }
                    target_rescue_applied = True
            else:
                rescue_skip_reason = "target_rescue_not_better"
            if runtime_session is not None:
                model_meta = {
                    **model_meta,
                    **runtime_session.telemetry(),
                }
            else:
                model_meta["answerability_call_count"] = int(
                    model_meta.get("answerability_call_count") or 0
                ) + int(rescue_model_meta.get("answerability_call_count") or 0)
        except ForbiddenModelError:
            raise
        except DocumentRagAnswerabilityUnavailable as exc:
            if exc.telemetry.get("failure_kind") == "host_validation":
                return _runtime_failure_result(
                    answer_status="generation_error",
                    decision_status="model_error",
                    failure_kind="host_validation",
                    retrieval_meta=retrieval_meta,
                    pipeline_started=pipeline_started,
                    related_evidence_context=related_evidence_context,
                    answerability_runtime_context=answerability_runtime_context,
                    runtime_mode=runtime_mode,
                    profile_status=profile_status,
                    fallback_reason=fallback_reason,
                    model_meta=exc.telemetry,
                    target_rescue_attempted=target_rescue_attempted,
                    target_rescue_applied=target_rescue_applied,
                    target_rescue_added_count=target_rescue_added_count,
                    target_rescue_skip_reason=(
                        "target_rescue_host_validation_failed"
                    ),
                )
            rescue_skip_reason = exc.code
        except Exception as exc:  # noqa: BLE001 - rescue is bounded and optional
            rescue_skip_reason = type(exc).__name__
    elif decision.get("answerability") == "none":
        rescue_skip_reason = "ineligible_focus_or_retry"

    if runtime_session is not None:
        model_meta = {
            **model_meta,
            **runtime_session.telemetry(),
        }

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
    if related_evidence_context is not None:
        related_evidence_context.clear()
        related_evidence_context.update(
            {
                "winning_candidates": list(winning_candidates),
                "resolved_claim_count": len(decision.get("resolved_claims") or []),
            }
        )
    _set_answerability_runtime_context(
        answerability_runtime_context,
        mode=runtime_mode,
        profile_status=profile_status,
        fallback_reason=fallback_reason,
        retrieval_meta=winning_retrieval_meta,
        model_meta=model_meta,
        winning_model_meta=winning_model_meta,
        pipeline_started=pipeline_started,
    )
    formal_winning_retrieval_meta = (
        dict(winning_retrieval_meta)
        if runtime_mode == "legacy"
        else _formal_retrieval_meta(winning_retrieval_meta)
    )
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
            **formal_winning_retrieval_meta,
            'limit_hits': winning_model_meta.get('limit_hits') or [],
            **{
                key: value
                for key, value in retrieval_meta.items()
                if key in {"initial_candidate_ids", "rescue_candidate_ids"}
            },
            "target_rescue_attempted": target_rescue_attempted,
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
        },
        "answerability_model_mode": winning_model_meta.get("llm_mode"),
        "routing_trace": {
            "retrieved_candidate_count": len(candidates) + target_rescue_added_count,
            'limit_hits': winning_model_meta.get('limit_hits') or [],
            "visible_candidate_count": int(
                winning_model_meta.get("visible_candidate_count") or 0
            ),
            "support_outcome": answerability,
            "support_reason_codes": list(
                decision.get("support_rejection_codes") or []
            )[:8],
            "target_rescue_attempted": target_rescue_attempted,
            "target_rescue_applied": target_rescue_applied,
            "target_rescue_added_count": target_rescue_added_count,
            "target_rescue_skip_reason": rescue_skip_reason or None,
        },
    }
