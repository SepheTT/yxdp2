from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date, datetime, time, timezone
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.graph.progress import ProgressEvent, get_progress, push_complete, push_event, subscribe
from app.llm.data_stream_format import (
    format_data_part,
    format_finish,
    format_keepalive,
    format_text_delta,
)
from app.qc_runtime.capability import is_chart_qc_skill
from app.qc_runtime.run_manifest import upsert_qc_run_overlay, write_run_manifest
from app.schemas.reviews import CreateReviewRequest
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.general_run_event_service import list_general_run_events, summarize_general_run_events
from app.services.review_run_event_service import (
    append_review_run_event,
    list_review_run_events,
    record_review_cancelled_broadcast,
    summarize_review_run_events,
)
from app.services.general_task_service import create_general_task, get_general_task
from app.services.object_access_policy import check_object_read_access
from app.services.review_access_policy import check_review_read_access
from app.services.report_service import export_report
from app.services.review_evidence_preview_service import (
    resolve_review_document_source,
    resolve_review_kb_evidence_chunk,
)
from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_public_detail
from app.services.chart_qc_0603_medical_record_map_service import load_current_medical_record_map
from app.services.review_service import (
    _abort_review_workflow_job,
    _enqueue_review_workflow_job,
    create_review_queued,
    get_review_detail,
    retry_review_queued,
)
from app.services.launch_input_validator import (
    LaunchInputValidationError,
    validate_launch_input_files,
    validate_retry_launch_input_files,
)
from app.services.clinical_method_bundle_service import (
    CLINICAL_CASE_RUNTIME_ADAPTER,
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER,
    CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
)
from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_service import _normalize_runtime_adapter
from app.services.skill_run_service import resolve_public_run_target, stream_skill_run, validate_inputs
from app.services.trace_view_service import parse_review_run_trace_view
from app.skill_runtime.orchestrator import create_retry_case_skill_run_attempt


class SkillRunRouteError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def _normalize_date_filter(raw: str | None, *, is_end: bool) -> str | None:
    if not raw:
        return None
    value = str(raw).strip()
    if not value:
        return None
    try:
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            day = date.fromisoformat(value)
            dt = datetime.combine(day, time.max if is_end else time.min)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return value


def _normalize_skill_scope(skill: dict[str, Any] | None) -> str:
    scope = str((skill or {}).get("skill_scope") or "").strip().lower()
    if scope in {"case", "general"}:
        return scope
    if str((skill or {}).get("execution_profile") or "").strip() == "general_flexible":
        return "general"
    return "case"


def _normalize_ability_kind(skill: dict[str, Any] | None) -> str:
    meta = skill or {}
    if str(meta.get("skill_kind") or "").strip().lower() == "workflow":
        return "workflow"
    if str(meta.get("runtime_mode") or "").strip().lower() == "workflow":
        return "workflow"
    if str(meta.get("skill_category") or "").strip().lower() == "workflow":
        return "workflow"
    return "skill"


def _load_skill_route_meta(conn: Any, skill_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id,
               s.skill_scope,
               s.skill_kind,
               s.skill_category,
               s.capability_type,
               s.execution_profile,
               s.domain_engine,
               s.default_launch_contract_json,
               latest.skill_version_id,
               latest.runtime_adapter,
               latest.runtime_mode,
               latest.launch_contract_json,
               latest.reasoning_schema_json,
               latest.skill_config_json,
               latest.authoring_bundle_json
        FROM skills s
        LEFT JOIN LATERAL (
            SELECT skill_version_id, runtime_adapter, runtime_mode, launch_contract_json,
                   reasoning_schema_json, skill_config_json, authoring_bundle_json
            FROM skill_versions
            WHERE skill_id = s.skill_id
              AND is_published = 1
            ORDER BY created_at DESC, skill_version_id DESC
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
    version = {
        "skill_version_id": row.get("skill_version_id"),
        "runtime_adapter": row.get("runtime_adapter"),
        "runtime_mode": runtime_mode,
        "launch_contract_json": row.get("launch_contract_json"),
        "reasoning_schema_json": row.get("reasoning_schema_json"),
        "skill_config_json": row.get("skill_config_json"),
        "authoring_bundle_json": row.get("authoring_bundle_json"),
    } if row.get("skill_version_id") else None
    row["_launch_contract"] = infer_launch_contract(
        skill=row,
        version=version,
        reasoning_schema=loads_json(row.get("reasoning_schema_json"), None),
    )
    return row


def _resolve_runner_scope(skill: dict[str, Any] | None) -> str:
    if getattr(get_settings(), "feature_launch_contract_v2_infer", False) is True:
        contract = (skill or {}).get("_launch_contract")
        if isinstance(contract, dict):
            runner_scope = str(contract.get("runner_scope") or "").strip().lower()
            if runner_scope in {"case", "general"}:
                return runner_scope
    return _resolve_runner_scope_legacy(skill)


def _resolve_runner_scope_legacy(skill: dict[str, Any] | None) -> str:
    runtime_adapter = str((skill or {}).get("runtime_adapter") or "").strip().lower()
    domain_engine = str((skill or {}).get("domain_engine") or "").strip().lower()
    execution_profile = str((skill or {}).get("execution_profile") or "").strip().lower()

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "general"
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "case"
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


def _assert_chart_qc_case_scope(skill: dict[str, Any] | None, runner_scope: str) -> None:
    if is_chart_qc_skill(skill) and runner_scope != "case":
        raise SkillRunRouteError(
            422,
            _error_detail(
                "chart_qc_invalid_runner_scope",
                "chart_qc skill 必须走 case runner，不能路由到 general 分支",
            ),
        )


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


_INLINE_PRESCRIPTION_JSON_KEYS = (
    "prescription_json",
    "ppi_single_json",
    "prescription_json_payload",
    "input_json",
    "payload",
)


def _skill_runtime_adapter(skill: dict[str, Any] | None) -> str:
    return str((skill or {}).get("runtime_adapter") or "").strip().lower()


def _stringify_inline_json_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    return str(value or "").strip()


def _extract_inline_case_input(payload: SkillRunCreateRequest) -> dict[str, Any]:
    inline: dict[str, Any] = {}
    for key, value in (payload.general_input or {}).items():
        normalized = _stringify_inline_json_value(value)
        if normalized:
            inline[str(key)] = normalized

    text = str(payload.input_text or "").strip()
    if text and not any(key in inline for key in _INLINE_PRESCRIPTION_JSON_KEYS):
        inline["prescription_json"] = text

    options = payload.runtime_options.options if isinstance(payload.runtime_options.options, dict) else {}
    raw_inline = options.get("inline_input")
    if isinstance(raw_inline, dict):
        for key, value in raw_inline.items():
            normalized = _stringify_inline_json_value(value)
            if normalized:
                inline[str(key)] = normalized
    for key in _INLINE_PRESCRIPTION_JSON_KEYS:
        if key in options:
            normalized = _stringify_inline_json_value(options.get(key))
            if normalized:
                inline[key] = normalized
    return inline


def _has_inline_prescription_json(payload: SkillRunCreateRequest) -> bool:
    inline = _extract_inline_case_input(payload)
    return any(bool(_stringify_inline_json_value(inline.get(key))) for key in _INLINE_PRESCRIPTION_JSON_KEYS)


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


def _has_uploaded_input_files(payload: SkillRunCreateRequest) -> bool:
    return any(str(file_id or "").strip() for file_id in (payload.input_files or []))


def _validate_general_request(payload: SkillRunCreateRequest) -> None:
    if str(payload.case_id or "").strip():
        raise SkillRunRouteError(
            422,
            _error_detail("case_id_not_allowed", "general scope 的 /skill-runs 请求不接受 case_id"),
        )


def map_general_task_error(exc: ValueError) -> SkillRunRouteError:
    if isinstance(exc, LaunchInputValidationError):
        return SkillRunRouteError(exc.status_code, exc.detail)
    msg = str(exc)
    code = msg.upper()
    if code == "SERVICE_UNAVAILABLE":
        return SkillRunRouteError(
            503,
            _error_detail("skill_runs_create_disabled", "技能运行入口正在维护中，请稍后重试。"),
        )
    if "not found" in msg.lower():
        return SkillRunRouteError(404, msg)
    if msg == "skill_archived_must_restore_first":
        return SkillRunRouteError(409, _error_detail("archived", "该技能已归档，请联系管理员"))
    if msg == "skill_drift_repair_required":
        return SkillRunRouteError(409, _error_detail("drift_repair_required", "该技能状态异常，请联系管理员修复后再使用"))
    if msg == "skill_not_active_published":
        return SkillRunRouteError(409, _error_detail("skill_not_active_published", "该技能当前不可运行"))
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
    skill: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _assert_chart_qc_case_scope(skill, "general")
    _ensure_general_engine_enabled()
    _validate_general_request(payload)

    # Resource parsing needs the exact policy-selected version. Defer rendering
    # resource-shaped input to create_general_task, before any stringification.
    deferred_objects = any(isinstance(v, (dict, list)) for v in payload.general_input.values())
    input_text = (str(payload.input_text or "").strip() if deferred_objects
                  else _build_general_input_text(payload))
    if not input_text and not _has_uploaded_input_files(payload) and not deferred_objects:
        from app.services.skill_runtime_policy import resolve_runtime_policy
        from app.services.skill_run_service import _parse_input_schema
        policy = resolve_runtime_policy(conn, payload.skill_id, user_id=user_id, is_admin=is_admin,
            purpose='general_task', explicit_version_id=payload.skill_version_id, require_general=True)
        schema = _parse_input_schema(policy.get('version') or {}) or {}
        fields = schema.get('fields') or []
        if not policy.get('can_run') or not fields or any(f.get('required') for f in fields):
            raise SkillRunRouteError(422, _error_detail('missing_general_input',
                'general scope 的 /skill-runs 请求需要 input_text、general_input 或 input_files'))
        input_text = '按已确认要求处理绑定资料。'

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
        "general_input": payload.general_input,
        "supplementary_files": [f.model_dump(exclude_none=True) for f in payload.supplementary_files],
        "case_id": payload.case_id,
    }

    try:
        result = create_general_task(
            conn,
            task_payload,
            user_id=user_id,
            is_admin=is_admin,
            # The publish handoff pins an exact published version; the policy
            # inside create_general_task re-validates it against this Skill.
            skill_version_id=str(payload.skill_version_id or "").strip() or None,
        )
    except ValueError as exc:
        raise map_general_task_error(exc) from exc

    return {
        "run_id": result["run_id"],
        "runner_scope": "general",
        "status": result["status"],
        "primary_skill_id": payload.skill_id,
    }


def _validate_case_request(payload: SkillRunCreateRequest, *, skill: dict[str, Any] | None = None) -> None:
    if payload.supplementary_files:
        raise SkillRunRouteError(422, "SUPPLEMENT_ENCOUNTER_REQUIRED")
    from app.services.patient_record_skill_input import contains_encounter

    if contains_encounter(payload.general_input):
        raise SkillRunRouteError(422, _error_detail("encounter_not_allowed", "encounter 输入必须走 general deep_agent"))
    is_prescription_json = _skill_runtime_adapter(skill) == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER
    allows_inline_json = is_prescription_json and _has_inline_prescription_json(payload)
    if is_prescription_json and not allows_inline_json:
        raise SkillRunRouteError(
            422,
            _error_detail("missing_prescription_json", "PPI-Single点评需要填写处方 JSON"),
        )
    if not str(payload.case_id or "").strip() and not payload.input_files and not allows_inline_json:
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
    inline_input = _extract_inline_case_input(payload)
    runtime_options = {
        "strict_mode": bool(options.get("strict_mode", True)),
        "evidence_detail_level": str(options.get("evidence_detail_level") or "full"),
        "allow_insufficient_judgement": bool(options.get("allow_insufficient_judgement", True)),
        "allow_case_only": True,
        "rebuild_medical_record_map": bool(options.get("rebuild_medical_record_map", False)),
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
            "inline_input": inline_input,
            "kb_scope": payload.kb_scope.model_dump(exclude_unset=True),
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
    selected_skill_ids = _case_skill_ids_for_payload(payload)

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
                skill_ids=selected_skill_ids,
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
            skill_ids=selected_skill_ids,
            patient_context=_extract_case_patient_context(options),
            runtime_options=runtime_options,
        ),
        None,
    )


def _case_skill_ids_for_payload(payload: SkillRunCreateRequest) -> list[str]:
    selected: list[str] = []
    for raw in [payload.skill_id, *(payload.skill_ids or [])]:
        skill_id = str(raw or "").strip()
        if not skill_id:
            continue
        if skill_id in selected:
            raise SkillRunRouteError(
                422,
                _error_detail("invalid_case_run_request", "skill_ids cannot contain duplicates"),
            )
        selected.append(skill_id)
    if not selected:
        raise SkillRunRouteError(422, _error_detail("invalid_case_run_request", "skill_id is required"))
    return selected


def _map_case_skill_run_error(exc: ValueError) -> SkillRunRouteError:
    if isinstance(exc, LaunchInputValidationError):
        return SkillRunRouteError(exc.status_code, exc.detail)
    message = str(exc)
    lower = message.lower()
    if "file_id not found" in lower or "case not found" in lower:
        return SkillRunRouteError(404, _error_detail("resource_not_found", message))
    if "no access to skills" in lower:
        return SkillRunRouteError(403, _error_detail("skill_access_denied", message))
    return SkillRunRouteError(422, _error_detail("invalid_case_run_request", message))


def _validate_case_launch_input(conn: Any, payload: SkillRunCreateRequest) -> None:
    try:
        validate_launch_input_files(
            conn,
            skill_ids=_case_skill_ids_for_payload(payload),
            file_ids=list(payload.input_files or []),
            case_id=payload.case_id,
        )
    except LaunchInputValidationError as exc:
        raise SkillRunRouteError(exc.status_code, exc.detail) from exc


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
) -> dict[str, Any]:
    from app.services.patient_record_skill_input import schema_fields

    encounter_keys = {f['key'] for f in schema_fields(version or {}) if f.get('type') == 'encounter'}
    inputs: dict[str, Any] = {}
    for key, value in (payload.general_input or {}).items():
        if isinstance(value, (dict, list)) or key in encounter_keys:
            inputs[str(key)] = value
            continue
        normalized = _stringify_general_value(value)
        if normalized:
            inputs[str(key)] = normalized

    if inputs:
        if encounter_keys and payload.input_text and not any(k not in encounter_keys for k in inputs):
            inputs["input"] = str(payload.input_text).strip()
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
    if reason in ("archived", "drift_repair_required", "skill_not_active_published"):
        raise SkillRunRouteError(409, _error_detail(reason, message))
    if reason in ("install_required", "no_published_version"):
        raise SkillRunRouteError(422, _error_detail(reason, message))
    if reason == "not_published":
        raise SkillRunRouteError(422, _error_detail(reason, message))
    raise SkillRunRouteError(422, _error_detail(reason, message))


def _format_case_progress_text(event: dict[str, Any]) -> str:
    event_type = str(event.get("type") or "").strip().lower()
    status = str(event.get("status") or "").strip().lower()
    label = str(event.get("label") or event.get("node") or "").strip() or "病例运行"
    detail = _normalize_text(event.get("detail"))

    if event_type == "complete":
        if status == "cancelled":
            return "病例运行已取消。"
        return "病例运行已完成，可在 run 详情中查看结构化结果与报告。"
    if event_type == "error":
        return f"病例运行失败：{detail or '请查看运行详情。'}"
    if status == "queued":
        return "病例运行已进入队列。"
    if status == "cancel_requested":
        return "病例运行正在取消。"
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
        _validate_case_request(payload, skill=skill)
        _validate_case_launch_input(conn, payload)
        review_payload, case_id_override = _build_case_review_request(
            conn,
            payload,
            user_id=user_id,
            is_admin=is_admin,
        )
        try:
            run_id, _status = await create_review_queued(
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
        version_id=str(payload.skill_version_id or "").strip() or None,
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
            supplementary_files=[f.model_dump(exclude_none=True) for f in payload.supplementary_files],
            case_id=payload.case_id,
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


async def create_skill_run(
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
    _assert_chart_qc_case_scope(skill, runner_scope)
    if runner_scope == "general":
        return _create_general_skill_run(conn, payload, user_id=user_id, is_admin=is_admin, skill=skill)

    _validate_case_request(payload, skill=skill)
    _validate_case_launch_input(conn, payload)
    review_payload, case_id_override = _build_case_review_request(
        conn,
        payload,
        user_id=user_id,
        is_admin=is_admin,
    )
    try:
        run_id, status = await create_review_queued(
            conn,
            review_payload,
            user_id=user_id,
            role=role,
            case_id_override=case_id_override,
        )
    except ValueError as exc:
        raise _map_case_skill_run_error(exc) from exc
    if is_chart_qc_skill(skill):
        overlay = upsert_qc_run_overlay(
            conn,
            review_run_id=run_id,
            run_type="full",
            skill_id=str(skill.get("skill_id") or payload.skill_id),
            capability_type=str(skill.get("capability_type") or "chart_qc"),
        )
        write_run_manifest(overlay)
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


def list_skill_runs(
    conn: Any,
    *,
    status: str | None = None,
    review_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    keyword: str | None = None,
    skill_id: str | None = None,
    skill_version_id: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    from app.services.object_access_policy import build_object_read_where
    from app.services.review_access_policy import build_review_read_where

    case_vis_sql, case_vis_params = build_review_read_where(
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    general_vis_sql, general_vis_params = build_object_read_where(
        user_id=user_id,
        role=role,
        department=department,
        table_alias="gr",
        owner_column="user_id",
    )
    from app.services.patient_record_run_access import bound_run_read_where
    record_sql, record_params = bound_run_read_where(user_id=user_id)
    general_vis_sql = f"((NOT EXISTS (SELECT 1 FROM encounter_run_bindings b WHERE b.run_id=gr.run_id) AND {general_vis_sql}) OR {record_sql})"
    general_vis_params.extend(record_params)
    # Batch lists expose only private parent status; detail has the live item ACL.
    general_vis_sql = f"({general_vis_sql} AND (NOT EXISTS (SELECT 1 FROM workflow_v2_iteration_items bi WHERE bi.parent_run_id=gr.run_id) OR gr.user_id=%s OR %s='admin'))"
    general_vis_params.extend([user_id, role])

    where_clauses = [
        "(srv.run_purpose = 'production_review' OR (srv.runner_scope = 'general' AND srv.run_purpose = 'pinned_skill_chat' AND gr.runtime_origin = 'internal'))",
        f"((srv.runner_scope = 'case' AND {case_vis_sql}) OR (srv.runner_scope = 'general' AND {general_vis_sql}))",
        "(srv.runner_scope <> 'general' OR gr.parent_run_id IS NULL)",
        "COALESCE(rr.external_run_id, gr.external_run_id) IS NULL",
    ]
    params: list[Any] = [*case_vis_params, *general_vis_params]

    if skill_id:
        where_clauses.append("srv.skill_id = %s")
        params.append(skill_id)
    if skill_version_id:
        where_clauses.append("srv.skill_version_id = %s")
        params.append(skill_version_id)
    if status:
        where_clauses.append("srv.status = %s")
        params.append(status)
    if review_type:
        where_clauses.append("(srv.runner_scope = 'case' AND rr.review_types_json LIKE %s)")
        params.append(f'%"{review_type}"%')
    if date_from:
        where_clauses.append("srv.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_clauses.append("srv.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)
    if keyword:
        like_value = f"%{keyword}%"
        if role == "admin":
            where_clauses.append(
                """
                (
                    srv.run_id LIKE %s
                    OR (srv.runner_scope = 'case' AND rc.case_name LIKE %s)
                    OR (srv.runner_scope = 'case' AND rc.patient_id_masked LIKE %s)
                    OR (srv.runner_scope = 'general' AND (COALESCE(s.skill_name, '') LIKE %s OR COALESCE(s.skill_code, '') LIKE %s))
                )
                """
            )
            params.extend([like_value, like_value, like_value, like_value, like_value])
        else:
            where_clauses.append(
                """
                (
                    srv.run_id LIKE %s
                    OR (srv.runner_scope = 'case' AND rr.owner_user_id = %s AND rc.case_name LIKE %s)
                    OR (srv.runner_scope = 'general' AND (COALESCE(s.skill_name, '') LIKE %s OR COALESCE(s.skill_code, '') LIKE %s))
                )
                """
            )
            params.extend([like_value, user_id, like_value, like_value, like_value])

    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    base_sql = """
        FROM skill_runs_view srv
        LEFT JOIN review_runs rr ON rr.run_id = srv.run_id
        LEFT JOIN review_cases rc ON rc.case_id = rr.case_id
        LEFT JOIN general_runs gr ON gr.run_id = srv.run_id
        LEFT JOIN skills s ON s.skill_id = srv.skill_id
    """

    total_row = fetch_one(conn, f"SELECT COUNT(1) AS total {base_sql}{where_sql}", tuple(params))
    total = int(total_row.get("total") or 0) if total_row else 0
    offset = max(page - 1, 0) * page_size

    rows = fetch_all(
        conn,
        f"""
        SELECT
            srv.run_id,
            srv.runner_scope,
            srv.skill_id AS primary_skill_id,
            COALESCE(s.skill_name, '') AS skill_name,
            COALESCE(s.skill_code, '') AS skill_code,
            rr.case_id,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(NULLIF(rc.case_name, ''), CONCAT('共享分析 #', LEFT(srv.run_id, 6)))
                ELSE COALESCE(NULLIF(s.skill_name, ''), s.skill_code, srv.skill_id, srv.run_id)
            END AS case_name,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(NULLIF(rc.case_name, ''), CONCAT('共享分析 #', LEFT(srv.run_id, 6)))
                ELSE COALESCE(NULLIF(s.skill_name, ''), '能力运行')
            END AS display_title,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(rc.patient_id_masked, '-')
                ELSE '能力运行'
            END AS display_subtitle,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(rc.patient_id_masked, '-')
                ELSE COALESCE(s.skill_code, 'GENERAL')
            END AS patient_id_masked,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(rr.review_types_json, '[]')
                ELSE '[]'
            END AS review_types_json,
            srv.status,
            CASE
                WHEN srv.runner_scope = 'case' THEN rr.result_schema_version
                ELSE NULL
            END AS result_schema_version,
            CASE
                WHEN srv.runner_scope = 'case' THEN COALESCE(rr.final_outcome, '')
                ELSE ''
            END AS final_outcome,
            srv.created_at,
            srv.duration_ms,
            COALESCE(rr.owner_user_id, gr.user_id, 'system') AS operator
        {base_sql}
        {where_sql}
        ORDER BY srv.created_at DESC
        LIMIT %s OFFSET %s
        """,
        tuple([*params, page_size, offset]),
    )

    for row in rows:
        row["review_types"] = loads_json(row.pop("review_types_json"), [])
    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _normalize_general_run_detail(detail: dict[str, Any], skill_meta: dict[str, Any] | None) -> dict[str, Any]:
    analysis_result: dict[str, Any] = {
        "output": detail.get("output"),
        "artifacts": detail.get("artifacts", []),
        "warnings": detail.get("warnings", []),
    }
    if detail.get("output_object") is not None:
        analysis_result["output_object"] = detail.get("output_object")
    trace = detail.get("trace")
    if isinstance(trace, dict) and trace.get("evidence_floor") is not None:
        analysis_result["evidence_floor"] = trace["evidence_floor"]
    elif isinstance(detail.get("output_object"), dict) and detail["output_object"].get("evidence_floor"):
        analysis_result["evidence_floor"] = detail["output_object"]["evidence_floor"]
    elif isinstance(detail.get("output_object"), dict) and detail["output_object"].get("schema_version") == "evidence_floor/v1":
        analysis_result["evidence_floor"] = detail["output_object"]
    if isinstance(trace, dict) and trace.get("patient_record_report") is not None:
        analysis_result["patient_record_report"] = trace["patient_record_report"]
    if detail.get("output_file") is not None:
        analysis_result["output_file"] = detail.get("output_file")

    return {
        "run_id": detail["run_id"],
        "runner_scope": "general",
        "status": detail["status"],
        "primary_skill_id": detail.get("skill_id"),
        "skill_scope": "general",
        "ability_kind": _normalize_ability_kind(skill_meta),
        "capability_type": (skill_meta or {}).get("capability_type"),
        "result_schema_version": None,
        "case_snapshot_version": None,
        "analysis_result": analysis_result,
        "skill_version_snapshot": detail.get("skill_version_snapshot"),
        "inputs": detail.get("inputs"),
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
        # Raw runtime events are intentionally not embedded in the ordinary
        # detail projection. Product clients use /progress; authorized
        # diagnostics use the separately gated /events endpoint.
        "events": [],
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


def _load_skill_run_base_row(conn: Any, run_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, skill_id, status, owner_user_id, user_id, cancel_requested_at
        FROM production_skill_runs_view
        WHERE run_id = %s
        """,
        (run_id,),
    )


def _ensure_case_skill_run_base(conn: Any, run_id: str) -> dict[str, Any]:
    base_row = _load_skill_run_base_row(conn, run_id)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")
    if str(base_row.get("runner_scope") or "") == "general":
        raise SkillRunRouteError(
            409,
            _error_detail("general_run_unsupported", "该操作当前仅支持 case run"),
        )
    return base_row


def _ensure_case_skill_run_access(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
    base_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if base_row is None:
        _ensure_case_skill_run_base(conn, run_id)
    elif str(base_row.get("runner_scope") or "") == "general":
        raise SkillRunRouteError(
            409,
            _error_detail("general_run_unsupported", "该操作当前仅支持 case run"),
        )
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

    review_row = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    if not review_row:
        raise SkillRunRouteError(404, "skill run not found")
    return review_row


def _derive_case_detail_status(review_row: dict[str, Any], progress: dict[str, Any] | None) -> str:
    persisted_status = str(review_row.get("status") or "queued").strip() or "queued"
    if persisted_status in {"success", "partial_failed", "failed", "blocked", "cancelled"}:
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
    if last_status in {"success", "partial_failed", "failed", "blocked"}:
        return last_status
    return "running"


def _normalize_case_run_detail(
    review_row: dict[str, Any],
    skill_meta: dict[str, Any] | None,
    *,
    progress: dict[str, Any] | None = None,
    audit_row: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    case_snapshot_version = review_row.get("case_snapshot_version")
    if case_snapshot_version is not None:
        try:
            case_snapshot_version = int(case_snapshot_version)
        except (TypeError, ValueError):
            case_snapshot_version = None
    normalized_events = list(events or [])

    trace, trace_version = parse_review_run_trace_view(review_row, audit_row=audit_row)

    detail = {
        "run_id": review_row["run_id"],
        "runner_scope": str(review_row.get("runner_scope") or "case"),
        "status": _derive_case_detail_status(review_row, progress),
        "final_outcome": review_row.get("final_outcome"),
        "primary_skill_id": _extract_primary_skill_id(review_row),
        "skill_scope": _normalize_skill_scope(skill_meta),
        "ability_kind": _normalize_ability_kind(skill_meta),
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
    return normalize_chart_qc_0519_public_detail(detail)


async def cancel_skill_run(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    base_row = _load_skill_run_base_row(conn, run_id)
    if not base_row:
        base_row = _pinned_chat_read_base(conn, run_id)
    if not base_row:
        base_row = _scheduled_read_base(conn, run_id)
    if not base_row:
        base_row = _batch_trial_base(conn, run_id)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    if str(base_row.get("runner_scope") or "") == "general":
        from app.services.batch_check_service import cancel_batch
        batch_row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
        if loads_json((batch_row or {}).get('inputs_json'), {}).get('_table_review'):
            from app.services.table_review_service import cancel_table
            return cancel_table(conn, run_id, user_id=user_id)
        if loads_json((batch_row or {}).get('inputs_json'), {}).get('_batch_check'):
            return cancel_batch(conn, run_id, user_id=user_id)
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
        if role != 'admin' and str(base_row.get('owner_user_id') or base_row.get('user_id') or '') != user_id:
            raise SkillRunRouteError(403, "can only cancel your own runs")
        from app.services.general_run_lifecycle_service import request_cancel_cascade
        from app.services.general_run_event_service import append_general_run_event

        row = fetch_one(conn, "SELECT status, cancel_requested_at FROM general_runs WHERE run_id=%s", (run_id,))
        if row and row['status'] in ('queued', 'running') and not row.get('cancel_requested_at'):
            # Persist intent for workflows and any children through their existing checks.
            request_cancel_cascade(conn, run_id, reason='user_stop')
            stopped = fetch_one(conn, """UPDATE general_runs
                SET status='cancelled', ended_at=%s, error_text='user_stop'
                WHERE run_id=%s AND status='queued' RETURNING run_id""", (utc_now_iso(), run_id))
            if stopped:
                append_general_run_event(conn, run_id, event_type='run_progress',
                                         status='cancelled', label='已取消', detail='user_stop')
            conn.commit()
        current = fetch_one(conn, "SELECT status, cancel_requested_at FROM general_runs WHERE run_id=%s", (run_id,)) or row or {}
        return {'run_id': run_id, 'runner_scope': 'general',
                'status': current.get('status'), 'cancel_requested': bool(current.get('cancel_requested_at'))}

    review_row = _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        base_row=base_row,
    )
    if role != "admin" and str(review_row.get("owner_user_id") or "") != user_id:
        raise SkillRunRouteError(403, "can only cancel your own analysis runs")

    current_status = str(review_row.get("status") or "").strip() or "queued"
    already_requested = bool(str(review_row.get("cancel_requested_at") or "").strip())
    if current_status in {"success", "partial_failed", "failed", "blocked", "cancelled"}:
        return {
            "run_id": run_id,
            "runner_scope": "case",
            "status": current_status,
            "cancel_requested": bool(review_row.get("cancel_requested_at")),
        }

    requested_at = utc_now_iso()
    won_cancel = bool(fetch_one(
        conn,
        """
        UPDATE review_runs
        SET cancel_requested_at = %s
        WHERE run_id = %s
          AND cancel_requested_at IS NULL
          AND status NOT IN (%s, %s, %s, %s, %s)
        RETURNING run_id
        """,
        (requested_at, run_id, "success", "partial_failed", "failed", "blocked", "cancelled"),
    ))
    if won_cancel:
        await _abort_review_workflow_job(get_settings().redis_url, run_id)

    refreshed = fetch_one(
        conn,
        "SELECT run_id, status, cancel_requested_at FROM review_runs WHERE run_id = %s",
        (run_id,),
    ) or {}
    refreshed_status = str(refreshed.get("status") or current_status).strip() or current_status
    refreshed_cancel_requested = bool(str(refreshed.get("cancel_requested_at") or "").strip())

    if not won_cancel:
        return {
            "run_id": run_id,
            "runner_scope": "case",
            "status": (
                "cancel_requested"
                if refreshed_cancel_requested and refreshed_status not in {"success", "partial_failed", "failed", "blocked", "cancelled"}
                else refreshed_status
            ),
            "cancel_requested": refreshed_cancel_requested or already_requested,
        }

    if refreshed_status in {"enqueueing", "queued"}:
        execute(
            conn,
            """
            UPDATE review_runs
            SET status = %s,
                ended_at = %s
            WHERE run_id = %s
              AND status IN (%s, %s)
            """,
            ("cancelled", requested_at, run_id, "enqueueing", "queued"),
        )
        append_review_run_event(
            conn,
            run_id,
            event_type="cancelled",
            status="cancelled",
            label="已取消",
            payload={"type": "complete", "status": "cancelled", "node": "__complete__"},
        )
        record_review_cancelled_broadcast(conn, run_id, created_at=requested_at)
        conn.commit()
        await asyncio.to_thread(push_complete, run_id, "cancelled")
        return {
            "run_id": run_id,
            "runner_scope": "case",
            "status": "cancelled",
            "cancel_requested": True,
        }

    if not refreshed_cancel_requested:
        refreshed = fetch_one(
            conn,
            "SELECT run_id, status, cancel_requested_at FROM review_runs WHERE run_id = %s",
            (run_id,),
        ) or refreshed

    if not already_requested:
        append_review_run_event(
            conn,
            run_id,
            event_type="cancel_requested",
            status="cancel_requested",
            label="取消中",
            payload={"status": "cancel_requested", "node": "__cancel_requested__"},
        )
        conn.commit()
        await asyncio.to_thread(
            push_event,
            run_id,
            ProgressEvent(node="__cancel_requested__", status="cancel_requested", label="取消中"),
        )
    return {
        "run_id": run_id,
        "runner_scope": "case",
        "status": refreshed_status,
        "cancel_requested": True,
    }


def get_case_skill_run_review_detail(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    detail = get_review_detail(
        conn,
        run_id,
        current_user_id=user_id,
        current_user_role=role,
        current_user_department=department,
        current_user_is_department_head=is_department_head,
    )
    if not detail:
        raise SkillRunRouteError(404, "skill run not found")
    return detail


async def retry_case_skill_run(
    conn: Any,
    run_id: str,
    *,
    reason: str,
    user_id: str,
    role: str,
) -> dict[str, Any]:
    run_row = fetch_one(conn, "SELECT owner_user_id FROM review_runs WHERE run_id = %s", (run_id,))
    if not run_row:
        raise SkillRunRouteError(404, "skill run not found")
    if role != "admin" and run_row.get("owner_user_id") != user_id:
        raise SkillRunRouteError(403, "can only retry your own analysis runs")
    try:
        validate_retry_launch_input_files(conn, run_id)
        new_run_id, status = await retry_review_queued(
            conn,
            run_id,
            reason=reason,
            user_id=user_id,
            role=role,
        )
    except LaunchInputValidationError as exc:
        raise SkillRunRouteError(exc.status_code, exc.detail) from exc
    except ValueError as exc:
        raise SkillRunRouteError(400, str(exc)) from exc
    return {"run_id": new_run_id, "status": status, "runner_scope": "case"}


async def retry_case_skill_run_attempt(
    conn: Any,
    run_id: str,
    case_skill_run_id: str,
    *,
    reason: str,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    review_row = _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    if role != "admin" and str(review_row.get("owner_user_id") or "") != user_id:
        raise SkillRunRouteError(403, "can only retry your own analysis runs")
    current_status = str(review_row.get("status") or "").strip()
    if current_status not in {"failed", "partial_failed", "success"}:
        raise SkillRunRouteError(
            409,
            _error_detail("review_not_retryable", "review must be terminal before retrying a skill"),
        )

    try:
        new_attempt = create_retry_case_skill_run_attempt(conn, run_id, case_skill_run_id)
    except ValueError as exc:
        raise SkillRunRouteError(400, str(exc)) from exc

    queued_at = utc_now_iso()
    execute(
        conn,
        """
        UPDATE review_runs
           SET status = %s,
               enqueued_at = %s,
               ended_at = NULL,
               error_text = NULL,
               cancel_requested_at = NULL
         WHERE run_id = %s
        """,
        ("queued", queued_at, run_id),
    )
    append_review_run_event(
        conn,
        run_id,
        event_type="skill_retry_queued",
        status="queued",
        label="技能重跑已排队",
        detail=reason[:500] if reason else None,
        payload={
            "type": "skill_retry_queued",
            "status": "queued",
            "case_skill_run_id": new_attempt["case_skill_run_id"],
            "supersedes_case_skill_run_id": case_skill_run_id,
            "skill_id": new_attempt["skill_id"],
            "capability_type": new_attempt["capability_type"],
            "attempt_no": new_attempt["attempt_no"],
            "reason": reason,
        },
    )
    conn.commit()
    try:
        await _enqueue_review_workflow_job(
            get_settings().redis_url,
            run_id,
            job_id=f"{run_id}:retry:{new_attempt['case_skill_run_id']}",
        )
    except Exception as exc:
        execute(
            conn,
            "UPDATE review_runs SET status = %s, error_text = %s WHERE run_id = %s",
            ("failed", str(exc)[:500], run_id),
        )
        conn.commit()
        raise SkillRunRouteError(500, _error_detail("retry_enqueue_failed", str(exc)[:500])) from exc
    await asyncio.to_thread(
        push_event,
        run_id,
        ProgressEvent(node="__skill_retry_queued__", status="queued", label="技能重跑已排队"),
    )
    return {
        "run_id": run_id,
        "status": "queued",
        "runner_scope": "case",
        "case_skill_run": new_attempt,
    }


def approve_case_skill_run(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    run = fetch_one(
        conn,
        "SELECT run_id, owner_user_id, department_id, status, approval_status "
        "FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    if not run:
        raise SkillRunRouteError(404, "skill run not found")
    if not is_department_head:
        raise SkillRunRouteError(403, "not_department_head")
    if run.get("owner_user_id") == user_id:
        raise SkillRunRouteError(403, "cannot_approve_own_run")
    if not department or department != run.get("department_id"):
        raise SkillRunRouteError(403, "access_denied")
    if run.get("status") != "success":
        raise SkillRunRouteError(409, "run_not_success")
    if run.get("approval_status") != "pending":
        raise SkillRunRouteError(409, "not_pending_approval")

    execute(
        conn,
        "UPDATE review_runs SET approval_status = 'approved', approved_by = %s, approved_at = %s WHERE run_id = %s",
        (user_id, utc_now_iso(), run_id),
    )
    return {"run_id": run_id, "approval_status": "approved", "runner_scope": "case"}


def set_case_skill_run_visibility(
    conn: Any,
    run_id: str,
    *,
    visibility_scope: str,
    user_id: str,
    role: str,
) -> dict[str, Any]:
    if visibility_scope not in {"user", "shared", "system"}:
        raise SkillRunRouteError(400, f"invalid visibility_scope: {visibility_scope}")
    row = fetch_one(
        conn,
        "SELECT run_id, owner_user_id FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    if not row:
        raise SkillRunRouteError(404, "skill run not found")
    if row.get("owner_user_id") != user_id and role != "admin":
        raise SkillRunRouteError(403, "not owner of this review")
    if visibility_scope == "system" and role != "admin":
        raise SkillRunRouteError(403, "system_visibility_admin_only")
    execute(
        conn,
        "UPDATE review_runs SET visibility_scope = %s WHERE run_id = %s",
        (visibility_scope, run_id),
    )
    return {"run_id": run_id, "visibility_scope": visibility_scope, "runner_scope": "case"}


def export_case_skill_run_report(
    conn: Any,
    run_id: str,
    *,
    fmt: str,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> tuple[str | bytes, str]:
    _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    run = fetch_one(conn, "SELECT status, approval_status FROM review_runs WHERE run_id = %s", (run_id,))
    if not run or run.get("status") != "success":
        raise SkillRunRouteError(409, "run_not_exportable")
    if run.get("approval_status") == "pending":
        raise SkillRunRouteError(409, "pending_approval")
    try:
        return export_report(conn, run_id, fmt, current_user_id=user_id, current_user_role=role)
    except ValueError as exc:
        status = 501 if "not yet implemented" in str(exc) else 404
        raise SkillRunRouteError(status, str(exc)) from exc


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def get_chart_qc_0603_recognition_detail(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    review_row = _ensure_case_skill_run_access(
        conn,
        run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    analysis_result = _as_record(loads_json(review_row.get("analysis_result_json"), {}))
    chart_result = _as_record(analysis_result.get("chart_qc_0603_result"))
    case_id = str(review_row.get("case_id") or "")
    map_record = load_current_medical_record_map(conn, case_id=case_id) if case_id else None
    map_json = _as_record((map_record or {}).get("map_json"))
    map_meta = {
        "status": (map_record or {}).get("status") or "not_found",
        "source_run_id": (map_record or {}).get("source_run_id"),
        "updated_at": (map_record or {}).get("updated_at"),
        "created_at": (map_record or {}).get("created_at"),
        "error_text": (map_record or {}).get("error_text"),
        "warnings": (map_record or {}).get("warnings") or [],
        "is_current_run_source": bool(map_record and str(map_record.get("source_run_id") or "") == run_id),
    }
    return {
        "run_id": run_id,
        "case_id": case_id or None,
        "result_schema_version": review_row.get("result_schema_version"),
        "final_outcome": review_row.get("final_outcome"),
        "map_record": map_meta,
        "medical_record_map": {
            "schema_version": map_json.get("schema_version"),
            "contract_id": map_json.get("contract_id"),
            "source": map_json.get("source"),
            "generated_at": map_json.get("generated_at"),
            "section_schema_hash": map_json.get("section_schema_hash"),
            "counts": map_json.get("counts") or {},
            "generation_stats": map_json.get("generation_stats") or {},
            "documents": map_json.get("documents") or [],
            "document_inventory": map_json.get("document_inventory") or [],
            "possible_case_features": map_json.get("possible_case_features") or {},
            "case_features": map_json.get("case_features") or {},
            "extracted_facts": map_json.get("extracted_facts") or [],
            "qc_ready_facts": map_json.get("qc_ready_facts") or [],
            "timeline": map_json.get("timeline") or [],
            "warnings": map_json.get("warnings") or [],
        },
        "chart_qc_0603_result": {
            "counts": chart_result.get("counts") or {},
            "performance": chart_result.get("performance") or {},
            "overall_summary": chart_result.get("overall_summary"),
        },
    }


def _batch_trial_base(conn, run_id):
    row = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id=%s AND run_purpose='studio_eval'", (run_id,))
    if row and loads_json(row.get('inputs_json'), {}).get('_batch_check'):
        return {**row, 'runner_scope': 'general'}
    return None


def _scheduled_read_base(conn: Any, run_id: str) -> dict[str, Any] | None:
    # Schedule executions have their own purpose; keep production lists intact.
    # Every caller still applies the existing object ACL.
    return fetch_one(conn, """
        SELECT run_id, 'general' AS runner_scope, skill_id, status, run_purpose, user_id, cancel_requested_at
        FROM general_runs WHERE run_id=%s AND run_purpose='scheduled_task'
          AND scheduled_task_id IS NOT NULL AND runtime_origin='internal' AND external_run_id IS NULL
    """, (run_id,))


def _pinned_chat_read_base(conn: Any, run_id: str) -> dict[str, Any] | None:
    """The fixed-capability chat entry is a formal run; keep external runs separate.

    This only selects a read target. Each caller still applies the existing
    object ACL (and events additionally require technical access).
    """
    return fetch_one(conn, """
        SELECT run_id, 'general' AS runner_scope, skill_id, status, run_purpose, user_id, cancel_requested_at
        FROM general_runs
        WHERE run_id = %s AND run_purpose = 'pinned_skill_chat'
          AND runtime_origin = 'internal' AND external_run_id IS NULL
    """, (run_id,))


def get_skill_run_detail(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    base_row = fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, skill_id, status
        FROM production_skill_runs_view
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not base_row:
        base_row = _pinned_chat_read_base(conn, run_id)
    if not base_row:
        base_row = _scheduled_read_base(conn, run_id)
    if not base_row:
        base_row = _batch_trial_base(conn, run_id)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    if str(base_row.get("runner_scope") or "") == "general":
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
            raise SkillRunRouteError(403, acl_error if str(acl_error).startswith("SUPPLEMENT_") else "access denied")

        detail = ({**base_row, 'inputs': loads_json(base_row['inputs_json'], {})}
                  if base_row.get('inputs_json') else
                  get_general_task(conn, run_id, include_pinned_chat=True)
                  if base_row.get('run_purpose') == 'pinned_skill_chat' else
                  get_general_task(conn, run_id, include_scheduled=True)
                  if base_row.get('run_purpose') == 'scheduled_task' else get_general_task(conn, run_id))
        if not detail:
            raise SkillRunRouteError(404, "skill run not found")
        skill_meta = _load_skill_route_meta(conn, str(detail.get("skill_id") or ""))
        normalized = _normalize_general_run_detail(detail, skill_meta)
        report = normalized.get('analysis_result', {}).get('output_object')
        if isinstance(report,dict) and report.get('schema_version') == 'check_items/v1':
            from app.services.common_result_exit_service import verify_submission
            from app.services.check_items_contract import validate_saved
            result=dict(output=detail.get('output'),output_object=report,trace=loads_json(detail.get('trace_json'),{}) or detail.get('trace') or {})
            if not verify_submission(result,run_id=run_id,version_id=detail.get('skill_version_id'),original_input=detail.get('inputs'),check_input=True):
                raise SkillRunRouteError(409,'check_items_submission_invalid')
            validate_saved(report)
            from copy import deepcopy
            from app.services.patient_record_report_presentation import record_identity
            view=deepcopy(report)
            if report.get('table_review_contract') == 'frozen_table_items_v1':
                normalized['analysis_result']['output_object']=view
            else:
                view['record_identity']=record_identity(conn,report['encounter_ref']['version_id'])
                normalized['analysis_result']['patient_record_report_view']=view
                normalized['analysis_result']['patient_record_report']={'step':'check_items_contract','status':'success'}
        elif isinstance(report, dict) and report.get('encounter_ref') and 'facts' in report and 'issues' in report:
            from copy import deepcopy
            report = deepcopy(report)
            from app.services.patient_record_report_presentation import record_identity, issue_fields
            report['record_identity'] = record_identity(conn, report['encounter_ref']['version_id'])
            for issue in report['issues']:
                issue['display_fields'] = issue_fields(report, issue)
            normalized['analysis_result']['patient_record_report_view'] = report
        if (detail.get('inputs') or {}).get('_batch_check'):
            from app.services.batch_check_service import summary
            normalized['analysis_result'] = {'batch_check_summary': summary(conn, run_id, user_id=user_id)}
        if (detail.get('inputs') or {}).get('_table_review'):
            from app.services.table_review_service import summary as table_summary
            normalized['analysis_result'] = {'table_review_summary': table_summary(conn, run_id, user_id=user_id)}
        from app.services.patient_record_run_access import bound_run_version_status
        version_status = bound_run_version_status(conn, run_id)
        if version_status:
            normalized['analysis_result']['record_version_status'] = version_status
        return normalized

    review_row = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))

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
    return _normalize_case_run_detail(
        review_row,
        skill_meta,
        progress=progress,
        audit_row=audit_row,
        events=[],
    )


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
    base_row = fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, skill_id
        FROM production_skill_runs_view
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not base_row:
        base_row = _pinned_chat_read_base(conn, run_id)
    if not base_row:
        base_row = _scheduled_read_base(conn, run_id)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    if str(base_row.get("runner_scope") or "") == "general":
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
        if not check_run_technical_access(
            conn, base_row=base_row, user_id=user_id, role=role
        ):
            raise SkillRunRouteError(403, "technical run events require ability author or admin")
        return {
            "runner_scope": "general",
            "technical_access": True,
            "items": list_general_run_events(conn, run_id, after_seq=after_seq),
        }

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

    if not check_run_technical_access(
        conn, base_row=base_row, user_id=user_id, role=role
    ):
        raise SkillRunRouteError(403, "technical run events require ability author or admin")

    items = _normalize_case_progress_events(run_id, after_seq)
    if not items:
        items = list_review_run_events(conn, run_id, after_seq=after_seq)
    return {"runner_scope": "case", "technical_access": True, "items": items}


def check_run_technical_access(
    conn: Any,
    *,
    base_row: dict[str, Any],
    user_id: str,
    role: str,
) -> bool:
    """Second gate applied only after the run resource ACL has passed."""
    if base_row.get('runner_scope') == 'general':
        from app.services.patient_record_run_access import bound_run_read_access
        bound, error = bound_run_read_access(conn, base_row['run_id'], user_id)
        if bound:
            return error is None
    if str(role or "") == "admin":
        return True
    skill_id = str(base_row.get("skill_id") or "").strip()
    if not skill_id:
        return False
    owner = fetch_one(
        conn,
        "SELECT owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not owner:
        return False
    owner_id = str(owner.get("owner_user_id") or owner.get("updated_by") or "").strip()
    return bool(owner_id and owner_id == str(user_id or ""))


_PROGRESS_TERMINAL_STATUSES = {"done", "success", "succeeded", "failed", "error", "cancelled", "blocked"}
_PROGRESS_ACTIVE_STATUSES = {"running", "progress", "start", "queued", "enqueueing"}
_PROGRESS_SUCCESS_RUN_STATUSES = {"success", "succeeded", "done", "completed"}


def _progress_text(value: Any) -> str:
    return str(value or "").strip() if value is not None else ""


def _progress_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _progress_status_key(value: Any) -> str:
    return _progress_text(value).lower()


def _progress_category(event_type: str) -> str:
    if event_type == "llm_round_started":
        return "llm"
    if event_type in {"tool_call_started", "tool_call_finished", "tool_call_failed", "tool_call"}:
        return "tool"
    if event_type == "artifact_collected":
        return "artifact"
    if event_type == "required_coverage_failed":
        return "validation"
    if event_type in {"workflow_node_started", "workflow_node_finished", "workflow_node_retry"}:
        return "workflow"
    if event_type in {
        "queued",
        "enqueueing",
        "started",
        "skill_started",
        "completed",
        "complete",
        "skill_succeeded",
        "cancelled_broadcast",
    }:
        return "system"
    if event_type in {"start", "done", "error", "skip"}:
        return "workflow"
    return "unknown"


def _progress_default_title(event: dict[str, Any]) -> str:
    event_type = _progress_text(event.get("event_type")) or "unknown"
    payload = _progress_payload(event)
    if event_type == "llm_round_started":
        return "正在规划下一步"
    if event_type == "tool_call_started":
        return "正在调用工具"
    if event_type == "tool_call_finished":
        return "工具调用完成"
    if event_type == "tool_call_failed":
        return "工具调用失败"
    if event_type == "artifact_collected":
        return "已生成结果文件"
    if event_type == "required_coverage_failed":
        return "必查覆盖观察失败"
    if event_type == "workflow_node_started":
        return f"正在执行{_progress_text(event.get('label')) or '工作流步骤'}"
    if event_type == "workflow_node_retry":
        return f"正在重试{_progress_text(event.get('label')) or '工作流步骤'}"
    if event_type == "workflow_node_finished":
        label = _progress_text(event.get("label")) or "工作流步骤"
        status = _progress_status_key(event.get("status"))
        return f"{label}{'执行失败' if status in {'failed', 'error'} else '已完成'}"
    if event_type in {"queued", "enqueueing"}:
        return _progress_text(event.get("label")) or "排队中"
    if event_type in {"started", "skill_started"}:
        return _progress_text(event.get("label")) or "开始执行"
    if event_type in {"completed", "complete"}:
        return "运行完成"
    if event_type == "skill_succeeded":
        return _progress_text(event.get("label")) or "技能运行完成"
    if event_type in {"start", "done", "error", "skip"}:
        return (
            _progress_text(event.get("label"))
            or _progress_text(payload.get("label"))
            or _progress_text(payload.get("node"))
            or _progress_text(payload.get("step"))
            or "执行临床流程"
        )
    return _progress_text(event.get("label")) or "执行事件"


def _normalize_progress_event(event: dict[str, Any]) -> dict[str, Any]:
    payload = _progress_payload(event)
    event_type = _progress_text(event.get("event_type")) or "unknown"
    display_title = _progress_text(payload.get("display_title"))
    display_summary = _progress_text(payload.get("display_summary"))
    return {
        "event_id": event.get("event_id"),
        "run_id": event.get("run_id"),
        "seq": int(event.get("seq") or 0),
        "event_type": event_type,
        "status": _progress_text(event.get("status")) or "progress",
        "category": _progress_category(event_type),
        "group": _progress_group(event_type, payload),
        "title": display_title or _progress_default_title(event),
        "summary": display_summary or None,
        "created_at": event.get("created_at"),
    }


def _progress_group(event_type: str, payload: dict[str, Any]) -> str:
    category = _progress_category(event_type)
    if category == "workflow":
        node_id = _progress_text(payload.get("node_id"))
        iteration_index = payload.get("iteration_index")
        if node_id:
            opaque_scope = f"{node_id}:{iteration_index if iteration_index is not None else 'root'}"
            digest = hashlib.sha256(opaque_scope.encode("utf-8")).hexdigest()[:12]
            return f"workflow_step:{digest}"
    return {
        "llm": "reasoning",
        "tool": "tool_activity",
        "workflow": "workflow_steps",
        "artifact": "results",
        "validation": "validation",
        "system": "run_state",
    }.get(category, "other")


def _progress_is_terminal_event(item: dict[str, Any]) -> bool:
    return (
        _progress_status_key(item.get("status")) in _PROGRESS_TERMINAL_STATUSES
        or _progress_text(item.get("event_type")) in {"completed", "complete", "skill_succeeded"}
    )


def _progress_is_active_event(item: dict[str, Any]) -> bool:
    return _progress_status_key(item.get("status")) in _PROGRESS_ACTIVE_STATUSES


def _progress_is_successful_event(item: dict[str, Any]) -> bool:
    status = _progress_status_key(item.get("status"))
    event_type = _progress_text(item.get("event_type"))
    return (
        event_type in {"completed", "complete", "skill_succeeded", "done"}
        or status in {"success", "succeeded", "done"}
    )


def _progress_priority(item: dict[str, Any]) -> int:
    status = _progress_status_key(item.get("status"))
    event_type = _progress_text(item.get("event_type"))
    if status in {"failed", "error", "cancelled", "blocked"}:
        return 800
    if event_type in {"completed", "complete", "skill_succeeded"}:
        return 700
    if event_type == "tool_call_started":
        return 600
    if event_type == "llm_round_started":
        return 550
    if event_type == "start" and _progress_is_active_event(item):
        return 520
    if event_type in {"plan", "execute", "tool_call"} and _progress_is_active_event(item):
        return 500
    if not _progress_is_terminal_event(item):
        return 300
    return 100


def _latest_progress_item(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    return max(items, key=lambda item: int(item.get("seq") or 0), default=None)


def _pick_current_progress_step(items: list[dict[str, Any]], run_status: str | None) -> dict[str, Any] | None:
    if not items:
        return None
    if _progress_status_key(run_status) in _PROGRESS_SUCCESS_RUN_STATUSES:
        completed = _latest_progress_item([
            item for item in items if _progress_text(item.get("event_type")) in {"completed", "complete", "skill_succeeded"}
        ])
        if completed:
            return completed
        successful = _latest_progress_item([item for item in items if _progress_is_successful_event(item)])
        if successful:
            return successful
    return max(
        items,
        key=lambda item: (_progress_priority(item), int(item.get("seq") or 0)),
        default=None,
    )


def get_skill_run_progress(
    conn: Any,
    run_id: str,
    *,
    after_seq: int,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
) -> dict[str, Any]:
    base_row = fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, status, skill_id
        FROM production_skill_runs_view
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not base_row:
        base_row = _pinned_chat_read_base(conn, run_id)
    if not base_row:
        base_row = _scheduled_read_base(conn, run_id)
    if not base_row:
        base_row = _batch_trial_base(conn, run_id)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    runner_scope = str(base_row.get("runner_scope") or "")
    run_status = str(base_row.get("status") or "")

    if runner_scope == "general":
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
        raw_items = list_general_run_events(conn, run_id, after_seq=after_seq)
        summary = summarize_general_run_events(conn, run_id, run_status=run_status)
        visible_items = [_normalize_progress_event(item) for item in raw_items]
        current_raw = summary.get("current_event")
        current_step = _normalize_progress_event(current_raw) if isinstance(current_raw, dict) else None
        # Advance only through rows returned by this read. A later summary can
        # observe a concurrently inserted event that was not in raw_items; if
        # its MAX(seq) moved the cursor, the client would skip that event.
        next_after_seq = max([after_seq] + [int(item.get("seq") or 0) for item in raw_items])
        event_count = int(summary.get("event_count") or 0)
    else:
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
        snapshot = get_progress(run_id) or {}
        raw_snapshot_events = snapshot.get("events") if isinstance(snapshot, dict) else []
        if isinstance(raw_snapshot_events, list) and raw_snapshot_events:
            raw_items = _normalize_case_progress_events(run_id, after_seq=0)
            all_items = [_normalize_progress_event(item) for item in raw_items]
            visible_items = [item for item in all_items if int(item.get("seq") or 0) > after_seq]
            current_step = _pick_current_progress_step(all_items, run_status)
            next_after_seq = max([after_seq] + [int(item.get("seq") or 0) for item in all_items])
            event_count = len(all_items)
        else:
            raw_items = list_review_run_events(conn, run_id, after_seq=after_seq)
            summary = summarize_review_run_events(conn, run_id, run_status=run_status)
            visible_items = [_normalize_progress_event(item) for item in raw_items]
            current_raw = summary.get("current_event")
            current_step = _normalize_progress_event(current_raw) if isinstance(current_raw, dict) else None
            next_after_seq = max([after_seq] + [int(item.get("seq") or 0) for item in raw_items])
            event_count = int(summary.get("event_count") or 0)

    technical_access = check_run_technical_access(
        conn, base_row=base_row, user_id=user_id, role=role
    )

    return {
        "run_id": run_id,
        "runner_scope": runner_scope or "case",
        "status": run_status,
        "technical_access": technical_access,
        "current_step": current_step,
        "events": visible_items,
        "next_after_seq": next_after_seq,
        "event_count": event_count,
    }
