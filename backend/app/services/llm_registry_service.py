from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.core.config import Settings, get_settings
from app.core.database import execute, fetch_all, fetch_one
from app.core.forbidden_models import (
    ForbiddenModelError,
    assert_api_base_allowed,
    assert_model_allowed,
)
from app.llm.key_manager import EncryptionKeyMismatch, get_key_manager, key_status_payload
from app.llm.model_router import default_task_model_map

CAPABILITIES = {"chat", "reasoning", "vision"}
PROVIDER_TYPES = {"openai_compatible"}
STATUSES = {"enabled", "disabled", "archived"}
RESOLVED_CACHE_MAXSIZE = 256
DEEPSEEK_V4_FLASH_MODEL_NAME = "deepseek-v4-flash"
logger = logging.getLogger(__name__)


class ProviderResolutionError(RuntimeError):
    pass


class ProviderNotConfigured(ProviderResolutionError):
    pass


class ProviderNotFound(ProviderResolutionError):
    pass


class ProviderDisabled(ProviderResolutionError):
    pass


class ProviderResolverNotInitialized(ProviderResolutionError):
    pass


class ProviderTemporaryKeyCannotDecrypt(ProviderResolutionError):
    pass


class AuditWriteFailed(RuntimeError):
    def __init__(self, message: str, *, original_error: Exception | None = None) -> None:
        super().__init__(message)
        self.original_error = original_error


REGISTRY_FAIL_CLOSED_SOURCE_KINDS = frozenset(
    {"review_run", "qc_run", "document_distillation", "agent_runtime_run"}
)
AUDIT_FATAL_SOURCE_KINDS = frozenset(
    {"review_run", "qc_run", "document_distillation", "agent_runtime_run"}
)
RUN_CONTEXT_PINNED_SOURCE_KINDS = frozenset({"review_run", "qc_run", "document_distillation"})
REGISTRY_AUDIT_REQUIRED_SOURCE_KINDS = frozenset({"document_distillation", "agent_runtime_run"})
DOCUMENT_RAG_ANSWER_TASK = "document_rag_answerability"
RETIRED_DOCUMENT_RAG_V2_TASK = "document_rag_answerability_v2"
DOCUMENT_RAG_ANSWER_MODEL = "qwen3.8-27b"
DOCUMENT_RAG_ANSWER_ROUTE_DESCRIPTION = "Ordinary document-grounded answer generation"
DOCUMENT_MODEL_GENERAL_TASK = "document_model_general_answer"
DOCUMENT_MODEL_GENERAL_MODEL = DOCUMENT_RAG_ANSWER_MODEL
DOCUMENT_MODEL_GENERAL_ROUTE_DESCRIPTION = "Explicit model-general supplement for document chat"
DOCUMENT_VISUAL_STRUCTURE_TASK = "document_visual_structure_extract_v1"
DOCUMENT_VISUAL_STRUCTURE_MODEL = DOCUMENT_RAG_ANSWER_MODEL
DOCUMENT_VISUAL_STRUCTURE_ROUTE_DESCRIPTION = "Document visual structure extraction"
DOCUMENT_VISUAL_TABLE_TASK = "document_visual_table_extract_v1"
DOCUMENT_VISUAL_TABLE_MODEL = DOCUMENT_RAG_ANSWER_MODEL
DOCUMENT_VISUAL_TABLE_ROUTE_DESCRIPTION = "Document visual table extraction"
DOCUMENT_VISUAL_QA_TASK = "document_visual_page_qa_v1"
DOCUMENT_VISUAL_QA_MODEL = DOCUMENT_RAG_ANSWER_MODEL
DOCUMENT_VISUAL_QA_ROUTE_DESCRIPTION = "Document original-page visual Q&A"
DOCUMENT_DISTILLATION_ROUTE = "document_distillation_extract"
GENERAL_CAPABILITY_AUTHORING_ROUTE = "general_capability_authoring_v1"
PROVIDER_DISCOVERY_MODEL_LIMIT = 200
PROVIDER_DISCOVERY_RESPONSE_LIMIT_BYTES = 2 * 1024 * 1024
PROVIDER_DISCOVERY_MANUAL_FALLBACK_ERRORS = frozenset({
    "provider_discovery_timeout",
    "provider_discovery_unreachable",
    "provider_discovery_failed",
    "provider_discovery_invalid_response",
    "provider_discovery_response_too_large",
})
_NON_CHAT_MODEL_ID_PATTERN = re.compile(
    r"(?:^|[-_./:])(?:bge|clip|dall-e|embed(?:ding|dings)?|flux|gte|image(?:n)?|moderation|rerank(?:er)?|sdxl|speech|stable-diffusion|tts|whisper)(?:$|[-_./:])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ResolvedProvider:
    provider_id: str
    provider_name: str
    api_base: str
    api_key: str
    api_base_fingerprint: str
    model_id: str
    model_alias: str
    model_name: str
    capability: str
    task_name: str | None
    config_version: int
    model_capacity: dict[str, Any] | None = None


@dataclass(frozen=True)
class RunResolverContext:
    config_version: int
    providers: dict[str, dict[str, Any]]
    models: dict[str, dict[str, Any]]
    routes: dict[tuple[str, str], str]

    def resolve_for_task(self, *, task_name: str | None, capability: str = "chat") -> ResolvedProvider:
        cap = capability if capability in CAPABILITIES else "chat"
        if task_name:
            model_id = self.routes.get((str(task_name), cap))
            if model_id:
                model = self.models.get(model_id)
                if model:
                    provider = self.providers.get(str(model.get("provider_id")))
                    if _snapshot_model_enabled(model, provider) and cap in _capability_json(model.get("capabilities")):
                        return _resolved_from_snapshot(provider or {}, model, task_name=task_name, capability=cap, config_version=self.config_version)
        defaults = [
            model for model in self.models.values()
            if bool(model.get("is_default_chat"))
            and _snapshot_model_enabled(model, self.providers.get(str(model.get("provider_id"))))
            and cap in _capability_json(model.get("capabilities"))
        ]
        if not defaults:
            raise ProviderNotConfigured("frozen run context has no active default model")
        defaults.sort(key=lambda item: (int(item.get("sort_order") or 0), str(item.get("created_at") or "")))
        model = defaults[0]
        provider = self.providers.get(str(model.get("provider_id"))) or {}
        return _resolved_from_snapshot(provider, model, task_name=task_name, capability=cap, config_version=self.config_version)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _capability_json(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = []
    if not isinstance(value, list):
        value = []
    caps = [str(item).strip() for item in value if str(item).strip() in CAPABILITIES]
    return caps or ["chat"]


def _alias_from_model_name(value: str) -> str:
    alias = re.sub(r"[^A-Za-z0-9_.:-]+", "-", str(value or "").strip()).strip("-._:")
    return alias[:128] or f"model-{uuid.uuid4().hex[:8]}"


def _ordered_unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value or "").strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _settings_model_candidates(settings: Settings) -> list[str]:
    env_models = [m.strip() for m in str(settings.chat_available_models or "").split(",") if m.strip()]
    return _ordered_unique([*env_models, settings.llm_model_name, DEEPSEEK_V4_FLASH_MODEL_NAME])


def _fingerprint_api_base(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def _sanitize_api_base(value: str) -> str:
    parts = urlsplit(str(value or "").strip())
    if not parts.scheme or not parts.netloc:
        return str(value or "").strip().split("?", 1)[0]
    netloc = parts.hostname or ""
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))


def _validated_provider_api_base(value: str) -> str:
    clean = str(value or "").strip().rstrip("/")
    if not clean:
        raise ValueError("provider_api_base_required")
    parsed = urlsplit(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("provider_api_base_invalid")
    assert_api_base_allowed(clean, where="provider_api_base")
    return clean


def _is_likely_non_chat_model(model_name: str) -> bool:
    return bool(_NON_CHAT_MODEL_ID_PATTERN.search(str(model_name or "").strip()))


def _bump_config_version(conn) -> int:
    row = fetch_one(
        conn,
        """
        UPDATE llm_config_version
        SET version = version + 1, updated_at = now()
        WHERE singleton = true
        RETURNING version
        """,
    )
    if not row:
        execute(conn, "INSERT INTO llm_config_version (singleton, version, updated_at) VALUES (true, 1, now())")
        return 1
    return int(row["version"])


def get_config_version(conn) -> int:
    row = fetch_one(conn, "SELECT version FROM llm_config_version WHERE singleton = true")
    if not row:
        execute(conn, "INSERT INTO llm_config_version (singleton, version, updated_at) VALUES (true, 1, now())")
        return 1
    return int(row["version"])


def effective_model_registry_mode(conn, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    mode = getattr(settings, "model_registry_enabled", "false")
    if mode not in {"false", "shadow", "true"}:
        return "false"
    row = fetch_one(conn, "SELECT registry_forced_disabled FROM llm_config_version WHERE singleton = true")
    if row and bool(row.get("registry_forced_disabled")):
        return "false"
    return mode


def _write_config_snapshot(conn, version: int | None = None) -> int:
    config_version = int(version or get_config_version(conn))
    providers = fetch_all(conn, "SELECT * FROM llm_provider ORDER BY provider_name")
    models = fetch_all(conn, "SELECT * FROM llm_model_registry ORDER BY sort_order, model_alias")
    routes = fetch_all(conn, "SELECT * FROM llm_task_routing ORDER BY task_name")
    snapshot = {
        "providers": providers,
        "models": models,
        "task_routing": routes,
    }
    execute(
        conn,
        """
        INSERT INTO llm_config_snapshot (config_version, snapshot_json, created_at)
        VALUES (%s, %s::jsonb, now())
        ON CONFLICT (config_version) DO UPDATE
        SET snapshot_json = EXCLUDED.snapshot_json,
            created_at = EXCLUDED.created_at
        """,
        (config_version, json.dumps(snapshot, ensure_ascii=False, default=str)),
    )
    return config_version


def _after_config_write(conn, version: int) -> int:
    _write_config_snapshot(conn, version=version)
    get_provider_resolver().invalidate_local()
    return version


def _capture_exception(exc: Exception) -> None:
    try:
        import sentry_sdk  # type: ignore

        sentry_sdk.capture_exception(exc)
    except Exception:
        return


def _load_config_snapshot(conn, version: int, *, create_if_current: bool = True) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT snapshot_json FROM llm_config_snapshot WHERE config_version = %s", (version,))
    if not row:
        if create_if_current and version == get_config_version(conn):
            _write_config_snapshot(conn, version=version)
            row = fetch_one(conn, "SELECT snapshot_json FROM llm_config_snapshot WHERE config_version = %s", (version,))
        if not row:
            raise ProviderResolverNotInitialized(f"llm_config_snapshot_missing:{version}")
    payload = row.get("snapshot_json")
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ProviderResolverNotInitialized(f"llm_config_snapshot_invalid:{version}")
    return payload


def _qualification_model_identity(provider: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    """Technical identity covered by a model qualification.

    Global Registry versions also change for unrelated routes and providers. A
    qualification remains valid across those changes only while the exact
    provider endpoint/key and callable model configuration are unchanged.
    """

    return {
        "provider_id": str(provider.get("provider_id") or ""),
        "provider_type": str(provider.get("provider_type") or ""),
        "api_base": str(provider.get("api_base") or "").strip().rstrip("/"),
        "api_key_cipher": str(provider.get("api_key_cipher") or ""),
        "api_key_kid": str(provider.get("api_key_kid") or ""),
        "provider_status": str(provider.get("status") or ""),
        "model_id": str(model.get("model_id") or ""),
        "model_name": str(model.get("model_name") or ""),
        "model_capabilities": sorted(_capability_json(model.get("capabilities"))),
        "model_status": str(model.get("status") or ""),
    }


def qualification_model_configuration_matches(
    conn,
    *,
    provider_id: str,
    model_id: str,
    qualification_config_version: int,
) -> bool:
    """Return true only when a qualified provider/model is technically unchanged."""

    try:
        snapshot = _load_config_snapshot(conn, int(qualification_config_version), create_if_current=False)
    except (ProviderResolverNotInitialized, TypeError, ValueError):
        return False
    snapshot_provider = next(
        (
            item
            for item in snapshot.get("providers", [])
            if isinstance(item, dict) and str(item.get("provider_id") or "") == provider_id
        ),
        None,
    )
    snapshot_model = next(
        (
            item
            for item in snapshot.get("models", [])
            if isinstance(item, dict) and str(item.get("model_id") or "") == model_id
        ),
        None,
    )
    if not snapshot_provider or not snapshot_model:
        return False
    current = fetch_one(
        conn,
        """
        SELECT p.provider_id, p.provider_type, p.api_base, p.api_key_cipher, p.api_key_kid,
               p.status AS provider_status,
               m.model_id, m.model_name, m.capabilities, m.status AS model_status
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE p.provider_id = %s AND m.model_id = %s
        """,
        (provider_id, model_id),
    )
    if not current:
        return False
    current_provider = {
        "provider_id": current.get("provider_id"),
        "provider_type": current.get("provider_type"),
        "api_base": current.get("api_base"),
        "api_key_cipher": current.get("api_key_cipher"),
        "api_key_kid": current.get("api_key_kid"),
        "status": current.get("provider_status"),
    }
    current_model = {
        "model_id": current.get("model_id"),
        "model_name": current.get("model_name"),
        "capabilities": current.get("capabilities"),
        "status": current.get("model_status"),
    }
    return _qualification_model_identity(snapshot_provider, snapshot_model) == _qualification_model_identity(
        current_provider,
        current_model,
    )


def qualification_model_configuration_fingerprint(
    conn,
    *,
    provider_id: str,
    model_id: str,
) -> str:
    """Return a non-reversible fingerprint of the qualification technical identity."""

    current = fetch_one(
        conn,
        """
        SELECT p.provider_id, p.provider_type, p.api_base, p.api_key_cipher, p.api_key_kid,
               p.status AS provider_status,
               m.model_id, m.model_name, m.capabilities, m.status AS model_status
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE p.provider_id = %s AND m.model_id = %s
        """,
        (provider_id, model_id),
    )
    if not current:
        raise ProviderNotConfigured("qualification_model_configuration_missing")
    provider = {
        "provider_id": current.get("provider_id"),
        "provider_type": current.get("provider_type"),
        "api_base": current.get("api_base"),
        "api_key_cipher": current.get("api_key_cipher"),
        "api_key_kid": current.get("api_key_kid"),
        "status": current.get("provider_status"),
    }
    model = {
        "model_id": current.get("model_id"),
        "model_name": current.get("model_name"),
        "capabilities": current.get("capabilities"),
        "status": current.get("model_status"),
    }
    identity = _qualification_model_identity(provider, model)
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _snapshot_model_enabled(model: dict[str, Any], provider: dict[str, Any] | None) -> bool:
    return bool(provider) and str(model.get("status")) == "enabled" and str(provider.get("status")) == "enabled"


def _resolved_from_snapshot(
    provider: dict[str, Any],
    model: dict[str, Any],
    *,
    task_name: str | None,
    capability: str,
    config_version: int,
) -> ResolvedProvider:
    merged = {**provider, **model}
    return _resolved_from_row(merged, task_name=task_name, capability=capability, config_version=config_version)


def preload_run_context(conn, *, config_version: int | None) -> RunResolverContext:
    if config_version is None:
        raise ProviderResolverNotInitialized("clinical_run_config_version_required")
    version = int(config_version)
    snapshot = _load_config_snapshot(conn, version)
    providers = {
        str(provider.get("provider_id")): provider
        for provider in snapshot.get("providers", [])
        if isinstance(provider, dict) and provider.get("provider_id")
    }
    models = {
        str(model.get("model_id")): model
        for model in snapshot.get("models", [])
        if isinstance(model, dict) and model.get("model_id")
    }
    routes = {
        (str(route.get("task_name")), str(route.get("capability") or "chat")): str(route.get("model_id"))
        for route in snapshot.get("task_routing", [])
        if isinstance(route, dict) and route.get("task_name") and route.get("model_id")
    }
    return RunResolverContext(config_version=version, providers=providers, models=models, routes=routes)


def _assert_registry_model_allowed(conn, model_id: str, *, where: str) -> None:
    """Gate mutations that enable, default, or route to an *existing* row.

    create_model/update_model only see the fields being submitted. A legacy
    banned row (e.g. restored from a backup) carries its identity in the DB, so
    any mutation that makes it usable must re-check the stored identity.
    """
    row = fetch_one(
        conn,
        """
        SELECT m.model_alias, m.model_name, p.api_base
        FROM llm_model_registry m
        LEFT JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_id = %s
        """,
        (model_id,),
    )
    if not row:
        return
    assert_model_allowed(row.get("model_alias"), row.get("model_name"), where=where)
    assert_api_base_allowed(row.get("api_base"), where=where)


def _validate_alias(alias: str) -> str:
    value = str(alias or "").strip()
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$", value):
        raise ValueError("model_alias_invalid_format")
    return value


def bootstrap_llm_registry(conn) -> dict[str, Any]:
    """Seed registry from existing LLM env if empty."""
    existing = fetch_one(conn, "SELECT count(*) AS c FROM llm_provider")
    if existing and int(existing["c"] or 0) > 0:
        return {"seeded": False, "reason": "registry_not_empty"}

    settings = get_settings()
    if not settings.llm_api_base or not settings.llm_api_key or not settings.llm_model_name:
        raise RuntimeError("llm_bootstrap_env_missing")

    key_manager = get_key_manager()
    provider_id = f"llmp_{uuid.uuid4().hex}"
    model_id = f"llmm_{uuid.uuid4().hex}"
    alias = _alias_from_model_name(settings.llm_model_name)
    api_key_cipher = key_manager.encrypt(settings.llm_api_key)
    execute(
        conn,
        """
        INSERT INTO llm_provider (
          provider_id, provider_name, display_name, provider_type, api_base,
          api_key_cipher, api_key_kid, status, is_bootstrap, created_at, updated_at
        )
        VALUES (%s, %s, %s, 'openai_compatible', %s, %s, %s, 'enabled', true, now(), now())
        """,
        (provider_id, "bootstrap", "Bootstrap Provider", settings.llm_api_base, api_key_cipher, key_manager.current_kid),
    )
    execute(
        conn,
        """
        INSERT INTO llm_model_registry (
          model_id, provider_id, model_alias, model_name, display_name, capabilities,
          status, is_default_chat, is_bootstrap, sort_order, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'enabled', true, true, 0, now(), now())
        """,
        (model_id, provider_id, alias, settings.llm_model_name, settings.llm_model_name, json.dumps(["chat", "reasoning"])),
    )
    seed_task_routing_from_code(conn, allow_single_bootstrap_fallback=True)
    _after_config_write(conn, get_config_version(conn))
    return {"seeded": True, "provider_id": provider_id, "model_id": model_id}


def _select_registry_sync_provider(conn) -> dict[str, Any] | None:
    provider = fetch_one(
        conn,
        """
        SELECT p.provider_id, p.api_base
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE p.status = 'enabled'
          AND m.status = 'enabled'
        ORDER BY m.is_default_chat DESC, p.is_bootstrap DESC, m.is_bootstrap DESC, m.sort_order ASC
        LIMIT 1
        """,
    ) or fetch_one(
        conn,
        """
        SELECT provider_id, api_base
        FROM llm_provider
        WHERE status = 'enabled'
        ORDER BY is_bootstrap DESC, created_at ASC
        LIMIT 1
        """,
    )
    if provider:
        # Sync would otherwise mount cleanly-named models on a legacy banned
        # provider, producing rows that only fail at resolution time.
        assert_api_base_allowed(provider.get("api_base"), where="sync_registry_models_from_settings")
    return provider


def _unique_model_alias(conn, model_name: str) -> str:
    base = _alias_from_model_name(model_name)
    alias = base
    for index in range(2, 100):
        row = fetch_one(conn, "SELECT model_id FROM llm_model_registry WHERE model_alias = %s", (alias,))
        if not row:
            return alias
        alias = f"{base[:124]}-{index}"
    return f"{base[:119]}-{uuid.uuid4().hex[:8]}"


def sync_registry_models_from_settings(conn) -> dict[str, Any]:
    """Ensure env-declared chat models and deepseek-v4-flash exist in the registry.

    The sync reuses the currently active/bootstrap provider so URL and key stay
    unchanged. Existing rows, including disabled or archived rows, are left untouched.
    Synced models are ordinary registry rows; only the original seeded env model
    keeps bootstrap identity.
    """
    settings = get_settings()
    candidates = _settings_model_candidates(settings)
    provider = _select_registry_sync_provider(conn)
    if not provider or not candidates:
        return {"created_models": [], "global_config_version": get_config_version(conn)}

    sort_row = fetch_one(conn, "SELECT COALESCE(MAX(sort_order), 0) + 10 AS next_sort_order FROM llm_model_registry")
    next_sort_order = int((sort_row or {}).get("next_sort_order") or 10)
    created: list[str] = []
    provider_id = str(provider["provider_id"])
    for model_name in candidates:
        existing = fetch_one(
            conn,
            """
            SELECT model_id
            FROM llm_model_registry
            WHERE model_name = %s
            LIMIT 1
            """,
            (model_name,),
        )
        if existing:
            continue
        model_id = f"llmm_{uuid.uuid4().hex}"
        alias = _unique_model_alias(conn, model_name)
        execute(
            conn,
            """
            INSERT INTO llm_model_registry (
              model_id, provider_id, model_alias, model_name, display_name, capabilities,
              status, is_default_chat, is_bootstrap, sort_order, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'enabled', false, false, %s, now(), now())
            """,
            (
                model_id,
                provider_id,
                alias,
                model_name,
                model_name,
                # OpenAI-compatible /models does not declare reasoning support.
                # Record only the capability the endpoint shape proves.
                json.dumps(["chat"]),
                next_sort_order,
            ),
        )
        created.append(model_name)
        next_sort_order += 10
    if not created:
        return {"created_models": [], "global_config_version": get_config_version(conn)}
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"created_models": created, "global_config_version": version}


def ensure_document_rag_answer_task_route(conn) -> dict[str, Any]:
    """Provision a missing document-answer route and retire the dead v2 route.

    An existing route is operator configuration. Startup must not overwrite it
    or fail merely because the administrator chose another enabled chat model.
    """

    existing = fetch_one(
        conn,
        """
        SELECT r.task_name, r.capability, r.model_id, r.description, r.is_bootstrap,
               m.model_name, m.capabilities, m.status AS model_status,
               p.status AS provider_status
        FROM llm_task_routing r
        LEFT JOIN llm_model_registry m ON m.model_id = r.model_id
        LEFT JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE r.task_name = %s
        """,
        (DOCUMENT_RAG_ANSWER_TASK,),
    )
    if existing:
        existing_model_name = str(existing.get("model_name") or "")
        if existing_model_name:
            assert_model_allowed(existing_model_name, where="document_rag_answer_task_route")
        if not (
            str(existing.get("capability") or "") == "chat"
            and str(existing.get("model_status") or "") == "enabled"
            and str(existing.get("provider_status") or "") == "enabled"
            and "chat" in _capability_json(existing.get("capabilities"))
        ):
            logger.warning(
                "Document answer route is configured but not currently usable; "
                "runtime will use normal model fallback until an administrator fixes it"
            )
        retired = fetch_one(
            conn,
            "SELECT 1 AS present FROM llm_task_routing WHERE task_name = %s",
            (RETIRED_DOCUMENT_RAG_V2_TASK,),
        )
        if retired:
            execute(
                conn,
                "DELETE FROM llm_task_routing WHERE task_name = %s",
                (RETIRED_DOCUMENT_RAG_V2_TASK,),
            )
            version = _bump_config_version(conn)
            _after_config_write(conn, version)
        else:
            version = get_config_version(conn)
        return {
            "task_name": DOCUMENT_RAG_ANSWER_TASK,
            "model_id": str(existing.get("model_id") or ""),
            "model_name": existing_model_name,
            "changed": bool(retired),
            "global_config_version": version,
        }

    targets = fetch_all(
        conn,
        """
        SELECT m.model_id, m.model_name, m.capabilities
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_name = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        ORDER BY m.is_default_chat DESC, m.is_bootstrap DESC, m.sort_order ASC, m.model_id ASC
        """,
        (DOCUMENT_RAG_ANSWER_MODEL,),
    )
    chat_targets = [
        row for row in targets if "chat" in _capability_json(row.get("capabilities"))
    ]
    if len(chat_targets) != 1:
        logger.warning(
            "Document answer bootstrap route not created: expected one enabled %s chat model, found %s",
            DOCUMENT_RAG_ANSWER_MODEL,
            len(chat_targets),
        )
        retired = fetch_one(
            conn,
            "SELECT 1 AS present FROM llm_task_routing WHERE task_name = %s",
            (RETIRED_DOCUMENT_RAG_V2_TASK,),
        )
        if retired:
            execute(
                conn,
                "DELETE FROM llm_task_routing WHERE task_name = %s",
                (RETIRED_DOCUMENT_RAG_V2_TASK,),
            )
            version = _bump_config_version(conn)
            _after_config_write(conn, version)
        else:
            version = get_config_version(conn)
        return {
            "task_name": DOCUMENT_RAG_ANSWER_TASK,
            "model_id": None,
            "model_name": None,
            "changed": bool(retired),
            "global_config_version": version,
        }
    target_model_id = str(chat_targets[0].get("model_id") or "").strip()

    execute(
        conn,
        "DELETE FROM llm_task_routing WHERE task_name = %s",
        (RETIRED_DOCUMENT_RAG_V2_TASK,),
    )
    route_result = upsert_task_route(
        conn,
        task_name=DOCUMENT_RAG_ANSWER_TASK,
        model_id=target_model_id,
        capability="chat",
        description=DOCUMENT_RAG_ANSWER_ROUTE_DESCRIPTION,
    )
    route_result["model_id"] = target_model_id
    route_result["model_name"] = DOCUMENT_RAG_ANSWER_MODEL
    route_result["changed"] = True
    return route_result


def ensure_general_authoring_task_route(conn) -> dict[str, Any]:
    """Seed only a missing route, preferring an unchanged qualified chat model.

    Reuse the complete latest-suite gate; never manufacture qualification.
    Preserve existing routes, even when their readiness gate rejects them.
    """
    existing = fetch_one(conn, "SELECT model_id FROM llm_task_routing WHERE task_name = %s",
                         (GENERAL_CAPABILITY_AUTHORING_ROUTE,))
    if existing:
        _assert_registry_model_allowed(conn, existing["model_id"], where="authoring_existing_route")
        return {"changed": False, "model_id": existing["model_id"]}
    from app.services.authoring_model_governance import authoring_model_is_qualified
    candidates = fetch_all(conn, """SELECT m.model_id FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE m.status='enabled' AND p.status='enabled' AND m.capabilities @> '["chat"]'::jsonb
        ORDER BY m.is_default_chat DESC, m.sort_order ASC, m.created_at ASC, m.model_id ASC""")
    target = next((row for row in candidates if authoring_model_is_qualified(conn, row["model_id"])), None)
    qualified = target is not None
    if target is None:
        target = fetch_one(conn, """SELECT m.model_id, m.capabilities FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id=m.provider_id
            WHERE m.is_default_chat=true AND m.status='enabled' AND p.status='enabled'""")
        if not target or "chat" not in _capability_json(target.get("capabilities")):
            raise ProviderNotConfigured("general_authoring_default_chat_unavailable")
    description = ("Startup seed from qualified authoring model" if qualified else
                   "Startup seed from active default chat model; 需先完成资格评测 (general_authoring_v1)")
    _require_active_model(conn, target["model_id"], capability="chat", where="authoring_startup_seed")
    inserted = fetch_one(conn, """INSERT INTO llm_task_routing
        (task_name, capability, model_id, description, is_bootstrap, created_at, updated_at)
        VALUES (%s, 'chat', %s, %s, true, now(), now())
        ON CONFLICT (task_name) DO NOTHING RETURNING model_id""",
        (GENERAL_CAPABILITY_AUTHORING_ROUTE, target["model_id"], description))
    if inserted:
        if qualified:
            logger.info("Authoring startup route seeded with qualified model %s", target["model_id"])
        else:
            logger.warning("Authoring startup route %s: 需先完成资格评测 (general_authoring_v1)", target["model_id"])
        version = _bump_config_version(conn)
        _after_config_write(conn, version)
    return {"changed": bool(inserted), "model_id": target["model_id"]}


def ensure_document_model_general_task_route(conn) -> dict[str, Any]:
    """Provision only the missing explicit model-general document route."""

    existing = fetch_one(
        conn,
        """
        SELECT r.task_name, r.capability, r.model_id, r.description, r.is_bootstrap,
               m.model_name, m.capabilities, m.status AS model_status,
               p.status AS provider_status
        FROM llm_task_routing r
        LEFT JOIN llm_model_registry m ON m.model_id = r.model_id
        LEFT JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE r.task_name = %s
        """,
        (DOCUMENT_MODEL_GENERAL_TASK,),
    )
    if existing:
        model_name = str(existing.get("model_name") or "")
        if model_name:
            assert_model_allowed(model_name, where="document_model_general_task_route")
        return {
            "task_name": DOCUMENT_MODEL_GENERAL_TASK,
            "model_id": str(existing.get("model_id") or ""),
            "model_name": model_name,
            "changed": False,
            "global_config_version": get_config_version(conn),
        }

    targets = fetch_all(
        conn,
        """
        SELECT m.model_id, m.model_name, m.capabilities
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_name = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        ORDER BY m.is_default_chat DESC, m.is_bootstrap DESC, m.sort_order ASC, m.model_id ASC
        """,
        (DOCUMENT_MODEL_GENERAL_MODEL,),
    )
    chat_targets = [
        row for row in targets if "chat" in _capability_json(row.get("capabilities"))
    ]
    if len(chat_targets) != 1:
        logger.warning(
            "Document model-general route not created: expected one enabled %s chat model, found %s",
            DOCUMENT_MODEL_GENERAL_MODEL,
            len(chat_targets),
        )
        return {
            "task_name": DOCUMENT_MODEL_GENERAL_TASK,
            "model_id": None,
            "model_name": None,
            "changed": False,
            "global_config_version": get_config_version(conn),
        }
    model_name = str(chat_targets[0].get("model_name") or "")
    assert_model_allowed(model_name, where="document_model_general_task_route")
    model_id = str(chat_targets[0].get("model_id") or "")
    route_result = upsert_task_route(
        conn,
        task_name=DOCUMENT_MODEL_GENERAL_TASK,
        model_id=model_id,
        capability="chat",
        description=DOCUMENT_MODEL_GENERAL_ROUTE_DESCRIPTION,
    )
    route_result.update(
        {
            "model_id": model_id,
            "model_name": model_name,
            "changed": True,
        }
    )
    return route_result


def _ensure_document_visual_task_route(
    conn,
    *,
    task_name: str,
    model_name: str,
    description: str,
    error_prefix: str,
) -> dict[str, Any]:
    """Bind one exact document-vision task without changing chat routing.

    qwen3.8-27b is natively multimodal, but legacy registry rows only declared
    chat/reasoning. This narrowly upgrades that exact model and creates one
    fail-closed vision route.
    """

    targets = fetch_all(
        conn,
        """
        SELECT m.model_id, m.model_name, m.capabilities
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_name = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        ORDER BY m.is_default_chat DESC, m.is_bootstrap DESC, m.sort_order ASC, m.model_id ASC
        """,
        (model_name,),
    )
    if not targets:
        raise RuntimeError(f"{error_prefix}_model_unavailable")
    if len(targets) != 1:
        raise RuntimeError(f"{error_prefix}_model_ambiguous")

    target = targets[0]
    target_model_id = str(target.get("model_id") or "").strip()
    if not target_model_id:
        raise RuntimeError(f"{error_prefix}_model_unavailable")
    _assert_registry_model_allowed(
        conn,
        target_model_id,
        where=f"ensure_{error_prefix}_task_route",
    )

    existing = fetch_one(
        conn,
        """
        SELECT task_name, capability, model_id
        FROM llm_task_routing
        WHERE task_name = %s
        """,
        (task_name,),
    )
    if existing and (
        str(existing.get("model_id") or "") != target_model_id
        or str(existing.get("capability") or "") != "vision"
    ):
        raise RuntimeError(f"{error_prefix}_route_conflict")

    capabilities = _capability_json(target.get("capabilities"))
    model_changed = "vision" not in capabilities
    route_changed = existing is None
    if not model_changed and not route_changed:
        return {
            "task_name": task_name,
            "model_id": target_model_id,
            "model_name": model_name,
            "changed": False,
            "global_config_version": get_config_version(conn),
        }

    if model_changed:
        execute(
            conn,
            """
            UPDATE llm_model_registry
            SET capabilities = %s::jsonb, updated_at = now()
            WHERE model_id = %s
            """,
            (json.dumps([*capabilities, "vision"]), target_model_id),
        )
    if route_changed:
        _upsert_task_route_without_version(
            conn,
            task_name=task_name,
            model_id=target_model_id,
            capability="vision",
            description=description,
        )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {
        "task_name": task_name,
        "model_id": target_model_id,
        "model_name": model_name,
        "changed": True,
        "global_config_version": version,
    }


def ensure_document_visual_structure_task_route(conn) -> dict[str, Any]:
    return _ensure_document_visual_task_route(
        conn,
        task_name=DOCUMENT_VISUAL_STRUCTURE_TASK,
        model_name=DOCUMENT_VISUAL_STRUCTURE_MODEL,
        description=DOCUMENT_VISUAL_STRUCTURE_ROUTE_DESCRIPTION,
        error_prefix="document_visual_structure",
    )


def ensure_document_visual_table_task_route(conn) -> dict[str, Any]:
    return _ensure_document_visual_task_route(
        conn,
        task_name=DOCUMENT_VISUAL_TABLE_TASK,
        model_name=DOCUMENT_VISUAL_TABLE_MODEL,
        description=DOCUMENT_VISUAL_TABLE_ROUTE_DESCRIPTION,
        error_prefix="document_visual_table",
    )


def ensure_document_visual_qa_task_route(conn) -> dict[str, Any]:
    return _ensure_document_visual_task_route(
        conn,
        task_name=DOCUMENT_VISUAL_QA_TASK,
        model_name=DOCUMENT_VISUAL_QA_MODEL,
        description=DOCUMENT_VISUAL_QA_ROUTE_DESCRIPTION,
        error_prefix="document_visual_qa",
    )


def seed_task_routing_from_code(conn, *, allow_single_bootstrap_fallback: bool = False) -> None:
    expected = len(default_task_model_map())
    existing = int((fetch_one(conn, "SELECT count(*) AS c FROM llm_task_routing") or {}).get("c") or 0)
    if existing == expected:
        return
    if existing not in (0, expected):
        raise RuntimeError(f"partial_existing_task_routing:{existing}/{expected}")

    rows: list[tuple[str, str]] = []
    missing: list[tuple[str, str]] = []
    for task_name, legacy_model_name in default_task_model_map().items():
        model = fetch_one(
            conn,
            """
            SELECT model_id FROM llm_model_registry
            WHERE model_alias = %s
               OR (model_name = %s AND provider_id = (
                   SELECT provider_id FROM llm_provider WHERE provider_name = 'bootstrap' LIMIT 1
               ))
            ORDER BY is_bootstrap DESC, sort_order ASC
            LIMIT 1
            """,
            (_alias_from_model_name(legacy_model_name), legacy_model_name),
        )
        if not model and allow_single_bootstrap_fallback:
            model = fetch_one(
                conn,
                """
                SELECT model_id FROM llm_model_registry
                WHERE status = 'enabled'
                ORDER BY is_default_chat DESC, is_bootstrap DESC, sort_order ASC
                LIMIT 1
                """,
            )
        if not model:
            missing.append((task_name, legacy_model_name))
            continue
        # The fallback query picks whatever is enabled; refuse rather than
        # auto-promote a legacy banned row into a task route.
        _assert_registry_model_allowed(
            conn, str(model["model_id"]), where=f"seed_task_routing_from_code(task={task_name!r})"
        )
        rows.append((task_name, str(model["model_id"])))
    if missing:
        raise RuntimeError(f"task_routing_seed_missing_models:{missing}")
    for task_name, model_id in rows:
        execute(
            conn,
            """
            INSERT INTO llm_task_routing (task_name, capability, model_id, description, is_bootstrap, created_at, updated_at)
            VALUES (%s, 'chat', %s, %s, true, now(), now())
            ON CONFLICT (task_name) DO NOTHING
            """,
            (task_name, model_id, "Migrated from _DEFAULT_TASK_MODELS"),
        )


def ensure_exactly_one_active_default(conn) -> None:
    row = fetch_one(
        conn,
        """
        SELECT count(*) AS c
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.is_default_chat = true
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        """,
    )
    count = int((row or {}).get("c") or 0)
    if count == 1:
        return
    if count > 1:
        raise RuntimeError(f"active_default_exactly_one_violated:{count}")
    fallback = fetch_one(
        conn,
        """
        SELECT m.model_id
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.status = 'enabled' AND p.status = 'enabled'
        ORDER BY m.is_bootstrap DESC, m.sort_order ASC, m.created_at ASC
        LIMIT 1
        """,
    )
    if not fallback:
        raise RuntimeError("active_default_missing")
    # Fail rather than silently making a legacy banned row the active default.
    _assert_registry_model_allowed(
        conn, str(fallback["model_id"]), where="ensure_exactly_one_active_default"
    )
    execute(conn, "UPDATE llm_model_registry SET is_default_chat = false")
    execute(
        conn,
        "UPDATE llm_model_registry SET is_default_chat = true, updated_at = now() WHERE model_id = %s",
        (fallback["model_id"],),
    )


class ProviderResolver:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._version_cache: tuple[int, float] | None = None
        self._cache: dict[tuple[int, str, str | None], tuple[ResolvedProvider, float]] = {}
        self._version_ttl = 5.0
        self._resolved_ttl = 30.0
        self._run_contexts: OrderedDict[str, RunResolverContext] = OrderedDict()

    def invalidate_local(self) -> None:
        self._version_cache = None
        self._cache.clear()

    def _version(self, conn) -> int:
        now = time.monotonic()
        if self._version_cache and now - self._version_cache[1] < self._version_ttl:
            return self._version_cache[0]
        version = get_config_version(conn)
        self._version_cache = (version, now)
        return version

    def resolve_for_task(self, conn, *, task_name: str | None, capability: str = "chat") -> ResolvedProvider:
        cap = capability if capability in CAPABILITIES else "chat"
        version = self._version(conn)
        key = (version, cap, str(task_name or "") or None)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and now - cached[1] < self._resolved_ttl:
            return cached[0]
        if len(self._cache) > RESOLVED_CACHE_MAXSIZE:
            self._cache.clear()
        resolved = _query_resolved_provider(conn, task_name=task_name, capability=cap, config_version=version)
        self._cache[key] = (resolved, now)
        return resolved

    def register_run_context(self, run_key: str, context: RunResolverContext) -> None:
        if run_key in self._run_contexts:
            self._run_contexts.move_to_end(run_key)
        self._run_contexts[run_key] = context
        while len(self._run_contexts) > 512:
            self._run_contexts.popitem(last=False)

    def get_run_context(self, run_key: str) -> RunResolverContext | None:
        context = self._run_contexts.get(run_key)
        if context is not None:
            self._run_contexts.move_to_end(run_key)
        return context

    def resolve_for_source(
        self,
        conn,
        *,
        task_name: str | None,
        capability: str = "chat",
        source: dict[str, Any] | None = None,
    ) -> ResolvedProvider:
        source = source or {}
        source_kind = str(source.get("source_kind") or "")
        if source_kind in RUN_CONTEXT_PINNED_SOURCE_KINDS:
            source_id = str(source.get("source_id") or source.get("run_id") or source.get("qc_run_id") or "").strip()
            run_key = f"{source_kind}:{source_id}" if source_id else ""
            context = self.get_run_context(run_key) if run_key else None
            requested_version = source.get("config_version")
            if requested_version is None:
                raise ProviderResolverNotInitialized("clinical_run_config_version_required")
            # A run context is deliberately process-local and can outlive a
            # model-route reauthorization.  The manifest's version is the
            # authoritative version for this request, so do not reuse a
            # context for the same run when it names an older snapshot.
            if context is None or context.config_version != int(requested_version):
                context = preload_run_context(conn, config_version=requested_version)
                if run_key:
                    self.register_run_context(run_key, context)
            return context.resolve_for_task(task_name=task_name, capability=capability)
        return self.resolve_for_task(conn, task_name=task_name, capability=capability)


def _query_resolved_provider(conn, *, task_name: str | None, capability: str, config_version: int) -> ResolvedProvider:
    params: tuple[Any, ...]
    if task_name:
        row = fetch_one(
            conn,
            """
            SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
            FROM llm_task_routing r
            JOIN llm_model_registry m ON m.model_id = r.model_id
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE r.task_name = %s
              AND r.capability = %s
              AND m.status = 'enabled'
              AND p.status = 'enabled'
            """,
            (task_name, capability),
        )
        if row and capability in _capability_json(row.get("capabilities")):
            return _resolved_from_row(row, task_name=task_name, capability=capability, config_version=config_version)
    row = fetch_one(
        conn,
        """
        SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.is_default_chat = true
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        LIMIT 1
        """,
    )
    if not row:
        raise ProviderNotConfigured("no active default model configured")
    if capability not in _capability_json(row.get("capabilities")):
        raise ProviderNotConfigured(f"default model does not support capability {capability}")
    return _resolved_from_row(row, task_name=task_name, capability=capability, config_version=config_version)


def _resolved_from_row(row: dict[str, Any], *, task_name: str | None, capability: str, config_version: int) -> ResolvedProvider:
    key_manager = get_key_manager()
    try:
        api_key = key_manager.decrypt(str(row["api_key_cipher"]))
    except EncryptionKeyMismatch as exc:
        raise ProviderTemporaryKeyCannotDecrypt(str(exc)) from exc
    api_base = str(row["api_base"])
    # Last line of defence: a banned row that predates the write-side gates
    # (or arrived via a config snapshot) must never reach a caller.
    assert_model_allowed(
        row.get("model_alias"),
        row.get("model_name"),
        where=f"resolved provider for task={task_name!r}",
    )
    assert_api_base_allowed(api_base, where=f"resolved provider for task={task_name!r}")
    return ResolvedProvider(
        provider_id=str(row["provider_id"]),
        provider_name=str(row["provider_name"]),
        api_base=api_base,
        api_key=api_key,
        api_base_fingerprint=_fingerprint_api_base(api_base),
        model_id=str(row["model_id"]),
        model_alias=str(row["model_alias"]),
        model_name=str(row["model_name"]),
        capability=capability,
        task_name=task_name,
        config_version=config_version,
        model_capacity=row.get("model_capacity"),
    )


_RESOLVER = ProviderResolver()


def get_provider_resolver() -> ProviderResolver:
    return _RESOLVER


def register_run_resolver_context(conn, *, source_kind: str, source_id: str, config_version: int | None = None) -> RunResolverContext:
    version = int(config_version if config_version is not None else get_config_version(conn))
    context = preload_run_context(conn, config_version=version)
    get_provider_resolver().register_run_context(f"{source_kind}:{source_id}", context)
    return context


def resolve_provider_for_task(
    conn,
    *,
    task_name: str | None,
    capability: str = "chat",
    source_context: dict[str, Any] | None = None,
) -> ResolvedProvider:
    return get_provider_resolver().resolve_for_source(
        conn,
        task_name=task_name,
        capability=capability,
        source=source_context,
    )


def resolve_provider_for_exact_task_route(
    conn,
    *,
    task_name: str,
    capability: str = "chat",
) -> ResolvedProvider:
    """Resolve one explicit task route without falling back to the default.

    This is intentionally separate from the normal runtime resolver.  Authoring
    must fail closed when its stronger model route is absent; silently using the
    default model would turn a configuration error into a low-quality draft.
    """
    normalized_task = str(task_name or "").strip()
    if not normalized_task:
        raise ProviderNotConfigured("exact_task_route_required")
    if capability not in CAPABILITIES:
        raise ProviderNotConfigured(f"unsupported capability: {capability}")
    row = fetch_one(
        conn,
        """
        SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
        FROM llm_task_routing r
        JOIN llm_model_registry m ON m.model_id = r.model_id
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE r.task_name = %s
          AND r.capability = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        """,
        (normalized_task, capability),
    )
    if not row:
        raise ProviderNotConfigured(f"exact task route is not configured: {normalized_task}")
    if capability not in _capability_json(row.get("capabilities")):
        raise ProviderNotConfigured(
            f"exact task route model does not support capability {capability}: {normalized_task}"
        )
    return _resolved_from_row(
        row,
        task_name=normalized_task,
        capability=capability,
        config_version=get_config_version(conn),
    )


def assert_exact_resolved_provider(
    task_name: str,
    resolved: ResolvedProvider | None,
    *,
    capability: str | None = None,
) -> ResolvedProvider:
    """Require one already-resolved exact route; never accept a default/fallback target."""

    if (
        resolved is None
        or resolved.task_name != str(task_name or "").strip()
        or (capability is not None and resolved.capability != capability)
    ):
        raise ProviderNotConfigured("exact_resolved_provider_required")
    return resolved


def resolve_provider_for_model_name(
    conn,
    *,
    model_name: str,
    task_name: str | None,
    capability: str = "chat",
) -> ResolvedProvider:
    normalized = str(model_name or "").strip()
    if not normalized:
        raise ProviderNotConfigured("model_override_required")
    row = fetch_one(
        conn,
        """
        SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE (m.model_id = %s OR m.model_name = %s OR m.model_alias = %s)
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        ORDER BY
          CASE WHEN m.model_id = %s THEN 0 WHEN m.model_name = %s THEN 1 ELSE 2 END,
          m.is_default_chat DESC,
          m.is_bootstrap DESC,
          m.sort_order ASC,
          m.created_at ASC
        LIMIT 1
        """,
        (normalized, normalized, normalized, normalized, normalized),
    )
    if not row:
        raise ProviderNotConfigured(f"model override is not configured: {normalized}")
    if capability not in _capability_json(row.get("capabilities")):
        raise ProviderNotConfigured(f"model override does not support capability {capability}: {normalized}")
    return _resolved_from_row(
        row,
        task_name=task_name,
        capability=capability,
        config_version=get_config_version(conn),
    )


def resolve_model_name_for_task(conn, task_name: str, *, fallback: str | None = None) -> str:
    try:
        return resolve_provider_for_task(conn, task_name=task_name, capability="chat").model_name
    except ForbiddenModelError:
        # A banned route must surface, not be silently downgraded to the default.
        raise
    except Exception:
        return fallback or get_settings().llm_model_name


def resolve_provider_model_for_test(conn, *, provider_id: str, model_id: str | None = None) -> ResolvedProvider:
    if model_id:
        row = fetch_one(
            conn,
            """
            SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE p.provider_id = %s
              AND m.model_id = %s
              AND p.status = 'enabled'
              AND m.status = 'enabled'
            """,
            (provider_id, model_id),
        )
    else:
        row = fetch_one(
            conn,
            """
            SELECT p.*, m.model_id, m.model_alias, m.model_name, m.capabilities, m.model_capacity
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE p.provider_id = %s
              AND p.status = 'enabled'
              AND m.status = 'enabled'
            ORDER BY m.is_default_chat DESC, m.sort_order ASC, m.created_at ASC
            LIMIT 1
            """,
            (provider_id,),
        )
    if not row:
        raise ProviderNotConfigured("provider_test_model_not_found")
    return _resolved_from_row(row, task_name="admin_provider_test", capability="chat", config_version=get_config_version(conn))


def record_llm_call(conn, **fields: Any) -> str:
    readonly = fetch_one(conn, "SELECT audit_readonly FROM llm_config_version WHERE singleton = true")
    if readonly and bool(readonly.get("audit_readonly")):
        raise RuntimeError("llm_call_audit_readonly")
    audit_call_id = str(fields.get("audit_call_id") or f"llma_{uuid.uuid4().hex}")
    logical_call_id = str(fields.get("logical_call_id") or f"llml_{uuid.uuid4().hex}")
    retry_index = int(fields.get("retry_index") or 0)
    execute(
        conn,
        """
        INSERT INTO llm_call_audit (
          audit_call_id, logical_call_id, retry_index, source_kind, source_id, user_id,
          run_id, qc_run_id, task_name, capability, provider_id, provider_name,
          api_base_fingerprint, api_base_raw, model_id, model_alias, model_name,
          config_version, task_routing_version, request_hash, generation_params_json,
          llm_seed_support, status_code, elapsed_ms, prompt_tokens, cached_prompt_tokens, completion_tokens,
          error_kind, error_text, created_at
        )
        VALUES (
          %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s,
          %s, %s, %s, %s::jsonb,
          %s, %s, %s, %s, %s, %s,
          %s, %s, now()
        )
        """,
        (
            audit_call_id,
            logical_call_id,
            retry_index,
            fields.get("source_kind") or "unknown",
            fields.get("source_id") or f"synthetic:{logical_call_id}",
            fields.get("user_id"),
            fields.get("run_id"),
            fields.get("qc_run_id"),
            fields.get("task_name") or "unknown",
            fields.get("capability") or "chat",
            fields.get("provider_id") or "legacy",
            fields.get("provider_name") or "legacy",
            fields.get("api_base_fingerprint") or _fingerprint_api_base(str(fields.get("api_base_raw") or "")),
            _sanitize_api_base(str(fields.get("api_base_raw") or "")) or None,
            fields.get("model_id") or "legacy",
            fields.get("model_alias") or fields.get("model_name") or "legacy",
            fields.get("model_name") or "legacy",
            int(fields.get("config_version") or 0),
            fields.get("task_routing_version"),
            fields.get("request_hash"),
            json.dumps(fields.get("generation_params") or {}, ensure_ascii=False, sort_keys=True),
            fields.get("llm_seed_support") or "not_requested",
            fields.get("status_code"),
            fields.get("elapsed_ms"),
            fields.get("prompt_tokens"),
            fields.get("cached_prompt_tokens"),
            fields.get("completion_tokens"),
            fields.get("error_kind"),
            fields.get("error_text"),
        ),
    )
    return audit_call_id


def record_llm_call_with_policy(conn, *, source_kind: str, original_error: Exception | None = None, **fields: Any) -> str | None:
    try:
        return record_llm_call(conn, source_kind=source_kind, **fields)
    except Exception as exc:
        if source_kind in AUDIT_FATAL_SOURCE_KINDS:
            raise AuditWriteFailed("clinical llm audit write failed", original_error=original_error) from exc
        if source_kind in {"chat_session", "general_run"}:
            logger.exception("best-effort llm audit write failed source_kind=%s source_id=%s", source_kind, fields.get("source_id"))
            _capture_exception(exc)
        else:
            logger.warning(
                "noncritical llm audit write failed source_kind=%s source_id=%s error=%s",
                source_kind,
                fields.get("source_id"),
                exc,
            )
        return None


def set_llm_call_audit_readonly(conn, *, readonly: bool) -> dict[str, Any]:
    execute(
        conn,
        "UPDATE llm_config_version SET audit_readonly = %s, updated_at = now() WHERE singleton = true",
        (readonly,),
    )
    return {"audit_readonly": readonly}


def purge_llm_call_audit_retention(conn) -> dict[str, int]:
    chat_general = fetch_one(
        conn,
        """
        WITH deleted AS (
            DELETE FROM llm_call_audit
            WHERE source_kind IN ('chat_session', 'general_run')
              AND created_at < now() - interval '18 months'
            RETURNING 1
        )
        SELECT count(*) AS c FROM deleted
        """,
    )
    admin_sandbox = fetch_one(
        conn,
        """
        WITH deleted AS (
            DELETE FROM llm_call_audit
            WHERE source_kind IN ('admin_test', 'sandbox', 'unknown', 'document_distillation', 'agent_runtime_run')
              AND created_at < now() - interval '6 months'
            RETURNING 1
        )
        SELECT count(*) AS c FROM deleted
        """,
    )
    return {
        "chat_general_deleted": int((chat_general or {}).get("c") or 0),
        "admin_sandbox_deleted": int((admin_sandbox or {}).get("c") or 0),
    }


def infer_source_context(context: dict[str, Any]) -> dict[str, Any]:
    nested_runtime = context.get("runtime_context")
    if isinstance(nested_runtime, dict):
        merged = {**nested_runtime, **context}
    else:
        merged = context
    run_id = str(merged.get("run_id") or merged.get("review_run_id") or "").strip()
    qc_run_id = str(merged.get("qc_run_id") or "").strip()
    session_id = str(merged.get("session_id") or merged.get("chat_session_id") or "").strip()
    general_run_id = str(merged.get("general_run_id") or "").strip()
    config_version = merged.get("llm_config_version") or merged.get("config_version")
    if qc_run_id:
        return {"source_kind": "qc_run", "source_id": qc_run_id, "qc_run_id": qc_run_id, "run_id": run_id or None, "config_version": config_version}
    if run_id:
        return {"source_kind": "review_run", "source_id": run_id, "run_id": run_id, "config_version": config_version}
    if session_id:
        return {"source_kind": "chat_session", "source_id": session_id}
    if general_run_id:
        return {"source_kind": "general_run", "source_id": general_run_id}
    return {"source_kind": "unknown", "source_id": f"synthetic:{uuid.uuid4().hex}"}


def old_effective_config(settings: Settings, *, task_name: str | None, model_override: str | None = None) -> dict[str, Any]:
    return {
        "model_name": model_override or settings.llm_model_name,
        "api_base": settings.llm_api_base,
        "source": "override" if model_override else "settings",
        "task_name": task_name,
    }


def record_shadow_diff(conn, *, task_name: str | None, capability: str, old: dict[str, Any], new: ResolvedProvider | None, error: Exception | None, source: dict[str, Any]) -> None:
    execute(
        conn,
        """
        INSERT INTO llm_shadow_diff (
          diff_id, source_kind, source_id, task_name, capability, old_model, old_source,
          new_model, new_model_id, old_api_base, new_api_base, match, new_path_error,
          config_version, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        """,
        (
            f"llmsd_{uuid.uuid4().hex}",
            source.get("source_kind"),
            source.get("source_id"),
            task_name or "unknown",
            capability,
            old.get("model_name"),
            old.get("source"),
            new.model_name if new else None,
            new.model_id if new else None,
            old.get("api_base"),
            new.api_base if new else None,
            bool(new and old.get("model_name") == new.model_name and old.get("api_base") == new.api_base),
            type(error).__name__ if error else None,
            new.config_version if new else None,
        ),
    )


def phase0_status(conn) -> dict[str, Any]:
    missing: list[str] = []
    for table_name in (
        "llm_call_audit",
        "llm_provider",
        "llm_model_registry",
        "llm_config_version",
        "llm_config_snapshot",
    ):
        row = fetch_one(conn, "SELECT to_regclass(%s) AS name", (table_name,))
        if not row or not row.get("name"):
            missing.append(table_name)
    try:
        key_ok = get_key_manager().round_trip_ok()
    except Exception as exc:  # noqa: BLE001
        key_ok = False
        missing.append(f"settings_key:{type(exc).__name__}")
    payload = {
        "phase0_startup_check_passed": key_ok and not missing,
        "phase0_runtime_check_passed": key_ok and not missing,
        "missing_items": missing,
    }
    payload.update(key_status_payload())
    return payload


def list_registry(conn) -> dict[str, Any]:
    forced_row = fetch_one(conn, "SELECT registry_forced_disabled FROM llm_config_version WHERE singleton = true")
    settings = get_settings()
    models = fetch_all(conn, "SELECT model_id, provider_id, model_alias, model_name, display_name, capabilities, model_capacity, status, is_default_chat, is_bootstrap, sort_order, created_at, updated_at FROM llm_model_registry ORDER BY sort_order, model_alias")
    qualification_candidates = fetch_all(
        conn,
        """
        SELECT DISTINCT model_id
        FROM llm_capability_health
        WHERE gate_phase = 'manual'
          AND case_results @> '[{"suite":"general_authoring_v1"}]'::jsonb
        """,
    )
    from app.services.general_authoring_session_service import authoring_model_is_qualified

    authoring_qualified_model_ids = [
        str(row.get("model_id") or "")
        for row in qualification_candidates
        if row.get("model_id") and authoring_model_is_qualified(conn, str(row["model_id"]))
    ]
    return {
        "global_config_version": get_config_version(conn),
        "model_registry_enabled": settings.model_registry_enabled,
        "effective_model_registry_mode": effective_model_registry_mode(conn, settings),
        "registry_forced_disabled": bool(forced_row and forced_row.get("registry_forced_disabled")),
        "providers": fetch_all(conn, "SELECT provider_id, provider_name, display_name, provider_type, api_base, api_key_kid, status, is_bootstrap, created_at, updated_at FROM llm_provider ORDER BY provider_name"),
        "models": models,
        "authoring_qualified_model_ids": authoring_qualified_model_ids,
        "task_routing": fetch_all(conn, "SELECT task_name, capability, model_id, description, is_bootstrap, created_at, updated_at FROM llm_task_routing ORDER BY task_name"),
        "model_health": fetch_all(
            conn,
            """
            SELECT DISTINCT ON (model_id)
              model_id, provider_id, passed, gate_phase, case_results, created_at
            FROM llm_capability_health
            ORDER BY model_id, created_at DESC
            """,
        ),
    }


def create_provider(conn, *, provider_name: str, display_name: str, api_base: str, api_key: str, updated_by: str | None = None) -> dict[str, Any]:
    if not provider_name.strip() or not api_base.strip() or not api_key:
        raise ValueError("provider_required_fields_missing")
    assert_api_base_allowed(api_base, where="create_provider")
    key_manager = get_key_manager()
    provider_id = f"llmp_{uuid.uuid4().hex}"
    execute(
        conn,
        """
        INSERT INTO llm_provider (
          provider_id, provider_name, display_name, provider_type, api_base,
          api_key_cipher, api_key_kid, status, is_bootstrap, created_at, updated_at
        )
        VALUES (%s, %s, %s, 'openai_compatible', %s, %s, %s, 'enabled', false, now(), now())
        """,
        (
            provider_id,
            provider_name.strip(),
            display_name.strip() or provider_name.strip(),
            api_base.strip(),
            key_manager.encrypt(api_key),
            key_manager.current_kid,
        ),
    )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"provider_id": provider_id, "global_config_version": version, **key_status_payload()}


def _discover_openai_compatible_models(*, api_base: str, api_key: str) -> tuple[list[str], bool]:
    headers = {"Accept": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            with client.stream("GET", f"{api_base.rstrip('/')}/models", headers=headers) as response:
                if response.status_code in {401, 403}:
                    raise ValueError("provider_credentials_rejected")
                if response.status_code == 404:
                    return [], False
                if response.status_code >= 400:
                    raise ValueError("provider_discovery_failed")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > PROVIDER_DISCOVERY_RESPONSE_LIMIT_BYTES:
                        raise ValueError("provider_discovery_response_too_large")
    except httpx.TimeoutException as exc:
        raise ValueError("provider_discovery_timeout") from exc
    except httpx.HTTPError as exc:
        raise ValueError("provider_discovery_unreachable") from exc

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("provider_discovery_invalid_response") from exc
    raw_models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        raise ValueError("provider_discovery_invalid_response")
    model_names = _ordered_unique([
        str(item.get("id") or "").strip()
        for item in raw_models
        if isinstance(item, dict)
    ])
    return model_names[:PROVIDER_DISCOVERY_MODEL_LIMIT], len(model_names) > PROVIDER_DISCOVERY_MODEL_LIMIT


def connect_provider_and_discover(
    conn,
    *,
    display_name: str,
    api_base: str,
    api_key: str = "",
    updated_by: str | None = None,
) -> dict[str, Any]:
    """Connect one OpenAI-compatible service and persist its discovered models atomically."""
    clean_api_base = _validated_provider_api_base(api_base)
    discovery_warning: str | None = None
    try:
        discovered_names, truncated = _discover_openai_compatible_models(
            api_base=clean_api_base,
            api_key=api_key,
        )
    except ValueError as exc:
        code = str(exc)
        if code not in PROVIDER_DISCOVERY_MANUAL_FALLBACK_ERRORS:
            raise
        # Many private OpenAI-compatible gateways support chat completions but
        # intentionally omit /models. Preserve a manual-registration path while
        # still surfacing why automatic discovery was unavailable.
        discovered_names, truncated = [], False
        discovery_warning = code

    allowed_names: list[str] = []
    forbidden_names: list[str] = []
    ignored_non_chat_names: list[str] = []
    for model_name in discovered_names:
        if _is_likely_non_chat_model(model_name):
            ignored_non_chat_names.append(model_name)
            continue
        try:
            assert_model_allowed(model_name, where="connect_provider_and_discover(discovered_model)")
        except ForbiddenModelError:
            forbidden_names.append(model_name)
            continue
        allowed_names.append(model_name)

    provider_id = f"llmp_{uuid.uuid4().hex}"
    provider_name = f"provider_{uuid.uuid4().hex[:12]}"
    key_manager = get_key_manager()
    execute(
        conn,
        """
        INSERT INTO llm_provider (
          provider_id, provider_name, display_name, provider_type, api_base,
          api_key_cipher, api_key_kid, status, is_bootstrap, created_at, updated_at
        )
        VALUES (%s, %s, %s, 'openai_compatible', %s, %s, %s, 'enabled', false, now(), now())
        """,
        (
            provider_id,
            provider_name,
            display_name.strip() or "自定义模型服务",
            clean_api_base,
            key_manager.encrypt(api_key),
            key_manager.current_kid,
        ),
    )

    existing_aliases = {
        str(row.get("model_alias") or "")
        for row in fetch_all(conn, "SELECT model_alias FROM llm_model_registry")
    }
    next_sort_row = fetch_one(conn, "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_sort_order FROM llm_model_registry")
    next_sort_order = int((next_sort_row or {}).get("next_sort_order") or 0)
    created_models: list[dict[str, str]] = []
    for index, model_name in enumerate(allowed_names):
        base_alias = _alias_from_model_name(model_name)
        alias = base_alias
        suffix = 2
        while alias in existing_aliases:
            suffix_text = f"-{suffix}"
            alias = f"{base_alias[:128 - len(suffix_text)]}{suffix_text}"
            suffix += 1
        existing_aliases.add(alias)
        model_id = f"llmm_{uuid.uuid4().hex}"
        execute(
            conn,
            """
            INSERT INTO llm_model_registry (
              model_id, provider_id, model_alias, model_name, display_name, capabilities,
              status, is_default_chat, is_bootstrap, sort_order, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'enabled', false, false, %s, now(), now())
            """,
            (
                model_id,
                provider_id,
                alias,
                model_name,
                model_name,
                json.dumps(["chat"]),
                next_sort_order + index,
            ),
        )
        created_models.append({"model_id": model_id, "model_name": model_name, "model_alias": alias})

    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {
        "provider_id": provider_id,
        "discovered_models": created_models,
        "discovered_model_count": len(created_models),
        "forbidden_model_count": len(forbidden_names),
        "ignored_non_chat_model_count": len(ignored_non_chat_names),
        "manual_model_required": not created_models,
        "discovery_warning": discovery_warning,
        "truncated": truncated,
        "global_config_version": version,
        **key_status_payload(),
    }


def update_provider(conn, provider_id: str, *, display_name: str | None = None, api_base: str | None = None, api_key: str | None = None, status: str | None = None) -> dict[str, Any]:
    current = fetch_one(conn, "SELECT * FROM llm_provider WHERE provider_id = %s", (provider_id,))
    if not current:
        raise ValueError("provider_not_found")
    if status and status not in STATUSES:
        raise ValueError("provider_status_invalid")
    if api_base is not None:
        api_base = _validated_provider_api_base(api_base)
    key_manager = get_key_manager()
    execute(
        conn,
        """
        UPDATE llm_provider
        SET display_name = COALESCE(%s, display_name),
            api_base = COALESCE(%s, api_base),
            api_key_cipher = COALESCE(%s, api_key_cipher),
            api_key_kid = COALESCE(%s, api_key_kid),
            status = COALESCE(%s, status),
            updated_at = now()
        WHERE provider_id = %s
        """,
        (
            display_name,
            api_base,
            key_manager.encrypt(api_key) if api_key else None,
            key_manager.current_kid if api_key else None,
            status,
            provider_id,
        ),
    )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"provider_id": provider_id, "global_config_version": version, **key_status_payload()}


def create_model(conn, *, provider_id: str, model_alias: str, model_name: str, display_name: str | None, capabilities: list[str] | None, is_default_chat: bool = False, sort_order: int = 0, model_capacity: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.services.runtime_limits import validate_capacity
    model_capacity = validate_capacity(model_capacity)
    from app.services.packet_tokenizer_assets import validate_capacity_asset
    validate_capacity_asset(model_capacity)
    alias = _validate_alias(model_alias)
    assert_model_allowed(alias, model_name, display_name, where="create_model")
    provider = fetch_one(conn, "SELECT provider_id, api_base FROM llm_provider WHERE provider_id = %s AND status != 'archived'", (provider_id,))
    if not provider:
        raise ValueError("provider_not_found")
    # A cleanly-named model must not be mounted on a legacy banned provider;
    # otherwise the config looks valid and only fails at resolution time.
    assert_api_base_allowed(provider.get("api_base"), where="create_model(provider)")
    caps = [item for item in (capabilities or ["chat", "reasoning"]) if item in CAPABILITIES] or ["chat"]
    model_id = f"llmm_{uuid.uuid4().hex}"
    if is_default_chat:
        execute(conn, "UPDATE llm_model_registry SET is_default_chat = false WHERE is_default_chat = true")
    execute(
        conn,
        """
        INSERT INTO llm_model_registry (
          model_id, provider_id, model_alias, model_name, display_name, capabilities, model_capacity,
          status, is_default_chat, is_bootstrap, sort_order, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, 'enabled', %s, false, %s, now(), now())
        """,
        (model_id, provider_id, alias, model_name.strip(), display_name or model_name.strip(), json.dumps(caps), json.dumps(model_capacity) if model_capacity is not None else None, is_default_chat, sort_order),
    )
    if is_default_chat:
        ensure_exactly_one_active_default(conn)
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"model_id": model_id, "global_config_version": version}


def update_model(conn, model_id: str, **fields: Any) -> dict[str, Any]:
    model = fetch_one(conn, "SELECT * FROM llm_model_registry WHERE model_id = %s", (model_id,))
    if not model:
        raise ValueError("model_not_found")
    status = fields.get("status")
    if status and status not in STATUSES:
        raise ValueError("model_status_invalid")
    if "model_alias" in fields and fields["model_alias"] is not None:
        fields["model_alias"] = _validate_alias(str(fields["model_alias"]))
    # Validate the merged row, not just the submitted fields: a legacy banned
    # row must not stay usable just because this call did not restate its name.
    assert_model_allowed(
        *(
            fields[key] if fields.get(key) is not None else model.get(key)
            for key in ("model_alias", "model_name", "display_name")
        ),
        where="update_model",
    )
    caps = fields.get("capabilities")
    from app.services.runtime_limits import validate_capacity
    capacity = validate_capacity(fields.get("model_capacity"))
    from app.services.packet_tokenizer_assets import validate_capacity_asset
    validate_capacity_asset(capacity)
    execute(
        conn,
        """
        UPDATE llm_model_registry
        SET model_alias = COALESCE(%s, model_alias),
            model_name = COALESCE(%s, model_name),
            display_name = COALESCE(%s, display_name),
            capabilities = COALESCE(%s::jsonb, capabilities),
            model_capacity = CASE WHEN %s THEN %s::jsonb ELSE model_capacity END,
            status = COALESCE(%s, status),
            sort_order = COALESCE(%s, sort_order),
            updated_at = now()
        WHERE model_id = %s
        """,
        (
            fields.get("model_alias"),
            fields.get("model_name"),
            fields.get("display_name"),
            json.dumps(caps) if caps is not None else None,
            "model_capacity" in fields,
            json.dumps(capacity) if capacity is not None else None,
            status,
            fields.get("sort_order"),
            model_id,
        ),
    )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"model_id": model_id, "global_config_version": version}


def _sync_bootstrap_task_routes_without_version(conn, model_id: str) -> int:
    row = fetch_one(
        conn,
        """
        WITH updated AS (
            UPDATE llm_task_routing
            SET model_id = %s,
                updated_at = now()
            WHERE is_bootstrap = true
              AND model_id != %s
            RETURNING 1
        )
        SELECT count(*) AS c FROM updated
        """,
        (model_id, model_id),
    )
    return int((row or {}).get("c") or 0)


def promote_default_model(conn, model_id: str) -> dict[str, Any]:
    return promote_default_model_and_sync_bootstrap_routes(conn, model_id)


def promote_default_model_and_sync_bootstrap_routes(conn, model_id: str) -> dict[str, Any]:
    try:
        _promote_default_model_without_version(conn, model_id)
    except ValueError as exc:
        if str(exc) == "fallback_default_model_not_active":
            raise ValueError("model_not_active") from exc
        raise
    route_count = _sync_bootstrap_task_routes_without_version(conn, model_id)
    ensure_exactly_one_active_default(conn)
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {
        "model_id": model_id,
        "bootstrap_task_routes_synced": route_count,
        "global_config_version": version,
    }


def _promote_default_model_without_version(conn, model_id: str, *, excluded_provider_id: str | None = None, excluded_model_id: str | None = None) -> None:
    model = fetch_one(
        conn,
        """
        SELECT m.model_id, m.provider_id
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_id = %s AND m.status = 'enabled' AND p.status = 'enabled'
        """,
        (model_id,),
    )
    if not model:
        raise ValueError("fallback_default_model_not_active")
    _assert_registry_model_allowed(conn, model_id, where="promote_default_model")
    if excluded_provider_id and str(model.get("provider_id")) == excluded_provider_id:
        raise ValueError("fallback_default_model_same_provider")
    if excluded_model_id and str(model.get("model_id")) == excluded_model_id:
        raise ValueError("fallback_default_model_same_model")
    execute(conn, "UPDATE llm_model_registry SET is_default_chat = false WHERE is_default_chat = true")
    execute(conn, "UPDATE llm_model_registry SET is_default_chat = true, updated_at = now() WHERE model_id = %s", (model_id,))


def set_provider_status(conn, provider_id: str, *, status: str, fallback_default_model_id: str | None = None) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError("provider_status_invalid")
    provider = fetch_one(conn, "SELECT provider_id, api_base FROM llm_provider WHERE provider_id = %s", (provider_id,))
    if not provider:
        raise ValueError("provider_not_found")
    if status == "enabled":
        assert_api_base_allowed(provider.get("api_base"), where="set_provider_status(enabled)")
    affects_default = fetch_one(
        conn,
        """
        SELECT m.model_id
        FROM llm_model_registry m
        WHERE m.provider_id = %s AND m.is_default_chat = true AND m.status = 'enabled'
        LIMIT 1
        """,
        (provider_id,),
    )
    if status in {"disabled", "archived"} and affects_default:
        if not fallback_default_model_id:
            raise ValueError("must_specify_fallback_default")
        _promote_default_model_without_version(conn, fallback_default_model_id, excluded_provider_id=provider_id)
    execute(conn, "UPDATE llm_provider SET status = %s, updated_at = now() WHERE provider_id = %s", (status, provider_id))
    ensure_exactly_one_active_default(conn)
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"provider_id": provider_id, "status": status, "global_config_version": version}


def set_model_status(conn, model_id: str, *, status: str, fallback_default_model_id: str | None = None) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError("model_status_invalid")
    model = fetch_one(conn, "SELECT model_id, is_default_chat FROM llm_model_registry WHERE model_id = %s", (model_id,))
    if not model:
        raise ValueError("model_not_found")
    if status == "enabled":
        _assert_registry_model_allowed(conn, model_id, where="set_model_status(enabled)")
    if status in {"disabled", "archived"} and bool(model.get("is_default_chat")):
        if not fallback_default_model_id:
            raise ValueError("must_specify_fallback_default")
        _promote_default_model_without_version(conn, fallback_default_model_id, excluded_model_id=model_id)
    execute(conn, "UPDATE llm_model_registry SET status = %s, updated_at = now() WHERE model_id = %s", (status, model_id))
    ensure_exactly_one_active_default(conn)
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"model_id": model_id, "status": status, "global_config_version": version}


def seed_task_route_if_missing(conn, *, task_name: str, model_id: str,
                               capability: str = "chat", description: str | None = None) -> bool:
    """Provision a default without replacing an explicit (even concurrent) route."""
    if capability not in CAPABILITIES:
        raise ValueError("capability_invalid")
    _require_active_model(conn, model_id, capability=capability, where=f"seed_task_route(task={task_name!r})")
    if task_name == GENERAL_CAPABILITY_AUTHORING_ROUTE:
        _require_authoring_model_qualified(conn, model_id)
    inserted = fetch_one(conn, """
        INSERT INTO llm_task_routing
            (task_name, capability, model_id, description, is_bootstrap, created_at, updated_at)
        VALUES (%s, %s, %s, %s, false, now(), now())
        ON CONFLICT (task_name) DO NOTHING
        RETURNING task_name
        """, (task_name, capability, model_id, description))
    if not inserted:
        return False
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return True


def upsert_task_route(conn, *, task_name: str, model_id: str, capability: str = "chat", description: str | None = None) -> dict[str, Any]:
    if capability not in CAPABILITIES:
        raise ValueError("capability_invalid")
    _require_active_model(
        conn,
        model_id,
        capability=capability,
        where=f"upsert_task_route(task={task_name!r})",
    )
    if task_name == GENERAL_CAPABILITY_AUTHORING_ROUTE:
        _require_authoring_model_qualified(conn, model_id)
    _upsert_task_route_without_version(
        conn,
        task_name=task_name,
        model_id=model_id,
        capability=capability,
        description=description,
    )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"task_name": task_name, "global_config_version": version}


def set_task_routes(conn, routes: list[dict[str, Any]]) -> dict[str, Any]:
    if not routes:
        raise ValueError("task_routes_required")
    task_names = [str(route.get("task_name") or "").strip() for route in routes]
    if not all(task_names) or len(task_names) != len(set(task_names)):
        raise ValueError("task_routes_duplicate_or_empty")
    for route, task_name in zip(routes, task_names):
        capability = str(route.get("capability") or "chat")
        if capability not in CAPABILITIES:
            raise ValueError("capability_invalid")
        _require_active_model(
            conn,
            str(route.get("model_id") or ""),
            capability=capability,
            where=f"set_task_routes(task={task_name!r})",
        )
        if task_name == GENERAL_CAPABILITY_AUTHORING_ROUTE:
            _require_authoring_model_qualified(conn, str(route.get("model_id") or ""))
    for route, task_name in zip(routes, task_names):
        _upsert_task_route_without_version(
            conn,
            task_name=task_name,
            model_id=str(route.get("model_id") or ""),
            capability=str(route.get("capability") or "chat"),
            description=route.get("description"),
        )
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {"task_names": task_names, "updated_count": len(task_names), "global_config_version": version}


def _require_active_model(conn, model_id: str, *, capability: str = "chat", where: str) -> None:
    row = fetch_one(
        conn,
        """
        SELECT m.model_id, m.capabilities
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_id = %s AND m.status = 'enabled' AND p.status = 'enabled'
        """,
        (model_id,),
    )
    if not row:
        raise ValueError("model_not_active")
    if capability not in _capability_json(row.get("capabilities")):
        raise ValueError("model_capability_not_supported")
    _assert_registry_model_allowed(conn, model_id, where=where)


def _require_authoring_model_qualified(conn, model_id: str) -> None:
    from app.services.authoring_model_governance import authoring_model_is_qualified

    if not authoring_model_is_qualified(conn, model_id):
        raise ValueError("authoring_model_unqualified")


def _upsert_task_route_without_version(
    conn,
    *,
    task_name: str,
    model_id: str,
    capability: str = "chat",
    description: str | None = None,
) -> None:
    execute(
        conn,
        """
        INSERT INTO llm_task_routing (task_name, capability, model_id, description, is_bootstrap, created_at, updated_at)
        VALUES (%s, %s, %s, %s, false, now(), now())
        ON CONFLICT (task_name) DO UPDATE
        SET capability = EXCLUDED.capability,
            model_id = EXCLUDED.model_id,
            description = EXCLUDED.description,
            is_bootstrap = false,
            updated_at = now()
        """,
        (task_name, capability, model_id, description),
    )


def _current_scenario_assignments(conn) -> dict[str, str]:
    default_row = fetch_one(
        conn,
        "SELECT model_id FROM llm_model_registry WHERE is_default_chat = true ORDER BY updated_at DESC LIMIT 1",
    )
    daily_model_id = str((default_row or {}).get("model_id") or "")
    route_rows = fetch_all(
        conn,
        """
        SELECT task_name, model_id
        FROM llm_task_routing
        WHERE task_name IN (%s, %s)
        """,
        (DOCUMENT_DISTILLATION_ROUTE, GENERAL_CAPABILITY_AUTHORING_ROUTE),
    )
    routes = {str(row.get("task_name") or ""): str(row.get("model_id") or "") for row in route_rows}
    return {
        "daily_chat_model_id": daily_model_id,
        "document_model_id": routes.get(DOCUMENT_DISTILLATION_ROUTE) or daily_model_id,
        "authoring_model_id": routes.get(GENERAL_CAPABILITY_AUTHORING_ROUTE) or daily_model_id,
    }


def set_scenario_assignments(
    conn,
    *,
    daily_chat_model_id: str,
    document_model_id: str,
    authoring_model_id: str,
) -> dict[str, Any]:
    assignments = {
        "daily_chat_model_id": daily_chat_model_id,
        "document_model_id": document_model_id,
        "authoring_model_id": authoring_model_id,
    }
    current = _current_scenario_assignments(conn)
    changed_fields = [field_name for field_name, model_id in assignments.items() if current.get(field_name) != model_id]
    for field_name, model_id in assignments.items():
        if field_name not in changed_fields:
            _assert_registry_model_allowed(conn, model_id, where=f"set_scenario_assignments({field_name}, unchanged)")
    if not changed_fields:
        return {**assignments, "changed_fields": [], "global_config_version": get_config_version(conn)}

    for field_name in changed_fields:
        model_id = assignments[field_name]
        _require_active_model(conn, model_id, where=f"set_scenario_assignments({field_name})")
    if "authoring_model_id" in changed_fields:
        _require_authoring_model_qualified(conn, authoring_model_id)

    daily_changed = "daily_chat_model_id" in changed_fields
    if daily_changed:
        _promote_default_model_without_version(conn, daily_chat_model_id)
        _sync_bootstrap_task_routes_without_version(conn, daily_chat_model_id)
    if daily_changed or "document_model_id" in changed_fields:
        _upsert_task_route_without_version(
            conn,
            task_name=DOCUMENT_DISTILLATION_ROUTE,
            model_id=document_model_id,
            description="文档整理与提取",
        )
    if daily_changed or "authoring_model_id" in changed_fields:
        _upsert_task_route_without_version(
            conn,
            task_name=GENERAL_CAPABILITY_AUTHORING_ROUTE,
            model_id=authoring_model_id,
            description="智能能力制作",
        )
    ensure_exactly_one_active_default(conn)
    version = _bump_config_version(conn)
    _after_config_write(conn, version)
    return {**assignments, "changed_fields": changed_fields, "global_config_version": version}
