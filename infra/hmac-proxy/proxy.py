"""HMAC signing proxy for nanobot → yxdp2 MCP Server.

Intercepts JSON-RPC tools/call requests from nanobot,
injects _meta fields with HMAC-SHA256 signature, forwards to backend.
Non-tools/call requests are passed through unchanged.
"""

import hashlib
import hmac
import json
import logging
import os
import time
import uuid

from aiohttp import web, ClientSession, ClientTimeout

logger = logging.getLogger("hmac-proxy")

# Config from env
UPSTREAM = os.environ["MCP_UPSTREAM_URL"]  # http://backend:8000/mcp
SECRET = os.environ["MCP_HMAC_SECRET"]
if not SECRET:
    raise SystemExit("FATAL: MCP_HMAC_SECRET is empty, refusing to start")

IM_PLATFORM = os.environ.get("IM_PLATFORM", "nanobot")
IM_USER_ID = os.environ.get("IM_USER_ID", "gateway")

# Reverse mapping: tool_name → source_skill
# Mirrors backend/app/mcp/tool_gate.py SOURCE_SKILL_MATRIX (only GLOBAL_WHITELIST tools)
# list_skills not in GLOBAL_WHITELIST (default off), so not mapped
TOOL_TO_SKILL = {
    "create_review": "review-assistant",
    "get_review_status": "review-assistant",
    "get_review_report": "review-assistant",
    "list_reviews": "review-assistant",
    "list_analysis_skills": "review-assistant",
    "search_kb": "kb-search",
    "run_general_task": "general-task",
    "get_general_task_status": "general-task",
    "list_available_skills": "general-task",
    "upload_file": "general-task",
}

UPSTREAM_TIMEOUT = ClientTimeout(total=30)
MAX_CLIENT_BODY_BYTES = int(os.environ.get("PROXY_MAX_BODY_BYTES", str(16 * 1024 * 1024)))


def compute_signature(tool_name, arguments, source_skill, ts, nonce):
    """Compute HMAC-SHA256 signature matching backend auth.py."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    args_hash = hashlib.sha256(canonical.encode()).hexdigest()
    string_to_sign = "\n".join(
        [tool_name, IM_PLATFORM, IM_USER_ID, source_skill, ts, nonce, args_hash]
    )
    return hmac.new(SECRET.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()


def _jsonrpc_error(rpc_id, code, message, *, http_status=502):
    """Build a JSON-RPC error response."""
    err = {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "error": {"code": code, "message": message},
    }
    return web.Response(
        body=json.dumps(err).encode(), status=http_status, content_type="application/json"
    )


async def _forward(body: bytes, rpc_id=None) -> web.Response:
    """Forward raw body to upstream with timeout + error handling."""
    try:
        async with session.post(
            UPSTREAM,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=UPSTREAM_TIMEOUT,
        ) as resp:
            return web.Response(
                body=await resp.read(),
                status=resp.status,
                content_type="application/json",
            )
    except Exception as exc:
        logger.error("upstream error: %s", exc)
        return _jsonrpc_error(rpc_id, -32603, "upstream unavailable")


async def handle(request):
    body = await request.read()
    try:
        rpc = json.loads(body)
    except json.JSONDecodeError:
        return await _forward(body)

    # Non-dict JSON body (e.g. [] or scalar) — pass through
    if not isinstance(rpc, dict):
        return await _forward(body)

    rpc_id = rpc.get("id")

    if rpc.get("method") != "tools/call":
        return await _forward(body, rpc_id)

    # Defensive: params must be dict
    params = rpc.get("params", {})
    if not isinstance(params, dict):
        return _jsonrpc_error(rpc_id, -32600, "invalid params", http_status=400)

    tool_name = params.get("name", "")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        arguments = {}
    source_skill = TOOL_TO_SKILL.get(tool_name, "general-task")
    ts = str(int(time.time()))
    nonce = str(uuid.uuid4())
    sig = compute_signature(tool_name, arguments, source_skill, ts, nonce)

    params["_meta"] = {
        "im_platform": IM_PLATFORM,
        "im_user_id": IM_USER_ID,
        "source_skill": source_skill,
        "gateway_timestamp": ts,
        "gateway_nonce": nonce,
        "gateway_signature": sig,
    }
    rpc["params"] = params

    return await _forward(json.dumps(rpc).encode(), rpc_id)


session = None


async def on_startup(app):
    global session
    session = ClientSession(timeout=UPSTREAM_TIMEOUT)


async def on_cleanup(app):
    if session is not None:
        await session.close()


async def health(request):
    return web.json_response({"status": "ok"})


def create_app() -> web.Application:
    app = web.Application(client_max_size=MAX_CLIENT_BODY_BYTES)
    app.router.add_get("/health", health)
    app.router.add_post("/", handle)
    app.router.add_post("/{path:.*}", handle)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


app = create_app()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(app, port=int(os.environ.get("PROXY_PORT", "9000")))
