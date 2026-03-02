"""HMAC-SHA256 signature verification ASGI middleware for MCP."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Optional

from app.mcp.audit import write_audit_log_safe

logger = logging.getLogger(__name__)

# Nonce cache: {nonce: expiry_timestamp}
_nonce_cache: dict[str, float] = {}
_NONCE_TTL = 300  # 5 minutes


def _cleanup_nonces() -> None:
    """Remove expired nonces."""
    now = time.time()
    expired = [k for k, v in _nonce_cache.items() if v < now]
    for k in expired:
        del _nonce_cache[k]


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


class HmacAuthMiddleware:
    """ASGI middleware for HMAC signature verification on MCP tools/call."""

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
            _cleanup_nonces()
            if nonce in _nonce_cache:
                await self._reject(
                    send, "NONCE_REPLAYED",
                    im_platform=im_platform, im_user_id=im_user_id,
                    mcp_tool_name=mcp_tool_name, source_skill=source_skill,
                    params_hash=hashlib.sha256(body).hexdigest(),
                )
                return

            # Validate signature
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

            # Record nonce
            _nonce_cache[nonce] = time.time() + _NONCE_TTL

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

        # Pass through with cached body
        await self._pass_through(scope, body, send)

    async def _pass_through(self, scope, body: bytes, send):
        """Forward request to downstream app with cached body."""
        body_sent = False

        async def cached_receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, cached_receive, send)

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
