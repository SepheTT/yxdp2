from __future__ import annotations

from typing import Any
import httpx

# The Chocwell Qwen3.6 gateway only disables thinking when the flag is passed
# through chat_template_kwargs. The current qwen3.8-27b route uses the top-level
# enable_thinking field instead; chat_template_kwargs is accepted but ignored.
QWEN36_THINKING_TRANSPORT = "chat_template_kwargs"
QWEN38_THINKING_TRANSPORT = "top_level_enable_thinking"
QWEN36_THINKING_MODES = ("provider_default", "enabled", "disabled")
QWEN36_THINKING_MODE_SET = frozenset(QWEN36_THINKING_MODES)


def coerce_qwen36_thinking_mode(raw: object) -> str | None:
    value: object = raw
    if isinstance(raw, dict):
        value = raw.get("mode")
    mode = str(value or "").strip().lower()
    return mode if mode in QWEN36_THINKING_MODE_SET else None


def normalize_qwen36_thinking_mode(mode: str | None) -> str:
    return coerce_qwen36_thinking_mode(mode) or "provider_default"


def is_qwen36_model(model_name: str | None) -> bool:
    name = str(model_name or "").strip().lower()
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return name in {"qwen3.6-27b", "qwen3.6-35b", "qwen3.6-35b-a3b"}


def is_qwen38_model(model_name: str | None) -> bool:
    name = str(model_name or "").strip().lower()
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return name == "qwen3.8-27b"


def patient_record_schema_enabled(settings: Any, model_name: str) -> bool:
    """Only the qualified patient-record model opts in by default."""
    return bool(getattr(settings, "patient_record_report_json_schema", True)) and is_qwen38_model(model_name)


def response_format_rejected(error: httpx.HTTPStatusError) -> bool:
    return 400 <= error.response.status_code < 500 and 'response_format' in error.response.text.lower()


def is_qwen_thinking_model(model_name: str | None) -> bool:
    return is_qwen36_model(model_name) or is_qwen38_model(model_name)


def _ensure_dict(parent: dict[str, Any], key: str) -> dict[str, Any]:
    current = parent.get(key)
    if isinstance(current, dict):
        return current
    current = {}
    parent[key] = current
    return current


def _set_qwen36_thinking(payload: dict[str, Any], enabled: bool) -> None:
    if QWEN36_THINKING_TRANSPORT == "extra_body.chat_template_kwargs":
        payload.pop("enable_thinking", None)
        extra_body = _ensure_dict(payload, "extra_body")
        chat_template_kwargs = _ensure_dict(extra_body, "chat_template_kwargs")
        chat_template_kwargs["enable_thinking"] = bool(enabled)
        return
    if QWEN36_THINKING_TRANSPORT == "chat_template_kwargs":
        payload.pop("enable_thinking", None)
        chat_template_kwargs = _ensure_dict(payload, "chat_template_kwargs")
        chat_template_kwargs["enable_thinking"] = bool(enabled)
        return
    if QWEN36_THINKING_TRANSPORT == "top_level_enable_thinking":
        payload["enable_thinking"] = bool(enabled)
        return
    raise RuntimeError(f"unsupported Qwen3.6 thinking transport: {QWEN36_THINKING_TRANSPORT}")


def _set_qwen38_thinking(payload: dict[str, Any], enabled: bool) -> None:
    if QWEN38_THINKING_TRANSPORT == "top_level_enable_thinking":
        payload["enable_thinking"] = bool(enabled)
        return
    raise RuntimeError(f"unsupported Qwen3.8 thinking transport: {QWEN38_THINKING_TRANSPORT}")


def apply_llm_request_options(
    payload: dict[str, Any],
    *,
    model_name: str,
    qwen36_thinking_mode: str,
    reasoning_split: bool,
    legacy_enable_thinking: bool = False,
) -> dict[str, Any]:
    """Apply shared LLM payload options without clobbering existing extra_body keys."""
    if reasoning_split:
        extra_body = _ensure_dict(payload, "extra_body")
        extra_body["reasoning_split"] = True

    mode = normalize_qwen36_thinking_mode(qwen36_thinking_mode)
    if is_qwen36_model(model_name):
        if mode == "enabled":
            _set_qwen36_thinking(payload, True)
        elif mode == "disabled":
            _set_qwen36_thinking(payload, False)
        return payload

    if is_qwen38_model(model_name):
        if mode == "enabled":
            _set_qwen38_thinking(payload, True)
        elif mode == "disabled":
            _set_qwen38_thinking(payload, False)
        return payload

    if legacy_enable_thinking:
        payload["enable_thinking"] = True
    return payload


def qwen36_thinking_metadata(
    *,
    model_name: str,
    qwen36_thinking_mode: str,
    qwen36_thinking_source: str,
) -> dict[str, Any]:
    mode = normalize_qwen36_thinking_mode(qwen36_thinking_mode)
    if is_qwen36_model(model_name):
        transport = QWEN36_THINKING_TRANSPORT
    elif is_qwen38_model(model_name):
        transport = QWEN38_THINKING_TRANSPORT
    else:
        transport = None
    injected = transport is not None and mode in {"enabled", "disabled"}
    return {
        "qwen36_thinking_mode": mode,
        "qwen36_thinking_source": qwen36_thinking_source,
        "qwen36_thinking_injected": injected,
        "qwen36_thinking_transport": transport if injected else None,
    }


def apply_background_priority(payload, *, task_name, priority):
    """Mark patient-record background extraction as low priority for vLLM.

    Only sent when configured: vLLM rejects ``priority`` unless it runs with
    ``--scheduling-policy priority``, and other gateways may reject it too.
    In vLLM a larger value is scheduled later, so interactive chat goes first.
    """
    if priority is not None and str(task_name or "").startswith("patient_record_"):
        payload["priority"] = int(priority)
    return payload
