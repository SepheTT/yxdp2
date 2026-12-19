from __future__ import annotations

from app.services.general_run_persistence import fetch_one_run_write as fetch_one


import asyncio
import hashlib
import json
from datetime import date, datetime, time, timezone
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, loads_json, utc_now_iso
from app.llm.data_stream_format import (
    format_data_part,
    format_finish,
    format_keepalive,
    format_text_delta,
)
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.general_run_event_service import list_general_run_events, summarize_general_run_events
from app.services.general_task_service import create_general_task, get_general_task
from app.services.object_access_policy import check_object_read_access, is_workspace_trial
from app.services.run_conclusion_filters import CATEGORIES as CONCLUSION_CATEGORIES, category_sql
from app.services.launch_input_validator import (
    LaunchInputValidationError,
    validate_launch_input_files,
)
from app.services.clinical_method_bundle_service import (
    CLINICAL_CASE_RUNTIME_ADAPTER,
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER,
)
from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_service import _normalize_runtime_adapter
from app.services.skill_run_service import resolve_public_run_target, stream_skill_run, validate_inputs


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


def _load_skill_route_meta(conn: Any, skill_id: str, *, version_id: str | None = None) -> dict[str, Any] | None:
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
              AND (%s::text IS NULL OR skill_version_id = %s)
            ORDER BY created_at DESC, skill_version_id DESC
            LIMIT 1
        ) AS latest ON TRUE
        WHERE s.skill_id = %s
        """,
        (version_id, version_id, skill_id),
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
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == CLINICAL_CASE_RUNTIME_ADAPTER or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent"} or domain_engine == "general":
        return "general"
    if execution_profile == "general_flexible":
        return "general"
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


_INLINE_PRESCRIPTION_JSON_KEYS = (
    "prescription_json",
    "ppi_single_json",
    "prescription_json_payload",
    "input_json",
    "payload",
)


def _skill_runtime_adapter(skill: dict[str, Any] | None) -> str:
    return str((skill or {}).get("runtime_adapter") or "").strip().lower()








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
    from app.services.run_fields import RunFieldTooLong
    if isinstance(exc, RunFieldTooLong):
        return SkillRunRouteError(422, exc.detail)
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
    chat_launch=None,
) -> dict[str, Any]:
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
            **({"chat_launch": chat_launch} if chat_launch is not None else {}),
        )
    except ValueError as exc:
        raise map_general_task_error(exc) from exc

    return {
        "run_id": result["run_id"],
        "runner_scope": "general",
        "status": result["status"],
        "primary_skill_id": payload.skill_id,
    }




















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
    if reason in ("archived", "drift_repair_required", "skill_not_active_published"):
        raise SkillRunRouteError(409, _error_detail(reason, message))
    if reason in ("install_required", "no_published_version"):
        raise SkillRunRouteError(422, _error_detail(reason, message))
    if reason == "not_published":
        raise SkillRunRouteError(422, _error_detail(reason, message))
    raise SkillRunRouteError(422, _error_detail(reason, message))






async def create_skill_run_stream(
    conn: Any,
    payload: SkillRunCreateRequest,
    *,
    user_id: str,
    is_admin: bool,
    role: str = "",
):
    skill = _load_skill_route_meta(conn, payload.skill_id, version_id=payload.skill_version_id)
    if not skill:
        raise SkillRunRouteError(404, f"skill not found: {payload.skill_id}")

    runner_scope = _resolve_runner_scope(skill)
    if runner_scope != "general":
        raise SkillRunRouteError(422, "runtime adapter is unavailable")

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
    from app.services.run_fields import RunFieldTooLong, require_fitting
    try:
        # Declared answers are checked as typed, before any stringify or strip.
        require_fitting(version, payload.general_input or {})
    except RunFieldTooLong as exc:
        raise SkillRunRouteError(422, exc.detail) from exc
    inputs = _build_general_stream_inputs(payload, version=version)
    material_policy = target.get('material_policy')
    if not inputs and material_policy is not None and not material_policy['required']:
        inputs = {'input': '按已确认要求处理绑定资料。'}
    if not inputs:
        raise SkillRunRouteError(
            422,
            _error_detail("missing_general_input", "general scope 的 /skill-runs 请求需要 input_text 或 general_input"),
        )

    try:
        require_fitting(version, inputs)  # an input_text mapped onto a declared field
    except RunFieldTooLong as exc:
        raise SkillRunRouteError(422, exc.detail) from exc
    missing = validate_inputs(version, inputs)
    if missing:
        from app.services.run_fields import missing_labels
        raise SkillRunRouteError(
            422,
            {
                "error": "missing_required_fields",
                "fields": missing,
                "message": f"缺少必填字段: {', '.join(missing_labels(version, missing))}",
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
    chat_launch=None,
) -> dict[str, Any]:
    skill = _load_skill_route_meta(conn, payload.skill_id, version_id=payload.skill_version_id)
    if not skill:
        raise SkillRunRouteError(404, f"skill not found: {payload.skill_id}")

    runner_scope = _resolve_runner_scope(skill)
    if runner_scope != "general":
        raise SkillRunRouteError(422, "runtime adapter is unavailable")
    if payload.chat_origin is not None and chat_launch is None:
        from app.services.chat_skill_run_service import validate_chat_origin
        from app.services.patient_record_run_context import load_user
        if payload.runtime_options.stream or payload.case_id:
            raise SkillRunRouteError(422, 'chat_skill_run_general_nonstream_required')
        chat_launch = validate_chat_origin(conn, payload.chat_origin, actor=load_user(conn, user_id),
            requested_skill_id=payload.skill_id, requested_version_id=payload.skill_version_id,
            launch_kind='general', business_request=payload.model_dump(exclude={'chat_origin'}))
    if chat_launch is not None:
        from app.services.chat_skill_run_service import lock_and_replay_chat_launch
        replay = lock_and_replay_chat_launch(conn, chat_launch)
        if replay is not None:
            return {**replay, 'runner_scope': 'general', 'primary_skill_id': payload.skill_id}
    return _create_general_skill_run(conn, payload, user_id=user_id, is_admin=is_admin, skill=skill,
                                     **({'chat_launch': chat_launch} if chat_launch is not None else {}))


# The conclusion a run list shows: the author result (latest human edit first, platform state over the
# arranged conclusion), else an older result's own overall verdict; batches are marked as batches.
RUN_LIST_FROM = "FROM general_runs gr LEFT JOIN skills s ON s.skill_id=gr.skill_id"
# The wrapper can finish while some ledger entries remain unfinished. Read
# only execution/completion states here, never child report content.
RUN_LIST_COMPLETION_STATE_SQL = """(CASE WHEN gr.status='success' AND EXISTS (
    SELECT 1 FROM workflow_v2_iteration_items batch_item
    LEFT JOIN general_runs child ON child.parent_run_id=gr.run_id AND child.run_id=COALESCE(
        batch_item.child_run_id,
        CASE WHEN batch_item.profile='user_table_review/v1' THEN COALESCE(
            batch_item.result_json::json->'result'->>'child_run_id',
            batch_item.result_json::json->'child_run'->>'run_id') END)
    WHERE batch_item.parent_run_id=gr.run_id AND batch_item.profile IN ('encounter_batch_v1', 'user_table_review/v1')
      AND (COALESCE(child.status, batch_item.status) IN
        ('pending', 'enqueueing', 'queued', 'running', 'cancel_requested', 'failed', 'cancelled', 'blocked', 'partial_failed', 'stopped')
        OR child.completion_state='incomplete')
) THEN 'incomplete' ELSE gr.completion_state END)"""
RUN_CONCLUSION_SQL = '''CASE
  WHEN EXISTS (SELECT 1 FROM workflow_v2_iteration_items bi WHERE bi.parent_run_id=gr.run_id
               AND bi.profile IN ('user_table_review/v1','encounter_batch_v1')) THEN '批量结果'
  WHEN CASE WHEN left(gr.author_result_json, 1) = '{' THEN
         gr.author_result_json::json->>'schema_version' = 'report_blueprint/v1' END
    THEN CASE WHEN gr.output_object_json LIKE '%%"overall_verdict"%%'
         THEN NULLIF(gr.output_object_json::json->>'overall_verdict', '') END
  WHEN gr.author_result_json IS NOT NULL THEN COALESCE(
    (SELECT e.after_json::json#>>'{}' FROM result_edits e
      WHERE e.run_id=gr.run_id AND e.path='conclusion' ORDER BY e.revision DESC LIMIT 1),
    (SELECT CASE author.state
              WHEN 'done' THEN COALESCE(author.conclusion, '完成')
              WHEN 'not_checked' THEN '没查成' ELSE '待人工判断' END
       FROM json_to_record(CASE WHEN left(gr.author_result_json, 1) = '{' THEN gr.author_result_json::json
            ELSE (WITH legacy_author AS MATERIALIZED (SELECT gr.author_result_json::json AS body)
                  SELECT CASE json_typeof(body) WHEN 'object' THEN body ELSE '{}'::json END FROM legacy_author)
            END) AS author(state text, conclusion text)))
  WHEN gr.output_object_json IS NOT NULL AND gr.output_object_json LIKE '%%"overall_verdict"%%'
    THEN NULLIF(gr.output_object_json::json->>'overall_verdict', '')
  ELSE NULL END'''

RUN_CONCLUSION_CATEGORY_SQL = category_sql(RUN_CONCLUSION_SQL)


def _top_level_run_filters(alias, archived):
    archive_status = 'NOT NULL' if archived else 'NULL'
    return (f"{alias}.parent_run_id IS NULL AND {alias}.external_run_id IS NULL"
            f" AND ({alias}.run_purpose='production_review' OR ({alias}.run_purpose='pinned_skill_chat'"
            f" AND {alias}.runtime_origin='internal')) AND {alias}.archived_at IS {archive_status}")


def _run_list_where(conn, *, user_id, role, department, skill_id=None, skill_version_id=None, status=None,
                    date_from=None, date_to=None, keyword=None, conclusion=None, edited=False,
                    completion=None, limit_code=None, archived=False, only_mine=False, record_access=None,
                    material_exclusions=()):
    """The top-level runs a reader may list; shared by the list page and its export."""
    if (limit_code is not None or archived) and role != 'admin':
        raise SkillRunRouteError(403, 'admin_filter_required')
    from app.services.object_access_policy import build_object_read_where
    from app.services.patient_record_run_access import bound_run_read_where
    visible, params = build_object_read_where(user_id=user_id, role=role, department=department,
        table_alias="gr", owner_column="user_id")
    if record_access is None:
        def record_access(alias):
            return bound_run_read_where(user_id=user_id, run_alias=alias, conn=conn)

    record_sql, record_params = record_access('gr')
    clauses = [_top_level_run_filters('gr', archived),
        f"((NOT EXISTS (SELECT 1 FROM encounter_run_bindings b WHERE b.run_id=gr.run_id) AND {visible}) OR {record_sql})",
        "(NOT EXISTS (SELECT 1 FROM workflow_v2_iteration_items bi WHERE bi.parent_run_id=gr.run_id) OR gr.user_id=%s OR %s='admin')"]
    params = [*params, *record_params, user_id, role]
    if material_exclusions:
        clauses.append('NOT gr.run_id=ANY(%s)')
        params.append(list(material_exclusions))
    if only_mine:
        clauses.append("gr.user_id=%s")
        params.append(user_id)
    for column, value in (("gr.skill_id",skill_id),("gr.skill_version_id",skill_version_id),("gr.status",status)):
        if value:
            clauses.append(column+"=%s")
            params.append(value)
    for value, operator, end in ((date_from,">=",False),(date_to,"<=",True)):
        if value:
            clauses.append("gr.created_at "+operator+" %s")
            params.append(_normalize_date_filter(value,is_end=end) or value)
    if keyword:
        child_record_sql, child_record_params = record_access('child')
        # Search only file references and confirmed numbers, never the material/result bodies.
        # EXISTS preserves one row per run before COUNT and pagination. Batch children are
        # hidden from this list, so readable direct record children can match their parent.
        clauses.append(f"""(gr.run_id LIKE %s OR COALESCE(s.skill_name,'') LIKE %s
            OR COALESCE(s.skill_code,'') LIKE %s
            OR EXISTS (
                SELECT 1 FROM json_array_elements_text(
                    CASE WHEN json_typeof(gr.input_files_json::json)='array'
                         THEN gr.input_files_json::json ELSE '[]'::json END) ids(file_id)
                JOIN files uploaded ON uploaded.file_id=ids.file_id
                WHERE uploaded.original_name LIKE %s)
            OR EXISTS (
                SELECT 1 FROM (
                    SELECT gr.run_id AS run_id
                    UNION ALL
                    SELECT child.run_id FROM general_runs child
                    WHERE child.parent_run_id=gr.run_id AND {child_record_sql}
                ) material_run
                JOIN encounter_run_bindings rb ON rb.run_id=material_run.run_id
                JOIN encounter_versions rv ON rv.version_id=rb.version_id
                JOIN files rf ON rf.file_id=rv.file_id
                WHERE rf.original_name LIKE %s OR rb.encounter_id LIKE %s
                    OR rb.version_id IN (
                        SELECT ri.source_version_id FROM encounter_identifiers ri
                        WHERE ri.identifier_type IN ('medical_record_no','inpatient_no','outpatient_no','manual_no')
                          AND ri.raw_value LIKE %s)))""")
        pattern = f"%{keyword}%"
        params.extend([pattern]*4 + child_record_params + [pattern]*3)
    if conclusion:
        expression = RUN_CONCLUSION_CATEGORY_SQL if conclusion in CONCLUSION_CATEGORIES else RUN_CONCLUSION_SQL
        clauses.append(f"({expression}) = %s")
        params.append(CONCLUSION_CATEGORIES.get(conclusion, conclusion))
    if edited:
        clauses.append("EXISTS (SELECT 1 FROM result_edits e LEFT JOIN general_runs c ON c.run_id=e.run_id"
                       " WHERE e.run_id=gr.run_id OR c.parent_run_id=gr.run_id)")
    if completion:
        if completion not in ('complete', 'incomplete', 'coverage_unknown', 'processing', 'success_incomplete'):
            raise SkillRunRouteError(422, 'completion_filter_invalid')
        if completion == 'success_incomplete':
            clauses.append("gr.status='success'")
        expr = RUN_LIST_COMPLETION_STATE_SQL
        clauses.append(f"({expr}=%s OR {expr} IS NULL)" if completion == 'coverage_unknown' else f'{expr}=%s')
        params.append('incomplete' if completion == 'success_incomplete' else completion)
    if limit_code is not None:
        from app.services.runtime_limit_visibility import LIMITS
        if limit_code not in LIMITS:
            raise SkillRunRouteError(422, 'limit_code_filter_invalid')
        clauses.append('gr.limit_codes @> %s::text[]')
        params.append([limit_code])
    return " WHERE "+" AND ".join(clauses), params


def _run_list_subjects(conn: Any, run_ids: list[str], *, mask_record_numbers: bool = False) -> dict[str, str]:
    if not run_ids:
        return {}
    # Load materials only for the visible page, without changing the count or pagination query.
    rows = fetch_all(conn, """
        WITH page_runs AS (
            SELECT gr.run_id, rb.version_id,
                   CASE WHEN rb.run_id IS NULL THEN gr.input_files_json END AS input_files_json
            FROM general_runs gr LEFT JOIN encounter_run_bindings rb ON rb.run_id=gr.run_id
            WHERE gr.run_id = ANY(%s)
        ), record_numbers AS (
            SELECT DISTINCT ON (p.run_id) p.run_id, i.identifier_type, btrim(i.raw_value) AS number
            FROM page_runs p JOIN encounter_identifiers i ON i.source_version_id=p.version_id
            WHERE i.identifier_type IN ('medical_record_no', 'inpatient_no', 'outpatient_no')
              AND btrim(i.raw_value) <> ''
            ORDER BY p.run_id, CASE i.identifier_type
                WHEN 'medical_record_no' THEN 0 WHEN 'inpatient_no' THEN 1 ELSE 2 END,
                i.confirmed_at DESC, i.identifier_id
        ), record_batches AS (
            SELECT p.run_id, count(*) AS record_count
            FROM page_runs p JOIN workflow_v2_iteration_items i ON i.parent_run_id=p.run_id
            WHERE i.profile='encounter_batch_v1'
            GROUP BY p.run_id
        )
        SELECT p.run_id, p.version_id, p.input_files_json,
               n.identifier_type, n.number, b.record_count
        FROM page_runs p
        LEFT JOIN record_numbers n ON n.run_id=p.run_id
        LEFT JOIN record_batches b ON b.run_id=p.run_id
    """, (run_ids,))
    subjects = {}
    files_by_run = {}
    number_labels = {'medical_record_no': '病案号', 'inpatient_no': '住院号', 'outpatient_no': '门诊号'}
    for row in rows:
        run_id = row['run_id']
        if row['record_count']:
            subjects[run_id] = f"批量 · {row['record_count']} 份病历"
        elif row['version_id']:
            number = row['number']
            if number and mask_record_numbers:
                number = f"{number[:4] if len(number) > 4 else ''}***"
            subjects[run_id] = f"{number_labels[row['identifier_type']]} {number}" if number else '病历'
        else:
            file_ids = loads_json(row['input_files_json'], [])
            if isinstance(file_ids, list):
                files_by_run[run_id] = list(dict.fromkeys(fid for fid in file_ids if isinstance(fid, str) and fid))
    all_file_ids = sorted({fid for file_ids in files_by_run.values() for fid in file_ids})
    if all_file_ids:
        from app.core.private_file_sources import PATIENT_RECORD_SNAPSHOT, PATIENT_RECORD_UPLOAD
        files = fetch_all(conn, "SELECT file_id, original_name, source_channel FROM files WHERE file_id = ANY(%s)",
                          (all_file_ids,))
        names = {
            row['file_id']: '病历原件'
            if mask_record_numbers and row['source_channel'] in (PATIENT_RECORD_UPLOAD, PATIENT_RECORD_SNAPSHOT)
            else row['original_name']
            for row in files
        }
        for run_id, file_ids in files_by_run.items():
            if file_ids:
                first = next((names[fid] for fid in file_ids if names.get(fid)), '文件')
                subjects[run_id] = f"{first} 等 {len(file_ids)} 个文件" if len(file_ids) > 1 else first
    return subjects


RUN_ARCHIVE_TERMINAL_PARENT_SQL = """gr.parent_run_id IS NULL
    AND gr.status IN ('success', 'failed', 'cancelled', 'partial_failed')"""
RUN_ARCHIVE_LOCAL_SQL = f"""{RUN_ARCHIVE_TERMINAL_PARENT_SQL}
    AND gr.external_run_id IS NULL AND gr.runtime_origin = 'internal'
    AND (gr.run_purpose IN ('production_review', 'studio_eval', 'pinned_skill_chat')
        OR (gr.run_purpose = 'scheduled_task' AND EXISTS (
            SELECT 1 FROM scheduled_tasks st
            WHERE st.task_id = gr.scheduled_task_id AND st.skill_id = gr.skill_id AND st.user_id = gr.user_id
        )))"""
# Only these rows can take a specialized ACL path before ordinary admin access.
RUN_ARCHIVE_SPECIAL_ACL_SQL = """(
    strpos(COALESCE(gr.inputs_json, ''), '"_document_sections"') > 0
    OR strpos(COALESCE(gr.inputs_json, ''), '"_table_review"') > 0
    OR strpos(COALESCE(gr.inputs_json, ''), '"_batch_check"') > 0
)"""
RUN_ARCHIVE_ACL_CANDIDATE_SQL = f"""({RUN_ARCHIVE_SPECIAL_ACL_SQL}
    OR EXISTS (SELECT 1 FROM encounter_run_bindings b WHERE b.run_id=gr.run_id))"""


def run_archive_read_error(conn, run_id, *, user_id, role):
    return check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                                    id_value=run_id, user_id=user_id, role=role, owner_column='user_id')


def list_skill_runs(
    conn: Any,
    *,
    status: str | None = None,
    result_status: str | None = None,
    conclusion: str | None = None,
    edited: bool = False,
    completion: str | None = None,
    limit_code: str | None = None,
    archived: bool = False,
    only_mine: bool = False,
    include_legacy_outcome: bool = True,
    include_filter_choices: bool = True,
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
    from functools import lru_cache
    from app.services.patient_record_run_access import bound_run_read_where
    from app.services.saved_run_status import filter_run_result_page, read_authorized_run_status_facts
    from app.services.workspace_material_binding import denied_list_runs

    material_scope = dict(user_id=user_id, role=role, department=department, archived=archived)
    filter_material = bool(keyword or conclusion or result_status or completion or limit_code or edited)
    need_all_denied = filter_material or (skill_id and include_filter_choices)
    denied = denied_list_runs(conn, **material_scope) if need_all_denied else set()

    @lru_cache(maxsize=2)
    def record_access(alias):
        # Keep the authorization set local to this request and its archive filter.
        candidates = (_top_level_run_filters('report_run', archived) if alias == 'gr'
                      else 'report_run.parent_run_id IS NOT NULL')
        if only_mine and alias == 'gr':
            return bound_run_read_where(user_id=user_id, run_alias=alias, conn=conn,
                candidate_filter=candidates + ' AND report_run.user_id=%s', candidate_params=(user_id,))
        return bound_run_read_where(user_id=user_id, run_alias=alias, conn=conn, candidate_filter=candidates)

    where, params = _run_list_where(conn, user_id=user_id, role=role, department=department, skill_id=skill_id,
        skill_version_id=skill_version_id, status=status, date_from=date_from, date_to=date_to, keyword=keyword,
        conclusion=conclusion, edited=edited, completion=completion, limit_code=limit_code, archived=archived,
        only_mine=only_mine, record_access=record_access,
        material_exclusions=denied if filter_material else ())
    base = RUN_LIST_FROM
    # Paging has already applied the same current patient-record and attachment ACL.
    archive_acl_sql = RUN_ARCHIVE_SPECIAL_ACL_SQL if role == 'admin' else 'FALSE'
    legacy_outcome_sql = RUN_CONCLUSION_SQL if include_legacy_outcome else 'NULL'
    # Server-side role flag as a literal keeps the page-key placeholders in order.
    admin_sql = 'TRUE' if role == 'admin' else 'FALSE'
    # Only the exact result filter needs report facts before paging.
    result_facts = None
    if result_status:
        candidates = fetch_all(conn, "SELECT gr.run_id,gr.status " + base + where
            + " ORDER BY gr.created_at DESC,gr.run_id DESC", tuple(params))
        total, result_facts = filter_run_result_page(
            conn, candidates, result_status=result_status, page=page, page_size=page_size)
        page_keys = ("WITH page_keys AS MATERIALIZED (SELECT gr.run_id " + base + where
                     + " AND gr.run_id=ANY(%s)) ")
        page_params = (*params, list(result_facts))
    else:
        count_row = fetch_one(conn, "SELECT COUNT(1) AS total "+base+where, tuple(params))
        total = int((count_row or {}).get('total') or 0)
        page_keys = ("WITH page_keys AS MATERIALIZED (SELECT gr.run_id " + base + where
                     + " ORDER BY gr.created_at DESC,gr.run_id DESC LIMIT %s OFFSET %s) ")
        page_params = (*params, page_size, max(page - 1, 0) * page_size)
    rows = fetch_all(conn, page_keys + """SELECT gr.run_id,'general' AS runner_scope,gr.skill_id AS primary_skill_id,
        COALESCE(s.skill_name,'') AS skill_name,COALESCE(s.skill_code,'') AS skill_code,
        NULL AS case_id,COALESCE(NULLIF(s.skill_name,''),s.skill_code,gr.skill_id,gr.run_id) AS case_name,
        COALESCE(NULLIF(s.skill_name,''),'能力运行') AS display_title,
        COALESCE(s.skill_code,'GENERAL') AS patient_id_masked,'[]' AS review_types_json,
        gr.status,NULL AS result_schema_version,COALESCE(("""+legacy_outcome_sql+"""),'') AS final_outcome,
        EXISTS (SELECT 1 FROM result_edits e LEFT JOIN general_runs c ON c.run_id=e.run_id
                WHERE e.run_id=gr.run_id OR c.parent_run_id=gr.run_id) AS edited,gr.created_at,gr.duration_ms,
        COALESCE(gr.user_id,'system') AS operator, gr.completion_summary_json,
        gr.skill_version_id AS capability_version_id, sv.created_at AS capability_version_created_at,
        (NULLIF(BTRIM(sv.snapshot_path), '') IS NOT NULL) AS capability_version_has_snapshot, """+RUN_LIST_COMPLETION_STATE_SQL+"""
        AS display_completion_state, gr.archived_at, ("""+admin_sql+""" AND ("""+RUN_ARCHIVE_LOCAL_SQL+""")) AS can_archive,
        """+archive_acl_sql+""" AS archive_acl_candidate """
        + "FROM page_keys JOIN general_runs gr USING (run_id) LEFT JOIN skills s ON s.skill_id=gr.skill_id"
          " LEFT JOIN skill_versions sv ON sv.skill_version_id=gr.skill_version_id AND sv.skill_id=gr.skill_id"
        " ORDER BY gr.created_at DESC,gr.run_id DESC",
        page_params)
    if not need_all_denied:
        denied = denied_list_runs(conn, **material_scope, run_ids=[row['run_id'] for row in rows])
    from app.services.published_version_display import published_version_numbers
    from app.services.skill_snapshot_service import get_version_publication_date
    numbers = published_version_numbers(conn, list({row['primary_skill_id'] for row in rows if row['primary_skill_id']}))
    snapshot_versions = {(row['primary_skill_id'], row['capability_version_id'])
                         for row in rows if row.pop('capability_version_has_snapshot')}
    publication_dates = {identity: get_version_publication_date(*identity) for identity in snapshot_versions}
    page_run_ids = [row['run_id'] for row in rows if row['run_id'] not in denied]
    subjects = _run_list_subjects(conn, page_run_ids)
    for row in rows:
        if row.pop('archive_acl_candidate', False) and row['can_archive']:
            row['can_archive'] = not run_archive_read_error(conn, row['run_id'], user_id=user_id, role=role)
        row['display_subtitle'] = subjects.get(row['run_id'], '文本输入')
        row['capability_version_number'] = numbers.get(row['capability_version_id'])
        row['capability_version_published_at'] = publication_dates.get((row['primary_skill_id'], row['capability_version_id']))
        row['review_types'] = loads_json(row.pop('review_types_json'), [])
        if row['run_id'] in denied:
            row.update(display_subtitle='主资料不可用', final_outcome='', edited=False,
                completion_summary_json=None, display_completion_state=None, can_archive=False)
    if result_facts is None:
        result_facts = read_authorized_run_status_facts(conn, page_run_ids)
    # Only small saved summaries, including unknown for pre-backfill rows.
    for row in rows:
        row['result_status_facts'] = result_facts.get(row['run_id'])
        summary = loads_json(row.pop('completion_summary_json'), None)
        state = row.pop('display_completion_state', None)
        if state == 'incomplete' and (summary or {}).get('state') != 'incomplete':
            summary = {**(summary or {}), 'state': 'incomplete', 'label': '还有内容未完成',
                'pending': [], 'manual': [], 'can_claim_clear': False}
        row['result_completion'] = summary or dict(state='coverage_unknown', label='未知',
            pending=[], manual=[], can_claim_clear=False)
        if summary and summary.get('runtime_limits_error'):
            row['runtime_limits_error'] = summary['runtime_limits_error']
    result = dict(items=rows, total=total, page=page, page_size=page_size)
    if not include_filter_choices:
        return result
    # Skills come from the visible runs. Only a selected skill needs data-specific conclusions.
    every, every_params = _run_list_where(conn, user_id=user_id, role=role, department=department, archived=archived,
        only_mine=only_mine, record_access=record_access)
    skills = fetch_all(conn, "SELECT DISTINCT gr.skill_id, COALESCE(NULLIF(s.skill_name,''),gr.skill_id) AS skill_name "
                       + base + every + " ORDER BY skill_name", tuple(every_params))
    if not skill_id:
        return {**result, 'skills': skills,
                'conclusions': [key for key in CONCLUSION_CATEGORIES if key != 'category:batch']}
    scoped, scoped_params = _run_list_where(conn, user_id=user_id, role=role, department=department, skill_id=skill_id,
        skill_version_id=skill_version_id, status=status, date_from=date_from, date_to=date_to, keyword=keyword, archived=archived,
        only_mine=only_mine, record_access=record_access, material_exclusions=denied)
    # Compute each visible run's conclusion once before filtering and categorizing it.
    present = {r['c'] for r in fetch_all(conn, f"WITH visible_conclusions AS MATERIALIZED ("
        f"SELECT ({RUN_CONCLUSION_SQL}) AS conclusion " + base + scoped + ") "
        f"SELECT DISTINCT ({category_sql('conclusion')}) AS c FROM visible_conclusions WHERE conclusion <> ''",
        tuple(scoped_params))}
    conclusions = [key for key, label in CONCLUSION_CATEGORIES.items() if label in present]
    return {**result, 'skills': skills, 'conclusions': conclusions}


def set_run_archived(conn, run_id, *, archived, user_id, role):
    from app.services.general_run_event_service import append_general_run_event
    if role != 'admin':
        raise SkillRunRouteError(403, 'admin_required')
    error = run_archive_read_error(conn, run_id, user_id=user_id, role=role)
    if error:
        raise SkillRunRouteError(404 if error == 'not_found' else 403, 'run_unavailable')
    row = fetch_one(conn, f"""SELECT gr.archived_at, ({RUN_ARCHIVE_LOCAL_SQL}) AS local_can_archive,
                            ({RUN_ARCHIVE_TERMINAL_PARENT_SQL} AND gr.external_run_id IS NOT NULL
                             AND gr.run_purpose = 'production_review') AS external_candidate
                            FROM general_runs gr WHERE gr.run_id=%s FOR UPDATE OF gr""", (run_id,))
    if not row:
        raise SkillRunRouteError(404, 'run_unavailable')
    can_archive = row['local_can_archive']
    if not can_archive and row['external_candidate']:
        from app.services.external_skill_facade_admin_runtime_service import (
            EXTERNAL_GENERAL_RUN_LINK_SQL, EXTERNAL_ARCHIVE_TERMINAL_SQL,
        )
        can_archive = fetch_one(conn, f"""SELECT r.external_run_id FROM general_runs gr
            JOIN external_skill_runs r ON {EXTERNAL_GENERAL_RUN_LINK_SQL}
            WHERE gr.run_id = %s AND {EXTERNAL_ARCHIVE_TERMINAL_SQL} FOR SHARE OF r""", (run_id,))
    if not can_archive:
        raise SkillRunRouteError(409, 'run_archive_not_available')
    result = {'run_id': run_id, 'archived_at': row['archived_at']}
    if (row['archived_at'] is not None) != archived:
        result = fetch_one(conn, """UPDATE general_runs SET archived_at=CASE WHEN %s THEN now() ELSE NULL END
                                 WHERE run_id=%s RETURNING run_id,archived_at""", (archived, run_id))
        append_general_run_event(conn, run_id, event_type='run_archive_changed', status='done',
            label='已归档' if archived else '已恢复', payload={'actor_id': user_id, 'archived': archived})
    conn.commit()
    return result


def _normalize_general_run_detail(detail: dict[str, Any], skill_meta: dict[str, Any] | None,
                                  *, technical=True) -> dict[str, Any]:
    from app.services.chat_artifact_service import validate_knowledge_grounding
    grounding = validate_knowledge_grounding(detail.get("knowledge_grounding"))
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
    if technical and isinstance(trace, dict) and trace.get("patient_record_report") is not None:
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
        **({"knowledge_grounding": grounding} if grounding is not None else {}),
        **{key: detail[key] for key in ("result_completion", "runtime_limits_error") if key in detail},
    }




def _load_skill_run_base_row(conn: Any, run_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, skill_id, status, owner_user_id, user_id, cancel_requested_at
        FROM production_skill_runs_view
        WHERE run_id = %s AND runner_scope = 'general'
        """,
        (run_id,),
    )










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
        raise SkillRunRouteError(403, _reader_denial(acl_error))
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


















def _batch_trial_base(conn, run_id):
    row = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id=%s AND run_purpose='studio_eval'", (run_id,))
    if row and loads_json(row.get('inputs_json'), {}).get('_batch_check'):
        return {**row, 'runner_scope': 'general'}
    return None


def _studio_read_base(conn, run_id, *, user_id, role):
    # Match preview's owner/admin rule before the usual bound-record ACL.
    # This is read selection only; trial runs stay out of production lists and
    # production control/retry paths.
    return fetch_one(conn, """SELECT run_id, 'general' AS runner_scope, skill_id, skill_version_id, status, run_purpose,
           user_id,input_files_json,inputs_json AS studio_inputs_json,skill_version_snapshot_json,options_json
        FROM general_runs WHERE run_id=%s AND run_purpose='studio_eval'
          AND runtime_origin='internal' AND external_run_id IS NULL
          AND (user_id=%s OR %s)""", (run_id, user_id, role == 'admin'))


def studio_run_read_error(conn, row, *, user_id, role, projection=False):
    if (not row or row.get('run_purpose') != 'studio_eval'
            or (role != 'admin' and row.get('user_id') != user_id)):
        return 'not_found'
    return check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=row['run_id'],
                                    user_id=user_id, role=role, owner_column='user_id', projection=projection)


def _reader_denial(acl_error):
    from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE
    if acl_error == WORKSPACE_STEP_UNAVAILABLE or str(acl_error).startswith("SUPPLEMENT_"):
        return acl_error
    return "access denied"

def _run_reader_error(conn, base, *, user_id, role):
    if base.get('run_purpose') == 'studio_eval':
        return studio_run_read_error(conn, base, user_id=user_id, role=role)
    return check_object_read_access(conn, table_name='general_runs', id_column='run_id',
        id_value=base['run_id'], user_id=user_id, role=role, owner_column='user_id')


def studio_history_rows(conn, *, skill_id, version_id, user_id, role, archived=False):
    if archived and role != 'admin':
        raise SkillRunRouteError(403, 'admin_filter_required')
    rows = fetch_all(conn, f"""SELECT run_id, skill_id, skill_version_id, user_id, run_purpose, inputs_json, input_files_json, options_json, status, started_at,
            ended_at, duration_ms, created_at, skill_version_snapshot_json, archived_at,
            (%s AND ({RUN_ARCHIVE_LOCAL_SQL})) AS can_archive
        FROM general_runs gr WHERE skill_id=%s AND skill_version_id=%s
          AND run_purpose='studio_eval' AND parent_run_id IS NULL AND external_run_id IS NULL
          AND (user_id=%s OR %s) AND (archived_at IS NOT NULL) = %s
          ORDER BY created_at DESC, run_id DESC""",
        (role == 'admin', skill_id, version_id, user_id, role == 'admin', archived))
    return [row for row in rows if not studio_run_read_error(conn, row, user_id=user_id, role=role)]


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


def _run_display_metadata(conn, run_id, detail):
    """Exact executed version, with a batch's pinned child as its display identity."""
    row = fetch_one(conn, """SELECT gr.skill_id,gr.skill_version_id,gr.user_id,gr.input_files_json,
        s.skill_name,st.task_name,sv.version_label,sv.compiled_dsl_json,u.display_name AS operator_display_name
        FROM general_runs gr JOIN skills s ON s.skill_id=gr.skill_id
        LEFT JOIN skill_versions sv ON sv.skill_version_id=gr.skill_version_id AND sv.skill_id=gr.skill_id
        LEFT JOIN scheduled_tasks st ON gr.run_purpose='scheduled_task' AND st.task_id=gr.scheduled_task_id
            AND st.skill_id=gr.skill_id AND st.user_id=gr.user_id
        LEFT JOIN users u ON u.user_id=gr.user_id WHERE gr.run_id=%s""", (run_id,)) or {}
    identity = dict(skill_id=row.get('skill_id'), skill_version_id=row.get('skill_version_id'),
                    skill_name=row.get('skill_name'), version_label=row.get('version_label'))
    inputs = detail.get('inputs') or {}
    batch = inputs.get('_batch_check') or inputs.get('_table_review')
    if batch:
        node = 'check_record' if inputs.get('_batch_check') else 'judge'
        frozen = (loads_json(row.get('compiled_dsl_json'), {}).get('frozen_dependencies') or {}).get('skills', {}).get(node) or {}
        child = fetch_one(conn, """SELECT s.skill_id,sv.skill_version_id,s.skill_name,sv.version_label
            FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
            WHERE sv.skill_id=%s AND sv.skill_version_id=%s""",
            (frozen.get('skill_id'), frozen.get('skill_version_id'))) if frozen else None
        # Never substitute today's published/latest child if the frozen one is missing.
        identity = child or dict(skill_id=frozen.get('skill_id'), skill_version_id=frozen.get('skill_version_id'),
                                 skill_name=None, version_label=None)
    object_name = None
    material_file_id = None
    binding = fetch_one(conn, '''SELECT b.encounter_id,b.version_id,
        (SELECT c.confirmed_values_json FROM encounter_identity_confirmations c WHERE c.version_id=b.version_id
         ORDER BY c.confirmed_at DESC,c.confirmation_id DESC LIMIT 1) AS confirmed_values_json
        FROM encounter_run_bindings b WHERE b.run_id=%s''', (run_id,))
    if binding:
        from app.services.patient_record_report_presentation import record_identity
        from app.services.patient_record_versions import resolve
        encounter = fetch_one(conn, 'SELECT display_summary FROM encounters WHERE encounter_id=%s',
                              (resolve(conn, binding['encounter_id']),)) or {}
        confirmed = loads_json(binding.get('confirmed_values_json'), []) or []
        inpatient = list(dict.fromkeys(v['value'] for v in confirmed if v.get('field') == 'inpatient_no' and v.get('value')))
        label = '住院号 ' + ' / '.join(inpatient) if inpatient else record_identity(conn, binding['version_id'])['label']
        object_name = ' · '.join(filter(None, [encounter.get('display_summary'), label]))
    elif inputs.get('_batch_check'):
        object_name = '多份病历'
    else:
        files = loads_json(row.get('input_files_json'), []) or []
        names = [f.get('original_name') or f.get('file_name') or f.get('name') for f in files if isinstance(f, dict)]
        object_name = '、'.join(name for name in names if name) or None
        # File IDs are persisted on some launch paths rather than names.
        ids = [f if isinstance(f, str) else f.get('file_id') for f in files if isinstance(f, (str, dict))]
        table_file = ((inputs.get('_table_review') or {}).get('inputs') or {}).get('file')
        if table_file and table_file not in ids:
            ids.append(table_file)
        selected_ids = [i for i in ids if isinstance(i, str) and i]
        material_file_id = table_file or (selected_ids[0] if len(selected_ids) == 1 else None)
        if not object_name and ids:
            from app.core.database import fetch_all
            rows = fetch_all(conn, 'SELECT original_name FROM files WHERE file_id=ANY(%s)', (ids,))
            object_name = '、'.join(r['original_name'] for r in rows) or None
        if not object_name and inputs.get('_table_review'):
            object_name = '表格'
    from app.services.published_version_display import published_version_numbers
    numbers = published_version_numbers(conn, [identity['skill_id']]) if identity.get('skill_id') else {}
    record_inputs = ((inputs.get('_batch_check') or {}).get('inputs') or {}).get('encounters')
    if isinstance(record_inputs, list):
        object_name = f'{len(record_inputs)} 份病历'
    return dict(capability_name=identity.get('skill_name'),
                task_display_name=row.get('task_name'),
                capability_skill_id=identity.get('skill_id'), capability_version_id=identity.get('skill_version_id'),
                capability_version_label=identity.get('version_label'),
                capability_version_number=numbers.get(identity.get('skill_version_id')),
                material_file_id=material_file_id,
                material_encounters=[{k: r[k] for k in ('encounter_id', 'version_id')} for r in record_inputs] if isinstance(record_inputs, list) and all(isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k] for k in ('encounter_id', 'version_id')) for r in record_inputs) else None,
                material_encounter_id=binding.get('encounter_id') if binding else None,
                material_record_version_id=binding.get('version_id') if binding else None,
                operator_display_name=row.get('operator_display_name') or row.get('user_id'),
                object_display_name=object_name,
                skill_id=row.get('skill_id'), skill_version_id=row.get('skill_version_id'),
                wrapper_skill_id=row.get('skill_id') if batch else None,
                wrapper_version_id=row.get('skill_version_id') if batch else None)


def get_skill_run_detail(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
    report_outline=None,
    report_prose=None,
) -> dict[str, Any]:
    base_row = fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, skill_id, status
        FROM production_skill_runs_view
        WHERE run_id = %s AND runner_scope = 'general'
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
        base_row = _studio_read_base(conn, run_id, user_id=user_id, role=role)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    _ensure_general_engine_enabled()
    acl_error = _run_reader_error(conn, base_row, user_id=user_id, role=role)
    if acl_error == "not_found":
        raise SkillRunRouteError(404, "skill run not found")
    if acl_error:
        raise SkillRunRouteError(403, _reader_denial(acl_error))

    detail = ({**base_row, 'inputs': loads_json(base_row['inputs_json'], {})}
              if base_row.get('inputs_json') else
              get_general_task(conn, run_id, include_pinned_chat=True)
              if base_row.get('run_purpose') == 'pinned_skill_chat' else
              get_general_task(conn, run_id, include_scheduled=True)
              if base_row.get('run_purpose') == 'scheduled_task' else
              get_general_task(conn, run_id, include_studio=True)
              if base_row.get('run_purpose') == 'studio_eval' else get_general_task(conn, run_id))
    if not detail:
        raise SkillRunRouteError(404, "skill run not found")
    skill_meta = _load_skill_route_meta(conn, str(detail.get("skill_id") or ""))
    normalized = _normalize_general_run_detail(detail, skill_meta, technical=role == 'admin')
    normalized.update(_run_display_metadata(conn, run_id, detail))
    if (detail.get('inputs') or {}).get('_document_sections'):
        from app.services.document_section_organize import original_material_notice
        if notice := original_material_notice(conn, run_id):
            normalized['warnings'] = [*(normalized.get('warnings') or []), notice]
    report = normalized.get('analysis_result', {}).get('output_object')
    if isinstance(report, dict):
        from app.services.author_result_edits import result_hash
        normalized['item_review_report_hash'] = result_hash(report)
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
            if role == 'admin':
                normalized['analysis_result']['patient_record_report']={'step':'check_items_contract','status':'success'}
    elif isinstance(report, dict) and report.get('encounter_ref') and 'facts' in report and 'issues' in report:
        from app.services.patient_record_report_presentation import record_identity, report_view
        view = report_view(report, technical=role == 'admin')
        view['record_identity'] = record_identity(conn, report['encounter_ref']['version_id'])
        normalized['analysis_result']['patient_record_report_view'] = view
    if (detail.get('inputs') or {}).get('_batch_check'):
        from app.services.batch_check_service import summary
        normalized['analysis_result'] = {'batch_check_summary': summary(conn, run_id, user_id=user_id)}
    if table_marker := (detail.get('inputs') or {}).get('_table_review'):
        from app.services.table_review_service import original_material_notice
        if notice := original_material_notice(conn, table_marker):
            normalized['warnings'] = [*(normalized.get('warnings') or []), notice]
        # The page reads only the kind here (access was checked above); the list and reports
        # come from the table-review endpoints, so the whole batch is not read twice.
        normalized['analysis_result'] = {'table_review_summary': {
            'kind': table_marker.get('kind'), 'run_id': run_id, 'status': detail.get('status')}}
        floor = (normalized.get('trace') or {}).get('evidence_floor')
        if isinstance(floor, dict):
            # Each object's findings are already in its own report; the parent copy is megabytes the page never shows.
            normalized['trace'] = {**normalized['trace'], 'evidence_floor': {k: v for k, v in floor.items() if k != 'findings'}}
    # The author-shaped result travels with the detail so a page decides how to show it in one read.
    author = fetch_one(conn, '''SELECT user_id,skill_version_id,author_result_json,options_json,skill_version_snapshot_json,
        input_files_json,output_artifacts_json,output_file_id,cancel_requested_at,output_object_json,trace_json
        FROM general_runs WHERE run_id=%s''', (run_id,)) or {}
    from fastapi import HTTPException
    from app.services.workspace_material_binding import result_readback
    from app.services.run_fields import run_answers
    if (asked := run_answers(loads_json(author.get('skill_version_snapshot_json'), {}), detail.get('inputs'))) is not None:
        normalized['run_answers'] = asked
    author_result = loads_json(author.get('author_result_json'), None)
    try:
        readback = result_readback(conn, {**detail, **author, 'run_id': run_id}, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        raise SkillRunRouteError(403, '主资料不可用') from exc
    managed_material = readback is not None
    if managed_material:
        public_result, author_result = readback
        detail = {**detail, **public_result}
        report = public_result['output_object']
        normalized['analysis_result'].update(output=public_result['output'], output_object=report)
        normalized['knowledge_grounding'] = public_result['knowledge_grounding']
    from app.services.patient_record_access import saved_writing_excerpt_reader
    read_excerpt = saved_writing_excerpt_reader(conn, user_id, detail.get('output_object'))
    if isinstance(author_result, dict) and author_result.get('shape'):
        from app.services.author_result_edits import run_edits
        from app.services.skill_result_view_service import (
            author_view, completion_view, run_uses_files, run_without_knowledge_scope, with_run_warnings,
            with_record_source_labels,
        )
        from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run
        normalized['result_view'] = completion_view(author_view(author_result, () if managed_material else run_edits(conn, run_id),
            editable=not managed_material and (role == 'admin' or author.get('user_id') == user_id),
            run_id=run_id, version_id=detail.get('skill_version_id'), read_writing_excerpt=read_excerpt),
            detail.get('output_object'), completion=for_saved_run({**detail, **author}, error_target=normalized,
                read_writing_excerpt=read_excerpt))
        normalized['result_view'] = with_record_source_labels(conn, normalized['result_view'], user_id=user_id, role=role)
    from app.services.skill_result_view_service import result_view_source
    normalized['result_view_source'] = result_view_source({**detail, **author}, author_result, conn)
    from app.services.patient_record_run_access import bound_run_version_status
    version_status = bound_run_version_status(conn, run_id)
    if version_status:
        # A live label beside the result, never part of it: a result view lists the result's fields.
        normalized['record_version_status'] = version_status
    from app.services.runtime_limit_visibility import safe_list_summary as list_summary, safe_for_saved_run as for_saved_run
    c = for_saved_run({**detail, **author}, error_target=normalized, read_writing_excerpt=read_excerpt)
    from app.services.workflow_result_completion import project_saved
    display = {**normalized, 'inputs': detail.get('inputs')}
    c = project_saved(conn, display, user_id=user_id, role=role) or c
    if c and c.get('record_writing') and isinstance(report, dict):
        from app.services.material_blocks.record_writing import writing_checkpoint_present
        if writing_checkpoint_present(report.get('record_writing') or {}):
            c = (normalized.get('result_view') or {}).get('result_completion') or c
    # project_saved decorates a presentation trace, never the saved report.
    if c and c.get('parts'):
        normalized['workflow_trace'] = display['workflow_trace']
    if c:
        normalized['result_completion'] = c
        # Keep output_object byte-equivalent to its sealed saved payload. Only
        # the explicit presentation copy carries display-only annotations.
        analysis = normalized['analysis_result']
        if isinstance(analysis.get('patient_record_report_view'), dict):
            analysis['patient_record_report_view'] = {**analysis['patient_record_report_view'], 'result_completion': c}
        if normalized.get('result_view'):
            normalized['result_view']['result_completion'] = c
    from app.services.saved_run_status import read_authorized_run_detail_status
    normalized['result_status_facts'] = read_authorized_run_detail_status(
        conn, run_id, user_id=user_id, role=role, inputs=detail.get('inputs') or {}, report=report, completion=c)
    from app.services.skill_result_view_service import packet_presentation, result_reader_view
    normalized['technical_access'] = role == 'admin'
    if role != 'admin':
        analysis = normalized['analysis_result']
        if isinstance(analysis.get('patient_record_report_view'), dict):
            analysis['output_object'] = analysis['patient_record_report_view']
            analysis.pop('evidence_floor', None)
            analysis['output'] = None
    from app.services.run_answer_projection import project_run_answer
    project_run_answer(normalized, detail, trace=detail.get('trace'),
        technical_access=normalized['technical_access'], analysis=normalized['analysis_result'])
    if normalized.get('result_view'):
        normalized['result_view'] = with_run_warnings(normalized['result_view'], normalized.get('warnings'),
            admin=role == 'admin', uses_files=run_uses_files(author), empty_knowledge_scope=run_without_knowledge_scope(author))
    if readback is not None:
        from app.services.workspace_workflow_result import redact_reader_payload
        redact_reader_payload(normalized, readback[0]['output_object'])
    if normalized.get('status') not in ('running', 'pending', 'queued'):
        from app.services.run_model_usage import run_model_usage
        normalized['model_usage'] = run_model_usage(conn, run_id, fetch=fetch_one)
    from app.services.reference_lookup import reference_viewer
    from app.services.report_blueprint_read import render_for_run
    blueprint_view = render_for_run(conn, {**detail, **author, 'run_id': run_id}, report, user_id=user_id, role=role,
                                   blueprint=report_outline, prose=report_prose)
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        result = result_reader_view(normalized, role=role)
    analysis = result['analysis_result']
    result.update(packet_presentation(analysis.get('patient_record_report_view') or analysis.get('output_object')))
    if blueprint_view is not None:
        result['report_blueprint_view'] = blueprint_view
    return result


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
        WHERE run_id = %s AND runner_scope = 'general'
        """,
        (run_id,),
    )
    if not base_row:
        base_row = _pinned_chat_read_base(conn, run_id)
    if not base_row:
        base_row = _scheduled_read_base(conn, run_id)
    if not base_row:
        base_row = _studio_read_base(conn, run_id, user_id=user_id, role=role)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    _ensure_general_engine_enabled()
    acl_error = _run_reader_error(conn, base_row, user_id=user_id, role=role)
    if acl_error == "not_found":
        raise SkillRunRouteError(404, "skill run not found")
    if acl_error:
        raise SkillRunRouteError(403, _reader_denial(acl_error))
    if not check_run_technical_access(
        conn, base_row=base_row, user_id=user_id, role=role
    ):
        raise SkillRunRouteError(403, "technical run events require admin")
    return {
        "runner_scope": "general",
        "technical_access": True,
        "items": list_general_run_events(conn, run_id, after_seq=after_seq),
    }


def check_run_technical_access(
    conn: Any,
    *,
    base_row: dict[str, Any],
    user_id: str,
    role: str,
) -> bool:
    """The resource ACL is checked first; diagnostics require an administrator."""
    return role == 'admin'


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


def _progress_tool_args(payload):
    args = payload.get('args')
    if not isinstance(args, dict):
        return {}
    from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES, safe_record_args
    if payload.get('tool') in PATIENT_RECORD_TOOL_NAMES:
        # Preserve parameter names, never echo arbitrary legacy payload fields.
        safe = safe_record_args(args, tool_name=payload['tool'])
        safe['parameter_names'] = args.get('parameter_names') or safe['parameter_names']
        return safe
    query = args.get('query')
    return {'query': query[:200]} if isinstance(query, str) else {}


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
        "tool": payload.get('tool') if isinstance(payload.get('tool'), str) else None,
        "args": _progress_tool_args(payload),
        "tool_call_id": payload.get('tool_call_id') if isinstance(payload.get('tool_call_id'), str) else None,
        "duration_ms": payload.get('duration_ms') if type(payload.get('duration_ms')) is int and payload['duration_ms'] >= 0 else None,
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


def progress_stage_code(event_type, payload):
    if event_type == 'patient_record_materials':
        return 'materials'
    if event_type == 'llm_round_started':
        return 'assess'
    if event_type != 'tool_call_started':
        return None
    tool = payload.get('tool')
    if tool == 'patient_record_read_original':
        return 'record_read'
    if tool in ('finish_findings', 'submit_result', 'submit_check_result'):
        return 'summary'
    return 'assess'


_BUSINESS_STAGE_LABELS = {'materials': '准备材料', 'record_read': '读取病历原文',
                          'assess': '分析与检查', 'summary': '整理结果'}


def read_business_progress(conn, run_id, status):
    """One row per real stage; neither tool parameters nor model text leave this projection."""
    rows = fetch_all(conn, """WITH stages AS (
        SELECT seq, CASE
          WHEN event_type='preview_stage' THEN payload_json::jsonb->>'stage'
          WHEN event_type='patient_record_materials' THEN 'materials'
          WHEN event_type='tool_call_started' AND payload_json::jsonb->>'tool'='patient_record_read_original' THEN 'record_read'
          WHEN event_type='tool_call_started' AND payload_json::jsonb->>'tool' IN ('finish_findings','submit_result','submit_check_result') THEN 'summary'
          ELSE 'assess' END AS code
        FROM general_run_events WHERE run_id=%s
          AND event_type IN ('preview_stage','patient_record_materials','llm_round_started','tool_call_started'))
        SELECT code,count(*) AS count,min(seq) AS first_seq,max(seq) AS last_seq
        FROM stages GROUP BY code ORDER BY first_seq""", (run_id,))
    rows = [row for row in rows if row.get('code') in _BUSINESS_STAGE_LABELS]
    latest = max(rows, key=lambda row: row['last_seq'], default=None)
    return [dict(code=row['code'], label=_BUSINESS_STAGE_LABELS[row['code']], count=row['count'],
                 state=('started' if row is not latest or status not in _PROGRESS_ACTIVE_STATUSES else 'running'))
            for row in rows]


def _public_progress_event(event, normalized):
    category = normalized['category']
    if category in ('llm', 'tool') or normalized['event_type'] in ('packet_progress', 'packet_stage', 'preview_stage',
                                                                    'run_archive_changed'):
        return None
    if category not in ('system', 'workflow', 'artifact', 'validation'):
        return None
    return {**normalized, 'title': _progress_default_title(event), 'summary': None,
            'tool': None, 'args': None, 'tool_call_id': None}


def get_skill_run_progress(
    conn: Any,
    run_id: str,
    *,
    after_seq: int,
    user_id: str,
    role: str,
    department: str | None,
    is_department_head: bool,
    include_report: bool = False,
) -> dict[str, Any]:
    base_row = fetch_one(
        conn,
        """
        SELECT run_id, runner_scope, status, skill_id
        FROM production_skill_runs_view
        WHERE run_id = %s AND runner_scope = 'general'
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
        base_row = _studio_read_base(conn, run_id, user_id=user_id, role=role)
    if not base_row:
        raise SkillRunRouteError(404, "skill run not found")

    runner_scope = str(base_row.get("runner_scope") or "")
    run_status = str(base_row.get("status") or "")

    _ensure_general_engine_enabled()
    acl_error = _run_reader_error(conn, base_row, user_id=user_id, role=role)
    if acl_error == "not_found":
        raise SkillRunRouteError(404, "skill run not found")
    if acl_error:
        raise SkillRunRouteError(403, _reader_denial(acl_error))
    raw_items = list_general_run_events(conn, run_id, after_seq=after_seq)
    summary = summarize_general_run_events(conn, run_id, run_status=run_status)
    technical_access = check_run_technical_access(conn, base_row=base_row, user_id=user_id, role=role)
    from app.services.packet_v2_progress import read_progress
    row = fetch_one(conn, """SELECT run_id,status,user_id,skill_version_snapshot_json,options_json,
        CASE WHEN status IN ('success','failed','cancelled') THEN output_object_json END AS output_object_json
        FROM general_runs WHERE run_id=%s""", (run_id,))
    packet = read_progress(conn, row) if row and row.get('skill_version_snapshot_json') else None
    business = read_business_progress(conn, run_id, run_status) if not packet else []
    def visible(event):
        normalized = _normalize_progress_event(event)
        if normalized['event_type'] == 'run_archive_changed' or packet and normalized['event_type'] in ('packet_progress', 'packet_stage'):
            return None
        return normalized if technical_access else _public_progress_event(event, normalized)
    visible_items = [projected for event in raw_items if (projected := visible(event))]
    current_raw = summary.get('current_event')
    current_step = visible(current_raw) if isinstance(current_raw, dict) else None
    next_after_seq = max([after_seq] + [int(item.get('seq') or 0) for item in raw_items])
    event_count = int(summary.get('event_count') or 0)
    # Hospital live stream: the finished report body, read once on the terminal read
    # only (same body the medcase report table stores). Only runs launched by the
    # hospital pages carry the opt-in option; every other run returns no body here
    # and is read through the mainline reader-checked result endpoints.
    from app.services.skill_run_draft import LIVE_OPTION
    hospital_run = (loads_json((row or {}).get('options_json'), {}) or {}).get(LIVE_OPTION) is True
    report_text = ""
    if include_report and hospital_run and run_status.strip().lower() in _PROGRESS_TERMINAL_STATUSES:
        from app.services.run_report_service import report_text_and_sources

        report_row = fetch_one(conn, "SELECT output, author_result_json, agent_trace_json, trace_json, output_object_json "
                                     "FROM general_runs WHERE run_id = %s", (run_id,)) or {}
        report_text = report_text_and_sources(
            conn, run_id, str(report_row.get("output") or ""), row=report_row, user_id=user_id, role=role)[0]

    # The draft is raw model text from one shared channel, with no per-reader source
    # check; only the run's launcher (who supplied every material of the run) gets it.
    # Other readers keep the progress events and the reader-checked terminal body.
    draft_reader = hospital_run and bool(user_id) and str((row or {}).get('user_id') or '') == str(user_id)

    return {
        # live_view tells the hospital stream it may show this run's display-only draft.
        **({"report_text": report_text, "live_view": draft_reader} if include_report else {}),
        "run_id": run_id,
        "runner_scope": runner_scope or "case",
        "status": run_status,
        "technical_access": technical_access,
        "current_step": current_step,
        "events": visible_items,
        "packet_progress": packet,
        "business_stages": business,
        "next_after_seq": next_after_seq,
        "event_count": event_count,
    }


def export_skill_runs(conn, *, skill_id, date_from=None, date_to=None, user_id, role, department) -> bytes:
    """One skill's author-shaped results in a period: one sheet per version, one row per object."""
    from app.services.batch_report_service import require_blueprint_export_access
    from app.services.skill_result_view_service import ResultViewError, author_runs_workbook
    where, params = _run_list_where(conn, user_id=user_id, role=role, department=department, skill_id=skill_id,
                                    date_from=date_from, date_to=date_to)
    top = fetch_all(conn, """SELECT gr.run_id, gr.inputs_json, gr.skill_version_id, gr.skill_version_snapshot_json """
                    + RUN_LIST_FROM + where + " ORDER BY gr.created_at", tuple(params))
    if not top:
        raise SkillRunRouteError(404, 'no_runs_to_export')
    ids = []
    denied = False
    for row in top:
        try:
            require_blueprint_export_access(conn, row['run_id'], user_id=user_id, role=role, parent=row)
        except ResultViewError as exc:
            denied |= exc.status != 404
            continue
        ids.append(row['run_id'])
    if not ids:
        if denied:
            raise SkillRunRouteError(403, 'access_denied')
        raise SkillRunRouteError(404, 'export_runs_not_readable')
    runs = fetch_all(conn, """SELECT gr.run_id, gr.parent_run_id, gr.created_at, gr.skill_version_id, gr.author_result_json,
        gr.output_object_json, gr.status, gr.options_json, gr.skill_version_snapshot_json, gr.cancel_requested_at,
        gr.warnings_json, gr.trace_json, gr.agent_trace_json, gr.input_files_json, gr.output_artifacts_json, gr.output_file_id,
        COALESCE(sv.version_label, gr.skill_version_id) AS version_label,
        NULLIF(sv.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' AS current_material_declaration
        FROM general_runs gr LEFT JOIN skill_versions sv USING (skill_id,skill_version_id)
        WHERE (gr.run_id = ANY(%s) OR gr.parent_run_id = ANY(%s)) AND gr.author_result_json IS NOT NULL
        ORDER BY gr.created_at""", (ids, ids))
    runs, skipped = _batch_children_shown(conn, runs, user_id=user_id, role=role)
    skipped += len(top) - len(ids)
    from app.services.workspace_material_binding import requires_result_readback
    from app.services.skill_result_view_service import run_view

    filtered = []
    for run in runs:
        if requires_result_readback(run):
            try:
                view = run_view(conn, run['run_id'], user_id=user_id, role=role)
            except ResultViewError:
                skipped += 1
                continue
            if view.get('source') != 'author':
                continue
            run['reader_view'] = view
        filtered.append(run)
    runs = filtered
    if not runs:
        raise SkillRunRouteError(404, 'no_author_results_to_export' if not skipped else 'export_runs_not_readable')
    edits = {}
    for edit in fetch_all(conn, 'SELECT * FROM result_edits WHERE run_id = ANY(%s) ORDER BY revision', ([r['run_id'] for r in runs],)):
        edits.setdefault(edit['run_id'], []).append(edit)
    data = author_runs_workbook(runs, edits, role=role)
    return _with_skipped_note(data, skipped) if skipped else data


def _with_skipped_note(data, skipped):
    """Say in the file itself which runs were left out and why."""
    from io import BytesIO
    from openpyxl import load_workbook
    from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE

    book = load_workbook(BytesIO(data))
    sheet = book.create_sheet('未导出说明')
    sheet.append(['未导出的运行数', '原因'])
    sheet.append([skipped, '这些运行的结果当前不可读取（例如：' + WORKSPACE_STEP_UNAVAILABLE + '）'])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _batch_children_as_shown(conn, runs, *, user_id, role) -> list[dict]:
    return _batch_children_shown(conn, runs, user_id=user_id, role=role)[0]


def _batch_children_shown(conn, runs, *, user_id, role):
    """A batch's objects leave only as its own result table shows them: the same identity checks and the
    record access of this reader now. An object the reader can no longer open stays a row without content."""
    from app.services.skill_result_view_service import batch_rows
    from app.services.skill_result_view_service import ResultViewError
    shown, refused = {}, set()
    for parent in dict.fromkeys(r['parent_run_id'] for r in runs if r['parent_run_id']):
        try:
            rows, _ = batch_rows(conn, parent, user_id=user_id, role=role)
        except ResultViewError:
            # The batch's own read gate refuses it now (for example a step skill was withdrawn).
            refused.add(parent)
            continue
        shown.update({row['child_run_id']: row for row in rows if row['child_run_id']})
    kept, skipped = [], 0
    for run in runs:
        if not run['parent_run_id']:
            kept.append(run)
            continue
        if run['parent_run_id'] in refused:
            skipped += 1
            continue
        row = shown.get(run['run_id'])
        if row is None:
            continue  # a run under this parent that is not one of its objects
        kept.append(dict(run, object_label=row['label'], result_completion=row.get('result_completion'), reader_view=row.get('view'),
            **({} if row['view'] else dict(hidden_reasons=row.get('reasons') or []))))
    return kept, skipped
