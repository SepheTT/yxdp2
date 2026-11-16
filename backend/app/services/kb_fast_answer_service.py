"""Direct, source-bound KB answer path with one retrieval and one model call.

This module is deliberately independent from Default Agent and Agent Runtime.
It owns only a small chat orchestration: resolve ACL-bound retrieval scope, serve
at most eight host-owned excerpts, buffer one model answer, validate short
citations, and persist the resulting source receipts plus stage telemetry.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
import uuid
from typing import Any, AsyncGenerator, Callable, Iterable, Mapping

import redis.asyncio as redis_async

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
    select_lexical_residual_relation_facets,
)
from app.retrieval.reranker import rerank
from app.services.chat_service import append_message
from app.services.document_ingest_contract import analyze_search_text
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RETRIEVAL_CONTRACT_VERSION,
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
FAST_ANSWER_CITATION_POLICY_VERSION = "kb_fast_citation_release/v1"
FAST_ANSWER_RELEASE_POLICY_VERSION = "kb_fast_release_policy/v1"
RELEASE_REPLAY_CACHE_KEY_VERSION = "kb_fast_release_replay_key/v2"
RELEASE_REPLAY_CACHE_VALUE_VERSION = "kb_fast_release_replay_value/v2"
RELEASE_REPLAY_CACHE_PREFIX = "yxdp2:kb-fast:release-replay:v1:"
FAST_ANSWER_RETRIEVAL_POLICY_VERSION = "kb_fast_retrieval_policy/v3"
FAST_ANSWER_TEMPERATURE = 0.1
FAST_ANSWER_TOP_P: None = None
FAST_ANSWER_SEED: None = None
FAST_ANSWER_THINKING_PROFILE = "provider_default_thinking_observed"
MAX_QUESTION_BYTES = 128 * 1024
MAX_RECENT_CONTEXT_CHARS = 4000
MAX_CANDIDATES = 8
RETRIEVAL_CANDIDATE_BUDGET = 18
SERVED_EXCERPT_CHARS = 600
FAST_ANSWER_EMPTY_TEXT = (
    "本轮在当前可访问范围内没有检索到可核验原文。"
    "你可以调整问题，或点击“查看原文”查看当前资料。"
)
FAST_ANSWER_CONFLICT_TEXT = (
    "本轮回答实际引用了同名、同页但内容不同的来源，系统未替你选择其中之一。"
    "请明确选择文档，或对照以下原文节选后再提问："
)
FAST_ANSWER_EVIDENCE_PREFIX = "以下为本轮检索到的可核验原文节选："
FAST_ANSWER_SAFE_FALLBACK_TEXT = (
    "本轮已检索到相关资料，但回答生成或引用核验未完成。\n"
    "系统没有发布不完整答案。请重试，或点击“按原文重新查询”核对资料。"
)
FAST_ANSWER_PROGRESS = {
    "retrieving": "正在检索并核验资料",
    "generating": "正在生成回答",
    "validating": "正在核验引用和来源",
    "fallback": "回答未通过生成或引用核验",
}

_CITATION_RE = re.compile(r"\[(\d{1,3})\]")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CACHE_VALUE_KEYS = frozenset(
    {
        "schema_version",
        "fingerprint",
        "final_text",
        "final_text_hash",
        "adopted_evidence",
        "prompt_hash",
        "fast_model_config_fingerprint",
        "citation_policy_version",
        "release_policy_version",
        "created_at",
        "expires_at",
    }
)
_CACHE_STABLE_IDENTITY_KEYS = frozenset(
    {
        "document_id",
        "parse_run_id",
        "projection_id",
        "chunk_id",
        "page_no",
        "evidence_text_hash",
        "served_excerpt_hash",
        "locator_kind",
        "retrieval_tier",
        "lifecycle_identity",
        "lifecycle_hash",
        "file_sha256",
    }
)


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


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _text_hash(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _normalized_replay_question(value: Any) -> str:
    # Deliberately no Unicode rewriting: the release contract permits only
    # trimming and whitespace collapse.
    return " ".join(str(value or "").strip().split())


def _scope_cache_values(scope: Any, name: str) -> list[dict[str, Any]]:
    values = getattr(scope, name, ()) if scope is not None else ()
    result: list[dict[str, Any]] = []
    for value in values or ():
        if isinstance(value, dict):
            result.append(dict(value))
        elif hasattr(value, "__dict__"):
            result.append(dict(vars(value)))
        else:
            result.append({"value": str(value)})
    return sorted(
        result,
        key=lambda item: json.dumps(
            item,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ),
    )


def _stable_evidence_identity(item: FastAnswerCandidate) -> dict[str, Any]:
    source = _candidate_source_payload(item.candidate)
    return {
        "document_id": source.get("document_id"),
        "parse_run_id": source.get("parse_run_id"),
        "projection_id": source.get("projection_id"),
        "chunk_id": source.get("chunk_id"),
        "page_no": source.get("page_no"),
        "evidence_text_hash": source.get("evidence_text_hash"),
        "served_excerpt_hash": _text_hash(item.served_excerpt),
        "locator_kind": source.get("locator_kind"),
        "retrieval_tier": source.get("retrieval_tier"),
        "lifecycle_identity": source.get("lifecycle_identity"),
        "lifecycle_hash": source.get("lifecycle_hash"),
        "file_sha256": item.file_sha256,
    }


def _release_replay_redis_key(fingerprint: str) -> str:
    value = str(fingerprint or "").strip().lower()
    if not _SHA256_RE.fullmatch(value):
        raise ValueError("kb_fast_release_replay_fingerprint_invalid")
    return RELEASE_REPLAY_CACHE_PREFIX + value


def _cache_utc_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _validated_cached_stable_identity(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping) or frozenset(value) != _CACHE_STABLE_IDENTITY_KEYS:
        return None
    page_no = value.get("page_no")
    if page_no is not None and (
        not isinstance(page_no, int) or isinstance(page_no, bool) or page_no <= 0
    ):
        return None
    result = dict(value)
    for required in ("document_id", "chunk_id"):
        item = result.get(required)
        if not isinstance(item, str) or not item.strip() or len(item) > 500:
            return None
        result[required] = item.strip()
    if not isinstance(result.get("served_excerpt_hash"), str) or not _SHA256_RE.fullmatch(
        str(result.get("served_excerpt_hash"))
    ):
        return None
    for optional in _CACHE_STABLE_IDENTITY_KEYS - {
        "document_id",
        "chunk_id",
        "page_no",
        "served_excerpt_hash",
    }:
        item = result.get(optional)
        if item is not None and (
            not isinstance(item, str) or not item.strip() or len(item) > 500
        ):
            return None
        if isinstance(item, str):
            result[optional] = item.strip()
    return result


def _validated_release_replay_value(
    value: Any,
    *,
    expected_fingerprint: str,
) -> dict[str, Any] | None:
    if not isinstance(value, Mapping) or frozenset(value) != _CACHE_VALUE_KEYS:
        return None
    fingerprint = str(value.get("fingerprint") or "").strip().lower()
    final_text = value.get("final_text")
    if (
        value.get("schema_version") != RELEASE_REPLAY_CACHE_VALUE_VERSION
        or fingerprint != str(expected_fingerprint).strip().lower()
        or not _SHA256_RE.fullmatch(fingerprint)
        or not isinstance(final_text, str)
        or not final_text.strip()
        or len(final_text) > 32_768
        or not _SHA256_RE.fullmatch(str(value.get("final_text_hash") or ""))
        or _text_hash(final_text) != value.get("final_text_hash")
    ):
        return None
    for name in ("prompt_hash", "fast_model_config_fingerprint"):
        if not _SHA256_RE.fullmatch(str(value.get(name) or "")):
            return None
    if value.get("citation_policy_version") != FAST_ANSWER_CITATION_POLICY_VERSION:
        return None
    if value.get("release_policy_version") != FAST_ANSWER_RELEASE_POLICY_VERSION:
        return None
    created_at = _cache_utc_datetime(value.get("created_at"))
    expires_at = _cache_utc_datetime(value.get("expires_at"))
    if (
        created_at is None
        or expires_at is None
        or expires_at <= created_at
        or expires_at <= datetime.now(timezone.utc)
    ):
        return None
    adopted = value.get("adopted_evidence")
    if not isinstance(adopted, list) or not 1 <= len(adopted) <= 8:
        return None
    validated_adopted: list[dict[str, Any]] = []
    for display_id, item in enumerate(adopted, start=1):
        if (
            not isinstance(item, Mapping)
            or frozenset(item) != {"display_citation_id", "stable_identity"}
            or item.get("display_citation_id") != display_id
        ):
            return None
        identity = _validated_cached_stable_identity(item.get("stable_identity"))
        if identity is None:
            return None
        validated_adopted.append(
            {"display_citation_id": display_id, "stable_identity": identity}
        )
    result = dict(value)
    result["adopted_evidence"] = validated_adopted
    return result


def _release_replay_redis_client():
    return redis_async.Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )


async def delete_release_validated_answer(fingerprint: str) -> bool:
    client = None
    try:
        client = _release_replay_redis_client()
        await client.delete(_release_replay_redis_key(fingerprint))
        return True
    except Exception:
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


async def load_release_validated_answer(
    fingerprint: str,
) -> tuple[dict[str, Any] | None, str]:
    client = None
    try:
        client = _release_replay_redis_client()
        key = _release_replay_redis_key(fingerprint)
        raw = await client.get(key)
        if raw is None:
            return None, "miss"
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            await client.delete(key)
            return None, "invalid_deleted"
        payload = _validated_release_replay_value(
            decoded,
            expected_fingerprint=fingerprint,
        )
        if payload is None:
            await client.delete(key)
            return None, "invalid_deleted"
        return payload, "loaded"
    except Exception:
        return None, "unavailable"
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


async def store_release_validated_answer(
    fingerprint: str,
    value: Mapping[str, Any],
) -> bool:
    payload = _validated_release_replay_value(
        value,
        expected_fingerprint=fingerprint,
    )
    if payload is None:
        raise ValueError("kb_fast_release_replay_cache_value_invalid")
    client = None
    try:
        client = _release_replay_redis_client()
        await client.set(
            _release_replay_redis_key(fingerprint),
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            ex=int(get_settings().kb_fast_validated_replay_cache_ttl_seconds),
        )
        return True
    except Exception:
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


def _permission_scope_hash(
    prepared: PreparedFastAnswer,
    *,
    actor_user_id: str,
    actor_is_admin: bool,
) -> str:
    resolved = prepared.retrieval_bundle.resolved_scope
    # The gateway authorization hash includes session_id. Replay must remain
    # bound to the same actor and exact ACL-resolved scope while allowing a new
    # independent Chat to reuse the already validated answer.
    return _canonical_hash(
        {
            "actor_user_id": str(actor_user_id),
            "actor_is_admin": bool(actor_is_admin),
            "authorization_kind": str(
                getattr(resolved, "authorization_kind", "") or "user_chat"
            ),
            "canonical_scopes": _scope_cache_values(resolved, "canonical_scopes"),
            "approved_derived_scopes": _scope_cache_values(
                resolved, "approved_derived_scopes"
            ),
            "seed_scopes": _scope_cache_values(resolved, "seed_scopes"),
            "denied_requested_ids": sorted(
                str(value)
                for value in getattr(resolved, "denied_requested_ids", ()) or ()
            ),
        }
    )


def _resolved_scope_lifecycle_fingerprint(
    prepared: PreparedFastAnswer,
) -> str:
    resolved = prepared.retrieval_bundle.resolved_scope
    if resolved is None:
        raise FastAnswerError("kb_fast_replay_scope_lifecycle_unavailable")
    try:
        version_scope = resolved.document_version_scope
    except Exception as exc:
        raise FastAnswerError(
            "kb_fast_replay_scope_lifecycle_unavailable"
        ) from exc
    canonical_triples = sorted(
        tuple(str(part or "").strip() for part in value)
        for value in (version_scope.canonical_triples or ())
    )
    lifecycle_scopes = sorted(
        tuple(str(part or "").strip() for part in value)
        for value in (version_scope.lifecycle_scopes or ())
    )
    return _canonical_hash(
        {
            "canonical_triples": canonical_triples,
            "lifecycle_scopes": lifecycle_scopes,
        }
    )


def _fast_model_config_material(target: Any, *, model_config_version: str, max_tokens: int) -> dict[str, Any]:
    resolved = getattr(target, "resolved", None)
    api_base_fingerprint = str(
        getattr(resolved, "api_base_fingerprint", "") or ""
    ) or _text_hash(str(getattr(target, "api_base", "") or "").strip().rstrip("/"))
    return {
        "provider_id": str(getattr(resolved, "provider_id", "") or "legacy"),
        "actual_model_name": str(getattr(target, "model_name", "") or ""),
        "api_base_fingerprint": api_base_fingerprint,
        "registry_config_version": int(getattr(resolved, "config_version", 0) or 0),
        "model_config_version": str(model_config_version or "").strip(),
        "temperature": FAST_ANSWER_TEMPERATURE,
        "top_p": FAST_ANSWER_TOP_P,
        "seed": FAST_ANSWER_SEED,
        "max_tokens": int(max_tokens),
        "tools_state": "none",
        "thinking_mode": FAST_ANSWER_THINKING_PROFILE,
    }


def build_release_replay_fingerprint(
    prepared: PreparedFastAnswer,
    target: Any,
    *,
    actor_user_id: str,
    actor_is_admin: bool,
    selected_document_ids: Iterable[Any],
    selected_collection_ids: Iterable[Any],
    model_config_version: str,
    max_tokens: int,
) -> tuple[str, dict[str, Any]]:
    model_material = _fast_model_config_material(
        target,
        model_config_version=model_config_version,
        max_tokens=max_tokens,
    )
    normalized_context = [
        {
            "role": str(item.get("role") or ""),
            "content": _normalized_replay_question(item.get("content")),
        }
        for item in prepared.recent_context
    ]
    material = {
        "cache_contract_version": RELEASE_REPLAY_CACHE_KEY_VERSION,
        "normalized_question_hash": _text_hash(
            _normalized_replay_question(prepared.question)
        ),
        "recent_context_hash": _canonical_hash(normalized_context),
        "permission_scope_hash": _permission_scope_hash(
            prepared,
            actor_user_id=actor_user_id,
            actor_is_admin=actor_is_admin,
        ),
        "selected_document_ids": sorted(_clean_id_list(selected_document_ids)),
        "selected_collection_ids": sorted(_clean_id_list(selected_collection_ids)),
        "resolved_scope_lifecycle_fingerprint": (
            _resolved_scope_lifecycle_fingerprint(prepared)
        ),
        "prompt_hash": _text_hash(_prompt_text()),
        "fast_model_config_fingerprint": _canonical_hash(model_material),
        "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
        "retrieval_policy_version": FAST_ANSWER_RETRIEVAL_POLICY_VERSION,
        "citation_policy_version": FAST_ANSWER_CITATION_POLICY_VERSION,
        "release_policy_version": FAST_ANSWER_RELEASE_POLICY_VERSION,
    }
    return _canonical_hash(material), material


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
    residual_relation_facets = select_lexical_residual_relation_facets(effective_query)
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
        query_title_context=True,
        # A single explicit selection identifies the document even when its
        # upload title contains extra metadata. A multi-document search scope
        # does not identify every selected document as a question subject.
        named_doc_ids=selected_docs if len(selected_docs) == 1 else (),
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
        "selected_residual_relation_count": len(residual_relation_facets),
        "residual_relation_hash": hashlib.sha256(
            "\0".join(residual_relation_facets).encode("utf-8")
        ).hexdigest(),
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
        "medical_graph_hit_count": provider.get("medical_graph_hit_count"),
        "lexical_safety_net_count": provider.get("lexical_safety_net_count"),
        "graph_lexical_merged": bool(provider.get("graph_lexical_merged")),
        "merged_candidate_count": provider.get("merged_candidate_count"),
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


def _validate_cached_replay(
    prepared: PreparedFastAnswer,
    payload: dict[str, Any],
    *,
    prompt_hash: str,
    model_config_fingerprint: str,
) -> tuple[str | None, tuple[FastAnswerCandidate, ...], str]:
    if payload.get("prompt_hash") != prompt_hash:
        return None, (), "prompt_fingerprint_mismatch"
    if payload.get("fast_model_config_fingerprint") != model_config_fingerprint:
        return None, (), "model_fingerprint_mismatch"
    if payload.get("citation_policy_version") != FAST_ANSWER_CITATION_POLICY_VERSION:
        return None, (), "citation_policy_mismatch"
    if payload.get("release_policy_version") != FAST_ANSWER_RELEASE_POLICY_VERSION:
        return None, (), "release_policy_mismatch"

    by_identity: dict[str, FastAnswerCandidate] = {}
    duplicate_identities: set[str] = set()
    for item in prepared.candidates:
        identity_hash = _canonical_hash(_stable_evidence_identity(item))
        if identity_hash in by_identity:
            duplicate_identities.add(identity_hash)
        by_identity[identity_hash] = item
    if duplicate_identities:
        return None, (), "current_evidence_identity_ambiguous"

    replay_candidates: list[FastAnswerCandidate] = []
    current_by_display_id: dict[int, FastAnswerCandidate] = {}
    for adopted in payload.get("adopted_evidence") or ():
        display_id = int(adopted.get("display_citation_id") or 0)
        stable_identity = adopted.get("stable_identity")
        current = by_identity.get(_canonical_hash(stable_identity))
        if current is None:
            return None, (), "adopted_evidence_not_current"
        replay_candidates.append(replace(current, citation_id=display_id))
        current_by_display_id[display_id] = current

    final_text = str(payload.get("final_text") or "")
    if _text_hash(final_text) != payload.get("final_text_hash"):
        return None, (), "final_text_hash_mismatch"
    normalizer = CitationStreamNormalizer(replay_candidates)
    normalized_text = normalizer.feed(final_text, final=True)
    if not normalized_text.strip():
        return None, (), "visible_output_empty"
    if normalizer.rejected_ids:
        return None, (), "citation_invalid"
    if normalized_text != final_text:
        return None, (), "citation_normalization_changed"
    if not normalizer.accepted:
        return None, (), "citation_missing"
    adopted_current = tuple(
        current_by_display_id[item.citation_id] for item in normalizer.accepted
    )
    if _adopted_conflict_candidates(prepared, adopted_current):
        return None, (), "source_conflict"
    return final_text, adopted_current, "passed"


def _model_audit_drift(
    audit_call_id: str | None,
    *,
    target: Any,
) -> tuple[bool, str]:
    """Reject caching only when the persisted outbound audit proves drift."""
    audit_id = str(audit_call_id or "").strip()
    if not audit_id:
        return False, "audit_identity_unavailable"
    try:
        with get_conn() as conn:
            row = fetch_one(
                conn,
                """
                SELECT provider_id, model_name, api_base_fingerprint
                  FROM llm_call_audit
                 WHERE audit_call_id=%s
                """,
                (audit_id,),
            )
    except Exception:
        return False, "audit_identity_unavailable"
    if not row:
        return False, "audit_identity_unavailable"
    expected = _fast_model_config_material(
        target,
        model_config_version="audit-only",
        max_tokens=1,
    )
    mismatches = [
        name
        for name, expected_name in (
            ("provider_id", "provider_id"),
            ("model_name", "actual_model_name"),
            ("api_base_fingerprint", "api_base_fingerprint"),
        )
        if str(row.get(name) or "") != str(expected.get(expected_name) or "")
    ]
    if mismatches:
        return True, "audit_mismatch:" + ",".join(mismatches)
    return False, "matched"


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
    bypass_validated_replay: bool = False,
) -> AsyncGenerator[str, None]:
    runtime_settings = get_settings()
    max_output_tokens = int(runtime_settings.kb_fast_max_output_tokens)
    replay_cache_enabled = bool(
        getattr(runtime_settings, "kb_fast_validated_replay_cache_enabled", False)
    )
    model_config_version = str(
        getattr(runtime_settings, "kb_fast_model_config_version", "") or ""
    ).strip()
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
    cache_fingerprint: str | None = None
    cache_material: dict[str, Any] | None = None
    cache_replay_accepted = False
    cache_store_eligible = False
    cache_source_revalidated = False
    target: Any | None = None
    audit_call_id: str | None = None
    prepared.telemetry["first_progress_elapsed_ms"] = first_progress_elapsed_ms
    prepared.telemetry.update(
        {
            "cache_hit": False,
            "cache_lookup_status": "not_checked",
            "cache_key_version": RELEASE_REPLAY_CACHE_KEY_VERSION,
            "cache_fingerprint": None,
            "replay_validation_status": "not_checked",
            "cache_store_status": "not_eligible",
            "cache_bypassed": bool(bypass_validated_replay),
            "replay_lookup_attempted": False,
            "replay_eligible": False,
            "replay_ineligible_reason": "not_evaluated",
            "replay_cache_hit": False,
            "retrieval_error_before_replay": False,
            "fast_model_config_fingerprint": None,
            "model_config_drift": False,
            "model_config_drift_status": "not_checked",
            "max_output_tokens": max_output_tokens,
            "temperature": FAST_ANSWER_TEMPERATURE,
            "top_p": FAST_ANSWER_TOP_P,
            "seed": FAST_ANSWER_SEED,
            "thinking_profile": FAST_ANSWER_THINKING_PROFILE,
        }
    )

    if not prepared.candidates:
        retrieval_failed = (
            prepared.retrieval_bundle.receipt.get("retrieval_status") == "failed"
        )
        status = (
            "retrieval_error"
            if retrieval_failed
            else (
                "source_unavailable"
                if prepared.telemetry.get("non_navigable_candidate_count")
                else "retrieval_empty"
            )
        )
        prepared.telemetry["retrieval_error_before_replay"] = retrieval_failed
        prepared.telemetry["replay_ineligible_reason"] = (
            "retrieval_error_before_replay"
            if retrieval_failed
            else "retrieval_empty_before_replay"
        )
        final_text = FAST_ANSWER_EMPTY_TEXT
    elif answer_mode == "evidence_first":
        prepared.telemetry["replay_ineligible_reason"] = "evidence_first"
        status = "evidence_first"
        deterministic = True
        final_text, adopted = _evidence_first_text(prepared)
    else:
        messages = build_fast_answer_messages(prepared)
        prepared.telemetry["context_chars"] = sum(
            len(message["content"]) for message in messages
        )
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
            model_material = _fast_model_config_material(
                target,
                model_config_version=model_config_version,
                max_tokens=max_output_tokens,
            )
            model_config_fingerprint = _canonical_hash(model_material)
            prepared.telemetry["fast_model_config_fingerprint"] = (
                model_config_fingerprint
            )
            if (
                replay_cache_enabled
                and prepared.revalidate_sources_before_release
                and getattr(target, "resolved", None) is not None
                and str(getattr(target, "registry_mode", "")) == "true"
            ):
                cache_fingerprint, cache_material = build_release_replay_fingerprint(
                    prepared,
                    target,
                    actor_user_id=actor_user_id,
                    actor_is_admin=actor_is_admin,
                    selected_document_ids=selected_docs,
                    selected_collection_ids=selected_collections,
                    model_config_version=model_config_version,
                    max_tokens=max_output_tokens,
                )
                prepared.telemetry["cache_fingerprint"] = cache_fingerprint
                if bypass_validated_replay:
                    prepared.telemetry["cache_lookup_status"] = "bypassed"
                    prepared.telemetry["replay_validation_status"] = "bypassed"
                    prepared.telemetry["replay_ineligible_reason"] = "bypassed"
                else:
                    prepared.telemetry["replay_lookup_attempted"] = True
                    loaded_value, load_status = await load_release_validated_answer(
                        cache_fingerprint
                    )
                    prepared.telemetry["cache_lookup_status"] = load_status
                    prepared.telemetry["replay_validation_status"] = load_status
                    prepared.telemetry["replay_ineligible_reason"] = {
                        "miss": "cache_entry_absent",
                        "unavailable": "redis_unavailable",
                        "invalid_deleted": "cache_entry_invalid",
                    }.get(load_status, load_status)
                    if loaded_value is not None:
                        cached_text, cached_adopted, replay_status = (
                            _validate_cached_replay(
                                prepared,
                                loaded_value,
                                prompt_hash=str(cache_material["prompt_hash"]),
                                model_config_fingerprint=str(
                                    cache_material["fast_model_config_fingerprint"]
                                ),
                            )
                        )
                        prepared.telemetry["replay_validation_status"] = replay_status
                        if cached_text is not None and cached_adopted:
                            sources_current, revalidation_reasons = (
                                _revalidate_candidate_sources(
                                    cached_adopted,
                                    actor_user_id=actor_user_id,
                                    actor_is_admin=actor_is_admin,
                                )
                            )
                            prepared.telemetry["source_revalidation_reasons"] = (
                                revalidation_reasons
                            )
                            if sources_current:
                                final_text = cached_text
                                normalized_text = cached_text
                                adopted = cached_adopted
                                terminal_stop_reason = "stop"
                                cache_replay_accepted = True
                                cache_source_revalidated = True
                                prepared.telemetry["cache_hit"] = True
                                prepared.telemetry["replay_cache_hit"] = True
                                prepared.telemetry["replay_eligible"] = True
                                prepared.telemetry["replay_ineligible_reason"] = None
                                prepared.telemetry["replay_validation_status"] = "passed"
                            else:
                                prepared.telemetry["replay_validation_status"] = (
                                    "source_revalidation_failed"
                                )
                                prepared.telemetry["replay_ineligible_reason"] = (
                                    "source_revalidation_failed"
                                )
                                await delete_release_validated_answer(cache_fingerprint)
                        else:
                            prepared.telemetry["replay_ineligible_reason"] = replay_status
                            await delete_release_validated_answer(cache_fingerprint)
            elif replay_cache_enabled and (
                getattr(target, "resolved", None) is None
                or str(getattr(target, "registry_mode", "")) != "true"
            ):
                prepared.telemetry["cache_lookup_status"] = (
                    "model_identity_unresolved"
                )
                prepared.telemetry["replay_validation_status"] = (
                    "model_identity_unresolved"
                )
                prepared.telemetry["replay_ineligible_reason"] = (
                    "model_identity_unresolved"
                )
            elif replay_cache_enabled:
                prepared.telemetry["cache_lookup_status"] = (
                    "source_revalidation_unavailable"
                )
                prepared.telemetry["replay_ineligible_reason"] = (
                    "source_revalidation_unavailable"
                )
            else:
                prepared.telemetry["cache_lookup_status"] = "disabled"
                prepared.telemetry["replay_validation_status"] = "disabled"
                prepared.telemetry["replay_ineligible_reason"] = "cache_disabled"

            if cache_replay_accepted:
                yield _progress_part("validating")
                release_validation_started = time.monotonic()
            else:
                yield _progress_part("generating")
                prepared.telemetry["model_invocation_count"] = 1
                generation_started = time.monotonic()
                model_failed = False
                async for event in stream_chat_completion_to_target(
                    target,
                    messages=messages,
                    temperature=FAST_ANSWER_TEMPERATURE,
                    max_tokens=max_output_tokens,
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
                        terminal_stop_reason = (
                            str(receipt.get("stop_reason") or "") or None
                        )
                        terminal_error_code = (
                            str(receipt.get("error_code") or "") or None
                        )
                        audit_call_id = str(receipt.get("audit_call_id") or "") or None
                        model_failed = terminal_stop_reason == "error"
                model_completed_monotonic = time.monotonic()
                prepared.telemetry["model_completed_at"] = _utc_now()
                drift, drift_status = _model_audit_drift(
                    audit_call_id,
                    target=target,
                )
                prepared.telemetry["model_config_drift"] = drift
                prepared.telemetry["model_config_drift_status"] = drift_status
                yield _progress_part("validating")
                release_validation_started = time.monotonic()
                normalizer = CitationStreamNormalizer(prepared.candidates)
                normalized_text = normalizer.feed(raw_model_text, final=True)
                prepared.telemetry["rejected_citation_ids"] = list(
                    normalizer.rejected_ids
                )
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
                    conflict_candidates = _adopted_conflict_candidates(
                        prepared, adopted
                    )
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
                        cache_store_eligible = True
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

    if (
        adopted
        and prepared.revalidate_sources_before_release
        and not cache_source_revalidated
    ):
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
        else:
            cache_source_revalidated = True
    if release_validation_started is not None:
        prepared.telemetry["validation_elapsed_ms"] = round(
            (time.monotonic() - release_validation_started) * 1000,
            1,
        )

    if (
        cache_store_eligible
        and cache_fingerprint
        and cache_material is not None
        and target is not None
        and status == "succeeded"
        and terminal_stop_reason == "stop"
        and final_text.strip()
        and adopted
        and not prepared.telemetry.get("rejected_citation_ids")
        and not _adopted_conflict_candidates(prepared, adopted)
        and cache_source_revalidated
        and not prepared.telemetry.get("model_config_drift")
        and fallback_reason is None
    ):
        created_at = datetime.now(timezone.utc)
        expires_at = created_at + timedelta(
            seconds=int(
                getattr(
                    runtime_settings,
                    "kb_fast_validated_replay_cache_ttl_seconds",
                    86400,
                )
            )
        )
        cache_value = {
            "schema_version": RELEASE_REPLAY_CACHE_VALUE_VERSION,
            "fingerprint": cache_fingerprint,
            "final_text": final_text,
            "final_text_hash": _text_hash(final_text),
            "adopted_evidence": [
                {
                    "display_citation_id": display_id,
                    "stable_identity": _stable_evidence_identity(item),
                }
                for display_id, item in enumerate(adopted, start=1)
            ],
            "prompt_hash": str(cache_material["prompt_hash"]),
            "fast_model_config_fingerprint": str(
                cache_material["fast_model_config_fingerprint"]
            ),
            "citation_policy_version": FAST_ANSWER_CITATION_POLICY_VERSION,
            "release_policy_version": FAST_ANSWER_RELEASE_POLICY_VERSION,
            "created_at": created_at.isoformat(timespec="microseconds").replace(
                "+00:00", "Z"
            ),
            "expires_at": expires_at.isoformat(timespec="microseconds").replace(
                "+00:00", "Z"
            ),
        }
        prepared.telemetry["cache_store_status"] = (
            "stored"
            if await store_release_validated_answer(
                cache_fingerprint,
                cache_value,
            )
            else "unavailable"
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
