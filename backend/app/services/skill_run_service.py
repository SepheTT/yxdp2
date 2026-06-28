"""Public skill run service — formal execution with audit trail.

Provides version resolution, permission checking, and streaming execution
for the /skills/{id}/run-config and /skills/{id}/run-stream endpoints.

Semantics intentionally aligned with general_task_service.create_general_task,
NOT with skill_test.py (editor-only test interface).
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, AsyncGenerator, Optional

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.llm.data_stream_format import format_finish, format_text_delta
from app.services.clinical_method_bundle_service import CLINICAL_EVENT_RUNTIME_ADAPTER
from app.services.skill_config_service import infer_skill_scope, normalize_capability_type, normalize_skill_config
from app.services.skill_predicates import is_skill_active_published, is_skill_drift
from app.services.skill_service import _apply_skill_canonical_fields

logger = logging.getLogger(__name__)

_STREAM_LIFECYCLE_ERROR_CODES = {
    "skill_archived_must_restore_first",
    "skill_drift_repair_required",
    "skill_not_active_published",
}


# ─── Version resolution & permission check ────────────────────────────


def _resolve_skill_owner_id(skill: dict) -> str:
    return str(skill.get("owner_user_id") or skill.get("updated_by") or "system")


def _is_clinical_event_version(version: dict | None) -> bool:
    return str((version or {}).get("runtime_adapter") or "").strip() == CLINICAL_EVENT_RUNTIME_ADAPTER


def _is_skill_visible_to_user(skill: dict, *, user_id: str, is_admin: bool) -> bool:
    """Mirror skill detail visibility for public run endpoints."""
    if is_admin:
        return True

    owner_id = _resolve_skill_owner_id(skill)
    if owner_id in (user_id, "default"):
        return True

    visibility_scope = str(skill.get("visibility_scope") or "system")
    return visibility_scope in ("shared", "system")


def resolve_public_run_target(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
) -> dict:
    """Resolve run target for public run page.

    Returns dict with keys:
        skill, version, is_owner, is_installed, effective_install_source,
        can_run, block_reason, block_message
    """
    result: dict[str, Any] = {
        "skill": None,
        "version": None,
        "is_owner": False,
        "is_installed": False,
        "effective_install_source": None,
        "can_run": False,
        "block_reason": None,
        "block_message": None,
    }

    # Gate 1: skill exists
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        return result  # caller should raise 404
    if not _is_skill_visible_to_user(skill, user_id=user_id, is_admin=is_admin):
        return result  # caller should raise 404

    result["skill"] = skill
    owner_id = _resolve_skill_owner_id(skill)
    result["is_owner"] = (owner_id == user_id) or is_admin

    preview_version = fetch_one(
        conn,
        """SELECT runtime_adapter
           FROM skill_versions
           WHERE skill_id = %s AND is_published = 1
           ORDER BY created_at DESC, skill_version_id DESC LIMIT 1""",
        (skill_id,),
    )

    # Gate 2: execution_profile
    if skill.get("execution_profile") != "general_flexible" and not _is_clinical_event_version(preview_version):
        result["block_reason"] = "medical_strict"
        result["block_message"] = "该技能属于循证医学点评，需要进入点评流程执行"
        return result

    # Gate 3: lifecycle status
    if skill.get("status") == "archived":
        result["block_reason"] = "archived"
        result["block_message"] = "该技能已下线，请联系管理员"
        return result
    if is_skill_drift(skill):
        result["block_reason"] = "drift_repair_required"
        result["block_message"] = "该技能状态异常，请联系管理员修复后再使用"
        return result
    if skill.get("status") != "published":
        result["block_reason"] = "not_published"
        result["block_message"] = "该技能尚未发布"
        return result

    # Gate 4: install check (owner/admin/system scope bypass, but still honor installs if present)
    if not result["is_owner"]:
        install = fetch_one(
            conn,
            """SELECT install_id, user_id AS install_user_id,
                      installed_version_id, pin_version
               FROM skill_installs
               WHERE installed_skill_id = %s
                 AND user_id IN ('system', 'default', %s)
                 AND status = 'active'
               ORDER BY (user_id = %s) DESC LIMIT 1""",
            (skill_id, user_id, user_id),
        )
        if install:
            result["is_installed"] = True
            install_uid = install.get("install_user_id", "")
            if install_uid == user_id:
                result["effective_install_source"] = "user"
            elif install_uid == "system":
                result["effective_install_source"] = "system"
            else:
                result["effective_install_source"] = "default"
        elif str(skill.get("visibility_scope") or "user") != "system":
            result["block_reason"] = "install_required"
            result["block_message"] = "请先安装该技能后再运行"
            return result
    else:
        result["effective_install_source"] = "owner"

    # Gate 5: resolve version
    version = _resolve_version(conn, skill_id, user_id, result)
    if not version:
        result["block_reason"] = "no_published_version"
        result["block_message"] = "该技能没有已发布的版本"
        return result
    result["version"] = version

    runtime_mode = version.get("runtime_mode") or "default"

    # Gate 6: runtime readiness (deep_agent)
    if runtime_mode == "deep_agent" and version.get("runtime_status") != "ready":
        result["block_reason"] = "runtime_not_ready"
        result["block_message"] = "该技能的 Deep Agent 运行时未就绪"
        return result

    # Gate 7: bound files check (deep_agent)
    if runtime_mode == "deep_agent":
        if not _has_deep_agent_resources(conn, skill_id, version, user_id=user_id, is_admin=is_admin):
            result["block_reason"] = "no_bound_files"
            result["block_message"] = "该技能未绑定任何文件，无法执行"
            return result

    result["can_run"] = True
    return result


def _resolve_version(conn: Any, skill_id: str, user_id: str, target: dict) -> Optional[dict]:
    """Resolve the effective version for a run target."""
    if not target["is_owner"] and target["is_installed"]:
        install = fetch_one(
            conn,
            """SELECT installed_version_id, pin_version FROM skill_installs
               WHERE installed_skill_id = %s
                 AND user_id IN ('system', 'default', %s)
                 AND status = 'active'
               ORDER BY (user_id = %s) DESC LIMIT 1""",
            (skill_id, user_id, user_id),
        )
        if install and install.get("pin_version") and install.get("installed_version_id"):
            return fetch_one(
                conn,
                "SELECT * FROM skill_versions WHERE skill_version_id = %s AND (bundle_status IS NULL OR bundle_status = 'ready')",
                (install["installed_version_id"],),
            )
    # Default: latest published
    return fetch_one(
        conn,
        """SELECT * FROM skill_versions
           WHERE skill_id = %s AND is_published = 1
           ORDER BY created_at DESC, skill_version_id DESC LIMIT 1""",
        (skill_id,),
    )


def _has_deep_agent_resources(
    conn: Any, skill_id: str, version: dict, *, user_id: str, is_admin: bool
) -> bool:
    """Check if deep_agent has enough resources to run (aligned with general_task_service gate 8)."""
    from app.services.general_agent_runtime_service import resolve_bound_files
    from app.services.general_task_service import _build_file_role_context

    has_bundle = bool(version.get("bundle_root_path"))
    if has_bundle:
        return True

    bound_files = resolve_bound_files(conn, skill_id, user_id=user_id, is_admin=is_admin)
    if bound_files:
        return True

    frc = _build_file_role_context(
        conn, skill_id, user_id=user_id, is_admin=is_admin, include_data_tables=False,
    )
    if frc.get("has_visible_samples"):
        return True

    has_data_tables = bool(fetch_one(
        conn,
        "SELECT 1 FROM skill_data_tables WHERE skill_id = %s AND enabled = TRUE LIMIT 1",
        (skill_id,),
    ))
    return has_data_tables


def _load_package_summary(conn: Any, package_id: str | None) -> dict[str, Any]:
    package_key = str(package_id or "").strip()
    if not package_key:
        return {
            "package_id": None,
            "package_source_type": None,
            "package_source_ref": None,
            "package_source_repo": None,
            "package_source_path": None,
            "package_source_branch": None,
            "package_import_status": None,
            "package_pack_format": None,
        }

    row = fetch_one(
        conn,
        """
        SELECT package_id, source_type, source_ref, source_repo, source_path,
               source_branch, import_status, pack_format
        FROM skill_packages
        WHERE package_id = %s
        """,
        (package_key,),
    )
    if not row:
        return {
            "package_id": package_key,
            "package_source_type": None,
            "package_source_ref": None,
            "package_source_repo": None,
            "package_source_path": None,
            "package_source_branch": None,
            "package_import_status": None,
            "package_pack_format": None,
        }

    return {
        "package_id": row.get("package_id"),
        "package_source_type": row.get("source_type"),
        "package_source_ref": row.get("source_ref"),
        "package_source_repo": row.get("source_repo"),
        "package_source_path": row.get("source_path"),
        "package_source_branch": row.get("source_branch"),
        "package_import_status": row.get("import_status"),
        "package_pack_format": row.get("pack_format"),
    }


# ─── Run config builder ───────────────────────────────────────────────


def build_run_config(target: dict) -> dict:
    """Build the run-config response from a resolved target."""
    skill = target["skill"]
    version = target.get("version")
    if skill:
        skill = _apply_skill_canonical_fields(skill, version=version)

    config: dict[str, Any] = {
        "skill_id": skill["skill_id"] if skill else None,
        "skill_name": skill.get("skill_name") if skill else None,
        "skill_code": skill.get("skill_code") if skill else None,
        "skill_category": skill.get("skill_category") if skill else None,
        "execution_profile": skill.get("execution_profile") if skill else None,
        "skill_kind": skill.get("skill_kind") if skill else None,
        "domain_engine": skill.get("domain_engine") if skill else None,
        "capability_family": skill.get("capability_family") if skill else None,
        "domain_profile": skill.get("domain_profile") if skill else None,
        "clinical_intent": version.get("clinical_intent") if version else None,
        "selected_version_id": version.get("skill_version_id") if version else None,
        "selected_version_label": version.get("version_label") if version else None,
        "runtime_mode": (version.get("runtime_mode") or "default") if version else None,
        "runtime_adapter": skill.get("runtime_adapter") if skill else None,
        "runtime_status": version.get("runtime_status") if version else None,
        "output_object_types": skill.get("output_object_types") if skill else None,
        "input_schema": _parse_input_schema(version) if version else None,
        "can_run": target["can_run"],
        "block_reason": target["block_reason"],
        "block_message": target["block_message"],
        "is_owner": target["is_owner"],
        "is_installed": target["is_installed"],
        "effective_install_source": target["effective_install_source"],
    }
    return config


def get_run_config_v2(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
) -> Optional[dict]:
    run_target = resolve_public_run_target(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=is_admin,
    )
    skill = run_target.get("skill")
    if not skill:
        return None

    owner_id = _resolve_skill_owner_id(skill)
    is_owner = (owner_id == user_id) or is_admin

    version = run_target.get("version")
    if version is None:
        version = fetch_one(
            conn,
            """
            SELECT *
            FROM skill_versions
            WHERE skill_id = %s
            ORDER BY (CASE WHEN is_published = 1 THEN 1 ELSE 0 END) DESC, created_at DESC, skill_version_id DESC
            LIMIT 1
            """,
            (skill_id,),
        )
    if version and not is_owner and not version.get("is_published"):
        version = fetch_one(
            conn,
            """
            SELECT *
            FROM skill_versions
            WHERE skill_id = %s AND is_published = 1
            ORDER BY created_at DESC, skill_version_id DESC
            LIMIT 1
            """,
            (skill_id,),
        )

    skill_scope = infer_skill_scope(
        skill.get("skill_scope"),
        execution_profile=str(skill.get("execution_profile") or ""),
    )
    skill = _apply_skill_canonical_fields(skill, version=version)

    from app.services.launch_contract_service import infer_launch_contract
    from app.services.skill_service import resolve_preferred_entry_shell

    launch_contract = infer_launch_contract(skill=skill, version=version)
    preferred_entry_shell = resolve_preferred_entry_shell(
        skill,
        version,
        launch_contract=launch_contract,
    )
    package_summary = _load_package_summary(conn, version.get("package_id") if version else None)

    return {
        "skill_id": skill["skill_id"],
        "skill_name": skill.get("skill_name"),
        "skill_code": skill.get("skill_code"),
        "skill_category": skill.get("skill_category"),
        "execution_profile": skill.get("execution_profile"),
        "skill_scope": skill_scope,
        "capability_type": normalize_capability_type(skill.get("capability_type")),
        "skill_kind": skill.get("skill_kind"),
        "domain_engine": skill.get("domain_engine"),
        "capability_family": skill.get("capability_family"),
        "domain_profile": skill.get("domain_profile"),
        "selected_version_id": version.get("skill_version_id") if version else None,
        "selected_version_label": version.get("version_label") if version else None,
        "clinical_intent": version.get("clinical_intent") if version else None,
        "runtime_adapter": skill.get("runtime_adapter"),
        "output_object_types": skill.get("output_object_types"),
        "input_schema": _parse_input_schema(version) if version else None,
        "can_run": bool(run_target.get("can_run")),
        "block_reason": run_target.get("block_reason"),
        "block_message": run_target.get("block_message"),
        "is_owner": run_target.get("is_owner", is_owner),
        "is_installed": run_target.get("is_installed", False),
        "effective_install_source": run_target.get("effective_install_source"),
        "skill_config_json": normalize_skill_config(
            skill_scope,
            loads_json(version.get("skill_config_json"), {}) if version else {},
        ),
        "output_schema_json": loads_json(version.get("output_schema_json"), {}) if version else {},
        "preferred_entry_shell": preferred_entry_shell,
        "launch_contract": launch_contract,
        **package_summary,
    }


def _parse_input_schema(version: dict) -> Optional[dict]:
    """Parse input_schema_json, never exposing raw internal fields."""
    raw = version.get("input_schema_json")
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict):
        return {"source": data.get("source"), "fields": data.get("fields", [])}
    return None


# ─── Input validation ─────────────────────────────────────────────────


def validate_inputs(version: dict, inputs: dict[str, str]) -> list[str]:
    """Validate inputs against input_schema required fields.

    Returns list of missing required field keys. Empty list = valid.
    """
    schema = _parse_input_schema(version)
    if not schema:
        return []
    fields = schema.get("fields") or []
    missing = []
    for field in fields:
        if field.get("required") and not inputs.get(field.get("key", ""), "").strip():
            missing.append(field.get("key", "unknown"))
    return missing


# ─── Streaming execution ──────────────────────────────────────────────


async def stream_skill_run(
    conn: Any,
    skill: dict,
    version: dict,
    *,
    user_id: str,
    is_admin: bool,
    inputs: dict[str, str],
    input_files: list[str] | None = None,
    source: str = "public_run",
    safe_mode: bool = False,
    runtime_options: dict[str, Any] | None = None,
) -> tuple[str, AsyncGenerator[str, None]]:
    """Execute a formal skill run with audit trail, returning (run_id, stream).

    Writes to general_runs table for audit. The stream yields AI SDK Data Stream
    format lines (0: text delta, d: finish).
    """
    from app.services.general_task_service import (
        _build_file_role_context,
        _build_skill_runtime_tools,
        _execute_deep_agent,
        _execute_default,
        _validate_launch_contract_runtime_files,
        _resolve_runtime_files,
    )
    from app.services.general_agent_runtime_service import (
        freeze_bound_files_snapshot,
        resolve_bound_files,
    )

    skill_id = skill["skill_id"]
    runtime_mode = version.get("runtime_mode") or "default"
    runtime_file_ids = list(input_files or [])
    runtime_payload = runtime_options if isinstance(runtime_options, dict) else {}
    skill_run_context = runtime_payload.get("skill_run_context") if isinstance(runtime_payload.get("skill_run_context"), dict) else {}
    kb_scope = skill_run_context.get("kb_scope") if isinstance(skill_run_context.get("kb_scope"), dict) else {}
    data_source_scope = skill_run_context.get("data_source_scope") if isinstance(skill_run_context.get("data_source_scope"), dict) else {}
    selected_doc_ids = [
        str(item or "").strip()
        for item in (kb_scope.get("doc_ids") or [])
        if str(item or "").strip()
    ]
    selected_doc_collection_ids = [
        str(item or "").strip()
        for item in (kb_scope.get("collection_ids") or [])
        if str(item or "").strip()
    ]
    selected_table_ids = [
        str(item or "").strip()
        for item in (data_source_scope.get("table_ids") or [])
        if str(item or "").strip()
    ]

    # Build input_text from user inputs (concatenate all values)
    input_text = _build_input_text(version, inputs)

    if runtime_mode == "deep_agent" and safe_mode:
        raise ValueError("DEEP_AGENT_DISABLED")

    _validate_launch_contract_runtime_files(conn, version, runtime_file_ids)

    runtime_files: list[dict] = []
    if runtime_file_ids:
        runtime_files = _resolve_runtime_files(conn, runtime_file_ids, user_id, is_admin=is_admin)

    # Freeze file-role context
    frc = _build_file_role_context(
        conn, skill_id, user_id=user_id, is_admin=is_admin,
        include_data_tables=(runtime_mode != "deep_agent"),
        selected_doc_ids=selected_doc_ids,
        selected_doc_collection_ids=selected_doc_collection_ids,
        selected_table_ids=selected_table_ids,
    )
    file_role_context_snapshot = json.dumps(frc, ensure_ascii=False) if (frc.get("system") or frc.get("data")) else None

    # Resolve bound files for deep_agent
    bound_files_snapshot = None
    has_bundle = bool(version.get("bundle_root_path"))
    if runtime_mode == "deep_agent":
        bound_files = resolve_bound_files(
            conn,
            skill_id,
            user_id=user_id,
            is_admin=is_admin,
            selected_doc_ids=selected_doc_ids,
            selected_collection_ids=selected_doc_collection_ids,
        )
        has_data_tables = bool(fetch_one(
            conn,
            (
                "SELECT 1 FROM skill_data_tables WHERE skill_id = %s AND enabled = TRUE"
                + (" AND table_id = ANY(%s)" if selected_table_ids else "")
                + " LIMIT 1"
            ),
            (skill_id, selected_table_ids) if selected_table_ids else (skill_id,),
        ))
        if not bound_files and not runtime_files and not has_bundle and not frc.get("has_visible_samples") and not has_data_tables:
            raise ValueError("NO_BOUND_FILES")
        if bound_files:
            bound_files_snapshot = freeze_bound_files_snapshot(bound_files)

    # Create audit record
    run_id = str(uuid.uuid4())
    now = utc_now_iso()
    skill_snapshot = {
        "skill_id": skill_id,
        "skill_name": skill.get("skill_name"),
        "skill_version_id": version.get("skill_version_id"),
        "clinical_intent": version.get("clinical_intent"),
    }
    # Phase 2: snapshot user department
    _run_dept = None
    if user_id and user_id != "system":
        from app.services.auth_service import get_user_by_id as _get_u
        _u_row = _get_u(conn, user_id)
        if _u_row:
            _run_dept = _u_row.get("department") or None

    from app.services.general_task_service import build_inputs_snapshot, build_skill_version_snapshot

    options_payload = {"_source": source, **runtime_payload}
    skill_version_snapshot_json = json.dumps(
        build_skill_version_snapshot(version), ensure_ascii=False
    )
    inputs_snapshot_json = json.dumps(
        build_inputs_snapshot(
            input_text=input_text,
            input_files=runtime_file_ids,
            options=options_payload,
        ),
        ensure_ascii=False,
    )

    execute(
        conn,
        """INSERT INTO general_runs
           (run_id, skill_id, skill_version_id, user_id, engine_profile,
            input_text, input_files_json, options_json,
            skill_snapshot_json, skill_version_snapshot_json, inputs_json,
            status, runtime_mode,
            bound_files_snapshot_json, caller_is_admin,
            file_role_context_snapshot, department_id, visibility_scope, run_purpose, created_at)
           VALUES (%s, %s, %s, %s, 'general_flexible',
                   %s, %s, %s, %s, %s, %s, 'running', %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            run_id,
            skill_id,
            version.get("skill_version_id"),
            user_id,
            input_text[:2000],
            json.dumps(runtime_file_ids, ensure_ascii=False),
            json.dumps(options_payload, ensure_ascii=False),
            json.dumps(skill_snapshot, ensure_ascii=False),
            skill_version_snapshot_json,
            inputs_snapshot_json,
            runtime_mode,
            bound_files_snapshot,
            1 if is_admin else 0,
            file_role_context_snapshot,
            _run_dept,
            "user",
            "production_review",
            now,
        ),
    )
    conn.commit()

    async def generate() -> AsyncGenerator[str, None]:
        try:
            if runtime_mode == "workflow":
                from app.services.general_task_service import run_skill_sync

                def _run_workflow_sync() -> dict:
                    with get_conn() as workflow_conn:
                        return run_skill_sync(
                            workflow_conn,
                            skill_id=skill_id,
                            version=version,
                            input_text=input_text,
                            user_id=user_id,
                            is_admin=is_admin,
                            safe_mode=safe_mode,
                            runtime_file_ids=runtime_file_ids,
                            run_id_override=run_id,
                            lifecycle_enforcement="active_published",
                            run_purpose="production_review",
                            # Pass the full payload so run_skill_sync's UPSERT does
                            # not overwrite inputs_json's kb_scope / data_source_scope
                            # / runtime options that were captured at INSERT time.
                            options_override=dict(options_payload),
                        )

                result = await asyncio.to_thread(
                    _run_workflow_sync,
                )
                output = result.get("output", "")
                if output:
                    yield format_text_delta(output)
                _update_run_success(run_id)
                yield format_finish(finish_reason="stop")
                return
            if runtime_mode == "deep_agent":
                result = await asyncio.to_thread(
                    _execute_deep_agent,
                    run_id,
                    version,
                    input_text,
                    bound_files_snapshot,
                    runtime_files=runtime_files,
                    file_role_context=frc.get("system", ""),
                    sample_data_context=frc.get("data", ""),
                    runtime_options=runtime_payload,
                )
                formatted = _format_result(result)
                if formatted:
                    yield format_text_delta(formatted)
            else:
                # Default mode: build tools and run
                tools, executors, linearrag_trace = _build_skill_runtime_tools(
                    conn,
                    skill_id,
                    runtime_files=runtime_files,
                    user_id=user_id,
                    is_admin=is_admin,
                    runtime_options=runtime_payload,
                )
                if not tools:
                    # No tools: stream token-by-token
                    async for line in _stream_default_no_tools(
                        version, input_text,
                        run_id=run_id,
                        file_role_context=frc.get("system", ""),
                        sample_data_context=frc.get("data", ""),
                    ):
                        yield line
                else:
                    # With tools: run synchronously in thread, yield result
                    result = await asyncio.to_thread(
                        _execute_default,
                        version,
                        input_text,
                        tools=tools,
                        tool_executors=executors,
                        linearrag_trace=linearrag_trace,
                        run_id=run_id,
                        file_role_context=frc.get("system", ""),
                        sample_data_context=frc.get("data", ""),
                    )
                    output = result.get("output", "")
                    if output:
                        yield format_text_delta(output)

            yield format_finish(finish_reason="stop")

            # Update audit record: success
            _update_run_success(run_id)
        except ValueError as exc:
            code = str(exc)
            if code in _STREAM_LIFECYCLE_ERROR_CODES:
                logger.info("public run-stream lifecycle block for run_id=%s: %s", run_id, code)
                yield format_finish(finish_reason="error")
                _update_run_failed(run_id, error_text=code[:500], error_stage="lifecycle")
                return
            logger.exception("public run-stream error for run_id=%s", run_id)
            yield format_finish(finish_reason="error")
            _update_run_failed(run_id)
        except Exception:
            logger.exception("public run-stream error for run_id=%s", run_id)
            yield format_finish(finish_reason="error")
            _update_run_failed(run_id)

    return run_id, generate()


async def _stream_default_no_tools(
    version: dict,
    input_text: str,
    *,
    run_id: str | None = None,
    file_role_context: str = "",
    sample_data_context: str = "",
) -> AsyncGenerator[str, None]:
    """Stream default mode without tools — true token-by-token streaming."""
    from app.services.general_task_service import (
        _build_system_prompt,
        _extract_model_config,
    )
    from app.llm.chat_stream import stream_chat_completion

    system_prompt = _build_system_prompt(version, available_tools=frozenset())
    if file_role_context:
        system_prompt += "\n" + file_role_context
    if sample_data_context:
        input_text = f"{sample_data_context}\n\n{input_text}"

    mc = _extract_model_config(version)
    model = mc.get("model", "")
    temperature = mc.get("temperature")
    max_tokens = mc.get("max_tokens")

    async for event in stream_chat_completion(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": input_text},
        ],
        model=model or get_settings().llm_model_name,
        temperature=temperature,
        max_tokens=max_tokens,
        tools=None,
        task_name="general_task_stream",
        source_context={
            "source_kind": "general_run",
            "source_id": run_id or "unknown",
            "general_run_id": run_id,
        },
    ):
        if event.type == "text":
            yield format_text_delta(event.data)


def _build_input_text(version: dict, inputs: dict[str, str]) -> str:
    """Build input_text by substituting {{variables}} in prompt_template, or concatenating values.

    If logic_notes contains {{variable}} placeholders matching input keys,
    substitute them. Otherwise, logic_notes is a system prompt (not a template),
    so just concatenate user input values directly.
    """
    import re

    prompt_template = version.get("logic_notes") or ""

    # Check if the template actually has placeholders matching our input keys
    has_placeholders = False
    if prompt_template.strip():
        for key in inputs:
            if re.search(r"\{\{\s*" + re.escape(key) + r"\s*\}\}", prompt_template):
                has_placeholders = True
                break

    if has_placeholders:
        # Substitute {{variable}} placeholders
        result = prompt_template
        for key, value in inputs.items():
            result = re.sub(r"\{\{\s*" + re.escape(key) + r"\s*\}\}", value, result)
        return result

    # No matching placeholders — logic_notes is a system prompt, not a template.
    # Just concatenate user input values as the user message.
    return "\n".join(f"{k}: {v}" for k, v in inputs.items() if v.strip())


def build_pinned_skill_input_text(
    version: dict,
    pinned_inputs: dict[str, str] | None,
    conversation_history: list[dict],
    current_message: str,
    runtime_mode: str = "default",
) -> str:
    """Build input_text for a pinned skill turn.

    Combines structured context (from form), conversation history, and current message.
    History strategy differs by runtime_mode:
    - default: up to 20 text messages / 12k chars
    - deep_agent: last 1 round user+assistant / 4k chars
    """
    sections: list[str] = []

    # 1. Structured context from form inputs
    if pinned_inputs:
        structured = _build_input_text(version, pinned_inputs)
        if structured.strip():
            sections.append(f"[STRUCTURED_CONTEXT]\n{structured}\n[/STRUCTURED_CONTEXT]")

    # 2. Conversation history (text messages only)
    if conversation_history:
        # Filter to text messages only (user + assistant)
        text_msgs = [
            m for m in conversation_history
            if m.get("message_type") == "text" and m.get("role") in ("user", "assistant")
        ]

        if runtime_mode == "deep_agent":
            # deep_agent: only last 1 round, max 4k chars
            text_msgs = text_msgs[-2:]
            max_chars = 4000
        else:
            # default: up to 20 messages, max 12k chars
            text_msgs = text_msgs[-20:]
            max_chars = 12000

        history_lines: list[str] = []
        total_chars = 0
        for msg in text_msgs:
            content = (msg.get("content") or "").strip()
            if not content:
                continue
            label = "用户" if msg["role"] == "user" else "技能"
            line = f"{label}: {content}"
            if total_chars + len(line) > max_chars:
                break
            history_lines.append(line)
            total_chars += len(line)

        if history_lines:
            sections.append(f"[CONVERSATION]\n" + "\n".join(history_lines) + "\n[/CONVERSATION]")

    # 3. Current user message
    if current_message.strip():
        sections.append(f"[CURRENT_USER_MESSAGE]\n{current_message.strip()}\n[/CURRENT_USER_MESSAGE]")

    return "\n\n".join(sections)


def _format_result(result: dict) -> str:
    """Format deep_agent / tool-loop result for streaming output."""
    output = str(result.get("output") or "").strip()
    warnings = [str(item) for item in (result.get("warnings") or []) if str(item).strip()]
    artifacts = result.get("artifacts") or []

    sections: list[str] = [output] if output else []
    if warnings:
        sections.append("## Warnings\n" + "\n".join(f"- {item}" for item in warnings))
    if artifacts:
        artifact_lines = [
            f"- {item.get('name') or item.get('path')} ({item.get('size_bytes', 0)} bytes)"
            for item in artifacts
        ]
        sections.append("## Artifacts\n" + "\n".join(artifact_lines))
    return "\n\n".join(part for part in sections if part).strip()


# ─── Audit helpers ────────────────────────────────────────────────────


def _update_run_success(run_id: str) -> None:
    try:
        with get_conn() as conn:
            now = utc_now_iso()
            execute(
                conn,
                """UPDATE general_runs
                   SET status = 'success', ended_at = %s
                   WHERE run_id = %s""",
                (now, run_id),
            )
            conn.commit()
    except Exception:
        logger.exception("Failed to update run %s to success", run_id)


def _update_run_failed(
    run_id: str,
    *,
    error_text: str = "stream_error",
    error_stage: str | None = None,
) -> None:
    try:
        with get_conn() as conn:
            now = utc_now_iso()
            if error_stage:
                execute(
                    conn,
                    """UPDATE general_runs
                       SET status = 'failed', ended_at = %s, error_text = %s, error_stage = %s
                       WHERE run_id = %s""",
                    (now, error_text, error_stage, run_id),
                )
            else:
                execute(
                    conn,
                    """UPDATE general_runs
                       SET status = 'failed', ended_at = %s, error_text = %s
                       WHERE run_id = %s""",
                    (now, error_text, run_id),
                )
            conn.commit()
    except Exception:
        logger.exception("Failed to update run %s to failed", run_id)


# ─── Batch run summary for listSkills ─────────────────────────────────


def batch_run_summary(
    conn: Any,
    skill_ids: list[str],
    *,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, dict]:
    """Compute can_run / block_reason / effective_install_source for a list of skills.

    Returns {skill_id: {can_run, run_block_reason, effective_install_source}}.
    Uses batch queries to avoid N+1.
    """
    if not skill_ids:
        return {}

    # Batch: all skills
    skill_rows = fetch_all(
        conn,
        "SELECT skill_id, status, archived_at, execution_profile, owner_user_id, updated_by, visibility_scope FROM skills WHERE skill_id = ANY(%s)",
        (skill_ids,),
    )
    skill_map = {r["skill_id"]: r for r in skill_rows}

    # Batch: all installs for these skills visible to this user
    install_rows = fetch_all(
        conn,
        """SELECT installed_skill_id, user_id AS install_user_id, pin_version, installed_version_id
           FROM skill_installs
           WHERE installed_skill_id = ANY(%s)
             AND user_id IN ('system', 'default', %s)
             AND status = 'active'""",
        (skill_ids, user_id),
    )
    # Group by skill, pick highest priority (user > system > default)
    install_map: dict[str, dict] = {}
    for inst in install_rows:
        sid = inst["installed_skill_id"]
        existing = install_map.get(sid)
        if existing is None or _install_priority(inst, user_id) > _install_priority(existing, user_id):
            install_map[sid] = inst

    # Batch: latest published versions (used for owner / unpinned installs)
    latest_pub_rows = fetch_all(
        conn,
        """SELECT DISTINCT ON (skill_id)
                  skill_id, skill_version_id, runtime_mode, runtime_status, bundle_root_path, runtime_adapter
           FROM skill_versions
           WHERE skill_id = ANY(%s) AND is_published = 1
           ORDER BY skill_id, created_at DESC, skill_version_id DESC""",
        (skill_ids,),
    )
    latest_pub_map = {r["skill_id"]: r for r in latest_pub_rows}

    # Batch: pinned installed versions (must honor the exact installed version)
    pinned_version_ids = [
        inst["installed_version_id"]
        for inst in install_map.values()
        if inst.get("pin_version") and inst.get("installed_version_id")
    ]
    pinned_version_map: dict[str, dict] = {}
    if pinned_version_ids:
        pinned_rows = fetch_all(
            conn,
            """SELECT skill_id, skill_version_id, runtime_mode, runtime_status, bundle_root_path, runtime_adapter
               FROM skill_versions
               WHERE skill_version_id = ANY(%s)
                 AND (bundle_status IS NULL OR bundle_status = 'ready')""",
            (pinned_version_ids,),
        )
        pinned_version_map = {r["skill_version_id"]: r for r in pinned_rows}

    results: dict[str, dict] = {}
    for sid in skill_ids:
        skill = skill_map.get(sid)
        if not skill:
            results[sid] = {"can_run": False, "run_block_reason": None, "effective_install_source": None}
            continue

        owner_uid = skill.get("owner_user_id") or skill.get("updated_by")
        is_owner = (owner_uid == user_id) or is_admin

        if skill.get("status") == "archived":
            results[sid] = {"can_run": False, "run_block_reason": "archived", "effective_install_source": None}
            continue
        if is_skill_drift(skill):
            results[sid] = {"can_run": False, "run_block_reason": "drift_repair_required", "effective_install_source": None}
            continue
        if not is_skill_active_published(skill):
            results[sid] = {"can_run": False, "run_block_reason": "not_published", "effective_install_source": None}
            continue

        # Install check
        install = install_map.get(sid)
        is_system_visible = str(skill.get("visibility_scope") or "user") == "system"
        if not is_owner and not install and not is_system_visible:
            results[sid] = {"can_run": False, "run_block_reason": "install_required", "effective_install_source": None}
            continue

        if is_owner:
            eis = "owner"
        elif install:
            iuid = install.get("install_user_id", "")
            eis = "user" if iuid == user_id else ("system" if iuid == "system" else "default")
        else:
            eis = None

        # Effective version: pinned install first, otherwise latest published.
        version = None
        if not is_owner and install and install.get("pin_version") and install.get("installed_version_id"):
            version = pinned_version_map.get(install["installed_version_id"])
        else:
            version = latest_pub_map.get(sid)

        if not version:
            results[sid] = {"can_run": False, "run_block_reason": "no_published_version", "effective_install_source": eis}
            continue

        if skill.get("execution_profile") != "general_flexible" and not _is_clinical_event_version(version):
            results[sid] = {"can_run": True, "run_block_reason": None, "effective_install_source": "case_workflow"}
            continue

        rm = version.get("runtime_mode") or "default"
        if rm == "deep_agent" and version.get("runtime_status") != "ready":
            results[sid] = {"can_run": False, "run_block_reason": "runtime_not_ready", "effective_install_source": eis}
            continue

        # Keep the summary aligned with run-config/run-stream semantics.
        if rm == "deep_agent" and not _has_deep_agent_resources(
            conn, sid, version, user_id=user_id, is_admin=is_admin,
        ):
            results[sid] = {"can_run": False, "run_block_reason": "no_bound_files", "effective_install_source": eis}
            continue

        results[sid] = {"can_run": True, "run_block_reason": None, "effective_install_source": eis}

    return results


def _install_priority(install: dict, user_id: str) -> int:
    uid = install.get("install_user_id", "")
    if uid == user_id:
        return 3
    if uid == "system":
        return 2
    return 1  # default
