"""Dedicated conversational entry for published Skills.

This is a new surface, not a change to the chat/pinned/`run_skill` paths: it
composes the existing public run launch (`create_general_task`) and the existing
run progress log (`/skill-runs/{run_id}/stream`), so a record-bound Skill can be
asked turn by turn without forking upstream chat semantics.

A turn is one background run. The conversation key rides in the run's options,
which is how history is read back without a new table.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.core.database import fetch_all, loads_json
from app.schemas.auth import CurrentUser
from app.services.general_task_service import create_general_task
from app.services.patient_record_publish_service import has_encounter_input
from app.services.skill_run_router_service import (
    RUN_CONCLUSION_SQL,
    SkillRunRouteError,
    _error_detail,
    map_general_task_error,
)
from app.services.skill_run_service import resolve_public_run_target

PRIMARY_TEXT_KEYS = ("focus_scope", "focus", "question", "input", "content")
RECORD_TYPES = ("encounter", "list<encounter>")
TEXT_TYPES = ("text", "textarea", "string")
MAX_TURNS = 100


def conversation_key(user_id: str, skill_id: str, encounter_id: str, version_id: str) -> str:
    """One patient-facing thread per user/skill/record version."""
    return f"{user_id}:{skill_id}:{encounter_id}:{version_id}"


def conversation_entry_policy(version: dict[str, Any]) -> dict[str, Any]:
    """Version-declared override; record-binding is mandatory when schema asks."""
    config = version.get("skill_config_json")
    config = config if isinstance(config, dict) else loads_json(config, {}) or {}
    declared = config.get("conversation_entry") if isinstance(config, dict) else None
    declared = declared if isinstance(declared, dict) else {}
    return {
        "enabled": declared.get("enabled", True) is not False,
        "requires_record": has_encounter_input(version),
    }


def _start_fields(version: dict[str, Any]) -> list[dict[str, Any]]:
    compiled = version.get("compiled_dsl")
    if not isinstance(compiled, dict):
        compiled = loads_json(version.get("compiled_dsl_json"), {}) or {}
    if version.get("runtime_mode") == "workflow" and isinstance(compiled, dict) \
            and str(compiled.get("format") or "") == "general_workflow_v2":
        from app.services.general_workflow_v2_service import workflow_v2_start_fields

        return workflow_v2_start_fields(compiled)
    schema = version.get("input_schema")
    if not isinstance(schema, dict):
        schema = loads_json(version.get("input_schema_json"), {}) or {}
    return [field for field in (schema.get("fields") or []) if isinstance(field, dict)]


def _primary_text_key(fields: list[dict[str, Any]]) -> str:
    for name in PRIMARY_TEXT_KEYS:
        if any(str(field.get("key") or "") == name for field in fields):
            return name
    for field in fields:
        if str(field.get("type") or "") in TEXT_TYPES:
            return str(field.get("key") or "")
    return ""


def _build_general_input(version: dict[str, Any], *, encounter_id: str, version_id: str,
                         content: str, inputs: dict[str, Any]) -> tuple[dict[str, Any], str]:
    fields = _start_fields(version)
    resource = {"encounter_id": encounter_id, "version_id": version_id}
    general_input: dict[str, Any] = dict(inputs or {})
    for field in fields:
        name = str(field.get("key") or "")
        if not name:
            continue
        kind = str(field.get("type") or "")
        if kind == "encounter":
            general_input[name] = resource
        elif kind == "list<encounter>":
            general_input[name] = [resource]
    primary = _primary_text_key(fields)
    input_text = ""
    if primary and str(content or "").strip():
        general_input[primary] = str(content).strip()
    elif not primary:
        input_text = str(content or "").strip()
    return general_input, input_text


def accept_turn(conn: Any, user: CurrentUser, payload: dict[str, Any]) -> dict[str, Any]:
    skill_id = str(payload.get("skill_id") or "").strip()
    if not skill_id:
        raise HTTPException(422, _error_detail("skill_id_required", "请选择一个智能体"))
    content = str(payload.get("content") or "").strip()
    inputs = payload.get("inputs") if isinstance(payload.get("inputs"), dict) else {}
    if not content and not inputs:
        raise HTTPException(422, _error_detail("turn_content_required", "请填写本轮要问的内容"))

    try:
        target = resolve_public_run_target(
            conn,
            skill_id,
            user_id=user.user_id,
            is_admin=user.is_admin,
            version_id=str(payload.get("skill_version_id") or "").strip() or None,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    skill = target.get("skill") if isinstance(target.get("skill"), dict) else {}
    version = target.get("version") if isinstance(target.get("version"), dict) else {}
    if not skill or not version:
        raise HTTPException(404, _error_detail("skill_not_found", "智能体不存在"))
    if not target.get("can_run"):
        raise HTTPException(422, _error_detail(
            "skill_not_runnable",
            str(target.get("reason") or "这个智能体当前不可运行"),
        ))

    policy = conversation_entry_policy(version)
    if not policy["enabled"]:
        raise HTTPException(409, _error_detail(
            "conversation_entry_disabled",
            "这个智能体未开放会话入口，请使用运行页。",
        ))

    encounter_id = str(payload.get("encounter_id") or "").strip()
    record_version_id = str(payload.get("version_id") or "").strip()
    if policy["requires_record"] and (not encounter_id or not record_version_id):
        raise HTTPException(422, _error_detail(
            "record_binding_required",
            "这个智能体必须绑定一位患者的病历版本后才能提问。",
        ))

    general_input, input_text = _build_general_input(
        version,
        encounter_id=encounter_id,
        version_id=record_version_id,
        content=content,
        inputs=inputs,
    )
    key = conversation_key(
        user.user_id,
        skill_id,
        encounter_id if policy["requires_record"] else "",
        record_version_id if policy["requires_record"] else str(version.get("skill_version_id") or ""),
    )
    from app.services.skill_run_draft import LIVE_OPTION

    options: dict[str, Any] = {
        "_source": "skill_conversation",
        "skill_conversation_key": key,
        LIVE_OPTION: True,  # hospital page: live draft and report replay
    }
    if content:
        options["skill_conversation_content"] = content[:4000]

    task_payload = {
        "skill_id": skill_id,
        "input_text": input_text,
        "general_input": general_input,
        "input_files": payload.get("input_files") or [],
        "supplementary_files": payload.get("supplementary_files") or [],
        "options": options,
        "safe_mode": False,
    }
    try:
        result = create_general_task(
            conn,
            task_payload,
            user_id=user.user_id,
            is_admin=user.is_admin,
            skill_version_id=str(version.get("skill_version_id") or "") or None,
        )
    except ValueError as exc:
        mapped = map_general_task_error(exc)
        raise HTTPException(mapped.status_code, mapped.detail) from exc

    return {
        "run_id": result["run_id"],
        "status": result.get("status") or "queued",
        "skill_id": skill_id,
        "skill_version_id": version.get("skill_version_id"),
        "conversation_key": key,
        "question": content,
    }


def _report_bodies(conn: Any, run_ids: list[str]) -> dict[str, str]:
    """每轮的报告正文：与运行流回放、报告表存的是同一份。"""
    from app.services.run_report_service import report_rows_by_run, report_text_and_sources

    material = report_rows_by_run(conn, run_ids)
    bodies: dict[str, str] = {}
    for run_id in run_ids:
        row = material.get(str(run_id)) or {}
        text, _sources = report_text_and_sources(conn, run_id, str(row.get("output") or ""), row=row)
        if text:
            bodies[str(run_id)] = text
    return bodies


def list_turns(conn: Any, user: CurrentUser, payload: dict[str, Any]) -> dict[str, Any]:
    skill_id = str(payload.get("skill_id") or "").strip()
    encounter_id = str(payload.get("encounter_id") or "").strip()
    version_id = str(payload.get("version_id") or "").strip()
    if not skill_id:
        raise HTTPException(422, _error_detail("skill_id_required", "请选择一个智能体"))
    key = conversation_key(user.user_id, skill_id, encounter_id, version_id)
    rows = fetch_all(
        conn,
        f"""
        SELECT gr.run_id, gr.status, gr.created_at, gr.ended_at,
               COALESCE(gr.options_json::jsonb->>'skill_conversation_content', gr.input_text) AS question,
               ({RUN_CONCLUSION_SQL}) AS conclusion,
               COALESCE(gr.error_text, '') AS error,
               EXISTS (SELECT 1 FROM mda_medcase_result r WHERE r.id = gr.run_id) AS saved
          FROM general_runs gr
         WHERE gr.user_id = %s
           AND gr.skill_id = %s
           AND gr.options_json::jsonb->>'skill_conversation_key' = %s
         ORDER BY gr.created_at ASC, gr.run_id ASC
         LIMIT %s
        """,
        (user.user_id, skill_id, key, MAX_TURNS),
    )
    bodies = _report_bodies(conn, [str(row["run_id"]) for row in rows])
    return {
        "items": [
            {
                "run_id": row["run_id"],
                "status": row["status"],
                "question": row.get("question") or "",
                "conclusion": row.get("conclusion") or "",
                # The finished report body, the same text the run stream replays
                # and the same text 「保存报告」 writes: a reopened conversation
                # shows the report itself, not a link to it.
                "report": bodies.get(str(row["run_id"]), ""),
                "saved": bool(row.get("saved")),
                # 失败的那一轮要让读者知道为什么停：界面不能只留一句“没有正文”。
                "error": row.get("error") or "",
                "created_at": row.get("created_at"),
                "ended_at": row.get("ended_at"),
            }
            for row in rows
        ],
        "conversation_key": key,
    }
