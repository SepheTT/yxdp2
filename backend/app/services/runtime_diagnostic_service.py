"""Read-only runtime diagnostics for platform admins.

This module intentionally projects run tables through a strict allowlist. It
does not return raw request/result/trace JSON, event free text, OCR payloads, or
original file names.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one
from app.llm.model_router import default_task_model_map
from app.services.offline_report_reader import redact

RUN_DIAGNOSTIC_SCHEMA_VERSION = "run-diagnostic-report/v1"
_GENERAL_ADAPTER_KINDS = {"general_json_skill", "general_file_skill"}
_REVIEW_ADAPTER_KINDS = {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}
_RUN_IN_PROGRESS_STATUSES = {
    "accepted",
    "cancel_requested",
    "enqueueing",
    "pending",
    "processing",
    "queued",
    "running",
}

_PHI_VALUE_PATTERNS = (
    re.compile(r"ZY\d{6,}", re.IGNORECASE),
    re.compile(r"\b\d{15,18}[Xx]?\b"),
    re.compile(r"\b1[3-9]\d{9}\b"),
    re.compile(r"(?i)(住院号|病案号|身份证号|手机号|患者|病人|姓名)\s*[:：]?\s*[^\s,，;；。]+"),
    re.compile(r"(张三|李四|王五|赵六)"),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return default


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _text(value: Any, *, max_len: int = 300) -> str:
    text = str(value or "")
    for pattern in _PHI_VALUE_PATTERNS:
        text = pattern.sub("***redacted***", text)
    text = str(redact(text))
    return text[:max_len]


def _bool_present(value: Any) -> bool:
    return bool(str(value or "").strip())


def _safe_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _mask_url(value: Any) -> str:
    text = str(value or "").strip()
    return re.sub(r"://([^:/@]+):([^@]*)@", r"://\1:***@", text)


def _secret_configured(*names: str) -> dict[str, bool]:
    return {"configured": any((os.environ.get(name) or "").strip() for name in names)}


def _safe_event(row: Mapping[str, Any], *, run_kind: str) -> dict[str, Any]:
    """Project event rows without returning detail/payload_json free text."""
    return {
        "run_kind": run_kind,
        "seq": int(row.get("seq") or 0),
        "event_type": row.get("event_type"),
        "status": row.get("status"),
        "label": row.get("label") or "",
        "created_at": _jsonable(row.get("created_at")),
        "free_text_omitted": _bool_present(row.get("detail")) or _bool_present(row.get("payload_json")),
    }


def _safe_error_json(raw: Any) -> dict[str, Any]:
    parsed = _json_loads(raw, None)
    if not isinstance(parsed, Mapping):
        return {"present": _bool_present(raw)}
    summary: dict[str, Any] = {"present": True}
    for key in ("code", "category", "error", "type", "stage"):
        if parsed.get(key) not in (None, ""):
            summary[key] = _text(parsed.get(key), max_len=120)
    message = parsed.get("message") or parsed.get("detail") or parsed.get("reason")
    if message not in (None, ""):
        summary["message"] = _text(message, max_len=240)
    return summary


def _safe_text_error(raw: Any) -> dict[str, Any]:
    return {
        "present": _bool_present(raw),
        "raw_omitted": _bool_present(raw),
        "length": len(str(raw or "")),
    }


def _artifact_summary_from_json(raw: Any) -> dict[str, Any]:
    parsed = _json_loads(raw, None)
    if parsed is None:
        return {"present": False, "count": 0, "items": []}
    items: list[Any]
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, Mapping):
        maybe_items = parsed.get("items") or parsed.get("artifacts")
        items = maybe_items if isinstance(maybe_items, list) else [parsed]
    else:
        return {"present": True, "count": 0, "items": [], "raw_unavailable": True}
    projected = []
    for item in items[:20]:
        if not isinstance(item, Mapping):
            projected.append({"kind": "unknown"})
            continue
        path = str(item.get("path") or item.get("artifact_path") or item.get("name") or "")
        projected.append(
            {
                "kind": item.get("kind") or item.get("type") or "artifact",
                "path": _text(path, max_len=200) if path.startswith("/output/") else "",
                "status": item.get("status") or ("present" if item else "unknown"),
                "size_bytes": item.get("size_bytes"),
            }
        )
    return {"present": True, "count": len(items), "items": projected}


def _analysis_result_summary(raw: Any) -> dict[str, Any]:
    parsed = _json_loads(raw, None)
    if parsed is None:
        return {"present": False}
    summary: dict[str, Any] = {"present": True, "raw_omitted": True}
    if isinstance(parsed, Mapping):
        for key in ("schema_version", "result_schema_version", "final_outcome", "overall_risk_level"):
            value = parsed.get(key)
            if isinstance(value, (str, int, float, bool)) and str(value).strip():
                summary[key] = _text(value, max_len=80)
        for key in ("findings", "items", "sections", "artifacts", "errors", "warnings"):
            value = parsed.get(key)
            if isinstance(value, list):
                summary[f"{key}_count"] = len(value)
            elif isinstance(value, Mapping):
                summary[f"{key}_key_count"] = len(value)
    elif isinstance(parsed, list):
        summary["item_count"] = len(parsed)
    else:
        summary["scalar_type"] = type(parsed).__name__
    return summary


def _effective_runtime_config_summary() -> dict[str, Any]:
    """Static environment-level config explanation, not a per-run resolver."""
    cfg = get_settings()
    task_defaults = default_task_model_map()
    distinct_task_models = sorted(set(task_defaults.values()))
    registry_mode = getattr(cfg, "model_registry_enabled", "false")
    if registry_mode == "true":
        llm_summary = (
            "MODEL_REGISTRY_ENABLED=true：任务模型以 DB registry 解析为准；"
            f"fallback={cfg.llm_model_name}"
        )
    else:
        task_model_text = "/".join(distinct_task_models) or "unknown"
        if bool(getattr(cfg, "llm_force_default_model_for_tasks", False)):
            llm_summary = (
                f"MODEL_REGISTRY_ENABLED={registry_mode}：运行路由未由 registry 接管，"
                "但 LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true，"
                f"legacy 任务路由强制使用 LLM_MODEL_NAME={cfg.llm_model_name}；"
                "不会使用 model_router 硬编码任务默认模型"
            )
        else:
            llm_summary = (
                f"MODEL_REGISTRY_ENABLED={registry_mode}：运行路由未由 registry 接管，"
                f"model_router 硬编码任务默认模型为 {task_model_text}；"
                f"未命中任务默认/覆盖时回退 LLM_MODEL_NAME={cfg.llm_model_name}"
            )
    if cfg.llm_mock_mode:
        llm_summary = "LLM_MOCK_MODE=true：不会调用真实模型。" + llm_summary

    adapter_max_raw = os.environ.get("VLLM_MAX_PAGES")
    adapter_max = _safe_int(adapter_max_raw, None)
    backend_max = getattr(cfg, "vlm_ocr_max_pages", 240)
    ocr_backend = (os.environ.get("OCR_BACKEND") or "").strip()
    if adapter_max is None:
        ocr_status = "adapter_env_unavailable"
        ocr_summary = (
            f"backend VLM_OCR_MAX_PAGES={backend_max}；backend 容器未直接看到 "
            "VLLM_MAX_PAGES，需以 verify 注入或 ocr-adapter /ready 为准。"
        )
        truncation_risk = False
    else:
        truncation_risk = backend_max > adapter_max
        ocr_status = "backend_above_adapter" if truncation_risk else "consistent"
        ocr_summary = (
            f"backend VLM_OCR_MAX_PAGES={backend_max}, adapter VLLM_MAX_PAGES={adapter_max}"
            f"{'，存在长文档被 adapter 截断风险' if truncation_risk else '，页数上限一致'}"
        )

    return {
        "llm_route": {
            "effective_mode": "registry" if registry_mode == "true" else "legacy",
            "model_registry_enabled": registry_mode,
            "mock_mode": bool(cfg.llm_mock_mode),
            "default_model": cfg.llm_model_name,
            "task_default_models": {
                "distinct_models": distinct_task_models,
                "task_count": len(task_defaults),
                "source": "app/llm/model_router.py _DEFAULT_TASK_MODELS",
            },
            "task_model_overrides_configured": bool(getattr(cfg, "llm_task_model_overrides", {})),
            "force_default_model_for_tasks": bool(getattr(cfg, "llm_force_default_model_for_tasks", False)),
            "api_base": _mask_url(getattr(cfg, "llm_api_base", "")),
            "api_key": {"configured": bool(getattr(cfg, "llm_api_key", ""))},
            "summary": llm_summary,
        },
        "ocr": {
            "status": ocr_status,
            "pdf_parse_engine_default": getattr(cfg, "pdf_parse_engine_default", None),
            "vlm_ocr_enabled": bool(getattr(cfg, "vlm_ocr_enabled", False)),
            "vlm_ocr_api_base": _mask_url(getattr(cfg, "vlm_ocr_api_base", "")),
            "backend_vlm_ocr_max_pages": backend_max,
            "adapter_vllm_max_pages": adapter_max,
            "ocr_backend": ocr_backend or None,
            "truncation_risk": truncation_risk,
            "internal_token": _secret_configured("VLM_OCR_INTERNAL_TOKEN"),
            "summary": ocr_summary,
        },
        "embedding": {
            "provider": "configured" if getattr(cfg, "embedding_api_base", "") else "missing",
            "model": getattr(cfg, "embedding_model_name", None),
            "api_base": _mask_url(getattr(cfg, "embedding_api_base", "")),
            "api_key": {"configured": bool(getattr(cfg, "embedding_api_key", ""))},
            "dim": getattr(cfg, "embedding_dim", None),
            "vector_backend": getattr(cfg, "vector_backend", None),
            "qdrant_url": _mask_url(getattr(cfg, "qdrant_url", "")),
            "qdrant_collection": getattr(cfg, "qdrant_collection", None),
        },
    }


def _fetch_external_run(conn: Any, run_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT r.external_run_id, r.tenant_id, t.tenant_name,
               r.exposure_id, r.external_skill_id, e.adapter_kind,
               e.skill_id, s.skill_code, s.skill_name,
               e.skill_version_id, sv.version_label,
               r.mode, r.status, r.idempotency_key,
               r.request_json, r.error_json,
               r.worker_id, r.worker_claimed_at, r.worker_heartbeat_at,
               r.worker_attempts, r.cancel_requested_at, r.cancel_reason,
               r.created_at, r.started_at, r.completed_at
          FROM external_skill_runs r
          LEFT JOIN external_tenants t ON t.tenant_id = r.tenant_id
          LEFT JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
          LEFT JOIN skills s ON s.skill_id = e.skill_id
          LEFT JOIN skill_versions sv ON sv.skill_version_id = e.skill_version_id
         WHERE r.external_run_id = %s
        """,
        (run_id,),
    )


def _fetch_general_by_external(conn: Any, external_run_id: str) -> dict[str, Any] | None:
    return fetch_one(conn, _GENERAL_RUN_SQL + " WHERE gr.external_run_id = %s", (external_run_id,))


def _fetch_general_by_run_id(conn: Any, run_id: str) -> dict[str, Any] | None:
    return fetch_one(conn, _GENERAL_RUN_SQL + " WHERE gr.run_id = %s", (run_id,))


def _fetch_review_by_external(conn: Any, external_run_id: str) -> dict[str, Any] | None:
    return fetch_one(conn, _REVIEW_RUN_SQL + " WHERE rr.external_run_id = %s", (external_run_id,))


def _fetch_review_by_run_id(conn: Any, run_id: str) -> dict[str, Any] | None:
    return fetch_one(conn, _REVIEW_RUN_SQL + " WHERE rr.run_id = %s", (run_id,))


_GENERAL_RUN_SQL = """
        SELECT gr.run_id, gr.external_run_id, gr.runtime_origin,
               gr.skill_id, s.skill_code, s.skill_name,
               gr.skill_version_id, sv.version_label,
               gr.status, gr.error_text, gr.error_stage,
               gr.runtime_mode, gr.execution_protocol,
               gr.output_file_id, gr.output_file_size_bytes,
               gr.output_file_content_type, gr.output_file_sha256,
               gr.output_artifacts_json,
               gr.created_at, gr.started_at, gr.ended_at,
               gr.enqueued_at, gr.cancel_requested_at, gr.duration_ms
          FROM general_runs gr
          LEFT JOIN skills s ON s.skill_id = gr.skill_id
          LEFT JOIN skill_versions sv ON sv.skill_version_id = gr.skill_version_id
"""

_REVIEW_RUN_SQL = """
        SELECT rr.run_id, rr.external_run_id, rr.runtime_origin,
               rr.primary_skill_id AS skill_id, s.skill_code, s.skill_name,
               rr.status, rr.final_outcome, rr.result_schema_version,
               rr.derived_views_status, rr.overall_risk_level,
               rr.analysis_result_json,
               rr.error_text, rr.created_at, rr.started_at, rr.enqueued_at,
               rr.ended_at, rr.cancel_requested_at, rr.duration_ms
          FROM review_runs rr
          LEFT JOIN skills s ON s.skill_id = rr.primary_skill_id
"""


def _load_general_events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT seq, event_type, status, label, detail, payload_json, created_at
          FROM general_run_events
         WHERE run_id = %s
         ORDER BY seq ASC
        """,
        (run_id,),
    )
    return [_safe_event(row, run_kind="general") for row in rows]


def _load_review_events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT seq, event_type, status, label, detail, payload_json, created_at
          FROM review_run_events
         WHERE run_id = %s
         ORDER BY seq ASC
        """,
        (run_id,),
    )
    return [_safe_event(row, run_kind="review") for row in rows]


def _load_external_artifacts(conn: Any, external_run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT artifact_id, client_file_id, content_type, sha256, size_bytes,
               imported_file_id, original_name, created_at
          FROM external_run_artifacts
         WHERE external_run_id = %s
         ORDER BY created_at, artifact_id
        """,
        (external_run_id,),
    )
    return [
        {
            "artifact_id": row.get("artifact_id"),
            "client_file_id": row.get("client_file_id"),
            "content_type": row.get("content_type"),
            "sha256": row.get("sha256"),
            "size_bytes": row.get("size_bytes"),
            "imported_file_id": row.get("imported_file_id"),
            "original_name_present": _bool_present(row.get("original_name")),
            "created_at": _jsonable(row.get("created_at")),
        }
        for row in rows
    ]


def _load_active_qc_run(conn: Any, review_run_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT qc_run_id, review_run_id, run_type, parser_version,
               rulebase_version, prompt_version, model_name, skill_id,
               status, attempt_no, is_active, superseded_by, execution_path,
               started_at, completed_at, error_text
          FROM qc_run
         WHERE review_run_id = %s AND is_active = TRUE
         ORDER BY COALESCE(completed_at, started_at) DESC NULLS LAST,
                  attempt_no DESC, qc_run_id DESC
         LIMIT 1
        """,
        (review_run_id,),
    )
    if not row:
        return None
    return {
        "qc_run_id": row.get("qc_run_id"),
        "review_run_id": row.get("review_run_id"),
        "run_type": row.get("run_type"),
        "parser_version": row.get("parser_version"),
        "rulebase_version": row.get("rulebase_version"),
        "prompt_version": row.get("prompt_version"),
        "model_name": row.get("model_name"),
        "skill_id": row.get("skill_id"),
        "status": row.get("status"),
        "attempt_no": row.get("attempt_no"),
        "is_active": row.get("is_active"),
        "superseded_by": row.get("superseded_by"),
        "execution_path": row.get("execution_path"),
        "started_at": _jsonable(row.get("started_at")),
        "completed_at": _jsonable(row.get("completed_at")),
        "error": _safe_text_error(row.get("error_text")),
    }


def _request_marks_smoke(request_json: Any, idempotency_key: Any) -> bool:
    parsed = _json_loads(request_json, {})
    refs: list[str] = [str(idempotency_key or "")]
    if isinstance(parsed, Mapping):
        options = parsed.get("options") if isinstance(parsed.get("options"), Mapping) else {}
        input_payload = parsed.get("input") if isinstance(parsed.get("input"), Mapping) else {}
        refs.extend(
            str(value or "")
            for value in (
                parsed.get("client_reference_id"),
                options.get("client_reference_id") if isinstance(options, Mapping) else "",
                input_payload.get("client_reference_id") if isinstance(input_payload, Mapping) else "",
            )
        )
    return any(value.startswith("external-smoke:") for value in refs)


def _run_family_from_adapter(adapter_kind: Any) -> str:
    kind = str(adapter_kind or "").strip()
    if kind in _REVIEW_ADAPTER_KINDS:
        return "external_review_run"
    if kind in _GENERAL_ADAPTER_KINDS:
        return "external_general_run"
    if "review" in kind or kind.startswith("clinical_"):
        return "external_review_run"
    return "external_general_run"


def _external_identity(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "external_run_id": row.get("external_run_id"),
        "tenant_id": row.get("tenant_id"),
        "tenant_name": row.get("tenant_name"),
        "exposure_id": row.get("exposure_id"),
        "external_skill_id": row.get("external_skill_id"),
        "adapter_kind": row.get("adapter_kind"),
        "skill_id": row.get("skill_id"),
        "skill_code": row.get("skill_code"),
        "skill_name": row.get("skill_name"),
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "smoke": _request_marks_smoke(row.get("request_json"), row.get("idempotency_key")),
        "worker_id": row.get("worker_id"),
        "worker_claimed_at": _jsonable(row.get("worker_claimed_at")),
        "worker_heartbeat_at": _jsonable(row.get("worker_heartbeat_at")),
        "worker_attempts": row.get("worker_attempts"),
        "created_at": _jsonable(row.get("created_at")),
        "started_at": _jsonable(row.get("started_at")),
        "completed_at": _jsonable(row.get("completed_at")),
    }


def _general_summary(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "run_id": row.get("run_id"),
        "external_run_id": row.get("external_run_id"),
        "runtime_origin": row.get("runtime_origin"),
        "skill_id": row.get("skill_id"),
        "skill_code": row.get("skill_code"),
        "skill_name": row.get("skill_name"),
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "status": row.get("status"),
        "runtime_mode": row.get("runtime_mode"),
        "execution_protocol": row.get("execution_protocol"),
        "error_stage": row.get("error_stage"),
        "error": _safe_text_error(row.get("error_text")),
        "output_file": {
            "present": _bool_present(row.get("output_file_id")),
            "file_id": row.get("output_file_id"),
            "content_type": row.get("output_file_content_type"),
            "sha256": row.get("output_file_sha256"),
            "size_bytes": row.get("output_file_size_bytes"),
        },
        "output_artifacts": _artifact_summary_from_json(row.get("output_artifacts_json")),
        "created_at": _jsonable(row.get("created_at")),
        "started_at": _jsonable(row.get("started_at")),
        "ended_at": _jsonable(row.get("ended_at")),
        "enqueued_at": _jsonable(row.get("enqueued_at")),
        "cancel_requested_at": _jsonable(row.get("cancel_requested_at")),
        "duration_ms": row.get("duration_ms"),
    }


def _review_summary(row: Mapping[str, Any], qc_run: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "run_id": row.get("run_id"),
        "external_run_id": row.get("external_run_id"),
        "runtime_origin": row.get("runtime_origin"),
        "skill_id": row.get("skill_id"),
        "skill_code": row.get("skill_code"),
        "skill_name": row.get("skill_name"),
        "status": row.get("status"),
        "final_outcome": row.get("final_outcome"),
        "result_schema_version": row.get("result_schema_version"),
        "derived_views_status": row.get("derived_views_status"),
        "overall_risk_level": row.get("overall_risk_level"),
        "error": _safe_text_error(row.get("error_text")),
        "analysis_result_summary": _analysis_result_summary(row.get("analysis_result_json")),
        "current_qc_run": qc_run,
        "created_at": _jsonable(row.get("created_at")),
        "started_at": _jsonable(row.get("started_at")),
        "ended_at": _jsonable(row.get("ended_at")),
        "enqueued_at": _jsonable(row.get("enqueued_at")),
        "cancel_requested_at": _jsonable(row.get("cancel_requested_at")),
        "duration_ms": row.get("duration_ms"),
    }


def _lower_join(*values: Any) -> str:
    return " ".join(str(value or "").lower() for value in values if value not in (None, ""))


def _event_has_failed_status(event: Mapping[str, Any]) -> bool:
    return str(event.get("status") or "").strip().lower() in {
        "failed",
        "fail",
        "error",
        "cancelled",
        "canceled",
    }


def _timeline_signal(timeline: list[dict[str, Any]], needles: tuple[str, ...]) -> bool:
    for event in timeline:
        haystack = _lower_join(event.get("event_type"), event.get("label"), event.get("status"))
        if _event_has_failed_status(event) and any(needle in haystack for needle in needles):
            return True
    return False


def _mapping_signal(value: Any, needles: tuple[str, ...]) -> bool:
    if isinstance(value, Mapping):
        haystack = _lower_join(*value.values())
    elif isinstance(value, list):
        haystack = _lower_join(*value)
    else:
        haystack = _lower_join(value)
    return any(needle in haystack for needle in needles)


def _artifact_signal(summary: Mapping[str, Any] | None) -> bool:
    if not summary:
        return False
    for item in summary.get("items") or []:
        if not isinstance(item, Mapping):
            continue
        status = str(item.get("status") or "").lower()
        if status in {"missing", "failed", "error", "not_found", "absent"}:
            return True
    return False


def _run_in_progress(*runs: Mapping[str, Any] | None) -> bool:
    return any(str(run.get("status") or "").lower() in _RUN_IN_PROGRESS_STATUSES for run in runs if run)


def _diagnosis(
    *,
    run_family: str,
    external: Mapping[str, Any] | None,
    general: Mapping[str, Any] | None,
    review: Mapping[str, Any] | None,
    qc_run: Mapping[str, Any] | None,
    external_error: Mapping[str, Any],
    timeline: list[dict[str, Any]],
    general_output: Mapping[str, Any] | None,
) -> dict[str, Any]:
    blockers: list[str] = []
    warnings: list[str] = []
    next_actions: list[str] = []
    category = "ok"
    summary = "run resolved"
    signal_flags = {
        "finalize_failed": _timeline_signal(timeline, ("finalize", "artifact_finalize")),
        "schema_mismatch": _mapping_signal(external_error, ("schema", "validation", "mismatch", "invalid")),
        "artifact_missing": (
            _timeline_signal(timeline, ("artifact", "output", "result"))
            or _mapping_signal(external_error, ("artifact", "output", "missing", "not_found"))
            or _artifact_signal(general_output)
        ),
        "ocr_or_parse_failed": (
            _timeline_signal(timeline, ("ocr", "parse", "parser"))
            or bool(qc_run and str(qc_run.get("status") or "").lower() in {"failed", "cancelled", "canceled"})
        ),
        "worker_not_running": bool(
            external
            and str(external.get("status") or "").lower() in _RUN_IN_PROGRESS_STATUSES
            and not external.get("worker_id")
            and not external.get("worker_heartbeat_at")
        ),
        "in_progress": _run_in_progress(external, general, review),
    }

    if run_family == "not_found":
        category = "not_found"
        summary = "no external/general/review run matched the input id"
        blockers.append("run not found")
        next_actions.append("确认输入的是 external_run_id、general run_id 或 review run_id")
    elif run_family == "ambiguous":
        category = "ambiguous_internal_runs"
        summary = "external run maps to both general and review internal runs"
        blockers.append("ambiguous internal run mapping")
        next_actions.append("分别查看 internal_runs.general 与 internal_runs.review 后再定位失败阶段")
    elif signal_flags["schema_mismatch"]:
        category = "schema_mismatch"
        summary = "diagnostic signals point to schema or payload validation mismatch"
        blockers.append("schema/payload validation mismatch detected")
        next_actions.append("核对调用方 payload、external interface contract 与最终 artifact schema")
    elif signal_flags["ocr_or_parse_failed"]:
        category = "ocr_or_parse_failed"
        summary = "diagnostic signals point to OCR or parse failure"
        blockers.append("OCR/parse stage failed")
        next_actions.append("查看 runtime.ocr 与 current_qc_run，确认 OCR backend、页数上限和 active qc_run 错误摘要")
    elif signal_flags["finalize_failed"]:
        category = "finalize_failed"
        summary = "diagnostic signals point to finalize stage failure"
        blockers.append("finalize stage failed")
        next_actions.append("核对最终 artifact 生成/收尾逻辑，不要重新触发运行；先收集本诊断报告给研发")
    elif signal_flags["artifact_missing"]:
        category = "artifact_missing"
        summary = "diagnostic signals point to missing or invalid result artifact"
        blockers.append("result artifact missing or invalid")
        next_actions.append("检查 /output artifact 生成约定与 external facade artifact import 结果")
    elif signal_flags["worker_not_running"]:
        category = "worker_not_running"
        summary = "run is still queued/running but no worker claim or heartbeat is visible"
        blockers.append("worker claim/heartbeat missing")
        next_actions.append("检查 facade worker/review worker 是否存活，以及队列是否有堆积")
    elif signal_flags["in_progress"]:
        category = "in_progress"
        summary = "run is still in progress; this diagnostic is not a success verdict yet"
        warnings.append("run is not in a terminal state yet")
        next_actions.append("等待 worker 推进到 completed/failed/cancelled 后刷新诊断")
    if external and external.get("status") in {"failed", "cancelled"}:
        if category == "ok":
            category = "external_failed"
            summary = "external facade run failed before or during internal execution"
        blockers.append(f"external run status={external.get('status')}")
        next_actions.append("查看 external error 摘要与 worker heartbeat，确认 facade worker/finalize 状态")
    if general and general.get("status") in {"failed", "cancelled"}:
        if category == "ok":
            category = "general_failed"
            summary = "general internal run failed"
        blockers.append(f"general run status={general.get('status')}")
        next_actions.append("查看 general_run_events 时间线中最后一个 failed/cancelled 阶段")
    if review and review.get("status") in {"failed", "cancelled"}:
        if category == "ok":
            category = "review_failed"
            summary = "review internal run failed"
        blockers.append(f"review run status={review.get('status')}")
        next_actions.append("查看 review_run_events 与当前 active qc_run 状态")
    if qc_run and qc_run.get("status") in {"failed", "cancelled"}:
        if category == "ok":
            category = "qc_run_failed"
            summary = "active qc_run failed"
        blockers.append(f"active qc_run status={qc_run.get('status')}")
        next_actions.append("以 current_qc_run.qc_run_id 查看 OCR/parse/run manifest 产物")
    if not blockers:
        next_actions.append("如仍有业务异常，先核对 runtime.llm_route/runtime.ocr，再进入业务回归或人工复盘")
    if external and external.get("smoke"):
        warnings.append("this is an external-smoke run; do not treat it as production case evidence")

    return {
        "category": category,
        "summary": summary,
        "signals": signal_flags,
        "blockers": sorted(set(blockers)),
        "warnings": sorted(set(warnings)),
        "next_actions": sorted(set(next_actions)),
    }


def build_runtime_diagnostic(conn: Any, run_id: str) -> dict[str, Any]:
    """Resolve a run id and return a safe diagnostic report."""
    normalized = str(run_id or "").strip()
    external = _fetch_external_run(conn, normalized) if normalized else None
    general = None
    review = None
    input_type = "unknown"
    run_family = "not_found"

    if external:
        input_type = "external_run_id"
        general = _fetch_general_by_external(conn, normalized)
        review = _fetch_review_by_external(conn, normalized)
        if general and review:
            run_family = "ambiguous"
        elif general:
            run_family = "external_general_run"
        elif review:
            run_family = "external_review_run"
        else:
            run_family = _run_family_from_adapter(external.get("adapter_kind"))
    elif normalized:
        general = _fetch_general_by_run_id(conn, normalized)
        review = _fetch_review_by_run_id(conn, normalized)
        if general and review:
            run_family = "ambiguous"
            input_type = "internal_run_id"
        elif general:
            run_family = "internal_general_run"
            input_type = "internal_run_id"
        elif review:
            run_family = "internal_review_run"
            input_type = "internal_run_id"

    qc_run = _load_active_qc_run(conn, str(review["run_id"])) if review else None
    timeline: list[dict[str, Any]] = []
    if general:
        timeline.extend(_load_general_events(conn, str(general["run_id"])))
    if review:
        timeline.extend(_load_review_events(conn, str(review["run_id"])))
    timeline.sort(key=lambda item: (str(item.get("run_kind") or ""), int(item.get("seq") or 0)))

    external_identity = _external_identity(external) if external else None
    general_summary = _general_summary(general) if general else None
    review_summary = _review_summary(review, qc_run) if review else None
    external_artifacts = (
        _load_external_artifacts(conn, str(external["external_run_id"])) if external else []
    )
    external_error = _safe_error_json(external.get("error_json")) if external else {"present": False}
    effective_config = _effective_runtime_config_summary()
    diagnosis = _diagnosis(
        run_family=run_family,
        external=external_identity,
        general=general_summary,
        review=review_summary,
        qc_run=qc_run,
        external_error=external_error,
        timeline=timeline,
        general_output=general_summary.get("output_artifacts") if general_summary else None,
    )

    report = {
        "schema_version": RUN_DIAGNOSTIC_SCHEMA_VERSION,
        "created_at": _now_iso(),
        "ok": not diagnosis["blockers"] and diagnosis["category"] == "ok",
        "input": {"run_id": normalized, "run_id_type": input_type},
        "run_family": run_family,
        "resolved_identity": {
            "external_run_id": external_identity.get("external_run_id") if external_identity else (
                general_summary.get("external_run_id") if general_summary else review_summary.get("external_run_id") if review_summary else None
            ),
            "internal_run_id": general_summary.get("run_id") if general_summary else review_summary.get("run_id") if review_summary else None,
            "skill_id": (
                external_identity.get("skill_id") if external_identity else
                general_summary.get("skill_id") if general_summary else
                review_summary.get("skill_id") if review_summary else None
            ),
            "skill_code": (
                external_identity.get("skill_code") if external_identity else
                general_summary.get("skill_code") if general_summary else
                review_summary.get("skill_code") if review_summary else None
            ),
            "external_skill_id": external_identity.get("external_skill_id") if external_identity else None,
            "tenant_id": external_identity.get("tenant_id") if external_identity else None,
            "tenant_name": external_identity.get("tenant_name") if external_identity else None,
        },
        "external_run": external_identity,
        "internal_runs": {"general": general_summary, "review": review_summary},
        "timeline": timeline,
        "runtime": {
            "external_mode": external_identity.get("mode") if external_identity else None,
            "adapter_kind": external_identity.get("adapter_kind") if external_identity else None,
            "worker_id": external_identity.get("worker_id") if external_identity else None,
            "worker_heartbeat_at": external_identity.get("worker_heartbeat_at") if external_identity else None,
            "worker_attempts": external_identity.get("worker_attempts") if external_identity else None,
            "general_runtime_mode": general_summary.get("runtime_mode") if general_summary else None,
            "general_execution_protocol": general_summary.get("execution_protocol") if general_summary else None,
            "review_qc_execution_path": qc_run.get("execution_path") if qc_run else None,
            **effective_config,
        },
        "artifacts": {
            "external": external_artifacts,
            "general_output": general_summary.get("output_artifacts") if general_summary else None,
        },
        "errors": {
            "external": external_error,
            "general": general_summary.get("error") if general_summary else {"present": False},
            "review": review_summary.get("error") if review_summary else {"present": False},
            "current_qc_run": qc_run.get("error") if qc_run else {"present": False},
        },
        "diagnosis": diagnosis,
        "blockers": diagnosis["blockers"],
        "warnings": diagnosis["warnings"],
        "next_actions": diagnosis["next_actions"],
    }
    return redact(report)
