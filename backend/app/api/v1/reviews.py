from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from app.api.deps import get_db
from app.graph.progress import PHASE_GROUPS, get_progress, subscribe
from app.schemas.batch import BatchReviewRequest
from app.schemas.common import ok
from app.schemas.reviews import CreateReviewRequest, RetryReviewRequest
from app.services.report_service import export_report
from app.services.review_service import (
    create_batch_reviews,
    create_review_with_progress,
    get_review_detail,
    list_reviews,
    retry_review,
)

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.post("")
def create_review_job(payload: CreateReviewRequest, conn=Depends(get_db)):
    try:
        run_id, status = create_review_with_progress(conn, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok({"run_id": run_id, "status": status})


@router.get("/phases")
def get_phase_groups():
    """Return the phase group definitions for frontend display."""
    return ok(PHASE_GROUPS)


@router.get("/{run_id}/progress")
async def stream_progress(run_id: str):
    """SSE endpoint that streams workflow progress events for a given run."""
    # Check if run already completed (no in-memory progress)
    progress = get_progress(run_id)

    async def event_generator():
        # If no progress data exists at all, yield a single check message
        if progress is None:
            # The run might have completed before we subscribed, or doesn't exist.
            # Yield a complete event so the frontend can handle it.
            yield f"data: {json.dumps({'type': 'complete', 'status': 'unknown', 'node': '__complete__'})}\n\n"
            return

        async for event in subscribe(run_id):
            if event.get("type") == "keepalive":
                yield ": keepalive\n\n"
                continue
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event.get("type") in ("complete", "error"):
                return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/batch")
def create_batch_review(payload: BatchReviewRequest, conn=Depends(get_db)):
    if len(payload.file_ids) > 20:
        raise HTTPException(status_code=400, detail="单批最多 20 个文件")
    if not payload.file_ids:
        raise HTTPException(status_code=400, detail="file_ids is required")

    result = create_batch_reviews(conn, payload)
    return ok(result)


@router.get("")
def get_review_jobs(
    status: Optional[str] = Query(default=None),
    review_type: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
):
    result = list_reviews(
        conn,
        status=status,
        review_type=review_type,
        date_from=date_from,
        date_to=date_to,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ok(result)


@router.get("/{run_id}")
def get_review_job_detail(run_id: str, conn=Depends(get_db)):
    detail = get_review_detail(conn, run_id)
    if not detail:
        raise HTTPException(status_code=404, detail="run not found")
    return ok(detail)


@router.get("/{run_id}/export")
def export_review(run_id: str, format: str = "markdown", conn=Depends(get_db)):
    try:
        text, content_type = export_report(conn, run_id, format)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return Response(content=text.encode("utf-8"), media_type=content_type)


@router.post("/{run_id}/retry")
def retry_review_job(run_id: str, payload: RetryReviewRequest, conn=Depends(get_db)):
    _ = payload
    try:
        new_run_id, status = retry_review(conn, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok({"run_id": new_run_id, "status": status})
