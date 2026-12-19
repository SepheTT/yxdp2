from __future__ import annotations

import re
from typing import Any
import httpx

# The aiapi Qwen3.6 route uses the top-level flag; vLLM uses chat_template_kwargs.
# Send the same value through both transports. Qwen3.8 keeps its current route.
QWEN36_THINKING_TRANSPORT = "top_level_enable_thinking+chat_template_kwargs"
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
    return name.startswith(("qwen3.6-35b", "qwen3.6-27b"))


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


# A period ends the name only before whitespace, a closing quote, or end of text.
_FORMAT_PARAM = (
    r"""['"`]?response_format(?:\.type)?"""
    r"""(?=$|[\s'"`,:;!?，：；！？。]|\.(?=$|[\s'"`]))['"`]?"""
)
_FORMAT_REJECTION = re.compile(
    rf"^(?:(?:unknown|unrecognized|unsupported|unexpected|not allowed)\s+"
    rf"(?:(?:request\s+)?(?:parameter|field|argument)\s*:?\s*)?{_FORMAT_PARAM}"
    rf"|(?:invalid|unsupported) value for\s+{_FORMAT_PARAM}"
    rf"|(?:(?:invalid|unsupported) (?:parameter|field|argument)\s*:\s*|the\s+)?{_FORMAT_PARAM}"
    r"(?:\s+(?:parameter|field|argument))?"
    r"(?:\s+(?:of type|type|value)\s+['\"`]?json_object['\"`]?)?"
    r"\s+(?:is\s+)?(?:not supported|unsupported|not allowed|not permitted|is unknown)\b)",
    re.IGNORECASE,
)
_FORMAT_VALUE_REJECTION = re.compile(
    r"^(?:invalid|unsupported|unexpected|unknown) (?:type|value)\b"
    r"|^(?:input should be|extra inputs are not permitted)\b", re.IGNORECASE,
)
_FORMAT_ERROR_CODES = (
    "unknown_parameter", "unsupported_parameter", "unsupported_value", "invalid_value",
    "extra_forbidden", "literal_error", "enum",
)
_FORMAT_PARAMS = ("response_format", "response_format.type")


def json_object_format_rejected(error: httpx.HTTPStatusError) -> bool:
    """Identify an explicit parameter rejection without treating other 4xx as a fallback."""
    response = error.response
    if response.status_code not in (400, 422):
        return False
    try:
        body = response.json()
    except ValueError:
        return bool(_FORMAT_REJECTION.match(response.text.strip()))
    if not isinstance(body, dict):
        return False
    detail = body.get("detail")
    if isinstance(detail, list) and detail:
        # Drop the mode only when every validation error points at that field.
        return all(isinstance(item, dict)
                   and item.get("loc") in (["body", "response_format"], ["body", "response_format", "type"])
                   and item.get("type") in _FORMAT_ERROR_CODES for item in detail)
    report = body.get("error", body)
    if isinstance(report, str):
        return bool(_FORMAT_REJECTION.match(report.strip()))
    if not isinstance(report, dict):
        return False
    param = report.get("param")
    if param is not None and param not in _FORMAT_PARAMS:
        return False
    message = report.get("message", detail)
    message = message.strip() if isinstance(message, str) else ""
    return bool(_FORMAT_REJECTION.match(message) or (param in _FORMAT_PARAMS and (
        report.get("code") in _FORMAT_ERROR_CODES or _FORMAT_VALUE_REJECTION.match(message))))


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
    chat_template_kwargs = _ensure_dict(payload, "chat_template_kwargs")
    chat_template_kwargs["enable_thinking"] = bool(enabled)
    payload["enable_thinking"] = bool(enabled)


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


def tool_chat_payload(messages, tools, *, model_name, thinking_mode, settings,
                      temperature=None, max_tokens=None, response_format=None):
    from app.llm.chat_messages import normalize_chat_messages

    payload = dict(model=model_name, messages=normalize_chat_messages(messages),
        temperature=settings.llm_temperature if temperature is None else temperature,
        top_p=settings.llm_top_p,
        max_tokens=settings.llm_max_tokens if max_tokens is None else max_tokens)
    if tools:
        payload.update(tools=tools, tool_choice="auto", stream=True,
                       stream_options={"include_usage": True})
    elif response_format:
        payload["response_format"] = response_format
    apply_llm_request_options(payload, model_name=model_name, qwen36_thinking_mode=thinking_mode,
        reasoning_split=settings.llm_reasoning_split,
        legacy_enable_thinking=getattr(settings, "llm_enable_thinking", False))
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
