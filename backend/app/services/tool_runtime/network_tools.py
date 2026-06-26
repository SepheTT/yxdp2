from __future__ import annotations

from typing import Any

from app.core.database import utc_now_iso
from app.services.tool_runtime.network_safety import NetworkSafetyError, fetch_public_url
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec
from app.services.web_search_provider_service import run_web_search


WEB_FETCH_TOOL_NAME = "web_fetch"
WEB_SEARCH_TOOL_NAME = "web_search"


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


WEB_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": WEB_SEARCH_TOOL_NAME,
        "description": (
            "Search public web pages and return a small list of candidate sources. "
            "This tool requires a configured web search provider."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query.",
                },
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                    "description": "Maximum number of results to return.",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def build_network_tool_specs(*, web_search_enabled: bool = True) -> list[ToolSpec]:
    specs = [
        ToolSpec(
            WEB_FETCH_TOOL_NAME,
            Realm.HOST_NETWORK,
            "read",
            False,
            False,
        )
    ]
    if web_search_enabled:
        specs.append(
            ToolSpec(
                WEB_SEARCH_TOOL_NAME,
                Realm.HOST_NETWORK,
                "read",
                False,
                False,
            )
        )
    return specs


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


def _coerce_max_results(raw: Any) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 5
    return max(1, min(value, 10))


def _web_search_executor(args: dict[str, Any], *, host_conn: Any | None = None) -> ToolDispatchResult:
    query = str((args or {}).get("query") or "").strip()
    max_results = _coerce_max_results((args or {}).get("max_results"))
    if not query:
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "query_required",
                "reason": "query is required",
                "results": [],
                "fetched_at": utc_now_iso(),
            }
        )
    if host_conn is None:
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "web_search_not_configured",
                "reason": "web search provider requires a host database connection",
                "query": query,
                "max_results": max_results,
                "results": [],
                "fetched_at": utc_now_iso(),
            }
        )
    return ToolDispatchResult(run_web_search(host_conn, query=query, max_results=max_results))


def build_network_tool_catalog(*, web_search_enabled: bool = True) -> dict[str, ToolBuilder]:
    catalog = {
        WEB_FETCH_TOOL_NAME: ToolBuilder(
            schema=WEB_FETCH_SCHEMA,
            build_executor=lambda _run_ctx, _dispatch_ctx: _web_fetch_executor,
        )
    }
    if web_search_enabled:
        catalog[WEB_SEARCH_TOOL_NAME] = ToolBuilder(
            schema=WEB_SEARCH_SCHEMA,
            build_executor=lambda _run_ctx, dispatch_ctx: (
                lambda args: _web_search_executor(
                    args,
                    host_conn=getattr(dispatch_ctx, "host_conn", None),
                )
            ),
        )
    return catalog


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


def redact_web_search_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    results = payload.get("results")
    result_count = len(results) if isinstance(results, list) else 0
    summary = {
        "ok": bool(payload.get("ok")),
        "tool": WEB_SEARCH_TOOL_NAME,
        "query": str(payload.get("query") or "")[:300],
        "result_count": result_count,
        "fetched_at": payload.get("fetched_at"),
    }
    if not payload.get("ok"):
        summary["error"] = str(payload.get("error") or "")[:100]
        summary["reason"] = str(payload.get("reason") or "")[:200]
    return summary
