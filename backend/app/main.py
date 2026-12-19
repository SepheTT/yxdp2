from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import threading

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.forbidden_models import ForbiddenModelError
from app.core.request_transaction import RequestTransactionMiddleware
from app.schemas.common import fail

from app.api.v1.auth import router as auth_router
from app.api.v1.audits import router as audits_router
from app.api.v1.users import router as users_router
from app.api.v1.departments import router as departments_router
from app.api.v1.kb_submissions import router as kb_submissions_router
from app.api.v1.general_tasks import router as general_tasks_router
from app.api.v1.scheduled_tasks import router as scheduled_tasks_router
from app.api.v1.market import router as market_router
from app.api.v1.files import router as files_router
from app.api.v1.kb import router as kb_router
from app.api.v1.rule_assets import router as rule_assets_router
from app.api.v1.skill_test import router as skill_test_router
from app.api.v1.skill_runs import router as skill_runs_router
from app.api.v1.skill_assets import router as skill_assets_router
from app.api.v1.llm_registry import router as llm_registry_router
from app.api.v1.settings import router as settings_router
from app.api.v1.skills import router as skills_router
from app.api.v1.skills_from_blueprint import router as skills_from_blueprint_router
from app.api.v1.review_artifacts import router as review_artifacts_router
from app.api.v1.external import router as external_router
from app.api.v1.external_admin import router as external_admin_router
from app.api.v1.agent_admin import router as agent_admin_router
from app.api.v1.agents import router as agents_router
from app.api.v1.capability_library import router as capability_library_router
from app.api.v1.branding import router as branding_router
from app.api.v1.offline_delivery_status import router as offline_delivery_status_router
from app.api.v1.external_api_readiness import router as external_api_readiness_router
from app.api.v1.runtime_diagnostics import router as runtime_diagnostics_router
from app.api.v1.document_distillation import router as document_distillation_router
from app.api.v1.patient_records import router as patient_records_router
from app.api.v1.agent_groups import router as agent_groups_router
from app.api.v1.batch_jobs import router as batch_jobs_router
from app.api.v1.filex import router as filex_router
from app.api.v1.medcase_categories import router as medcase_categories_router
from app.api.v1.medcase_import import router as medcase_import_router
from app.api.v1.medcase_reports import router as medcase_reports_router
from app.api.v1.medcases import router as medcases_router
from app.api.v1.org_tasks import router as org_tasks_router
from app.api.v1.pharmacy import router as pharmacy_router
from app.api.v1.skill_conversations import router as skill_conversations_router
from app.api.internal.agent_runtime import router as internal_agent_runtime_router
from app.core.config import get_settings
from app.core.database import close_pool, fetch_one, get_conn, init_db, init_pool
from app.retrieval.pg_qdrant_stack import require_stack_or_raise
from app.services.bootstrap import ensure_seed_data
from app.services.kb_service import ensure_kb_chunk_index

logger = logging.getLogger(__name__)
STARTUP_BOOTSTRAP_LOCK_ID = 2026040502

try:  # Optional until dependency is installed in every environment.
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
except Exception:  # pragma: no cover - metrics fallback
    CONTENT_TYPE_LATEST = None  # type: ignore[assignment]
    generate_latest = None  # type: ignore[assignment]

settings = get_settings()
from app.startup.preflight import preflight_check_env_and_keys
preflight_check_env_and_keys(settings)
from app.core.execution_settings import rejection_requeue_codes
rejection_requeue_codes()  # an invalid value stops startup, not the first model call

app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(RequestTransactionMiddleware)
# The write-fence middleware runs before route dependency overrides.  Keep it
# dormant until the real application startup has initialized the database
# schema; this also keeps pre-lifespan TestClient requests from opening a
# second, uninitialized database path.
app.state.startup_complete = False


_CONTENT_MAINTENANCE_ALLOWED_MUTATIONS = (
    f"{settings.api_prefix}/skill-assets/content-deployments/",
    f"{settings.api_prefix}/sandbox/runs",
    f"{settings.api_prefix}/skill-editor/",
    f"{settings.api_prefix}/auth/",
)


def _content_maintenance_mutation_allowed(path: str) -> bool:
    if path.startswith("/internal/agent-runtime/v1/"):
        # Internal service-authenticated runtime commits must remain recoverable
        # while public product writes are fenced.
        return True
    if path in {
        f"{settings.api_prefix}/files",
        f"{settings.api_prefix}/library/files/upload",
    }:
        # Transient case upload used by the target-side full sandbox proof.
        return True
    if path in {f"{settings.api_prefix}/skill-runs/table-review/inspect",
                f"{settings.api_prefix}/skill-runs/table-review/preview"}:
        return True
    if path.startswith(f"{settings.api_prefix}/skill-editor/"):
        return path.endswith("/preview-stream") or "/previews/" in path
    return any(
        path.startswith(prefix)
        for prefix in _CONTENT_MAINTENANCE_ALLOWED_MUTATIONS
        if prefix != f"{settings.api_prefix}/skill-editor/"
    )


@app.middleware("http")
async def content_release_write_fence(request: Request, call_next):
    if (
        getattr(request.app.state, "startup_complete", False)
        and request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
    ):
        path = request.url.path
        if not _content_maintenance_mutation_allowed(path):
            from app.services.content_deployment_service import get_content_write_fence

            with get_conn() as conn:
                fence = get_content_write_fence(conn)
            if fence["active"]:
                return JSONResponse(
                    status_code=423,
                    content=fail(
                        "内容发布维护窗口已开启，新的业务写入暂时不可用",
                        "content_release_maintenance_active",
                        data={"deployment_id": fence.get("deployment_id")},
                    ),
                )
    return await call_next(request)


@app.exception_handler(ForbiddenModelError)
def _handle_forbidden_model(request: Request, exc: ForbiddenModelError) -> JSONResponse:
    """Banned model/endpoint is a rejected request, not a server fault.

    ForbiddenModelError subclasses RuntimeError, so route handlers that only
    catch ValueError would otherwise leak it as an unstructured HTTP 500.
    Registered once here so every current and future endpoint is covered.
    """
    return JSONResponse(status_code=400, content=fail(str(exc), "model_forbidden"))


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_origin_regex=settings.cors_allow_origin_regex or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Source-File-Sha256"],
)


def _mount_mcp_if_enabled() -> None:
    """Mount MCP app before startup so FastMCP lifespan is initialized correctly."""
    if not settings.feature_mcp:
        return
    if not settings.mcp_hmac_secret.strip():
        raise RuntimeError(
            "FEATURE_MCP=true but MCP_HMAC_SECRET is empty. "
            "Refusing to start without HMAC secret (fail-closed). "
            "Set MCP_HMAC_SECRET or disable FEATURE_MCP."
        )
    if not getattr(app.state, "mcp_mounted", False):
        from app.mcp.server import create_mcp_app

        mcp_app = create_mcp_app()
        app.mount("/mcp", mcp_app)
        app.state.mcp_app = mcp_app
        app.state.mcp_mounted = True
        logger.info("MCP endpoint mounted at /mcp")


_mount_mcp_if_enabled()


async def _start_mcp_lifespan_if_needed() -> None:
    """Mounted sub-app lifespan is not auto-started; start it explicitly."""
    mcp_app = getattr(app.state, "mcp_app", None)
    if not mcp_app:
        return
    inner = getattr(mcp_app, "app", mcp_app)
    router = getattr(inner, "router", None)
    lifespan_context = getattr(router, "lifespan_context", None) if router else None
    if lifespan_context is None:
        return
    cm = lifespan_context(inner)
    await cm.__aenter__()
    app.state.mcp_lifespan_cm = cm


async def _stop_mcp_lifespan_if_needed() -> None:
    cm = getattr(app.state, "mcp_lifespan_cm", None)
    if cm is None:
        return
    await cm.__aexit__(None, None, None)
    app.state.mcp_lifespan_cm = None


def _sync_kb_background() -> None:
    """No-op: automatic remote index rebuild removed.

    Remote index recovery is now admin-only via POST /api/v1/kb/rebuild-remote-index.
    Automatic startup rebuild was silently re-queuing index_status='failed' docs,
    making failure states non-sticky and harder to diagnose.

    Startup repair (ensure_kb_chunk_index) still runs and handles stale/stuck docs.
    """
    pass


def _publish_document_distillation_producer_identity() -> None:
    """Record which document-distillation namespace *this* API process submits to.

    Written after settings resolution, from the resolver the producer actually
    uses, so `status` can prove backend and worker agree instead of trusting the
    start script's intent or an open port.
    """
    try:
        from app.services.document_distillation_process_identity import (
            write_backend_process_identity_receipt,
        )
        from app.services.document_distillation_queue_identity import (
            get_document_distillation_queue_identity,
        )

        identity = get_document_distillation_queue_identity()
        write_backend_process_identity_receipt(identity=identity)
        logger.info(
            "document_distillation_queue_identity",
            extra={"event": "document_distillation_queue_identity", **identity.receipt()},
        )
    except Exception as exc:  # noqa: BLE001 - a receipt must never block startup
        logger.warning("document distillation identity receipt not written: %s", exc)


async def _warm_kb_fast_answer_reranker() -> None:
    """Load and score-probe the Fast Path reranker before serving chat traffic."""
    if (
        not settings.feature_chat
        or not settings.kb_fast_answer_enabled
        or not settings.reranker_enabled
        or settings.kb_fast_rerank_mode not in {"on", "auto"}
    ):
        app.state.kb_fast_reranker_readiness = {"skipped": True}
        return
    started = asyncio.get_running_loop().time()
    try:
        from app.retrieval.reranker import (
            assert_reranker_ready,
            warm_fast_answer_reranker_batch,
        )

        def load_and_warm() -> dict:
            status = assert_reranker_ready(load_model=True)
            status.update(warm_fast_answer_reranker_batch())
            return status

        status = await asyncio.wait_for(
            asyncio.to_thread(load_and_warm),
            timeout=90.0,
        )
        app.state.kb_fast_reranker_readiness = {
            "skipped": False,
            "loaded": bool(status.get("loaded")),
            "scoring_ready": bool(status.get("scoring_ready")),
            "batch_probe_pair_count": int(status.get("batch_probe_pair_count") or 0),
            "batch_probe_elapsed_ms": float(status.get("batch_probe_elapsed_ms") or 0),
            "elapsed_ms": round(
                (asyncio.get_running_loop().time() - started) * 1000,
                1,
            ),
        }
        logger.info(
            "kb-fast reranker readiness: %s",
            app.state.kb_fast_reranker_readiness,
        )
    except Exception as exc:  # reranker already has fail-safe score passthrough
        app.state.kb_fast_reranker_readiness = {
            "skipped": False,
            "loaded": False,
            "scoring_ready": False,
            "elapsed_ms": round(
                (asyncio.get_running_loop().time() - started) * 1000,
                1,
            ),
            "error": type(exc).__name__,
        }
        logger.exception("kb-fast reranker warmup failed; requests will degrade safely")


@app.on_event("startup")
async def startup() -> None:
    _publish_document_distillation_producer_identity()
    init_pool()
    with get_conn() as conn:
        logger.info("Waiting for startup bootstrap lock")
        conn.execute("SELECT pg_advisory_lock(%s)", (STARTUP_BOOTSTRAP_LOCK_ID,)).fetchone()
        logger.info("Startup bootstrap lock acquired")
        try:
            init_db()
            require_stack_or_raise()
            ensure_seed_data(conn, ensure_retrieval_schema=False)
            from app.services.llm_registry_service import (
                bootstrap_llm_registry,
                effective_model_registry_mode,
                ensure_document_model_general_task_route,
                ensure_document_rag_answer_task_route,
                ensure_document_visual_qa_task_route,
                ensure_document_visual_structure_task_route,
                ensure_document_visual_table_task_route,
                ensure_exactly_one_active_default,
                ensure_general_authoring_task_route,
                phase0_status,
                sync_registry_models_from_settings,
            )
            try:
                bootstrap_llm_registry(conn)
                try:
                    with conn.transaction():
                        sync_registry_models_from_settings(conn)
                except ForbiddenModelError:
                    # Never downgrade the ban to a warning: registry_enabled=false
                    # would otherwise keep a legacy MiniMax provider/model alive.
                    logger.error(
                        "startup_failed",
                        extra={"event": "startup_failed", "code": "model_forbidden", "stage": "stage2_model_sync"},
                    )
                    raise
                except Exception as exc:
                    if settings.model_registry_enabled in {"shadow", "true"}:
                        if not isinstance(exc, RuntimeError):
                            logger.error(
                                "startup_failed",
                                extra={"event": "startup_failed", "code": type(exc).__name__, "stage": "stage2_model_sync"},
                            )
                        raise
                    logger.warning("LLM registry model sync skipped: %s", exc)
                registry_row = fetch_one(conn, "SELECT count(*) AS c FROM llm_provider")
                registry_count = (registry_row or {}).get("c")
                if int(registry_count or 0) > 0:
                    ensure_exactly_one_active_default(conn)
                    try:
                        with conn.transaction():
                            ensure_general_authoring_task_route(conn)
                    except ForbiddenModelError:
                        raise
                    except Exception as exc:
                        # Missing authoring route disables creation only, not the platform.
                        logger.error("General authoring route unavailable: %s", exc)
                registry_mode = effective_model_registry_mode(conn, settings)
                if registry_mode == "true":
                    try:
                        with conn.transaction():
                            ensure_document_rag_answer_task_route(conn)
                            ensure_document_model_general_task_route(conn)
                    except ValueError as exc:
                        # No unique default chat model: document answers stay unavailable, startup continues.
                        logger.error("Document answer routes unavailable: %s", exc)
                from app.services.patient_record_models import ensure_patient_record_task_routes
                try:
                    with conn.transaction():
                        ensure_patient_record_task_routes(conn)
                except ValueError as exc:
                    # Missing Qwen disables patient model tasks, not raw-file reading.
                    logger.error("Patient-record model tasks unavailable: %s", exc)
                from app.services.check_runner.llm import ensure_routes as ensure_check_runner_routes
                try:
                    with conn.transaction():
                        ensure_check_runner_routes(conn)
                except ValueError as exc:
                    logger.error("Check runner model tasks unavailable: %s", exc)
                visual_enabled = (
                    settings.knowledge_document_visual_policy != "disabled"
                    and settings.knowledge_document_visual_mode != "off"
                )
                if visual_enabled:
                    if effective_model_registry_mode(conn, settings) != "true":
                        raise RuntimeError("document_visual_structure_requires_model_registry")
                    with conn.transaction():
                        ensure_document_visual_structure_task_route(conn)
                        ensure_document_visual_table_task_route(conn)
                        ensure_document_visual_qa_task_route(conn)
            except ForbiddenModelError:
                logger.error(
                    "startup_failed",
                    extra={"event": "startup_failed", "code": "model_forbidden", "stage": "stage2"},
                )
                raise
            except RuntimeError as exc:
                if settings.model_registry_enabled in {"shadow", "true"}:
                    logger.error(
                        "startup_failed",
                        extra={"event": "startup_failed", "code": str(exc), "stage": "stage2"},
                    )
                    raise
                logger.warning("LLM registry bootstrap skipped: %s", exc)
            app.state.phase0_status = phase0_status(conn)
            ensure_kb_chunk_index(conn, force=False)
            conn.commit()
            logger.info("Seed data initialized successfully")
        finally:
            conn.rollback()
            conn.execute("SELECT pg_advisory_unlock(%s)", (STARTUP_BOOTSTRAP_LOCK_ID,)).fetchone()
            conn.commit()
    from app.services.upload_service import cleanup_stale_uploads, reconcile_db_against_disk
    cleanup_stale_uploads()
    # Storage 1: reconcile DB records against disk. Flags records whose local
    # file has been deleted off disk (git clean, manual rm, volume migration,
    # etc.) as storage_status='missing' so UI / runtime stop treating lost
    # attachments as available.
    reconcile_db_against_disk()
    from app.services.general_agent_runtime_service import janitor_cleanup_stale
    janitor_cleanup_stale()
    from app.services.general_task_service import janitor_cleanup_stale_general_runs
    janitor_cleanup_stale_general_runs()
    from app.services.sandbox_resource_janitor import janitor_cleanup_sandbox_resources
    with get_conn() as conn:
        sandbox_janitor_result = janitor_cleanup_sandbox_resources(conn)
        conn.commit()
    if not sandbox_janitor_result.get("docker_available", True):
        logger.warning("Sandbox resource janitor skipped: %s", sandbox_janitor_result.get("error"))
    elif sandbox_janitor_result.get("removed") or sandbox_janitor_result.get("failed"):
        logger.warning(
            "Sandbox resource janitor: scanned=%s removed=%s failed=%s",
            sandbox_janitor_result.get("scanned"),
            sandbox_janitor_result.get("removed"),
            sandbox_janitor_result.get("failed"),
        )
    from app.external.worker import janitor_cleanup_stale_external_runs
    with get_conn() as conn:
        janitor_cleanup_stale_external_runs(conn)
        conn.commit()
    # Sandbox backend readiness check
    if settings.sandbox_backend == "nsjail":
        from app.services.sandbox_backend_adapter import resolve_effective_backend
        effective = resolve_effective_backend()
        if effective == "none":
            if settings.sandbox_nsjail_strict:
                raise RuntimeError(
                    "No sandbox backend available (neither nsjail nor Docker). "
                    "SANDBOX_NSJAIL_STRICT=true prevents startup."
                )
            logger.error("No sandbox backend available, deep_agent tasks will fail")
        elif effective == "docker" and settings.sandbox_nsjail_strict:
            raise RuntimeError(
                "nsjail readiness check failed at startup. "
                "SANDBOX_NSJAIL_STRICT=true prevents Docker fallback."
            )
        elif effective == "docker":
            logger.warning("nsjail not available, deep_agent will use Docker fallback")
        else:
            logger.info("Sandbox backend: nsjail (effective)")
    await _warm_kb_fast_answer_reranker()
    await _start_mcp_lifespan_if_needed()
    threading.Thread(target=_sync_kb_background, daemon=True).start()
    if settings.agent_runtime_enabled:
        from app.services.agent_runtime_reconciler import start_agent_runtime_reconciler

        app.state.agent_runtime_reconciler_task = start_agent_runtime_reconciler()
    app.state.startup_complete = True
    # Startup and periodic scans share the same heartbeat-aware CAS transition.
    async def _reap_general_runs() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(janitor_cleanup_stale_general_runs)
            except Exception:
                logger.exception("general run heartbeat cleanup failed")

    app.state.general_run_reaper_task = asyncio.create_task(_reap_general_runs())


@app.on_event("shutdown")
async def shutdown() -> None:
    app.state.startup_complete = False
    general_reaper = getattr(app.state, 'general_run_reaper_task', None)
    if general_reaper is not None:
        general_reaper.cancel()
        with suppress(asyncio.CancelledError):
            await general_reaper
        app.state.general_run_reaper_task = None
    reconciler_task = getattr(app.state, "agent_runtime_reconciler_task", None)
    if reconciler_task is not None:
        reconciler_task.cancel()
        with suppress(asyncio.CancelledError):
            await reconciler_task
        app.state.agent_runtime_reconciler_task = None
    from app.services.general_task_service import _EXECUTOR
    await _stop_mcp_lifespan_if_needed()
    _EXECUTOR.shutdown(wait=False)
    close_pool()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


if generate_latest is not None and CONTENT_TYPE_LATEST is not None:
    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(auth_router, prefix=settings.api_prefix)
app.include_router(branding_router, prefix=settings.api_prefix)
app.include_router(users_router, prefix=settings.api_prefix)
app.include_router(departments_router, prefix=settings.api_prefix)
app.include_router(files_router, prefix=settings.api_prefix)
app.include_router(rule_assets_router, prefix=settings.api_prefix)
app.include_router(skills_from_blueprint_router, prefix=settings.api_prefix)
app.include_router(skills_router, prefix=settings.api_prefix)
app.include_router(review_artifacts_router, prefix=settings.api_prefix)
app.include_router(external_router, prefix=settings.api_prefix)
app.include_router(external_admin_router, prefix=settings.api_prefix)
app.include_router(agent_admin_router, prefix=settings.api_prefix)
app.include_router(agents_router, prefix=settings.api_prefix)
app.include_router(capability_library_router, prefix=settings.api_prefix)
app.include_router(kb_router, prefix=settings.api_prefix)
app.include_router(kb_submissions_router, prefix=settings.api_prefix)
app.include_router(settings_router, prefix=settings.api_prefix)
app.include_router(llm_registry_router, prefix=settings.api_prefix)

from app.api.v1.library import router as library_router
app.include_router(library_router, prefix=settings.api_prefix)
from app.api.v1.label_library import router as label_library_router
app.include_router(label_library_router, prefix=settings.api_prefix)
from app.api.v1.vocabulary import router as vocabulary_router
app.include_router(vocabulary_router, prefix=settings.api_prefix)
app.include_router(patient_records_router, prefix=settings.api_prefix)
app.include_router(agent_groups_router, prefix=settings.api_prefix)
app.include_router(batch_jobs_router, prefix=settings.api_prefix)
app.include_router(filex_router, prefix=settings.api_prefix)
app.include_router(medcase_categories_router, prefix=settings.api_prefix)
app.include_router(medcase_import_router, prefix=settings.api_prefix)
app.include_router(medcase_reports_router, prefix=settings.api_prefix)
app.include_router(medcases_router, prefix=settings.api_prefix)
app.include_router(org_tasks_router, prefix=settings.api_prefix)
app.include_router(pharmacy_router, prefix=settings.api_prefix)
app.include_router(skill_conversations_router, prefix=settings.api_prefix)
app.include_router(audits_router, prefix=settings.api_prefix)
app.include_router(offline_delivery_status_router, prefix=settings.api_prefix)
app.include_router(external_api_readiness_router, prefix=settings.api_prefix)
app.include_router(runtime_diagnostics_router, prefix=settings.api_prefix)
app.include_router(document_distillation_router, prefix=settings.api_prefix)
app.include_router(internal_agent_runtime_router)
app.include_router(market_router, prefix=settings.api_prefix)
app.include_router(general_tasks_router, prefix=settings.api_prefix)
app.include_router(skill_runs_router, prefix=settings.api_prefix)
app.include_router(skill_assets_router, prefix=settings.api_prefix)
if settings.feature_scheduler:
    app.include_router(scheduled_tasks_router, prefix=settings.api_prefix)
app.include_router(skill_test_router, prefix=settings.api_prefix)


from app.api.v1.skill_run import router as skill_run_router
app.include_router(skill_run_router, prefix=settings.api_prefix)

# Always-on routes (not gated by feature flags)
from app.api.v1.features import router as features_router
app.include_router(features_router, prefix=settings.api_prefix)


# Managed external connections belong to the platform administration surface,
# not to Skill Studio: a published Skill or Workflow must still resolve its
# connection when the authoring flag is off. Every route is admin-only.
from app.api.v1.managed_external_connections import router as managed_external_connections_router
app.include_router(managed_external_connections_router, prefix=settings.api_prefix)

# Workflow V2 Studio projections (safe resource catalog, draft autosave CAS,
# publish readiness). Every route re-checks FEATURE_GENERAL_WORKFLOW_V2 itself
# and 404s while it is off, so registering it here cannot open a V2 entry.
from app.api.v1.workflow_v2_studio import router as workflow_v2_studio_router
app.include_router(workflow_v2_studio_router, prefix=settings.api_prefix)

if settings.feature_chat:
    from app.api.v1.chat import router as chat_router
    app.include_router(chat_router, prefix=settings.api_prefix)
    # Unified chat artifacts v1 — JOB-path indexing常开; UI consumption may still be
    # gated by settings.feature_chat_artifacts at the view layer.
    from app.api.v1.artifacts import router as artifacts_router
    app.include_router(artifacts_router, prefix=settings.api_prefix)

if settings.feature_skill_studio:
    if not settings.studio_token_secret:
        raise RuntimeError(
            "STUDIO_TOKEN_SECRET or MCP_HMAC_SECRET must be set when FEATURE_SKILL_STUDIO is enabled"
        )
    from app.api.v1.general_authoring import router as general_authoring_router
    app.include_router(general_authoring_router, prefix=settings.api_prefix)
