from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db
from app.schemas.common import ok
from app.schemas.sandbox import SandboxRunRequest
from app.services.sandbox_service import run_sandbox

router = APIRouter(prefix="/sandbox", tags=["sandbox"])


@router.post("/runs")
def create_sandbox_run(payload: SandboxRunRequest, conn=Depends(get_db)):
    try:
        result = run_sandbox(conn, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok(result)
