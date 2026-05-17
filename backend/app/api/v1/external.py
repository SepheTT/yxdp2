from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from starlette.datastructures import UploadFile

from app.api.deps import get_db
from app.services.external_skill_facade_service import (
    ExternalAuthContext,
    ExternalFacadeError,
    ExternalFilePayload,
    authenticate_external_api_key,
    cancel_external_run,
    create_external_run,
    get_external_run,
    list_external_skills,
)

router = APIRouter(prefix="/external", tags=["external"])

MAX_TOTAL_REQUEST_BYTES = 200 * 1024 * 1024


def _error_response(exc: ExternalFacadeError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": exc.message},
    )


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    value = str(authorization or "").strip()
    if not value.lower().startswith("bearer "):
        return None
    return value[len("bearer "):].strip() or None


def _enforce_request_size(request: Request) -> None:
    value = str(request.headers.get("content-length") or "").strip()
    if not value:
        return
    try:
        content_length = int(value)
    except ValueError as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "Content-Length header is invalid") from exc
    if content_length > MAX_TOTAL_REQUEST_BYTES:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "request body is too large")


def require_external_auth(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    conn=Depends(get_db),
) -> ExternalAuthContext:
    try:
        return authenticate_external_api_key(conn, _extract_bearer_token(authorization))
    except ExternalFacadeError as exc:
        raise _error_response(exc) from exc


def _parse_json_request(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "request body must be a JSON object")
    return dict(raw)


def _public_create_response(payload: dict[str, Any], response: Response) -> dict[str, Any]:
    public_payload = dict(payload)
    if public_payload.pop("_idempotency_mismatch", False):
        response.headers["X-Idempotency-Mismatch"] = "true"
    return public_payload


async def _parse_create_request(request: Request) -> tuple[dict[str, Any], list[ExternalFilePayload]]:
    _enforce_request_size(request)
    content_type = str(request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        request_raw = form.get("request")
        if not isinstance(request_raw, str):
            raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "multipart request field is required")
        try:
            envelope = json.loads(request_raw)
        except json.JSONDecodeError as exc:
            raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "multipart request field must be JSON") from exc
        files: list[ExternalFilePayload] = []
        seen_client_ids: set[str] = set()
        for key, value in form.multi_items():
            if key == "request":
                continue
            if not isinstance(value, UploadFile):
                raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "multipart file fields must be files")
            client_file_id = str(key or "").strip()
            if not client_file_id:
                raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "client_file_id is required")
            if client_file_id in seen_client_ids:
                raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "duplicate client_file_id")
            seen_client_ids.add(client_file_id)
            data = await value.read()
            files.append(
                ExternalFilePayload(
                    client_file_id=client_file_id,
                    original_name=value.filename or client_file_id,
                    content_type=value.content_type or "application/octet-stream",
                    data=data,
                )
            )
        return _parse_json_request(envelope), files

    try:
        body = await request.json()
    except json.JSONDecodeError as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "request body must be JSON") from exc
    return _parse_json_request(body), []


@router.get("/skills")
def list_skills_endpoint(
    conn=Depends(get_db),
    ctx: ExternalAuthContext = Depends(require_external_auth),
):
    try:
        return list_external_skills(conn, ctx)
    except ExternalFacadeError as exc:
        raise _error_response(exc) from exc


@router.post("/skill-runs")
async def create_skill_run_endpoint(
    request: Request,
    response: Response,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    conn=Depends(get_db),
    ctx: ExternalAuthContext = Depends(require_external_auth),
):
    try:
        envelope, files = await _parse_create_request(request)
        payload = create_external_run(
            conn,
            ctx,
            idempotency_key=idempotency_key or "",
            envelope=envelope,
            files=files,
        )
        return _public_create_response(payload, response)
    except ExternalFacadeError as exc:
        raise _error_response(exc) from exc


@router.get("/skill-runs/{external_run_id}")
def get_skill_run_endpoint(
    external_run_id: str,
    conn=Depends(get_db),
    ctx: ExternalAuthContext = Depends(require_external_auth),
):
    try:
        return get_external_run(conn, ctx, external_run_id)
    except ExternalFacadeError as exc:
        raise _error_response(exc) from exc


@router.post("/skill-runs/{external_run_id}/cancel")
def cancel_skill_run_endpoint(
    external_run_id: str,
    conn=Depends(get_db),
    ctx: ExternalAuthContext = Depends(require_external_auth),
):
    try:
        return cancel_external_run(conn, ctx, external_run_id)
    except ExternalFacadeError as exc:
        raise _error_response(exc) from exc
