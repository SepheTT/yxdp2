"""MCP Server assembly — FastMCP + HMAC auth middleware."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app.mcp.auth import HmacAuthMiddleware
from app.mcp.tools import register_tools


def create_mcp_app():
    """Create MCP ASGI app with auth middleware."""
    mcp = FastMCP("yxdp2-mcp", stateless_http=True, json_response=True)
    register_tools(mcp)
    mcp_asgi = mcp.streamable_http_app()
    return HmacAuthMiddleware(mcp_asgi)
