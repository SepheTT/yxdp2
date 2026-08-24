from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn, loads_json
from app.llm.prompt_loader import load_prompt
from app.llm.registry_runtime import (
    ChatCompletionTarget,
    LLMProviderResponseError,
    post_chat_completion_to_target,
)
from app.services.llm_registry_service import (
    ProviderNotConfigured,
    qualification_model_configuration_matches,
    resolve_provider_for_exact_task_route,
)


ANSWERABILITY_TASK = "document_rag_answerability"
ANSWERABILITY_QUALIFICATION_SUITE = "document_rag_answerability_v1"
ANSWERABILITY_PROFILE_CASE = "runtime_profile"
ANSWERABILITY_SNAPSHOT_VERSION = "document_rag_answerability_snapshot/v1"
ANSWERABILITY_NETWORK_BUDGET_RESERVE_SECONDS = 0.5


class DocumentRagAnswerabilityUnavailable(RuntimeError):
    """The configured Answerability route cannot safely serve this request."""

    def __init__(self, code: str, *, telemetry: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.telemetry = dict(telemetry or {})


class AnswerabilityRuntimeProfile(BaseModel):
    """Role-specific wire profile; deliberately independent of model names."""

    model_config = ConfigDict(extra="forbid")

    profile_version: Literal["document_rag_answerability_profile/v1"]
    structured_transport: Literal["native_json_schema", "function_tool"]
    thinking_mode: Literal["provider_default", "disabled"] = "provider_default"
    thinking_transports: list[
        Literal["top_level_enable_thinking", "chat_template_kwargs"]
    ] = Field(default_factory=list)
    total_budget_seconds: float = Field(gt=0, le=30)
    max_attempts: Literal[1, 2] = 2
    max_tokens: int = Field(ge=128, le=1800)
    temperature: float = Field(ge=0, le=1)
    top_p: float = Field(gt=0, le=1)
    seed: int

    def model_post_init(self, __context: Any) -> None:
        if self.thinking_mode == "disabled" and not self.thinking_transports:
            raise ValueError("answerability_thinking_transport_required")
        if self.thinking_mode == "provider_default" and self.thinking_transports:
            raise ValueError("answerability_thinking_transport_without_override")


def _stable_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_answerability_snapshot(
    *,
    question: str,
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    context = {
        "source_kind": "document_rag",
        "source_id": "document-rag-answerability",
        "question": str(question or "").strip(),
        "candidates": candidates,
    }
    return {
        "snapshot_version": ANSWERABILITY_SNAPSHOT_VERSION,
        "task_name": ANSWERABILITY_TASK,
        "context": context,
        "candidate_snapshot_hash": _stable_hash(candidates),
        "model_visible_snapshot_hash": _stable_hash(
            {
                "task": ANSWERABILITY_TASK,
                "context": context,
            }
        ),
    }


def _profile_from_row(row: dict[str, Any] | None) -> AnswerabilityRuntimeProfile | None:
    if not row or not bool(row.get("passed")):
        return None
    cases = row.get("case_results")
    if isinstance(cases, str):
        cases = loads_json(cases, [])
    if not isinstance(cases, list):
        return None
    profile_rows = [
        item
        for item in cases
        if isinstance(item, dict)
        and item.get("suite") == ANSWERABILITY_QUALIFICATION_SUITE
        and item.get("case") == ANSWERABILITY_PROFILE_CASE
        and bool(item.get("passed"))
    ]
    if len(profile_rows) != 1:
        return None
    try:
        return AnswerabilityRuntimeProfile.model_validate(profile_rows[0].get("profile"))
    except ValidationError:
        return None


def latest_passing_answerability_qualification_row(
    conn: Any,
    resolved: Any,
    *,
    fetcher=fetch_one,
) -> dict[str, Any] | None:
    """Return the newest passing profile for the exact configured route.

    This query is intentionally role-local.  Other Agent qualification suites
    retain their existing newest-record semantics, while a failed
    document-RAG run remains auditable without revoking an older passing
    profile for the same immutable configuration.
    """

    return fetcher(
        conn,
        """
        SELECT passed, case_results, config_version, created_at
        FROM llm_capability_health
        WHERE gate_phase = 'manual'
          AND passed = TRUE
          AND provider_id = %s
          AND model_id = %s
          AND config_version = %s
          AND case_results @> %s::jsonb
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (
            str(resolved.provider_id or ""),
            str(resolved.model_id or ""),
            int(resolved.config_version or 0),
            json.dumps(
                [
                    {
                        "suite": ANSWERABILITY_QUALIFICATION_SUITE,
                        "case": ANSWERABILITY_PROFILE_CASE,
                        "passed": True,
                    }
                ]
            ),
        ),
    )


def resolve_qualified_answerability_profile(conn: Any) -> tuple[Any, AnswerabilityRuntimeProfile]:
    resolved = resolve_provider_for_exact_task_route(
        conn,
        task_name=ANSWERABILITY_TASK,
        capability="chat",
    )
    row = latest_passing_answerability_qualification_row(conn, resolved)
    if not row or not qualification_model_configuration_matches(
        conn,
        provider_id=str(resolved.provider_id or ""),
        model_id=str(resolved.model_id or ""),
        qualification_config_version=int(row.get("config_version") or 0),
    ):
        raise ProviderNotConfigured("document_rag_answerability_profile_unqualified")
    profile = _profile_from_row(row)
    if profile is None:
        raise ProviderNotConfigured("document_rag_answerability_profile_unqualified")
    return resolved, profile


def _target_for_resolved(resolved: Any, *, source_id: str) -> ChatCompletionTarget:
    return ChatCompletionTarget(
        settings=get_settings(),
        task_name=ANSWERABILITY_TASK,
        source_context={
            # The audit table has a closed source-kind vocabulary. Keep the
            # role in task_name and the irreversible snapshot hash in
            # source_id instead of inventing a database enum value.
            "source_kind": "unknown",
            "source_id": source_id,
        },
        model_name=str(resolved.model_name or ""),
        api_base=str(resolved.api_base or ""),
        api_key=str(resolved.api_key or ""),
        registry_mode="true",
        resolved=resolved,
        exact_route=True,
    )


def _messages(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    system = "\n\n".join(
        value
        for value in (
            load_prompt("system", "base"),
            load_prompt("tasks", ANSWERABILITY_TASK),
            load_prompt("templates", "json_output"),
        )
        if value
    )
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": json.dumps(
                {"task": ANSWERABILITY_TASK, "context": snapshot["context"]},
                ensure_ascii=False,
            ),
        },
    ]


def _transport_payload(
    profile: AnswerabilityRuntimeProfile,
    *,
    schema: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    extra: dict[str, Any] = {}
    if profile.thinking_mode == "disabled":
        extra["preserve_thinking"] = False
        if "top_level_enable_thinking" in profile.thinking_transports:
            extra["enable_thinking"] = False
        if "chat_template_kwargs" in profile.thinking_transports:
            extra["chat_template_kwargs"] = {"enable_thinking": False}
    if profile.structured_transport == "native_json_schema":
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "document_rag_answerability_result",
                "strict": True,
                "schema": schema,
            },
        }, extra
    tool_name = "submit_structured_result"
    extra.update(
        {
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "description": "提交严格符合 schema 的文档证据判定结果。",
                        "parameters": schema,
                    },
                }
            ],
            "tool_choice": {
                "type": "function",
                "function": {"name": tool_name},
            },
        }
    )
    return None, extra


def _choice(data: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("answerability_response_choices_invalid")
    first = choices[0]
    message = first.get("message")
    if not isinstance(message, dict):
        raise ValueError("answerability_response_message_invalid")
    finish_reason = str(first.get("finish_reason") or "").strip() or None
    return message, finish_reason


def _parsed_payload(
    data: dict[str, Any],
    *,
    transport: str,
) -> tuple[dict[str, Any], str | None]:
    message, finish_reason = _choice(data)
    value: Any
    if transport == "native_json_schema":
        value = message.get("content")
        if isinstance(value, str):
            value = json.loads(value)
    else:
        calls = message.get("tool_calls")
        if not isinstance(calls, list):
            raise ValueError("answerability_function_tool_missing")
        matches = [
            call
            for call in calls
            if isinstance(call, dict)
            and isinstance(call.get("function"), dict)
            and call["function"].get("name") == "submit_structured_result"
        ]
        if len(matches) != 1:
            raise ValueError("answerability_function_tool_invalid")
        value = matches[0]["function"].get("arguments")
        if isinstance(value, str):
            value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("answerability_schema_payload_invalid")
    return value, finish_reason


def _failure_kind(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        return "http"
    if isinstance(exc, (httpx.RequestError, LLMProviderResponseError)):
        return "transport"
    if isinstance(exc, (json.JSONDecodeError, ValidationError, TypeError, ValueError)):
        return "schema"
    return "runtime"


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {408, 409, 425, 429} or exc.response.status_code >= 500
    if isinstance(exc, LLMProviderResponseError):
        return bool(exc.retryable)
    return isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.RequestError,
        ),
    )


def _response_diagnostics(data: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {
            "http_status": None,
            "finish_reason": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "actual_model": None,
            "response_content_state": "unavailable",
        }
    choices = data.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {
        "http_status": 200,
        "finish_reason": (
            str(first.get("finish_reason") or "").strip() or None
            if isinstance(first, dict)
            else None
        ),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "actual_model": data.get("model"),
        "response_content_state": (
            "non_string"
            if content is not None and not isinstance(content, str)
            else "empty"
            if not str(content or "")
            else "present"
        ),
    }


def _failure_http_status(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return int(exc.response.status_code)
    if isinstance(exc, LLMProviderResponseError):
        value = getattr(exc, "status_code", None)
        if value is None:
            value = getattr(exc, "provider_status_code", None)
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None
    return None


@dataclass
class AnswerabilityRuntimeSession:
    resolved: Any
    profile: AnswerabilityRuntimeProfile
    output_model: type[BaseModel]
    deadline_monotonic: float
    model_call_budget: int | None = None
    interface_retries_used: int = 0
    invocation_count: int = 0
    http_call_count: int = 0
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def open(
        cls,
        *,
        output_model: type[BaseModel],
        profile_override: AnswerabilityRuntimeProfile | dict[str, Any] | None = None,
        resolved_override: Any | None = None,
        model_call_budget: int | None = None,
    ) -> "AnswerabilityRuntimeSession":
        try:
            if profile_override is None or resolved_override is None:
                with get_conn() as conn:
                    resolved, profile = resolve_qualified_answerability_profile(conn)
            else:
                resolved = resolved_override
                profile = AnswerabilityRuntimeProfile.model_validate(profile_override)
        except Exception as exc:  # noqa: BLE001 - configuration is a safe failure class
            raise DocumentRagAnswerabilityUnavailable(
                "answerability_route_unavailable",
                telemetry={"failure_kind": "model_route"},
            ) from exc
        now = time.monotonic()
        return cls(
            resolved=resolved,
            profile=profile,
            output_model=output_model,
            deadline_monotonic=now + float(profile.total_budget_seconds),
            model_call_budget=model_call_budget,
        )

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_monotonic - time.monotonic())

    def call_snapshot(
        self,
        snapshot: dict[str, Any],
        *,
        stage: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if snapshot.get("snapshot_version") != ANSWERABILITY_SNAPSHOT_VERSION:
            raise DocumentRagAnswerabilityUnavailable(
                "answerability_snapshot_invalid",
                telemetry={"failure_kind": "host_validation"},
            )
        self.invocation_count += 1
        response_format, extra = _transport_payload(
            self.profile,
            schema=self.output_model.model_json_schema(),
        )
        max_attempts = min(
            int(self.profile.max_attempts),
            2 - int(self.interface_retries_used),
        )
        last_error: Exception | None = None
        for attempt_index in range(max_attempts):
            remaining = self.remaining_seconds()
            call_timeout = remaining - ANSWERABILITY_NETWORK_BUDGET_RESERVE_SECONDS
            if call_timeout <= 0:
                last_error = TimeoutError("answerability_total_budget_exhausted")
                break
            if self.model_call_budget is not None and self.http_call_count >= self.model_call_budget:
                last_error = RuntimeError("answerability_model_call_budget_exhausted")
                break
            self.http_call_count += 1
            started = time.monotonic()
            data: dict[str, Any] | None = None
            try:
                target = _target_for_resolved(
                    self.resolved,
                    source_id=str(snapshot.get("model_visible_snapshot_hash") or "")[:96],
                )
                data = post_chat_completion_to_target(
                    target,
                    messages=_messages(snapshot),
                    temperature=float(self.profile.temperature),
                    max_tokens=int(self.profile.max_tokens),
                    response_format=response_format,
                    extra_payload={
                        **extra,
                        "top_p": float(self.profile.top_p),
                        "seed": int(self.profile.seed),
                    },
                    timeout=call_timeout,
                    deterministic=False,
                    max_attempts=1,
                    apply_request_options=False,
                )
                raw, finish_reason = _parsed_payload(
                    data,
                    transport=self.profile.structured_transport,
                )
                parsed = self.output_model.model_validate(raw).model_dump()
                elapsed_ms = round((time.monotonic() - started) * 1000, 1)
                diagnostics = _response_diagnostics(data)
                self.attempts.append(
                    {
                        "stage": stage,
                        "attempt_index": attempt_index,
                        "interface_retry": attempt_index > 0,
                        "status": "success",
                        "failure_kind": None,
                        "schema_success": True,
                        "timeout_seconds": round(call_timeout, 3),
                        "elapsed_ms": elapsed_ms,
                        **diagnostics,
                        "finish_reason": finish_reason,
                    }
                )
                return parsed, self.telemetry(snapshot=snapshot)
            except Exception as exc:  # noqa: BLE001 - taxonomy and one replay own the boundary
                last_error = exc
                kind = _failure_kind(exc)
                elapsed_ms = round((time.monotonic() - started) * 1000, 1)
                diagnostics = _response_diagnostics(data)
                self.attempts.append(
                    {
                        "stage": stage,
                        "attempt_index": attempt_index,
                        "interface_retry": attempt_index > 0,
                        "status": "failed",
                        "failure_kind": kind,
                        "schema_success": False if kind == "schema" else None,
                        "timeout_seconds": round(call_timeout, 3),
                        "elapsed_ms": elapsed_ms,
                        **diagnostics,
                        "http_status": diagnostics["http_status"]
                        or _failure_http_status(exc),
                    }
                )
                if attempt_index + 1 >= max_attempts or not _retryable(exc):
                    break
                consumed_fraction = 1.0 - (
                    self.remaining_seconds()
                    / float(self.profile.total_budget_seconds)
                )
                if consumed_fraction >= 0.8:
                    self.attempts[-1]["retry_suppressed_reason"] = (
                        "first_attempt_consumed_80_percent_budget"
                    )
                    break
                self.interface_retries_used += 1
        telemetry = self.telemetry(snapshot=snapshot)
        failure_kind = (
            "timeout"
            if isinstance(last_error, (TimeoutError, httpx.TimeoutException))
            else _failure_kind(last_error) if isinstance(last_error, Exception) else "runtime"
        )
        telemetry["failure_kind"] = failure_kind
        raise DocumentRagAnswerabilityUnavailable(
            "answerability_generation_failed",
            telemetry=telemetry,
        ) from last_error

    def telemetry(self, *, snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        retry_elapsed = sum(
            float(item.get("elapsed_ms") or 0)
            for item in self.attempts
            if item.get("interface_retry")
        )
        result = {
            "llm_mode": "remote",
            "answerability_profile_version": self.profile.profile_version,
            "answerability_transport": self.profile.structured_transport,
            "answerability_total_budget_seconds": self.profile.total_budget_seconds,
            "answerability_budget_exhausted": self.remaining_seconds()
            <= ANSWERABILITY_NETWORK_BUDGET_RESERVE_SECONDS,
            "answerability_invocation_count": self.invocation_count,
            "answerability_call_count": self.http_call_count,
            "structured_retry_count": self.interface_retries_used,
            "answerability_elapsed_ms": round(
                sum(float(item.get("elapsed_ms") or 0) for item in self.attempts),
                1,
            ),
            "answerability_retry_elapsed_ms": round(retry_elapsed, 1),
            "answerability_attempts": [dict(item) for item in self.attempts],
            "requested_model": str(self.resolved.model_name or ""),
            "model_id": str(self.resolved.model_id or ""),
            "provider_id": str(self.resolved.provider_id or ""),
            "config_version": int(self.resolved.config_version or 0),
        }
        if snapshot is not None:
            result["model_visible_candidate_snapshot_hash"] = snapshot.get(
                "candidate_snapshot_hash"
            )
            result["model_visible_snapshot_hash"] = snapshot.get(
                "model_visible_snapshot_hash"
            )
        return result


def open_answerability_runtime_session(
    *,
    output_model: type[BaseModel],
    profile_override: AnswerabilityRuntimeProfile | dict[str, Any] | None = None,
    resolved_override: Any | None = None,
    model_call_budget: int | None = None,
) -> AnswerabilityRuntimeSession:
    return AnswerabilityRuntimeSession.open(
        output_model=output_model,
        profile_override=profile_override,
        resolved_override=resolved_override,
        model_call_budget=model_call_budget,
    )
