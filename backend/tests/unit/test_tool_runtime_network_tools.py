from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _public_resolver(host: str, port: int, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def _mixed_resolver(host: str, port: int, **_kwargs):
    return [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port)),
    ]


def _dispatch_ctx(*, network_tools_enabled: bool = False) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={},
        network_tools_enabled=network_tools_enabled,
    )


def _run_ctx() -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False)


def _web_catalog() -> dict[str, ToolBuilder]:
    return {
        "web_fetch": ToolBuilder(
            schema={"type": "function", "function": {"name": "web_fetch"}},
            build_executor=lambda _run_ctx, _dispatch_ctx: (
                lambda _args: ToolDispatchResult({"ok": True})
            ),
        ),
        "web_search": ToolBuilder(
            schema={"type": "function", "function": {"name": "web_search"}},
            build_executor=lambda _run_ctx, _dispatch_ctx: (
                lambda _args: ToolDispatchResult({"ok": False, "error": "web_search_not_configured"})
            ),
        ),
    }


def _network_preview_tool_set():
    from app.services.tool_runtime.network_tools import (
        WEB_FETCH_TOOL_NAME,
        WEB_SEARCH_TOOL_NAME,
        display_web_fetch,
        display_web_search,
        redact_web_fetch_trace_payload,
        redact_web_search_trace_payload,
    )
    from app.services.tool_runtime.registry import RuntimeToolSet

    return RuntimeToolSet(
        schemas=[],
        executors={},
        redact_result_table={
            WEB_FETCH_TOOL_NAME: redact_web_fetch_trace_payload,
            WEB_SEARCH_TOOL_NAME: redact_web_search_trace_payload,
        },
        display_table={
            WEB_FETCH_TOOL_NAME: display_web_fetch,
            WEB_SEARCH_TOOL_NAME: display_web_search,
        },
    )


class _FakeResponse:
    def __init__(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None):
        self.status = status
        self._body = body
        self._offset = 0
        self._headers = headers or {}

    def getheader(self, name: str):
        return self._headers.get(name)

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = len(self._body) - self._offset
        chunk = self._body[self._offset:self._offset + size]
        self._offset += len(chunk)
        return chunk


class _FakeConnection:
    responses: list[_FakeResponse] = []

    def __init__(self, *_args, **_kwargs):
        pass

    def request(self, *_args, **_kwargs):
        pass

    def getresponse(self):
        return self.responses.pop(0)

    def close(self):
        pass


class TestNetworkSafety(unittest.TestCase):
    def test_blocks_local_and_private_targets(self):
        from app.services.tool_runtime.network_safety import NetworkSafetyError, validate_public_url

        blocked_urls = [
            "http://localhost/",
            "http://127.0.0.1/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:169.254.169.254]/",
            "http://[fe80::1]/",
            "http://[fd00::1]/",
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "ftp://example.com/",
            "https://user:pass@example.com/",
            "file:///etc/passwd",
            "https://example.com:8443/",
        ]
        for url in blocked_urls:
            with self.subTest(url=url):
                with self.assertRaises(NetworkSafetyError):
                    validate_public_url(url, resolver=_public_resolver)

    def test_public_https_url_is_accepted_with_validated_dns(self):
        from app.services.tool_runtime.network_safety import validate_public_url

        safe = validate_public_url("https://example.com/path?q=1", resolver=_public_resolver)

        self.assertEqual(safe.scheme, "https")
        self.assertEqual(safe.host, "example.com")
        self.assertEqual(safe.port, 443)
        self.assertEqual(safe.resolved_ip, "93.184.216.34")

    def test_hex_like_hostname_is_resolved_as_hostname_not_ip_literal(self):
        from app.services.tool_runtime.network_safety import validate_public_url

        safe = validate_public_url("https://dead.beef/path", resolver=_public_resolver)

        self.assertEqual(safe.host, "dead.beef")
        self.assertEqual(safe.resolved_ip, "93.184.216.34")

    def test_all_resolved_ips_must_be_public(self):
        from app.services.tool_runtime.network_safety import NetworkSafetyError, validate_public_url

        with self.assertRaises(NetworkSafetyError) as ctx:
            validate_public_url("https://example.com/", resolver=_mixed_resolver)

        self.assertEqual(ctx.exception.code, "private_network_target")

    def test_redirect_to_private_ip_is_blocked(self):
        from app.services.tool_runtime.network_safety import NetworkSafetyError, fetch_public_url

        _FakeConnection.responses = [
            _FakeResponse(302, headers={"Location": "http://127.0.0.1/admin"}),
        ]
        with patch("app.services.tool_runtime.network_safety._PinnedHTTPConnection", _FakeConnection):
            with self.assertRaises(NetworkSafetyError) as ctx:
                fetch_public_url("http://example.com/", resolver=_public_resolver)

        self.assertEqual(ctx.exception.code, "private_network_target")

    def test_fetch_extracts_html_text_without_raw_html(self):
        from app.services.tool_runtime.network_safety import fetch_public_url

        _FakeConnection.responses = [
            _FakeResponse(
                200,
                body=b"<html><head><title>Hello</title><script>bad()</script></head><body><h1>World</h1></body></html>",
                headers={"Content-Type": "text/html; charset=utf-8"},
            ),
        ]
        with patch("app.services.tool_runtime.network_safety._PinnedHTTPConnection", _FakeConnection):
            payload = fetch_public_url("http://example.com/", resolver=_public_resolver)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["title"], "Hello")
        self.assertIn("World", payload["text"])
        self.assertNotIn("<h1>", payload["text"])
        self.assertNotIn("bad()", payload["text"])


class TestToolRuntimeNetworkTools(unittest.TestCase):
    def test_registry_rejects_host_network_when_context_gate_is_off(self):
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                [ToolSpec("web_fetch", Realm.HOST_NETWORK, "read", False, False)],
                _web_catalog(),
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(network_tools_enabled=False),
            )
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                [ToolSpec("web_search", Realm.HOST_NETWORK, "read", False, False)],
                _web_catalog(),
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(network_tools_enabled=False),
            )

    def test_registry_allows_host_network_when_context_gate_is_on(self):
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("web_fetch", Realm.HOST_NETWORK, "read", False, False),
                ToolSpec("web_search", Realm.HOST_NETWORK, "read", False, False),
            ],
            _web_catalog(),
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(network_tools_enabled=True),
        )

        self.assertEqual(tool_set.dispatch("web_fetch", {"url": "https://example.com"}).payload, {"ok": True})
        self.assertEqual(
            tool_set.dispatch("web_search", {"query": "PPI evidence"}).payload,
            {"ok": False, "error": "web_search_not_configured"},
        )

    def test_policy_gate_requires_chat_or_skill_grant_and_global_flag(self):
        from app.services.deep_agent_tool_runtime_service import _resolve_network_tools_enabled

        warnings: list[str] = []
        self.assertFalse(_resolve_network_tools_enabled(agent_policy={}, warnings=warnings))
        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_network_tools_enabled=False),
        ):
            self.assertFalse(
                _resolve_network_tools_enabled(
                    agent_policy={"network_enabled": True},
                    warnings=warnings,
                )
            )
        self.assertIn("tool_runtime_network_tools_disabled", warnings)
        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_network_tools_enabled=True),
        ):
            self.assertTrue(
                _resolve_network_tools_enabled(
                    agent_policy={
                        "web_tools_enabled": True,
                        "network_enabled": False,
                    },
                    warnings=[],
                )
            )
            self.assertTrue(
                _resolve_network_tools_enabled(
                    agent_policy={"network_enabled": True},
                    warnings=[],
                )
            )

    def test_build_tool_set_exposes_network_tools_only_when_network_enabled(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx(network_tools_enabled=True)
        ctx.host_conn = object()
        with patch("app.services.deep_agent_tool_runtime_service.is_web_search_provider_enabled", return_value=True):
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=_run_ctx(),
                dispatch_ctx=ctx,
                network_tools_enabled=True,
            )

        self.assertIn("web_fetch", tool_set.executors)
        self.assertIn("web_search", tool_set.executors)

    def test_build_tool_set_hides_web_search_when_provider_disabled(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx(network_tools_enabled=True)
        ctx.host_conn = object()
        with patch("app.services.deep_agent_tool_runtime_service.is_web_search_provider_enabled", return_value=False):
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=_run_ctx(),
                dispatch_ctx=ctx,
                network_tools_enabled=True,
            )

        self.assertIn("web_fetch", tool_set.executors)
        self.assertNotIn("web_search", tool_set.executors)

    def test_web_fetch_executor_returns_block_payload_for_private_url(self):
        from app.services.tool_runtime.network_tools import build_network_tool_catalog

        executor = build_network_tool_catalog()["web_fetch"].build_executor(_run_ctx(), _dispatch_ctx(network_tools_enabled=True))
        payload = executor({"url": "http://127.0.0.1/"}).payload

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "url_not_allowed")
        self.assertEqual(payload["reason"], "private_network_target")
        self.assertEqual(payload["safety_summary"], "DNS 解析到非公网地址")

    def test_web_fetch_blocked_display_and_trace_include_safety_reason(self):
        from app.services.deep_agent_tool_runtime_service import (
            _tool_result_preview_json,
            _tool_runtime_progress_display,
        )

        payload = {
            "ok": False,
            "error": "url_not_allowed",
            "reason": "private_network_target",
            "detail": "resolved IP is not public: 198.18.0.1",
            "safety_summary": "DNS 解析到非公网地址",
            "url": "https://example.com/report",
            "fetched_at": "2026-06-26T00:00:00Z",
        }
        display = _tool_runtime_progress_display(_network_preview_tool_set(), "web_fetch", {"url": payload["url"]}, payload)
        preview = _tool_result_preview_json(_network_preview_tool_set(), "web_fetch", payload)

        self.assertEqual(display["display_title"], "网页无法读取")
        self.assertIn("DNS 解析到非公网地址", display["display_summary"])
        self.assertIn("https://example.com/report", display["display_summary"])
        parsed = json.loads(preview)
        self.assertEqual(parsed["safety_summary"], "DNS 解析到非公网地址")
        self.assertEqual(parsed["detail"], "resolved IP is not public: 198.18.0.1")

    def test_web_search_executor_returns_not_configured_without_provider(self):
        from app.services.tool_runtime.network_tools import build_network_tool_catalog

        executor = build_network_tool_catalog()["web_search"].build_executor(
            _run_ctx(),
            _dispatch_ctx(network_tools_enabled=True),
        )
        payload = executor({"query": "PPI adverse effects", "max_results": 20}).payload

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "web_search_not_configured")
        self.assertEqual(payload["query"], "PPI adverse effects")
        self.assertEqual(payload["max_results"], 10)
        self.assertEqual(payload["results"], [])

    def test_web_search_executor_validates_query_and_clamps_min_results(self):
        from app.services.tool_runtime.network_tools import build_network_tool_catalog

        executor = build_network_tool_catalog()["web_search"].build_executor(
            _run_ctx(),
            _dispatch_ctx(network_tools_enabled=True),
        )

        missing_query = executor({"query": "  "}).payload
        self.assertFalse(missing_query["ok"])
        self.assertEqual(missing_query["error"], "query_required")

        with patch(
            "app.services.tool_runtime.network_tools.run_web_search",
            return_value={"ok": False, "error": "web_search_not_configured", "query": "PPI evidence", "max_results": 1, "results": []},
        ):
            payload = executor({"query": "PPI evidence", "max_results": 0}).payload

        self.assertEqual(payload["max_results"], 1)

    def test_web_search_executor_uses_host_configured_provider(self):
        from app.services.tool_runtime.network_tools import build_network_tool_catalog

        dispatch_ctx = _dispatch_ctx(network_tools_enabled=True)
        dispatch_ctx.host_conn = object()
        executor = build_network_tool_catalog()["web_search"].build_executor(
            _run_ctx(),
            dispatch_ctx,
        )
        with patch(
            "app.services.tool_runtime.network_tools.run_web_search",
            return_value={"ok": True, "query": "PPI adverse effects", "max_results": 3, "results": [{"title": "A", "url": "https://example.com"}]},
        ) as mock_search:
            payload = executor({"query": "PPI adverse effects", "max_results": 3}).payload

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["max_results"], 3)
        mock_search.assert_called_once()

    def test_web_fetch_trace_preview_redacts_fetched_body(self):
        from app.services.deep_agent_tool_runtime_service import _tool_result_preview_json

        body = "SECRET WEB BODY " * 20
        preview = _tool_result_preview_json(
            _network_preview_tool_set(),
            "web_fetch",
            {
                "ok": True,
                "url": "https://example.com/",
                "final_url": "https://example.com/",
                "status_code": 200,
                "content_type": "text/html",
                "title": "Example",
                "text": body,
                "truncated": False,
                "fetched_at": "2026-06-26T00:00:00Z",
            },
        )

        self.assertNotIn("SECRET WEB BODY", preview)
        parsed = json.loads(preview)
        self.assertEqual(parsed["text_chars"], len(body))
        self.assertEqual(parsed["title"], "Example")

    def test_web_search_trace_preview_summarizes_results(self):
        from app.services.deep_agent_tool_runtime_service import _tool_result_preview_json

        preview = _tool_result_preview_json(
            _network_preview_tool_set(),
            "web_search",
            {
                "ok": True,
                "query": "PPI adverse effects",
                "provider": "secret-key",
                "api_base": "https://search.internal",
                "results": [
                    {
                        "title": "A very detailed title",
                        "url": "https://example.com/a",
                        "snippet": "SEARCH RESULT BODY SHOULD NOT BE STORED",
                    }
                ],
                "fetched_at": "2026-06-26T00:00:00Z",
            },
        )

        self.assertNotIn("SEARCH RESULT BODY", preview)
        self.assertNotIn("secret-key", preview)
        self.assertNotIn("https://search.internal", preview)
        parsed = json.loads(preview)
        self.assertEqual(parsed["query"], "PPI adverse effects")
        self.assertEqual(parsed["result_count"], 1)


if __name__ == "__main__":
    unittest.main()
