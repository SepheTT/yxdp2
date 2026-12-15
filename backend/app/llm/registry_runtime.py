from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx
from app.llm.usage import cached_prompt_tokens
from app.llm.chat_messages import normalize_chat_messages

from app.llm.provider_quota import (ProviderQuotaExhausted, guarded_post, audit_error_kind, audit_error_text)

from app.core.config import Settings, get_settings
from app.core.database import get_conn
from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed
from app.llm.client import (
    DETERMINISTIC_SEED,
    DETERMINISTIC_TEMPERATURE,
    DETERMINISTIC_TOP_P,
    _chat_completions_url,
)
from app.llm.request_options import apply_llm_request_options, qwen36_thinking_metadata
from app.services.llm_registry_service import (
    AUDIT_FATAL_SOURCE_KINDS,
    GENERAL_CAPABILITY_AUTHORING_ROUTE,
    REGISTRY_AUDIT_REQUIRED_SOURCE_KINDS,
    REGISTRY_FAIL_CLOSED_SOURCE_KINDS,
    AuditWriteFailed,
    ProviderNotConfigured,
    ProviderResolverNotInitialized,
    ProviderTemporaryKeyCannotDecrypt,
    ResolvedProvider,
    effective_model_registry_mode,
    infer_source_context,
    old_effective_config,
    record_llm_call_with_policy,
    record_shadow_diff,
    resolve_provider_for_exact_task_route,
    resolve_provider_for_model_name,
    resolve_provider_for_task,
)
from app.services.system_settings_service import get_effective_qwen36_thinking_mode

logger = logging.getLogger(__name__)
_CHART_QC_INPATIENT_V2 = "chart_qc_inpatient_v2"

# Reasoning field names confirmed by a controlled, content-free provider probe
# (2026-07-26: deepseek-v4-flash and qwen3.6-27b both return
# `choices[0].message.reasoning_content` as a string). Only a confirmed key may
# enable the `reasoning_only` empty-response class; an unconfirmed empty
# response must stay unclassified rather than guessed into that class.
CONFIRMED_REASONING_FIELDS: tuple[str, ...] = ("reasoning_content",)
_VISIBLE_OUTPUT_RECOVERY_FLOOR = 256
_VISIBLE_OUTPUT_RECOVERY_CAP = 8192


def _write_evaluation_capture(
    *, logical_call_id: str, attempt: int, request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None = None, error: BaseException | None = None,
    structured_validation: dict[str, Any] | None = None,
) -> None:
    """Persist an opt-in, credential-free evaluation transport observation."""

    root = os.environ.get("LLM_EVALUATION_CAPTURE_DIR", "").strip()
    if not root:
        return
    safe_id = "".join(ch for ch in logical_call_id if ch.isalnum() or ch in "-_")
    if not safe_id:
        return
    directory = Path(root).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{safe_id}-attempt-{attempt:02d}.json"
    temporary = path.with_suffix(".json.tmp")
    value = {
        "schema_version": "llm-evaluation-capture/v1",
        "capture_point": "registry transport payload and decoded response; not raw provider HTTP bytes",
        "logical_call_id": logical_call_id,
        "attempt": attempt,
        "request": request_payload,
        "response": response_payload,
        "error": None if error is None else {"type": type(error).__name__, "message": str(error)},
    }
    if structured_validation is not None:
        value["structured_validation"] = structured_validation
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


class LLMProviderResponseError(RuntimeError):
    """Provider returned HTTP 200-ish data that is not a usable chat completion."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        provider_status_code: int | None = None,
        response_preview: str | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.provider_status_code = provider_status_code
        self.response_preview = response_preview
        self.retryable = retryable


def _provider_status_code(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    candidates = [data.get("status_code")]
    base_resp = data.get("base_resp")
    if isinstance(base_resp, dict):
        candidates.append(base_resp.get("status_code"))
    for candidate in candidates:
        try:
            return int(candidate)
        except (TypeError, ValueError):
            continue
    return None


def _response_preview(data: Any) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True)[:500]
    except Exception:
        return str(data)[:500]


def _http_response_body_preview(response: httpx.Response | None) -> str:
    if response is None:
        return ""
    try:
        text = response.text
    except Exception:
        try:
            text = response.content.decode("utf-8", errors="replace")
        except Exception:
            return ""
    return " ".join(str(text or "").split())[:300]


def _audit_error_text(error):
    return audit_error_text(error)


def _validate_chat_completion_response(data: Any) -> None:
    provider_code = _provider_status_code(data)
    if provider_code == 1008:
        raise LLMProviderResponseError(
            "llm_provider_insufficient_balance",
            "LLM provider returned insufficient balance (base_resp.status_code=1008).",
            provider_status_code=provider_code,
            response_preview=_response_preview(data),
            retryable=False,
        )
    if not isinstance(data, dict):
        raise LLMProviderResponseError(
            "llm_provider_invalid_response",
            "LLM provider response is not a JSON object.",
            response_preview=_response_preview(data),
            retryable=False,
        )
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMProviderResponseError(
            "llm_provider_missing_choices",
            "LLM provider response is missing a non-empty choices array.",
            provider_status_code=provider_code,
            response_preview=_response_preview(data),
            retryable=False,
        )


@dataclass(frozen=True)
class ChatCompletionTarget:
    settings: Settings
    task_name: str
    source_context: dict[str, Any]
    model_name: str
    api_base: str
    api_key: str
    registry_mode: str
    qwen36_thinking_mode: str = "provider_default"
    qwen36_thinking_source: str = "default"
    resolved: Optional[ResolvedProvider] = None
    exact_route: bool = False

    def __post_init__(self) -> None:
        # Final outbound target. Every branch above (registry false, shadow,
        # true-with-fallback, explicit model_override) converges here, so this
        # is the only place the ban cannot be routed around.
        assert_model_allowed(self.model_name, where=f"chat completion target (task={self.task_name!r})")
        assert_api_base_allowed(self.api_base, where=f"chat completion target (task={self.task_name!r})")

    @property
    def url(self) -> str:
        return _chat_completions_url(self.api_base)


@dataclass(frozen=True)
class ChatCompletionReceipt:
    logical_call_id: str
    request_hash: str
    audit_call_id: str
    assistant_content: str
    provider_id: str
    provider_name: str
    model_id: str
    model_alias: str
    model_name: str
    config_version: int
    task_name: str
    retry_index: int
    elapsed_ms: int
    usage: dict[str, Any]


def new_logical_call_id() -> str:
    return f"llml_{uuid.uuid4().hex}"


def request_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _context_requests_chart_qc_v2_determinism(source_context: dict[str, Any] | None) -> bool:
    context = source_context if isinstance(source_context, dict) else {}
    candidates: list[Any] = [
        context,
        context.get("facts_contract"),
        context.get("method_bundle"),
        context.get("authoring_bundle"),
        context.get("runtime_context"),
    ]
    runtime_context = context.get("runtime_context")
    if isinstance(runtime_context, dict):
        candidates.extend(
            [
                runtime_context.get("facts_contract"),
                runtime_context.get("method_bundle"),
                runtime_context.get("authoring_bundle"),
            ]
        )
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("facts_contract_id") == _CHART_QC_INPATIENT_V2:
            return True
    return False


def resolve_chat_completion_target(
    *,
    task_name: str,
    model_override: str | None = None,
    source_context: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> ChatCompletionTarget:
    settings = settings or get_settings()
    source = source_context or infer_source_context({})
    registry_mode = getattr(settings, "model_registry_enabled", "false")
    resolved: ResolvedProvider | None = None
    explicit_model_override = str(model_override or "").strip()
    model_name = explicit_model_override or settings.llm_model_name
    api_base = settings.llm_api_base
    api_key = settings.llm_api_key
    qwen36_thinking_mode = "provider_default"
    qwen36_thinking_source = "default"
    qwen36_thinking_loaded = False

    if registry_mode in {"shadow", "true"}:
        try:
            with get_conn() as conn:
                registry_mode = effective_model_registry_mode(conn, settings)
                qwen36_thinking_mode, qwen36_thinking_source = get_effective_qwen36_thinking_mode(
                    conn,
                    settings=settings,
                    task_name=task_name,
                )
                qwen36_thinking_loaded = True
                if registry_mode not in {"shadow", "true"}:
                    raise ProviderResolverNotInitialized("registry_forced_disabled")
                if registry_mode == "true" and explicit_model_override and source.get("source_kind") not in {"review_run", "qc_run"}:
                    resolved = resolve_provider_for_model_name(
                        conn,
                        model_name=explicit_model_override,
                        task_name=task_name,
                        capability="chat",
                    )
                else:
                    resolved = resolve_provider_for_task(
                        conn,
                        task_name=task_name,
                        capability="chat",
                        source_context=source,
                    )
                if registry_mode == "shadow":
                    record_shadow_diff(
                        conn,
                        task_name=task_name,
                        capability="chat",
                        old=old_effective_config(settings, task_name=task_name, model_override=model_override),
                        new=resolved,
                        error=None,
                        source=source,
                    )
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            if registry_mode == "shadow":
                with get_conn() as conn:
                    record_shadow_diff(
                        conn,
                        task_name=task_name,
                        capability="chat",
                        old=old_effective_config(settings, task_name=task_name, model_override=model_override),
                        new=None,
                        error=exc,
                        source=source,
                    )
                    conn.commit()
            elif registry_mode == "true":
                if source.get("source_kind") in REGISTRY_FAIL_CLOSED_SOURCE_KINDS:
                    raise
                if isinstance(exc, (ProviderNotConfigured, ProviderResolverNotInitialized)):
                    logger.warning(
                        "registry true non-clinical resolution unavailable; falling back to settings task=%s source_kind=%s error=%s",
                        task_name,
                        source.get("source_kind"),
                        exc,
                    )
                elif isinstance(exc, ProviderTemporaryKeyCannotDecrypt):
                    raise
                else:
                    raise

    if registry_mode == "true" and resolved is not None:
        model_name = resolved.model_name
        api_base = resolved.api_base
        api_key = resolved.api_key

    if not qwen36_thinking_loaded:
        qwen36_thinking_mode, qwen36_thinking_source = get_effective_qwen36_thinking_mode(
            settings=settings, task_name=task_name,
        )

    return ChatCompletionTarget(
        settings=settings,
        task_name=task_name,
        source_context=source,
        model_name=model_name,
        api_base=api_base,
        api_key=api_key,
        registry_mode=registry_mode,
        qwen36_thinking_mode=qwen36_thinking_mode,
        qwen36_thinking_source=qwen36_thinking_source,
        resolved=resolved if registry_mode == "true" else None,
    )


def resolve_exact_chat_completion_target(
    *,
    task_name: str,
    source_context: dict[str, Any],
    settings: Settings | None = None,
) -> ChatCompletionTarget:
    """Resolve one qualified Registry route with no model override or fallback."""

    from app.services.default_agent_model_governance import (
        DEFAULT_AGENT_TASK,
        route_is_qualified as default_agent_route_is_qualified,
    )
    from app.services.authoring_model_governance import (
        route_is_available as authoring_route_is_available,
    )

    settings = settings or get_settings()
    if getattr(settings, "model_registry_enabled", "false") != "true":
        raise ProviderResolverNotInitialized("agent_runtime_registry_true_required")
    with get_conn() as conn:
        if effective_model_registry_mode(conn, settings) != "true":
            raise ProviderResolverNotInitialized("agent_runtime_registry_true_required")
        resolved = resolve_provider_for_exact_task_route(
            conn,
            task_name=task_name,
            capability="chat",
        )
        if task_name == DEFAULT_AGENT_TASK:
            qualified = default_agent_route_is_qualified(conn, resolved)
            unqualified_error = "agent_default_model_unqualified"
        elif task_name == GENERAL_CAPABILITY_AUTHORING_ROUTE:
            qualified = authoring_route_is_available(conn, resolved)
            unqualified_error = "route_unavailable"
        else:
            raise ProviderNotConfigured("exact_route_qualification_policy_missing")
        if not qualified:
            raise ProviderNotConfigured(unqualified_error)
        qwen36_thinking_mode, qwen36_thinking_source = get_effective_qwen36_thinking_mode(
            conn,
            settings=settings,
            task_name=task_name,
        )
        conn.commit()
    return ChatCompletionTarget(
        settings=settings,
        task_name=task_name,
        source_context=dict(source_context),
        model_name=resolved.model_name,
        api_base=resolved.api_base,
        api_key=resolved.api_key,
        registry_mode="true",
        qwen36_thinking_mode=qwen36_thinking_mode,
        qwen36_thinking_source=qwen36_thinking_source,
        resolved=resolved,
        exact_route=True,
    )


def record_chat_completion_attempt(
    target: ChatCompletionTarget,
    *,
    logical_call_id: str,
    retry_index: int,
    request_hash_value: str,
    status_code: int | None,
    elapsed_ms: int,
    usage: dict[str, Any] | None = None,
    error: Exception | None = None,
    generation_params: dict[str, Any] | None = None,
    llm_seed_support: str | None = None,
) -> str | None:
    should_record_legacy_chart_qc = _should_record_legacy_chart_qc_audit(target)
    if (target.registry_mode != "true" or target.resolved is None) and not should_record_legacy_chart_qc:
        if str(target.source_context.get("source_kind") or "") in REGISTRY_AUDIT_REQUIRED_SOURCE_KINDS:
            raise AuditWriteFailed("strict llm target was not registry-resolved")
        return
    source = target.source_context
    resolved = target.resolved
    source_kind = str(source.get("source_kind") or "unknown")
    audit_generation_params = dict(generation_params or {})
    capacity = audit_generation_params.get('runtime_capacity') or {}
    measurement = capacity.get('input_estimate')
    actual = (usage or {}).get('prompt_tokens')
    if measurement and type(actual) is int:
        audit_generation_params['runtime_capacity'] = {**capacity, 'input_estimate': {
            **measurement, 'actual_prompt_tokens': actual,
            'estimate_minus_actual': measurement['estimated_prompt_tokens'] - actual}}
    cache_reported = cached_prompt_tokens(usage) is not None
    audit_generation_params['prompt_cache_reported'] = cache_reported
    audit_generation_params['cumulative_input_measurement'] = (
        'actual' if cache_reported and type((usage or {}).get('prompt_tokens')) is int else 'estimated')
    audit_metadata = _audit_metadata_from_source_context(source)
    if audit_metadata:
        audit_generation_params["audit_metadata"] = audit_metadata
    try:
        with get_conn() as conn:
            audit_call_id = record_llm_call_with_policy(
                conn,
                source_kind=source_kind,
                original_error=error,
                logical_call_id=logical_call_id,
                retry_index=retry_index,
                source_id=source.get("source_id") or source.get("run_id") or source.get("qc_run_id"),
                user_id=source.get("user_id"),
                run_id=source.get("run_id"),
                qc_run_id=source.get("qc_run_id"),
                task_name=target.task_name,
                capability=resolved.capability if resolved is not None else "chat",
                provider_id=resolved.provider_id if resolved is not None else "legacy",
                provider_name=resolved.provider_name if resolved is not None else "legacy",
                api_base_fingerprint=resolved.api_base_fingerprint if resolved is not None else None,
                api_base_raw=target.api_base,
                model_id=resolved.model_id if resolved is not None else target.model_name,
                model_alias=resolved.model_alias if resolved is not None else target.model_name,
                model_name=target.model_name,
                config_version=resolved.config_version if resolved is not None else source.get("config_version"),
                task_routing_version=source.get("task_routing_version"),
                request_hash=request_hash_value,
                generation_params=audit_generation_params,
                llm_seed_support=llm_seed_support,
                status_code=status_code,
                elapsed_ms=elapsed_ms,
                prompt_tokens=(usage or {}).get("prompt_tokens"),
                cached_prompt_tokens=cached_prompt_tokens(usage),
                completion_tokens=(usage or {}).get("completion_tokens"),
                error_kind=audit_error_kind(error),
                error_text=_audit_error_text(error),
            )
            conn.commit()
            return audit_call_id
    except AuditWriteFailed:
        raise
    except Exception as exc:  # noqa: BLE001
        if source_kind in AUDIT_FATAL_SOURCE_KINDS:
            raise AuditWriteFailed("clinical llm audit write failed", original_error=error) from exc
    return None


def _should_record_legacy_chart_qc_audit(target: ChatCompletionTarget) -> bool:
    if target.registry_mode == "true" and target.resolved is not None:
        return False
    if target.task_name not in {"run_reasoning_units", "extract_segment_facts"}:
        return False
    source = target.source_context or {}
    markers = (
        source.get("capability_type"),
        source.get("current_capability_type"),
        source.get("review_type"),
        source.get("facts_contract_id"),
    )
    return any("chart_qc" in str(value or "").lower() for value in markers)


def _audit_metadata_from_source_context(source: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for key in (
        "capability_type",
        "current_capability_type",
        "review_type",
        "unit_id",
        "unit_name",
        "stage",
        "batch_id",
        "checkpoint_ids",
        "segment_index",
        "retry_attempt",
        "retry_reason",
        "retry_of_segment_index",
        "retry_of_batch_id",
        "facts_contract_id",
    ):
        value = source.get(key)
        if value not in (None, "", []):
            metadata[key] = value
    return metadata


def post_chat_completion(
    *,
    task_name: str,
    messages: list[dict[str, Any]],
    model_override: str | None = None,
    source_context: dict[str, Any] | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    max_attempts: int | None = None,
) -> dict[str, Any]:
    target = resolve_chat_completion_target(
        task_name=task_name,
        model_override=model_override,
        source_context=source_context,
    )
    deterministic = _context_requests_chart_qc_v2_determinism(target.source_context)
    return post_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
        extra_payload=extra_payload,
        timeout=timeout,
        deterministic=deterministic,
        max_attempts=max_attempts,
    )


def post_chat_completion_with_receipt(
    *,
    task_name: str,
    messages: list[dict[str, Any]],
    model_override: str | None = None,
    source_context: dict[str, Any] | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    max_attempts: int | None = None,
) -> tuple[dict[str, Any], ChatCompletionReceipt]:
    target = resolve_chat_completion_target(
        task_name=task_name,
        model_override=model_override,
        source_context=source_context,
    )
    if target.registry_mode != "true" or target.resolved is None:
        raise ProviderResolverNotInitialized("document_distillation_registry_target_required")
    data, receipt = _post_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
        extra_payload=extra_payload,
        timeout=timeout,
        deterministic=False,
        max_attempts=max_attempts,
        apply_request_options=True,
        include_receipt=True,
    )
    if receipt is None:
        raise AuditWriteFailed("document distillation audit receipt missing")
    return data, receipt


def post_chat_completion_to_target_with_receipt(
    target: ChatCompletionTarget,
    *,
    messages: list[dict[str, Any]],
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    max_attempts: int | None = None,
    apply_request_options: bool = True,
) -> tuple[dict[str, Any], ChatCompletionReceipt]:
    if target.registry_mode != "true" or target.resolved is None:
        raise ProviderResolverNotInitialized("document_distillation_registry_target_required")
    data, receipt = _post_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
        extra_payload=extra_payload,
        timeout=timeout,
        deterministic=False,
        max_attempts=max_attempts,
        apply_request_options=apply_request_options,
        include_receipt=True,
    )
    if receipt is None:
        raise AuditWriteFailed("document distillation audit receipt missing")
    return data, receipt


def post_chat_completion_to_target(
    target: ChatCompletionTarget,
    *,
    messages: list[dict[str, Any]],
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    deterministic: bool = False,
    max_attempts: int | None = None,
    apply_request_options: bool = True,
    deadline: float | None = None,
    check_wait: Callable[[], None] | None = None,
) -> dict[str, Any]:
    data, _receipt = _post_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
        extra_payload=extra_payload,
        timeout=timeout,
        deterministic=deterministic,
        max_attempts=max_attempts,
        apply_request_options=apply_request_options,
        include_receipt=False,
        deadline=deadline,
        check_wait=check_wait,
    )
    return data


def _post_chat_completion_to_target(
    target: ChatCompletionTarget,
    *,
    messages: list[dict[str, Any]],
    temperature: float | None = None,
    max_tokens: int | None = None,
    response_format: dict[str, Any] | None = None,
    extra_payload: dict[str, Any] | None = None,
    timeout: float | None = None,
    deterministic: bool = False,
    max_attempts: int | None = None,
    apply_request_options: bool,
    include_receipt: bool,
    deadline: float | None = None,
    check_wait: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], ChatCompletionReceipt | None]:
    payload: dict[str, Any] = {
        "model": target.model_name,
        "messages": messages,
        "temperature": temperature if temperature is not None else target.settings.llm_temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if response_format is not None:
        payload["response_format"] = response_format
    if extra_payload:
        payload.update(extra_payload)
    payload['messages'] = normalize_chat_messages(payload['messages'])
    if deterministic:
        payload["temperature"] = DETERMINISTIC_TEMPERATURE
        payload["top_p"] = DETERMINISTIC_TOP_P
        payload["seed"] = DETERMINISTIC_SEED
    if apply_request_options:
        apply_llm_request_options(
            payload,
            model_name=target.model_name,
            qwen36_thinking_mode=target.qwen36_thinking_mode,
            reasoning_split=target.settings.llm_reasoning_split,
            legacy_enable_thinking=getattr(target.settings, "llm_enable_thinking", False),
        )

    from app.services.runtime_limits import admit_target_payload
    capacity = admit_target_payload(target, payload)
    generation_params = {
        "runtime_capacity": capacity,
        "temperature": payload.get("temperature"),
        "top_p": payload.get("top_p"),
        "seed": payload.get("seed"),
        "deterministic": bool(deterministic),
        "request_options_owner": "shared" if apply_request_options else "caller",
        "enable_thinking": payload.get("enable_thinking"),
        "preserve_thinking": payload.get("preserve_thinking"),
        "chat_template_kwargs": payload.get("chat_template_kwargs"),
        **qwen36_thinking_metadata(
            model_name=target.model_name,
            qwen36_thinking_mode=target.qwen36_thinking_mode,
            qwen36_thinking_source=target.qwen36_thinking_source,
        ),
    }
    llm_seed_support = "unknown" if deterministic else "not_requested"

    logical_call_id = new_logical_call_id()
    req_hash = request_hash(payload)
    # max_attempts lets a caller disable retries (verifier passes 1) so a per-call
    # timeout is a real wall-clock bound; default preserves the settings retry count.
    attempts = max(1, max_attempts if max_attempts is not None else target.settings.llm_retry_attempts + 1)
    last_error: Exception | None = None

    # connect is clamped to the read timeout so a small budgeted timeout (verifier)
    # can't be blown by the otherwise-fixed 10s connect phase.
    _read_timeout = timeout or target.settings.llm_timeout_seconds
    with httpx.Client(timeout=httpx.Timeout(_read_timeout, connect=min(10.0, _read_timeout))) as client:
        for attempt in range(attempts):
            from app.services.runtime_limits import (
                reserve_pool, record_pool_usage, reserve_workspace_trial_attempt, settle_workspace_trial_attempt,
            )
            from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
            loop = ACTIVE_TOOL_LOOP_BUDGET.get()
            loop_reserved = loop.reserve_attempt(payload) if loop else None
            pool_reservation = reserve_pool(target, payload, tokens=loop_reserved if loop else
                capacity['input_estimate']['estimated_prompt_tokens'])
            started = time.monotonic()
            caller_deadlines = [deadline] if deadline is not None else []
            if timeout:
                caller_deadlines.append(started + timeout)
            if loop:
                caller_deadlines.append(started + loop.remaining() - (0 if loop.finalizing else loop.reserve_seconds))
            status_code: int | None = None
            usage: dict[str, Any] = {}
            _write_evaluation_capture(
                logical_call_id=logical_call_id,
                attempt=attempt,
                request_payload={
                    "task_name": target.task_name,
                    "model_name": target.model_name,
                    "api_base": target.api_base,
                    "payload": payload,
                },
            )
            workspace_reservation = reserve_workspace_trial_attempt(target, payload, f'{logical_call_id}:{attempt}')
            try:
                resp = guarded_post(client,
                    target.url, settings=target.settings, resolved=target.resolved, api_base=target.api_base,
                    deadline=min(caller_deadlines, default=None), check_wait=check_wait,
                    json=payload,
                    headers={"Authorization": f"Bearer {target.api_key}"} if target.api_key else {},
                )
                status_code = getattr(resp, "status_code", None)
                resp.raise_for_status()
                data = resp.json()
                _validate_chat_completion_response(data)
                _write_evaluation_capture(
                    logical_call_id=logical_call_id,
                    attempt=attempt,
                    request_payload={
                        "task_name": target.task_name,
                        "model_name": target.model_name,
                        "api_base": target.api_base,
                        "payload": payload,
                    },
                    response_payload=data,
                )
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                settle_workspace_trial_attempt(workspace_reservation, usage)
                record_pool_usage(pool_reservation, usage)
                if loop:
                    loop.record_usage(loop_reserved, usage)
                elapsed_ms = int((time.monotonic() - started) * 1000)
                # Response-shape evidence is captured before the caller sanitizes
                # anything, so an empty answer can still be classified later.
                audit_call_id = record_chat_completion_attempt(
                    target,
                    logical_call_id=logical_call_id,
                    retry_index=attempt,
                    request_hash_value=req_hash,
                    status_code=status_code,
                    elapsed_ms=elapsed_ms,
                    usage=usage,
                    error=None,
                    generation_params={
                        **generation_params,
                        **describe_chat_completion_response(
                            data,
                            requested_max_tokens=max_tokens,
                        ),
                    },
                    llm_seed_support=llm_seed_support,
                )
                receipt: ChatCompletionReceipt | None = None
                if include_receipt:
                    resolved = target.resolved
                    if resolved is None or not audit_call_id:
                        raise AuditWriteFailed("document distillation audit receipt missing")
                    receipt = ChatCompletionReceipt(
                        logical_call_id=logical_call_id,
                        request_hash=req_hash,
                        audit_call_id=audit_call_id,
                        assistant_content=_assistant_content(data),
                        provider_id=resolved.provider_id,
                        provider_name=resolved.provider_name,
                        model_id=resolved.model_id,
                        model_alias=resolved.model_alias,
                        model_name=target.model_name,
                        config_version=resolved.config_version,
                        task_name=target.task_name,
                        retry_index=attempt,
                        elapsed_ms=elapsed_ms,
                        usage=dict(usage),
                    )
                return data, receipt
            except ProviderQuotaExhausted as exc:
                record_chat_completion_attempt(
                    target, logical_call_id=logical_call_id, retry_index=attempt,
                    request_hash_value=req_hash, status_code=exc.status_code,
                    elapsed_ms=int((time.monotonic()-started)*1000), usage=usage,
                    error=exc, generation_params=generation_params, llm_seed_support=llm_seed_support,
                )
                raise
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                last_error = exc
                _write_evaluation_capture(
                    logical_call_id=logical_call_id,
                    attempt=attempt,
                    request_payload={
                        "task_name": target.task_name,
                        "model_name": target.model_name,
                        "api_base": target.api_base,
                        "payload": payload,
                    },
                    error=exc,
                )
                record_chat_completion_attempt(
                    target,
                    logical_call_id=logical_call_id,
                    retry_index=attempt,
                    request_hash_value=req_hash,
                    status_code=status_code,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    usage=usage,
                    error=exc,
                    generation_params=generation_params,
                    llm_seed_support=llm_seed_support,
                )
                if status_code < 500 or attempt >= attempts - 1:
                    raise
                time.sleep(min(max(0.2, target.settings.llm_retry_backoff_seconds) * float(attempt + 1), 4.0))
            except LLMProviderResponseError as exc:
                last_error = exc
                _write_evaluation_capture(
                    logical_call_id=logical_call_id,
                    attempt=attempt,
                    request_payload={
                        "task_name": target.task_name,
                        "model_name": target.model_name,
                        "api_base": target.api_base,
                        "payload": payload,
                    },
                    error=exc,
                )
                record_chat_completion_attempt(
                    target,
                    logical_call_id=logical_call_id,
                    retry_index=attempt,
                    request_hash_value=req_hash,
                    status_code=status_code,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    usage=usage,
                    error=exc,
                    generation_params=generation_params,
                    llm_seed_support=llm_seed_support,
                )
                if not exc.retryable or attempt >= attempts - 1:
                    raise
                time.sleep(min(max(0.2, target.settings.llm_retry_backoff_seconds) * float(attempt + 1), 4.0))
            except AuditWriteFailed:
                raise
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, AuditWriteFailed):
                    raise
                last_error = exc
                _write_evaluation_capture(
                    logical_call_id=logical_call_id,
                    attempt=attempt,
                    request_payload={
                        "task_name": target.task_name,
                        "model_name": target.model_name,
                        "api_base": target.api_base,
                        "payload": payload,
                    },
                    error=exc,
                )
                record_chat_completion_attempt(
                    target,
                    logical_call_id=logical_call_id,
                    retry_index=attempt,
                    request_hash_value=req_hash,
                    status_code=status_code,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    usage=usage,
                    error=exc,
                    generation_params=generation_params,
                    llm_seed_support=llm_seed_support,
                )
                if attempt >= attempts - 1:
                    raise
                time.sleep(min(max(0.2, target.settings.llm_retry_backoff_seconds) * float(attempt + 1), 4.0))
    if last_error is not None:
        raise last_error
    raise RuntimeError("chat_completion_no_response")


def _content_text_length(content: Any) -> tuple[bool, int]:
    """Return (parseable, length) for a chat-completion message content value."""
    if content is None:
        return True, 0
    if isinstance(content, str):
        return True, len(content)
    if isinstance(content, list):
        total = 0
        for part in content:
            if not isinstance(part, dict):
                return False, 0
            total += len(str(part.get("text") or ""))
        return True, total
    return False, 0


def describe_chat_completion_response(
    data: Any,
    *,
    requested_max_tokens: int | None = None,
) -> dict[str, Any]:
    """Content-free provider metadata for audit and empty-response classification.

    Records only presence flags, lengths, finish reason and the confirmed
    reasoning key name. Never returns raw content or raw reasoning text.
    """

    metadata: dict[str, Any] = {
        "finish_reason": None,
        "requested_max_tokens": requested_max_tokens,
        "response_schema_valid": False,
        "raw_content_present": False,
        "raw_content_length": 0,
        "reasoning_present": False,
        "reasoning_length": 0,
        "reasoning_field": None,
        "tool_calls_present": False,
    }
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return metadata
    choice = choices[0]
    finish_reason = choice.get("finish_reason")
    metadata["finish_reason"] = str(finish_reason) if finish_reason is not None else None
    message = choice.get("message")
    if not isinstance(message, dict):
        return metadata
    parseable, content_length = _content_text_length(message.get("content"))
    if not parseable:
        return metadata
    metadata["response_schema_valid"] = True
    metadata["raw_content_present"] = content_length > 0
    metadata["raw_content_length"] = content_length
    for field_name in CONFIRMED_REASONING_FIELDS:
        value = message.get(field_name)
        if isinstance(value, str) and value:
            metadata["reasoning_present"] = True
            metadata["reasoning_length"] = len(value)
            metadata["reasoning_field"] = field_name
            break
    tool_calls = message.get("tool_calls")
    metadata["tool_calls_present"] = bool(isinstance(tool_calls, list) and tool_calls)
    return metadata


def next_visible_output_recovery_budget(
    *,
    requested_max_tokens: int | None,
    finish_reason: str | None,
    raw_content_present: bool,
    reasoning_present: bool,
    tool_calls_present: bool,
    response_schema_valid: bool = True,
    floor: int = _VISIBLE_OUTPUT_RECOVERY_FLOOR,
    cap: int = _VISIBLE_OUTPUT_RECOVERY_CAP,
) -> int | None:
    """Return one larger budget when the provider proved visible output was starved.

    This is deliberately response-driven rather than model-name-driven. Any
    OpenAI-compatible model can recover when it either hits ``finish_reason=length``
    or returns confirmed reasoning without user-visible content. Tool calls are
    excluded because their completion contract is owned by the tool runtime.
    """

    if not response_schema_valid or tool_calls_present:
        return None
    truncated = str(finish_reason or "").strip().lower() == "length"
    reasoning_only = reasoning_present and not raw_content_present
    if not truncated and not reasoning_only:
        return None
    try:
        current = int(requested_max_tokens or 0)
    except (TypeError, ValueError):
        current = 0
    safe_floor = max(1, int(floor))
    safe_cap = max(safe_floor, int(cap))
    if current >= safe_cap:
        return None
    return min(safe_cap, max(safe_floor, max(1, current) * 2))


def visible_output_recovery_budget_from_response(
    data: Any,
    *,
    requested_max_tokens: int | None,
    floor: int = _VISIBLE_OUTPUT_RECOVERY_FLOOR,
    cap: int = _VISIBLE_OUTPUT_RECOVERY_CAP,
) -> int | None:
    """Inspect a response without exposing its content and return a retry budget."""

    metadata = describe_chat_completion_response(
        data,
        requested_max_tokens=requested_max_tokens,
    )
    return next_visible_output_recovery_budget(
        requested_max_tokens=requested_max_tokens,
        finish_reason=metadata.get("finish_reason"),
        raw_content_present=bool(metadata.get("raw_content_present")),
        reasoning_present=bool(metadata.get("reasoning_present")),
        tool_calls_present=bool(metadata.get("tool_calls_present")),
        response_schema_valid=bool(metadata.get("response_schema_valid")),
        floor=floor,
        cap=cap,
    )


def assistant_content(data: dict[str, Any]) -> str:
    """Public accessor for the assistant text of a chat completion response."""
    return _assistant_content(data)


def _assistant_content(data: dict[str, Any]) -> str:
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")
