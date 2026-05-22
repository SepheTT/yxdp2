from __future__ import annotations

import json
import uuid
from typing import Any


SENSITIVE_KEY_PARTS = ("token", "key", "password", "secret")


def _header_name(key: str) -> str:
    return "X-" + "-".join(part.capitalize() for part in key.strip("_").split("_") if part)


def _stringify(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, list):
        items = [str(item) for item in value if isinstance(item, (str, int, float))]
        return ",".join(items)
    return None


def parse_trace_context(raw: str | None) -> dict[str, str]:
    request_id = f"adapter-{uuid.uuid4().hex}"
    headers: dict[str, str] = {"X-Request-Id": request_id}
    if not raw:
        return headers
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return headers
    if not isinstance(payload, dict):
        return headers

    for key, value in payload.items():
        key_str = str(key).strip()
        if not key_str or any(part in key_str.lower() for part in SENSITIVE_KEY_PARTS):
            continue
        rendered = _stringify(value)
        if not rendered:
            continue
        header = _header_name(key_str)
        rendered = rendered[:256]
        if key_str in {"run_id", "doc_id", "file_id", "request_id"}:
            headers["X-Request-Id"] = rendered
        elif key_str in {"user_id", "owner_user_id"}:
            headers["X-User-Id"] = rendered
        elif key_str in {"skill_id", "selected_skill_ids"}:
            headers["X-Skill-Id"] = rendered
        else:
            headers[header] = rendered
    return headers
