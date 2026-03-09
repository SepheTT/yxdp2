"""Runtime tests for hmac-proxy — requires aiohttp (run in proxy venv or CI).

These tests are NOT auto-discovered by `backend/tests/` unittest discovery
because they live in `infra/hmac-proxy/` and require aiohttp (not in backend venv).

Run explicitly (local python env):
    cd infra/hmac-proxy
    pip install aiohttp pytest pytest-aiohttp
    MCP_UPSTREAM_URL=http://localhost:8000/mcp MCP_HMAC_SECRET=test pytest test_proxy.py -q

Run explicitly (Docker, no host deps):
    docker build -t yxdp2-hmac-proxy-test -f infra/hmac-proxy/Dockerfile.test infra/hmac-proxy
    docker run --rm yxdp2-hmac-proxy-test

CI integration: add a step that executes the dedicated test image above.
"""
from __future__ import annotations

import os

# Set required env vars before importing proxy module
os.environ.setdefault("MCP_UPSTREAM_URL", "http://localhost:8000/mcp")
os.environ.setdefault("MCP_HMAC_SECRET", "test-secret")

from aiohttp.test_utils import AioHTTPTestCase

from proxy import MAX_CLIENT_BODY_BYTES, create_app


class TestHealthEndpoint(AioHTTPTestCase):
    """Runtime test: GET /health returns 200 with {"status": "ok"}."""

    async def get_application(self):
        return create_app()

    async def test_health_returns_ok(self):
        resp = await self.client.request("GET", "/health")
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertEqual(data, {"status": "ok"})

    async def test_health_content_type_is_json(self):
        resp = await self.client.request("GET", "/health")
        self.assertIn("application/json", resp.content_type)

    async def test_client_max_size_allows_large_upload_payloads(self):
        self.assertEqual(self.app._client_max_size, MAX_CLIENT_BODY_BYTES)
        self.assertGreaterEqual(self.app._client_max_size, 16 * 1024 * 1024)


if __name__ == "__main__":
    import unittest
    unittest.main()
