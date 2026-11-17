"""System settings API — PDF parse engine + sandbox package management."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import fail, ok
from app.services.system_settings_service import (
    build_library_mineru_readiness_report,
    build_pdf_engine_health_report,
    get_llm_model_info,
    get_pdf_engine_info,
    get_sandbox_active_manifest,
    get_sandbox_desired_packages,
    is_sandbox_bootstrap_required,
    is_sandbox_packages_dirty,
    set_default_llm_model,
    set_kb_default_pdf_parse_strategy,
    set_qwen36_thinking_mode,
    set_sandbox_desired_packages,
)
from app.services.web_search_provider_service import (
    get_web_search_settings,
    test_web_search_settings,
    update_web_search_settings,
)
from app.services.branding_service import (
    MAX_LOGO_SIZE_BYTES,
    get_public_branding,
    store_login_logo,
    store_product_logo,
    update_branding_text,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings", tags=["settings"])


class PdfParseEngineUpdate(BaseModel):
    default_engine: str


class PdfParseEngineHealthRequest(BaseModel):
    run_live_probe: bool = False


class KnowledgeOcrPolicyUpdate(BaseModel):
    # `disabled` is an allowed choice — it means the administrator explicitly
    # accepts body-only knowledge documents, which is different from never
    # having decided (D12.2).
    mode: str


class BrandingUpdate(BaseModel):
    institution_name: Optional[str] = None
    app_name: Optional[str] = None
    app_subtitle: Optional[str] = None
    login_hero_title: Optional[str] = None
    login_hero_description: Optional[str] = None
    login_support_line: Optional[str] = None
    login_footer_note: Optional[str] = None
    institution_logo_mode: Optional[str] = None
    product_logo_mode: Optional[str] = None


def _raise_branding_error(exc: ValueError) -> None:
    code = str(exc)
    status = {
        "logo_too_large": 413,
        "unsupported_logo_type": 415,
        "logo_empty": 400,
        "app_name_required": 400,
        "invalid_institution_logo_mode": 400,
        "invalid_product_logo_mode": 400,
    }.get(code, 400)
    detail = {
        "logo_too_large": f"Logo 文件不能超过 {MAX_LOGO_SIZE_BYTES // (1024 * 1024)}MB",
        "unsupported_logo_type": "仅支持 PNG、JPG/JPEG、WebP 格式的登录页 Logo",
        "logo_empty": "Logo 文件为空",
        "app_name_required": "系统名称不能为空",
        "invalid_institution_logo_mode": "机构标识显示方式无效",
        "invalid_product_logo_mode": "产品标识显示方式无效",
    }.get(code, code)
    raise HTTPException(status_code=status, detail=detail) from exc


@router.get("/branding")
def get_platform_branding_settings(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Get platform branding settings. Admin only."""
    return ok(get_public_branding(conn))


@router.patch("/branding")
def update_platform_branding_settings(
    payload: BrandingUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update platform name/subtitle. Admin only."""
    try:
        result = update_branding_text(
            conn,
            institution_name=payload.institution_name,
            app_name=payload.app_name,
            app_subtitle=payload.app_subtitle,
            login_hero_title=payload.login_hero_title,
            login_hero_description=payload.login_hero_description,
            login_support_line=payload.login_support_line,
            login_footer_note=payload.login_footer_note,
            institution_logo_mode=payload.institution_logo_mode,
            product_logo_mode=payload.product_logo_mode,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        _raise_branding_error(exc)
    return ok(result)


@router.post("/branding/login-logo")
def upload_login_logo(
    file: UploadFile = File(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Upload the login-page logo. Admin only."""
    try:
        result = store_login_logo(conn, upload=file, updated_by=current_user.user_id)
    except ValueError as exc:
        _raise_branding_error(exc)
    return ok(result)


@router.post("/branding/product-logo")
def upload_product_logo(
    file: UploadFile = File(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Upload the optional product/project mark. Admin only."""
    try:
        result = store_product_logo(conn, upload=file, updated_by=current_user.user_id)
    except ValueError as exc:
        _raise_branding_error(exc)
    return ok(result)


@router.get("/pdf-parse-engine")
def get_pdf_parse_engine(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Get current PDF parse engine configuration."""
    return ok(get_pdf_engine_info(conn))


@router.patch("/pdf-parse-engine")
def update_pdf_parse_engine(
    payload: PdfParseEngineUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update default PDF parse engine. Admin only."""
    try:
        new_strategy = set_kb_default_pdf_parse_strategy(
            conn,
            strategy=payload.default_engine,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok(get_pdf_engine_info(conn))


@router.post("/pdf-parse-engine/health-check")
def check_pdf_parse_engine_health(
    payload: PdfParseEngineHealthRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Run a sanitized force-VLM-OCR readiness check. Admin only."""
    return ok(build_pdf_engine_health_report(conn, run_live_probe=payload.run_live_probe))


@router.get("/library-mineru-readiness")
def get_library_mineru_readiness(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Whether library PDFs can actually activate MinerU parse runs.

    Distinct from `/pdf-parse-engine/health-check`: that report is about the
    case-review force_vlm_ocr default. This one requires the OCR provider to
    actually be MinerU, `knowledge_document_ocr_policy` to be the explicit
    `local_trusted` decision, and the unified ingest mode to be `active`.
    """
    return ok(build_library_mineru_readiness_report(conn))


# ─── Knowledge document OCR authorization (D12.2) ────────────────


@router.get("/knowledge-ocr-policy")
def get_knowledge_ocr_policy(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Read the deployment-level OCR authorization for knowledge documents.

    This is a *data transmission* decision and is deliberately separate from
    `pdf-parse-engine`, which only picks a strategy.
    """
    from app.services.knowledge_ocr_policy_service import (
        AUTHORIZED_MODES,
        VALID_MODES,
        cutover_allowed,
        get_ocr_policy,
    )

    policy = get_ocr_policy(conn)
    return ok(
        {
            **policy,
            "valid_modes": sorted(VALID_MODES),
            "external_transmission_authorized": policy.get("mode") in AUTHORIZED_MODES,
            # Until this is true, verified canonical versions stay staged and
            # the previously served index keeps answering (Gate C).
            "cutover_allowed": cutover_allowed(policy),
        }
    )


@router.put("/knowledge-ocr-policy")
def update_knowledge_ocr_policy(
    payload: KnowledgeOcrPolicyUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Record the administrator's explicit OCR decision. Admin only."""
    from app.services.knowledge_ocr_policy_service import set_ocr_policy

    try:
        policy = set_ocr_policy(conn, mode=payload.mode, updated_by=current_user.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    conn.commit()
    return ok(policy)


# ─── Sandbox Package Management ──────────────────────────────────


class SandboxPackagesUpdate(BaseModel):
    python_packages: list[str]
    npm_packages: list[str]


class SandboxRollbackRequest(BaseModel):
    target_build_id: str


def _sandbox_management_enabled() -> tuple[bool, str, str]:
    """Check if sandbox package management is available."""
    from app.core.config import get_settings
    from app.services.sandbox_backend_adapter import resolve_effective_backend
    settings = get_settings()
    backend = resolve_effective_backend()
    if backend != "docker":
        return False, backend, f"Sandbox backend is '{backend}', management requires 'docker'"
    return True, backend, ""


@router.get("/sandbox-packages")
def get_sandbox_packages(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Get sandbox package management state."""
    from app.services.sandbox_build_service import get_build_history, get_current_build_job

    enabled, backend, reason = _sandbox_management_enabled()

    desired = get_sandbox_desired_packages(conn)
    active = get_sandbox_active_manifest(conn)
    current_job = get_current_build_job(conn) if enabled else None
    history = get_build_history(conn) if enabled else []

    return ok({
        "management_enabled": enabled,
        "backend": backend,
        "reason": reason or None,
        "bootstrap_required": is_sandbox_bootstrap_required(conn),
        "desired": desired,
        "active": active,
        "packages_dirty": is_sandbox_packages_dirty(conn),
        "current_job": current_job,
        "build_history": history,
    })


@router.patch("/sandbox-packages")
def update_sandbox_packages(
    payload: SandboxPackagesUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update desired sandbox package list. Admin only."""
    enabled, _, _ = _sandbox_management_enabled()
    if not enabled:
        return JSONResponse(status_code=409, content=fail(
            "Sandbox package management not available", "sandbox_backend_unsupported",
        ))

    # Validate package specs
    from app.services.sandbox_package_metadata import validate_npm_spec, validate_python_spec
    errors = []
    for spec in payload.python_packages:
        err = validate_python_spec(spec)
        if err:
            errors.append(err)
    for spec in payload.npm_packages:
        err = validate_npm_spec(spec)
        if err:
            errors.append(err)
    if errors:
        return JSONResponse(status_code=422, content=fail(
            "; ".join(errors), "invalid_package_name",
        ))

    desired = set_sandbox_desired_packages(
        conn,
        python_packages=payload.python_packages,
        npm_packages=payload.npm_packages,
        updated_by=current_user.user_id,
    )
    conn.commit()

    return ok({
        "desired": desired,
        "packages_dirty": is_sandbox_packages_dirty(conn),
    })


@router.post("/sandbox-packages/rebuild")
def trigger_sandbox_rebuild(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Trigger a sandbox image rebuild. Admin only."""
    enabled, _, _ = _sandbox_management_enabled()
    if not enabled:
        return JSONResponse(status_code=409, content=fail(
            "Sandbox package management not available", "sandbox_backend_unsupported",
        ))

    from app.services.sandbox_build_service import trigger_rebuild
    try:
        result = trigger_rebuild(conn, updated_by=current_user.user_id)
    except ValueError as exc:
        code = str(exc)
        if code.startswith("build_in_progress:"):
            build_id = code.split(":", 1)[1]
            return JSONResponse(status_code=409, content=fail(
                f"Build already in progress: {build_id}", "build_in_progress",
                data={"build_id": build_id},
            ))
        return JSONResponse(status_code=400, content=fail(str(exc), code))
    except Exception as exc:
        logger.exception("Sandbox rebuild trigger failed")
        return JSONResponse(status_code=500, content=fail(
            f"内部错误: {str(exc)[:200]}", "internal_error",
        ))

    return ok(result)


@router.post("/sandbox-packages/rollback")
def trigger_sandbox_rollback(
    payload: SandboxRollbackRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Rollback to a previous successful build. Admin only."""
    enabled, _, _ = _sandbox_management_enabled()
    if not enabled:
        return JSONResponse(status_code=409, content=fail(
            "Sandbox package management not available", "sandbox_backend_unsupported",
        ))

    from app.services.sandbox_build_service import rollback_to_build
    try:
        result = rollback_to_build(
            conn,
            target_build_id=payload.target_build_id,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        code = str(exc)
        if code.startswith("build_in_progress:"):
            return JSONResponse(status_code=409, content=fail(
                "Build in progress", "build_in_progress",
            ))
        status = 409 if code in ("build_image_missing",) else 404
        return JSONResponse(status_code=status, content=fail(str(exc), code))
    except Exception as exc:
        logger.exception("Sandbox rollback failed")
        return JSONResponse(status_code=500, content=fail(
            f"回滚失败: {str(exc)[:200]}", "internal_error",
        ))

    return ok(result)


@router.get("/sandbox-packages/builds/{build_id}/log")
def get_sandbox_build_log(
    build_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Get full build log for a specific build. Admin only."""
    from app.services.sandbox_build_service import get_build_log
    log_content = get_build_log(build_id)
    if log_content is None:
        return JSONResponse(status_code=404, content=fail(
            "Build log not found", "build_not_found",
        ))
    return PlainTextResponse(log_content)


# ─── LLM Model ──────────────────────────────────────────────────


class LlmModelUpdate(BaseModel):
    model_name: str


class Qwen36ThinkingModeUpdate(BaseModel):
    mode: str
    task_name: Optional[str] = None


class WebSearchSettingsUpdate(BaseModel):
    enabled: bool = False
    api_key: Optional[str] = None
    max_results_default: int = 5


class WebSearchTestRequest(BaseModel):
    query: str = "PPI adverse effects"
    max_results: Optional[int] = None


@router.get("/llm-model")
def api_get_llm_model(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Get current LLM model configuration."""
    return ok(get_llm_model_info(conn))


@router.put("/llm-model")
def api_set_llm_model(
    body: LlmModelUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update the global default LLM model. Admin only."""
    try:
        result = set_default_llm_model(
            conn, model_name=body.model_name, updated_by=current_user.user_id,
        )
    except ValueError as e:
        return JSONResponse(status_code=422, content=fail(str(e), "invalid_model"))
    return ok(result)


@router.patch("/llm-model/qwen36-thinking")
def api_set_qwen36_thinking_mode(
    body: Qwen36ThinkingModeUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update global or task-specific Qwen thinking mode. Admin only."""
    try:
        set_qwen36_thinking_mode(
            conn, mode=body.mode, task_name=body.task_name, updated_by=current_user.user_id,
        )
    except ValueError as e:
        return JSONResponse(status_code=422, content=fail(str(e), "invalid_qwen36_thinking_mode"))
    return ok(get_llm_model_info(conn))


@router.get("/web-search")
def api_get_web_search_settings(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Get web-search provider settings. Admin only; never returns the API key."""
    return ok(get_web_search_settings(conn))


@router.put("/web-search")
def api_update_web_search_settings(
    body: WebSearchSettingsUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update Tavily web-search settings. Admin only."""
    try:
        result = update_web_search_settings(
            conn,
            enabled=body.enabled,
            api_key=body.api_key,
            max_results_default=body.max_results_default,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        code = str(exc)
        if code == "web_search_api_key_required":
            return JSONResponse(status_code=422, content=fail("启用互联网检索前需要填写 Tavily API Key", code))
        return JSONResponse(status_code=422, content=fail(code, code))
    conn.commit()
    return ok(result)


@router.post("/web-search/test")
def api_test_web_search_settings(
    body: WebSearchTestRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Run a Tavily search probe using the saved encrypted key. Admin only."""
    return ok(test_web_search_settings(conn, query=body.query, max_results=body.max_results))


class RerankerSettingsUpdate(BaseModel):
    backend: str
    api_base: str = ""
    model_name: str = "bge-reranker-v2-m3"
    timeout_seconds: float = 15
    api_key: Optional[str] = None
    version: int

    class Config:
        extra = "forbid"


@router.get("/reranker")
def read_reranker_settings(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.reranker_settings_service import get_reranker_settings
    return ok(get_reranker_settings(conn))


@router.put("/reranker")
def save_reranker_settings(body: RerankerSettingsUpdate, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.reranker_settings_service import update_reranker_settings
    try:
        return ok(update_reranker_settings(conn, **body.model_dump(), updated_by=current_user.user_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reranker/test")
def probe_reranker_settings(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    import time
    from app.services.reranker_settings_service import resolve_reranker_settings
    from app.retrieval.reranker import rerank, rerank_before_deadline
    settings = resolve_reranker_settings(conn)
    if not settings.reranker_enabled:
        return ok({"ok": False, "reason": "重排未启用或配置不可用"})
    started = time.monotonic()
    result, reason = rerank_before_deadline("连接测试", [{"text": "这是不含用户资料的连接测试。"}],
        deadline_monotonic=started + settings.reranker_request_timeout_seconds, rerank_fn=rerank,
        runtime_settings=settings, top_k=1)
    return ok({"ok": bool(result and "_rerank_score" in result[0]), "reason": reason,
               "backend": settings.reranker_backend, "version": settings.config_version,
               "elapsed_ms": round((time.monotonic() - started) * 1000)})


class RunProcessRetentionUpdate(BaseModel):
    enabled: bool
    days: int = Field(default=90, ge=1, le=36500)
    exclude_run_ids: list[str] = Field(default_factory=list)


@router.get("/run-process-retention")
def read_run_process_retention(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.run_process_retention import settings
    return ok(settings(conn))


@router.put("/run-process-retention")
def save_run_process_retention(body: RunProcessRetentionUpdate, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.run_process_retention import save_settings
    try:
        return ok(save_settings(conn, **body.model_dump(), updated_by=current_user.user_id))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
