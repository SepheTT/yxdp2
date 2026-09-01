"""Direct, source-bound KB answer path with one retrieval and one model call.

This module is deliberately independent from Default Agent and Agent Runtime.
It owns only a small chat orchestration: resolve ACL-bound retrieval scope, serve
at most eight host-owned excerpts, buffer one model answer, validate short
citations, and persist the resulting source receipts plus stage telemetry.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
import uuid
from typing import Any, AsyncGenerator, Callable, Iterable

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn
from app.llm.chat_stream import stream_chat_completion_to_target
from app.llm.data_stream_format import (
    format_data_part,
    format_finish,
    format_knowledge_grounding,
    format_text_delta,
)
from app.llm.registry_runtime import resolve_chat_completion_target
from app.llm.request_options import is_qwen36_model, normalize_qwen36_thinking_mode
from app.retrieval.query_priority_terms import (
    augment_query_with_source_constraints,
    select_lexical_anchor_facets,
    select_lexical_dimension_facets,
    select_lexical_entity_facets,
    select_lexical_query_terms,
)
from app.retrieval.reranker import rerank
from app.services.chat_service import append_message
from app.services.document_ingest_contract import analyze_search_text
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RequestedScope,
    RetrievedContextBundle,
    search as search_documents,
)
from app.services.general_run_knowledge_source_service import (
    resolve_live_knowledge_source_pointer,
)
from app.services.knowledge_source_projection_service import (
    ACCESS_STATUS_EMPTY,
    ACCESS_STATUS_ERROR,
    ACCESS_STATUS_SUCCESS,
    CitationValidation,
    HostReceiptRegistry,
    LOCATOR_KIND_CHUNK,
    RUNTIME_OWNER_CHAT,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    USAGE_DETERMINISTIC,
    project_knowledge_grounding,
    project_receipt_refs_with_usage,
)


FAST_ANSWER_CONTRACT_VERSION = "kb_fast_answer/v1"
FAST_ANSWER_RUN_VERSION = "kb_fast_answer_run/v1"
MAX_QUESTION_BYTES = 128 * 1024
MAX_RECENT_CONTEXT_CHARS = 4000
MAX_CANDIDATES = 8
RETRIEVAL_CANDIDATE_BUDGET = 18
SERVED_EXCERPT_CHARS = 600
FAST_ANSWER_EMPTY_TEXT = (
    "本轮在当前可访问范围内没有检索到可核验原文。"
    "你可以调整问题或打开 Evidence Preview 查看当前资料。"
)
FAST_ANSWER_CONFLICT_TEXT = (
    "本轮回答实际引用了同名、同页但内容不同的来源，系统未替你选择其中之一。"
    "请明确选择文档，或对照以下原文节选后再提问："
)
FAST_ANSWER_EVIDENCE_PREFIX = "以下为本轮检索到的可核验原文节选："
FAST_ANSWER_SAFE_FALLBACK_TEXT = (
    "本轮已检索到相关资料，但回答生成或引用核验未完成。\n"
    "系统没有发布不完整答案。请重试，或点击“查看相关原文”核对资料。"
)
FAST_ANSWER_PROGRESS = {
    "retrieving": "正在检索并核验资料",
    "generating": "正在生成回答",
    "validating": "正在核验引用和来源",
    "fallback": "回答未通过生成或引用核验",
}

_CITATION_RE = re.compile(r"\[(\d{1,3})\]")


class FastAnswerError(ValueError):
    pass


@dataclass(frozen=True)
class FastAnswerCandidate:
    citation_id: int
    candidate: dict[str, Any]
    source_ref: str
    served_excerpt: str = ""
    file_id: str | None = None
    file_sha256: str | None = None
    collapsed_aliases: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class CandidateSourceEligibility:
    navigable: bool
    file_id: str | None = None
    file_sha256: str | None = None
    reason: str | None = None


@dataclass
class PreparedFastAnswer:
    run_id: str
    question: str
    recent_context: list[dict[str, str]]
    registry: HostReceiptRegistry
    candidates: list[FastAnswerCandidate]
    retrieval_bundle: RetrievedContextBundle
    telemetry: dict[str, Any]
    conflict_groups: list[dict[str, Any]]
    revalidate_sources_before_release: bool


def _prompt_text() -> str:
    return (
        Path(__file__).resolve().parents[1]
        / "llm"
        / "prompts"
        / "tasks"
        / "kb_fast_answer.md"
    ).read_text(encoding="utf-8").strip()


def _clean_id_list(values: Iterable[Any]) -> tuple[str, ...]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values or ():
        if not isinstance(value, str):
            continue
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        cleaned.append(normalized)
        if len(cleaned) == 100:
            break
    return tuple(cleaned)


def normalize_recent_context(raw: Iterable[Any]) -> list[dict[str, str]]:
    """Accept only two user questions and two assistant summaries, <=4000 chars."""
    items: list[dict[str, str]] = []
    counts = Counter()
    total = 0
    for value in raw or ():
        if hasattr(value, "model_dump"):
            value = value.model_dump()
        if not isinstance(value, dict) or set(value) != {"role", "content"}:
            raise FastAnswerError("kb_fast_recent_context_invalid")
        role = str(value.get("role") or "")
        if role not in {"user", "assistant"}:
            raise FastAnswerError("kb_fast_recent_context_role_invalid")
        content = str(value.get("content") or "").strip()
        if not content:
            raise FastAnswerError("kb_fast_recent_context_content_invalid")
        counts[role] += 1
        if counts[role] > 2:
            raise FastAnswerError("kb_fast_recent_context_role_limit")
        total += len(content)
        if total > MAX_RECENT_CONTEXT_CHARS:
            raise FastAnswerError("kb_fast_recent_context_too_large")
        items.append({"role": role, "content": content})
    return items


def validate_fast_answer_input(question: Any, recent_context: Iterable[Any]) -> tuple[str, list[dict[str, str]]]:
    text = str(question or "").strip()
    if not text:
        raise FastAnswerError("kb_fast_question_required")
    if len(text.encode("utf-8")) > MAX_QUESTION_BYTES:
        raise FastAnswerError("kb_fast_question_too_large")
    return text, normalize_recent_context(recent_context)


def _candidate_document_id(candidate: dict[str, Any]) -> str:
    source_identity = candidate.get("source_identity")
    if isinstance(source_identity, dict):
        value = source_identity.get("doc_id")
        if value:
            return str(value)
    return str(candidate.get("doc_id") or "")


def _candidate_text(candidate: dict[str, Any]) -> str:
    return str(candidate.get("evidence_text") or candidate.get("text") or "").strip()


def _served_excerpt(candidate: dict[str, Any]) -> str:
    """Return the one public/model excerpt; never manufacture evidence identity."""
    return " ".join(_candidate_text(candidate).split())[:SERVED_EXCERPT_CHARS]


def _candidate_evidence_hash(candidate: dict[str, Any]) -> str | None:
    source_identity = candidate.get("source_identity")
    value = (
        source_identity.get("evidence_text_hash")
        if isinstance(source_identity, dict)
        else None
    ) or candidate.get("evidence_text_hash")
    clean = str(value or "").strip()
    return clean or None


def _candidate_page(candidate: dict[str, Any]) -> int | None:
    value = candidate.get("page_no")
    if value is None and isinstance(candidate.get("source_identity"), dict):
        value = candidate["source_identity"].get("page_no")
    try:
        page = int(value)
    except (TypeError, ValueError):
        return None
    return page if page > 0 else None


def _normalized_title(value: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).casefold()


def _scope_value(scope: Any, name: str) -> Any:
    if isinstance(scope, dict):
        return scope.get(name)
    return getattr(scope, name, None)


def _candidate_source_payload(candidate: dict[str, Any]) -> dict[str, Any]:
    scope = candidate.get("exact_evidence_scope")
    tier = str(
        _scope_value(scope, "retrieval_tier")
        or candidate.get("retrieval_tier")
        or ""
    ).strip()
    return {
        "document_id": _candidate_document_id(candidate),
        "locator_kind": LOCATOR_KIND_CHUNK,
        "chunk_id": str(candidate.get("chunk_id") or candidate.get("child_id") or "").strip(),
        "page_no": _candidate_page(candidate),
        "parse_run_id": _scope_value(scope, "active_parse_run_id"),
        "projection_id": _scope_value(scope, "active_projection_id"),
        "retrieval_tier": tier,
        "lifecycle_identity": _scope_value(scope, "lifecycle_identity"),
        "lifecycle_hash": _scope_value(scope, "lifecycle_hash"),
        "evidence_text_hash": _candidate_evidence_hash(candidate),
    }


def _preflight_candidate_source(
    conn: Any,
    candidate: dict[str, Any],
    *,
    actor_user_id: str,
    actor_is_admin: bool,
) -> CandidateSourceEligibility:
    """Prove the exact candidate can be opened before it is shown to a model."""
    source = _candidate_source_payload(candidate)
    try:
        resolved = resolve_live_knowledge_source_pointer(
            conn,
            source=source,
            source_ref="kb-fast-preflight",
            user_id=actor_user_id,
            is_admin=actor_is_admin,
        )
        if resolved.document_id != source["document_id"]:
            return CandidateSourceEligibility(False, reason="source_file_identity_missing")
        return CandidateSourceEligibility(
            True,
            file_id=resolved.file_id,
            file_sha256=resolved.file_sha256,
        )
    except ValueError as exc:
        return CandidateSourceEligibility(False, reason=str(exc) or "source_unavailable")
    except Exception as exc:
        return CandidateSourceEligibility(
            False,
            reason=f"source_preflight_{type(exc).__name__}",
        )


def _revalidate_candidate_sources(
    candidates: Iterable[FastAnswerCandidate],
    *,
    actor_user_id: str,
    actor_is_admin: bool,
) -> tuple[bool, dict[str, int]]:
    reasons: Counter[str] = Counter()
    with get_conn() as conn:
        for item in candidates:
            result = _preflight_candidate_source(
                conn,
                item.candidate,
                actor_user_id=actor_user_id,
                actor_is_admin=actor_is_admin,
            )
            if not result.navigable:
                reasons[result.reason or "source_unavailable"] += 1
    return not reasons, dict(sorted(reasons.items()))


def _candidate_alias(candidate: dict[str, Any], eligibility: CandidateSourceEligibility) -> dict[str, Any]:
    return {
        "document_id": _candidate_document_id(candidate),
        "file_id": eligibility.file_id,
        "file_sha256": eligibility.file_sha256,
        "page_no": _candidate_page(candidate),
        "chunk_id": str(candidate.get("chunk_id") or candidate.get("child_id") or ""),
        "evidence_text_hash": _candidate_evidence_hash(candidate),
    }


def _duplicate_keys(
    candidate: dict[str, Any], eligibility: CandidateSourceEligibility
) -> tuple[tuple[Any, ...], ...]:
    document_id = _candidate_document_id(candidate)
    chunk_id = str(candidate.get("chunk_id") or candidate.get("child_id") or "").strip()
    page_no = _candidate_page(candidate)
    evidence_hash = _candidate_evidence_hash(candidate)
    scope = candidate.get("exact_evidence_scope")
    keys: list[tuple[Any, ...]] = []
    if document_id and chunk_id:
        keys.append(("document_chunk", document_id, chunk_id))
    if scope is not None and chunk_id:
        scope_payload = dict(scope) if isinstance(scope, dict) else vars(scope)
        keys.append(
            (
                "canonical_evidence_identity",
                json.dumps(scope_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                chunk_id,
                evidence_hash,
            )
        )
    if eligibility.file_sha256 and page_no is not None and evidence_hash:
        keys.append(
            ("file_page_evidence", eligibility.file_sha256, page_no, evidence_hash)
        )
    return tuple(keys)


def _has_content_conflict(left: FastAnswerCandidate, right: FastAnswerCandidate) -> bool:
    left_hash = _candidate_evidence_hash(left.candidate)
    right_hash = _candidate_evidence_hash(right.candidate)
    if left_hash and right_hash:
        return left_hash != right_hash
    return " ".join(left.served_excerpt.split()) != " ".join(right.served_excerpt.split())


def _conflict_groups(candidates: Iterable[FastAnswerCandidate]) -> list[dict[str, Any]]:
    by_title_page: dict[tuple[str, int], list[FastAnswerCandidate]] = {}
    for item in candidates:
        title = _normalized_title(item.candidate.get("doc_title"))
        page = _candidate_page(item.candidate)
        if title and page is not None:
            by_title_page.setdefault((title, page), []).append(item)
    groups: list[dict[str, Any]] = []
    for (title, page), items in by_title_page.items():
        document_ids = {_candidate_document_id(item.candidate) for item in items}
        if len(document_ids) < 2:
            continue
        if not any(
            _candidate_document_id(left.candidate) != _candidate_document_id(right.candidate)
            and _has_content_conflict(left, right)
            for index, left in enumerate(items)
            for right in items[index + 1 :]
        ):
            continue
        groups.append(
            {
                "normalized_title": title,
                "page_no": page,
                "citation_ids": [item.citation_id for item in items],
                "document_ids": sorted(document_ids),
            }
        )
    return groups


def _rerank_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    mode: str,
    accessible_document_count: int,
    rerank_fn: Callable[..., list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    # Phase 1.1 replay selected reranking for the default path. ``auto`` remains
    # accepted for compatibility, but no longer uses document count as a proxy
    # for evidence quality.
    should_apply = mode in {"on", "auto"}
    if not should_apply:
        return candidates[:RETRIEVAL_CANDIDATE_BUDGET], {
            "reranker_applied": False,
            "reranker_skipped_reason": "explicit_off",
            "reranker_elapsed_ms": 0.0,
        }
    prepared = [
        {
            **candidate,
            "_kb_fast_rerank_text": "\n".join(
                value
                for value in (
                    str(candidate.get("doc_title") or "").strip(),
                    _served_excerpt(candidate),
                )
                if value
            ),
        }
        for candidate in candidates
    ]
    started = time.monotonic()
    ranked = rerank_fn(
        query,
        prepared,
        top_k=min(RETRIEVAL_CANDIDATE_BUDGET, len(prepared)),
        text_key="_kb_fast_rerank_text",
        score_key="_rerank_score",
    )
    elapsed = round((time.monotonic() - started) * 1000, 1)
    result = []
    for candidate in ranked[:RETRIEVAL_CANDIDATE_BUDGET]:
        clean = dict(candidate)
        clean.pop("_kb_fast_rerank_text", None)
        result.append(clean)
    applied = any("_rerank_score" in item for item in result)
    return result, {
        "reranker_applied": applied,
        "reranker_skipped_reason": None if applied else "reranker_unavailable",
        "reranker_elapsed_ms": elapsed,
    }


def prepare_fast_answer(
    conn: Any,
    *,
    question: str,
    recent_context: Iterable[Any],
    selected_document_ids: Iterable[Any],
    selected_collection_ids: Iterable[Any],
    session_id: str,
    actor_user_id: str,
    actor_is_admin: bool = False,
    rerank_mode: str | None = None,
    search_fn: Callable[..., RetrievedContextBundle] = search_documents,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    source_preflight_fn: Callable[..., CandidateSourceEligibility] = _preflight_candidate_source,
) -> PreparedFastAnswer:
    question, normalized_context = validate_fast_answer_input(question, recent_context)
    run_id = str(uuid.uuid4())
    query_started = time.monotonic()
    fidelity = augment_query_with_source_constraints(question, question)
    effective_query = fidelity.effective_query
    analyzed_terms = list(
        dict.fromkeys(
            term for term in analyze_search_text(effective_query).split() if term
        )
    )
    selected_terms = select_lexical_query_terms(effective_query, limit=24)
    anchor_facets = select_lexical_anchor_facets(effective_query)
    entity_facets = select_lexical_entity_facets(effective_query)
    dimension_facets = select_lexical_dimension_facets(effective_query)
    query_elapsed = round((time.monotonic() - query_started) * 1000, 1)
    selected_docs = _clean_id_list(selected_document_ids)
    selected_collections = _clean_id_list(selected_collection_ids)
    retrieval_started = time.monotonic()
    bundle = search_fn(
        conn,
        query=effective_query,
        authorization_context=AuthorizationContext(
            kind="user_chat",
            actor_user_id=str(actor_user_id),
            session_id=str(session_id),
        ),
        requested_scope=RequestedScope(
            requested_doc_ids=selected_docs,
            folder_ids=selected_collections,
            all_readable=not selected_docs and not selected_collections,
        ),
        candidate_budget=RETRIEVAL_CANDIDATE_BUDGET,
        context_token_budget=0,
        prioritize_query_terms=True,
    )
    retrieval_elapsed = round((time.monotonic() - retrieval_started) * 1000, 1)
    raw_candidates = list(bundle.candidates)
    accessible_document_count = len(bundle.resolved_scope.doc_ids) if bundle.resolved_scope else 0
    mode = str(rerank_mode or get_settings().kb_fast_rerank_mode).strip().lower()
    if mode not in {"off", "on", "auto"}:
        mode = "auto"
    # Eligibility and exact dedupe precede the expensive cross-encoder. This
    # keeps source safety intact: only candidates that can be opened now are
    # scored, and only mechanically identical evidence is folded into its
    # earliest retrieval owner. The reranker still orders every remaining item.
    eligible_rows: list[dict[str, Any]] = []
    duplicate_key_owner: dict[tuple[Any, ...], int] = {}
    non_navigable_reasons: Counter[str] = Counter()
    for candidate in raw_candidates:
        document_id = _candidate_document_id(candidate)
        chunk_id = str(candidate.get("chunk_id") or candidate.get("child_id") or "")
        excerpt = _served_excerpt(candidate)
        title = str(candidate.get("doc_title") or "").strip()
        if not document_id or not chunk_id or not excerpt or not title:
            non_navigable_reasons["candidate_identity_incomplete"] += 1
            continue
        eligibility = source_preflight_fn(
            conn,
            candidate,
            actor_user_id=str(actor_user_id),
            actor_is_admin=bool(actor_is_admin),
        )
        if not eligibility.navigable:
            non_navigable_reasons[eligibility.reason or "source_unavailable"] += 1
            continue
        keys = _duplicate_keys(candidate, eligibility)
        existing_indexes = {
            duplicate_key_owner[key] for key in keys if key in duplicate_key_owner
        }
        if existing_indexes:
            owner_index = min(existing_indexes)
            alias = _candidate_alias(candidate, eligibility)
            eligible_rows[owner_index]["collapsed_aliases"].append(alias)
            continue
        row = {
            "candidate": candidate,
            "eligibility": eligibility,
            "served_excerpt": excerpt,
            "collapsed_aliases": [],
        }
        owner_index = len(eligible_rows)
        eligible_rows.append(row)
        for key in keys:
            duplicate_key_owner[key] = owner_index

    row_by_candidate_identity = {
        (
            _candidate_document_id(row["candidate"]),
            str(row["candidate"].get("chunk_id") or row["candidate"].get("child_id") or ""),
            _candidate_page(row["candidate"]),
            _candidate_evidence_hash(row["candidate"]),
        ): row
        for row in eligible_rows
    }
    ranked, rerank_meta = _rerank_candidates(
        effective_query,
        [row["candidate"] for row in eligible_rows],
        mode=mode,
        accessible_document_count=accessible_document_count,
        rerank_fn=rerank_fn,
    )
    ranked_rows = [
        row_by_candidate_identity[
            (
                _candidate_document_id(candidate),
                str(candidate.get("chunk_id") or candidate.get("child_id") or ""),
                _candidate_page(candidate),
                _candidate_evidence_hash(candidate),
            )
        ]
        for candidate in ranked
    ]
    duplicate_aliases = [
        {
            "adopted_rank": rank if rank <= MAX_CANDIDATES else None,
            "collapsed": alias,
        }
        for rank, row in enumerate(ranked_rows, start=1)
        for alias in row["collapsed_aliases"]
    ]
    eligible_rows = ranked_rows[:MAX_CANDIDATES]

    registry = HostReceiptRegistry(
        request_id=f"kb-fast:{session_id}",
        scope=SCOPE_SYSTEM_KB,
        run_id=run_id,
    )
    if ranked:
        registry.record_access(channel="kb_fast_answer", status=ACCESS_STATUS_SUCCESS)
    else:
        retrieval_status = str(bundle.receipt.get("retrieval_status") or "")
        registry.record_access(
            channel="kb_fast_answer",
            status=(ACCESS_STATUS_ERROR if retrieval_status == "failed" else ACCESS_STATUS_EMPTY),
            detail=retrieval_status,
        )

    candidates: list[FastAnswerCandidate] = []
    for index, row in enumerate(eligible_rows, start=1):
        candidate = row["candidate"]
        eligibility = row["eligibility"]
        excerpt = row["served_excerpt"]
        receipt = registry.mint(
            document_id=_candidate_document_id(candidate),
            document_name=str(candidate.get("doc_title") or "").strip(),
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_CHAT,
            locator_kind=LOCATOR_KIND_CHUNK,
            chunk_id=str(candidate.get("chunk_id") or candidate.get("child_id") or ""),
            page_no=_candidate_page(candidate),
            exact_evidence_scope=candidate.get("exact_evidence_scope"),
            excerpt=excerpt,
            evidence_text_hash=_candidate_evidence_hash(candidate),
            origin_run_id=run_id,
            channel="kb_fast_answer",
        )
        candidates.append(
            FastAnswerCandidate(
                index,
                candidate,
                receipt.source_ref,
                served_excerpt=excerpt,
                file_id=eligibility.file_id,
                file_sha256=eligibility.file_sha256,
                collapsed_aliases=tuple(row["collapsed_aliases"]),
            )
        )
    conflict_groups = _conflict_groups(candidates)
    provider = bundle.trace.get("provider") if isinstance(bundle.trace.get("provider"), dict) else {}
    query_embedding = provider.get("query_embedding") if isinstance(provider.get("query_embedding"), dict) else {}
    source_distribution = Counter(
        str(item.candidate.get("retrieval_tier") or item.candidate.get("source_scope") or "unknown")
        for item in candidates
    )
    telemetry = {
        "contract_version": FAST_ANSWER_CONTRACT_VERSION,
        "retrieval_invocation_count": 1,
        "model_invocation_count": 0,
        "agent_runtime_invocation_count": 0,
        "acl_elapsed_ms": None,
        "acl_included_in_retrieval_elapsed": True,
        "query_preparation_elapsed_ms": query_elapsed,
        "embedding_elapsed_ms": query_embedding.get("elapsed_ms"),
        "lexical_elapsed_ms": None,
        "semantic_elapsed_ms": None,
        "retrieval_elapsed_ms": retrieval_elapsed,
        "reranker_elapsed_ms": rerank_meta["reranker_elapsed_ms"],
        "reranker_applied": rerank_meta["reranker_applied"],
        "reranker_skipped_reason": rerank_meta["reranker_skipped_reason"],
        "rerank_mode": mode,
        "accessible_active_document_count": accessible_document_count,
        "retrieval_count": len(raw_candidates),
        "lexical_term_mode": "prioritized",
        "analyzed_term_count": len(analyzed_terms),
        "selected_term_count": len(selected_terms),
        "selected_anchor_count": len(anchor_facets),
        "selected_entity_count": len(entity_facets),
        "selected_dimension_count": len(dimension_facets),
        "dropped_term_count": max(0, len(analyzed_terms) - len(selected_terms)),
        "priority_terms_hash": hashlib.sha256(
            "\0".join(selected_terms).encode("utf-8")
        ).hexdigest(),
        "preflight_candidate_count": len(raw_candidates),
        "source_eligibility_before_reranker": True,
        "duplicate_collapse_before_reranker": True,
        "reranker_input_candidate_count": len(ranked_rows),
        "reranker_input_text_chars": [
            len(
                "\n".join(
                    value
                    for value in (
                        str(row["candidate"].get("doc_title") or "").strip(),
                        row["served_excerpt"],
                    )
                    if value
                )
            )
            for row in ranked_rows
        ],
        "candidate_count": len(candidates),
        "non_navigable_candidate_count": sum(non_navigable_reasons.values()),
        "non_navigable_reasons": dict(sorted(non_navigable_reasons.items())),
        "collapsed_duplicate_count": len(duplicate_aliases),
        "collapsed_duplicate_aliases": duplicate_aliases,
        "real_conflict_group_count": len(conflict_groups),
        "source_count": 0,
        "candidate_source_distribution": dict(sorted(source_distribution.items())),
        "retrieval_status": bundle.receipt.get("retrieval_status"),
        "context_chars": 0,
        "input_tokens": None,
        "output_tokens": None,
        "model_queue_elapsed_ms": None,
        "model_generation_elapsed_ms": None,
        "time_to_first_token_ms": None,
        "finalization_elapsed_ms": None,
        "total_latency_ms": None,
        "rejected_citation_ids": [],
        "buffered_generation": True,
        "model_completed_at": None,
        "public_first_token_at": None,
        "validation_elapsed_ms": 0.0,
        "source_revalidation_reasons": {},
    }
    return PreparedFastAnswer(
        run_id=run_id,
        question=question,
        recent_context=normalized_context,
        registry=registry,
        candidates=candidates,
        retrieval_bundle=bundle,
        telemetry=telemetry,
        conflict_groups=conflict_groups,
        revalidate_sources_before_release=(
            source_preflight_fn is _preflight_candidate_source
        ),
    )


def build_fast_answer_messages(prepared: PreparedFastAnswer) -> list[dict[str, str]]:
    catalog: list[str] = []
    for item in prepared.candidates:
        candidate = item.candidate
        page = _candidate_page(candidate)
        locator = f"第{page}页" if page else "页码未知"
        catalog.append(
            f"[{item.citation_id}] 文档：{candidate.get('doc_title')}；{locator}\n"
            f"原文：{item.served_excerpt}"
        )
    recent = "\n".join(
        f"{'用户问题' if item['role'] == 'user' else '助手回答摘要'}：{item['content']}"
        for item in prepared.recent_context
    ) or "（无）"
    user = (
        f"最近上下文（只用于理解指代，不是事实来源）：\n{recent}\n\n"
        f"当前问题：\n{prepared.question}\n\n"
        "本轮候选原文：\n" + "\n\n".join(catalog)
    )
    return [
        {"role": "system", "content": _prompt_text()},
        {"role": "user", "content": user},
    ]


class CitationStreamNormalizer:
    """Validate a buffered answer and canonicalize adopted source order."""

    def __init__(self, candidates: Iterable[FastAnswerCandidate]) -> None:
        self._candidate_by_id = {item.citation_id: item for item in candidates}
        self._pending = ""
        self._display_by_candidate: dict[int, int] = {}
        self._accepted: list[FastAnswerCandidate] = []
        self.rejected_ids: list[int] = []

    @property
    def accepted(self) -> tuple[FastAnswerCandidate, ...]:
        return tuple(self._accepted)

    def feed(self, chunk: str, *, final: bool = False) -> str:
        value = self._pending + str(chunk or "")
        self._pending = ""
        output: list[str] = []
        cursor = 0
        while cursor < len(value):
            start = value.find("[", cursor)
            if start < 0:
                output.append(value[cursor:])
                break
            output.append(value[cursor:start])
            tail = value[start:]
            match = _CITATION_RE.match(tail)
            if match:
                citation_id = int(match.group(1))
                candidate = self._candidate_by_id.get(citation_id)
                if candidate is None:
                    if citation_id not in self.rejected_ids:
                        self.rejected_ids.append(citation_id)
                else:
                    display_id = self._display_by_candidate.get(citation_id)
                    if display_id is None:
                        display_id = len(self._accepted) + 1
                        self._display_by_candidate[citation_id] = display_id
                        self._accepted.append(candidate)
                    output.append(f"[{display_id}]")
                cursor = start + len(match.group(0))
                continue
            if not final and re.fullmatch(r"\[\d{0,3}", tail):
                self._pending = tail
                break
            output.append("[")
            cursor = start + 1
        return "".join(output)


def _evidence_first_text(
    prepared: PreparedFastAnswer,
    *,
    candidates: Iterable[FastAnswerCandidate] | None = None,
    prefix: str | None = None,
) -> tuple[str, tuple[FastAnswerCandidate, ...]]:
    prefix = prefix or FAST_ANSWER_EVIDENCE_PREFIX
    lines = [prefix]
    adopted: list[FastAnswerCandidate] = []
    for display_id, item in enumerate(candidates or prepared.candidates, start=1):
        candidate = item.candidate
        page = _candidate_page(candidate)
        locator = f"，第{page}页" if page else ""
        lines.append(
            f"\n- [{display_id}] 《{candidate.get('doc_title')}》{locator}："
            f"{item.served_excerpt}"
        )
        adopted.append(item)
    return "".join(lines), tuple(adopted)


def _adopted_conflict_candidates(
    prepared: PreparedFastAnswer,
    adopted: Iterable[FastAnswerCandidate],
) -> tuple[FastAnswerCandidate, ...]:
    adopted_ids = {item.citation_id for item in adopted}
    by_id = {item.citation_id: item for item in prepared.candidates}
    for group in prepared.conflict_groups:
        citation_ids = {
            int(value) for value in group.get("citation_ids") or ()
        }
        if adopted_ids.intersection(citation_ids):
            return tuple(
                by_id[citation_id]
                for citation_id in sorted(citation_ids)
                if citation_id in by_id
            )
    return ()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _progress_part(stage: str) -> str:
    return format_data_part([
        {
            "type": "kb_answer_progress",
            "stage": stage,
            "message": FAST_ANSWER_PROGRESS[stage],
        }
    ])


def _thinking_telemetry(target: Any) -> dict[str, Any]:
    """Describe only thinking behavior that the outbound transport can prove."""
    model_name = str(getattr(target, "model_name", "") or "")
    if is_qwen36_model(model_name):
        mode = normalize_qwen36_thinking_mode(
            getattr(target, "qwen36_thinking_mode", None)
        )
        injected = mode in {"enabled", "disabled"}
        return {
            "effective_thinking_mode": mode,
            "effective_thinking_source": str(
                getattr(target, "qwen36_thinking_source", "")
                or "provider_default"
            ),
            "thinking_transport_injected": injected,
        }
    settings = getattr(target, "settings", None)
    if bool(getattr(settings, "llm_enable_thinking", False)):
        return {
            "effective_thinking_mode": "enabled",
            "effective_thinking_source": "legacy_global_request_option",
            "thinking_transport_injected": True,
        }
    return {
        "effective_thinking_mode": "provider_default",
        "effective_thinking_source": "no_verified_model_transport",
        "thinking_transport_injected": False,
    }


def _grounding_for_candidates(
    prepared: PreparedFastAnswer,
    adopted: Iterable[FastAnswerCandidate],
    *,
    deterministic: bool,
) -> dict[str, Any]:
    refs = [item.source_ref for item in adopted]
    if deterministic:
        return project_receipt_refs_with_usage(
            prepared.registry,
            refs,
            usage=USAGE_DETERMINISTIC,
        )
    receipts = tuple(
        receipt
        for ref in refs
        for receipt in [prepared.registry.get(ref)]
        if receipt is not None
    )
    return project_knowledge_grounding(
        prepared.registry,
        CitationValidation(accepted=receipts),
    )


def _persisted_fast_answer(
    *,
    prepared: PreparedFastAnswer,
    source_user_message_id: str,
    answer_mode: str,
    status: str,
    final_text: str,
    grounding: dict[str, Any],
    model_name: str | None,
    selected_document_ids: Iterable[Any],
    selected_collection_ids: Iterable[Any],
    fallback_reason: str | None = None,
) -> dict[str, Any]:
    request_scope = {
        "selected_document_ids": list(_clean_id_list(selected_document_ids)),
        "selected_collection_ids": list(_clean_id_list(selected_collection_ids)),
    }
    artifact = {
        "knowledge_grounding": grounding,
        "kb_fast_answer": {
            "schema_version": FAST_ANSWER_RUN_VERSION,
            "run_id": prepared.run_id,
            "source_user_message_id": source_user_message_id,
            "answer_mode": answer_mode,
            "status": status,
            "request_scope": request_scope,
            "fallback_reason": fallback_reason,
            "telemetry": prepared.telemetry,
            "retrieval_receipt": prepared.retrieval_bundle.receipt,
        },
    }
    with get_conn() as conn:
        return append_message(
            conn,
            str(fetch_one(
                conn,
                "SELECT session_id FROM chat_messages WHERE message_id=%s",
                (source_user_message_id,),
            )["session_id"]),
            "assistant",
            final_text,
            duration_ms=int(prepared.telemetry.get("total_latency_ms") or 0),
            token_count=prepared.telemetry.get("output_tokens"),
            model_name=model_name,
            artifact_json=json.dumps(artifact, ensure_ascii=False),
        )


def find_persisted_fast_answer(conn: Any, *, session_id: str, source_user_message_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """SELECT message_id,content,artifact_json,model_name,duration_ms
             FROM chat_messages
            WHERE session_id=%s AND role='assistant'
              AND artifact_json IS NOT NULL
              AND artifact_json::jsonb #>> '{kb_fast_answer,source_user_message_id}'=%s
            ORDER BY seq ASC LIMIT 1""",
        (session_id, source_user_message_id),
    )


async def replay_fast_answer(row: dict[str, Any]) -> AsyncGenerator[str, None]:
    payload: dict[str, Any] = {}
    try:
        payload = json.loads(row.get("artifact_json") or "{}")
    except (TypeError, ValueError):
        payload = {}
    text = str(row.get("content") or FAST_ANSWER_EMPTY_TEXT)
    yield format_text_delta(text)
    grounding = payload.get("knowledge_grounding")
    if isinstance(grounding, dict):
        yield format_knowledge_grounding(
            message_id=str(row.get("message_id") or ""),
            knowledge_grounding=grounding,
        )
    yield format_finish(finish_reason="stop")


async def stream_fast_answer(
    *,
    session_id: str,
    source_user_message_id: str,
    question: str,
    recent_context: Iterable[Any],
    selected_document_ids: Iterable[Any],
    selected_collection_ids: Iterable[Any],
    actor_user_id: str,
    actor_is_admin: bool = False,
    answer_mode: str,
    model_name: str | None,
) -> AsyncGenerator[str, None]:
    total_started = time.monotonic()
    selected_docs = _clean_id_list(selected_document_ids)
    selected_collections = _clean_id_list(selected_collection_ids)
    first_progress_elapsed_ms = round((time.monotonic() - total_started) * 1000, 1)
    yield _progress_part("retrieving")
    try:
        with get_conn() as conn:
            prepared = prepare_fast_answer(
                conn,
                question=question,
                recent_context=recent_context,
                selected_document_ids=selected_docs,
                selected_collection_ids=selected_collections,
                session_id=session_id,
                actor_user_id=actor_user_id,
                actor_is_admin=actor_is_admin,
            )
    except Exception as exc:
        # Request validation belongs to the endpoint; retrieval failures are a
        # persisted non-5xx product response so the user always receives a
        # durable, non-empty turn and never falls through to Default Agent.
        run_id = str(uuid.uuid4())
        registry = HostReceiptRegistry(
            request_id=f"kb-fast:{session_id}",
            scope=SCOPE_SYSTEM_KB,
            run_id=run_id,
        )
        registry.record_access(
            channel="kb_fast_answer",
            status=ACCESS_STATUS_ERROR,
            detail=type(exc).__name__,
        )
        prepared = PreparedFastAnswer(
            run_id=run_id,
            question=question,
            recent_context=[],
            registry=registry,
            candidates=[],
            retrieval_bundle=RetrievedContextBundle(
                candidates=(),
                parent_contexts=(),
                resolved_scope=None,
                trace={},
                receipt={"retrieval_status": "failed", "error_code": "kb_fast_retrieval_failed"},
                limitations=("kb_fast_retrieval_failed",),
            ),
            telemetry={
                "contract_version": FAST_ANSWER_CONTRACT_VERSION,
                "retrieval_invocation_count": 1,
                "model_invocation_count": 0,
                "agent_runtime_invocation_count": 0,
                "retrieval_status": "failed",
                "candidate_count": 0,
                "source_count": 0,
                "context_chars": 0,
                "input_tokens": None,
                "output_tokens": None,
                "time_to_first_token_ms": 0.0,
                "rejected_citation_ids": [],
                "non_navigable_candidate_count": 0,
                "non_navigable_reasons": {},
                "collapsed_duplicate_count": 0,
                "collapsed_duplicate_aliases": [],
                "real_conflict_group_count": 0,
                "buffered_generation": True,
                "model_completed_at": None,
                "public_first_token_at": None,
                "validation_elapsed_ms": 0.0,
                "source_revalidation_reasons": {},
            },
            conflict_groups=[],
            revalidate_sources_before_release=False,
        )

    status = "succeeded"
    final_text = ""
    adopted: tuple[FastAnswerCandidate, ...] = ()
    deterministic = False
    model_used_name: str | None = None
    model_first_token_at: float | None = None
    generation_started: float | None = None
    model_completed_monotonic: float | None = None
    release_validation_started: float | None = None
    terminal_usage: dict[str, Any] = {}
    fallback_reason: str | None = None
    terminal_stop_reason: str | None = None
    terminal_error_code: str | None = None
    raw_model_text = ""
    normalized_text = ""
    prepared.telemetry["first_progress_elapsed_ms"] = first_progress_elapsed_ms

    if not prepared.candidates:
        status = (
            "retrieval_error"
            if prepared.retrieval_bundle.receipt.get("retrieval_status") == "failed"
            else (
                "source_unavailable"
                if prepared.telemetry.get("non_navigable_candidate_count")
                else "retrieval_empty"
            )
        )
        final_text = FAST_ANSWER_EMPTY_TEXT
    elif answer_mode == "evidence_first":
        status = "evidence_first"
        deterministic = True
        final_text, adopted = _evidence_first_text(prepared)
    else:
        yield _progress_part("generating")
        messages = build_fast_answer_messages(prepared)
        prepared.telemetry["context_chars"] = sum(
            len(message["content"]) for message in messages
        )
        prepared.telemetry["model_invocation_count"] = 1
        generation_started = time.monotonic()
        model_failed = False
        try:
            target = resolve_chat_completion_target(
                task_name="kb_fast_answer",
                model_override=model_name,
                source_context={
                    "source_kind": "chat_session",
                    "source_id": prepared.run_id,
                    "session_id": session_id,
                },
            )
            model_used_name = target.model_name
            prepared.telemetry.update(_thinking_telemetry(target))
            prepared.telemetry["max_output_tokens"] = (
                get_settings().kb_fast_max_output_tokens
            )
            model_failed = False
            async for event in stream_chat_completion_to_target(
                target,
                messages=messages,
                temperature=0.1,
                max_tokens=prepared.telemetry["max_output_tokens"],
                tools=None,
                logical_call_id=f"kb-fast-{prepared.run_id}",
                emit_terminal_receipt=True,
            ):
                if event.type == "text":
                    value = str(event.data or "")
                    if value:
                        if model_first_token_at is None:
                            model_first_token_at = time.monotonic()
                        raw_model_text += value
                elif event.type == "terminal_receipt":
                    receipt = dict(event.data or {})
                    terminal_usage = dict(receipt.get("usage") or {})
                    terminal_stop_reason = str(receipt.get("stop_reason") or "") or None
                    terminal_error_code = str(receipt.get("error_code") or "") or None
                    model_failed = terminal_stop_reason == "error"
            model_completed_monotonic = time.monotonic()
            prepared.telemetry["model_completed_at"] = _utc_now()
            yield _progress_part("validating")
            release_validation_started = time.monotonic()
            normalizer = CitationStreamNormalizer(prepared.candidates)
            normalized_text = normalizer.feed(raw_model_text, final=True)
            prepared.telemetry["rejected_citation_ids"] = list(normalizer.rejected_ids)
            adopted = normalizer.accepted
            if model_failed:
                status = "model_error"
                fallback_reason = "model_error"
                final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
                adopted = ()
            elif terminal_stop_reason == "length":
                status = "generation_incomplete"
                fallback_reason = "generation_incomplete"
                final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
                adopted = ()
            elif not raw_model_text.strip() or not normalized_text.strip():
                status = "model_visible_output_empty"
                fallback_reason = "model_visible_output_empty"
                final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
                adopted = ()
            elif normalizer.rejected_ids:
                status = "citation_invalid"
                fallback_reason = "citation_invalid"
                final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
                adopted = ()
            elif not adopted:
                status = "citation_missing"
                fallback_reason = "citation_missing"
                final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
                adopted = ()
            else:
                conflict_candidates = _adopted_conflict_candidates(prepared, adopted)
                if conflict_candidates:
                    status = "source_conflict"
                    deterministic = True
                    final_text, adopted = _evidence_first_text(
                        prepared,
                        candidates=conflict_candidates,
                        prefix=FAST_ANSWER_CONFLICT_TEXT,
                    )
                else:
                    final_text = normalized_text
        except Exception as exc:
            model_completed_monotonic = time.monotonic()
            prepared.telemetry["model_completed_at"] = _utc_now()
            terminal_stop_reason = terminal_stop_reason or "error"
            terminal_error_code = terminal_error_code or type(exc).__name__
            status = "model_error"
            fallback_reason = "model_error"
            final_text = FAST_ANSWER_SAFE_FALLBACK_TEXT
            adopted = ()

    if fallback_reason is not None:
        yield _progress_part("fallback")

    if adopted and prepared.revalidate_sources_before_release:
        sources_current, source_revalidation_reasons = _revalidate_candidate_sources(
            adopted,
            actor_user_id=actor_user_id,
            actor_is_admin=actor_is_admin,
        )
        prepared.telemetry["source_revalidation_reasons"] = (
            source_revalidation_reasons
        )
        if not sources_current:
            status = "source_unavailable"
            deterministic = False
            final_text = FAST_ANSWER_EMPTY_TEXT
            adopted = ()
    if release_validation_started is not None:
        prepared.telemetry["validation_elapsed_ms"] = round(
            (time.monotonic() - release_validation_started) * 1000,
            1,
        )

    if not final_text.strip():
        final_text = FAST_ANSWER_EMPTY_TEXT
        status = "empty_guard"

    finalization_started = time.monotonic()
    grounding = _grounding_for_candidates(
        prepared,
        adopted,
        deterministic=deterministic,
    )
    prepared.telemetry["source_count"] = len(grounding.get("sources") or [])
    prepared.telemetry["input_tokens"] = terminal_usage.get("prompt_tokens")
    prepared.telemetry["output_tokens"] = terminal_usage.get("completion_tokens")
    prepared.telemetry["model_stop_reason"] = terminal_stop_reason
    prepared.telemetry["model_error_code"] = terminal_error_code
    prepared.telemetry["provider_prompt_tokens"] = terminal_usage.get("prompt_tokens")
    prepared.telemetry["provider_completion_tokens"] = terminal_usage.get("completion_tokens")
    prepared.telemetry["visible_output_chars"] = len(raw_model_text) if generation_started is not None else 0
    prepared.telemetry["normalized_output_chars"] = (
        len(normalized_text) if generation_started is not None else 0
    )
    prepared.telemetry["model_output_truncated"] = terminal_stop_reason == "length"
    prepared.telemetry["model_output_empty"] = (
        generation_started is not None and not raw_model_text.strip()
    )
    prepared.telemetry.setdefault("effective_thinking_mode", None)
    prepared.telemetry.setdefault("effective_thinking_source", None)
    prepared.telemetry.setdefault("thinking_transport_injected", False)
    completed_at = time.monotonic()
    prepared.telemetry["model_queue_elapsed_ms"] = (
        round((model_first_token_at - generation_started) * 1000, 1)
        if generation_started is not None and model_first_token_at is not None
        else 0.0
    )
    prepared.telemetry["model_generation_elapsed_ms"] = (
        round(
            (
                (model_completed_monotonic or completed_at)
                - (model_first_token_at or generation_started)
            )
            * 1000,
            1,
        )
        if generation_started is not None
        else 0.0
    )
    public_first_token_monotonic = time.monotonic()
    prepared.telemetry["public_first_token_at"] = _utc_now()
    prepared.telemetry["time_to_first_token_ms"] = round(
        (public_first_token_monotonic - total_started) * 1000,
        1,
    )
    prepared.telemetry["total_latency_ms"] = round(
        (completed_at - total_started) * 1000,
        1,
    )
    prepared.telemetry["finalization_elapsed_ms"] = round(
        (time.monotonic() - finalization_started) * 1000,
        1,
    )
    yield format_text_delta(final_text)
    assistant = _persisted_fast_answer(
        prepared=prepared,
        source_user_message_id=source_user_message_id,
        answer_mode=answer_mode,
        status=status,
        final_text=final_text,
        grounding=grounding,
        model_name=model_used_name,
        selected_document_ids=selected_docs,
        selected_collection_ids=selected_collections,
        fallback_reason=fallback_reason,
    )
    yield format_knowledge_grounding(
        message_id=str(assistant["message_id"]),
        knowledge_grounding=grounding,
    )
    yield format_data_part(
        [{
            "type": "kb_fast_answer",
            "message_id": str(assistant["message_id"]),
            "status": status,
            "answer_mode": answer_mode,
            "selected_document_ids": list(selected_docs),
            "selected_collection_ids": list(selected_collections),
        }]
    )
    yield format_finish(finish_reason="stop")
