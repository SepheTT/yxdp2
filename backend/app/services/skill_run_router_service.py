from __future__ import annotations

import asyncio
import json
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one, loads_json
from app.graph.progress import get_progress, subscribe
from app.llm.data_stream_format import (
    format_data_part,
    format_finish,
    format_keepalive,
    format_text_delta,
)
from app.schemas.reviews import CreateReviewRequest
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.general_run_event_service import list_general_run_events
from app.services.general_task_service import create_general_task, get_general_task
from app.services.object_access_policy import check_object_read_access
from app.services.review_access_policy import check_review_read_access
from app.services.review_service import create_review_with_progress
from app.services.clinical_method_bundle_service import (
    CLINICAL_CASE_RUNTIME_ADAPTER,
    CLINICAL_EVENT_RUNTIME_ADAPTER,
)
from app.services.skill_service import _normalize_runtime_adapter
from app.services.skill_run_service import resolve_public_run_target, stream_skill_run, validate_inputs
from app.services.trace_view_service import parse_review_run_trace_view


class SkillRunRouteError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def _normalize_skill_scope(skill: dict[str, Any] | None) -> str:
    scope = str((skill or {}).get("skill_scope") or "").strip().lower()
    if scope in {"case", "general"}:
        return scope
    if str((skill or {}).get("execution_profile") or "").strip() == "general_flexible":
        return "general"
    return "case"


def _load_skill_route_meta(conn: Any, skill_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id,
               s.skill_scope,
               s.capability_type,
               s.execution_profile,
               s.domain_engine,
               latest.runtime_adapter,
               latest.runtime_mode
        FROM skills s
        LEFT JOIN LATERAL (
            SELECT runtime_adapter, runtime_mode
            FROM skill_versions
            WHERE skill_id = s.skill_id
            ORDER BY
                CASE WHEN is_published = 1 THEN 0 ELSE 1 END,
                created_at DESC,
                skill_version_id DESC
            LIMIT 1
        ) AS latest ON TRUE
        WHERE s.skill_id = %s
        """,
        (skill_id,),
    )
    if not row:
        return None

    runtime_mode = str(row.get("runtime_mode") or "default")
    try:
        row["runtime_adapter"] = _normalize_runtime_adapter(
            row.get("runtime_adapter"),
            execution_profile=str(row.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )
    except ValueError:
        row["runtime_adapter"] = _normalize_runtime_adapter(
            None,
            execution_profile=str(row.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )
    return row


def _resolve_runner_scope(skill: dict[str, Any] | None) -> str:
    runtime_adapter = str((skill or {}).get("runtime_adapter") or "").strip().lower()
    domain_engine = str((skill or {}).get("domain_engine") or "").strip().lower()
    execution_profile = str((skill or {}).get("execution_profile") or "").strip().lower()

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "general"
    if runtime_adapter == CLINICAL_CASE_RUNTIME_ADAPTER or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent"} or domain_engine == "general":
        return "general"
    if execution_profile == "general_flexible":
        return "general"
    if execution_profile == "medical_strict":
        return "case"
    return _normalize_skill_scope(skill)


def _ensure_general_engine_enabled() -> None:
    if not get_settings().feature_general_engine:
        raise SkillRunRouteError(404, "general engine feature is disabled")


def _stringify_general_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _build_general_input_text(payload: SkillRunCreateRequest) -> str:
    if str(payload.input_text or "").strip():
        return str(payload.input_text or "").strip()

    if not payload.general_input:
        return ""

    if len(payload.general_input) == 1:
        only_value = _stringify_general_value(next(iter(payload.general_input.values())))
        if only_value:
            return only_value

    lines: list[str] = []
    for key, raw_value in payload.general_input.items():
        value = _stringify_general_value(raw_value)
        if not value:
            continue
        lines.append(f"{key}: {value}")
    return "\n".join(lines).strip()


def _validate_general_request(payload: SkillRunCreateRequest) -> None:
    if str(payload.case_id or "").strip():
        raise SkillRunRouteError(
            422,
            _error_detail("case_id_not_allowed", "general scope 的 /skill-runs 请求不接受 case_id"),
        )


def map_general_task_error(exc: ValueError) -> SkillRunRouteError:
    msg = str(exc)
    code = msg.upper()
    if "not found" in msg.lower():
        return SkillRunRouteError(404, msg)
    if code == "DEEP_AGENT_DISABLED":
        return SkillRunRouteError(
            400,
            _error_detail(
                "deep_agent_disabled",
                "该技能需要代码执行能力，当前处于安全模式，无法运行。请关闭安全模式后重试。",
            ),
        )
    if code == "NO_BOUND_FILES":
        return SkillRunRouteError(
            400,
            _error_detail("no_bound_files", "该技能未绑定任何文件，无法执行"),
        )
    if code == "RUNTIME_NOT_READY":
        return SkillRunRouteError(
            400,
            _error_detail("runtime_not_ready", "该技能运行时未就绪，请联系管理员检查 preflight 状态"),
        )
    return SkillRunRouteError(422, msg)


def _create_general_skill_run(
    conn: Any,
    payload: SkillRunCreateRequest,
    *,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    _ensure_general_engine_enabled()
    _validate_general_request(payload)

    input_text = _build_general_input_text(payload)
    if not input_text:
        raise SkillRunRouteError(
            422,
            _error_detail("missing_general_input", "general scope 的 /skill-runs 请求需要 input_text 或 general_input"),
        )

    task_options = dict(payload.runtime_options.options or {})
    task_options["_source"] = "skill_runs"
    task_options["skill_run_context"] = {
        "source": "skill_runs",
        "primary_skill_id": payload.skill_id,
        "kb_scope": {
            "collection_ids": payload.kb_scope.collection_ids,
            "doc_ids": payload.kb_scope.doc_ids,
        },
        "rule_scope": {
            "collection_ids": payload.rule_scope.collection_ids,
            "rule_ids": payload.rule_scope.rule_ids,
        },
        "data_source_scope": {"table_ids": payload.data_source_scope.table_ids},
    }

    task_payload = {
        "skill_id": payload.skill_id,
        "input_text": input_text,
        "input_files": payload.input_files,
        "options": task_options,
        "safe_mode": bool(payload.runtime_options.safe_mode),
    }

    try:
        result = create_general_task(conn, task_payload, user_id=user_id, is_admin=is_admin)
    except ValueError as exc:
        raise map_general_task_error(exc) from exc

    return {
        "run_id": result["run_id"],
        "runner_scope": "general",
        "status": result["status"],
        "primary_skill_id": payload.skill_id,
    }


def _validate_case_request(payload: SkillRunCreateRequest) -> None:
    if not str(payload.case_id or "").strip() and not payload.input_files:
        raise SkillRunRouteError(
            422,
            _error_detail("missing_case_context", "case scope 的 /skill-runs 请求必须提供 case_id 或 input_files"),
        )
    if str(payload.case_id or "").strip() and payload.input_files:
        raise SkillRunRouteError(
            422,
            _error_detail("ambiguous_case_context", "已有 case_id 时请不要再传 input_files；新上传病例请直接只传 input_files"),
        )


def _normalize_case_source_type(value: Any) -> str:
    normalized = _normalize_text(value).lower()
    if normalized in {"outpatient", "inpatient", "other"}:
        return normalized
    return "other"


def _extract_case_patient_context(options: dict[str, Any]) -> dict[str, Any]:
    raw_context = options.get("patient_context") if isinstance(options.get("patient_context"), dict) else {}
    raw_comorbidities = raw_context.get("comorbidities", options.get("comorbidities", []))
    if isinstance(raw_comorbidities, list):
        comorbidities = [
            str(item or "").strip()
            for item in raw_comorbidities
            if str(item or "").strip()
        ]
    else:
        comorbidities = []

    return {
        "chief_complaint": _normalize_text(raw_context.get("chief_complaint", options.get("chief_complaint"))),
        "known_allergies": _normalize_text(raw_context.get("known_allergies", options.get("known_allergies"))),
        "comorbidities": comorbidities,
        "manual_notes": _normalize_text(raw_context.get("manual_notes", options.get("manual_notes"))),
    }


def _build_case_runtime_options(payload: SkillRunCreateRequest) -> dict[str, Any]:
    options = dict(payload.runtime_options.options or {})
    runtime_options = {
        "strict_mode": bool(options.get("strict_mode", True)),
        "evidence_detail_level": str(options.get("evidence_detail_level") or "full"),
        "allow_insufficient_judgement": bool(options.get("allow_insufficient_judgement", True)),
        "allow_case_only": True,
        "strict_high_risk_gate": bool(options.get("strict_high_risk_gate", True)),
        "cross_bucket_dedup": bool(options.get("cross_bucket_dedup", True)),
        "debug_override_reason": options.get("debug_override_reason"),
        "debug_override_authorized": bool(options.get("debug_override_authorized", False)),
        "debug_override_actor": options.get("debug_override_actor"),
        "debug_override_source": options.get("debug_override_source") or "api/skill-runs",
        "debug_override_requested_at": options.get("debug_override_requested_at"),
        "skill_run_context": {
            "source": "skill_runs",
            "primary_skill_id": payload.skill_id,
            "kb_scope": {
                "collection_ids": payload.kb_scope.collection_ids,
                "doc_ids": payload.kb_scope.doc_ids,
            },
            "rule_scope": {
                "collection_ids": payload.rule_scope.collection_ids,
                "rule_ids": payload.rule_scope.rule_ids,
            },
            "data_source_scope": {"table_ids": payload.data_source_scope.table_ids},
        },
    }
    return runtime_options


def _load_case_for_skill_run(conn: Any, case_id: str, *, user_id: str, is_admin: bool) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT case_id, case_name, patient_id_masked, source_type, visit_date,
               patient_context_json, owner_user_id
        FROM review_cases
        WHERE case_id = %s
        """,
        (case_id,),
    )
    if not row:
        raise SkillRunRouteError(404, _error_detail("case_not_found", "case_id 不存在"))
    if not is_admin and str(row.get("owner_user_id") or "") not in {"", user_id}:
        raise SkillRunRouteError(403, _error_detail("case_access_denied", "无权访问该病例"))
    return row


def _build_case_review_request(
    conn: Any,
    payload: SkillRunCreateRequest,
    *,
    user_id: str,
    is_admin: bool,
) -> tuple[CreateReviewRequest, str | None]:
    options = dict(payload.runtime_options.options or {})
    runtime_options = _build_case_runtime_options(payload)

    if str(payload.case_id or "").strip():
        case_row = _load_case_for_skill_run(
            conn,
            str(payload.case_id),
            user_id=user_id,
            is_admin=is_admin,
        )
        return (
            CreateReviewRequest(
                case_name=str(case_row.get("case_name") or f"case-{payload.case_id}"),
                patient_id_masked=str(case_row.get("patient_id_masked") or "CASE"),
                file_ids=[],
                source_type=_normalize_case_source_type(case_row.get("source_type")),
                visit_date=case_row.get("visit_date"),
                skill_ids=[payload.skill_id],
                patient_context=loads_json(case_row.get("patient_context_json"), {}),
                runtime_options=runtime_options,
            ),
            str(payload.case_id),
        )

    case_name = _normalize_text(options.get("case_name")) or f"skill-run-{payload.skill_id[:8]}"
    patient_id_masked = _normalize_text(options.get("patient_id_masked")) or "CASE-UPLOAD"
    source_type = _normalize_case_source_type(options.get("source_type"))
    return (
        CreateReviewRequest(
            case_name=case_name,
            patient_id_masked=patient_id_masked,
            file_ids=list(payload.input_files),
            source_type=source_type,
            visit_date=options.get("visit_date"),
            skill_ids=[payload.skill_id],
            patient_context=_extract_case_patient_context(options),
            runtime_options=runtime_options,
        ),
        None,
    )


def _map_case_skill_run_error(exc: ValueError) -> SkillRunRouteError:
    message = str(exc)
    lower = message.lower()
    if "file_id not found" in lower or "case not found" in lower:
        return SkillRunRouteError(404, _error_detail("resource_not_found", message))
    if "no access to skills" in lower:
        return SkillRunRouteError(403, _error_detail("skill_access_denied", message))
    return SkillRunRouteError(422, _error_detail("invalid_case_run_request", message))


def _parse_input_schema(version: dict[str, Any] | None) -> dict[str, Any]:
    raw = (version or {}).get("input_schema_json")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    if isinstance(parsed, dict):
        return parsed
    return {}


def _build_general_stream_inputs(
    payload: SkillRunCreateRequest,
    *,
    version: dict[str, Any] | None,
) -> dict[str, str]:
    inputs: dict[str, str] = {}
    for key, value in (payload.general_input or {}).items():
        normalized = _stringify_general_value(value)
        if normalized:
            inputs[str(key)] = normalized

    if inputs:
        return inputs

    fallback_text = str(payload.input_text or "").strip()
    if not fallback_text:
        return {}

    schema = _parse_input_schema(version)
    fields = schema.get("fields") if isinstance(schema, dict) else []
    if not isinstance(fields, list) or not fields:
        return {"input": fallback_text}

    required_keys = [
        str(field.get("key") or "").strip()
        for field in fields
        if isinstance(field, dict) and field.get("required") and str(field.get("key") or "").strip()
    ]
    if len(required_keys) == 1:
        return {required_keys[0]: fallback_text}

    field_keys = [
        str(field.get("key") or "").strip()
        for field in fields
        if isinstance(field, dict) and str(field.get("key") or "").strip()
    ]
    for preferred_key in ("query", "input", "text", "prompt", "question", "content"):
        if preferred_key in field_keys:
            return {preferred_key: fallback_text}

    if len(field_keys) == 1:
        return {field_keys[0]: fallback_text}

    return {"input": fallback_text}


def _raise_public_run_block(target: dict[str, Any]) -> None:
    reason = str(target.get("block_reason") or "unknown")
    message = str(target.get("block_message") or "无法运行")
    if reason in ("runtime_not_ready", "no_bound_files", "deep_agent_disabled"):
        raise SkillRunRouteError(400, _error_detail(reason, message))
    if reason == "medical_strict":
        raise SkillRunRouteError(422, _error_detail(reason, message))
    if reason in ("install_required", "not_published", "no_published_version", "archived"):
        raise SkillRunRouteError(422, _error_detail(reason, message))
    raise SkillRunRouteError(422, _error_detail(reason, message))


def _format_case_progress_text(event: dict[str, Any]) -> str:
    event_type = str(event.get("type") or "").strip().lower()
    status = str(event.get("status") or "").strip().lower()
    label = str(event.get("label") or event.get("node") or "").strip() or "病例运行"
    detail = _normalize_text(event.get("detail"))

    if event_type == "complete":
        return "病例运行已完成，可在 run 详情中查看结构化结果与报告。"
    if event_type == "error":
        return f"病例运行失败：{detail or '请查看运行详情。'}"
    if status == "queued":
        return "病例运行已进入队列。"
    if status == "start":
        return f"开始：{label}"
    if status == "done":
        return f"完成：{label}"
    if status == "error":
        return f"失败：{label}{f'，{detail}' if detail else ''}"
    return ""


async def _stream_case_skill_run_events(run_id: str):
    yield format_data_part(
        [
            {
                "type": "run_created",
                "runnerScope": "case",
                "runId": run_id,
            }
        ]
    )

    async for event in subscribe(run_id):
        if event.get("type") == "keepalive":
            yield format_keepalive()
            continue

        yield format_data_part(
            [
                {
                    "type": "run_progress",
                    "runnerScope": "case",
                    "runId": run_id,
                    "events": [event],
                }
            ]
        )

        text = _format_case_progress_text(event)
        if text:
            yield format_text_delta(f"{text}\n")

        event_type = str(event.get("type") or "").strip().lower()
        if event_type == "complete":
            await asyncio.sleep(0)
            yield format_finish("stop")
            return
        if event_type == "error":
            await asyncio.sleep(0)
            yield format_finish("error")
            return


async def create_skill_run_stream(
    conn: Any,
    payload: SkillRunCreateRequest,
    *,
    user_id: str,
    is_admin: bool,
    role: str = "",
):
    skill = _load_skill_route_meta(conn, payload.skill_id)
    if not skill:
        raise SkillRunRouteError(404, f"skill not found: {payload.skill_id}")

    runner_scope = _resolve_runner_scope(skill)
    if runner_scope != "general":
        _validate_case_request(payload)
        review_payload, case_id_override = _build_case_review_request(
            conn,
            payload,
            user_id=user_id,
            is_admin=is_admin,
        )
        try:
            run_id, _status = create_review_with_progress(
                conn,
                review_payload,
                user_id=user_id,
                role=role,
                case_id_override=case_id_override,
            )
        except ValueError as exc:
            raise _map_case_skill_run_error(exc) from exc
        return run_id, _stream_case_skill_run_events(run_id)

    target = resolve_public_run_target(
        conn,
        payload.skill_id,
        user_id=user_id,
        is_admin=is_admin,
    )
    target_skill = target.get("skill")
    if target_skill is None:
        raise SkillRunRouteError(404, f"skill not found: {payload.skill_id}")

    _ensure_general_engine_enabled()
    _validate_general_request(payload)
    if not target.get("can_run"):
        _raise_public_run_block(target)

    version = target.get("version") or {}
    inputs = _build_general_stream_inputs(payload, version=version)
    if not inputs:
        raise SkillRunRouteError(
            422,
            _error_detail("missing_general_input", "general scope 的 /skill-runs 请求需要 input_text 或 general_input"),
        )

    missing = validate_inputs(version, inputs)
    if missing:
        raise SkillRunRouteError(
            422,
            {
                "error": "missing_required_fields",
                "fields": missing,
                "message": f"缺少必填字段: {', '.join(missing)}",
            },
        )

    try:
        return await stream_skill_run(
            conn,
            target_skill,
            version,
            user_id=user_id,
            is_admin=is_admin,
            inputs=inputs,
            input_files=payload.input_files,
            source="skill_runs",
            safe_mode=bool(payload.runtime_options.safe_mode),
            runtime_options={
                "skill_run_context": {
                    "source": "skill_runs",
                    "primary_skill_id": payload.skill_id,
                    "kb_scope": {
                        "collection_ids": payload.kb_scope.collection_ids,
                        "doc_ids": payload.kb_scope.doc_ids,
                    },
                    "rule_scope": {
                        "collection_ids": payload.rule_scope.collection_ids,
                        "rule_ids": payload.rule_scope.rule_ids,
                    },
                    "data_source_scope": {"table_ids": payload.data_source_scope.table_ids},
                }
            },
        )
    except ValueError as exc:
        raise map_general_task_error(exc) from exc


def create_skill_run(
    conn: Any,
    payload: SkillRunCreateRequest,
    *,
    user_id: str,
    is_admin: bool,
    role: str = "",
) -> dict[str, Any]:
    skill = _load_skill_route_meta(conn, payload.skill_id)
    if not skill:
        raise SkillRunRouteError(404, f"skill not found: {payload.skill_id}")

    runner_scope = _resolve_runner_scope(skill)
    if runner_scope == "general":
        return _create_general_skill_run(conn, payload, user_id=user_id, is_admin=is_admin)

    _validate_case_request(payload)
    review_payload, case_id_override = _build_case_review_request(
        conn,
        payload,
        user_id=user_id,
        is_admin=is_admin,
    )
    try:
        run_id, status = create_review_with_progress(
            conn,
            review_payload,
            user_id=user_id,
            role=role,
            case_id_override=case_id_override,
        )
    except ValueError as exc:
        raise _map_case_skill_run_error(exc) from exc
    return {
        "run_id": run_id,
        "runner_scope": "case",
        "status": status,
        "primary_skill_id": payload.skill_id,
    }


def _normalize_case_progress_events(run_id: str, after_seq: int) -> list[dict[str, Any]]:
    progress = get_progress(run_id) or {}
    raw_events = progress.get("events") if isinstance(progress, dict) else []
    if not isinstance(raw_events, list):
        return []

    normalized: list[dict[str, Any]] = []
    for seq, raw_event in enumerate(raw_events, start=1):
        if seq <= after_seq:
            continue
        event = dict(raw_event or {})
        normalized.append(
            {
                "event_id": f"{run_id}::{seq}",
                "run_id": run_id,
                "seq": seq,
                "event_type": str(event.get("type") or event.get("status") or "progress"),
                "status": str(event.get("status") or "progress"),
                "label": str(event.get("label") or event.get("node") or ""),
                "detail": str(event.get("detail") or ""),
                "payload": event,
                "created_at": None,
            }
        )
    return normalized


def _normalize_general_run_detail(detail: dict[str, Any], skill_meta: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "run_id": detail["run_id"],
        "runner_scope": "general",
        "status": detail["status"],
        "primary_skill_id": detail.get("skill_id"),
        "skill_scope": "general",
        "capability_type": (skill_meta or {}).get("capability_type"),
        "result_schema_version": None,
        "case_snapshot_version": None,
        "analysis_result": {
            "output": detail.get("output"),
            "artifacts": detail.get("artifacts", []),
            "warnings": detail.get("warnings", []),
        },
        "derived_views": None,
        "derived_views_status": "skipped",
        "error": detail.get("error"),
        "error_stage": detail.get("error_stage"),
        "created_at": detail.get("created_at"),
        "started_at": detail.get("started_at"),
        "ended_at": detail.get("ended_at"),
        "duration_ms": detail.get("duration_ms"),
        "warnings": detail.get("warnings", []),
        "trace": detail.get("trace"),
        "workflow_trace": detail.get("workflow_trace"),
        "trace_version": detail.get("trace_version"),
        "events": detail.get("events", []),
    }


def _extract_primary_skill_id(review_row: dict[str, Any]) -> str | None:
    primary_skill_id = str(review_row.get("primary_skill_id") or "").strip()
    if primary_skill_id:
        return primary_skill_id

    skill_ids = loads_json(review_row.get("skill_ids_json"), [])
    if isinstance(skill_ids, list) and skill_ids:
        candidate = str(skill_ids[0] or "").strip()
        if candidate:
            return candidate
    return None


def _derive_case_detail_status(review_row: dict[str, Any], progress: dict[str, Any] | None) -> str:
    persisted_status = str(review_row.get("status") or "queued").strip() or "queued"
    if persisted_status in {"success", "failed", "blocked"}:
        return persisted_status

    events = (progress or {}).get("events") if isinstance(progress, dict) else None
    if not isinstance(events, list) or not events:
        return persisted_status

    last_event = dict(events[-1] or {})
    last_type = str(last_event.get("type") or "").strip().lower()
    last_status = str(last_event.get("status") or "").strip().lower()
    if last_type == "complete":
        return last_status or "success"
    if last_type == "error":
        return "failed"
    if last_status in {"success", "failed", "blocked"}:
        return last_status
    return "running"


def _normalize_case_run_detail(
    review_row: dict[str, Any],
    skill_meta: dict[str, Any] | None,
    *,
    progress: dict[str, Any] | None = None,
    audit_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    case_snapshot_version = review_row.get("case_snapshot_version")
    if case_snapshot_version is not None:
        try:
            case_snapshot_version = int(case_snapshot_version)
        except (TypeError, ValueError):
            case_snapshot_version = None
    normalized_events = _normalize_case_progress_events(str(review_row.get("run_id") or ""), after_seq=0)

    trace, trace_version = parse_review_run_trace_view(review_row, audit_row=audit_row)

    return {
        "run_id": review_row["run_id"],
        "runner_scope": str(review_row.get("runner_scope") or "case"),
        "status": _derive_case_detail_status(review_row, progress),
        "primary_skill_id": _extract_primary_skill_id(review_row),
        "skill_scope": _normalize_skill_scope(skill_meta),
        "capability_type": (skill_meta or {}).get("capability_type"),
        "result_schema_version": review_row.get("result_schema_version"),
        "case_snapshot_version": case_snapshot_version,
        "analysis_result": loads_json(review_row.get("analysis_result_json"), None),
        "derived_views": loads_json(review_row.get("derived_views_json"), None),
        "derived_views_status": review_row.get("derived_views_status") or "skipped",
        "platform_context": loads_json(review_row.get("platform_context_json"), None),
        "error": review_row.get("error_text"),
        "error_stage": None,
        "created_at": review_row.get("created_at"),
        "started_at": review_row.get("started_at"),
        "ended_at": review_row.get("ended_at"),
        "duration_ms": review_row.get("duration_ms"),
        "warnings": loads_json(review_row.get("warning_text"), []) if review_row.get("warning_text") else [],
        "trace": trace,
        "workflow_trace": None,
        "trace_version": trace_version,
        "events": normalized_events,
    }


def get_skill_run_detail(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    general_row = fetch_one(conn, "SELECT run_id, skill_id FROM general_runs WHERE run_id = %s", (run_id,))
    if general_row:
        _ensure_general_engine_enabled()
        acl_error = check_object_read_access(
            conn,
            table_name="general_runs",
            id_column="run_id",
            id_value=run_id,
            user_id=user_id,
            role=role,
            owner_column="user_id",
        )
        if acl_error == "not_found":
            raise SkillRunRouteError(404, "skill run not found")
        if acl_error:
            raise SkillRunRouteError(403, "access denied")

        detail = get_general_task(conn, run_id)
        if not detail:
            raise SkillRunRouteError(404, "skill run not found")
        skill_meta = _load_skill_route_meta(conn, str(detail.get("skill_id") or ""))
        return _normalize_general_run_detail(detail, skill_meta)

    review_row = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    if not review_row:
        raise SkillRunRouteError(404, "skill run not found")

    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    if acl_error == "run_not_found":
        raise SkillRunRouteError(404, "skill run not found")
    if acl_error:
        raise SkillRunRouteError(403, "access denied")

    primary_skill_id = _extract_primary_skill_id(review_row)
    skill_meta = None
    if primary_skill_id:
        skill_meta = _load_skill_route_meta(conn, primary_skill_id)
    progress = get_progress(run_id)
    audit_row = fetch_one(
        conn,
        "SELECT * FROM audit_runs WHERE run_id = %s ORDER BY created_at DESC LIMIT 1",
        (run_id,),
    )
    return _normalize_case_run_detail(review_row, skill_meta, progress=progress, audit_row=audit_row)


def get_skill_run_events(
    conn: Any,
    run_id: str,
    *,
    after_seq: int,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    general_row = fetch_one(conn, "SELECT run_id FROM general_runs WHERE run_id = %s", (run_id,))
    if general_row:
        _ensure_general_engine_enabled()
        acl_error = check_object_read_access(
            conn,
            table_name="general_runs",
            id_column="run_id",
            id_value=run_id,
            user_id=user_id,
            role=role,
            owner_column="user_id",
        )
        if acl_error == "not_found":
            raise SkillRunRouteError(404, "skill run not found")
        if acl_error:
            raise SkillRunRouteError(403, "access denied")
        return {
            "runner_scope": "general",
            "items": list_general_run_events(conn, run_id, after_seq=after_seq),
        }

    review_row = fetch_one(conn, "SELECT run_id FROM review_runs WHERE run_id = %s", (run_id,))
    if not review_row:
        raise SkillRunRouteError(404, "skill run not found")

    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    if acl_error == "run_not_found":
        raise SkillRunRouteError(404, "skill run not found")
    if acl_error:
        raise SkillRunRouteError(403, "access denied")

    return {
        "runner_scope": "case",
        "items": _normalize_case_progress_events(run_id, after_seq),
    }
