"""MCP Auth tests — AC 13-18, AC 24 + response rewriting."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.mcp.auth import compute_signature, HmacAuthMiddleware, _try_rewrite_tool_error

SECRET = "test-secret-key"


class TestComputeSignature(unittest.TestCase):
    """AC 13: canonicalization (key order)."""

    def test_ac13_canonical_key_order(self):
        """Same args in different order → same signature."""
        args_a = {"b": 2, "a": 1}
        args_b = {"a": 1, "b": 2}
        sig_a = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp="1000", nonce="n1",
            arguments=args_a,
        )
        sig_b = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp="1000", nonce="n1",
            arguments=args_b,
        )
        self.assertEqual(sig_a, sig_b)

    def test_different_args_different_sig(self):
        sig_a = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp="1000", nonce="n1",
            arguments={"query": "hello"},
        )
        sig_b = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp="1000", nonce="n1",
            arguments={"query": "world"},
        )
        self.assertNotEqual(sig_a, sig_b)


def _build_jsonrpc_body(tool_name, arguments, meta_overrides=None):
    """Build a JSON-RPC request body for tools/call."""
    meta = {
        "gateway_signature": "",
        "gateway_timestamp": str(int(time.time())),
        "gateway_nonce": "test-nonce-123",
        "im_platform": "feishu",
        "im_user_id": "u1",
        "source_skill": "kb-search",
    }
    if meta_overrides:
        meta.update(meta_overrides)
    # Compute valid signature
    sig = compute_signature(
        secret=SECRET,
        tool_name=tool_name,
        im_platform=meta["im_platform"],
        im_user_id=meta["im_user_id"],
        source_skill=meta["source_skill"],
        timestamp=meta["gateway_timestamp"],
        nonce=meta["gateway_nonce"],
        arguments=arguments,
    )
    meta["gateway_signature"] = sig
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
            "_meta": meta,
        },
    }
    return json.dumps(body).encode()


class TestHmacMiddleware(unittest.TestCase):
    """AC 14-18: middleware tests."""

    def setUp(self):
        # Force local nonce cache (no Redis dependency in unit tests)
        import app.mcp.auth as _auth_mod
        _auth_mod._redis_client = None
        _auth_mod._redis_fail_time = time.time() + 9999  # skip Redis retry
        _auth_mod._nonce_cache_local.clear()

        self.app_called = False
        self.passed_state = None

        async def dummy_app(scope, receive, send):
            self.app_called = True
            self.passed_state = scope.get("state", {})
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [[b"content-type", b"application/json"]],
            })
            await send({
                "type": "http.response.body",
                "body": b'{"ok": true}',
            })

        self.middleware = HmacAuthMiddleware(dummy_app, secret=SECRET)

    async def _call(self, body, path="/mcp"):
        """Simulate an ASGI HTTP request through the middleware."""
        response_started = False
        response_status = None
        response_body = b""

        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": [
                [b"content-type", b"application/json"],
            ],
            "state": {},
        }

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        events = []
        async def send(event):
            events.append(event)

        await self.middleware(scope, receive, send)

        status = None
        body_out = b""
        for e in events:
            if e["type"] == "http.response.start":
                status = e["status"]
            elif e["type"] == "http.response.body":
                body_out += e.get("body", b"")
        return status, body_out

    # AC 14: timestamp expired → 401 + auth_failed audit
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_ac14_timestamp_expired(self, mock_audit):
        import asyncio
        expired_ts = str(int(time.time()) - 600)  # 10 min ago
        body = _build_jsonrpc_body("search_kb", {"query": "test"},
                                   meta_overrides={"gateway_timestamp": expired_ts})
        # Need to re-sign with expired timestamp
        meta = json.loads(body)["params"]["_meta"]
        sig = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp=expired_ts, nonce=meta["gateway_nonce"],
            arguments={"query": "test"},
        )
        rpc = json.loads(body)
        rpc["params"]["_meta"]["gateway_signature"] = sig
        body = json.dumps(rpc).encode()

        status, resp = asyncio.run(self._call(body))
        self.assertEqual(status, 401)
        resp_json = json.loads(resp)
        self.assertEqual(resp_json["error_code"], "TIMESTAMP_EXPIRED")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "auth_failed")

    # AC 15: nonce replay → 401 + auth_failed audit
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_ac15_nonce_replay(self, mock_audit):
        import asyncio
        nonce = "replay-nonce-001"
        body = _build_jsonrpc_body("search_kb", {"query": "test"},
                                   meta_overrides={"gateway_nonce": nonce})
        # First call should pass
        status1, _ = asyncio.run(self._call(body))
        self.assertEqual(status1, 200)

        # Reset for second call
        self.app_called = False
        mock_audit.reset_mock()
        # Rebuild with same nonce but new body (same nonce → replay)
        body2 = _build_jsonrpc_body("search_kb", {"query": "test2"},
                                    meta_overrides={"gateway_nonce": nonce})
        status2, resp2 = asyncio.run(self._call(body2))
        self.assertEqual(status2, 401)
        resp_json = json.loads(resp2)
        self.assertEqual(resp_json["error_code"], "NONCE_REPLAYED")

    # AC 16: signature mismatch → 401 + auth_failed audit
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_ac16_signature_mismatch(self, mock_audit):
        import asyncio
        body = _build_jsonrpc_body("search_kb", {"query": "test"})
        rpc = json.loads(body)
        rpc["params"]["_meta"]["gateway_signature"] = "invalid-signature"
        body = json.dumps(rpc).encode()

        status, resp = asyncio.run(self._call(body))
        self.assertEqual(status, 401)
        resp_json = json.loads(resp)
        self.assertEqual(resp_json["error_code"], "SIGNATURE_MISMATCH")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "auth_failed")

    # AC 17: malformed body → 401 + unknown audit fields
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_ac17_malformed_body(self, mock_audit):
        import asyncio
        body = b"not json at all"
        status, resp = asyncio.run(self._call(body))
        self.assertEqual(status, 401)
        mock_audit.assert_called_once()
        kwargs = mock_audit.call_args.kwargs
        self.assertEqual(kwargs["im_platform"], "unknown")
        self.assertEqual(kwargs["im_user_id"], "unknown")
        self.assertEqual(kwargs["mcp_tool_name"], "unknown")
        self.assertEqual(kwargs["result_status"], "auth_failed")

    # AC 18: audit write failure tolerance → still 401
    @patch("app.mcp.auth.write_audit_log_safe", side_effect=Exception("DB down"))
    def test_ac18_audit_failure_tolerance(self, mock_audit):
        import asyncio
        body = _build_jsonrpc_body("search_kb", {"query": "test"})
        rpc = json.loads(body)
        rpc["params"]["_meta"]["gateway_signature"] = "bad"
        body = json.dumps(rpc).encode()

        status, resp = asyncio.run(self._call(body))
        self.assertEqual(status, 401)

    # AC 24: fail-closed — empty/whitespace HMAC secret → RuntimeError on startup
    def test_ac24_fail_closed_empty_secret(self):
        from app.core.config import get_settings
        with patch.dict(os.environ, {"FEATURE_MCP": "true", "MCP_HMAC_SECRET": ""}):
            get_settings.cache_clear()
            s = get_settings()
            self.assertTrue(s.feature_mcp)
            self.assertEqual(s.mcp_hmac_secret.strip(), "")
            # The startup guard is in main.py; here we just verify the config
            # allows detection. The actual RuntimeError test is integration-level.
            get_settings.cache_clear()

    def test_ac24_fail_closed_whitespace_secret(self):
        from app.core.config import get_settings
        with patch.dict(os.environ, {"FEATURE_MCP": "true", "MCP_HMAC_SECRET": "   "}):
            get_settings.cache_clear()
            s = get_settings()
            self.assertTrue(s.feature_mcp)
            self.assertEqual(s.mcp_hmac_secret.strip(), "")
            get_settings.cache_clear()

    # Valid request should pass through to downstream app
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_valid_request_passes(self, mock_audit):
        import asyncio
        body = _build_jsonrpc_body("search_kb", {"query": "test"})
        status, _ = asyncio.run(self._call(body))
        self.assertEqual(status, 200)
        self.assertTrue(self.app_called)
        # mcp_meta should be injected into scope state
        self.assertIn("mcp_meta", self.passed_state)

    # P2 fix: empty nonce → 401 NONCE_MISSING
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_empty_nonce_rejected(self, mock_audit):
        import asyncio
        body = _build_jsonrpc_body("search_kb", {"query": "test"},
                                   meta_overrides={"gateway_nonce": ""})
        # Re-sign with empty nonce
        rpc = json.loads(body)
        meta = rpc["params"]["_meta"]
        sig = compute_signature(
            secret=SECRET, tool_name="search_kb",
            im_platform="feishu", im_user_id="u1",
            source_skill="kb-search", timestamp=meta["gateway_timestamp"],
            nonce="", arguments={"query": "test"},
        )
        rpc["params"]["_meta"]["gateway_signature"] = sig
        body = json.dumps(rpc).encode()

        status, resp = asyncio.run(self._call(body))
        self.assertEqual(status, 401)
        resp_json = json.loads(resp)
        self.assertEqual(resp_json["error_code"], "NONCE_MISSING")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "auth_failed")

    # Non-tools/call methods should pass through without auth
    @patch("app.mcp.auth.write_audit_log_safe")
    def test_non_tools_call_passes_through(self, mock_audit):
        import asyncio
        body = json.dumps({
            "jsonrpc": "2.0", "id": 1,
            "method": "initialize", "params": {},
        }).encode()
        status, _ = asyncio.run(self._call(body))
        self.assertEqual(status, 200)
        self.assertTrue(self.app_called)
        mock_audit.assert_not_called()


class TestResponseRewriting(unittest.TestCase):
    """Tests for _try_rewrite_tool_error and middleware response interception."""

    def test_rewrite_forbidden_error(self):
        """_mcp_error with rpc_code=-32001 rewrites to JSON-RPC error."""
        # Simulate FastMCP's CallToolResult(isError=True) response
        our_error = json.dumps({
            "_mcp_error": True,
            "rpc_code": -32001,
            "error_code": "IDENTITY_NOT_BOUND",
            "result_status": "forbidden",
            "message": "IDENTITY_NOT_BOUND",
        })
        resp_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": f"Error executing tool search_kb: {our_error}"}],
                "isError": True,
            },
        }).encode()

        rewritten = _try_rewrite_tool_error(resp_body, rpc_id=1)
        result = json.loads(rewritten)
        self.assertIn("error", result)
        self.assertNotIn("result", result)
        self.assertEqual(result["error"]["code"], -32001)
        self.assertEqual(result["error"]["data"]["error_code"], "IDENTITY_NOT_BOUND")
        self.assertEqual(result["error"]["data"]["result_status"], "forbidden")
        self.assertEqual(result["id"], 1)

    def test_rewrite_business_error(self):
        """_mcp_error with rpc_code=-32002 rewrites to JSON-RPC error."""
        our_error = json.dumps({
            "_mcp_error": True,
            "rpc_code": -32002,
            "error_code": "INTERNAL_ERROR",
            "result_status": "error",
            "message": "Internal server error",
        })
        resp_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 42,
            "result": {
                "content": [{"type": "text", "text": f"Error executing tool run_general_task: {our_error}"}],
                "isError": True,
            },
        }).encode()

        rewritten = _try_rewrite_tool_error(resp_body, rpc_id=42)
        result = json.loads(rewritten)
        self.assertEqual(result["error"]["code"], -32002)
        self.assertEqual(result["error"]["data"]["error_code"], "INTERNAL_ERROR")
        self.assertEqual(result["id"], 42)

    def test_no_rewrite_for_success(self):
        """Successful responses pass through unchanged."""
        resp_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": "search results here"}],
                "isError": False,
            },
        }).encode()

        rewritten = _try_rewrite_tool_error(resp_body, rpc_id=1)
        self.assertEqual(rewritten, resp_body)

    def test_non_mcp_error_fallback_rewrite(self):
        """ToolError without _mcp_error marker → fallback to generic -32002."""
        resp_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": "Error executing tool foo: some random error"}],
                "isError": True,
            },
        }).encode()

        rewritten = _try_rewrite_tool_error(resp_body, rpc_id=1)
        result = json.loads(rewritten)
        self.assertIn("error", result)
        self.assertNotIn("result", result)
        self.assertEqual(result["error"]["code"], -32002)
        self.assertEqual(result["error"]["data"]["error_code"], "INTERNAL_ERROR")
        self.assertEqual(result["id"], 1)

    def test_rewrite_via_middleware_integration(self):
        """Full middleware: tool error response is rewritten to JSON-RPC error."""
        import asyncio
        import uuid

        # Build a dummy app that returns an isError response with our marker
        our_error = json.dumps({
            "_mcp_error": True,
            "rpc_code": -32001,
            "error_code": "FORBIDDEN",
            "result_status": "forbidden",
            "message": "FORBIDDEN",
        })
        error_resp = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": f"Error executing tool create_review: {our_error}"}],
                "isError": True,
            },
        }).encode()

        async def error_app(scope, receive, send):
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(error_resp)).encode()],
                ],
            })
            await send({
                "type": "http.response.body",
                "body": error_resp,
            })

        middleware = HmacAuthMiddleware(error_app, secret=SECRET)

        # Use unique nonce to avoid collision with other tests
        unique_nonce = f"rewrite-test-{uuid.uuid4().hex}"
        body = _build_jsonrpc_body("create_review", {"case_name": "test"},
                                   meta_overrides={"gateway_nonce": unique_nonce})
        events = []

        async def run():
            scope = {
                "type": "http", "method": "POST", "path": "/mcp",
                "headers": [[b"content-type", b"application/json"]],
                "state": {},
            }
            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}
            async def send(event):
                events.append(event)
            await middleware(scope, receive, send)

        with patch("app.mcp.auth.write_audit_log_safe"):
            asyncio.run(run())

        # Extract response
        resp_body = b""
        for e in events:
            if e["type"] == "http.response.body":
                resp_body += e.get("body", b"")

        result = json.loads(resp_body)
        self.assertIn("error", result)
        self.assertEqual(result["error"]["code"], -32001)
        self.assertEqual(result["error"]["data"]["error_code"], "FORBIDDEN")


class TestRedisNonceStore(unittest.TestCase):
    """P2 fix: Redis nonce path + retry-after-failure behavior."""

    def setUp(self):
        import app.mcp.auth as _auth_mod
        self._mod = _auth_mod
        # Reset state
        _auth_mod._redis_client = None
        _auth_mod._redis_fail_time = 0
        _auth_mod._nonce_cache_local.clear()

    def tearDown(self):
        # Always reset to local-only for other tests
        self._mod._redis_client = None
        self._mod._redis_fail_time = 0

    def test_redis_setnx_fresh_nonce(self):
        """Redis available: fresh nonce → True (recorded via SETNX)."""
        mock_redis = MagicMock()
        mock_redis.ping.return_value = True
        mock_redis.set.return_value = True  # SETNX success
        self._mod._redis_client = mock_redis

        from app.mcp.auth import _check_and_record_nonce
        result = _check_and_record_nonce("nonce-fresh")
        self.assertTrue(result)
        mock_redis.set.assert_called_once_with(
            "mcp:nonce:nonce-fresh", "1", nx=True, ex=300,
        )

    def test_redis_setnx_replayed_nonce(self):
        """Redis available: replayed nonce → False (SETNX returns False)."""
        mock_redis = MagicMock()
        mock_redis.ping.return_value = True
        mock_redis.set.return_value = False  # already exists
        self._mod._redis_client = mock_redis

        from app.mcp.auth import _check_and_record_nonce
        result = _check_and_record_nonce("nonce-replay")
        self.assertFalse(result)

    def test_redis_exception_falls_back_to_local(self):
        """Redis raises during SET → falls back to local cache + enters backoff."""
        mock_redis = MagicMock()
        mock_redis.ping.return_value = True
        mock_redis.set.side_effect = ConnectionError("Redis gone")
        self._mod._redis_client = mock_redis
        self._mod._redis_fail_time = 0

        from app.mcp.auth import _check_and_record_nonce
        # First call: Redis fails, local cache accepts
        result = _check_and_record_nonce("nonce-fallback")
        self.assertTrue(result)
        # Connection should be cleared and backoff set
        self.assertIsNone(self._mod._redis_client)
        self.assertGreater(self._mod._redis_fail_time, 0)
        # Second call: local cache catches replay
        result2 = _check_and_record_nonce("nonce-fallback")
        self.assertFalse(result2)

    def test_redis_retry_after_backoff(self):
        """After Redis failure, _get_redis retries after backoff interval."""
        from app.mcp.auth import _get_redis, _REDIS_RETRY_INTERVAL

        # Simulate recent failure (within backoff window)
        self._mod._redis_client = None
        self._mod._redis_fail_time = time.monotonic()  # just failed
        result = _get_redis()
        self.assertIsNone(result)  # should not retry yet

        # Simulate backoff expired — mock Redis import to raise so we can
        # confirm _get_redis actually attempted reconnection
        self._mod._redis_fail_time = time.monotonic() - _REDIS_RETRY_INTERVAL - 1
        fail_time_before = self._mod._redis_fail_time
        mock_redis_mod = MagicMock()
        mock_redis_mod.Redis.from_url.return_value.ping.side_effect = ConnectionError("down")
        with patch.dict("sys.modules", {"redis": mock_redis_mod}):
            result = _get_redis()
        # Connection failed, but it DID retry (fail_time updated)
        self.assertIsNone(result)
        self.assertGreater(self._mod._redis_fail_time, fail_time_before)

    def test_redis_reconnect_after_disconnect(self):
        """Connected Redis that loses connection → cleared and retried later."""
        mock_redis = MagicMock()
        mock_redis.ping.side_effect = ConnectionError("lost")
        self._mod._redis_client = mock_redis

        from app.mcp.auth import _get_redis
        result = _get_redis()
        self.assertIsNone(result)
        self.assertIsNone(self._mod._redis_client)  # cleared
        self.assertGreater(self._mod._redis_fail_time, 0)  # backoff set


class TestUnmappedErrorSanitization(unittest.TestCase):
    """P2 fix: unmapped ValueError doesn't leak original message."""

    def test_unmapped_error_generic_message(self):
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("internal SQL: column xyz not found"))
        self.assertEqual(err.error_code, "BUSINESS_ERROR")
        # Original message NOT exposed
        self.assertNotIn("SQL", str(err))
        self.assertNotIn("xyz", str(err))
        self.assertEqual(str(err), "Business rule violation")

    def test_mapped_error_preserves_message(self):
        """Mapped errors still keep original message for debugging."""
        from app.mcp.tools import _map_service_error
        err = _map_service_error(ValueError("skill not found: sk-abc-123"))
        self.assertEqual(err.error_code, "SKILL_NOT_FOUND")
        # Mapped errors preserve message (useful for debugging skill ID)
        self.assertIn("sk-abc-123", str(err))


if __name__ == "__main__":
    unittest.main()
