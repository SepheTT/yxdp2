"""HMAC-SHA256 signature verification ASGI middleware for MCP.

Also rewrites tool-level error responses to canonical JSON-RPC error format
(error.code=-32001/-32002) on the response path.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Optional

from app.mcp.audit import write_audit_log_safe

logger = logging.getLogger(__name__)

_NONCE_TTL = 300  # 5 minutes
_NONCE_KEY_PREFIX = "mcp:nonce:"
_REDIS_RETRY_INTERVAL = 30  # seconds before retrying Redis after failure

# Fallback in-process cache when Redis is unavailable
_nonce_cache_local: dict[str, float] = {}

# Lazy-initialized Redis client (None = not yet attempted)
_redis_client: Any = None
_redis_fail_time: float = 0  # monotonic timestamp of last failure


def _get_redis():
    """Lazy-init Redis client. Returns client or None if unavailable.

    On failure, backs off for _REDIS_RETRY_INTERVAL seconds before retrying,
    so a transient Redis outage doesn't permanently degrade the process.
    """
    global _redis_client, _redis_fail_time
    if _redis_client is not None:
        try:
            _redis_client.ping()
            return _redis_client
        except Exception:
            logger.warning("MCP nonce store: Redis connection lost, will retry")
            _redis_client = None
            _redis_fail_time = time.monotonic()
            return None
    # Back off after recent failure
    if _redis_fail_time and (time.monotonic() - _redis_fail_time) < _REDIS_RETRY_INTERVAL:
        return None
    try:
        import redis as redis_lib
        from app.core.config import get_settings
        url = get_settings().redis_url
        client = redis_lib.Redis.from_url(url, decode_responses=True, socket_timeout=1)
        client.ping()
        _redis_client = client
        _redis_fail_time = 0
        logger.info("MCP nonce store: Redis connected (%s)", url)
        return client
    except Exception:
        _redis_fail_time = time.monotonic()
        logger.warning("MCP nonce store: Redis unavailable, falling back to in-process cache")
        return None


def _check_and_record_nonce(nonce: str) -> bool:
    """Check if nonce was already used; record it if not.

    Returns True if nonce is fresh (not replayed), False if replayed.
    Uses Redis SETNX+EX for cross-process safety when available,
    falls back to in-process dict otherwise.
    """
    r = _get_redis()
    if r is not None:
        try:
            # SET NX returns True only if key was created (nonce is fresh)
            key = f"{_NONCE_KEY_PREFIX}{nonce}"
            return bool(r.set(key, "1", nx=True, ex=_NONCE_TTL))
        except Exception:
            global _redis_client, _redis_fail_time
            logger.warning("Redis nonce check failed, entering backoff")
            _redis_client = None
            _redis_fail_time = time.monotonic()

    # Fallback: in-process dict
    now = time.time()
    # Cleanup expired
    expired = [k for k, v in _nonce_cache_local.items() if v < now]
    for k in expired:
        del _nonce_cache_local[k]

    if nonce in _nonce_cache_local:
        return False
    _nonce_cache_local[nonce] = now + _NONCE_TTL
    return True


def compute_signature(
    *,
    secret: str,
    tool_name: str,
    im_platform: str,
    im_user_id: str,
    source_skill: str,
    timestamp: str,
    nonce: str,
    arguments: dict,
) -> str:
    """Compute HMAC-SHA256 signature per canonical spec."""
    canonical_json = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    args_hash = hashlib.sha256(canonical_json.encode()).hexdigest()
    string_to_sign = "\n".join([
        tool_name, im_platform, im_user_id, source_skill,
        timestamp, nonce, args_hash,
    ])
    return hmac.new(
        secret.encode(), string_to_sign.encode(), hashlib.sha256
    ).hexdigest()


def _try_rewrite_tool_error(resp_body: bytes, rpc_id: Any) -> bytes:
    """Rewrite FastMCP's CallToolResult(isError=True) → canonical JSON-RPC error.

    FastMCP chain: ValueError(json) → ToolError → CallToolResult(isError=True, text=...)
    The text contains "Error executing tool <name>: <our_json>".
    We extract our structured marker and rewrite to:
      {"jsonrpc":"2.0","id":...,"error":{"code":-32001,"message":"...","data":{...}}}
    """
    try:
        resp = json.loads(resp_body)
        result = resp.get("result")
        if not isinstance(result, dict) or not result.get("isError"):
            return resp_body

        content = result.get("content", [])
        if not content:
            return resp_body

        error_text = content[0].get("text", "") if isinstance(content[0], dict) else ""

        # Try to find our JSON marker within the ToolError wrapper text
        json_start = error_text.find("{")
        if json_start != -1:
            try:
                error_data = json.loads(error_text[json_start:])
                if error_data.get("_mcp_error"):
                    # Our structured error — rewrite with specific codes
                    return json.dumps({
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {
                            "code": error_data["rpc_code"],
                            "message": error_data.get("message", error_data["error_code"]),
                            "data": {
                                "error_code": error_data["error_code"],
                                "result_status": error_data.get("result_status"),
                            },
                        },
                    }).encode()
            except (json.JSONDecodeError, KeyError):
                pass

        # Fallback: isError=True but no _mcp_error marker (e.g. FastMCP validation
        # errors, unknown tool, etc.) → generic -32002 INTERNAL_ERROR
        logger.error(
            "Unstructured MCP tool error, fallback to INTERNAL_ERROR: %s",
            (error_text or "")[:500],
        )
        return json.dumps({
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {
                "code": -32002,
                "message": "Internal server error",
                "data": {
                    "error_code": "INTERNAL_ERROR",
                    "result_status": "error",
                },
            },
        }).encode()
    except Exception:
        return resp_body


class HmacAuthMiddleware:
    """ASGI middleware for HMAC signature verification on MCP tools/call.

    Request path: validate HMAC signature → inject mcp_meta → forward.
    Response path (tools/call only): rewrite tool errors to JSON-RPC error format.
    """

    def __init__(self, app, secret: str | None = None):
        self.app = app
        self._secret = secret

    def _get_secret(self) -> str:
        if self._secret is not None:
            return self._secret
        from app.core.config import get_settings
        return get_settings().mcp_hmac_secret

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return

        # Read body
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break

        # Try to parse JSON-RPC
        rpc = None
        method = None
        try:
            rpc = json.loads(body)
            method = rpc.get("method")
        except (json.JSONDecodeError, AttributeError):
            pass

        # Non tools/call → pass through without auth
        # But if we couldn't parse JSON at all, reject as malformed
        if rpc is None:
            await self._reject(
                send, "SIGNATURE_MISMATCH",
                im_platform="unknown", im_user_id="unknown",
                mcp_tool_name="unknown", source_skill=None,
                params_hash=hashlib.sha256(body).hexdigest(),
            )
            return

        if method != "tools/call":
            await self._pass_through(scope, body, send)
            return

        # Extract meta for auth
        im_platform = "unknown"
        im_user_id = "unknown"
        mcp_tool_name = "unknown"
        source_skill = None

        try:
            params = rpc.get("params", {})
            meta = params.get("_meta", {})
            im_platform = meta.get("im_platform", "unknown")
            im_user_id = meta.get("im_user_id", "unknown")
            source_skill = meta.get("source_skill")
            mcp_tool_name = params.get("name", "unknown")

            # Validate timestamp
            timestamp = meta.get("gateway_timestamp", "")
            tolerance = 300
            try:
                from app.core.config import get_settings
                tolerance = get_settings().mcp_timestamp_tolerance_sec
            except Exception:
                pass

            try:
                ts = int(timestamp)
            except (ValueError, TypeError):
                ts = 0
            now = int(time.time())
            if abs(now - ts) > tolerance:
                await self._reject(
                    send, "TIMESTAMP_EXPIRED",
                    im_platform=im_platform, im_user_id=im_user_id,
                    mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                    params_hash=hashlib.sha256(body).hexdigest(),
                )
                return

            # Validate nonce
            nonce = meta.get("gateway_nonce", "")
            if not nonce:
                await self._reject(
                    send, "NONCE_MISSING",
                    im_platform=im_platform, im_user_id=im_user_id,
                    mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                    params_hash=hashlib.sha256(body).hexdigest(),
                )
                return
            # Validate signature first (don't record nonce for invalid sigs)
            arguments = params.get("arguments", {})
            expected_sig = compute_signature(
                secret=self._get_secret(),
                tool_name=mcp_tool_name,
                im_platform=im_platform,
                im_user_id=im_user_id,
                source_skill=source_skill or "",
                timestamp=timestamp,
                nonce=nonce,
                arguments=arguments,
            )
            provided_sig = meta.get("gateway_signature", "")
            if not hmac.compare_digest(expected_sig, provided_sig):
                await self._reject(
                    send, "SIGNATURE_MISMATCH",
                    im_platform=im_platform, im_user_id=im_user_id,
                    mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                    params_hash=hashlib.sha256(body).hexdigest(),
                )
                return

            # Atomic check+record nonce (Redis SETNX or local fallback)
            if not _check_and_record_nonce(nonce):
                await self._reject(
                    send, "NONCE_REPLAYED",
                    im_platform=im_platform, im_user_id=im_user_id,
                    mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                    params_hash=hashlib.sha256(body).hexdigest(),
                )
                return

            # Inject meta into scope state AND contextvar for downstream tools
            mcp_meta = {
                "im_platform": im_platform,
                "im_user_id": im_user_id,
                "source_skill": source_skill,
                "tool_name": mcp_tool_name,
            }
            scope.setdefault("state", {})
            scope["state"]["mcp_meta"] = mcp_meta

            # Set contextvar for tool functions (FastMCP doesn't expose ASGI scope)
            from app.mcp.tools import mcp_meta_var
            mcp_meta_var.set(mcp_meta)

        except Exception:
            # Malformed request — reject
            await self._reject(
                send, "SIGNATURE_MISMATCH",
                im_platform=im_platform, im_user_id=im_user_id,
                mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                params_hash=hashlib.sha256(body).hexdigest(),
            )
            return

        # Strip transport-only auth metadata before forwarding to FastMCP.
        # FastMCP's CallToolRequest schema does not accept extra top-level
        # params fields like "_meta".
        forward_body = body
        try:
            if isinstance(rpc, dict):
                forward_rpc = dict(rpc)
                forward_params = forward_rpc.get("params", {})
                if isinstance(forward_params, dict) and "_meta" in forward_params:
                    cleaned_params = dict(forward_params)
                    cleaned_params.pop("_meta", None)
                    forward_rpc["params"] = cleaned_params
                    forward_body = json.dumps(forward_rpc).encode()
        except Exception:
            forward_body = body

        # Pass through with response rewriting for tools/call errors
        rpc_id = rpc.get("id")
        await self._pass_through_with_rewrite(scope, forward_body, rpc_id, send)

    async def _pass_through(self, scope, body: bytes, send):
        """Forward request to downstream app with cached body (no response rewriting)."""
        body_sent = False

        async def cached_receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, cached_receive, send)

    async def _pass_through_with_rewrite(self, scope, body: bytes, rpc_id: Any, send):
        """Forward tools/call request; intercept response to rewrite errors.

        Buffers the downstream response, checks for our _mcp_error marker,
        and rewrites to canonical JSON-RPC error format if needed.
        """
        body_sent = False
        response_start_event = None
        response_body_parts: list[bytes] = []

        async def cached_receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def capture_send(event):
            nonlocal response_start_event
            if event["type"] == "http.response.start":
                response_start_event = event
            elif event["type"] == "http.response.body":
                response_body_parts.append(event.get("body", b""))
                if not event.get("more_body", False):
                    # Full response received — attempt rewrite
                    original = b"".join(response_body_parts)
                    rewritten = _try_rewrite_tool_error(original, rpc_id)
                    # Send start with updated content-length
                    headers = [
                        h for h in (response_start_event or {}).get("headers", [])
                        if h[0] not in (b"content-length", b"content-type")
                    ]
                    headers.extend([
                        [b"content-type", b"application/json"],
                        [b"content-length", str(len(rewritten)).encode()],
                    ])
                    await send({
                        "type": "http.response.start",
                        "status": (response_start_event or {}).get("status", 200),
                        "headers": headers,
                    })
                    await send({
                        "type": "http.response.body",
                        "body": rewritten,
                    })

        await self.app(scope, cached_receive, capture_send)

    async def _reject(self, send, error_code: str, **audit_kwargs):
        """Send 401 + write audit."""
        try:
            write_audit_log_safe(
                result_status="auth_failed",
                error_code=error_code,
                **audit_kwargs,
            )
        except Exception:
            logger.exception("Audit write failed during auth rejection (non-blocking)")

        resp_body = json.dumps({"error_code": error_code}).encode()
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                [b"content-type", b"application/json"],
                [b"content-length", str(len(resp_body)).encode()],
            ],
        })
        await send({
            "type": "http.response.body",
            "body": resp_body,
        })
