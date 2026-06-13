"""Read-only runtime diagnostics for platform admins."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok as ok_envelope
from app.services.runtime_diagnostic_service import build_runtime_diagnostic

router = APIRouter(prefix="/platform/runtime-diagnostics", tags=["runtime-diagnostics"])


class RuntimeDiagnosticResolveRequest(BaseModel):
    run_id: str


@router.get("/{run_id}")
def get_runtime_diagnostic(
    run_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    return ok_envelope(build_runtime_diagnostic(conn, run_id))


@router.post("/resolve")
def resolve_runtime_diagnostic(
    request: RuntimeDiagnosticResolveRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    return ok_envelope(build_runtime_diagnostic(conn, request.run_id))
