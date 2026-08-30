"""Direct, source-bound KB answer path with one retrieval and one model call.

This module is deliberately independent from Default Agent and Agent Runtime.
It owns only a small chat orchestration: resolve ACL-bound retrieval scope, serve
at most eight host-owned excerpts, stream one model answer, validate short
citations, and persist the resulting source receipts plus stage telemetry.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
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
from app.retrieval.query_priority_terms import augment_query_with_source_constraints
from app.retrieval.reranker import rerank
from app.services.chat_service import append_message
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RequestedScope,
    RetrievedContextBundle,
    search as search_documents,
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
MODEL_EXCERPT_CHARS = 1000
FAST_ANSWER_EMPTY_TEXT = (
    "本轮在当前可访问范围内没有检索到可核验原文。"
    "你可以调整问题或打开 Evidence Preview 查看当前资料。"
)
FAST_ANSWER_AMBIGUOUS_TEXT = (
    "本轮检索命中了同名但身份不同的文档，系统已停止自动选源。"
    "请明确选择文档后再提问，或打开 Evidence Preview 查看原文。"
)
FAST_ANSWER_MODEL_ERROR_PREFIX = (
    "模型回答生成失败，以下改为展示本轮检索到的可核验原文节选："
)
FAST_ANSWER_EVIDENCE_PREFIX = "以下为本轮检索到的可核验原文节选："

_CITATION_RE = re.compile(r"\[(\d{1,3})\]")


class FastAnswerError(ValueError):
    pass


@dataclass(frozen=True)
class FastAnswerCandidate:
    citation_id: int
    candidate: dict[str, Any]
    source_ref: str


@dataclass
class PreparedFastAnswer:
    run_id: str
    question: str
    recent_context: list[dict[str, str]]
    registry: HostReceiptRegistry
    candidates: list[FastAnswerCandidate]
    retrieval_bundle: RetrievedContextBundle
    telemetry: dict[str, Any]
    ambiguous_source_names: list[str]


def _prompt_text() -> str:
    return (
        Path(__file__).resolve().parents[1]
        / "llm"
        / "prompts"
        / "tasks"
        / "kb_fast_answer.md"
    ).read_text(encoding="utf-8").strip()


def _clean_id_list(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            str(value or "").strip()
            for value in values or ()
            if str(value or "").strip()
        )
    )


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


def _ambiguous_source_names(candidates: Iterable[dict[str, Any]]) -> list[str]:
    identities: dict[str, set[str]] = {}
    display: dict[str, str] = {}
    for candidate in candidates:
        title = str(candidate.get("doc_title") or "").strip()
        doc_id = _candidate_document_id(candidate)
        key = _normalized_title(title)
        if not key or not doc_id:
            continue
        identities.setdefault(key, set()).add(doc_id)
        display.setdefault(key, title)
    return sorted(display[key] for key, doc_ids in identities.items() if len(doc_ids) > 1)


def _rerank_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    mode: str,
    accessible_document_count: int,
    rerank_fn: Callable[..., list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    should_apply = mode == "on" or (mode == "auto" and accessible_document_count > 20)
    if not should_apply:
        reason = "explicit_off" if mode == "off" else "small_accessible_library"
        return candidates[:MAX_CANDIDATES], {
            "reranker_applied": False,
            "reranker_skipped_reason": reason,
            "reranker_elapsed_ms": 0.0,
        }
    prepared = [
        {
            **candidate,
            "_kb_fast_rerank_text": "\n".join(
                value
                for value in (
                    str(candidate.get("doc_title") or "").strip(),
                    _candidate_text(candidate),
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
        top_k=MAX_CANDIDATES,
        text_key="_kb_fast_rerank_text",
        score_key="_rerank_score",
    )
    elapsed = round((time.monotonic() - started) * 1000, 1)
    result = []
    for candidate in ranked[:MAX_CANDIDATES]:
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
    rerank_mode: str | None = None,
    search_fn: Callable[..., RetrievedContextBundle] = search_documents,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
) -> PreparedFastAnswer:
    question, normalized_context = validate_fast_answer_input(question, recent_context)
    run_id = str(uuid.uuid4())
    query_started = time.monotonic()
    fidelity = augment_query_with_source_constraints(question, question)
    effective_query = fidelity.effective_query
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
    )
    retrieval_elapsed = round((time.monotonic() - retrieval_started) * 1000, 1)
    raw_candidates = list(bundle.candidates)
    accessible_document_count = len(bundle.resolved_scope.doc_ids) if bundle.resolved_scope else 0
    mode = str(rerank_mode or get_settings().kb_fast_rerank_mode).strip().lower()
    if mode not in {"off", "on", "auto"}:
        mode = "auto"
    selected, rerank_meta = _rerank_candidates(
        effective_query,
        raw_candidates,
        mode=mode,
        accessible_document_count=accessible_document_count,
        rerank_fn=rerank_fn,
    )
    registry = HostReceiptRegistry(
        request_id=f"kb-fast:{session_id}",
        scope=SCOPE_SYSTEM_KB,
        run_id=run_id,
    )
    if selected:
        registry.record_access(channel="kb_fast_answer", status=ACCESS_STATUS_SUCCESS)
    else:
        retrieval_status = str(bundle.receipt.get("retrieval_status") or "")
        registry.record_access(
            channel="kb_fast_answer",
            status=(ACCESS_STATUS_ERROR if retrieval_status == "failed" else ACCESS_STATUS_EMPTY),
            detail=retrieval_status,
        )
    candidates: list[FastAnswerCandidate] = []
    for index, candidate in enumerate(selected, start=1):
        document_id = _candidate_document_id(candidate)
        chunk_id = str(candidate.get("chunk_id") or candidate.get("child_id") or "")
        excerpt = _candidate_text(candidate)
        title = str(candidate.get("doc_title") or "").strip()
        if not document_id or not chunk_id or not excerpt or not title:
            continue
        source_identity = candidate.get("source_identity")
        evidence_hash = (
            str(source_identity.get("evidence_text_hash") or "")
            if isinstance(source_identity, dict)
            else ""
        ) or "sha256:" + hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
        receipt = registry.mint(
            document_id=document_id,
            document_name=title,
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_CHAT,
            locator_kind=LOCATOR_KIND_CHUNK,
            chunk_id=chunk_id,
            page_no=_candidate_page(candidate),
            exact_evidence_scope=candidate.get("exact_evidence_scope"),
            excerpt=excerpt,
            evidence_text_hash=evidence_hash,
            origin_run_id=run_id,
            channel="kb_fast_answer",
        )
        candidates.append(FastAnswerCandidate(index, candidate, receipt.source_ref))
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
        "candidate_count": len(candidates),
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
    }
    return PreparedFastAnswer(
        run_id=run_id,
        question=question,
        recent_context=normalized_context,
        registry=registry,
        candidates=candidates,
        retrieval_bundle=bundle,
        telemetry=telemetry,
        ambiguous_source_names=_ambiguous_source_names(
            item.candidate for item in candidates
        ),
    )


def build_fast_answer_messages(prepared: PreparedFastAnswer) -> list[dict[str, str]]:
    catalog: list[str] = []
    for item in prepared.candidates:
        candidate = item.candidate
        page = _candidate_page(candidate)
        locator = f"第{page}页" if page else "页码未知"
        excerpt = _candidate_text(candidate)[:MODEL_EXCERPT_CHARS]
        catalog.append(
            f"[{item.citation_id}] 文档：{candidate.get('doc_title')}；{locator}\n原文：{excerpt}"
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
    """Incrementally reject unknown [n] markers and canonicalize source order."""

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


def _evidence_first_text(prepared: PreparedFastAnswer, *, model_failed: bool) -> tuple[str, tuple[FastAnswerCandidate, ...]]:
    prefix = FAST_ANSWER_MODEL_ERROR_PREFIX if model_failed else FAST_ANSWER_EVIDENCE_PREFIX
    lines = [prefix]
    adopted: list[FastAnswerCandidate] = []
    for display_id, item in enumerate(prepared.candidates, start=1):
        candidate = item.candidate
        page = _candidate_page(candidate)
        locator = f"，第{page}页" if page else ""
        excerpt = _candidate_text(candidate)[:MODEL_EXCERPT_CHARS]
        lines.append(f"\n- [{display_id}] 《{candidate.get('doc_title')}》{locator}：{excerpt}")
        adopted.append(item)
    return "".join(lines), tuple(adopted)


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
) -> dict[str, Any]:
    artifact = {
        "knowledge_grounding": grounding,
        "kb_fast_answer": {
            "schema_version": FAST_ANSWER_RUN_VERSION,
            "run_id": prepared.run_id,
            "source_user_message_id": source_user_message_id,
            "answer_mode": answer_mode,
            "status": status,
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
    answer_mode: str,
    model_name: str | None,
) -> AsyncGenerator[str, None]:
    total_started = time.monotonic()
    try:
        with get_conn() as conn:
            prepared = prepare_fast_answer(
                conn,
                question=question,
                recent_context=recent_context,
                selected_document_ids=selected_document_ids,
                selected_collection_ids=selected_collection_ids,
                session_id=session_id,
                actor_user_id=actor_user_id,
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
            },
            ambiguous_source_names=[],
        )

    status = "succeeded"
    final_text = ""
    adopted: tuple[FastAnswerCandidate, ...] = ()
    deterministic = False
    model_used_name: str | None = None
    first_token_at: float | None = None
    generation_started: float | None = None
    terminal_usage: dict[str, Any] = {}

    if prepared.ambiguous_source_names:
        status = "source_ambiguous"
        final_text = FAST_ANSWER_AMBIGUOUS_TEXT
        yield format_text_delta(final_text)
    elif not prepared.candidates:
        status = (
            "retrieval_error"
            if prepared.retrieval_bundle.receipt.get("retrieval_status") == "failed"
            else "retrieval_empty"
        )
        final_text = FAST_ANSWER_EMPTY_TEXT
        yield format_text_delta(final_text)
    elif answer_mode == "evidence_first":
        status = "evidence_first"
        deterministic = True
        final_text, adopted = _evidence_first_text(prepared, model_failed=False)
        yield format_text_delta(final_text)
    else:
        messages = build_fast_answer_messages(prepared)
        prepared.telemetry["context_chars"] = sum(
            len(message["content"]) for message in messages
        )
        prepared.telemetry["model_invocation_count"] = 1
        generation_started = time.monotonic()
        normalizer = CitationStreamNormalizer(prepared.candidates)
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
            model_failed = False
            async for event in stream_chat_completion_to_target(
                target,
                messages=messages,
                temperature=0.1,
                max_tokens=1400,
                tools=None,
                logical_call_id=f"kb-fast-{prepared.run_id}",
                emit_terminal_receipt=True,
            ):
                if event.type == "text":
                    safe = normalizer.feed(str(event.data or ""))
                    if safe:
                        if first_token_at is None:
                            first_token_at = time.monotonic()
                        final_text += safe
                        yield format_text_delta(safe)
                elif event.type == "terminal_receipt":
                    receipt = dict(event.data or {})
                    terminal_usage = dict(receipt.get("usage") or {})
                    model_failed = receipt.get("stop_reason") == "error"
            tail = normalizer.feed("", final=True)
            if tail:
                final_text += tail
                yield format_text_delta(tail)
            adopted = normalizer.accepted
            prepared.telemetry["rejected_citation_ids"] = list(normalizer.rejected_ids)
            if model_failed or not final_text.strip():
                status = "model_error_evidence_first"
                deterministic = True
                fallback, adopted = _evidence_first_text(prepared, model_failed=True)
                separator = "\n\n" if final_text.strip() else ""
                final_text += separator + fallback
                yield format_text_delta(separator + fallback)
        except Exception:
            status = "model_error_evidence_first"
            deterministic = True
            fallback, adopted = _evidence_first_text(prepared, model_failed=True)
            separator = "\n\n" if final_text.strip() else ""
            final_text += separator + fallback
            yield format_text_delta(separator + fallback)

    if not final_text.strip():
        final_text = FAST_ANSWER_EMPTY_TEXT
        status = "empty_guard"
        yield format_text_delta(final_text)

    finalization_started = time.monotonic()
    grounding = _grounding_for_candidates(
        prepared,
        adopted,
        deterministic=deterministic,
    )
    prepared.telemetry["source_count"] = len(grounding.get("sources") or [])
    prepared.telemetry["input_tokens"] = terminal_usage.get("prompt_tokens")
    prepared.telemetry["output_tokens"] = terminal_usage.get("completion_tokens")
    completed_at = time.monotonic()
    prepared.telemetry["model_queue_elapsed_ms"] = (
        round((first_token_at - generation_started) * 1000, 1)
        if generation_started is not None and first_token_at is not None
        else 0.0
    )
    prepared.telemetry["model_generation_elapsed_ms"] = (
        round((completed_at - (first_token_at or generation_started)) * 1000, 1)
        if generation_started is not None
        else 0.0
    )
    prepared.telemetry["time_to_first_token_ms"] = (
        round((first_token_at - total_started) * 1000, 1)
        if first_token_at is not None
        else 0.0
    )
    prepared.telemetry["total_latency_ms"] = round(
        (completed_at - total_started) * 1000,
        1,
    )
    prepared.telemetry["finalization_elapsed_ms"] = round(
        (time.monotonic() - finalization_started) * 1000,
        1,
    )
    assistant = _persisted_fast_answer(
        prepared=prepared,
        source_user_message_id=source_user_message_id,
        answer_mode=answer_mode,
        status=status,
        final_text=final_text,
        grounding=grounding,
        model_name=model_used_name,
    )
    yield format_knowledge_grounding(
        message_id=str(assistant["message_id"]),
        knowledge_grounding=grounding,
    )
    yield format_data_part(
        [{
            "type": "kb_fast_answer",
            "message_id": str(assistant["message_id"]),
            "run_id": prepared.run_id,
            "status": status,
        }]
    )
    yield format_finish(finish_reason="stop")
