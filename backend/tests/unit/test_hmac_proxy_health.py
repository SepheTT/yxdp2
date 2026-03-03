"""Tests for hmac-proxy /health endpoint registration and cleanup safety.

Since aiohttp is not in the backend venv, we verify proxy.py source code
statically to ensure /health route exists and on_cleanup has null guards.

Limitation: These are static source-code assertions, not runtime route tests.
Runtime coverage is provided by:
  1. Docker Compose healthcheck (python -c urllib.request to :9000/health)
  2. scripts/smoke-test.sh step 3 (curl :9000/health)
  3. infra/hmac-proxy/test_proxy.py runtime test (aiohttp test_utils).
     CI should execute it via infra/hmac-proxy/Dockerfile.test.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path


PROXY_PY = Path(__file__).resolve().parents[3] / "infra" / "hmac-proxy" / "proxy.py"


class TestProxyHealthRoute(unittest.TestCase):
    """Verify proxy.py has a GET /health route returning {"status": "ok"}."""

    @classmethod
    def setUpClass(cls):
        cls.source = PROXY_PY.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)

    def test_health_route_registered(self):
        """app.router.add_get("/health", ...) must be present."""
        self.assertIn('add_get("/health"', self.source,
                      "proxy.py must register GET /health route")

    def test_health_handler_exists(self):
        """async def health(request) must exist."""
        func_names = [
            node.name for node in ast.walk(self.tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        self.assertIn("health", func_names,
                       "proxy.py must define a health() handler")

    def test_health_returns_status_ok(self):
        """health handler body should contain 'status' and 'ok'."""
        self.assertIn('"status"', self.source)
        self.assertIn('"ok"', self.source)

    def test_on_cleanup_has_null_guard(self):
        """on_cleanup must check 'if session is not None' for idempotent close."""
        # Find on_cleanup function source
        in_cleanup = False
        cleanup_lines = []
        for line in self.source.splitlines():
            if "async def on_cleanup" in line:
                in_cleanup = True
            elif in_cleanup and (line and not line.startswith(" ") and not line.startswith("\t")):
                break  # end of function
            if in_cleanup:
                cleanup_lines.append(line)

        cleanup_src = "\n".join(cleanup_lines)
        self.assertIn("session is not None", cleanup_src,
                       "on_cleanup must guard against None session")


if __name__ == "__main__":
    unittest.main()
