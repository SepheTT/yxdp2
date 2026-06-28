"""KB upload submission & approval API — Phase 1.

Endpoints:
  POST   /kb/submissions                      — submit upload (member+)
  GET    /kb/submissions                      — list submissions
  GET    /kb/submissions/{request_id}         — get single submission
  POST   /kb/submissions/{request_id}/approve — approve (admin / dept head)
  POST   /kb/submissions/{request_id}/reject  — reject  (admin / dept head)
  GET    /settings/kb-upload-approval         — read approval mode
  PATCH  /settings/kb-upload-approval         — set approval mode (admin)
"""
from __future__ import annotations

import json
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok

router = APIRouter(tags=["kb-submissions"])

# ── Constants ────────────────────────────────────────────────────

VALID_APPROVAL_MODES = ("admin_review", "department_head_review", "personal_direct", "disabled")
VALID_KB_TIERS = ("system", "department", "personal")


# ── Helpers ──────────────────────────────────────────────────────


def _get_approval_mode(conn) -> str:
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = 'kb_upload_approval_mode'",
    )
    if not row:
        return "disabled"
    try:
        return json.loads(row["setting_value_json"])
    except (json.JSONDecodeError, TypeError):
        return "disabled"


# ── Settings endpoints ───────────────────────────────────────────


@router.get("/settings/kb-upload-approval")
def get_kb_upload_approval_mode(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    return ok({"mode": _get_approval_mode(conn)})


class SetApprovalModeRequest(BaseModel):
    mode: str


@router.patch("/settings/kb-upload-approval")
def set_kb_upload_approval_mode(
    payload: SetApprovalModeRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    if payload.mode not in VALID_APPROVAL_MODES:
        raise HTTPException(400, f"mode must be one of {VALID_APPROVAL_MODES}")
    execute(
        conn,
        "INSERT INTO system_settings (setting_key, setting_value_json, updated_at) "
        "VALUES ('kb_upload_approval_mode', %s, %s) "
        "ON CONFLICT (setting_key) DO UPDATE SET setting_value_json = EXCLUDED.setting_value_json, updated_at = EXCLUDED.updated_at",
        (json.dumps(payload.mode), utc_now_iso()),
    )
    return ok({"mode": payload.mode})


# ── Submit upload ────────────────────────────────────────────────


@router.post("/kb/submissions")
def submit_kb_upload(
    files: list[UploadFile] = File(...),
    kb_tier: str = Form(default="personal"),
    department_id: Optional[str] = Form(default=None),
    doc_type: str = Form(default="guideline"),
    version_label: Optional[str] = Form(default=None),
    effective_date: Optional[str] = Form(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Submit KB upload — may go to pending approval or direct ingest."""
    if not files:
        raise HTTPException(400, "files is required")
    if kb_tier not in VALID_KB_TIERS:
        raise HTTPException(400, f"kb_tier must be one of {VALID_KB_TIERS}")
    from app.services.upload_service import reject_structured_runtime_documents

    reject_structured_runtime_documents(files)

    # ── Permission checks per plan mode matrix ──
    mode = _get_approval_mode(conn)
    user_dept = current_user.department
    is_admin = current_user.is_admin

    # Admin always direct-creates via POST /kb/documents, not submissions.
    # But if admin calls this endpoint, treat as direct ingest.
    if is_admin:
        # Admin can upload any tier directly — skip approval
        pass
    else:
        # Non-admin cannot create system KB
        if kb_tier == "system":
            raise HTTPException(403, "system_kb_admin_only")

        # Non-admin department target must be own department
        if kb_tier == "department":
            if not user_dept:
                raise HTTPException(403, "department_mismatch")
            if department_id and department_id != user_dept:
                raise HTTPException(403, "department_mismatch")
            department_id = user_dept  # enforce own department

        # Mode-specific restrictions
        if mode == "personal_direct":
            if kb_tier != "personal":
                raise HTTPException(409, "approval_mode_restricts_target")
        elif mode == "department_head_review":
            if not user_dept:
                raise HTTPException(409, "department_required_for_review")

    # ── Save files ──
    from app.services.upload_service import save_uploaded_files
    upload_result = save_uploaded_files(
        conn,
        files=files,
        user_id=current_user.user_id,
        source_channel="kb_submission",
        visibility_scope="user",
        owner_user_id=current_user.user_id,
    )

    # ── Determine: pending or direct ingest ──
    needs_approval = False
    if not is_admin:
        if mode in ("admin_review", "department_head_review"):
            needs_approval = True

    results: list[dict] = []
    now = utc_now_iso()

    for rec in upload_result.uploaded:
        doc_title = rec["original_name"]
        if needs_approval:
            # Create kb_upload_requests only — no kb_documents
            request_id = str(uuid.uuid4())
            execute(
                conn,
                """
                INSERT INTO kb_upload_requests(
                  request_id, source_file_id, submitter_user_id, submitter_department_id,
                  requested_kb_tier, requested_department_id,
                  doc_title, doc_type, version_label, effective_date,
                  approval_mode_snapshot, approval_status,
                  created_at, updated_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    request_id, rec["file_id"], current_user.user_id, user_dept,
                    kb_tier, department_id,
                    doc_title, doc_type, version_label, effective_date,
                    mode, "pending",
                    now, now,
                ),
            )
            results.append({
                "request_id": request_id,
                "file_id": rec["file_id"],
                "approval_status": "pending",
            })
        else:
            # Direct ingest — create kb_documents immediately
            from app.services.kb_service import create_kb_document_async, IngestEnqueueError

            # Determine visibility_scope for the file
            vis_scope = "system" if kb_tier == "system" else "user"
            owner = "system" if kb_tier == "system" else current_user.user_id

            try:
                doc_id, index_status = create_kb_document_async(
                    conn,
                    file_id=rec["file_id"],
                    doc_title=doc_title,
                    doc_type=doc_type,
                    version_label=version_label,
                    effective_date=effective_date,
                    kb_tier=kb_tier,
                    department_id=department_id,
                )
                results.append({
                    "doc_id": doc_id,
                    "file_id": rec["file_id"],
                    "approval_status": "direct",
                    "index_status": index_status,
                })
            except IngestEnqueueError as exc:
                results.append({
                    "file_id": rec["file_id"],
                    "error": "queue_unavailable",
                })

    return ok({"items": results})


# ── List submissions ─────────────────────────────────────────────


@router.get("/kb/submissions")
def list_kb_submissions(
    status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """List KB upload submissions visible to the current user."""
    where_clauses: list[str] = []
    params: list = []

    if current_user.is_admin:
        pass  # admin sees all
    elif current_user.is_department_head and current_user.department:
        # Dept head sees own submissions + pending requests from same department
        # that were submitted under department_head_review mode (snapshot, not current).
        # Per plan: admin_review snapshot → dept head has NO extra visibility.
        where_clauses.append(
            "(r.submitter_user_id = %s OR ("
            "r.submitter_department_id = %s AND r.approval_status = 'pending'"
            " AND r.approval_mode_snapshot = 'department_head_review'"
            "))"
        )
        params.extend([current_user.user_id, current_user.department])
    else:
        where_clauses.append("r.submitter_user_id = %s")
        params.append(current_user.user_id)

    if status:
        where_clauses.append("r.approval_status = %s")
        params.append(status)

    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    total_row = fetch_one(conn, f"SELECT COUNT(*) AS cnt FROM kb_upload_requests r{where_sql}", tuple(params))
    total = total_row["cnt"] if total_row else 0

    offset = (page - 1) * page_size
    rows = fetch_all(
        conn,
        f"SELECT * FROM kb_upload_requests r{where_sql} ORDER BY r.created_at DESC LIMIT %s OFFSET %s",
        tuple([*params, page_size, offset]),
    )

    return ok({"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size})


# ── Get single submission ────────────────────────────────────────


@router.get("/kb/submissions/{request_id}")
def get_kb_submission(
    request_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    row = fetch_one(conn, "SELECT * FROM kb_upload_requests WHERE request_id = %s", (request_id,))
    if not row:
        raise HTTPException(404, "kb_request_not_found")

    # Access check: admin, submitter, or dept head (own dept pending, snapshot-based)
    if not current_user.is_admin:
        if row["submitter_user_id"] != current_user.user_id:
            if not (
                current_user.is_department_head
                and row.get("approval_mode_snapshot") == "department_head_review"
                and current_user.department
                and row.get("submitter_department_id") == current_user.department
                and row["approval_status"] == "pending"
            ):
                raise HTTPException(403, "kb_request_access_denied")

    return ok(dict(row))


# ── Approve ──────────────────────────────────────────────────────


@router.post("/kb/submissions/{request_id}/approve")
def approve_kb_submission(
    request_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    row = fetch_one(conn, "SELECT * FROM kb_upload_requests WHERE request_id = %s", (request_id,))
    if not row:
        raise HTTPException(404, "kb_request_not_found")

    if row["approval_status"] != "pending":
        raise HTTPException(409, "kb_request_not_pending")

    # Use approval_mode_snapshot to determine who can approve
    snapshot_mode = row["approval_mode_snapshot"]

    if snapshot_mode not in ("admin_review", "department_head_review"):
        raise HTTPException(409, "kb_upload_approval_disabled")

    if snapshot_mode == "admin_review":
        if not current_user.is_admin:
            raise HTTPException(403, "kb_request_access_denied")
    elif snapshot_mode == "department_head_review":
        if current_user.is_admin:
            pass  # admin can always approve as fallback
        elif not current_user.is_department_head:
            raise HTTPException(403, "not_department_head")
        elif not current_user.department or current_user.department != row.get("submitter_department_id"):
            raise HTTPException(403, "department_mismatch")

    # Cannot approve own submission (except admin fallback)
    if not current_user.is_admin and row["submitter_user_id"] == current_user.user_id:
        raise HTTPException(403, "cannot_approve_own_submission")

    # Approve: create kb_documents
    from app.services.kb_service import create_kb_document_async, IngestEnqueueError
    from app.services.upload_service import reject_structured_runtime_file_names

    file_row = fetch_one(
        conn,
        "SELECT original_name, storage_key, stored_path FROM files WHERE file_id = %s",
        (row["source_file_id"],),
    )
    if file_row:
        reject_structured_runtime_file_names([
            str(file_row.get("original_name") or ""),
            str(file_row.get("storage_key") or ""),
            str(file_row.get("stored_path") or ""),
        ])

    now = utc_now_iso()
    try:
        doc_id, index_status = create_kb_document_async(
            conn,
            file_id=row["source_file_id"],
            doc_title=row["doc_title"],
            doc_type=row["doc_type"],
            version_label=row.get("version_label"),
            effective_date=row.get("effective_date"),
            kb_tier=row["requested_kb_tier"],
            department_id=row.get("requested_department_id"),
        )
    except IngestEnqueueError:
        raise HTTPException(503, "queue_unavailable")

    execute(
        conn,
        """
        UPDATE kb_upload_requests
        SET approval_status = 'approved', approved_by = %s, approved_at = %s,
            created_doc_id = %s, updated_at = %s
        WHERE request_id = %s
        """,
        (current_user.user_id, now, doc_id, now, request_id),
    )

    return ok({
        "request_id": request_id,
        "approval_status": "approved",
        "created_doc_id": doc_id,
        "index_status": index_status,
    })


# ── Reject ───────────────────────────────────────────────────────


class RejectRequest(BaseModel):
    reason: Optional[str] = None


@router.post("/kb/submissions/{request_id}/reject")
def reject_kb_submission(
    request_id: str,
    payload: Optional[RejectRequest] = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    row = fetch_one(conn, "SELECT * FROM kb_upload_requests WHERE request_id = %s", (request_id,))
    if not row:
        raise HTTPException(404, "kb_request_not_found")

    if row["approval_status"] != "pending":
        raise HTTPException(409, "kb_request_not_pending")

    snapshot_mode = row["approval_mode_snapshot"]

    if snapshot_mode not in ("admin_review", "department_head_review"):
        raise HTTPException(409, "kb_upload_approval_disabled")

    if snapshot_mode == "admin_review":
        if not current_user.is_admin:
            raise HTTPException(403, "kb_request_access_denied")
    elif snapshot_mode == "department_head_review":
        if current_user.is_admin:
            pass
        elif not current_user.is_department_head:
            raise HTTPException(403, "not_department_head")
        elif not current_user.department or current_user.department != row.get("submitter_department_id"):
            raise HTTPException(403, "department_mismatch")

    # Cannot reject own submission (except admin fallback)
    if not current_user.is_admin and row["submitter_user_id"] == current_user.user_id:
        raise HTTPException(403, "cannot_reject_own_submission")

    now = utc_now_iso()
    reason = (payload.reason or "")[:500] if payload else ""

    execute(
        conn,
        """
        UPDATE kb_upload_requests
        SET approval_status = 'rejected', rejected_by = %s, rejected_at = %s,
            rejection_reason = %s, updated_at = %s
        WHERE request_id = %s
        """,
        (current_user.user_id, now, reason or None, now, request_id),
    )

    return ok({"request_id": request_id, "approval_status": "rejected"})
