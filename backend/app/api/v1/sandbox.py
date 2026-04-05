from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_db
from app.core.database import fetch_one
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


@router.get("/runs/latest")
def get_latest_sandbox_run(
    skill_version_id: str = Query(...),
    conn=Depends(get_db),
):
    """Return the latest sandbox run for a given skill version, or null."""
    row = fetch_one(
        conn,
        """
        SELECT sandbox_run_id, skill_version_id, test_file_id,
               run_mode, passed, response_json, created_at
        FROM sandbox_runs
        WHERE skill_version_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_version_id,),
    )
    if not row:
        return ok(None)
    result = dict(row)
    try:
        result["response"] = json.loads(result.pop("response_json"))
    except (json.JSONDecodeError, KeyError):
        result["response"] = {}
    result["passed"] = bool(int(result.get("passed", 0)))
    return ok(result)
