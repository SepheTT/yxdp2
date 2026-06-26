from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.llm.key_manager import EncryptionKeyMismatch, get_key_manager, key_status_payload

TAVILY_PROVIDER_ID = "tavily"
TAVILY_PROVIDER_NAME = "tavily"
TAVILY_DISPLAY_NAME = "Tavily"
TAVILY_DEFAULT_API_BASE = "https://api.tavily.com"
DEFAULT_MAX_RESULTS = 5
MAX_QUERY_CHARS = 500
MAX_TITLE_CHARS = 200
MAX_SNIPPET_CHARS = 600
_LOCALHOST_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}
_METADATA_IPS = {"169.254.169.254"}


@dataclass(frozen=True)
class ResolvedWebSearchProvider:
    provider_id: str
    provider_name: str
    api_base: str
    api_key: str
    max_results_default: int


def _coerce_max_results(value: Any, default: int = DEFAULT_MAX_RESULTS) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(1, min(parsed, 10))


def _settings_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _api_base_from_settings(row: dict[str, Any] | None = None) -> str:
    settings = get_settings()
    override = str(getattr(settings, "web_search_api_base", "") or "").strip().rstrip("/")
    if override:
        return override
    if row:
        existing = str(row.get("api_base") or "").strip().rstrip("/")
        if existing:
            return existing
    return TAVILY_DEFAULT_API_BASE


def _row_max_results(row: dict[str, Any] | None) -> int:
    settings = _settings_dict((row or {}).get("settings_json"))
    return _coerce_max_results(settings.get("max_results_default"), DEFAULT_MAX_RESULTS)


def _fetch_config_row(conn) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT *
        FROM web_search_provider_config
        WHERE provider_id = %s
        """,
        (TAVILY_PROVIDER_ID,),
    )


def _public_settings_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    env_network_tools_enabled = bool(getattr(get_settings(), "tool_runtime_network_tools_enabled", False))
    configured = bool(row and row.get("api_key_cipher"))
    enabled = bool(row and str(row.get("status") or "") == "enabled")
    max_results_default = _row_max_results(row)
    ready = configured and enabled and env_network_tools_enabled
    result = {
        "provider": TAVILY_PROVIDER_NAME,
        "provider_label": TAVILY_DISPLAY_NAME,
        "configured": configured,
        "enabled": enabled,
        "env_network_tools_enabled": env_network_tools_enabled,
        "ready": ready,
        "max_results_default": max_results_default,
        "updated_at": row.get("updated_at") if row else None,
        "updated_by": row.get("updated_by") if row else None,
        "status": "ready"
        if ready
        else "env_disabled"
        if configured and enabled and not env_network_tools_enabled
        else "disabled"
        if configured and not enabled
        else "not_configured",
    }
    result.update(key_status_payload())
    return result


def get_web_search_settings(conn) -> dict[str, Any]:
    return _public_settings_payload(_fetch_config_row(conn))


def is_web_search_provider_enabled(conn) -> bool:
    row = _fetch_config_row(conn)
    return bool(row and row.get("api_key_cipher") and str(row.get("status") or "") == "enabled")


def update_web_search_settings(
    conn,
    *,
    enabled: bool,
    api_key: str | None = None,
    max_results_default: int | None = None,
    updated_by: str | None = None,
) -> dict[str, Any]:
    row = _fetch_config_row(conn)
    current_cipher = str(row.get("api_key_cipher") or "") if row else ""
    current_kid = str(row.get("api_key_kid") or "") if row else ""
    incoming_key = str(api_key or "").strip()
    if enabled and not (incoming_key or current_cipher):
        raise ValueError("web_search_api_key_required")

    key_manager = get_key_manager()
    cipher = key_manager.encrypt(incoming_key) if incoming_key else current_cipher or None
    kid = key_manager.current_kid if incoming_key else current_kid or None
    settings_json = {
        "max_results_default": _coerce_max_results(
            max_results_default if max_results_default is not None else _row_max_results(row),
            DEFAULT_MAX_RESULTS,
        )
    }
    status = "enabled" if enabled else "disabled"
    execute(
        conn,
        """
        INSERT INTO web_search_provider_config (
          provider_id, provider_name, display_name, api_base, api_key_cipher,
          api_key_kid, status, settings_json, created_at, updated_at, updated_by
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, now(), now(), %s)
        ON CONFLICT (provider_id) DO UPDATE
        SET api_base = EXCLUDED.api_base,
            api_key_cipher = COALESCE(EXCLUDED.api_key_cipher, web_search_provider_config.api_key_cipher),
            api_key_kid = COALESCE(EXCLUDED.api_key_kid, web_search_provider_config.api_key_kid),
            status = EXCLUDED.status,
            settings_json = EXCLUDED.settings_json,
            updated_at = now(),
            updated_by = EXCLUDED.updated_by
        """,
        (
            TAVILY_PROVIDER_ID,
            TAVILY_PROVIDER_NAME,
            TAVILY_DISPLAY_NAME,
            _api_base_from_settings(row),
            cipher,
            kid,
            status,
            json.dumps(settings_json, ensure_ascii=False),
            updated_by,
        ),
    )
    return get_web_search_settings(conn)


def _resolve_provider(conn) -> ResolvedWebSearchProvider | dict[str, Any]:
    row = _fetch_config_row(conn)
    if not row or not row.get("api_key_cipher"):
        return {
            "ok": False,
            "error": "web_search_not_configured",
            "reason": "web search provider is not configured",
        }
    if str(row.get("status") or "") != "enabled":
        return {
            "ok": False,
            "error": "web_search_disabled",
            "reason": "web search provider is configured but disabled",
            "max_results_default": _row_max_results(row),
        }
    try:
        api_key = get_key_manager().decrypt(str(row["api_key_cipher"]))
    except EncryptionKeyMismatch:
        return {
            "ok": False,
            "error": "web_search_key_unreadable",
            "reason": "stored web search key cannot be decrypted by the active encryption key",
        }
    return ResolvedWebSearchProvider(
        provider_id=str(row.get("provider_id") or TAVILY_PROVIDER_ID),
        provider_name=str(row.get("provider_name") or TAVILY_PROVIDER_NAME),
        api_base=_api_base_from_settings(row),
        api_key=api_key,
        max_results_default=_row_max_results(row),
    )


def _is_public_ip_literal(host: str) -> bool:
    if host in _METADATA_IPS:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
    )


def _lightweight_result_url_allowed(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _LOCALHOST_NAMES or host.endswith(".localhost"):
        return False
    return _is_public_ip_literal(host)


def _normalize_result(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    url = str(item.get("url") or "").strip()
    if not _lightweight_result_url_allowed(url):
        return None
    title = " ".join(str(item.get("title") or "").split())[:MAX_TITLE_CHARS]
    snippet = " ".join(str(item.get("content") or item.get("snippet") or "").split())[:MAX_SNIPPET_CHARS]
    if not title:
        title = url
    return {
        "title": title,
        "url": urlunsplit(urlsplit(url)._replace(fragment="")),
        "snippet": snippet,
        "source": TAVILY_PROVIDER_NAME,
    }


def _provider_error_payload(
    *,
    error: str,
    reason: str,
    query: str,
    max_results: int,
    status_code: int | None = None,
) -> dict[str, Any]:
    payload = {
        "ok": False,
        "error": error,
        "reason": reason,
        "provider": TAVILY_PROVIDER_NAME,
        "query": query,
        "max_results": max_results,
        "results": [],
        "fetched_at": utc_now_iso(),
    }
    if status_code is not None:
        payload["status_code"] = status_code
    return payload


def tavily_search(
    provider: ResolvedWebSearchProvider,
    *,
    query: str,
    max_results: int,
) -> dict[str, Any]:
    endpoint = f"{provider.api_base.rstrip('/')}/search"
    body = {
        "query": query[:MAX_QUERY_CHARS],
        "search_depth": "basic",
        "max_results": max_results,
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }
    timeout = max(1, int(getattr(get_settings(), "web_search_timeout_seconds", 10) or 10))
    try:
        response = httpx.post(
            endpoint,
            json=body,
            headers={
                "Authorization": f"Bearer {provider.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(timeout, connect=min(5.0, float(timeout))),
        )
    except httpx.TimeoutException:
        return _provider_error_payload(
            error="web_search_timeout",
            reason="web search provider timed out",
            query=query,
            max_results=max_results,
        )
    except httpx.HTTPError as exc:
        return _provider_error_payload(
            error="web_search_failed",
            reason=type(exc).__name__,
            query=query,
            max_results=max_results,
        )

    status_code = int(response.status_code)
    if status_code in {401, 403}:
        return _provider_error_payload(
            error="web_search_auth_failed",
            reason="web search provider rejected the API key",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )
    if status_code == 429:
        return _provider_error_payload(
            error="web_search_rate_limited",
            reason="web search provider rate limit exceeded",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )
    if status_code >= 500:
        return _provider_error_payload(
            error="web_search_provider_unavailable",
            reason="web search provider is temporarily unavailable",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )
    if status_code >= 400:
        return _provider_error_payload(
            error="web_search_failed",
            reason=f"provider returned HTTP {status_code}",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )

    try:
        payload = response.json()
    except ValueError:
        return _provider_error_payload(
            error="web_search_invalid_response",
            reason="web search provider returned invalid JSON",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )
    raw_results = payload.get("results") if isinstance(payload, dict) else None
    results = [
        normalized
        for normalized in (_normalize_result(item) for item in (raw_results or []))
        if normalized is not None
    ][:max_results]
    if not results:
        return _provider_error_payload(
            error="web_search_no_safe_results",
            reason="web search provider returned no usable public URLs",
            query=query,
            max_results=max_results,
            status_code=status_code,
        )
    return {
        "ok": True,
        "provider": TAVILY_PROVIDER_NAME,
        "query": query,
        "max_results": max_results,
        "result_count": len(results),
        "results": results,
        "fetched_at": utc_now_iso(),
    }


def run_web_search(conn, *, query: str, max_results: int | None = None) -> dict[str, Any]:
    query_text = str(query or "").strip()
    if not query_text:
        return {
            "ok": False,
            "error": "query_required",
            "reason": "query is required",
            "results": [],
            "fetched_at": utc_now_iso(),
        }
    provider_or_error = _resolve_provider(conn)
    default_max = (
        provider_or_error.max_results_default
        if isinstance(provider_or_error, ResolvedWebSearchProvider)
        else _coerce_max_results(provider_or_error.get("max_results_default"), DEFAULT_MAX_RESULTS)
    )
    result_limit = _coerce_max_results(max_results, default_max)
    if not isinstance(provider_or_error, ResolvedWebSearchProvider):
        provider_payload = dict(provider_or_error)
        provider_payload.pop("max_results_default", None)
        return {
            **provider_payload,
            "provider": TAVILY_PROVIDER_NAME,
            "query": query_text,
            "max_results": result_limit,
            "results": [],
            "fetched_at": utc_now_iso(),
        }
    return tavily_search(provider_or_error, query=query_text, max_results=result_limit)


def test_web_search_settings(conn, *, query: str, max_results: int | None = None) -> dict[str, Any]:
    return run_web_search(conn, query=query, max_results=max_results)
