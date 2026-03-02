from __future__ import annotations

import logging
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.audits import router as audits_router
from app.api.v1.general_tasks import router as general_tasks_router
from app.api.v1.market import router as market_router
from app.api.v1.files import router as files_router
from app.api.v1.kb import router as kb_router
from app.api.v1.reviews import router as reviews_router
from app.api.v1.sandbox import router as sandbox_router
from app.api.v1.skills import router as skills_router
from app.core.config import get_settings
from app.core.database import close_pool, get_conn, init_db, init_pool
from app.retrieval.pg_qdrant_stack import require_stack_or_raise
from app.services.bootstrap import ensure_seed_data
from app.services.kb_service import ensure_kb_chunk_index, sync_external_kb_index

logger = logging.getLogger(__name__)

settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _sync_kb_background() -> None:
    """Run KB sync in background thread to avoid blocking startup."""
    try:
        with get_conn() as conn:
            synced = sync_external_kb_index(conn)
            conn.commit()
        if synced:
            logger.info("Background KB sync completed: %d chunks pushed", synced)
    except Exception:
        logger.exception("Background KB sync failed")


@app.on_event("startup")
def startup() -> None:
    init_pool()
    init_db()
    require_stack_or_raise()
    with get_conn() as conn:
        ensure_seed_data(conn)
        ensure_kb_chunk_index(conn, force=False)
        conn.commit()
    threading.Thread(target=_sync_kb_background, daemon=True).start()

    # MCP integration (feature-gated, fail-closed, idempotent)
    if get_settings().feature_mcp:
        if not get_settings().mcp_hmac_secret.strip():
            raise RuntimeError(
                "FEATURE_MCP=true but MCP_HMAC_SECRET is empty. "
                "Refusing to start without HMAC secret (fail-closed). "
                "Set MCP_HMAC_SECRET or disable FEATURE_MCP."
            )
        if not getattr(app.state, "mcp_mounted", False):
            from app.mcp.server import create_mcp_app
            app.mount("/mcp", create_mcp_app())
            app.state.mcp_mounted = True
            logger.info("MCP endpoint mounted at /mcp")


@app.on_event("shutdown")
def shutdown() -> None:
    from app.services.general_task_service import _EXECUTOR
    _EXECUTOR.shutdown(wait=False)
    close_pool()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(files_router, prefix=settings.api_prefix)
app.include_router(reviews_router, prefix=settings.api_prefix)
app.include_router(skills_router, prefix=settings.api_prefix)
app.include_router(kb_router, prefix=settings.api_prefix)
app.include_router(sandbox_router, prefix=settings.api_prefix)
app.include_router(audits_router, prefix=settings.api_prefix)
app.include_router(market_router, prefix=settings.api_prefix)
app.include_router(general_tasks_router, prefix=settings.api_prefix)

if settings.feature_mcp:
    from app.api.v1.nanobot_admin import router as nanobot_router
    from app.api.v1.nanobot_config import router as nanobot_config_router
    app.include_router(nanobot_router, prefix=settings.api_prefix)
    app.include_router(nanobot_config_router, prefix=settings.api_prefix)
