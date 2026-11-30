from __future__ import annotations

from ipaddress import ip_address
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.core.forbidden_models import ForbiddenModelError
from app.schemas.auth import CurrentUser
from app.schemas.common import fail, ok
from app.services.llm_registry_service import (
    connect_provider_and_discover,
    create_model,
    create_provider,
    get_config_version,
    list_registry,
    phase0_status,
    promote_default_model,
    set_llm_call_audit_readonly,
    set_model_status,
    set_provider_status,
    set_scenario_assignments,
    set_task_routes,
    update_model,
    update_provider,
    upsert_task_route,
)
from app.services.llm_health_service import (
    evaluate_registry_gate,
    force_registry_disabled,
    record_mfe_gate_result,
    run_daily_capability_health,
    run_provider_capability_health,
)

router = APIRouter(prefix="/admin/llm", tags=["llm-registry"])


class ProviderCreate(BaseModel):
    provider_name: str
    display_name: str = ""
    api_base: str
    api_key: str


class ProviderConnectRequest(BaseModel):
    display_name: str = ""
    api_base: str
    api_key: str = ""


class ProviderUpdate(BaseModel):
    display_name: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = None
    status: Optional[str] = None


class ModelCreate(BaseModel):
    provider_id: str
    model_alias: str
    model_name: str
    display_name: Optional[str] = None
    capabilities: list[str] = Field(default_factory=lambda: ["chat", "reasoning"])
    model_capacity: Optional[dict[str, Any]] = None
    is_default_chat: bool = False
    sort_order: int = 0


class ModelUpdate(BaseModel):
    model_alias: Optional[str] = None
    model_name: Optional[str] = None
    display_name: Optional[str] = None
    capabilities: Optional[list[str]] = None
    model_capacity: Optional[dict[str, Any]] = None
    status: Optional[str] = None
    sort_order: Optional[int] = None


class TaskRouteUpdate(BaseModel):
    task_name: str
    model_id: str
    capability: str = "chat"
    description: Optional[str] = None


class TaskRoutesBatchUpdate(BaseModel):
    routes: list[TaskRouteUpdate] = Field(min_length=1, max_length=200)


class ScenarioAssignmentsUpdate(BaseModel):
    daily_chat_model_id: str
    document_model_id: str
    authoring_model_id: str


class ProviderTestRequest(BaseModel):
    model_id: Optional[str] = None
    include_long_context: bool = True


class AuditReadonlyUpdate(BaseModel):
    readonly: bool


class MfeGateResult(BaseModel):
    gate_phase: str = "preflight"
    passed: bool
    result: dict[str, Any] = Field(default_factory=dict)


def _require_phase0(conn) -> None:
    status = phase0_status(conn)
    if not status.get("phase0_runtime_check_passed"):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "service_unavailable_phase0_incomplete",
                "missing_items": status.get("missing_items", []),
            },
        )


def _require_tls(request: Request) -> None:
    settings = get_settings()
    if settings.llm_mock_mode or getattr(settings, "llm_registry_allow_http", False):
        return
    if getattr(settings, "auth_debug_mode", False) and _is_loopback_client(request):
        return
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    if proto != "https":
        raise HTTPException(status_code=426, detail={"code": "https_required"})


def _is_loopback_client(request: Request) -> bool:
    client_host = getattr(getattr(request, "client", None), "host", None)
    if not client_host:
        return False
    host = str(client_host).strip().lower().strip("[]")
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _check_etag(conn, if_match: Optional[str]) -> None:
    if if_match is None:
        return
    try:
        expected = int(if_match.strip().strip('"'))
    except ValueError as exc:
        raise HTTPException(status_code=412, detail={"code": "etag_mismatch"}) from exc
    current = get_config_version(conn)
    if expected != current:
        raise HTTPException(status_code=412, detail={"code": "etag_mismatch", "current": current})


def _require_capacity_etag(payload, if_match):
    # Existing unrelated registry edits retain their API contract. Approval and
    # rollback of platform tokenizers must always use optimistic concurrency.
    # Check field presence as well as value: replacing/removing a capacity (or
    # clearing it to null) must not bypass the approval/rollback version gate.
    if 'model_capacity' in payload.model_fields_set and if_match is None:
        raise HTTPException(status_code=428, detail={"code": "if_match_required"})


@router.post("/tokenizer-assets")
def api_register_tokenizer_asset(
    request: Request,
    file: UploadFile = File(...),
    sha256: str = Form(...),
    chat_template_identity: str = Form(...),
    count_policy: str = Form(...),
    if_match: str = Header(..., alias="If-Match"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Register a file once; the model PATCH separately approves its route use."""
    from app.services.packet_tokenizer_assets import MAX_TOKENIZER_BYTES, register_tokenizer_asset
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        reference = register_tokenizer_asset(file.file.read(MAX_TOKENIZER_BYTES + 1),
            sha256=sha256, chat_template_identity=chat_template_identity,
            count_policy=count_policy, registered_by=current_user.user_id)
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return ok(dict(tokenizer=reference, global_config_version=get_config_version(conn)))


def _response(payload: dict[str, Any]) -> JSONResponse:
    warnings: list[str] = []
    if payload.get("temporary_key_data_volatile"):
        warnings.append("temporary-key-data-volatile-after-restart")
    payload = {**payload, "warnings": warnings}
    headers = {}
    if warnings:
        headers["X-Warning"] = ",".join(warnings)
    return JSONResponse(content=ok(payload), headers=headers)


@router.get("/registry")
def get_registry(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok({**list_registry(conn), **phase0_status(conn)})


@router.post("/audit/readonly")
def api_set_audit_readonly(
    payload: AuditReadonlyUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    _require_tls(request)
    _require_phase0(conn)
    return ok(set_llm_call_audit_readonly(conn, readonly=payload.readonly))


@router.post("/providers")
def api_create_provider(
    payload: ProviderCreate,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = create_provider(
            conn,
            provider_name=payload.provider_name,
            display_name=payload.display_name,
            api_base=payload.api_base,
            api_key=payload.api_key,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response(result)


@router.post("/providers/connect")
def api_connect_provider(
    payload: ProviderConnectRequest,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = connect_provider_and_discover(
            conn,
            display_name=payload.display_name,
            api_base=payload.api_base,
            api_key=payload.api_key,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        code = str(exc)
        return JSONResponse(status_code=422, content=fail(code, code))
    return _response(result)


@router.patch("/providers/{provider_id}")
def api_update_provider(
    provider_id: str,
    payload: ProviderUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    if payload.status is not None:
        return JSONResponse(status_code=400, content=fail("use_provider_action_endpoint", "use_provider_action_endpoint"))
    try:
        result = update_provider(conn, provider_id, **payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response(result)


def _action_response(fn, *, fallback_default_model_id: Optional[str] = None):
    try:
        return _response(fn(fallback_default_model_id=fallback_default_model_id))
    except ValueError as exc:
        code = str(exc)
        status = 400 if code == "must_specify_fallback_default" else 422
        return JSONResponse(status_code=status, content=fail(code, code))


@router.post("/providers/{provider_id}/disable")
def api_disable_provider(
    provider_id: str,
    request: Request,
    fallback_default_model_id: Optional[str] = Query(None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(
        lambda fallback_default_model_id: set_provider_status(
            conn,
            provider_id,
            status="disabled",
            fallback_default_model_id=fallback_default_model_id,
        ),
        fallback_default_model_id=fallback_default_model_id,
    )


@router.post("/providers/{provider_id}/enable")
def api_enable_provider(
    provider_id: str,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(lambda fallback_default_model_id: set_provider_status(conn, provider_id, status="enabled"))


@router.post("/providers/{provider_id}/archive")
def api_archive_provider(
    provider_id: str,
    request: Request,
    fallback_default_model_id: Optional[str] = Query(None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(
        lambda fallback_default_model_id: set_provider_status(
            conn,
            provider_id,
            status="archived",
            fallback_default_model_id=fallback_default_model_id,
        ),
        fallback_default_model_id=fallback_default_model_id,
    )


@router.post("/providers/{provider_id}/test")
def api_test_provider(
    provider_id: str,
    payload: Optional[ProviderTestRequest] = Body(default=None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    payload = payload or ProviderTestRequest()
    _require_phase0(conn)
    try:
        return ok(
            run_provider_capability_health(
                conn,
                provider_id=provider_id,
                model_id=payload.model_id,
                include_long_context=payload.include_long_context,
                gate_phase="manual",
            )
        )
    except ForbiddenModelError:
        # Let the global handler report model_forbidden instead of masking the
        # ban as a misleading "model not found".
        raise
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=422,
            content=fail("provider_test_model_not_found", str(exc)),
        )


@router.post("/health/daily")
def api_run_daily_health(
    request: Request,
    daily_budget: int = Query(40, ge=4, le=200),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    _require_tls(request)
    _require_phase0(conn)
    return ok(run_daily_capability_health(conn, daily_budget=daily_budget))


@router.post("/gates/mfe-result")
def api_record_mfe_gate(
    payload: MfeGateResult,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    _require_tls(request)
    _require_phase0(conn)
    return ok(record_mfe_gate_result(conn, gate_phase=payload.gate_phase, passed=payload.passed, result=payload.result))


@router.post("/gates/{gate_phase}")
def api_evaluate_gate(
    gate_phase: str,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    _require_tls(request)
    _require_phase0(conn)
    if gate_phase not in {"preflight", "postflight"}:
        return JSONResponse(status_code=422, content=fail("gate_phase_invalid", "gate_phase_invalid"))
    result = evaluate_registry_gate(conn, gate_phase=gate_phase)
    if gate_phase == "postflight" and not result.get("passed"):
        result["rollback"] = force_registry_disabled(conn, reason="postflight_gate_failed")
    return ok(result)


@router.post("/models")
def api_create_model(
    payload: ModelCreate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _require_capacity_etag(payload, if_match)
    _check_etag(conn, if_match)
    try:
        result = create_model(conn, **payload.model_dump())
    except ValueError as exc:
        code = str(exc)
        status = 400 if code in {"model_alias_invalid_format"} else 422
        return JSONResponse(status_code=status, content=fail(code, code))
    return _response({**result, **phase0_status(conn)})


@router.patch("/models/{model_id}")
def api_update_model(
    model_id: str,
    payload: ModelUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _require_capacity_etag(payload, if_match)
    _check_etag(conn, if_match)
    if payload.status is not None:
        return JSONResponse(status_code=400, content=fail("use_model_action_endpoint", "use_model_action_endpoint"))
    try:
        result = update_model(conn, model_id, **payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response({**result, **phase0_status(conn)})


@router.post("/models/{model_id}/disable")
def api_disable_model(
    model_id: str,
    request: Request,
    fallback_default_model_id: Optional[str] = Query(None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(
        lambda fallback_default_model_id: set_model_status(
            conn,
            model_id,
            status="disabled",
            fallback_default_model_id=fallback_default_model_id,
        ),
        fallback_default_model_id=fallback_default_model_id,
    )


@router.post("/models/{model_id}/enable")
def api_enable_model(
    model_id: str,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(lambda fallback_default_model_id: set_model_status(conn, model_id, status="enabled"))


@router.post("/models/{model_id}/archive")
def api_archive_model(
    model_id: str,
    request: Request,
    fallback_default_model_id: Optional[str] = Query(None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    return _action_response(
        lambda fallback_default_model_id: set_model_status(
            conn,
            model_id,
            status="archived",
            fallback_default_model_id=fallback_default_model_id,
        ),
        fallback_default_model_id=fallback_default_model_id,
    )


@router.post("/models/{model_id}/promote-default")
def api_promote_model(
    model_id: str,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = promote_default_model(conn, model_id)
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response({**result, **phase0_status(conn)})


@router.put("/task-routing")
def api_upsert_task_route(
    payload: TaskRouteUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = upsert_task_route(conn, **payload.model_dump())
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response({**result, **phase0_status(conn)})


@router.put("/scenario-assignments")
def api_set_scenario_assignments(
    payload: ScenarioAssignmentsUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = set_scenario_assignments(conn, **payload.model_dump())
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response({**result, **phase0_status(conn)})


@router.put("/task-routing/batch")
def api_set_task_routes(
    payload: TaskRoutesBatchUpdate,
    request: Request,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    _require_tls(request)
    _require_phase0(conn)
    _check_etag(conn, if_match)
    try:
        result = set_task_routes(conn, [route.model_dump() for route in payload.routes])
    except ValueError as exc:
        return JSONResponse(status_code=422, content=fail(str(exc), str(exc)))
    return _response({**result, **phase0_status(conn)})
