"""Library-specific supplement API. Proxy confirmation is deliberately absent."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, HTTPException, Response
from pydantic import Field

from app.api.deps import get_db, get_current_user
from app.api.reference_source_access import (
    REFERENCE_SOURCE_CACHE_CONTROL, authorize_reference_document_read,
)
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import text_supplement_service as service
from app.services.text_supplement_contract import StrictModel, DraftInput, ActivePair, SupplementError

router = APIRouter()
D = "/documents/{doc_id}"
S = D + "/text-supplements"


def call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except SupplementError as exc:
        raise HTTPException(exc.status, detail=exc.detail) from exc


def doc(conn, doc_id, user, write=False):
    return call(service.document, conn, doc_id, user, write=write, lock=write)


class EditBody(StrictModel):
    expected_revision: int = Field(ge=1)
    draft: DraftInput


class ConfirmBody(StrictModel):
    expected_revision: int = Field(ge=1)
    payload_hash: str
    render_id: str
    image_sha256: str


class RejectBody(StrictModel):
    expected_revision: int = Field(ge=1)
    payload_hash: str
    reason: str = Field(min_length=1, max_length=1000)


class Item(StrictModel):
    draft_id: str
    revision: int = Field(ge=1)


class ApplyBody(StrictModel):
    # A batch can retire twenty old operations and add twenty replacements;
    # the contract checks the resulting effective count, not request length.
    items: list[Item] = Field(min_length=1, max_length=40)
    expected_active_pair: ActivePair
    idempotency_key: str = Field(min_length=1, max_length=200)


class RevertBody(StrictModel):
    operation_id: str
    expected_active_pair: ActivePair


class AuthorizationItem(Item):
    doc_id: str
    payload_hash: str


class AuthorizationBody(StrictModel):
    purpose: str
    items: list[AuthorizationItem] = Field(min_length=1, max_length=1000)


class ImportItem(StrictModel):
    doc_id: str
    draft: DraftInput


class ImportBody(StrictModel):
    items: list[ImportItem] = Field(min_length=1, max_length=1000)


class RollbackPreview(StrictModel):
    target_pair: ActivePair
    expected_active_pair: ActivePair


class RollbackBody(RollbackPreview):
    preview_hash: str
    reason: str = Field(min_length=1, max_length=1000)


class PreflightBody(StrictModel):
    intent: str


@router.get("/text-supplements")
def all_supplements(
    ui_state: str = "pending",
    only_mine: bool = True,
    q: str = "",
    cursor: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    conn=Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return ok(
        call(
            service.all_library,
            conn,
            user,
            ui_states=[s for s in ui_state.split(",") if s],
            only_mine=only_mine,
            q=q,
            cursor=cursor,
            limit=limit,
        )
    )


@router.post("/text-supplements/import")
def import_supplements(body: ImportBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    results = []
    for item in body.items:
        try:
            conn.execute("SAVEPOINT supplement_import_item")
            row = service.document(conn, item.doc_id, user, write=True, lock=True)
            result = service.save_draft(conn, row, user, item.draft.model_dump())
            results.append({"status": "duplicate" if result.get("duplicate") else "created", **result})
            conn.execute("RELEASE SAVEPOINT supplement_import_item")
        except SupplementError as exc:
            conn.execute("ROLLBACK TO SAVEPOINT supplement_import_item")
            conn.execute("RELEASE SAVEPOINT supplement_import_item")
            results.append({"doc_id": item.doc_id, "status": "error", **exc.detail})
    return ok({"results": results, "limits": service.LIMITS})


@router.post("/text-supplements/proxy-authorizations")
def authorize(body: AuthorizationBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if body.purpose != "claude_proxy":
        raise HTTPException(422, "supplement_proxy_purpose_invalid")
    return ok(call(service.authorize_proxy, conn, user, [i.model_dump() for i in body.items]))


@router.post("/text-supplements/proxy-authorizations/{authorization_id}/revoke")
def revoke(authorization_id: str, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    auth, _ = call(service.proxy_authorization, conn, authorization_id)
    if auth["authorized_by_user_id"] != user.user_id:
        raise HTTPException(403, "supplement_permission_denied")
    return ok(service.audit(conn, "revoke_proxy", authorization_id, None, {}, user.user_id))


@router.get(S + "/editor", dependencies=[Depends(authorize_reference_document_read)])
def editor(
    doc_id: str, page_no: int = Query(1, ge=1), conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    row = doc(conn, doc_id, user)
    return ok(call(service.editor, conn, row, user, page_no))


@router.get(S + "/page-image")
def image(
    doc_id: str, render_id: str, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user),
    reference_source: bool = Depends(authorize_reference_document_read),
):
    row = doc(conn, doc_id, user)
    meta, png = call(service.page_image, conn, row, render_id)
    return Response(
        png,
        media_type="image/png",
        headers={
            "ETag": '"' + meta["sha256"] + '"',
            "Cache-Control": (REFERENCE_SOURCE_CACHE_CONTROL if reference_source is True
                              else "private, max-age=31536000, immutable"),
            "X-Content-SHA256": meta["sha256"],
        },
    )


@router.get(S + "/trace", dependencies=[Depends(authorize_reference_document_read)])
def trace(
    doc_id: str,
    page_no: int,
    parse_run_id: str,
    projection_id: str,
    conn=Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return ok(call(service.trace, conn, doc(conn, doc_id, user), page_no, parse_run_id, projection_id))


@router.get(S, dependencies=[Depends(authorize_reference_document_read)])
def listing(
    doc_id: str,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    conn=Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return ok(call(service.list_document, conn, doc(conn, doc_id, user), user, cursor=cursor, limit=limit))


@router.post(S, dependencies=[Depends(authorize_reference_document_read)])
def create(doc_id: str, body: DraftInput, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.save_draft, conn, doc(conn, doc_id, user, True), user, body.model_dump()))


@router.post(S + "/apply", status_code=202)
def apply(doc_id: str, body: ApplyBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(
        call(
            service.apply_confirmed,
            conn,
            doc(conn, doc_id, user, True),
            user,
            [i.model_dump() for i in body.items],
            body.expected_active_pair.model_dump(),
            body.idempotency_key,
        )
    )


class ReorderBody(StrictModel):
    items: list[Item] = Field(min_length=2, max_length=100)


@router.post(S + "/reorder")
def reorder(doc_id: str, body: ReorderBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.reorder, conn, doc(conn, doc_id, user, True), user, [i.model_dump() for i in body.items]))


@router.get(S + "/{draft_id}", dependencies=[Depends(authorize_reference_document_read)])
def detail(doc_id: str, draft_id: str, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    row = doc(conn, doc_id, user)
    return ok(call(service.draft_detail, conn, row, user, draft_id))


@router.patch(S + "/{draft_id}", dependencies=[Depends(authorize_reference_document_read)])
def edit(
    doc_id: str, draft_id: str, body: EditBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    return ok(
        call(
            service.save_draft,
            conn,
            doc(conn, doc_id, user, True),
            user,
            body.draft.model_dump(),
            draft_id=draft_id,
            expected_revision=body.expected_revision,
        )
    )


@router.post(S + "/{draft_id}/confirm")
def confirm(
    doc_id: str, draft_id: str, body: ConfirmBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    return ok(call(service.confirm, conn, doc(conn, doc_id, user, True), user, draft_id, body.model_dump()))


@router.post(S + "/{draft_id}/reject")
def reject(
    doc_id: str, draft_id: str, body: RejectBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    row = doc(conn, doc_id, user, True)
    d = call(service.get_draft, conn, doc_id, draft_id)
    if d["revision"] != body.expected_revision or d["payload_hash"] != body.payload_hash:
        raise HTTPException(409, "supplement_revision_changed")
    view = call(service.list_document, conn, row, user, limit=0)
    item = next(x for x in view["items"] if x["draft_id"] == draft_id)
    if item["ui_state"] not in {"pending", "confirmed", "needs_reanchor", "failed"}:
        raise HTTPException(409, "supplement_draft_read_only")
    return ok(
        service.audit(
            conn, "reject", draft_id, doc_id, {"revision": d["revision"], "reason": body.reason}, user.user_id
        )
    )


@router.post(S + "/{draft_id}/revert-draft", dependencies=[Depends(authorize_reference_document_read)])
def revert(
    doc_id: str, draft_id: str, body: RevertBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    return ok(
        call(
            service.revert_draft,
            conn,
            doc(conn, doc_id, user, True),
            user,
            draft_id,
            body.operation_id,
            body.expected_active_pair.model_dump(),
        )
    )


@router.post(S + "/{draft_id}/retry", status_code=202)
def retry(doc_id: str, draft_id: str, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.retry, conn, doc(conn, doc_id, user, True), user, draft_id))


@router.get(D + "/body-versions", dependencies=[Depends(authorize_reference_document_read)])
def versions(doc_id: str, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.body_versions, conn, doc(conn, doc_id, user), user))


@router.post(D + "/body-versions/rollback-preview", dependencies=[Depends(authorize_reference_document_read)])
def preview(doc_id: str, body: RollbackPreview, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(
        call(
            service.rollback_preview,
            conn,
            doc(conn, doc_id, user, True),
            user,
            body.target_pair.model_dump(),
            body.expected_active_pair.model_dump(),
        )
    )


@router.post(D + "/body-versions/rollback")
def rollback(doc_id: str, body: RollbackBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.rollback, conn, doc(conn, doc_id, user, True), user, body.model_dump()))


@router.post(D + "/reparse-preflight")
def preflight(doc_id: str, body: PreflightBody, conn=Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return ok(call(service.reparse_preflight, conn, doc(conn, doc_id, user), body.intent))
