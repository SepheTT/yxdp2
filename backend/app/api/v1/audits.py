from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_db
from app.schemas.common import ok
from app.services.audit_service import list_audits

router = APIRouter(prefix="/audits", tags=["audits"])


@router.get("")
def get_audits(
    status: Optional[str] = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    conn=Depends(get_db),
):
    return ok(list_audits(conn, status=status, skill_id=skill_id, date_from=date_from, date_to=date_to))
