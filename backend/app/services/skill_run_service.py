"""Public skill run service — formal execution with audit trail.

Provides version resolution, permission checking, and streaming execution
for the /skills/{id}/run-config and /skills/{id}/run-stream endpoints.

Semantics intentionally aligned with general_task_service.create_general_task,
NOT with skill_test.py (editor-only test interface).
"""
from __future__ import annotations

from app.services.general_run_persistence import execute_run_write as execute

from app.llm.provider_quota import find_quota_error, CODE as QUOTA_CODE
from app.services.material_blocks.supplements import public_projection

from contextlib import nullcontext

from psycopg.errors import LockNotAvailable

import asyncio
import json
import logging
import uuid
from typing import Any, AsyncGenerator, Optional

from app.core.config import get_settings
from app.core.database import bounded_run_connection, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.llm.data_stream_format import format_finish, format_text_delta
from app.services.clinical_method_bundle_service import CLINICAL_EVENT_RUNTIME_ADAPTER
from app.services.external_operation_skill_tools import (
    build_external_operation_run_proof,
    resolve_eligible_version_bindings,
)
from app.services import skill_access_policy
from app.services.skill_config_service import infer_skill_scope, normalize_capability_type, normalize_skill_config
from app.services.skill_predicates import is_skill_active_published, is_skill_drift
from app.services.skill_runtime_policy import resolve_runtime_policy
from app.services.skill_service import _apply_skill_canonical_fields

logger = logging.getLogger(__name__)
RECORD_BUSY = '病历正在被其他操作占用，请几秒后再试。'

# Stable block reason the run entry reports while the V2 flag is off. The
# runtime raises `general_workflow_v2 is disabled`; this is the same fact,
# answered before the user presses 运行.
WORKFLOW_V2_DISABLED_BLOCK_REASON = "workflow_v2_disabled"

_STREAM_LIFECYCLE_ERROR_CODES = {
    "skill_archived_must_restore_first",
    "skill_drift_repair_required",
    "skill_not_active_published",
}


class AuthoringResultContractError(ValueError):
    """A general-authoring result violated its own declared output contract.

    Carries the stable ``authoring_result_*`` code so the stream can report a
    real failure instead of marking an unusable run as successful.
    """


def _requires_authoring_result_contract(version: dict) -> bool:
    """True when this version declares a general_authoring_apply_v1 contract.

    Workflow versions are excluded on purpose: ``run_skill_sync`` already owns
    their validation, and we do not want a second validator for the same object.
    """
    from app.core.database import loads_json

    if str(version.get("runtime_mode") or "default") == "workflow":
        return False
    from app.services.authoring_form_assembler import behavior_meta
    meta = behavior_meta(loads_json(version.get("authoring_meta_json"), {}))
    return isinstance(meta, dict) and meta.get("schema_version") == "general_authoring_apply_v1"


def _assert_authoring_result_contract(version: dict, result: dict) -> None:
    """Run the single existing validator over a streamed result.

    Reuses ``general_task_service._validate_general_authoring_result_contract``
    so the saved/public streaming path enforces exactly the same contract as the
    synchronous runner; it is a no-op for non-authoring versions.
    """
    from app.services.general_task_service import _validate_general_authoring_result_contract

    try:
        _validate_general_authoring_result_contract(version, result)
    except ValueError as exc:
        raise AuthoringResultContractError(str(exc)) from exc


# ─── Version resolution & permission check ────────────────────────────


def _resolve_skill_owner_id(skill: dict) -> str:
    return str(skill.get("owner_user_id") or skill.get("updated_by") or "system")


def _is_clinical_event_version(version: dict | None) -> bool:
    return str((version or {}).get("runtime_adapter") or "").strip() == CLINICAL_EVENT_RUNTIME_ADAPTER


def resolve_run_version(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    version_id: str | None = None,
    head_department: str | None = None,
    allow_install: bool = True,
    published_request_only: bool = False,
    include_form_version: bool = False,
) -> dict | None:
    """Limit the version range first, then let runtime policy select within it."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        return None
    requested = str(version_id or "").strip() or None
    department_visible = bool(head_department and head_department == skill.get("department_id"))
    is_owner_or_admin = is_admin or (skill.get("owner_user_id") or skill.get("updated_by")) == user_id
    has_broad_version_access = is_owner_or_admin or skill.get("visibility_scope") in {"shared", "system"}
    installed = None
    if not has_broad_version_access:
        if allow_install:
            installed = skill_access_policy.installed_published_version_id(conn, skill_id, user_id=user_id)
        if (installed and requested and requested != installed) or (not installed and not department_visible):
            return None

    if not skill_access_policy.can_view_skill_detail(
        is_owner_or_admin=is_owner_or_admin,
        installed_version_id=installed,
        get_published_version=lambda: (
            skill_access_policy.latest_published_skill_version(conn, skill_id, fetch_one_fn=fetch_one) or {}
        ).get("version_label"),
    ):
        return None

    # A visible draft or unknown ID is a 404 at the directory, even when the
    # actor cannot run the skill. The regular form can show a blocked pin.
    if published_request_only and requested and not installed and not fetch_one(
        conn,
        "SELECT 1 FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s AND is_published = 1",
        (requested, skill_id),
    ):
        return None

    # Department visibility permits browsing but does not grant a runnable version.
    if has_broad_version_access or installed:
        decision = resolve_runtime_policy(
            conn,
            skill_id,
            user_id=user_id,
            is_admin=is_admin,
            purpose="public_run",
            require_general=True,
            explicit_version_id=requested or installed,
            require_published_version=True,
            prefetched_skill=skill,
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )
    else:
        decision = {"skill": skill, "can_run": False, "reason": "install_required"}
    decision["launch_version_id"] = requested or decision.get("version_id") or installed
    decision["requested_version_id"] = requested
    decision["installed_only_version_id"] = installed
    if decision.get("reason") == "archived":
        # Reuse the exact install grant. The runtime policy stops at archive
        # status, so this is a notice version and never a runnable version.
        if installed:
            decision["archived_install_version"] = installed
        if include_form_version:
            archive_pin = requested or installed
            form_version = fetch_one(conn, """SELECT skill_version_id FROM skill_versions
                WHERE skill_id=%s AND is_published=1 AND (%s::text IS NULL OR skill_version_id=%s)
                ORDER BY created_at DESC, skill_version_id DESC LIMIT 1""", (skill_id, archive_pin, archive_pin))
            if archive_pin and not form_version:
                return None
            decision["form_version"] = form_version
        return decision
    if include_form_version and not decision.get("can_run") and not requested:
        if installed:
            decision["form_version"] = fetch_one(
                conn,
                "SELECT * FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s AND is_published = 1",
                (installed, skill_id),
            )
        else:
            decision["form_version"] = fetch_one(
                conn,
                """
                SELECT * FROM skill_versions WHERE skill_id = %s
                  AND (is_published = 1 OR %s)
                ORDER BY (CASE WHEN is_published = 1 THEN 1 ELSE 0 END) DESC, created_at DESC, skill_version_id DESC
                LIMIT 1
                """,
                (skill_id, bool(decision.get("is_owner"))),
            )
    return decision


def resolve_public_run_target(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    version_id: str | None = None,
    record_version_ids: list[str] | None = None,
    head_department: str | None = None,
    allow_install: bool = True,
    published_request_only: bool = False,
    include_form_version: bool = False,
) -> dict:
    """Resolve run target for public run page.

    ``version_id`` is the exact published version the caller asked for — the
    publish handoff opens ``立即运行`` on a specific version, and a run entry
    that quietly executed "whatever is published now" would break that promise.
    The shared selector applies the install grant and runtime policy before
    this function checks execution prerequisites. An unusable explicit pin
    is reported as a block without substituting another version.

    Returns dict with keys:
        skill, version, requested_version_id, is_owner, is_installed,
        effective_install_source, can_run, block_reason, block_message
    """
    requested_version_id = str(version_id or "").strip() or None
    result: dict[str, Any] = {
        "skill": None,
        "version": None,
        "requested_version_id": requested_version_id,
        "is_owner": False,
        "is_installed": False,
        "effective_install_source": None,
        "can_run": False,
        "block_reason": None,
        "block_message": None,
    }

    decision = resolve_run_version(
        conn, skill_id, user_id=user_id, is_admin=is_admin, version_id=requested_version_id,
        head_department=head_department, allow_install=allow_install,
        published_request_only=published_request_only,
        include_form_version=include_form_version,
    )
    if decision is None:
        return result
    skill = decision["skill"]
    archived_install_version = decision.get("archived_install_version")

    result["skill"] = skill
    result["form_version"] = decision.get("form_version")
    result["installed_only_version_id"] = decision.get("installed_only_version_id")
    result["is_owner"] = bool(decision.get("is_owner"))
    result["is_installed"] = bool(archived_install_version or decision.get("is_installed"))
    if archived_install_version:
        result["archived_install_version"] = archived_install_version
    result["effective_install_source"] = decision.get("effective_install_source")

    reason = decision.get("reason")
    if not decision.get("can_run"):
        if reason == "not_general_flexible":
            result["block_reason"] = "unsupported_execution_profile"
            result["block_message"] = "该版本的执行配置已停用"
        elif reason == "archived":
            result["block_reason"] = "archived"
            result["block_message"] = str(skill.get("archived_reason") or "该能力已下线，请联系管理员")
        elif reason == "drift_repair_required":
            result["block_reason"] = "drift_repair_required"
            result["block_message"] = "该技能状态异常，请联系管理员修复后再使用"
        elif reason == "not_published":
            result["block_reason"] = "not_published"
            result["block_message"] = "该技能尚未发布"
        elif reason == "install_required":
            result["block_reason"] = "install_required"
            result["block_message"] = "请先安装该技能后再运行"
        elif reason == "runtime_not_ready":
            result["block_reason"] = "runtime_not_ready"
            result["block_message"] = "该技能的 Deep Agent 运行时未就绪"
        elif requested_version_id and reason == "no_published_version":
            # A pin that cannot resolve is its own failure. Falling back to the
            # current published version here would run something the caller did
            # not ask for.
            result["block_reason"] = "requested_version_not_runnable"
            result["block_message"] = "指定的版本不可运行：请确认它属于该能力且已发布"
        else:
            result["block_reason"] = "no_published_version"
            result["block_message"] = "该技能没有已发布的版本"
        return result

    version = decision.get("version")
    result["version"] = version

    runtime_mode = version.get("runtime_mode") or "default"

    # Gate 7: the material a workspace adapter declared (any runtime), then
    # bound files for an ordinary deep agent.
    from app.services.workspace_material_binding import public_policy

    material_policy = public_policy(conn, version, user_id=user_id)
    if material_policy is not None:
        result['material_policy'] = material_policy
        if not material_policy['available']:
            result.update(block_reason='workspace_material_unavailable', block_message='绑定的主资料暂不可用。')
            return result
    if runtime_mode == "deep_agent":
        if material_policy is None and not _has_deep_agent_resources(conn, skill_id, version, user_id=user_id, is_admin=is_admin):
            result["block_reason"] = "no_bound_files"
            result["block_message"] = "该技能未绑定任何文件，无法执行"
            return result

    from app.services.patient_record_run_context import version_prerequisite
    prerequisite = version_prerequisite(version, conn=conn, record_version_ids=record_version_ids, user_id=user_id)
    if prerequisite is None and runtime_mode == 'workflow':
        from app.services.batch_check_service import fixed_batch_child
        definition = loads_json(version.get('compiled_dsl_json'), {}) or {}
        child = fixed_batch_child(conn, definition)
        if child:
            pinned = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                (child['skill_id'], child['skill_version_id']))
            if pinned:
                prerequisite = version_prerequisite(pinned, conn=conn, record_version_ids=record_version_ids, user_id=user_id)
    if prerequisite:
        result['block_reason'] = prerequisite['code']
        result['block_message'] = prerequisite['message']
        return result
    result["can_run"] = True
    return result


def _stream_readback(run_id, user_id):
    """The checked readback text of a material-bound run, or None when the run has no readback."""
    from fastapi import HTTPException
    from app.services.workspace_material_binding import requires_result_readback, result_readback, saved_row

    with get_conn() as conn:
        run = saved_row(conn, run_id)
        if not run or not requires_result_readback(run):
            return None
        try:
            # Readers receive the saved row (output included), as on the detail routes.
            readback = result_readback(conn, {**fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,)),
                                              **run}, user_id=user_id)
        except (HTTPException, ValueError, TypeError, KeyError, OSError):
            return ''
        return ((readback or [{}])[0] or {}).get('output') or '' if readback is not None else None


def _has_deep_agent_resources(
    conn: Any, skill_id: str, version: dict, *, user_id: str, is_admin: bool
) -> bool:
    """Check if deep_agent has enough resources to run (aligned with general_task_service gate 8)."""
    from app.services.general_agent_runtime_service import resolve_bound_files
    from app.services.general_task_service import _build_file_role_context
    from app.services.workspace_material_binding import declaration, public_policy

    if declaration(version) is not None:
        return public_policy(conn, version, user_id=user_id)['available']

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
        **({'material_policy': target['material_policy']} if 'material_policy' in target else {}),
    }
    return config


def _run_page_table_batch_entry(conn, version, *, user_id, is_admin):
    """Resolve a registered table shell for this exact child, including old skill-only registrations."""
    meta = loads_json((version or {}).get('authoring_meta_json'), {}) or {}
    entry = meta.get('table_batch_entry') if isinstance(meta, dict) else None
    batch_id = entry.get('skill_id') if isinstance(entry, dict) else None
    if not batch_id:
        return None
    from app.services.platform_batch_wrapper import platform_batch_wrapper_child
    for candidate in fetch_all(conn, """SELECT * FROM skill_versions WHERE skill_id=%s AND is_published=1
            ORDER BY created_at DESC,skill_version_id DESC""", (batch_id,)):
        if platform_batch_wrapper_child(conn, candidate) != (version.get('skill_id'), version.get('skill_version_id')):
            continue
        target = resolve_public_run_target(conn, batch_id, user_id=user_id, is_admin=is_admin,
                                           version_id=candidate['skill_version_id'])
        if target.get('can_run'):
            return {'skill_id': batch_id, 'skill_version_id': candidate['skill_version_id']}
    return None


def _table_declared_columns(conn, version, table_profile, table_batch_entry):
    """Expose only column labels on the authorized, exact table entry."""
    if not version or not (table_profile or table_batch_entry):
        return []
    from app.services.authoring_workspace_table import policy_for
    if policy := policy_for(version):
        fields = [field for fields in policy['check_fields'].values() for field in fields]
        if policy.get('group_key_field'):
            fields.append(policy['group_key_field'])
        return [dict(key=field, label=field, required=True) for field in dict.fromkeys(fields)]
    if table_profile:
        from app.services.platform_batch_wrapper import platform_batch_wrapper_child
        child = platform_batch_wrapper_child(conn, version)
        if child:
            version = fetch_one(conn, 'SELECT input_schema_json FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', child)
    schema = loads_json((version or {}).get('input_schema_json'), {}) or {}
    columns = schema.get('table_columns') if isinstance(schema, dict) else None
    if not isinstance(columns, list) or not 0 < len(columns) <= 100:
        return []
    result = []
    labels = set()
    for column in columns:
        if not isinstance(column, dict) or not isinstance(column.get('required'), bool):
            return []
        value = column.get('label')
        label = value.strip() if isinstance(value, str) else ''
        if not label or len(label) > 80 or label.casefold() in labels or any(c in label for c in ('\n', '\r', '\t')):
            return []
        labels.add(label.casefold())
        result.append(dict(label=label, required=column['required']))
    return result


def table_preparation_config(conn, version, *, table_profile=None, table_batch_entry=None, show_columns=True):
    from app.services.authoring_workspace_table import policy_for
    from app.services.fixed_batch_authoring import table_grouping

    policy = policy_for(version or {}) if table_profile or table_batch_entry else None
    return dict(table_columns=_table_declared_columns(conn, version, table_profile, table_batch_entry) if show_columns else [],
                batch_grouping=table_grouping(version or {}), **({'table_input_policy': policy} if policy else {}))


def get_run_config_v2(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    version_id: str | None = None,
    record_version_ids: list[str] | None = None,
    head_department: str | None = None,
    allow_install: bool = True,
    published_request_only: bool = False,
) -> Optional[dict]:
    run_target = resolve_public_run_target(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=is_admin,
        version_id=version_id,
        include_form_version=not published_request_only,
        head_department=head_department,
        allow_install=allow_install,
        published_request_only=published_request_only,
        **(dict(record_version_ids=record_version_ids) if record_version_ids else {}),
    )
    skill = run_target.get("skill")
    if not skill:
        return None

    if run_target.get("block_reason") == "archived":
        archived_version = run_target.get("form_version")
        return dict(skill_id=skill_id, skill_name=skill.get('skill_name'), skill_code=skill.get('skill_code'),
            skill_category=skill.get('skill_category'), skill_scope=skill.get('skill_scope') or 'general',
            requested_version_id=run_target["requested_version_id"], selected_version_published=bool(archived_version),
            selected_version_id=(archived_version or {}).get('skill_version_id'),
            can_run=False, block_reason='archived', block_message=run_target['block_message'],
            skill_config_json={}, output_schema_json={})

    owner_id = _resolve_skill_owner_id(skill)
    is_owner = (owner_id == user_id) or is_admin

    requested_version_id = run_target.get("requested_version_id")
    version = run_target.get("version") or run_target.get("form_version")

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

    # Which runner this Version really is, read from the compiled definition the
    # host stored — the same field the runtime dispatches on. The run page may
    # not infer it from a URL parameter, and a Version whose row schema predates
    # the graph projection still gets the right form because the graph, not the
    # row, answers here.
    workflow_format, _, workflow_output_schema = _workflow_projection(version)

    # With the V2 flag off the runtime refuses this Version — the run itself
    # fails closed with `general_workflow_v2 is disabled`. The run page has to
    # say so *before* the user presses 运行, otherwise the rollback state offers
    # an action it will not honour and the user learns about the rollback from a
    # failed run. Only this answer changes; the Version, its history and its
    # form stay readable, which is what "published V2 history remains readable"
    # requires.
    can_run = bool(run_target.get("can_run"))
    block_reason = run_target.get("block_reason")
    block_message = run_target.get("block_message")
    if workflow_format == "general_workflow_v2":
        from app.services.general_workflow_v2_service import workflow_v2_enabled

        if not workflow_v2_enabled():
            can_run = False
            block_reason = WORKFLOW_V2_DISABLED_BLOCK_REASON
            block_message = "流程运行已暂时关闭，这个版本现在不能运行；已发布的内容仍然可以查看。"

    table_profile = None
    from app.services.user_table_review import qualified_definition as user_table_definition, PROFILE as USER_TABLE_PROFILE
    if version and user_table_definition(loads_json(version.get('compiled_dsl_json'),{})):
        table_profile=USER_TABLE_PROFILE
    # Authored to review one table object (its "·表格批量" entry reviews whole tables).
    authoring_meta = loads_json(version.get('authoring_meta_json'), {}) if version else {}
    table_object_skill = isinstance(authoring_meta, dict) and bool(
        authoring_meta.get('table_batch_intent') or authoring_meta.get('table_batch_entry'))

    table_batch_entry = (_run_page_table_batch_entry(conn, version, user_id=user_id, is_admin=is_admin)
                         if skill_scope == "general" else None)
    if skill_scope == "general" and isinstance(authoring_meta, dict) and authoring_meta.get('table_batch_entry') and not table_batch_entry:
        can_run = False
        block_reason = 'table_batch_unavailable'
        block_message = '这个能力的当前版本还没有可运行的表格流程，请联系创建者确认发布状态。'

    alternatives = []
    if block_reason == 'PATIENT_RECORD_FACTS_PAUSED' and not run_target.get('installed_only_version_id'):
        for candidate in fetch_all(conn, "SELECT * FROM skill_versions WHERE skill_id=%s AND is_published=1 ORDER BY created_at DESC", (skill_id,)):
            if candidate['skill_version_id'] == (version or {}).get('skill_version_id'):
                continue
            alternative = resolve_public_run_target(conn, skill_id, user_id=user_id, is_admin=is_admin,
                version_id=candidate['skill_version_id'], record_version_ids=record_version_ids,
                head_department=head_department, allow_install=allow_install)
            if alternative.get('can_run'):
                alternatives.append(dict(version_id=candidate['skill_version_id'], label=candidate.get('version_label') or '其他已发布版本'))
    from app.services.published_version_display import published_version_numbers
    version_numbers = published_version_numbers(conn, [skill_id]) if version else {}
    return {
        "selected_version_number": version_numbers.get((version or {}).get("skill_version_id")),
        "description": skill.get("description") or skill.get("clinical_intent") or (version or {}).get("clinical_intent"),
        "selected_version_published": bool((version or {}).get("is_published")),
        "table_batch_entry": table_batch_entry,
        **table_preparation_config(conn, version, table_profile=table_profile,
                                   table_batch_entry=table_batch_entry, show_columns=can_run),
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
        # Echoed so the run page can prove the pin it opened with is the version
        # the form and the submit will actually use.
        "requested_version_id": requested_version_id,
        "version_pinned": bool(
            requested_version_id
            and version
            and str(version.get("skill_version_id") or "") == requested_version_id
        ),
        "clinical_intent": version.get("clinical_intent") if version else None,
        # Without this the run page read "default" for every version and told a
        # published workflow it was a plain model answer.
        "runtime_mode": (version.get("runtime_mode") or "default") if version else None,
        "runtime_adapter": skill.get("runtime_adapter"),
        "output_object_types": skill.get("output_object_types"),
        "workflow_format": workflow_format,
        "table_review_profile": table_profile,
        "table_object_skill": table_object_skill,
        "input_schema": _parse_input_schema(version, conn=conn) if version else None,
        "can_run": can_run,
        "block_reason": block_reason,
        "block_message": block_message,
        "alternative_versions": alternatives,
        "is_owner": run_target.get("is_owner", is_owner),
        "is_installed": run_target.get("is_installed", False),
        "effective_install_source": run_target.get("effective_install_source"),
        "skill_config_json": normalize_skill_config(
            skill_scope,
            loads_json(version.get("skill_config_json"), {}) if version else {},
        ),
        "output_schema_json": workflow_output_schema
        or (loads_json(version.get("output_schema_json"), {}) if version else {}),
        "preferred_entry_shell": preferred_entry_shell,
        "launch_contract": launch_contract,
        **({'material_policy': run_target['material_policy']} if 'material_policy' in run_target else {}),
        **package_summary,
    }


def _compiled_definition(version: dict | None) -> dict:
    """The Version's stored compiled definition, as a dict."""
    if not version:
        return {}
    compiled = version.get("compiled_dsl")
    if not isinstance(compiled, dict):
        compiled = loads_json(version.get("compiled_dsl_json"), {})
    return compiled if isinstance(compiled, dict) else {}


def _workflow_projection(version: dict | None) -> tuple[Optional[str], Optional[dict], Optional[dict]]:
    """``(workflow_format, input_schema, output_schema)`` for this Version.

    Only a workflow Version has a format at all, and only ``general_workflow_v2``
    projects its schemas here — V1 keeps whatever its own editor wrote.
    """
    if not version or (version.get("runtime_mode") or "default") != "workflow":
        return None, None, None
    compiled = _compiled_definition(version)
    workflow_format = str(compiled.get("format") or "").strip() or None
    if workflow_format != "general_workflow_v2":
        return workflow_format, None, None
    from app.services.general_workflow_v2_service import project_workflow_v2_io_schema

    projected = project_workflow_v2_io_schema(compiled)
    return workflow_format, projected["input_schema"], projected["output_schema"]


def _parse_input_schema(version: dict, *, conn=None) -> Optional[dict]:
    """Parse input_schema_json, never exposing raw internal fields.

    A ``general_workflow_v2`` Version answers from its graph instead: the start
    step is the only editable owner of that form, and the row's copy can lag it
    (the editor autosaves the definition, not the row's schema). Validating a
    run against the lagging copy would block inputs the graph accepts.
    """
    workflow_format, projected, _ = _workflow_projection(version)
    if workflow_format == "general_workflow_v2" and projected is not None:
        if conn is not None:
            from app.services.batch_check_service import fixed_batch_child
            frozen = fixed_batch_child(conn, _compiled_definition(version))
            if frozen:
                from app.services.patient_record_skill_input import schema_fields
                child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (frozen['skill_version_id'],))
                projected['fields'].extend(f for f in schema_fields(child or {}) if f.get('decision_input'))
        return projected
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


def validate_inputs(version: dict, inputs: dict[str, Any]) -> list[str]:
    """Validate inputs against input_schema required fields.

    Returns list of missing required field keys. Empty list = valid.
    """
    schema = _parse_input_schema(version)
    if not schema:
        return []
    fields = schema.get("fields") or []
    missing = []
    for field in fields:
        # Resource inputs are strongly validated by the launch owner, rather
        # than treated as strings (including missing required encounters).
        if field.get("type") == "encounter":
            continue
        value = inputs.get(field.get("key", ""), "")
        if isinstance(value, (dict, list)):
            continue  # The launch owner must inspect resource-shaped objects first.
        if field.get("required") and not str(value or "").strip():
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
    inputs: dict[str, Any],
    input_files: list[str] | None = None,
    supplementary_files: list[dict] | None = None,
    case_id: str | None = None,
    source: str = "public_run",
    safe_mode: bool = False,
    runtime_options: dict[str, Any] | None = None,
    lifecycle_enforcement: str = "active_published",
    run_purpose: str = "production_review",
    reserved_run_id: str | None = None,
    expected_material_revision: str | None = None,
    workspace_material_binding: dict | None = None,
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
    _validate_launch_contract_runtime_files(conn, version, list(input_files or []))
    if run_purpose == "studio_eval":
        from app.services.material_blocks.templates import assert_template_selection
        assert_template_selection(loads_json(version.get("skill_config_json"), {}) or {}, privileged=is_admin)
    runtime_mode = version.get("runtime_mode") or "default"
    runtime_file_ids = list(input_files or [])
    from app.services.patient_record_skill_input import parse_input
    from app.services import workspace_material_binding as material_bindings
    from app.services import managed_workflow

    managed_workflow.reject_independent_step(version)
    inputs = material_bindings.public_payload(inputs)
    text_inputs, encounter_input = parse_input(
        conn, version, inputs, user_id=user_id, input_files=runtime_file_ids,
        supplementary_files=supplementary_files, case_id=case_id,
    )
    runtime_payload = material_bindings.public_payload(runtime_options) if isinstance(runtime_options, dict) else {}
    run_id = reserved_run_id or str(uuid.uuid4())
    has_material = False
    if workspace_material_binding is not None:
        has_material, projection = material_bindings.validate_trial_launch(
            conn, workspace_material_binding, skill_id=skill_id, version=version, run_id=run_id,
            user_id=user_id, run_purpose=run_purpose, reserved_run_id=reserved_run_id,
            input_files=runtime_file_ids, supplementary_files=supplementary_files)
        runtime_payload.update(projection)
        runtime_payload.setdefault(material_bindings.KEY, workspace_material_binding)
    elif material_bindings.declaration(version) is not None or managed_workflow.definition(version) is not None:
        has_material = material_bindings.bind_formal_material(conn, version, runtime_payload, run_id=run_id,
            user_id=user_id, run_purpose=run_purpose, input_files=runtime_file_ids,
            supplementary_files=supplementary_files, inputs=inputs)
    from app.services.per_check_packet_contract import reject_external_packet_options
    reject_external_packet_options(runtime_payload)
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

    # Freeze the exact readable KB scope at run creation. The retrieval gateway
    # authorizes Skill retrieval against this persisted snapshot; without it,
    # runs launched from /skills/{id}/run-stream could see the tool but every
    # search failed with run_scope_unavailable and fell back to full-file reads.
    from app.services.skill_reference_scope_service import freeze as freeze_references
    frozen_kb_doc_ids, reference_doc_ids = freeze_references(
        conn, skill_id=skill_id, version=version, user_id=user_id, is_admin=is_admin,
        run_purpose=run_purpose, options=runtime_payload, run_id=run_id, requested_scope={
            "doc_ids": selected_doc_ids,
            "collection_ids": selected_doc_collection_ids,
        },
    )
    runtime_payload["kb_scope"] = {
        "doc_ids": list(dict.fromkeys(frozen_kb_doc_ids)),
        "collection_ids": [],
    }

    # Build input_text from user inputs (concatenate all values)
    from app.services.skill_run_router_service import _stringify_general_value

    resources = set()
    if runtime_mode == 'workflow' and _compiled_definition(version).get('format') == 'general_workflow_v2':
        from app.services.general_workflow_v2_service import workflow_v2_start_fields
        resources = {f['key'] for f in workflow_v2_start_fields(_compiled_definition(version))
                     if f['type'] in ('encounter', 'list<encounter>')}
        text_inputs = {k: v for k, v in text_inputs.items() if k not in resources}
    if encounter_input or any(isinstance(v, (dict, list)) for v in text_inputs.values()):
        text_inputs = {k: _stringify_general_value(v) for k, v in text_inputs.items()}
    from app.services.run_fields import split_inputs, with_block
    text_inputs, asked_block, _asked = split_inputs(version, text_inputs)
    input_text = _build_input_text(version, text_inputs)
    if encounter_input and not input_text.strip():
        input_text = "分析本次绑定的一次就诊。"
    input_text = with_block(input_text, asked_block)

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
        reference_doc_ids=reference_doc_ids,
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
            reference_doc_ids=reference_doc_ids,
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
        if not encounter_input and not has_material and not bound_files and not runtime_files and not has_bundle and not frc.get("has_visible_samples") and not has_data_tables:
            raise ValueError("NO_BOUND_FILES")
        if bound_files:
            bound_files_snapshot = freeze_bound_files_snapshot(bound_files)

    # Which protocol this run really executes under, from the same owner every
    # other run entry uses. Leaving it out of the INSERT let PostgreSQL's
    # `code_block_v1` default stand, so a saved-Version Tool Runtime preview was
    # audited as the protocol it is not — and anything aggregating runs by
    # protocol read the wrong answer.
    from app.services.general_task_service import _resolve_execution_protocol

    effective_execution_protocol = _resolve_execution_protocol(dict(version))

    # Create audit record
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
    for key in ('_runtime_input_pool','_workflow_runtime_limits'):
        options_payload.pop(key,None)
    if runtime_mode == "workflow":
        workflow_inputs = dict(inputs)
        compiled_definition = _compiled_definition(version)
        if str(compiled_definition.get("format") or "") == "general_workflow_v2":
            # The run API carries every form value as a string; V2's start step
            # refuses implicit conversion. Interpret them here, against the
            # types that graph itself declares, so a number or yes/no field is
            # runnable from the same run entry as a text field.
            from app.services.general_workflow_v2_service import coerce_workflow_v2_start_inputs

            workflow_inputs = coerce_workflow_v2_start_inputs(compiled_definition, workflow_inputs)
        options_payload["_workflow_inputs"] = workflow_inputs
    from app.services.general_task_service import freeze_packet_run_options
    from app.services.material_blocks.record_writing import freeze_run_options as freeze_writing_options
    freeze_writing_options(version, options_payload)
    freeze_packet_run_options(version, run_id, options_payload, conn=conn)
    if '_packet_execution' in options_payload:
        runtime_payload['_packet_execution'] = options_payload['_packet_execution']
    version_snapshot = build_skill_version_snapshot(version, conn=conn, packet_snapshot=options_payload.get('_packet_execution'))
    if run_purpose == "studio_eval":
        source_meta = (loads_json(version.get("authoring_meta_json"), {}) or {}).get("form_source") or {}
        if source_meta.get("workspace_root_id"):
            version_snapshot["_workspace_root_id"] = source_meta["workspace_root_id"]
    from app.services.runtime_limits import freeze_version
    version_snapshot['_runtime_limits_enabled'] = True
    if runtime_mode in ('default','deep_agent'):
        version_snapshot['_runtime_limits'] = freeze_version(conn, version, record=bool(encounter_input))
    # Managed external operation snapshot. Written into the run snapshot — never
    # copied into skill_versions — so publish must query a real successful
    # studio_eval run and recompute the binding rather than trust a stored
    # "tested" flag. Recorded for every run purpose so a production run stays
    # auditable about which connection revision it actually used. Which writes
    # were actually exercised is *not* recorded here: that fact only exists
    # after execution, in the run's host-written events.
    external_bindings = resolve_eligible_version_bindings(conn, version)
    if external_bindings:
        version_snapshot["external_operation_proof"] = build_external_operation_run_proof(
            conn, external_bindings
        )
    skill_version_snapshot_json = json.dumps(version_snapshot, ensure_ascii=False)
    inputs_snapshot = build_inputs_snapshot(
        input_text=input_text,
        input_files=runtime_file_ids,
        options=options_payload,
    )
    # Text rendering is for the model; host bindings need the original values
    # on every entry point, including the saved-version Studio preview.
    inputs_snapshot["general_input"] = inputs
    inputs_snapshot_json = json.dumps(inputs_snapshot, ensure_ascii=False)

    from app.services.encounter_skill_run_launch import freeze_run
    try:
        with freeze_run(conn, run_id, encounter_input, **(
                {"expected_material_revision": expected_material_revision} if expected_material_revision else {}
        )) if encounter_input else nullcontext():
            if encounter_input:
                # This runs on the event loop. A record row held by a request whose own commit waits
                # for the loop would never be released, so a busy record fails fast instead of
                # freezing every request.
                execute(conn, "SET LOCAL lock_timeout = '5s'")
            from app.services.launch_contract_service import freeze_encounter_supplements
            frozen_supplements = freeze_encounter_supplements(conn, version, supplementary_files, user_id=user_id, encounter=encounter_input)
            if frozen_supplements:
                inputs_snapshot["supplementary_files"] = frozen_supplements
                inputs_snapshot_json = json.dumps(inputs_snapshot, ensure_ascii=False)
            from app.services.content_deployment_service import capture_content_release_run_proof
            release_proof = capture_content_release_run_proof(conn, version, inputs_snapshot)
            if release_proof:
                version_snapshot["content_release_proof"] = release_proof
                skill_version_snapshot_json = json.dumps(version_snapshot, ensure_ascii=False)
            actual_file_ids = runtime_file_ids + [f["file_id"] for f in frozen_supplements]
            execute(
                conn,
                """INSERT INTO general_runs
                   (run_id, skill_id, skill_version_id, user_id, engine_profile,
                    input_text, input_files_json, options_json,
                    skill_snapshot_json, skill_version_snapshot_json, inputs_json,
                    status, runtime_mode, execution_protocol,
                    bound_files_snapshot_json, caller_is_admin,
                    file_role_context_snapshot, department_id, visibility_scope, run_purpose, created_at)
                   VALUES (%s, %s, %s, %s, 'general_flexible',
                           %s, %s, %s, %s, %s, %s, 'running', %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    run_id,
                    skill_id,
                    version.get("skill_version_id"),
                    user_id,
                    input_text[:2000],
                    json.dumps(actual_file_ids, ensure_ascii=False),
                    json.dumps(options_payload, ensure_ascii=False),
                    json.dumps(skill_snapshot, ensure_ascii=False),
                    skill_version_snapshot_json,
                    inputs_snapshot_json,
                    runtime_mode,
                    effective_execution_protocol,
                    bound_files_snapshot,
                    1 if is_admin else 0,
                    file_role_context_snapshot,
                    _run_dept,
                    "user",
                    run_purpose,
                    now,
                ),
            )
            from app.services.batch_check_service import freeze_batch_if_eligible, stream_launch_freezes
            if runtime_mode == 'workflow' and stream_launch_freezes(version, run_purpose):
                # Saved-version previews and published streaming launches enter the
                # same fixed-batch owner as formal launch, before the parent commits
                # (the runtime later re-enters the frozen marker). This owner rechecks
                # the author, published child, record ACLs and record input requirements.
                freeze_batch_if_eligible(conn, run_id, compiled_definition, workflow_inputs,
                    user_id=user_id, safe_mode=safe_mode)
    except LockNotAvailable as exc:
        raise ValueError(RECORD_BUSY) from exc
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
                            general_input=inputs,
                            user_id=user_id,
                            is_admin=is_admin,
                            safe_mode=safe_mode,
                            runtime_file_ids=runtime_file_ids,
                            supplementary_files=supplementary_files,
                            run_id_override=run_id,
                            lifecycle_enforcement=lifecycle_enforcement,
                            run_purpose=run_purpose,
                            # Pass the full payload so run_skill_sync's UPSERT does
                            # not overwrite inputs_json's kb_scope / data_source_scope
                            # / runtime options that were captured at INSERT time.
                            options_override=dict(options_payload),
                        )

                result = await asyncio.to_thread(
                    _run_workflow_sync,
                )
                output = result.get("output", "")
                readback = await asyncio.to_thread(_stream_readback, run_id, user_id)
                if readback is not None:
                    # A bound workflow streams what its readers get: the checked readback.
                    output = readback
                if output:
                    yield format_text_delta(output)
                _update_run_success(run_id)
                yield format_finish(finish_reason="stop")
                return
            # Only the non-streaming branches produce a result object worth
            # projecting; the no-tools branch streams raw text and stays as-is.
            streamed_result: dict | None = None
            if runtime_mode == "deep_agent":
                def _run_deep_agent_sync() -> dict:
                    # A host connection of its own, opened in this worker
                    # thread — the same shape the workflow branch above uses.
                    # Tool Runtime only assembles this exact Version's managed
                    # external-operation tools when it is handed a host
                    # connection, so without one a saved-Version preview could
                    # never produce the studio_eval proof its own publish gate
                    # demands. Sharing the request's connection across threads
                    # is not the alternative: that is what the workflow branch
                    # already refuses to do.
                    from app.services.skill_run_router_service import progress_stage_code
                    from app.services.general_run_event_service import append_general_run_event
                    seen_stages = set()

                    def progress(event):
                        stage = progress_stage_code(event.get('event_type'), event.get('payload') or {})
                        if stage is None or stage in seen_stages:
                            return
                        try:
                            with get_conn() as event_conn:
                                append_general_run_event(event_conn, run_id, event_type='preview_stage',
                                                         status='running', payload={'stage': stage})
                                event_conn.commit()
                            seen_stages.add(stage)
                        except Exception as exc:
                            logger.warning('preview_stage_unavailable', extra={'exception_type': type(exc).__name__})

                    with get_conn() as agent_conn:
                        return _finish_streamed_execution(run_id, version, runtime_mode, lambda: _execute_deep_agent(
                            run_id,
                            version,
                            input_text,
                            bound_files_snapshot,
                            conn=agent_conn,
                            runtime_files=runtime_files,
                            file_role_context=frc.get("system", ""),
                            sample_data_context=frc.get("data", ""),
                            runtime_options=runtime_payload,
                            # Caller identity travels with the connection: the
                            # tool layer resolves ACL and bindings against the
                            # user who actually started this run.
                            run_user_id=user_id,
                            run_is_admin=is_admin,
                            run_department_id=_run_dept,
                            run_purpose=run_purpose,
                            progress_callback=progress if run_purpose == "studio_eval" else None,
                        ), conn=agent_conn)

                result = await asyncio.to_thread(_run_deep_agent_sync)
                formatted = _format_result(result, technical=is_admin or run_purpose != "studio_eval")
                if formatted:
                    yield format_text_delta(formatted)
                streamed_result = result
            else:
                # Use the same host finalizer for streamed and synchronous runs.
                # Judgements cannot be published token-by-token before evidence verification.
                from app.services.general_task_service import _new_prompt_runtime_receipt_registry
                registry = _new_prompt_runtime_receipt_registry(run_id)
                tools, executors, linearrag_trace = _build_skill_runtime_tools(
                    conn, skill_id, runtime_files=runtime_files, user_id=user_id,
                    is_admin=is_admin, runtime_options=runtime_payload,
                    external_operation_bindings=external_bindings,
                    run_purpose=run_purpose, receipt_registry=registry,
                )
                result = await asyncio.to_thread(
                    _execute_default, version, input_text,
                    tools=tools, tool_executors=executors, linearrag_trace=linearrag_trace,
                    run_id=run_id, file_role_context=frc.get("system", ""),
                    sample_data_context=frc.get("data", ""), receipt_registry=registry,
                )
                _assert_authoring_result_contract(version, result)
                if result.get("output"):
                    yield format_text_delta(result["output"])
                streamed_result = result

            patient_report_failed = bool(
                streamed_result and streamed_result.get("patient_record_report_active") is True
                and streamed_result.get("status") != "success"
            )
            # Persist the validated object before closing the stream.
            if streamed_result and streamed_result.get("patient_record_report_active") is True:
                if runtime_mode != "deep_agent":
                    _update_run_success(run_id, streamed_result, runtime_mode=runtime_mode)
                yield format_finish(finish_reason="error" if patient_report_failed else "stop")
                return
            # Update audit record: success
            if runtime_mode != "deep_agent":
                _update_run_success(run_id, streamed_result, runtime_mode=runtime_mode)
            yield format_finish(finish_reason="error" if streamed_result and streamed_result.get('status') == 'failed' else "stop")
        except AuthoringResultContractError as exc:
            # The model produced an answer that does not satisfy the version's own
            # declared output contract.  Nothing valid was streamed, so the run is a
            # real execution failure rather than a success with bad content.
            code = str(exc)
            logger.info(
                "authoring result contract violated for run_id=%s: %s", run_id, code
            )
            _update_run_failed(run_id, error_text=code[:500], error_stage="execution")
            yield format_finish(finish_reason="error")
            return
        except ValueError as exc:
            code = str(exc)
            if code in _STREAM_LIFECYCLE_ERROR_CODES:
                logger.info("public run-stream lifecycle block for run_id=%s: %s", run_id, code)
                _update_run_failed(run_id, error_text=code[:500], error_stage="lifecycle")
                yield format_finish(finish_reason="error")
                return
            logger.exception("public run-stream error for run_id=%s", run_id)
            _update_run_failed(run_id)
            yield format_finish(finish_reason="error")
        except Exception:
            logger.exception("public run-stream error for run_id=%s", run_id)
            _update_run_failed(run_id)
            yield format_finish(finish_reason="error")

    if encounter_input and runtime_mode == 'deep_agent':
        from app.services.skill_stream_keepalive import with_keepalive
        return run_id, with_keepalive(generate())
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

    # A general-authoring version carries a declared result contract, so its raw
    # text must be buffered and validated before anything reaches the client.
    # Streaming tokens first would show an invalid answer that we then have to
    # retract.  Every other version keeps true token-by-token streaming.
    buffer_for_contract = _requires_authoring_result_contract(version)
    buffered: list[str] = []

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
            if buffer_for_contract:
                buffered.append(event.data)
            else:
                yield format_text_delta(event.data)

    if buffer_for_contract:
        # Raises AuthoringResultContractError, which the caller turns into
        # finishReason=error + general_runs.status=failed.
        _assert_authoring_result_contract(version, {"output": "".join(buffered)})
        for chunk in buffered:
            yield format_text_delta(chunk)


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


def _format_result(result: dict, *, technical=True) -> str:
    """Format deep_agent / tool-loop result for streaming output."""
    output = str(result.get("output") or "").strip()
    if not technical:
        report = result.get('output_object')
        if isinstance(report, dict) and report.get('encounter_ref'):
            if report.get('schema_version') == 'check_items/v1':
                from app.services.check_items_contract import render
                return render(report)
            if all(key in report for key in ('facts', 'issues', 'gaps')):
                from app.services.patient_record_result_contract import render_report
                return render_report(report)
            return ''
        return output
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


def _finish_streamed_execution(run_id: str, version: dict, runtime_mode: str, execute_fn, *, conn=None) -> dict:
    """The executing thread owns persistence even when the HTTP waiter leaves."""
    result = None
    recovery_needed = False
    try:
        result = execute_fn()
        from app.services.general_run_cancel_service import intent_requested
        if conn is not None and intent_requested(conn, run_id):
            from app.services.common_result_exit_service import verify_submission
            report = result.get('output_object')
            coverage = report.get('material_coverage') if isinstance(report, dict) else None
            if (result.get('record_writing_active') is True and isinstance(report, dict)
                    and isinstance(report.get('record_writing'), dict)
                    and verify_submission(result, run_id=run_id, version_id=version.get('skill_version_id'))):
                result = {**result, 'status': 'cancelled'}
            elif ((result.get('output_object') or {}).get('execution_mode') == 'per_check_packet/v2'
                    and verify_submission(result, run_id=run_id)):
                result = {**result, 'status': 'cancelled'}
            elif (result.get('status') == 'cancelled'
                    and result.get('patient_record_report_active') is True
                    and isinstance(report, dict) and isinstance(coverage, dict)
                    and report.get('record_reading_contract') == 'skill_loop_v1'
                    and coverage.get('interrupted') is True
                    and isinstance(result.get('trace'), dict)
                    and result['trace'].get('cancelled') is True
                    and coverage.get('stop_reason') in ('cancelled', None)
                    and verify_submission(result, run_id=run_id, version_id=version.get('skill_version_id'))):
                # The host already cancelled and sealed this safe partial report.
                pass
            else:
                result = {**result, 'status': 'cancelled', 'output': '', 'output_object': None}
        from app.services.common_result_exit_service import submit_result, submission_input
        result = submit_result(result, version=version, run_id=run_id,
            original_input=submission_input(version, None, conn=conn, run_id=run_id))
        # Cancellation has no final answer to validate against a success contract.
        if result.get("status") != "cancelled":
            _assert_authoring_result_contract(version, result)
        from app.services.general_task_service import _runtime_result_terminal_status, _single_result_json
        # Arranged before the row lock: the arrangement is a model call.
        author_json = (_single_result_json(version, result, run_id=run_id)
                       if result.get("record_writing_active") is True or _runtime_result_terminal_status(result) == "success" else None)
        if conn is None:
            _update_run_success(run_id, result, runtime_mode=runtime_mode, author_result_json=author_json)
        else:
            _update_run_success(run_id, result, runtime_mode=runtime_mode, conn=conn, author_result_json=author_json)
            # This worker owns the final boundary: receipts, drafts and the
            # terminal row become durable together before its waiter returns.
            conn.commit()
        recovery_needed = result.get('status') in ('failed', 'cancelled') and not result.get('output') and not result.get('output_object')
        return result
    except Exception as exc:
        recovery_needed = True
        logger.exception("Streamed %s execution failed for run_id=%s", runtime_mode, run_id)
        # The independent failure writer cannot lock our run until the host
        # releases it. Its failed terminal must survive the outer rollback.
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                logger.warning('stream_execution_connection_unavailable run_id=%s', run_id)
        quota_error = find_quota_error(exc)
        failure = dict(error_text=str(quota_error or exc)[:500],
            error_stage=QUOTA_CODE if quota_error else getattr(exc, 'error_stage', 'execution'))
        partial_trace = getattr(exc, 'partial_trace', None)
        if partial_trace is None and isinstance(result, dict):
            partial_trace = result.get('trace')
        if isinstance(partial_trace, dict):
            failure['partial_trace'] = partial_trace
        _update_run_failed(run_id, runtime_mode=runtime_mode, **failure)
        raise
    finally:
        from app.services.packet_v2_contract import enabled
        if recovery_needed and enabled(version):
            from app.services.packet_result_recovery_service import schedule_terminal_packet_recovery
            schedule_terminal_packet_recovery(run_id)


def _update_run_success(
    run_id: str,
    result: dict[str, Any] | None = None,
    *,
    runtime_mode: str | None = None,
    conn=None,
    author_result_json: str | None = None,
) -> None:
    """Finish one streamed run and persist the safe result projection we own.

    Workflow runs are already persisted by ``run_skill_sync`` and call this
    helper without a result.  Deep-agent and tool-backed default previews return
    a complete result object here; storing that object lets the owner-scoped
    Studio preview endpoint expose the real status, output and grounding without
    admitting ``studio_eval`` rows into the production view.
    """
    own_connection = conn is None
    try:
        from app.services.material_blocks.transaction import bounded_lock_wait
        with (nullcontext(conn) if conn is not None else bounded_run_connection(get_conn)) as conn, bounded_lock_wait(conn):
            now = utc_now_iso()
            row = fetch_one(conn, "SELECT status, cancel_requested_at, skill_version_snapshot_json, inputs_json FROM general_runs WHERE run_id = %s FOR UPDATE", (run_id,))
            if not row or row["status"] != "running":
                return
            from app.services.common_result_exit_service import submit_result
            if isinstance(result, dict) and not (result.get('trace') or {}).get('result_submission'):
                version_snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
                from app.services.common_result_exit_service import submission_input
                result = submit_result(result,
                    version=version_snapshot,
                    original_input=submission_input(version_snapshot,
                        (loads_json(row.get('inputs_json'), {}) or {}).get('input_text'), conn=conn, run_id=run_id),
                    run_id=run_id)
            from app.services.general_task_service import _runtime_result_terminal_status
            from app.services.general_run_event_service import append_general_run_event

            from app.services.general_run_cancel_service import intent_requested
            final_status = _runtime_result_terminal_status(result or {},
                cancel_requested=bool(row.get("cancel_requested_at") or intent_requested(conn, run_id)))
            if (
                (result or {}).get("patient_record_report_active") is True
                and final_status == "success"
                and result.get("status") != "success"
            ):
                final_status = "failed"
            error_text = "user_stop" if final_status == "cancelled" else (result or {}).get("error")
            error_stage = (result or {}).get("error_stage") or ("execution" if final_status == "failed" else None)
            duration_set = "duration_ms = GREATEST(0, (EXTRACT(EPOCH FROM (%s::timestamptz - COALESCE(started_at, created_at)::timestamptz)) * 1000)::bigint)"
            if isinstance(result, dict):
                from app.services.trace_view_service import (
                    PHASE1_TRACE_VERSION,
                    build_general_run_trace_payload,
                )

                output = result.get("output")
                artifacts = result.get("artifacts") if isinstance(result.get("artifacts"), list) else []
                warnings = result.get("warnings") if isinstance(result.get("warnings"), list) else []
                agent_trace = result.get("trace")
                workflow_trace = result.get("workflow_trace")
                unified_trace = build_general_run_trace_payload(
                    runtime_mode=str(runtime_mode or result.get("runtime_mode") or "default"),
                    agent_trace=agent_trace,
                    workflow_trace=workflow_trace,
                    warnings=warnings,
                    error_stage=error_stage,
                    knowledge_grounding=result.get("knowledge_grounding"),
                )
                report_active = (result.get("decision_active") is True or result.get("patient_record_report_active") is True
                                 or result.get("check_runner_report_active") is True
                                 or result.get("evidence_floor_active") is True)
                report_set = ", output_object_json = %s" if report_active else ""
                params = [
                    now, error_text, error_stage,
                    now, str(output) if output is not None else None,
                    json.dumps(artifacts, ensure_ascii=False) if artifacts else None,
                    json.dumps(warnings, ensure_ascii=False) if warnings else None,
                    json.dumps(public_projection(agent_trace), ensure_ascii=False) if agent_trace is not None else None,
                    json.dumps(workflow_trace, ensure_ascii=False) if workflow_trace is not None else None,
                    json.dumps(unified_trace, ensure_ascii=False) if unified_trace is not None else None,
                    PHASE1_TRACE_VERSION if unified_trace is not None else None,
                ]
                if report_active:
                    params.append(json.dumps(result.get("output_object"), ensure_ascii=False))
                params.append(author_result_json if final_status == "success" or result.get("record_writing_active") is True else None)
                params.append(run_id)
                execute(
                    conn,
                    f"""UPDATE general_runs
                       SET status = '{final_status}', {duration_set}, error_text = %s, error_stage = %s, ended_at = %s,
                           output = %s,
                           output_artifacts_json = %s,
                           warnings_json = %s,
                           agent_trace_json = %s,
                           workflow_trace_json = %s,
                           trace_json = %s,
                           trace_version = %s{report_set},
                           author_result_json = %s
                       WHERE run_id = %s AND status = 'running'""",
                    tuple(params),
                )
            else:
                execute(
                    conn,
                    f"""UPDATE general_runs
                       SET status = '{final_status}', {duration_set}, error_text = %s, error_stage = %s, ended_at = %s
                       WHERE run_id = %s AND status = 'running'""",
                    (now, error_text, error_stage, now, run_id),
                )
            append_general_run_event(
                conn, run_id,
                event_type={"success": "completed", "failed": "failed", "cancelled": "run_progress"}[final_status],
                status={"success": "done", "failed": "error", "cancelled": "cancelled"}[final_status],
                label={"success": "执行完成", "failed": "执行失败", "cancelled": "已取消"}[final_status],
                detail=error_text or "",
                payload={"source": "stream_execution_finished"},
            )
            if final_status in ('failed', 'cancelled'):
                from app.services.record_per_object_fanout import finish_terminal_run
                finish_terminal_run(conn, run_id)
        if (own_connection and final_status in ('failed','cancelled') and not (result or {}).get('output')
                and not (result or {}).get('output_object')
                and (loads_json(row.get('skill_version_snapshot_json'), {}).get('packet_execution') or {}).get('mode') == 'per_check_packet/v2'):
            from app.services.packet_result_recovery_service import schedule_terminal_packet_recovery
            schedule_terminal_packet_recovery(run_id)
    except Exception:
        logger.exception("Failed to finalize streamed run %s", run_id)
        raise


def _update_run_failed(
    run_id: str,
    *,
    error_text: str = "stream_error",
    error_stage: str | None = None,
    partial_trace: dict | None = None,
    runtime_mode: str | None = None,
) -> None:
    try:
        result = {"status": "failed", "error": error_text, "error_stage": error_stage}
        if partial_trace is not None:
            from copy import deepcopy
            result['trace'] = deepcopy(partial_trace)
            # The failure is a new submission, not the runtime's prior answer.
            result['trace'].pop('result_submission', None)
        _update_run_success(run_id, result, runtime_mode=runtime_mode)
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

    results: dict[str, dict] = {}
    for sid in skill_ids:
        skill = skill_map.get(sid)
        if not skill:
            results[sid] = {"can_run": False, "run_block_reason": None, "effective_install_source": None}
            continue

        decision = resolve_runtime_policy(
            conn,
            sid,
            user_id=user_id,
            is_admin=is_admin,
            purpose="batch_run_summary",
            require_general=False,
            prefetched_skill=skill,
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )
        eis = decision.get("effective_install_source")
        if not decision.get("can_run"):
            reason = decision.get("reason")
            if reason == "not_general_flexible":
                reason = None
            elif reason == "not_published":
                reason = "not_published"
            results[sid] = {"can_run": False, "run_block_reason": reason, "effective_install_source": eis}
            continue

        version = decision.get("version")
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
