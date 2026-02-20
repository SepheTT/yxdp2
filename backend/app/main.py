from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.audits import router as audits_router
from app.api.v1.files import router as files_router
from app.api.v1.kb import router as kb_router
from app.api.v1.reviews import router as reviews_router
from app.api.v1.sandbox import router as sandbox_router
from app.api.v1.skills import router as skills_router
from app.core.config import get_settings
from app.core.database import get_conn, init_db
from app.retrieval.pg_qdrant_stack import require_stack_or_raise, stack_enabled
from app.services.bootstrap import ensure_seed_data
from app.services.kb_service import ensure_kb_chunk_index, sync_external_kb_index

settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    init_db()
    require_stack_or_raise()
    with get_conn() as conn:
        ensure_seed_data(conn)
        ensure_kb_chunk_index(conn, force=False)
        if stack_enabled():
            sync_external_kb_index(conn)
        conn.commit()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(files_router, prefix=settings.api_prefix)
app.include_router(reviews_router, prefix=settings.api_prefix)
app.include_router(skills_router, prefix=settings.api_prefix)
app.include_router(kb_router, prefix=settings.api_prefix)
app.include_router(sandbox_router, prefix=settings.api_prefix)
app.include_router(audits_router, prefix=settings.api_prefix)
