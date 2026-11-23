from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.rule_assets import (
    CreateRuleCollectionRequest,
    ImportRuleCandidateFileRequest,
    PublishRuleCandidatesRequest,
    ReviewRuleCandidateRowsRequest,
    SignRuleCollectionRequest,
)
from app.services.rule_asset_service import (
    create_rule_collection,
    get_rule_collection_detail,
    import_rule_candidate_file,
    list_rule_assets,
    list_rule_candidate_rows,
    list_rule_collections,
    publish_rule_candidates,
    review_rule_candidate_rows,
    sign_rule_collection,
)

router = APIRouter(prefix="/rule-assets", tags=["rule-assets"])


def require_rule_asset_manager(
    current_user: CurrentUser = Depends(require_role("member")),
) -> CurrentUser:
    if current_user.role != "admin" and not current_user.is_clinical_reviewer:
        raise HTTPException(403, "需要规则审核权限")
    return current_user


@router.get("/collections")
def api_list_rule_collections(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    items = list_rule_collections(
        conn,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )
    return ok({"items": items})


@router.post("/collections")
def api_create_rule_collection(
    payload: CreateRuleCollectionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        result = create_rule_collection(
            conn,
            collection_name=payload.collection_name,
            capability_type=payload.capability_type,
            scope=payload.scope,
            description=payload.description,
            user_id=current_user.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)


@router.get("/collections/{collection_id}")
def api_get_rule_collection_detail(
    collection_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        detail = get_rule_collection_detail(
            conn,
            collection_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok(detail)


@router.get("/collections/{collection_id}/candidate-rows")
def api_list_rule_candidate_rows(
    collection_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        items = list_rule_candidate_rows(
            conn,
            collection_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok({"items": items})


@router.get("/collections/{collection_id}/rules")
def api_list_rule_assets(
    collection_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        items = list_rule_assets(
            conn,
            collection_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok({"items": items})


@router.post("/collections/{collection_id}/candidate-rows/import-file")
def api_import_rule_candidate_file(
    collection_id: str,
    payload: ImportRuleCandidateFileRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        result = import_rule_candidate_file(
            conn,
            collection_id,
            file_id=payload.file_id,
            sheet_name=payload.sheet_name,
            column_mapping=payload.column_mapping,
            defaults=payload.defaults,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = 404 if detail in {"RULE_COLLECTION_NOT_FOUND", "FILE_NOT_FOUND"} else 400
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok(result)


@router.patch("/collections/{collection_id}/candidate-rows/review")
def api_review_rule_candidate_rows(
    collection_id: str,
    payload: ReviewRuleCandidateRowsRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        result = review_rule_candidate_rows(
            conn,
            collection_id,
            candidate_row_ids=payload.candidate_row_ids,
            review_status=payload.review_status,
            review_note=payload.review_note,
            reviewer_user_id=current_user.user_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = 404 if detail == "RULE_COLLECTION_NOT_FOUND" else 400
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok(result)


@router.post("/collections/{collection_id}/sign")
def api_sign_rule_collection(
    collection_id: str,
    payload: SignRuleCollectionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        result = sign_rule_collection(
            conn,
            collection_id,
            reviewer_user_id=current_user.user_id,
            is_clinical_reviewer=bool(current_user.is_clinical_reviewer and payload.clinical_reviewer_confirmed),
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = 404 if detail == "RULE_COLLECTION_NOT_FOUND" else 400
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok(result)


@router.post("/collections/{collection_id}/publish")
def api_publish_rule_candidates(
    collection_id: str,
    payload: PublishRuleCandidatesRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_rule_asset_manager),
):
    try:
        result = publish_rule_candidates(
            conn,
            collection_id,
            candidate_row_ids=payload.candidate_row_ids,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = 404 if detail == "RULE_COLLECTION_NOT_FOUND" else 400
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ok(result)
