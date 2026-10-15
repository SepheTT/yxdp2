from __future__ import annotations

import builtins
import json
import logging
import math
import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed


logger = logging.getLogger(__name__)


def _parse_optional_bool(val: str | None) -> bool | None:
    """Parse an optional boolean env var. Returns None if unset/empty."""
    if val is None or val.strip() == "":
        return None
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_bool_env(name: str, default: bool = False) -> bool:
    parsed = _parse_optional_bool(os.getenv(name))
    return default if parsed is None else parsed


def _parse_strict_bool_env(name: str, default: bool = False) -> bool:
    """Parse an opt-in boolean without silently enabling an invalid value."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError(f"{name} must be 'true' or 'false'")


def _parse_csv_env(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "") or ""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _bounded_float_env(name: str, default: float, *, minimum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return max(float(minimum), float(default))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning("invalid %s; using safe default", name)
        return max(float(minimum), float(default))
    if not math.isfinite(value):
        logger.warning("non-finite %s; using safe default", name)
        return max(float(minimum), float(default))
    return max(float(minimum), value)


def _strict_bounded_int_env(
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    """Parse a bounded integer and reject invalid explicit configuration."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return int(default)
    try:
        value = int(raw.strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{name} must be an integer between {minimum} and {maximum}"
        ) from exc
    if value < minimum or value > maximum:
        raise ValueError(
            f"{name} must be an integer between {minimum} and {maximum}"
        )
    return value


def _parse_json_mapping_env(raw: str | None, *, field_name: str) -> dict[str, str]:
    value = str(raw or "").strip()
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{field_name} must be a JSON object")

    result: dict[str, str] = {}
    for key, item in parsed.items():
        name = str(key or "").strip()
        model = str(item or "").strip()
        if not name or not model:
            continue
        result[name] = model
    return result


@dataclass(frozen=True)
class Settings:
    source_qa_allowed_user_ids: tuple[str, ...]
    source_qa_enabled: bool
    source_qa_default_enabled: bool
    chat_source_continuation_enabled: bool
    app_name: str
    api_prefix: str
    repo_root: Path
    storage_root: Path
    external_artifact_root: Path
    skill_asset_repo_root: Path
    skill_asset_max_file_bytes: int
    skill_asset_max_total_bytes: int
    skill_asset_max_file_count: int
    # M4 only: independent facts worker; OCR/document worker stays max_jobs=1.
    patient_record_fact_record_calls: bool
    patient_record_fact_max_jobs: int  # default 2 concurrent generations per worker (shared hospital GPUs)
    patient_record_fact_concurrency: int  # default 4 in-flight requests per generation (shared hospital GPUs)
    patient_record_fact_run_seconds: int  # default 840; reserve 60s before arq timeout
    # vLLM priority for patient-record model calls (larger = later). Unset = not sent;
    # only set when vLLM runs with --scheduling-policy priority.
    patient_record_fact_request_priority: Optional[int]
    patient_record_report_json_schema: bool
    patient_record_max_file_size_bytes: int
    content_environment_key: str
    build_git_commit: str
    external_facade_global_active_run_limit: int
    external_facade_active_freshness_minutes: int
    file_resolver_mode: str
    allow_missing_source_cache_fallback: bool
    uploads_dir: Path
    parsed_dir: Path
    reports_dir: Path
    default_model_name: str
    default_model_version: str
    llm_enabled: bool
    llm_mock_mode: bool
    llm_api_base: str
    llm_api_key: str
    llm_model_name: str
    llm_force_default_model_for_tasks: bool
    llm_task_model_overrides: dict[str, str]
    llm_temperature: float
    llm_top_p: float
    llm_max_tokens: int
    llm_timeout_seconds: int
    llm_retry_attempts: int
    llm_retry_backoff_seconds: float
    llm_enable_thinking: bool
    llm_reasoning_split: bool
    settings_encryption_key_present: bool
    model_registry_enabled: str
    retrieval_stack: str
    retrieval_strict: bool
    pg_dsn: str
    pg_schema: str
    pg_timeout_seconds: int
    vector_backend: str
    qdrant_url: str
    qdrant_api_key: str
    qdrant_collection: str
    qdrant_timeout_seconds: int
    embedding_model_name: str
    embedding_model_revision: str
    embedding_api_base: str
    embedding_api_key: str
    embedding_dim: int
    embedding_timeout_seconds: int
    default_agent_kb_query_embedding_timeout_seconds: float
    default_agent_kb_retrieval_deadline_seconds: float
    kb_fast_answer_enabled: bool
    kb_fast_rerank_mode: str
    kb_fast_max_output_tokens: int
    kb_fast_validated_replay_cache_enabled: bool
    kb_fast_validated_replay_cache_ttl_seconds: int
    kb_fast_model_config_version: str
    document_rag_related_evidence_preview_enabled: bool
    document_rag_related_evidence_preview_max_items: int
    document_rag_related_evidence_preview_max_chars: int
    document_rag_prose_response_mode: str
    document_rag_answerability_runtime_mode: str
    document_rag_structural_qa_mode: str
    document_source_quote_experiment_enabled: bool
    default_agent_composable_qfo_enabled: bool
    default_agent_json_review_enabled: bool
    document_source_quote_resource_policy: str
    document_source_quote_retrieval_strategy: str
    document_source_quote_semantic_external_authorized: bool
    reranker_enabled: bool
    reranker_backend: str
    reranker_model_name: str
    reranker_use_fp16: bool
    reranker_reuse_probe_enabled: bool
    source_qa_cpu_probe_reuse_enabled: bool
    reranker_api_base: str
    reranker_api_key: str
    reranker_request_timeout_seconds: float
    evidence_rerank_strategy: str
    evidence_rerank_top_k: int
    evidence_rerank_llm_fallback_enabled: bool
    guardrails_enabled: bool
    strict_evidence_gate: bool
    coverage_recovery_mode: str  # "off" | "insufficient_only" | "full"
    redis_url: str
    # New document engines remain dormant until a comparison pack is reviewed
    # and the corresponding activation is explicitly approved.
    non_pdf_parser_backend: str  # legacy | anydoc
    grounded_extraction_engine: str  # current | langextract
    knowledge_document_visual_policy: str  # disabled | local_trusted | external_authorized
    knowledge_document_visual_mode: str  # off | shadow | active
    knowledge_document_table_candidate_isolation_mode: str  # off | shadow | active
    # Exact sha256 receipt of the reviewed >=50-region negative benchmark.
    # The configured report must independently reproduce this receipt; an
    # arbitrary sha256-looking value never activates strict isolation.
    knowledge_document_table_candidate_negative_benchmark_receipt: str
    knowledge_document_table_candidate_negative_benchmark_report: str
    anydoc_max_input_bytes: int
    anydoc_timeout_seconds: int
    anydoc_max_rss_bytes: int
    grounded_extraction_max_char_buffer: int
    grounded_extraction_max_model_calls_interactive: int
    grounded_extraction_max_eligible_chars_interactive: int
    grounded_extraction_timeout_seconds_interactive: int
    grounded_extraction_max_model_calls_batch: int
    grounded_extraction_max_eligible_chars_batch: int
    grounded_extraction_timeout_seconds_batch: int
    document_distillation_unit_target_chars: int
    document_distillation_unit_max_chars: int
    document_distillation_max_units: int
    document_distillation_max_input_tokens: int
    document_distillation_unit_output_tokens: int
    document_distillation_max_node_calls: int
    document_distillation_max_verified_quote_chars: int
    document_distillation_max_structure_units: int
    document_distillation_worker_timeout_seconds: int
    # Which local run instance owns the document-distillation queue. Empty keeps
    # the pre-namespace queue/job/payload surface byte for byte; see
    # `app.services.document_distillation_queue_identity`.
    document_distillation_runtime_id: str
    langfuse_enabled: bool
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_host: str
    pg_pool_min_size: int
    pg_pool_max_size: int
    cors_allow_origins: tuple[str, ...]
    cors_allow_origin_regex: str
    debug_override_token: str
    # Capability defaults follow release status: completed user capabilities
    # default ON, while reserved or dependency-bound capabilities stay OFF.
    feature_skill_profile_router: bool
    feature_general_engine: bool
    # V2 declarative runner takeover (default OFF). When enabled, only the
    # explicit skill_id / capability_type allowlists are routed through the V2
    # pipeline runner; everything else stays on V1.
    v2_runner_enabled: bool
    v2_runner_skill_allowlist: tuple[str, ...]
    v2_runner_capability_allowlist: tuple[str, ...]
    skill_runs_create_accept: bool
    worker_metrics_port: int
    review_run_reaper_interval_seconds: int
    nl_authoring_alert_scan_interval_seconds: int
    nl_authoring_alert_renotify_after_hours: int
    general_authoring_turn_budget_seconds: float
    review_run_stale_running_minutes: int
    general_run_stale_heartbeat_seconds: float
    review_run_stale_enqueue_minutes: int
    feature_linearrag: bool
    feature_kb_flex_binding: bool
    feature_system_kb_tab: bool
    feature_skill_market: bool
    runtime_policy_enforcement: str  # off | shadow | enforce
    feature_product_registry_v1: bool
    feature_product_registry_llm_intent: bool
    feature_product_shell_v1: bool
    feature_agent_catalog_v1: bool
    feature_agent_workspace_v1: bool
    feature_execution_view_v1: bool
    feature_work_context_v1: bool
    feature_clinical_table_batch: bool
    feature_launch_input_validator: bool
    feature_launch_contract_v2_infer: bool
    feature_selected_skill_snapshot_v1: bool
    feature_retry_inherit_snapshot: bool
    # general_workflow_v2 (nodes, editor, test, publish and every run entry).
    # Released default ON. An explicit OFF or unknown frontend state still fails
    # closed, and V2/unknown formats never fall back to V1.
    feature_general_workflow_v2: bool
    admin_token: str
    skill_market_github_sources: str
    github_token: str
    # MCP integration
    feature_mcp: bool
    mcp_hmac_secret: str
    mcp_timestamp_tolerance_sec: int
    nanobot_container_name: str
    nanobot_config_dir: str
    im_report_strict_mode: bool
    # Skill Studio
    feature_skill_studio: bool
    studio_token_secret: str
    studio_file_limit: bool  # enforce max file count per AI Create request
    studio_file_role_gate: bool  # enforce confirmed file_roles match current file_ids
    studio_max_files: int  # max files per AI Create request (default 8)
    studio_eval_skill_enabled: bool  # kill switch for eval_skill tool
    # Chat feature
    feature_chat: bool
    feature_chat_artifacts: bool  # interactive artifact rendering in chat
    feature_default_agent_chat: bool  # fail-closed kill switch for Pi-only ordinary Chat
    chat_orchestration_v2: bool  # multi-skill orchestration enhancements
    chat_max_history_messages: int
    chat_max_tool_rounds: int
    skill_tool_loop_max_input_tokens: int
    skill_tool_loop_max_seconds: int
    skill_tool_loop_finalize_reserve_seconds: int
    chat_stream_timeout_seconds: int
    chat_available_models: str
    # Pi-based Agent Runtime V1 internal control plane (disabled by default).
    agent_runtime_enabled: bool
    agent_runtime_node_url: str
    agent_runtime_python_gateway_url: str
    agent_runtime_node_service_token: str
    agent_runtime_python_service_token: str
    agent_runtime_grant_derivation_key: str
    agent_runtime_pg_schema: str
    agent_runtime_provisioning_timeout_ms: int
    agent_runtime_provisioning_max_prepare_attempts: int
    agent_runtime_start_timeout_ms: int
    agent_runtime_reconcile_interval_ms: int
    agent_runtime_test_only_effect_probe_enabled: bool
    agent_runtime_experimental_authoring_enabled: bool
    # Deep Agents
    deep_agent_planning: bool  # enable <<<PLAN>>> sentinel + multi-step execution
    deep_agent_context_compression: bool  # stdout offload + sliding window trim
    deep_agent_tool_runtime_enabled: bool  # enable tool_runtime_v1 protocol
    deep_agent_tool_runtime_skill_allowlist: str  # comma-separated skill_id allowlist, empty = all
    tool_runtime_evidence_tokens_enabled: bool  # mint per-run evidence tokens for tool_runtime_v1 host evidence tools
    tool_runtime_case_context_enabled: bool  # enable synthetic case context host tool for tool_runtime_v1
    tool_runtime_network_tools_enabled: bool  # enable host-side public web tools for network-enabled tool_runtime_v1 skills
    tool_runtime_sqlite_tools_enabled: bool  # deployment-level kill switch for sandbox SQLite read tools
    tool_runtime_validation_tools_enabled: bool  # deployment-level kill switch for sandbox validation file tools
    execution_budget_shadow_enabled: bool  # observe budget classes without changing enforcement
    web_search_provider: str  # none | future provider ids for tool_runtime web_search
    web_search_api_key: str
    web_search_api_base: str
    web_search_timeout_seconds: int
    document_section_llm_classifier_enabled: bool  # opt-in LLM section detection for tool_runtime prewarm
    # Chart QC migration
    qc_llm_mode: str  # live | record | replay
    qc_llm_trace_dir: str
    chart_qc_rule_gate_v2: bool
    chart_qc_new_catalog: bool
    chart_qc_catalog_shadow_eval: str  # off | shadow_run
    chart_qc_compiler: str  # legacy | new_shadow | new_primary
    chart_qc_project_to_review_runs: bool
    chart_qc_read_source: str  # hybrid_w1 | qc_tables
    # Scheduler
    feature_scheduler: bool
    scheduler_max_tasks_per_user: int
    scheduler_min_interval_seconds: int
    # LinearRAG General
    feature_linearrag_general_enabled: bool
    linearrag_general_mode: str  # off | shadow | live
    linearrag_general_skill_allowlist: str
    # Deep Agents sandbox
    sandbox_backend: str  # "docker" | "nsjail"
    sandbox_nsjail_strict: bool  # True = no fallback to Docker (for gray/prod)
    sandbox_image: str
    sandbox_staged_dir: str
    sandbox_timeout_seconds: int
    sandbox_host_storage_root: str
    nsjail_bin: str
    nsjail_cfg: str
    nsjail_rootfs: str
    # KB PDF engine upgrade
    kb_pdf_engine_router_enabled: bool
    pdf_engine_router_enabled: bool | None  # New: overrides kb_pdf_engine_router_enabled when set
    pdf_parse_engine_default: str  # "fast" | "vlm_ocr" | "force_vlm_ocr"
    vlm_ocr_enabled: bool
    vlm_ocr_api_base: str
    ocr_adapter_ready_url: str
    vlm_ocr_internal_token: str
    vlm_ocr_model: str
    vlm_ocr_max_pages: int
    vlm_ocr_timeout_seconds: int
    vlm_ocr_retry_local_timeout: bool
    # Evidence Convergence Layer (ECL) — global kill-switch; default OFF → layer dormant (zero behavior change)
    evidence_convergence_enabled: bool
    # Skill matching
    skill_match_semantic_rerank: bool  # True = enable embedding-based semantic rerank for skill auto-matching
    # Auth
    auth_user_tokens: str  # format: "user1:token1,user2:token2" (deprecated, use user_api_tokens table)
    auth_debug_mode: bool  # True = trust X-User-Id header (local dev only)
    # JWT Auth (PR1-RBAC)
    jwt_secret: str
    jwt_expire_hours: int
    initial_admin_username: str
    initial_admin_password: str


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return

    for line in raw.splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if "=" not in text:
            continue
        key, value = text.split("=", 1)
        name = key.strip()
        if not name or name in os.environ:
            continue
        parsed = value.strip().strip('"').strip("'")
        os.environ[name] = parsed


_VALID_RECOVERY_MODES = {"off", "insufficient_only", "full"}
_VALID_QC_LLM_MODES = {"live", "record", "replay"}
_VALID_CHART_QC_CATALOG_SHADOW_EVAL = {"off", "shadow_run"}
_VALID_CHART_QC_COMPILER = {"legacy", "new_shadow", "new_primary"}
_VALID_CHART_QC_READ_SOURCE = {"hybrid_w1", "qc_tables"}
_VALID_MODEL_REGISTRY_ENABLED = {"false", "shadow", "true"}
_VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES = {
    "legacy",
    "qualified_fallback",
    "enforce",
}
_VALID_DOCUMENT_RAG_PROSE_RESPONSE_MODES = {"legacy", "evidence_only"}
_VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES = {"off", "shadow", "active"}
_VALID_RUNTIME_POLICY_ENFORCEMENT = {"off", "shadow", "enforce"}
_VALID_PDF_PARSE_ENGINE_DEFAULTS = {"fast", "vlm_ocr", "force_vlm_ocr"}
_VALID_NON_PDF_PARSER_BACKENDS = {"legacy", "anydoc"}
_VALID_GROUNDED_EXTRACTION_ENGINES = {"current", "langextract"}
_VALID_KNOWLEDGE_DOCUMENT_VISUAL_POLICIES = {"disabled", "local_trusted", "external_authorized"}
_VALID_KNOWLEDGE_DOCUMENT_VISUAL_MODES = {"off", "shadow", "active"}
_VALID_KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_ISOLATION_MODES = {"off", "shadow", "active"}
_REMOVED_PDF_PARSE_ENGINE_DEFAULTS = {"legacy", "opendataloader", "adaptive"}


def _resolve_config_path(raw_path: str, *, repo_root: Path) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path.resolve(strict=False)


def _path_is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except (ValueError, OSError):
        return False


def _detect_repo_root(current_file: Path | None = None) -> Path:
    """Find the project root in both monorepo checkouts and backend images."""
    current = (current_file or Path(__file__)).resolve(strict=False)

    for parent in current.parents:
        if (parent / "backend" / "app").is_dir() and (
            (parent / "frontend").is_dir()
            or (parent / ".git").exists()
            or (parent / "docker-compose.prod.yml").is_file()
        ):
            return parent

    for parent in current.parents:
        if (parent / "app").is_dir() and (
            (parent / "pyproject.toml").is_file()
            or (parent / "Dockerfile").is_file()
        ):
            return parent

    # Fallback for the production image shape: /app/app/core/config.py -> /app.
    # Avoid parents[3], which becomes "/" in the backend Docker image.
    return current.parents[2] if len(current.parents) > 2 else current.parent


def _resolve_storage_root(repo_root: Path) -> Path:
    """Resolve STORAGE_ROOT and reject git-tree storage unless explicitly allowed."""
    env_storage_root = os.getenv("STORAGE_ROOT", "").strip()
    default_storage_root = Path.home() / ".yxdp2" / "storage"
    storage_root = (
        _resolve_config_path(env_storage_root, repo_root=repo_root)
        if env_storage_root
        else default_storage_root.resolve(strict=False)
    )

    if _path_is_inside(storage_root, repo_root):
        if not _parse_bool_env("ALLOW_UNSAFE_REPO_STORAGE", False):
            raise RuntimeError(
                "STORAGE_ROOT resolves inside the git worktree, which can delete uploaded "
                "source files during repo cleanup. Move STORAGE_ROOT outside the repo "
                f"(for example {default_storage_root}, or another durable absolute path) "
                "or set ALLOW_UNSAFE_REPO_STORAGE=true "
                "only for an explicit throwaway environment."
            )
        logging.getLogger("app.core.config").warning(
            "ALLOW_UNSAFE_REPO_STORAGE=true: using in-repo STORAGE_ROOT=%s. "
            "Uploaded files may be removed by git clean or workspace cleanup.",
            storage_root,
        )
    return storage_root


def _validated_enum_env(env_name: str, default: str, valid_values: set[str]) -> str:
    value = (os.getenv(env_name, default) or "").strip().lower() or default
    if value not in valid_values:
        logging.getLogger("app.core.config").warning(
            "%s='%s' invalid, falling back to '%s'", env_name, value, default
        )
        return default
    return value


def _validated_pdf_parse_engine_default() -> str:
    raw = os.getenv("PDF_PARSE_ENGINE_DEFAULT")
    if raw is None or raw.strip() == "":
        return "force_vlm_ocr"
    value = raw.strip().lower()
    if value in _REMOVED_PDF_PARSE_ENGINE_DEFAULTS:
        logging.getLogger("app.core.config").warning(
            "PDF_PARSE_ENGINE_DEFAULT='%s' has been removed, falling back to 'fast'",
            value,
        )
        return "fast"
    if value not in _VALID_PDF_PARSE_ENGINE_DEFAULTS:
        logging.getLogger("app.core.config").warning(
            "PDF_PARSE_ENGINE_DEFAULT='%s' invalid, falling back to 'fast'",
            value,
        )
        return "fast"
    return value


def _validated_recovery_mode() -> str:
    mode = os.getenv("COVERAGE_RECOVERY_MODE", "insufficient_only").strip().lower()
    if mode not in _VALID_RECOVERY_MODES:
        logging.getLogger("app.core.config").warning(
            "COVERAGE_RECOVERY_MODE='%s' invalid, falling back to 'insufficient_only'", mode
        )
        return "insufficient_only"
    return mode


def _auto_jwt_secret() -> str:
    """Generate a stable JWT secret when JWT_SECRET is not set.

    Persists the generated secret to .jwt_secret in the repo root so that
    all workers and restarts use the same key. This avoids intermittent 401s
    in uvicorn --reload and multi-worker deployments.
    """
    import secrets as _secrets
    import tempfile
    # Store outside repo tree to avoid accidental commit
    secret_file = Path.home() / ".medai_jwt_secret"
    if secret_file.exists():
        stored = secret_file.read_text().strip()
        if stored:
            return stored
    secret = _secrets.token_urlsafe(32)
    try:
        # Atomic write: write to temp file then rename, so concurrent workers
        # either see the old state (no file) or the complete new file.
        fd, tmp_path = tempfile.mkstemp(dir=secret_file.parent, prefix=".jwt_secret_")
        try:
            os.write(fd, secret.encode())
        finally:
            os.close(fd)
        os.replace(tmp_path, str(secret_file))
        # Re-read what was actually persisted (another worker may have won the race)
        secret = secret_file.read_text().strip()
        logging.getLogger("app.core.config").warning(
            "JWT_SECRET not configured — generated and saved to %s. "
            "Set JWT_SECRET env var for production.",
            secret_file,
        )
    except OSError:
        logging.getLogger("app.core.config").warning(
            "JWT_SECRET not configured — generated ephemeral secret (could not write %s). "
            "Set JWT_SECRET env var for persistent sessions.",
            secret_file,
        )
    return secret


def _unisolated_test_run() -> bool:
    """A unittest/pytest run that did not load tests.support.test_env first.

    Only test_env sets ``_yxdp2_test_isolated``. YXDP2_TEST_MODE and
    ``_yxdp2_test_mode`` merely skip .env, and scripts that use a real database
    on purpose set them too, so they say nothing about isolation.
    """
    if getattr(builtins, "_yxdp2_test_isolated", False):
        return False
    if "_pytest" in sys.modules:
        return True
    main = sys.modules.get("__main__")
    if getattr(getattr(main, "__spec__", None), "name", None) == "unittest.__main__":
        return True
    return Path(getattr(main, "__file__", None) or "").name.startswith("test_")


@lru_cache(maxsize=1)
def _get_settings_cached() -> Settings:
    if _unisolated_test_run():
        # Unisolated settings resolve to the development PostgreSQL, Redis and storage.
        raise RuntimeError(
            "tests must run with tests.support.test_env isolation; this test run skipped it, "
            "so settings would point at the development database, Redis and storage. "
            "From the repository root run backend/.venv/bin/python -m unittest "
            "backend.tests.unit.<module> (or -m unittest discover -s backend/tests); running a "
            "test file directly or discovering from backend/tests/unit bypasses that setup."
        )
    repo_root = _detect_repo_root()
    if not (os.getenv("YXDP2_TEST_MODE") == "1" or getattr(builtins, "_yxdp2_test_mode", False)):
        _load_env_file(repo_root / ".env")
        _load_env_file(repo_root / "backend" / ".env")

    llm_enabled = os.getenv("LLM_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    llm_mock_mode = os.getenv("LLM_MOCK_MODE", "false").lower() in {"1", "true", "yes", "on"}
    llm_api_base = os.getenv("LLM_API_BASE") or os.getenv("OPENAI_BASE_URL") or "https://aiapi.chocwell.com/v1"
    llm_api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    llm_enable_thinking = os.getenv("LLM_ENABLE_THINKING", "false").lower() in {"1", "true", "yes", "on"}
    llm_reasoning_split = os.getenv("LLM_REASONING_SPLIT", "true").lower() in {"1", "true", "yes", "on"}
    retrieval_stack = os.getenv("RETRIEVAL_STACK", "pg_qdrant").strip().lower() or "pg_qdrant"
    if retrieval_stack not in {"pg_qdrant"}:
        retrieval_stack = "pg_qdrant"
    retrieval_strict = os.getenv("RETRIEVAL_STRICT", "false").lower() in {"1", "true", "yes", "on"}

    vector_backend = os.getenv("VECTOR_BACKEND", "qdrant").strip().lower()
    if vector_backend not in {"local", "qdrant"}:
        vector_backend = "qdrant"
    evidence_rerank_strategy = os.getenv("EVIDENCE_RERANK_STRATEGY", "hybrid").strip().lower()
    if evidence_rerank_strategy not in {"llm", "bge", "hybrid"}:
        evidence_rerank_strategy = "hybrid"

    # Storage hard gate: uploaded source files are durable application data,
    # not repo build artifacts. Never silently fall back to repo-local storage.
    storage_root = _resolve_storage_root(repo_root)
    file_resolver_mode = (os.getenv("FILE_RESOLVER_MODE", "legacy").strip().lower() or "legacy")
    if file_resolver_mode not in {"legacy", "strict"}:
        raise RuntimeError(
            f"FILE_RESOLVER_MODE='{file_resolver_mode}' is not valid. "
            "Must be 'legacy' or 'strict'."
        )
    allow_missing_source_cache_fallback = _parse_bool_env("ALLOW_MISSING_SOURCE_CACHE_FALLBACK", False)
    uploads_dir = storage_root / "uploads"
    parsed_dir = storage_root / "parsed"
    reports_dir = storage_root / "reports"
    external_artifact_root = Path(
        os.getenv("EXTERNAL_ARTIFACT_ROOT", "").strip()
        or str(storage_root / "external")
    )
    skill_asset_repo_root = Path(
        os.getenv("SKILL_ASSET_REPO_ROOT", "").strip()
        or str(storage_root / "skill-assets")
    )

    s = Settings(
        source_qa_allowed_user_ids=_parse_csv_env("SOURCE_QA_ALLOWED_USER_IDS"),
        source_qa_enabled=_parse_strict_bool_env("SOURCE_QA_ENABLED", False),
        # Source QA is the preferred new-chat default only where the separate access gate allows it.
        # An explicit environment value continues to override this default.
        source_qa_default_enabled=_parse_strict_bool_env("SOURCE_QA_DEFAULT_ENABLED", True),
        chat_source_continuation_enabled=_parse_strict_bool_env("CHAT_SOURCE_CONTINUATION_ENABLED", False),
        app_name="MedAI OS",
        api_prefix="/api/v1",
        repo_root=repo_root,
        storage_root=storage_root,
        external_artifact_root=external_artifact_root,
        skill_asset_repo_root=skill_asset_repo_root,
        skill_asset_max_file_bytes=int(os.getenv("SKILL_ASSET_MAX_FILE_BYTES", str(50 * 1024 * 1024))),
        skill_asset_max_total_bytes=int(os.getenv("SKILL_ASSET_MAX_TOTAL_BYTES", str(500 * 1024 * 1024))),
        skill_asset_max_file_count=int(os.getenv("SKILL_ASSET_MAX_FILE_COUNT", "2000")),
        patient_record_fact_record_calls=_parse_strict_bool_env("PATIENT_RECORD_FACT_RECORD_CALLS", False),
        patient_record_fact_max_jobs=_strict_bounded_int_env("PATIENT_RECORD_FACT_MAX_JOBS", 2, minimum=1, maximum=64),
        patient_record_fact_concurrency=_strict_bounded_int_env("PATIENT_RECORD_FACT_CONCURRENCY", 4, minimum=1, maximum=128),
        patient_record_fact_request_priority=(int(os.environ["PATIENT_RECORD_FACT_REQUEST_PRIORITY"])
            if os.getenv("PATIENT_RECORD_FACT_REQUEST_PRIORITY", "").strip() else None),
        patient_record_report_json_schema=_parse_strict_bool_env("PATIENT_RECORD_REPORT_JSON_SCHEMA", False),
        patient_record_fact_run_seconds=_strict_bounded_int_env("PATIENT_RECORD_FACT_RUN_SECONDS", 840, minimum=1, maximum=840),
        patient_record_max_file_size_bytes=int(os.getenv("PATIENT_RECORD_MAX_FILE_SIZE_BYTES", str(1024 * 1024 * 1024))),
        content_environment_key=os.getenv("CONTENT_ENVIRONMENT_KEY", "local-dev").strip() or "local-dev",
        build_git_commit=os.getenv("YXDP2_GIT_COMMIT", "").strip(),
        external_facade_global_active_run_limit=int(os.getenv("EXTERNAL_FACADE_GLOBAL_ACTIVE_RUN_LIMIT", "50")),
        external_facade_active_freshness_minutes=int(os.getenv("EXTERNAL_FACADE_ACTIVE_FRESHNESS_MINUTES", "30")),
        file_resolver_mode=file_resolver_mode,
        allow_missing_source_cache_fallback=allow_missing_source_cache_fallback,
        uploads_dir=uploads_dir,
        parsed_dir=parsed_dir,
        reports_dir=reports_dir,
        default_model_name="deepseek-v4-flash",
        default_model_version="phase1-mvp",
        llm_enabled=llm_enabled,
        llm_mock_mode=llm_mock_mode,
        llm_api_base=llm_api_base,
        llm_api_key=llm_api_key,
        llm_model_name=os.getenv("LLM_MODEL_NAME", "deepseek-v4-flash"),
        llm_force_default_model_for_tasks=_parse_bool_env("LLM_FORCE_DEFAULT_MODEL_FOR_TASKS", False),
        llm_task_model_overrides=_parse_json_mapping_env(
            os.getenv("LLM_TASK_MODEL_OVERRIDES_JSON"),
            field_name="LLM_TASK_MODEL_OVERRIDES_JSON",
        ),
        llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.1")),
        llm_top_p=float(os.getenv("LLM_TOP_P", "0.9")),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2000")),
        llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "90")),
        llm_retry_attempts=int(os.getenv("LLM_RETRY_ATTEMPTS", "2")),
        llm_retry_backoff_seconds=float(os.getenv("LLM_RETRY_BACKOFF_SECONDS", "1.2")),
        llm_enable_thinking=llm_enable_thinking,
        llm_reasoning_split=llm_reasoning_split,
        settings_encryption_key_present=bool(os.getenv("SETTINGS_ENCRYPTION_KEY", "").strip()),
        model_registry_enabled=_validated_enum_env(
            "MODEL_REGISTRY_ENABLED",
            "false",
            _VALID_MODEL_REGISTRY_ENABLED,
        ),
        retrieval_stack=retrieval_stack,
        retrieval_strict=retrieval_strict,
        pg_dsn=os.getenv("PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review").strip(),
        pg_schema=(os.getenv("PG_SCHEMA", "public").strip() or "public"),
        pg_timeout_seconds=int(os.getenv("PG_TIMEOUT_SECONDS", "5")),
        vector_backend=vector_backend,
        qdrant_url=os.getenv("QDRANT_URL", "").strip(),
        qdrant_api_key=os.getenv("QDRANT_API_KEY", "").strip(),
        qdrant_collection=os.getenv("QDRANT_COLLECTION", "pharmacy_review_chunks").strip() or "pharmacy_review_chunks",
        qdrant_timeout_seconds=int(os.getenv("QDRANT_TIMEOUT_SECONDS", "10")),
        embedding_model_name=os.getenv("EMBEDDING_MODEL_NAME", "qwen3-embedding"),
        embedding_model_revision=os.getenv("EMBEDDING_MODEL_REVISION", "").strip(),
        embedding_api_base=os.getenv("EMBEDDING_API_BASE", "").strip(),
        embedding_api_key=os.getenv("EMBEDDING_API_KEY", "").strip(),
        embedding_dim=int(os.getenv("EMBEDDING_DIM", "1024")),
        embedding_timeout_seconds=int(os.getenv("EMBEDDING_TIMEOUT_SECONDS", "30")),
        default_agent_kb_query_embedding_timeout_seconds=_bounded_float_env(
            "DEFAULT_AGENT_KB_QUERY_EMBEDDING_TIMEOUT_SECONDS",
            2.5,
            minimum=0.1,
        ),
        default_agent_kb_retrieval_deadline_seconds=_bounded_float_env(
            "DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS",
            8.0,
            minimum=0.1,
        ),
        kb_fast_answer_enabled=_parse_strict_bool_env(
            "KB_FAST_ANSWER_ENABLED",
            False,
        ),
        kb_fast_rerank_mode=_validated_enum_env(
            "KB_FAST_RERANK_MODE",
            "on",
            frozenset({"off", "on", "auto"}),
        ),
        kb_fast_max_output_tokens=_strict_bounded_int_env(
            "KB_FAST_MAX_OUTPUT_TOKENS",
            2048,
            minimum=512,
            maximum=4096,
        ),
        kb_fast_validated_replay_cache_enabled=_parse_strict_bool_env(
            "KB_FAST_VALIDATED_REPLAY_CACHE_ENABLED",
            False,
        ),
        kb_fast_validated_replay_cache_ttl_seconds=_strict_bounded_int_env(
            "KB_FAST_VALIDATED_REPLAY_CACHE_TTL_SECONDS",
            86400,
            minimum=60,
            maximum=604800,
        ),
        kb_fast_model_config_version=os.getenv(
            "KB_FAST_MODEL_CONFIG_VERSION",
            "",
        ).strip(),
        document_rag_related_evidence_preview_enabled=_parse_bool_env(
            "DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_ENABLED",
            False,
        ),
        document_rag_related_evidence_preview_max_items=max(
            1,
            int(os.getenv("DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_ITEMS", "3")),
        ),
        document_rag_related_evidence_preview_max_chars=max(
            1,
            int(os.getenv("DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_CHARS", "600")),
        ),
        document_rag_prose_response_mode=_validated_enum_env(
            "DOCUMENT_RAG_PROSE_RESPONSE_MODE",
            "legacy",
            _VALID_DOCUMENT_RAG_PROSE_RESPONSE_MODES,
        ),
        document_rag_answerability_runtime_mode=_validated_enum_env(
            "DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE",
            "legacy",
            _VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES,
        ),
        document_rag_structural_qa_mode=_validated_enum_env(
            "DOCUMENT_RAG_STRUCTURAL_QA_MODE",
            "off",
            _VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES,
        ),
        document_source_quote_experiment_enabled=_parse_strict_bool_env(
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED",
            False,
        ),
        default_agent_composable_qfo_enabled=_parse_strict_bool_env(
            "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED",
            False,
        ),
        default_agent_json_review_enabled=_parse_strict_bool_env(
            "DEFAULT_AGENT_JSON_REVIEW_ENABLED", False,
        ),
        document_source_quote_resource_policy=_validated_enum_env(
            "DOCUMENT_SOURCE_QUOTE_RESOURCE_POLICY",
            "bounded",
            frozenset({"bounded", "doctor_test"}),
        ),
        document_source_quote_retrieval_strategy=_validated_enum_env(
            "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY",
            "lexical_only",
            frozenset({"lexical_only", "existing_kb"}),
        ),
        document_source_quote_semantic_external_authorized=_parse_strict_bool_env(
            "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED",
            False,
        ),
        reranker_enabled=os.getenv("RERANKER_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
        reranker_backend=_validated_enum_env("RERANKER_BACKEND", "local", frozenset({"local", "remote"})),
        reranker_model_name=os.getenv("RERANKER_MODEL_NAME", "BAAI/bge-reranker-v2-m3").strip(),
        reranker_use_fp16=os.getenv("RERANKER_USE_FP16", "false").lower() in {"1", "true", "yes", "on"},
        reranker_reuse_probe_enabled=os.getenv("RERANKER_REUSE_PROBE_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        reranker_api_base=os.getenv("RERANKER_API_BASE", "").strip(),
        reranker_api_key=os.getenv("RERANKER_API_KEY", "").strip(),
        reranker_request_timeout_seconds=_bounded_float_env("RERANKER_REQUEST_TIMEOUT_SECONDS", 15.0, minimum=0.1),
        source_qa_cpu_probe_reuse_enabled=os.getenv("SOURCE_QA_CPU_PROBE_REUSE_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        evidence_rerank_strategy=evidence_rerank_strategy,
        evidence_rerank_top_k=int(os.getenv("EVIDENCE_RERANK_TOP_K", "8")),
        evidence_rerank_llm_fallback_enabled=os.getenv(
            "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED", "false"
        ).lower() in {"1", "true", "yes", "on"},
        guardrails_enabled=os.getenv("GUARDRAILS_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
        strict_evidence_gate=os.getenv("STRICT_EVIDENCE_GATE", "true").lower() in {"1", "true", "yes", "on"},
        coverage_recovery_mode=_validated_recovery_mode(),
        redis_url=os.getenv("REDIS_URL", "redis://127.0.0.1:6379").strip(),
        non_pdf_parser_backend=_validated_enum_env(
            "NON_PDF_PARSER_BACKEND",
            "legacy",
            _VALID_NON_PDF_PARSER_BACKENDS,
        ),
        grounded_extraction_engine=_validated_enum_env(
            "GROUNDED_EXTRACTION_ENGINE",
            "current",
            _VALID_GROUNDED_EXTRACTION_ENGINES,
        ),
        knowledge_document_visual_policy=_validated_enum_env(
            "KNOWLEDGE_DOCUMENT_VISUAL_POLICY",
            "disabled",
            _VALID_KNOWLEDGE_DOCUMENT_VISUAL_POLICIES,
        ),
        knowledge_document_visual_mode=_validated_enum_env(
            "KNOWLEDGE_DOCUMENT_VISUAL_MODE",
            "off",
            _VALID_KNOWLEDGE_DOCUMENT_VISUAL_MODES,
        ),
        knowledge_document_table_candidate_isolation_mode=_validated_enum_env(
            "KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_ISOLATION_MODE",
            "shadow",
            _VALID_KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_ISOLATION_MODES,
        ),
        knowledge_document_table_candidate_negative_benchmark_receipt=str(
            os.getenv("KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_NEGATIVE_BENCHMARK_RECEIPT", "") or ""
        ).strip(),
        knowledge_document_table_candidate_negative_benchmark_report=str(
            os.getenv("KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_NEGATIVE_BENCHMARK_REPORT", "") or ""
        ).strip(),
        anydoc_max_input_bytes=int(os.getenv("ANYDOC_MAX_INPUT_BYTES", str(50 * 1024 * 1024))),
        anydoc_timeout_seconds=int(os.getenv("ANYDOC_TIMEOUT_SECONDS", "120")),
        anydoc_max_rss_bytes=int(os.getenv("ANYDOC_MAX_RSS_BYTES", str(512 * 1024 * 1024))),
        grounded_extraction_max_char_buffer=int(os.getenv("GROUNDED_EXTRACTION_MAX_CHAR_BUFFER", "4000")),
        grounded_extraction_max_model_calls_interactive=int(
            os.getenv("GROUNDED_EXTRACTION_MAX_MODEL_CALLS_INTERACTIVE", "20")
        ),
        grounded_extraction_max_eligible_chars_interactive=int(
            os.getenv("GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_INTERACTIVE", "80000")
        ),
        grounded_extraction_timeout_seconds_interactive=int(
            os.getenv("GROUNDED_EXTRACTION_TIMEOUT_SECONDS_INTERACTIVE", "180")
        ),
        grounded_extraction_max_model_calls_batch=int(
            os.getenv("GROUNDED_EXTRACTION_MAX_MODEL_CALLS_BATCH", "125")
        ),
        grounded_extraction_max_eligible_chars_batch=int(
            os.getenv("GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_BATCH", "500000")
        ),
        grounded_extraction_timeout_seconds_batch=int(
            os.getenv("GROUNDED_EXTRACTION_TIMEOUT_SECONDS_BATCH", "900")
        ),
        document_distillation_unit_target_chars=int(os.getenv("DOCUMENT_DISTILLATION_UNIT_TARGET_CHARS", "12000")),
        document_distillation_unit_max_chars=int(os.getenv("DOCUMENT_DISTILLATION_UNIT_MAX_CHARS", "20000")),
        document_distillation_max_units=int(os.getenv("DOCUMENT_DISTILLATION_MAX_UNITS", "32")),
        document_distillation_max_input_tokens=int(os.getenv("DOCUMENT_DISTILLATION_MAX_INPUT_TOKENS", "180000")),
        document_distillation_unit_output_tokens=int(os.getenv("DOCUMENT_DISTILLATION_UNIT_OUTPUT_TOKENS", "2500")),
        document_distillation_max_node_calls=int(os.getenv("DOCUMENT_DISTILLATION_MAX_NODE_CALLS", "4")),
        document_distillation_max_verified_quote_chars=int(os.getenv("DOCUMENT_DISTILLATION_MAX_VERIFIED_QUOTE_CHARS", "1600")),
        document_distillation_max_structure_units=int(os.getenv("DOCUMENT_DISTILLATION_MAX_STRUCTURE_UNITS", "256")),
        document_distillation_worker_timeout_seconds=int(os.getenv("DOCUMENT_DISTILLATION_WORKER_TIMEOUT_SECONDS", "3600")),
        document_distillation_runtime_id=(os.getenv("DOCUMENT_DISTILLATION_RUNTIME_ID", "") or "").strip(),
        pg_pool_min_size=int(os.getenv("PG_POOL_MIN_SIZE", "2")),
        pg_pool_max_size=int(os.getenv("PG_POOL_MAX_SIZE", "10")),
        langfuse_enabled=os.getenv("LANGFUSE_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "").strip(),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", "").strip(),
        langfuse_host=os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com").strip(),
        cors_allow_origins=tuple(
            origin.strip()
            for origin in os.getenv(
                "CORS_ALLOW_ORIGINS",
                "http://127.0.0.1:3000,http://localhost:3000",
            ).split(",")
            if origin.strip()
        ),
        cors_allow_origin_regex=os.getenv(
            "CORS_ALLOW_ORIGIN_REGEX",
            r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?$",
        ).strip(),
        debug_override_token=os.getenv("DEBUG_OVERRIDE_TOKEN", "").strip(),
        feature_skill_profile_router=os.getenv("FEATURE_SKILL_PROFILE_ROUTER", "false").lower() in {"1", "true", "yes", "on"},
        feature_general_engine=os.getenv("FEATURE_GENERAL_ENGINE", "false").lower() in {"1", "true", "yes", "on"},
        v2_runner_enabled=os.getenv("V2_RUNNER_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        v2_runner_skill_allowlist=_parse_csv_env("V2_RUNNER_SKILL_ALLOWLIST"),
        v2_runner_capability_allowlist=_parse_csv_env("V2_RUNNER_CAPABILITY_ALLOWLIST"),
        skill_runs_create_accept=os.getenv("SKILL_RUNS_CREATE_ACCEPT", "true").lower() in {"1", "true", "yes", "on"},
        worker_metrics_port=int(os.getenv("WORKER_METRICS_PORT", "8001")),
        review_run_reaper_interval_seconds=int(os.getenv("REVIEW_RUN_REAPER_INTERVAL_SECONDS", "60")),
        nl_authoring_alert_scan_interval_seconds=int(os.getenv("NL_AUTHORING_ALERT_SCAN_INTERVAL_SECONDS", "86400")),
        nl_authoring_alert_renotify_after_hours=int(os.getenv("NL_AUTHORING_ALERT_RENOTIFY_AFTER_HOURS", "48")),
        general_authoring_turn_budget_seconds=_bounded_float_env(
            "GENERAL_AUTHORING_TURN_BUDGET_SECONDS", 240.0, minimum=1.0,
        ),
        review_run_stale_running_minutes=int(os.getenv("REVIEW_RUN_STALE_RUNNING_MINUTES", "40")),
        general_run_stale_heartbeat_seconds=_bounded_float_env("GENERAL_RUN_STALE_HEARTBEAT_SECONDS", 600, minimum=60),
        review_run_stale_enqueue_minutes=int(os.getenv("REVIEW_RUN_STALE_ENQUEUE_MINUTES", "5")),
        feature_linearrag=os.getenv("FEATURE_LINEARRAG", "false").lower() in {"1", "true", "yes", "on"},
        # Default true (exception to OFF convention): legacy binding endpoint is flag-gated, OFF would regress existing flows
        feature_kb_flex_binding=os.getenv("FEATURE_KB_FLEX_BINDING", "true").lower() in {"1", "true", "yes", "on"},
        feature_system_kb_tab=os.getenv("FEATURE_SYSTEM_KB_TAB", "false").lower() in {"1", "true", "yes", "on"},
        feature_skill_market=os.getenv("FEATURE_SKILL_MARKET", "false").lower() in {"1", "true", "yes", "on"},
        runtime_policy_enforcement=_validated_enum_env(
            "RUNTIME_POLICY_ENFORCEMENT",
            "enforce",
            _VALID_RUNTIME_POLICY_ENFORCEMENT,
        ),
        feature_product_registry_v1=os.getenv("FEATURE_PRODUCT_REGISTRY_V1", "true").lower() in {"1", "true", "yes", "on"},
        feature_product_registry_llm_intent=os.getenv("FEATURE_PRODUCT_REGISTRY_LLM_INTENT", "false").lower() in {"1", "true", "yes", "on"},
        feature_product_shell_v1=os.getenv("FEATURE_PRODUCT_SHELL_V1", "true").lower() in {"1", "true", "yes", "on"},
        feature_agent_catalog_v1=os.getenv("FEATURE_AGENT_CATALOG_V1", "true").lower() in {"1", "true", "yes", "on"},
        feature_agent_workspace_v1=os.getenv("FEATURE_AGENT_WORKSPACE_V1", "false").lower() in {"1", "true", "yes", "on"},
        feature_execution_view_v1=os.getenv("FEATURE_EXECUTION_VIEW_V1", "false").lower() in {"1", "true", "yes", "on"},
        feature_work_context_v1=os.getenv("FEATURE_WORK_CONTEXT_V1", "false").lower() in {"1", "true", "yes", "on"},
        feature_clinical_table_batch=os.getenv("FEATURE_CLINICAL_TABLE_BATCH", "true").lower() in {"1", "true", "yes", "on"},
        feature_launch_input_validator=os.getenv("FEATURE_LAUNCH_INPUT_VALIDATOR", "false").lower() in {"1", "true", "yes", "on"},
        feature_launch_contract_v2_infer=os.getenv("FEATURE_LAUNCH_CONTRACT_V2_INFER", "false").lower() in {"1", "true", "yes", "on"},
        feature_selected_skill_snapshot_v1=os.getenv("FEATURE_SELECTED_SKILL_SNAPSHOT_V1", "false").lower() in {"1", "true", "yes", "on"},
        feature_retry_inherit_snapshot=os.getenv("FEATURE_RETRY_INHERIT_SNAPSHOT", "false").lower() in {"1", "true", "yes", "on"},
        feature_general_workflow_v2=os.getenv("FEATURE_GENERAL_WORKFLOW_V2", "true").lower() in {"1", "true", "yes", "on"},
        admin_token=os.getenv("ADMIN_TOKEN", "").strip(),
        skill_market_github_sources=os.getenv("SKILL_MARKET_GITHUB_SOURCES", "").strip(),
        github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        feature_skill_studio=os.getenv("FEATURE_SKILL_STUDIO", "false").lower() in {"1", "true", "yes", "on"},
        studio_token_secret=os.getenv("STUDIO_TOKEN_SECRET", "").strip() or os.getenv("MCP_HMAC_SECRET", "").strip(),
        studio_file_limit=os.getenv("STUDIO_FILE_LIMIT", "false").lower() in {"1", "true", "yes", "on"},
        studio_file_role_gate=os.getenv("STUDIO_FILE_ROLE_GATE", "false").lower() in {"1", "true", "yes", "on"},
        studio_max_files=int(os.getenv("STUDIO_MAX_FILES", "8")),
        studio_eval_skill_enabled=os.getenv("STUDIO_EVAL_SKILL_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
        feature_mcp=os.getenv("FEATURE_MCP", "false").lower() in {"1", "true", "yes", "on"},
        mcp_hmac_secret=os.getenv("MCP_HMAC_SECRET", ""),
        mcp_timestamp_tolerance_sec=int(os.getenv("MCP_TIMESTAMP_TOLERANCE_SEC", "300")),
        nanobot_container_name=os.getenv("NANOBOT_CONTAINER_NAME", "yxdp2-nanobot").strip(),
        nanobot_config_dir=os.getenv("NANOBOT_CONFIG_DIR", "").strip(),
        im_report_strict_mode=os.getenv("IM_REPORT_STRICT_MODE", "true").lower() in {"1", "true", "yes", "on"},
        feature_chat=os.getenv("FEATURE_CHAT", "false").lower() in {"1", "true", "yes", "on"},
        feature_chat_artifacts=os.getenv("FEATURE_CHAT_ARTIFACTS", "true").lower() in {"1", "true", "yes", "on"},
        feature_default_agent_chat=os.getenv("FEATURE_DEFAULT_AGENT_CHAT", "true").lower() in {"1", "true", "yes", "on"},
        chat_orchestration_v2=os.getenv("CHAT_ORCHESTRATION_V2", "true").lower() in {"1", "true", "yes", "on"},
        chat_max_history_messages=int(os.getenv("CHAT_MAX_HISTORY_MESSAGES", "20")),
        chat_max_tool_rounds=int(os.getenv("CHAT_MAX_TOOL_ROUNDS", "5")),
        skill_tool_loop_max_input_tokens=int(os.getenv("SKILL_TOOL_LOOP_MAX_INPUT_TOKENS", "60000")),
        skill_tool_loop_max_seconds=int(os.getenv("SKILL_TOOL_LOOP_MAX_SECONDS", "900")),
        skill_tool_loop_finalize_reserve_seconds=int(os.getenv("SKILL_TOOL_LOOP_FINALIZE_RESERVE_SECONDS", "120")),
        chat_stream_timeout_seconds=int(os.getenv("CHAT_STREAM_TIMEOUT_SECONDS", "120")),
        chat_available_models=os.getenv(
            "CHAT_AVAILABLE_MODELS",
            os.getenv(
                "LLM_MODEL_NAME",
                "deepseek-v4-flash,qwen3.6-27b",
            ),
        ),
        agent_runtime_enabled=_parse_bool_env("AGENT_RUNTIME_ENABLED", False),
        agent_runtime_node_url=os.getenv("AGENT_RUNTIME_NODE_URL", "http://127.0.0.1:8091").strip(),
        agent_runtime_python_gateway_url=os.getenv("AGENT_RUNTIME_PYTHON_GATEWAY_URL", "http://127.0.0.1:8000").strip(),
        agent_runtime_node_service_token=os.getenv("AGENT_RUNTIME_NODE_SERVICE_TOKEN", "").strip(),
        agent_runtime_python_service_token=os.getenv("AGENT_RUNTIME_PYTHON_SERVICE_TOKEN", "").strip(),
        agent_runtime_grant_derivation_key=os.getenv("AGENT_RUNTIME_GRANT_DERIVATION_KEY", "").strip(),
        agent_runtime_pg_schema=os.getenv("AGENT_RUNTIME_PG_SCHEMA", "agent_runtime").strip(),
        agent_runtime_provisioning_timeout_ms=int(os.getenv("AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS", "30000")),
        agent_runtime_provisioning_max_prepare_attempts=int(
            os.getenv("AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS", "3")
        ),
        agent_runtime_start_timeout_ms=int(os.getenv("AGENT_RUNTIME_START_TIMEOUT_MS", "30000")),
        agent_runtime_reconcile_interval_ms=int(os.getenv("AGENT_RUNTIME_RECONCILE_INTERVAL_MS", "10000")),
        agent_runtime_test_only_effect_probe_enabled=_parse_bool_env(
            "AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED",
            False,
        ),
        agent_runtime_experimental_authoring_enabled=_parse_bool_env(
            "AGENT_RUNTIME_EXPERIMENTAL_AUTHORING_ENABLED",
            False,
        ),
        deep_agent_planning=os.getenv("DEEP_AGENT_PLANNING", "true").lower() in {"1", "true", "yes", "on"},
        deep_agent_context_compression=os.getenv("DEEP_AGENT_CONTEXT_COMPRESSION", "true").lower() in {"1", "true", "yes", "on"},
        deep_agent_tool_runtime_enabled=os.getenv("DEEP_AGENT_TOOL_RUNTIME_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
        deep_agent_tool_runtime_skill_allowlist=os.getenv("DEEP_AGENT_TOOL_RUNTIME_SKILL_ALLOWLIST", "").strip(),
        tool_runtime_evidence_tokens_enabled=_parse_bool_env("TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED", False),
        tool_runtime_case_context_enabled=_parse_bool_env("TOOL_RUNTIME_CASE_CONTEXT_ENABLED", False),
        tool_runtime_network_tools_enabled=_parse_bool_env("TOOL_RUNTIME_NETWORK_TOOLS_ENABLED", False),
        tool_runtime_sqlite_tools_enabled=_parse_bool_env("TOOL_RUNTIME_SQLITE_TOOLS_ENABLED", False),
        tool_runtime_validation_tools_enabled=_parse_bool_env("TOOL_RUNTIME_VALIDATION_TOOLS_ENABLED", False),
        execution_budget_shadow_enabled=_parse_bool_env("EXECUTION_BUDGET_SHADOW_ENABLED", False),
        web_search_provider=os.getenv("WEB_SEARCH_PROVIDER", "none").strip().lower() or "none",
        web_search_api_key=os.getenv("WEB_SEARCH_API_KEY", "").strip(),
        web_search_api_base=os.getenv("WEB_SEARCH_API_BASE", "").strip(),
        web_search_timeout_seconds=int(os.getenv("WEB_SEARCH_TIMEOUT_SECONDS", "10")),
        document_section_llm_classifier_enabled=os.getenv("DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        qc_llm_mode=_validated_enum_env("QC_LLM_MODE", "live", _VALID_QC_LLM_MODES),
        qc_llm_trace_dir=os.getenv("QC_LLM_TRACE_DIR", "storage/llm_traces/").strip() or "storage/llm_traces/",
        chart_qc_rule_gate_v2=os.getenv("CHART_QC_RULE_GATE_V2", "false").lower() in {"1", "true", "yes", "on"},
        chart_qc_new_catalog=os.getenv("CHART_QC_NEW_CATALOG", "false").lower() in {"1", "true", "yes", "on"},
        chart_qc_catalog_shadow_eval=_validated_enum_env(
            "CHART_QC_CATALOG_SHADOW_EVAL",
            "off",
            _VALID_CHART_QC_CATALOG_SHADOW_EVAL,
        ),
        chart_qc_compiler=_validated_enum_env(
            "CHART_QC_COMPILER",
            "legacy",
            _VALID_CHART_QC_COMPILER,
        ),
        chart_qc_project_to_review_runs=os.getenv(
            "CHART_QC_PROJECT_TO_REVIEW_RUNS", "true"
        ).lower() in {"1", "true", "yes", "on"},
        chart_qc_read_source=_validated_enum_env(
            "CHART_QC_READ_SOURCE",
            "hybrid_w1",
            _VALID_CHART_QC_READ_SOURCE,
        ),
        feature_scheduler=os.getenv("FEATURE_SCHEDULER", "false").lower() in {"1", "true", "yes", "on"},
        scheduler_max_tasks_per_user=int(os.getenv("SCHEDULER_MAX_TASKS_PER_USER", "10")),
        scheduler_min_interval_seconds=int(os.getenv("SCHEDULER_MIN_INTERVAL_SECONDS", "300")),
        feature_linearrag_general_enabled=os.getenv("FEATURE_LINEARRAG_GENERAL", "false").lower() in {"1", "true", "yes", "on"},
        linearrag_general_mode=os.getenv("LINEARRAG_GENERAL_MODE", "off"),
        linearrag_general_skill_allowlist=os.getenv("LINEARRAG_GENERAL_SKILL_ALLOWLIST", ""),
        sandbox_backend=os.getenv("SANDBOX_BACKEND", "docker").strip().lower(),
        sandbox_nsjail_strict=os.getenv("SANDBOX_NSJAIL_STRICT", "false").lower() in {"1", "true", "yes", "on"},
        sandbox_image=os.getenv("SANDBOX_IMAGE", "skill-runtime:latest").strip(),
        sandbox_staged_dir=os.getenv("SANDBOX_STAGED_DIR", "").strip() or str(storage_root / "sandbox_staged"),
        sandbox_timeout_seconds=int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "120")),
        sandbox_host_storage_root=os.getenv("SANDBOX_HOST_STORAGE_ROOT", "").strip(),
        nsjail_bin=os.getenv("NSJAIL_BIN", "/usr/local/bin/nsjail").strip(),
        nsjail_cfg=os.getenv("NSJAIL_CFG", "/etc/nsjail/skill-sandbox.cfg").strip(),
        nsjail_rootfs=os.getenv("NSJAIL_ROOTFS", "/opt/skill-runtime").strip(),
        # KB PDF engine upgrade
        kb_pdf_engine_router_enabled=os.getenv("KB_PDF_ENGINE_ROUTER_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
        pdf_engine_router_enabled=_parse_optional_bool(os.getenv("PDF_ENGINE_ROUTER_ENABLED")),
        pdf_parse_engine_default=_validated_pdf_parse_engine_default(),
        vlm_ocr_enabled=os.getenv("VLM_OCR_ENABLED", "false").lower() in {"1", "true", "yes", "on"},
        vlm_ocr_api_base=os.getenv("VLM_OCR_API_BASE", "").strip() or "http://ocr-adapter:8090/api/paas/v4",
        ocr_adapter_ready_url=os.getenv("OCR_ADAPTER_READY_URL", "").strip(),
        vlm_ocr_internal_token=os.getenv("VLM_OCR_INTERNAL_TOKEN", "").strip(),
        vlm_ocr_model=os.getenv("VLM_OCR_MODEL", "glm-ocr").strip(),
        # The parser already splits OCR work into bounded batches.  Keep a
        # document-level guard, but allow ordinary long clinical documents
        # (for example a 175-page national formulary) to complete.
        vlm_ocr_max_pages=int(os.getenv("VLM_OCR_MAX_PAGES", "240")),
        vlm_ocr_timeout_seconds=int(os.getenv("VLM_OCR_TIMEOUT_SECONDS", "180")),
        vlm_ocr_retry_local_timeout=_parse_bool_env("VLM_OCR_RETRY_LOCAL_TIMEOUT", True),
        evidence_convergence_enabled=_parse_bool_env("EVIDENCE_CONVERGENCE_ENABLED", False),
        skill_match_semantic_rerank=os.getenv("SKILL_MATCH_SEMANTIC_RERANK", "true").lower() in {"1", "true", "yes", "on"},
        auth_user_tokens=os.getenv("AUTH_USER_TOKENS", "").strip(),
        auth_debug_mode=os.getenv("AUTH_DEBUG_MODE", "false").lower() in {"1", "true", "yes", "on"},
        jwt_secret=os.getenv("JWT_SECRET", "").strip() or _auto_jwt_secret(),
        jwt_expire_hours=int(os.getenv("JWT_EXPIRE_HOURS", "24")),
        initial_admin_username=os.getenv("INITIAL_ADMIN_USERNAME", "admin").strip(),
        initial_admin_password=os.getenv("INITIAL_ADMIN_PASSWORD", "").strip(),
    )

    # Flag dependency: STUDIO_FILE_ROLE_GATE requires STUDIO_FILE_LIMIT
    if s.studio_file_role_gate and not s.studio_file_limit:
        raise RuntimeError(
            "STUDIO_FILE_ROLE_GATE=true requires STUDIO_FILE_LIMIT=true. "
            "Enable STUDIO_FILE_LIMIT first, or disable STUDIO_FILE_ROLE_GATE."
        )

    if s.sandbox_backend not in ("docker", "nsjail"):
        raise RuntimeError(
            f"SANDBOX_BACKEND='{s.sandbox_backend}' is not valid. "
            f"Must be 'docker' or 'nsjail'."
        )

    if s.agent_runtime_enabled:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", s.agent_runtime_pg_schema):
            raise RuntimeError("AGENT_RUNTIME_PG_SCHEMA must be a safe PostgreSQL identifier")
        from urllib.parse import urlsplit

        parsed_runtime_url = urlsplit(s.agent_runtime_node_url)
        gateway_url = urlsplit(s.agent_runtime_python_gateway_url)
        if (gateway_url.scheme not in {"http", "https"} or not gateway_url.hostname
                or gateway_url.username or gateway_url.password or gateway_url.query
                or gateway_url.fragment or gateway_url.path not in {"", "/"}):
            raise RuntimeError("AGENT_RUNTIME_PYTHON_GATEWAY_URL must be an HTTP service origin")
        if parsed_runtime_url.scheme not in {"http", "https"} or parsed_runtime_url.hostname not in {
            "127.0.0.1",
            "::1",
            "localhost",
        }:
            raise RuntimeError("AGENT_RUNTIME_NODE_URL must be loopback")
        if len(s.agent_runtime_node_service_token) < 32:
            raise RuntimeError("AGENT_RUNTIME_NODE_SERVICE_TOKEN must contain at least 32 characters")
        if len(s.agent_runtime_python_service_token) < 32:
            raise RuntimeError("AGENT_RUNTIME_PYTHON_SERVICE_TOKEN must contain at least 32 characters")
        if len(s.agent_runtime_grant_derivation_key.encode("utf-8")) < 32:
            raise RuntimeError("AGENT_RUNTIME_GRANT_DERIVATION_KEY must contain at least 32 UTF-8 bytes")
        for name, value in (
            ("AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS", s.agent_runtime_provisioning_timeout_ms),
            ("AGENT_RUNTIME_START_TIMEOUT_MS", s.agent_runtime_start_timeout_ms),
        ):
            if value < 5_000 or value > 300_000:
                raise RuntimeError(f"{name} must be between 5000 and 300000")
        if s.agent_runtime_provisioning_max_prepare_attempts != 3:
            raise RuntimeError("AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS must equal 3")
        if (
            s.agent_runtime_reconcile_interval_ms < 1_000
            or s.agent_runtime_reconcile_interval_ms
            > min(s.agent_runtime_provisioning_timeout_ms, s.agent_runtime_start_timeout_ms) // 3
        ):
            raise RuntimeError("AGENT_RUNTIME_RECONCILE_INTERVAL_MS is outside the safe bounded range")

    _validate_linearrag_general(s)
    _validate_forbidden_models(s)
    _validate_document_distillation_runtime_id(s)
    _validate_kb_fast_release_replay(s)

    return s


def get_settings() -> Settings:
    return _get_settings_cached()


def reset_runtime_caches() -> None:
    """Clear cached settings plus storage backends derived from those settings."""
    try:
        from app.core.storage import get_storage

        get_storage.cache_clear()
    except Exception:
        # Avoid import-time loops or narrow bootstrap failures during cache reset.
        pass
    _get_settings_cached.cache_clear()


get_settings.cache_clear = reset_runtime_caches  # type: ignore[assignment]


def _validate_kb_fast_release_replay(s: "Settings") -> None:
    if (
        s.kb_fast_validated_replay_cache_enabled
        and not s.kb_fast_model_config_version
    ):
        raise RuntimeError(
            "KB_FAST_MODEL_CONFIG_VERSION is required when "
            "KB_FAST_VALIDATED_REPLAY_CACHE_ENABLED=true"
        )


def _validate_document_distillation_runtime_id(s: "Settings") -> None:
    """An explicit runtime id must be usable, or startup fails.

    Falling back to the shared legacy queue on a malformed value is what the
    namespace exists to prevent: the producer would keep submitting to
    ``arq:document_distillation`` while the operator believes it is isolated.
    """
    from app.services.document_distillation_queue_identity import normalize_runtime_id

    normalize_runtime_id(s.document_distillation_runtime_id)


def _validate_linearrag_general(s: "Settings") -> None:
    """Validate LinearRAG General config consistency."""
    if not s.feature_linearrag_general_enabled:
        return
    if s.linearrag_general_mode not in ("off", "shadow", "live"):
        raise RuntimeError(
            f"LINEARRAG_GENERAL_MODE must be off|shadow|live, "
            f"got '{s.linearrag_general_mode}'"
        )
    if not s.feature_linearrag:
        raise RuntimeError(
            "FEATURE_LINEARRAG_GENERAL requires FEATURE_LINEARRAG=true"
        )


def _validate_forbidden_models(s: "Settings") -> None:
    """Refuse to boot on a config that names MiniMax-M2.7 or a MiniMax endpoint.

    Config is the earliest trigger: LLM_MODEL_NAME feeds registry bootstrap
    seeding and the chat model candidate list, so a banned value here poisons
    every downstream path. Fail loudly instead of substituting silently.
    """
    assert_model_allowed(s.llm_model_name, where="LLM_MODEL_NAME")
    for name in str(s.chat_available_models or "").split(","):
        if name.strip():
            assert_model_allowed(name.strip(), where="CHAT_AVAILABLE_MODELS")
    for task_name, model_name in (s.llm_task_model_overrides or {}).items():
        assert_model_allowed(model_name, where=f"LLM_TASK_MODEL_OVERRIDES[{task_name}]")
    assert_api_base_allowed(s.llm_api_base, where="LLM_API_BASE/OPENAI_BASE_URL")

    # Non-chat remote paths ship real patient data (embedding text, OCR PDF
    # bytes) to their own endpoints and never pass the chat-completion gates.
    assert_model_allowed(s.embedding_model_name, where="EMBEDDING_MODEL_NAME")
    assert_api_base_allowed(s.embedding_api_base, where="EMBEDDING_API_BASE")
    assert_model_allowed(s.vlm_ocr_model, where="VLM_OCR_MODEL")
    assert_api_base_allowed(s.vlm_ocr_api_base, where="VLM_OCR_API_BASE")
    # Not an inference endpoint, but the ban covers any MiniMax provider host.
    assert_api_base_allowed(s.web_search_api_base, where="WEB_SEARCH_API_BASE")


def normalize_stored_path(raw_path: str) -> str:
    """Rebase a stored_path to the current environment's STORAGE_ROOT.

    The DB may contain absolute paths recorded by a different environment
    (e.g. host path /Users/x/project/storage/uploads/abc.csv vs Docker path
    /data/storage/uploads/abc.csv).  We keep the relative portion after
    "storage/" and rebase it under the current STORAGE_ROOT.
    """
    if not raw_path:
        return raw_path
    # Find the "storage/" anchor in the path
    marker = "/storage/"
    idx = raw_path.find(marker)
    if idx == -1:
        return raw_path  # not a storage path, return as-is
    relative = raw_path[idx + len(marker):]  # e.g. "uploads/abc.csv"
    current_root = str(get_settings().storage_root)
    return f"{current_root}/{relative}"
