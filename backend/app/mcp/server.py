"""MCP Server assembly — FastMCP + HMAC auth middleware."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app.mcp.auth import HmacAuthMiddleware
from app.mcp.tools import register_tools


def create_mcp_app():
    """Create MCP ASGI app with auth middleware."""
    # Mounted under /mcp in app.main, so use "/" here to avoid /mcp/mcp double prefix.
    mcp = FastMCP(
        "yxdp2-mcp",
        host="0.0.0.0",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
    )
    register_tools(mcp)
    mcp_asgi = mcp.streamable_http_app()
    return HmacAuthMiddleware(mcp_asgi)
