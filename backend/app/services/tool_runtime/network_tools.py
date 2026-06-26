from __future__ import annotations

from typing import Any

from app.core.database import utc_now_iso
from app.services.tool_runtime.network_safety import NetworkSafetyError, fetch_public_url
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec


WEB_FETCH_TOOL_NAME = "web_fetch"


WEB_FETCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": WEB_FETCH_TOOL_NAME,
        "description": (
            "Read a public http(s) web page by URL. Localhost, private networks, "
            "metadata addresses, credentials, and non-standard ports are blocked."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Public http(s) URL to read.",
                },
                "purpose": {
                    "type": "string",
                    "description": "Short reason for reading this URL.",
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
}


def build_network_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            WEB_FETCH_TOOL_NAME,
            Realm.HOST_NETWORK,
            "read",
            False,
            False,
        )
    ]


def _web_fetch_executor(args: dict[str, Any]) -> ToolDispatchResult:
    url = str((args or {}).get("url") or "").strip()
    purpose = str((args or {}).get("purpose") or "").strip()
    if not url:
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "url_required",
                "reason": "url is required",
            }
        )
    try:
        payload = fetch_public_url(url)
    except NetworkSafetyError as exc:
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "url_not_allowed",
                "reason": exc.code,
                "detail": exc.reason,
                "url": url,
                "purpose": purpose,
                "fetched_at": utc_now_iso(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "web_fetch_failed",
                "reason": type(exc).__name__,
                "detail": str(exc)[:300],
                "url": url,
                "purpose": purpose,
                "fetched_at": utc_now_iso(),
            }
        )
    payload = dict(payload)
    payload["purpose"] = purpose
    payload["fetched_at"] = utc_now_iso()
    return ToolDispatchResult(payload)


def build_network_tool_catalog() -> dict[str, ToolBuilder]:
    return {
        WEB_FETCH_TOOL_NAME: ToolBuilder(
            schema=WEB_FETCH_SCHEMA,
            build_executor=lambda _run_ctx, _dispatch_ctx: _web_fetch_executor,
        )
    }


def redact_web_fetch_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    summary = {
        "ok": bool(payload.get("ok")),
        "tool": WEB_FETCH_TOOL_NAME,
        "url": payload.get("url"),
        "final_url": payload.get("final_url"),
        "status_code": payload.get("status_code"),
        "content_type": payload.get("content_type"),
        "truncated": payload.get("truncated"),
        "fetched_at": payload.get("fetched_at"),
    }
    if not payload.get("ok"):
        summary["error"] = str(payload.get("error") or "")[:100]
        summary["reason"] = str(payload.get("reason") or "")[:100]
    else:
        text = payload.get("text")
        summary["text_chars"] = len(text) if isinstance(text, str) else 0
        summary["title"] = str(payload.get("title") or "")[:200]
    return summary
