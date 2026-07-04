"""Chart Studio API — workbench endpoints for chart-type skill authoring.

Provides:
  GET  /chart-studio/presets              — list available preset bundles
  POST /chart-studio/skills              — create chart-type skill with preset
  GET  /chart-studio/{skill_id}/authoring — get resolved authoring bundle
  PUT  /chart-studio/{skill_id}/authoring — save authoring fields as new version
  POST /chart-studio/{skill_id}/validate  — validate authoring configuration
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.schemas.chart_studio import (
    CreateChartSkillRequest,
    GenerateDraftRequest,
    ImportCheckpointsRequest,
    UpdateAuthoringRequest,
    ValidateAuthoringRequest,
)
from app.schemas.common import ok
from app.services.document_section_service import load_section_preset, normalize_section_schema
from app.services.facts_contract_validator import validate_facts_contract
from app.services.clinical_method_bundle_service import (
    CLINICAL_CASE_RUNTIME_ADAPTER,
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    build_clinical_method_bundle,
    resolve_clinical_runtime_context,
    resolve_deterministic_hint_policy,
)
from app.services.skill_authoring_service import (
    load_facts_contract_preset,
    load_report_template_preset,
)
from app.services.skill_config_service import normalize_capability_type
from app.services.skill_normalizer.publish_gate_errors import readiness_http_detail_for_publish_gate_error
from app.services.skill_version_resolver import resolve_latest_for_authoring
from app.services.skill_service import create_skill, create_skill_version, publish_version
from app.services.table_batch_authoring_readiness_service import (
    get_table_batch_authoring_readiness_report,
    is_package_backed_table_batch_version,
    run_table_batch_authoring_readiness,
    table_batch_readiness_summary,
)

router = APIRouter(prefix="/chart-studio", tags=["chart-studio"])

_PRESET_ROOT = Path(__file__).resolve().parents[2] / "chart_platform" / "presets"


class TableBatchDryRunRequest(BaseModel):
    file_id: str


def _normalize_clinical_mode(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return CLINICAL_EVENT_RUNTIME_ADAPTER
    return CLINICAL_CASE_RUNTIME_ADAPTER


def _default_clinical_event_skill_config() -> dict[str, Any]:
    return {
        "required_case_views": [],
        "clinical_domains": ["clinical_event"],
        "run_contract": {
            "needs_case": False,
            "supports_case_upload": False,
            "needs_data_source": False,
            "needs_kb_selector": False,
            "needs_rule_selector": False,
        },
        "ui_manifest": {
            "display_name": "Clinical Event Skill",
            "short_description": "事件触发型临床技能",
            "badges": ["clinical_event"],
            "empty_state_hint": "请提供事件触发上下文后再运行。",
        },
    }


def _has_event_input_fields(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    fields = schema.get("fields")
    return isinstance(fields, list) and any(isinstance(field, dict) and str(field.get("key") or "").strip() for field in fields)


def _event_trigger_ready(trigger: Any) -> bool:
    if not isinstance(trigger, dict):
        return False
    return bool(str(trigger.get("trigger_type") or "").strip())


def _load_latest_chart_version(conn, skill_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label,
               section_schema_json, facts_contract_json,
               report_template_json, authoring_meta_json,
               reasoning_schema_json, input_schema_json,
               runtime_bundle_json, authoring_bundle_json, runtime_adapter,
               skill_config_json,
               clinical_intent, logic_notes, is_published,
               compiled_dsl_json, validation_result, validation_messages_json
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )


def _load_chart_version_for_viewer(
    conn,
    skill_id: str,
    *,
    viewer_user_id: str,
    is_admin: bool,
) -> dict[str, Any] | None:
    return resolve_latest_for_authoring(
        conn,
        skill_id,
        viewer_user_id=viewer_user_id,
        is_admin=is_admin,
    )


def _raise_for_value_error(exc: ValueError) -> None:
    msg = str(exc).lower()
    if "not found" in msg or msg.endswith("_not_found"):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    publish_gate_detail = readiness_http_detail_for_publish_gate_error(exc)
    if publish_gate_detail:
        raise HTTPException(status_code=422, detail=publish_gate_detail) from exc
    raise HTTPException(status_code=422, detail=str(exc)) from exc


def _check_skill_visibility(skill: dict, current_user) -> None:
    """Enforce the same visibility rules as /skills endpoints."""
    skill_owner = skill.get("updated_by") or skill.get("owner_user_id", "system")
    skill_vis = skill.get("visibility_scope") or "user"
    if current_user.role == "admin" or skill_owner == current_user.user_id:
        return
    is_dept_visible = (
        current_user.is_department_head
        and current_user.department
        and skill.get("department_id")
        and current_user.department == skill.get("department_id")
    )
    if not is_dept_visible and skill_vis not in ("shared", "system"):
        raise HTTPException(404, "skill not found")


def _check_skill_write_access(skill: dict, current_user) -> None:
    """Only owner or admin may modify a skill."""
    _check_skill_visibility(skill, current_user)
    skill_owner = skill.get("updated_by") or skill.get("owner_user_id", "system")
    if current_user.role == "admin" or skill_owner == current_user.user_id:
        return
    raise HTTPException(403, "only the skill owner or admin can modify this skill")


# ─── GET /chart-studio/presets ────────────────────────────────────


@router.get("/presets")
def list_presets(
    current_user=Depends(require_role("viewer")),
):
    """List available chart-type preset bundles."""
    section_presets: list[dict[str, Any]] = []
    sections_dir = _PRESET_ROOT / "sections"
    if sections_dir.exists():
        for path in sorted(sections_dir.glob("*.json")):
            try:
                with path.open("r", encoding="utf-8") as fp:
                    data = json.load(fp)
                section_presets.append({
                    "preset_id": path.stem,
                    "schema_id": data.get("schema_id") or path.stem,
                    "schema_name": data.get("schema_name") or path.stem,
                    "section_count": len(data.get("sections") or []),
                })
            except Exception:
                continue

    facts_presets: list[dict[str, Any]] = []
    facts_dir = _PRESET_ROOT / "facts_contracts"
    if facts_dir.exists():
        for preset_dir in sorted(facts_dir.iterdir()):
            manifest_path = preset_dir / "manifest.json"
            if not manifest_path.exists():
                continue
            try:
                with manifest_path.open("r", encoding="utf-8") as fp:
                    manifest = json.load(fp)
                facts_presets.append({
                    "preset_id": preset_dir.name,
                    "contract_id": manifest.get("contract_id") or preset_dir.name,
                    "contract_name": manifest.get("contract_name") or preset_dir.name,
                    "checklist_count": len(manifest.get("checklist_files") or []),
                })
            except Exception:
                continue

    report_presets: list[dict[str, Any]] = []
    report_dir = _PRESET_ROOT / "report_templates"
    if report_dir.exists():
        for path in sorted(report_dir.glob("*.json")):
            try:
                with path.open("r", encoding="utf-8") as fp:
                    data = json.load(fp)
                report_presets.append({
                    "preset_id": path.stem,
                    "template_id": data.get("template_id") or path.stem,
                    "template_name": data.get("template_name") or path.stem,
                })
            except Exception:
                continue

    return ok({
        "section_presets": section_presets,
        "facts_presets": facts_presets,
        "report_presets": report_presets,
    })


# ─── POST /chart-studio/skills ───────────────────────────────────


@router.post("/skills")
def create_chart_skill(
    payload: CreateChartSkillRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Create a chart-type skill with optional preset bundle."""
    clinical_mode = _normalize_clinical_mode(payload.clinical_mode)
    is_clinical_event = clinical_mode == CLINICAL_EVENT_RUNTIME_ADAPTER
    if not is_clinical_event:
        raise HTTPException(
            status_code=410,
            detail={
                "error": "chart_qc_create_migrated_to_nl_authoring",
                "message": "chart_qc 新建入口已迁移到 /skills/nl-author",
            },
        )
    review_type = (
        str(payload.applicable_review_type or "").strip()
        or ("clinical_event_review" if is_clinical_event else "chart_qc_case_review")
    )
    try:
        skill_id = create_skill(conn, {
            "skill_name": payload.skill_name,
            "skill_code": payload.skill_code,
            "skill_category": "record",
            "applicable_review_type": review_type,
            "execution_profile": "medical_strict",
            "skill_scope": "general" if is_clinical_event else "case",
            "capability_type": "clinical_event" if is_clinical_event else "chart_qc",
            "owner_user_id": current_user.user_id,
            "updated_by": current_user.user_id,
            "visibility_scope": "user",
            "department_id": getattr(current_user, "department", None),
        })
    except ValueError as exc:
        _raise_for_value_error(exc)

    # Create initial version with preset data
    version_payload: dict[str, Any] = {
        "version_label": "v0.1",
        "clinical_intent": payload.clinical_intent or "",
        "runtime_adapter": clinical_mode,
    }
    preset_id = (payload.preset_bundle_id or "").strip()
    if preset_id and not is_clinical_event:
        # Section schema preset may have a different ID than the bundle
        section_preset_id = preset_id
        try:
            version_payload["section_schema"] = load_section_preset(preset_id)
        except ValueError:
            # Fallback to base section preset
            section_preset_id = "inpatient_cn_base_v1"
            try:
                version_payload["section_schema"] = load_section_preset(section_preset_id)
            except ValueError:
                pass
        try:
            version_payload["facts_contract"] = load_facts_contract_preset(preset_id)
        except ValueError:
            pass
        try:
            version_payload["report_template"] = load_report_template_preset(preset_id)
        except ValueError:
            pass
            version_payload["authoring_meta"] = {
                "preset_bundle_id": preset_id,
                "preset_refs": {
                    "section_schema_id": section_preset_id,
                    "facts_contract_id": preset_id,
                    "report_template_id": preset_id,
                },
            }
    if is_clinical_event:
        version_payload["skill_config"] = _default_clinical_event_skill_config()
    version_payload["runtime_bundle"] = build_clinical_method_bundle(
        review_type=review_type,
        capability_type="clinical_event" if is_clinical_event else "chart_qc",
        clinical_intent=version_payload.get("clinical_intent") or "",
        logic_notes="",
        section_schema=version_payload.get("section_schema"),
        facts_contract=version_payload.get("facts_contract"),
        report_template=version_payload.get("report_template"),
        authoring_meta=version_payload.get("authoring_meta"),
        reasoning_schema=None,
        explicit_fields={
            field_name
            for field_name in ("section_schema", "facts_contract", "report_template", "authoring_meta")
            if field_name in version_payload
        },
        source="clinical_event_studio_create" if is_clinical_event else "legacy_chart_studio_create",
        runtime_adapter=clinical_mode,
        input_schema=version_payload.get("input_schema"),
        event_trigger=version_payload.get("event_trigger"),
    )
    version_payload["authoring_bundle"] = version_payload["runtime_bundle"].get("authoring_bundle")
    if is_clinical_event:
        version_payload["input_schema"] = version_payload["runtime_bundle"].get("input_schema") or {}
        event_trigger = version_payload["runtime_bundle"].get("event_trigger")
        authoring_meta = dict(version_payload.get("authoring_meta") or {})
        if isinstance(event_trigger, dict):
            authoring_meta["event_trigger"] = event_trigger
        version_payload["authoring_meta"] = authoring_meta

    try:
        version_id = create_skill_version(conn, skill_id, version_payload)
    except ValueError as exc:
        _raise_for_value_error(exc)

    return ok({"skill_id": skill_id, "version_id": version_id})


# ─── GET /chart-studio/{skill_id}/authoring ───────────────────────


@router.get("/{skill_id}/authoring")
def get_authoring(
    skill_id: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("viewer")),
):
    """Get resolved authoring bundle for a chart skill."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_visibility(skill, current_user)

    version = _load_chart_version_for_viewer(
        conn,
        skill_id,
        viewer_user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )
    if not version:
        raise HTTPException(404, "no version found for this skill")

    review_type = str(skill.get("applicable_review_type") or "")
    capability_type = normalize_capability_type(skill.get("capability_type"))
    runtime_context = resolve_clinical_runtime_context(
        review_type=review_type,
        capability_type=capability_type,
        runtime_bundle=loads_json(version.get("runtime_bundle_json"), None),
        authoring_bundle=loads_json(version.get("authoring_bundle_json"), None),
        section_schema=loads_json(version.get("section_schema_json"), None),
        facts_contract=loads_json(version.get("facts_contract_json"), None),
        report_template=loads_json(version.get("report_template_json"), None),
        authoring_meta=loads_json(version.get("authoring_meta_json"), None),
        reasoning_schema=loads_json(version.get("reasoning_schema_json"), None),
        clinical_intent=str(version.get("clinical_intent") or ""),
        logic_notes=str(version.get("logic_notes") or ""),
        runtime_adapter=str(version.get("runtime_adapter") or ""),
        input_schema=loads_json(version.get("input_schema_json"), None),
        event_trigger=(
            (loads_json(version.get("authoring_meta_json"), None) or {}).get("event_trigger")
            if isinstance(loads_json(version.get("authoring_meta_json"), None), dict)
            else None
        ),
        explicit_fields={
            field_name
            for field_name, column_name in (
                ("section_schema", "section_schema_json"),
                ("facts_contract", "facts_contract_json"),
                ("report_template", "report_template_json"),
                ("authoring_meta", "authoring_meta_json"),
            )
            if version.get(column_name) is not None
        },
    )
    authoring_bundle = runtime_context.get("authoring_bundle") or {}
    reasoning_schema = runtime_context.get("reasoning_schema")
    clinical_intent = runtime_context.get("clinical_intent") or str(version.get("clinical_intent") or "")
    logic_notes = runtime_context.get("logic_notes") or str(version.get("logic_notes") or "")
    runtime_adapter = str(runtime_context.get("runtime_adapter") or version.get("runtime_adapter") or CLINICAL_CASE_RUNTIME_ADAPTER)
    clinical_mode = str(runtime_context.get("clinical_mode") or runtime_adapter or CLINICAL_CASE_RUNTIME_ADAPTER)
    input_schema = runtime_context.get("input_schema")
    event_trigger = runtime_context.get("event_trigger")

    # Build section schema summary
    resolved_schema = authoring_bundle.get("section_schema") or {}
    section_summary = {
        "schema_id": resolved_schema.get("schema_id"),
        "schema_name": resolved_schema.get("schema_name"),
        "section_count": len(resolved_schema.get("sections") or []),
        "sections": [
            {
                "section_type": s.get("section_type"),
                "checklist_category": s.get("checklist_category"),
                "is_required": s.get("is_required"),
                "is_multi_instance": s.get("is_multi_instance"),
                "keyword_count": len(s.get("keywords") or []),
                "semantic_roles": s.get("semantic_roles") or [],
            }
            for s in (resolved_schema.get("sections") or [])
        ],
    }

    chart_qc_catalog = None
    catalog_id = str(version.get("catalog_id") or "").strip()
    if catalog_id and not catalog_id.startswith("__"):
        try:
            from app.services.skill_normalizer.chart_qc_catalog_library import load_catalog_detail

            chart_qc_catalog = load_catalog_detail(catalog_id)
        except Exception as exc:
            chart_qc_catalog = {
                "catalog_id": catalog_id,
                "error": str(exc),
                "rules": [],
            }

    # Validation status
    dsl = loads_json(version.get("compiled_dsl_json"), None)
    if isinstance(chart_qc_catalog, dict) and isinstance(chart_qc_catalog.get("rule_count"), int):
        rule_count = int(chart_qc_catalog.get("rule_count") or 0)
    else:
        rule_count = len((dsl or {}).get("rules") or []) if isinstance(dsl, dict) else 0
    validation_messages = loads_json(version.get("validation_messages_json"), [])
    table_batch_readiness = table_batch_readiness_summary(conn, version)

    # KB bindings
    kb_bindings = fetch_all(
        conn,
        """
        SELECT b.binding_id, b.doc_id, b.binding_role, b.enabled, b.priority,
               d.doc_title, d.doc_type, d.source_file_id
        FROM skill_kb_bindings b
        LEFT JOIN kb_documents d ON d.doc_id = b.doc_id
        WHERE b.skill_id = %s AND b.enabled IS TRUE
        ORDER BY b.priority DESC, b.created_at DESC
        """,
        (skill_id,),
    )
    kb_summary = [
        {
            "binding_id": str(row.get("binding_id") or ""),
            "doc_id": str(row.get("doc_id") or ""),
            "file_id": str(row.get("source_file_id") or ""),
            "doc_title": str(row.get("doc_title") or ""),
            "doc_type": str(row.get("doc_type") or ""),
            "binding_role": str(row.get("binding_role") or "reference"),
        }
        for row in (kb_bindings or [])
    ]

    # Rule collection bindings (via skill_config or authoring_meta)
    resolved_meta = authoring_bundle.get("authoring_meta") or {}
    local_policy_notes = str(resolved_meta.get("local_policy_notes") or "")

    # Extension facts config
    resolved_contract = authoring_bundle.get("facts_contract") or {}
    enabled_extensions = resolved_contract.get("enabled_extensions") or []

    # required_case_views from skill_config
    raw_skill_config = loads_json(version.get("skill_config_json"), {})
    required_case_views = raw_skill_config.get("required_case_views") or []

    return ok({
        "skill_id": skill_id,
        "skill_name": str(skill.get("skill_name") or ""),
        "skill_code": str(skill.get("skill_code") or ""),
        "review_type": review_type,
        "capability_type": capability_type,
        "clinical_mode": clinical_mode,
        "runtime_adapter": runtime_adapter,
        "version": {
            "version_id": str(version.get("skill_version_id") or ""),
            "version_label": str(version.get("version_label") or ""),
            "is_published": bool(version.get("is_published")),
            "package_id": str(version.get("package_id") or ""),
            "package_hash": str((authoring_bundle.get("package_hash") if isinstance(authoring_bundle, dict) else "") or ""),
            "package_schema_version": str((authoring_bundle.get("package_schema_version") if isinstance(authoring_bundle, dict) else "") or ""),
            "method_version": str(version.get("method_version") or ""),
            "clinical_intent": str(clinical_intent or ""),
            "logic_notes": str(logic_notes or ""),
            "validation_result": str(version.get("validation_result") or ""),
            "validation_messages": validation_messages if isinstance(validation_messages, list) else [],
            "rule_count": rule_count,
            "runtime_adapter": runtime_adapter,
            "facts_contract_id": str(version.get("facts_contract_id") or ""),
            "catalog_id": catalog_id,
            "catalog_version": str(version.get("catalog_version") or ""),
            "catalog_hash": str(version.get("catalog_hash") or ""),
            "report_template_id": str(version.get("report_template_id") or ""),
            "method_compile_hash": str(version.get("method_compile_hash") or ""),
            "support_status": str((authoring_bundle.get("support_status") if isinstance(authoring_bundle, dict) else "") or ""),
            "last_dryrun_run_id": str(version.get("last_dryrun_run_id") or ""),
            "dryrun_approved_at": str(version.get("dryrun_approved_at") or ""),
            "chart_qc_catalog": chart_qc_catalog,
        },
        "compiled_dsl": dsl if isinstance(dsl, dict) else None,
        "table_batch_readiness": table_batch_readiness,
        "authoring": authoring_bundle,
        "section_summary": section_summary,
        "resolved_sources": authoring_bundle.get("resolved_sources") or {},
        "kb_bindings": kb_summary,
        "enabled_extensions": enabled_extensions if isinstance(enabled_extensions, list) else [],
        "local_policy_notes": local_policy_notes,
        "required_case_views": required_case_views if isinstance(required_case_views, list) else [],
        "reasoning_schema": reasoning_schema,
        "input_schema": input_schema if isinstance(input_schema, dict) else None,
        "event_trigger": event_trigger if isinstance(event_trigger, dict) else None,
    })


# ─── POST /chart-studio/{skill_id}/table-batch-dryrun ─────────────


@router.post("/{skill_id}/table-batch-dryrun")
def run_table_batch_dryrun(
    skill_id: str,
    payload: TableBatchDryRunRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)
    version = _load_chart_version_for_viewer(
        conn,
        skill_id,
        viewer_user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )
    if not is_package_backed_table_batch_version(version):
        raise HTTPException(422, "table_batch_package_version_required")
    try:
        result = run_table_batch_authoring_readiness(
            conn,
            skill_id=skill_id,
            file_id=payload.file_id,
            user=current_user,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


# ─── GET /chart-studio/{skill_id}/table-batch-dryrun/{run_id} ──────


@router.get("/{skill_id}/table-batch-dryrun/{run_id}")
def get_table_batch_dryrun_report(
    skill_id: str,
    run_id: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)
    version = _load_chart_version_for_viewer(
        conn,
        skill_id,
        viewer_user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )
    if not is_package_backed_table_batch_version(version):
        raise HTTPException(422, "table_batch_package_version_required")
    try:
        result = get_table_batch_authoring_readiness_report(conn, skill_id=skill_id, run_id=run_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


# ─── PUT /chart-studio/{skill_id}/authoring ───────────────────────


@router.put("/{skill_id}/authoring")
def update_authoring(
    skill_id: str,
    payload: UpdateAuthoringRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Save authoring fields as a new skill version."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)

    latest_version = _load_latest_chart_version(conn, skill_id)
    if not latest_version:
        raise HTTPException(404, "no version found for this skill")
    if is_package_backed_table_batch_version(latest_version):
        raise HTTPException(422, "package_backed_table_batch_authoring_read_only")

    review_type = str(skill.get("applicable_review_type") or "")
    capability_type = normalize_capability_type(skill.get("capability_type"))
    base_context = resolve_clinical_runtime_context(
        review_type=review_type,
        capability_type=capability_type,
        runtime_bundle=loads_json(latest_version.get("runtime_bundle_json"), None),
        authoring_bundle=loads_json(latest_version.get("authoring_bundle_json"), None),
        section_schema=loads_json(latest_version.get("section_schema_json"), None),
        facts_contract=loads_json(latest_version.get("facts_contract_json"), None),
        report_template=loads_json(latest_version.get("report_template_json"), None),
        authoring_meta=loads_json(latest_version.get("authoring_meta_json"), None),
        reasoning_schema=loads_json(latest_version.get("reasoning_schema_json"), None),
        clinical_intent=str(latest_version.get("clinical_intent") or ""),
        logic_notes=str(latest_version.get("logic_notes") or ""),
        runtime_adapter=str(latest_version.get("runtime_adapter") or ""),
        input_schema=loads_json(latest_version.get("input_schema_json"), None),
        event_trigger=(
            (loads_json(latest_version.get("authoring_meta_json"), None) or {}).get("event_trigger")
            if isinstance(loads_json(latest_version.get("authoring_meta_json"), None), dict)
            else None
        ),
        explicit_fields={
            field_name
            for field_name, column_name in (
                ("section_schema", "section_schema_json"),
                ("facts_contract", "facts_contract_json"),
                ("report_template", "report_template_json"),
                ("authoring_meta", "authoring_meta_json"),
            )
            if latest_version.get(column_name) is not None
        },
    )
    base_authoring = base_context.get("authoring_bundle") or {}

    merged_section_schema = payload.section_schema if payload.section_schema is not None else base_authoring.get("section_schema")
    merged_facts_contract = payload.facts_contract if payload.facts_contract is not None else base_authoring.get("facts_contract")
    merged_report_template = payload.report_template if payload.report_template is not None else base_authoring.get("report_template")
    merged_authoring_meta = payload.authoring_meta if payload.authoring_meta is not None else base_authoring.get("authoring_meta")
    merged_reasoning_schema = (
        payload.reasoning_schema
        if "reasoning_schema" in payload.model_fields_set
        else base_context.get("reasoning_schema")
    )
    merged_input_schema = (
        payload.input_schema
        if "input_schema" in payload.model_fields_set
        else base_context.get("input_schema")
    )
    merged_event_trigger = (
        payload.event_trigger
        if "event_trigger" in payload.model_fields_set
        else base_context.get("event_trigger")
    )
    merged_clinical_intent = payload.clinical_intent if payload.clinical_intent is not None else base_context.get("clinical_intent", "")
    merged_logic_notes = payload.logic_notes if payload.logic_notes is not None else base_context.get("logic_notes", "")
    runtime_adapter = str(base_context.get("runtime_adapter") or latest_version.get("runtime_adapter") or CLINICAL_CASE_RUNTIME_ADAPTER)

    runtime_bundle = build_clinical_method_bundle(
        review_type=review_type,
        capability_type=capability_type,
        clinical_intent=str(merged_clinical_intent or ""),
        logic_notes=str(merged_logic_notes or ""),
        section_schema=merged_section_schema if isinstance(merged_section_schema, dict) else None,
        facts_contract=merged_facts_contract if isinstance(merged_facts_contract, dict) else None,
        report_template=merged_report_template if isinstance(merged_report_template, dict) else None,
        authoring_meta=merged_authoring_meta if isinstance(merged_authoring_meta, dict) else None,
        reasoning_schema=merged_reasoning_schema if isinstance(merged_reasoning_schema, dict) else None,
        explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        source="clinical_event_studio_update" if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER else "legacy_chart_studio_update",
        runtime_adapter=runtime_adapter,
        input_schema=merged_input_schema if isinstance(merged_input_schema, dict) else None,
        event_trigger=merged_event_trigger if isinstance(merged_event_trigger, dict) else None,
    )
    resolved_authoring = runtime_bundle.get("authoring_bundle") or {}
    merged_authoring_meta = dict(resolved_authoring.get("authoring_meta") or {})
    if isinstance(runtime_bundle.get("event_trigger"), dict):
        merged_authoring_meta["event_trigger"] = runtime_bundle.get("event_trigger")

    version_payload: dict[str, Any] = {
        "section_schema": resolved_authoring.get("section_schema"),
        "facts_contract": resolved_authoring.get("facts_contract"),
        "report_template": resolved_authoring.get("report_template"),
        "authoring_meta": merged_authoring_meta,
        "runtime_bundle": runtime_bundle,
        "authoring_bundle": {
            **resolved_authoring,
            "reasoning_schema": merged_reasoning_schema if isinstance(merged_reasoning_schema, dict) else None,
            "runtime_adapter": runtime_adapter,
            "input_schema": merged_input_schema if isinstance(merged_input_schema, dict) else None,
            "event_trigger": runtime_bundle.get("event_trigger") if isinstance(runtime_bundle.get("event_trigger"), dict) else None,
        },
        "clinical_intent": str(merged_clinical_intent or ""),
        "logic_notes": str(merged_logic_notes or ""),
        "runtime_adapter": runtime_adapter,
        "input_schema": merged_input_schema if isinstance(merged_input_schema, dict) else {},
    }
    if "reasoning_schema" in payload.model_fields_set:
        version_payload["reasoning_schema"] = merged_reasoning_schema
    elif isinstance(merged_reasoning_schema, dict):
        version_payload["reasoning_schema"] = merged_reasoning_schema

    # Merge required_case_views into skill_config
    if payload.required_case_views is not None:
        prev_version = fetch_one(
            conn,
            "SELECT skill_config_json FROM skill_versions WHERE skill_id = %s AND is_published = 1 ORDER BY created_at DESC LIMIT 1",
            (skill_id,),
        )
        prev_config = loads_json((prev_version or {}).get("skill_config_json"), {})
        prev_config["required_case_views"] = payload.required_case_views
        version_payload["skill_config"] = prev_config

    try:
        version_id = create_skill_version(conn, skill_id, version_payload)
    except ValueError as exc:
        _raise_for_value_error(exc)

    return ok({"skill_id": skill_id, "version_id": version_id})


# ─── POST /chart-studio/{skill_id}/validate ───────────────────────


@router.post("/{skill_id}/validate")
def validate_authoring(
    skill_id: str,
    payload: ValidateAuthoringRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Validate authoring configuration for publish readiness."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)

    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    # Get latest version
    version = fetch_one(
        conn,
        """
        SELECT skill_version_id, compiled_dsl_json, validation_result,
               section_schema_json, facts_contract_json, report_template_json,
               reasoning_schema_json, input_schema_json,
               runtime_bundle_json, authoring_bundle_json, runtime_adapter,
               authoring_meta_json,
               clinical_intent, logic_notes
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not version:
        blockers.append({"code": "no_version", "message": "没有可用的技能版本"})
        return ok({"ready": False, "blockers": blockers, "warnings": warnings})

    review_type = str(skill.get("applicable_review_type") or "")
    capability_type = normalize_capability_type(skill.get("capability_type"))
    runtime_context = resolve_clinical_runtime_context(
        review_type=review_type,
        capability_type=capability_type,
        runtime_bundle=loads_json(version.get("runtime_bundle_json"), None),
        authoring_bundle=loads_json(version.get("authoring_bundle_json"), None),
        section_schema=loads_json(version.get("section_schema_json"), None),
        facts_contract=loads_json(version.get("facts_contract_json"), None),
        report_template=loads_json(version.get("report_template_json"), None),
        authoring_meta=loads_json(version.get("authoring_meta_json"), None),
        reasoning_schema=loads_json(version.get("reasoning_schema_json"), None),
        clinical_intent=str(version.get("clinical_intent") or ""),
        logic_notes=str(version.get("logic_notes") or ""),
        runtime_adapter=str(version.get("runtime_adapter") or ""),
        input_schema=payload.input_schema if payload.input_schema is not None else loads_json(version.get("input_schema_json"), None),
        event_trigger=payload.event_trigger if payload.event_trigger is not None else (
            (loads_json(version.get("authoring_meta_json"), None) or {}).get("event_trigger")
            if isinstance(loads_json(version.get("authoring_meta_json"), None), dict)
            else None
        ),
        explicit_fields={
            field_name
            for field_name, column_name in (
                ("section_schema", "section_schema_json"),
                ("facts_contract", "facts_contract_json"),
                ("report_template", "report_template_json"),
                ("authoring_meta", "authoring_meta_json"),
            )
            if version.get(column_name) is not None
        },
    )
    authoring_bundle = runtime_context.get("authoring_bundle") or {}
    runtime_adapter = str(runtime_context.get("runtime_adapter") or version.get("runtime_adapter") or CLINICAL_CASE_RUNTIME_ADAPTER)
    is_clinical_event = runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER

    if is_clinical_event:
        input_schema = runtime_context.get("input_schema")
        event_trigger = runtime_context.get("event_trigger")
        if not _has_event_input_fields(input_schema):
            blockers.append({"code": "missing_event_input_schema", "message": "缺少事件输入 schema（input_schema.fields）"})
        if not _event_trigger_ready(event_trigger):
            blockers.append({"code": "missing_event_trigger", "message": "缺少事件触发配置（event_trigger.trigger_type）"})
    else:
        # Check section_schema
        section_schema = payload.section_schema or authoring_bundle.get("section_schema")
        if not isinstance(section_schema, dict) or not section_schema.get("sections"):
            blockers.append({"code": "missing_section_schema", "message": "缺少文书切分方案"})
        else:
            try:
                normalized = normalize_section_schema(section_schema)
                section_count = len(normalized.get("sections") or [])
                if section_count == 0:
                    blockers.append({"code": "empty_sections", "message": "文书切分方案中没有定义任何文书类型"})
            except ValueError as exc:
                blockers.append({"code": "invalid_section_schema", "message": f"文书切分方案校验失败: {exc}"})

        # Check facts_contract
        facts_contract = payload.facts_contract or authoring_bundle.get("facts_contract")
        fc_blockers, fc_warnings = validate_facts_contract(facts_contract)
        blockers.extend(fc_blockers)
        warnings.extend(fc_warnings)
        if not isinstance(facts_contract, dict):
            pass  # Already handled by validator

    # Check reasoning_schema. Support payload override including explicit null/empty schema.
    if "reasoning_schema" in payload.model_fields_set:
        reasoning_schema = payload.reasoning_schema
    else:
        reasoning_schema = runtime_context.get("reasoning_schema")
    if isinstance(reasoning_schema, dict) and reasoning_schema.get("reasoning_units"):
        units = reasoning_schema["reasoning_units"]
        unit_ids = set()
        checkpoint_ids = set()
        for unit in units:
            if not isinstance(unit, dict):
                continue
            uid = unit.get("unit_id", "")
            if uid in unit_ids:
                blockers.append({"code": "duplicate_unit_id", "message": f"审查单元 ID 重复: {uid}"})
            unit_ids.add(uid)
            uname = unit.get("unit_name", "")
            utype = unit.get("unit_type", "review")
            if utype == "review" and not unit.get("task_template", "").strip():
                warnings.append({"code": "empty_task_template", "message": f"审查单元「{uname}」缺少任务说明"})
            if utype == "review" and not unit.get("checkpoints"):
                blockers.append({"code": "empty_checkpoints", "message": f"审查单元「{uname}」没有检查点"})
            for cp in unit.get("checkpoints") or []:
                cpid = cp.get("id", "")
                if cpid in checkpoint_ids:
                    blockers.append({"code": "duplicate_checkpoint", "message": f"检查点 ID 重复: {cpid}"})
                checkpoint_ids.add(cpid)
            if utype == "review" and not unit.get("section_selectors") and not unit.get("fact_selectors"):
                warnings.append({"code": "no_data_deps", "message": f"审查单元「{uname}」没有数据依赖"})

    # Check report_template
    report_template = payload.report_template or authoring_bundle.get("report_template")
    if not isinstance(report_template, dict):
        warnings.append({"code": "missing_report_template", "message": "缺少报告模板，将使用默认预设"})

    # Check compiled DSL — only warn if no reasoning_schema either
    dsl = loads_json(version.get("compiled_dsl_json"), None)
    has_reasoning = isinstance(reasoning_schema, dict) and len(reasoning_schema.get("reasoning_units") or []) > 0
    if not has_reasoning and (not isinstance(dsl, dict) or not dsl.get("rules")):
        warnings.append({"code": "no_compiled_rules", "message": "尚未编译规则且没有审查单元"})

    # Check KB bindings
    kb_count = fetch_one(
        conn,
        """
        SELECT COUNT(1) AS cnt FROM skill_kb_bindings
        WHERE skill_id = %s AND enabled IS TRUE
          AND (binding_role IS NULL OR binding_role = 'reference')
        """,
        (skill_id,),
    )
    if int((kb_count or {}).get("cnt") or 0) == 0:
        warnings.append({"code": "no_kb_bindings", "message": "尚未绑定知识库文献"})

    return ok({
        "ready": len(blockers) == 0,
        "blockers": blockers,
        "warnings": warnings,
    })


# ─── POST /chart-studio/{skill_id}/publish ─────────────────────────


@router.post("/{skill_id}/publish")
def publish_chart_skill(
    skill_id: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Publish the latest version of a chart skill.

    Legacy Chart Studio publish now delegates to the unified publish gate.
    It no longer synthesizes sandbox runs or auto-pass readiness records.
    """
    import uuid

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)

    version = fetch_one(
        conn,
        """
        SELECT skill_version_id, section_schema_json, facts_contract_json, report_template_json,
               reasoning_schema_json, input_schema_json,
               runtime_bundle_json, authoring_bundle_json, runtime_adapter, authoring_meta_json,
               clinical_intent, logic_notes
        FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1
        """,
        (skill_id,),
    )
    if not version:
        raise HTTPException(422, "no version to publish")
    version_id = str(version["skill_version_id"])

    review_type = str(skill.get("applicable_review_type") or "")
    capability_type = normalize_capability_type(skill.get("capability_type"))
    runtime_context = resolve_clinical_runtime_context(
        review_type=review_type,
        capability_type=capability_type,
        runtime_bundle=loads_json(version.get("runtime_bundle_json"), None),
        authoring_bundle=loads_json(version.get("authoring_bundle_json"), None),
        section_schema=loads_json(version.get("section_schema_json"), None),
        facts_contract=loads_json(version.get("facts_contract_json"), None),
        report_template=loads_json(version.get("report_template_json"), None),
        authoring_meta=loads_json(version.get("authoring_meta_json"), None),
        reasoning_schema=loads_json(version.get("reasoning_schema_json"), None),
        clinical_intent=str(version.get("clinical_intent") or ""),
        logic_notes=str(version.get("logic_notes") or ""),
        runtime_adapter=str(version.get("runtime_adapter") or ""),
        input_schema=loads_json(version.get("input_schema_json"), None),
        event_trigger=(
            (loads_json(version.get("authoring_meta_json"), None) or {}).get("event_trigger")
            if isinstance(loads_json(version.get("authoring_meta_json"), None), dict)
            else None
        ),
        explicit_fields={
            field_name
            for field_name, column_name in (
                ("section_schema", "section_schema_json"),
                ("facts_contract", "facts_contract_json"),
                ("report_template", "report_template_json"),
                ("authoring_meta", "authoring_meta_json"),
            )
            if version.get(column_name) is not None
        },
    )

    # Readiness gate: run the same validation as POST /validate
    authoring_bundle = runtime_context.get("authoring_bundle") or {}
    runtime_adapter = str(runtime_context.get("runtime_adapter") or version.get("runtime_adapter") or CLINICAL_CASE_RUNTIME_ADAPTER)
    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        if not _has_event_input_fields(runtime_context.get("input_schema")):
            raise HTTPException(422, "发布失败：缺少事件输入 schema（input_schema.fields）")
        if not _event_trigger_ready(runtime_context.get("event_trigger")):
            raise HTTPException(422, "发布失败：缺少事件触发配置（event_trigger.trigger_type）")
    else:
        section_schema = authoring_bundle.get("section_schema")
        if not isinstance(section_schema, dict) or not section_schema.get("sections"):
            raise HTTPException(422, "发布失败：缺少文书切分方案（section_schema）")
        try:
            normalize_section_schema(section_schema)
        except ValueError as exc:
            raise HTTPException(422, f"发布失败：文书切分方案校验不通过 — {exc}") from exc
        fc = authoring_bundle.get("facts_contract")
        fc_blockers, _ = validate_facts_contract(fc)
        if fc_blockers:
            raise HTTPException(422, f"发布失败：事实契约存在阻断项 — {fc_blockers[0]['message']}")

    # Validate reasoning_schema if present
    rs = runtime_context.get("reasoning_schema")
    if isinstance(rs, dict) and rs.get("reasoning_units"):
        unit_ids: set[str] = set()
        cp_ids: set[str] = set()
        for unit in rs["reasoning_units"]:
            if not isinstance(unit, dict):
                continue
            uid = unit.get("unit_id", "")
            if uid in unit_ids:
                raise HTTPException(422, f"发布失败：审查单元 ID 重复 — {uid}")
            unit_ids.add(uid)
            if unit.get("unit_type") == "review" and not unit.get("checkpoints"):
                raise HTTPException(422, f"发布失败：审查单元「{unit.get('unit_name', '')}」没有检查点")
            for cp in unit.get("checkpoints") or []:
                cpid = cp.get("id", "")
                if cpid in cp_ids:
                    raise HTTPException(422, f"发布失败：检查点 ID 重复 — {cpid}")
                cp_ids.add(cpid)

    try:
        warnings = publish_version(
            conn,
            skill_id,
            version_id,
            "chart_studio_publish",
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            caller="chart_studio_publish",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skill_id": skill_id, "version_id": version_id, "warnings": warnings})


# ─── POST /chart-studio/{skill_id}/draft ──────────────────────────

# Focus area → recommended extensions mapping
_FOCUS_EXTENSION_MAP: dict[str, list[str]] = {
    "消化": ["gastro_facts_v1", "medication_context_facts_v1"],
    "PPI": ["gastro_facts_v1", "medication_context_facts_v1"],
    "神经": ["neurology_facts_v1", "medication_context_facts_v1"],
    "卒中": ["neurology_facts_v1", "medication_context_facts_v1"],
    "用药": ["medication_context_facts_v1"],
    "质控": ["document_structure_facts_v1"],
    "病历": ["document_structure_facts_v1"],
}


def _infer_extensions_from_intent(intent: str, focus_areas: list[str]) -> list[str]:
    """Infer recommended extension packs from clinical intent text."""
    extensions: set[str] = {"document_structure_facts_v1"}  # always include
    combined = " ".join([intent] + focus_areas)
    for keyword, ext_ids in _FOCUS_EXTENSION_MAP.items():
        if keyword in combined:
            extensions.update(ext_ids)
    return sorted(extensions)


def _infer_report_sections_from_intent(intent: str) -> list[dict[str, str]]:
    """Generate suggested report sections based on intent."""
    sections = [
        {"key": "overview", "title": "一、审核概览", "kind": "metrics_table"},
    ]
    if any(kw in intent for kw in ["质控", "病历", "文书"]):
        sections.append({"key": "missing_required_documents", "title": "二、未识别文书", "kind": "missing_required_table"})
    sections.append({"key": "finding_details", "title": "三、问题明细", "kind": "grouped_issue_tables"})
    sections.append({"key": "completeness_warnings", "title": "四、完整性警告", "kind": "warnings_list"})
    if any(kw in intent for kw in ["质控", "文书", "病历"]):
        sections.append({"key": "detected_documents", "title": "五、已识别文书清单", "kind": "sections_table"})
    return sections


@router.post("/{skill_id}/draft")
def generate_draft(
    skill_id: str,
    payload: GenerateDraftRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Generate a structured draft suggestion from clinical intent.

    V2: uses LLM to generate checklist items, with rule-based fallback.
    Returns suggested configurations with source annotations.
    """
    from app.services.chart_draft_service import (
        generate_draft_with_llm,
        draft_to_facts_contract,
        draft_to_report_template,
    )

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)

    intent = str(payload.clinical_intent or "").strip()
    focus_areas = [str(f).strip() for f in payload.focus_areas if str(f).strip()]

    # Get existing section types for context
    version = fetch_one(
        conn,
        "SELECT section_schema_json FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1",
        (skill_id,),
    )
    existing_sections: list[str] = []
    if version:
        ss = loads_json(version.get("section_schema_json"), None)
        if isinstance(ss, dict):
            existing_sections = [
                s.get("section_type", "") for s in (ss.get("sections") or [])
                if isinstance(s, dict) and s.get("section_type")
            ]

    # 1. LLM draft generation (with fallback)
    llm_draft = generate_draft_with_llm(
        clinical_intent=intent,
        skill_description=str(payload.skill_description or "").strip(),
        focus_areas=focus_areas,
        target_department=payload.target_department,
        existing_sections=existing_sections,
    )

    # 2. Also do rule-based extension inference
    suggested_extensions = _infer_extensions_from_intent(intent, focus_areas)

    # 3. Section schema from preset
    suggested_section_schema_id = "inpatient_cn_base_v1"
    try:
        suggested_section_schema = load_section_preset(suggested_section_schema_id)
    except ValueError:
        suggested_section_schema = None

    # 4. Build response
    reasoning_units = llm_draft.get("reasoning_units") or []

    # Also keep legacy format for backward compat
    draft_contract = draft_to_facts_contract(llm_draft) if llm_draft.get("checklist_categories") else {}
    draft_report = draft_to_report_template(llm_draft) if llm_draft.get("checklist_categories") else {}

    # 5. Build suggestions list
    suggestions: list[dict[str, Any]] = []

    if suggested_section_schema:
        suggestions.append({
            "field": "section_schema",
            "source": "preset",
            "source_id": suggested_section_schema_id,
            "reason": "基于住院病历标准预设",
            "value_summary": f"{len(suggested_section_schema.get('sections') or [])} 种文书类型",
        })

    suggestions.append({
        "field": "reasoning_units",
        "source": llm_draft.get("source", "llm"),
        "reason": f"AI 根据临床意图生成（共 {llm_draft.get('total_units', 0)} 个审查单元，{llm_draft.get('total_items', 0)} 个检查点）",
        "value": reasoning_units,
        "value_summary": f"{llm_draft.get('total_units', 0)} 个审查单元，{llm_draft.get('total_items', 0)} 个检查点",
    })

    suggestions.append({
        "field": "enabled_extensions",
        "source": "intent_inference",
        "reason": f"根据临床意图推断（关键词: {', '.join(focus_areas) or intent[:20] or '通用'}）",
        "value": suggested_extensions,
        "value_summary": f"{len(suggested_extensions)} 个扩展包",
    })

    return ok({
        "skill_id": skill_id,
        "intent": intent,
        "focus_areas": focus_areas,
        "suggestions": suggestions,
        "suggested_extensions": suggested_extensions,
        "suggested_reasoning_units": reasoning_units,
        "suggested_report_template": draft_report or {},
        "suggested_facts_contract": draft_contract or {},
        "draft_source": llm_draft.get("source", "unknown"),
        "draft_total_items": llm_draft.get("total_items", 0),
        "draft_total_units": llm_draft.get("total_units", 0),
    })


# ──────────────────────────────────────────────────────────────────────────
# Import checkpoints — preview + confirm
# ──────────────────────────────────────────────────────────────────────────

@router.post("/{skill_id}/import-checkpoints")
def import_checkpoints(
    skill_id: str,
    payload: ImportCheckpointsRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Import external quality standard checkpoints (preview or confirm).

    D3-D6 from tasks/skill-types-implementation-plan.md (v7).
    """
    from app.services.checkpoint_import_service import (
        ImportError as CIError,
        MAX_FILE_BYTES,
        build_preview,
        merge_imported_units,
        parse_json_import,
        parse_markdown_dsl,
    )

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_write_access(skill, current_user)

    # Validate content size
    content_bytes = len(payload.content.encode("utf-8"))
    if content_bytes > MAX_FILE_BYTES:
        raise HTTPException(422, f"文件大小 {content_bytes} 字节超过上限 {MAX_FILE_BYTES}")

    # Parse
    try:
        if payload.source_format == "json":
            normalised = parse_json_import(payload.content)
        else:
            normalised = parse_markdown_dsl(payload.content)
    except CIError as exc:
        raise HTTPException(422, str(exc))

    if not normalised.get("standard_name") and payload.file_name:
        # Try to derive from filename
        name = payload.file_name.rsplit(".", 1)[0].replace("-", " ").replace("_", " ")
        normalised["standard_name"] = name

    if not normalised.get("standard_name"):
        raise HTTPException(422, "standard_name 缺失且无法从文件中推断")

    # Resolve base version
    version = fetch_one(
        conn,
        """SELECT skill_version_id, reasoning_schema_json, section_schema_json
           FROM skill_versions
           WHERE skill_id = %s
           ORDER BY created_at DESC, skill_version_id DESC
           LIMIT 1""",
        (skill_id,),
    )
    base_version_id = version["skill_version_id"] if version else ""
    existing_schema = loads_json(version.get("reasoning_schema_json"), None) if version else None
    section_schema = loads_json(version.get("section_schema_json"), None) if version else None

    if payload.mode == "preview":
        try:
            preview = build_preview(
                normalised,
                existing_schema=existing_schema,
                section_schema=section_schema,
                base_version_id=base_version_id,
                conflict_strategy=payload.conflict_strategy,
            )
        except CIError as exc:
            raise HTTPException(422, str(exc))
        return ok({"preview": preview})

    # ── confirm ──
    if payload.mode != "confirm":
        raise HTTPException(422, f"mode 必须是 preview 或 confirm，收到: {payload.mode}")

    if not payload.base_version_id:
        raise HTTPException(422, "confirm 必须携带 base_version_id")

    # Verify base_version_id exists AND belongs to this skill
    base_ver = fetch_one(
        conn,
        "SELECT skill_version_id, reasoning_schema_json, section_schema_json FROM skill_versions WHERE skill_version_id = %s AND skill_id = %s",
        (payload.base_version_id, skill_id),
    )
    if not base_ver:
        raise HTTPException(
            404,
            f"base_version_id '{payload.base_version_id}' 不存在或不属于当前技能，请重新 preview",
        )

    base_schema = loads_json(base_ver.get("reasoning_schema_json"), None)
    base_section_schema = loads_json(base_ver.get("section_schema_json"), None)

    # Re-run preview to apply id renames to normalised payload
    try:
        confirm_preview = build_preview(
            normalised,
            existing_schema=base_schema,
            section_schema=base_section_schema,
            base_version_id=payload.base_version_id,
            conflict_strategy=payload.conflict_strategy,
        )
    except CIError as exc:
        raise HTTPException(422, str(exc))

    # Merge
    new_schema = merge_imported_units(
        normalised,
        existing_schema=base_schema,
        section_schema=base_section_schema,
        conflict_strategy=payload.conflict_strategy,
    )

    # Create new draft version
    new_version_id = create_skill_version(conn, skill_id, {
        "reasoning_schema": new_schema,
        "version_label": f"import-{utc_now_iso()[:10]}",
    })

    total_units = len(normalised.get("categories") or [])
    total_cps = sum(len(c.get("checkpoints", [])) for c in normalised.get("categories") or [])

    return ok({
        "imported": {
            "base_version_id": payload.base_version_id,
            "version_id": new_version_id,
            "units_created": total_units,
            "checkpoints_created": total_cps,
            "units_replaced": 0 if payload.conflict_strategy == "append" else total_units,
            "id_renamed": confirm_preview.get("id_renamed", {}),
            "standard_name": normalised.get("standard_name", ""),
        },
    })


# ---------------------------------------------------------------------------
# Phase B: Skill version snapshots
# ---------------------------------------------------------------------------


@router.get("/{skill_id}/snapshots")
def list_snapshots(
    skill_id: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """List all snapshots for a skill."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_visibility(skill, current_user)
    from app.services.skill_snapshot_service import list_version_snapshots
    items = list_version_snapshots(conn, skill_id)
    return ok({"items": items})


@router.get("/{skill_id}/snapshots/diff")
def diff_snapshots(
    skill_id: str,
    a: str,
    b: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Diff two version snapshots with structural reasoning_schema comparison."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_visibility(skill, current_user)
    from app.services.skill_snapshot_service import diff_version_snapshots
    result = diff_version_snapshots(skill_id, a, b)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return ok(result)


@router.get("/{skill_id}/snapshots/{version_id}")
def get_snapshot_detail(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Get snapshot detail. Owner/admin gets full content; others get summary only."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    _check_skill_visibility(skill, current_user)
    is_owner_or_admin = _is_owner_or_admin(skill, current_user)
    from app.services.skill_snapshot_service import get_version_snapshot_detail
    detail = get_version_snapshot_detail(skill_id, version_id, include_content=is_owner_or_admin)
    if not detail:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return ok(detail)


def _is_owner_or_admin(skill: dict, current_user) -> bool:
    """Check if current user is skill owner or admin."""
    if current_user.role == "admin":
        return True
    skill_owner = skill.get("updated_by") or skill.get("owner_user_id", "system")
    return skill_owner == current_user.user_id


# ---------------------------------------------------------------------------
# Phase A.5: Unit dry-run
# ---------------------------------------------------------------------------

from pydantic import BaseModel as _BaseModel


class _DryRunUnitRequest(_BaseModel):
    version_id: str
    unit_id: str
    case_id: str


@router.post("/{skill_id}/dry-run-unit")
def dry_run_unit(
    skill_id: str,
    payload: _DryRunUnitRequest,
    conn=Depends(get_db),
    current_user=Depends(require_role("member")),
):
    """Execute a single reasoning unit against a case without persisting results.

    Only skill owner or admin can use this endpoint. Returns checkpoint_outcomes
    and llm_events for the specified unit.
    """
    import time as _time

    _check_skill_write_access(conn, skill_id, current_user)

    # Load skill version
    version = fetch_one(
        conn,
        """
        SELECT skill_version_id, reasoning_schema_json, runtime_bundle_json,
               authoring_bundle_json, section_schema_json, facts_contract_json,
               report_template_json, authoring_meta_json, clinical_intent, logic_notes,
               skill_config_json, runtime_adapter
        FROM skill_versions
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, payload.version_id),
    )
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    # Parse reasoning_schema and find target unit
    from app.services.clinical_method_bundle_service import resolve_clinical_runtime_context
    ctx = resolve_clinical_runtime_context(
        review_type=str(fetch_one(conn, "SELECT applicable_review_type FROM skills WHERE skill_id = %s", (skill_id,)).get("applicable_review_type", "")),
        runtime_bundle=loads_json(version.get("runtime_bundle_json"), None),
        authoring_bundle=loads_json(version.get("authoring_bundle_json"), None),
        section_schema=loads_json(version.get("section_schema_json"), None),
        facts_contract=loads_json(version.get("facts_contract_json"), None),
        report_template=loads_json(version.get("report_template_json"), None),
        authoring_meta=loads_json(version.get("authoring_meta_json"), None),
        reasoning_schema=loads_json(version.get("reasoning_schema_json"), None),
        clinical_intent=str(version.get("clinical_intent") or ""),
        logic_notes=str(version.get("logic_notes") or ""),
    )
    reasoning_schema = ctx.get("reasoning_schema") or {}
    units = reasoning_schema.get("reasoning_units") or []
    target_unit = None
    for u in units:
        if u.get("unit_id") == payload.unit_id:
            target_unit = u
            break
    if not target_unit:
        raise HTTPException(status_code=404, detail=f"Unit '{payload.unit_id}' not found in reasoning_schema")

    # Load case facts
    case_facts = fetch_one(
        conn,
        "SELECT patient_facts_json, clinical_facts_json FROM case_structured_facts WHERE case_id = %s",
        (payload.case_id,),
    )
    if not case_facts:
        raise HTTPException(status_code=404, detail="Case structured facts not found")

    patient_facts = loads_json(case_facts.get("patient_facts_json"), {})
    clinical_facts = loads_json(case_facts.get("clinical_facts_json"), {})

    # Load document sections
    section_schema = (ctx.get("authoring_bundle") or {}).get("section_schema") or {}
    section_hash = ""
    if section_schema:
        import hashlib
        section_hash = hashlib.sha256(
            json.dumps(section_schema, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:16]

    doc_sections_row = fetch_one(
        conn,
        "SELECT sections_json FROM case_document_sections WHERE case_id = %s AND section_schema_hash = %s",
        (payload.case_id, section_hash),
    ) if section_hash else None

    section_files = []
    if doc_sections_row:
        sections_data = loads_json(doc_sections_row.get("sections_json"), {})
        if isinstance(sections_data, dict):
            section_files = sections_data.get("section_files") or []

    # Execute using the shared helper (same code path as real pipeline)
    from app.graph.nodes.run_reasoning_units import (
        execute_review_unit_standalone,
        _build_section_type_to_roles,
        log_deterministic_hint_policy_diagnostics,
    )
    from app.core.config import get_settings

    settings = get_settings()
    role_map = _build_section_type_to_roles(section_schema)
    review_type = str(fetch_one(conn, "SELECT applicable_review_type FROM skills WHERE skill_id = %s", (skill_id,)).get("applicable_review_type", ""))
    deterministic_hint_policy = resolve_deterministic_hint_policy(reasoning_schema)
    log_deterministic_hint_policy_diagnostics(
        deterministic_hint_policy,
        context={
            "caller": "chart_studio.dry_run_unit",
            "skill_id": skill_id,
            "skill_version_id": payload.version_id,
            "review_type": review_type,
            "unit_id": payload.unit_id,
        },
    )
    deterministic_policy_payload = {
        "enabled": bool(deterministic_hint_policy.get("enabled")),
        "policy_source": deterministic_hint_policy.get("policy_source"),
        "hint_source": deterministic_hint_policy.get("hint_source"),
        "fail_confidence_min": deterministic_hint_policy.get("fail_confidence_min"),
        "pass_confidence_min": deterministic_hint_policy.get("pass_confidence_min"),
        "unresolved_action": deterministic_hint_policy.get("unresolved_action"),
        "warnings": deterministic_hint_policy.get("warnings") or [],
        "audit_events": deterministic_hint_policy.get("audit_events") or [],
    }

    # For non-review units, return early
    if target_unit.get("unit_type", "review") != "review":
        return ok({"unit_id": payload.unit_id, "unit_name": target_unit.get("unit_name", ""), "checkpoint_outcomes": [], "llm_events": [], "duration_ms": 0, "message": "Non-review units not supported for dry-run", "deterministic_hint_policy": deterministic_policy_payload})

    # Build minimal state dict for fact_pack helper
    fake_state: dict = {"patient_facts": patient_facts, "clinical_decision_facts": clinical_facts}

    t0 = _time.monotonic()
    hybrid_deterministic_first = bool(deterministic_hint_policy.get("enabled"))
    unit_findings, checkpoint_outcomes, unit_llm_events = execute_review_unit_standalone(
        unit=target_unit, unit_idx=0,
        section_files=section_files, role_map=role_map,
        patient_facts=patient_facts, clinical_facts=clinical_facts,
        clinical_intent=ctx.get("clinical_intent", ""),
        logic_notes=ctx.get("logic_notes", ""),
        review_type=review_type, state=fake_state, settings=settings,
        hybrid_deterministic_first=hybrid_deterministic_first,
        deterministic_hint_policy=deterministic_hint_policy,
    )
    duration_ms = int((_time.monotonic() - t0) * 1000)

    return ok({
        "unit_id": payload.unit_id,
        "unit_name": target_unit.get("unit_name", ""),
        "checkpoint_outcomes": checkpoint_outcomes,
        "llm_events": unit_llm_events,
        "duration_ms": duration_ms,
        "deterministic_hint_policy": deterministic_policy_payload,
    })


# ---------------------------------------------------------------------------
# Phase E: Blueprint compile (stateless, no DB write)
# ---------------------------------------------------------------------------

class _BlueprintCompileRequest(_BaseModel):
    blueprint_yaml: str
    active_contract_ids: Optional[List[str]] = None


@router.post("/blueprint/compile")
def blueprint_compile(
    payload: _BlueprintCompileRequest,
    current_user=Depends(require_role("member")),
):
    """Compile a YAML clinical blueprint into a reasoning_schema.

    Stateless endpoint — does not write to DB. Returns the compiled
    schema, clinical_intent, logic_notes, and any warnings.

    Hard failures (YAML parse error, schema validation error) return 422
    so the caller cannot accidentally ship a malformed reasoning_schema.
    """
    from app.blueprint.parser import BlueprintParseError, parse_blueprint
    from app.blueprint.compiler import compile_blueprint
    from app.blueprint.validator import validate_compiled_schema

    yaml_text = payload.blueprint_yaml.strip()
    if not yaml_text:
        raise HTTPException(status_code=400, detail="blueprint_yaml is required")

    try:
        ir = parse_blueprint(yaml_text)
    except BlueprintParseError as exc:
        raise HTTPException(status_code=422, detail=f"Blueprint parse error: {exc}")

    result = compile_blueprint(ir, active_contract_ids=payload.active_contract_ids)

    validation_errors = validate_compiled_schema(
        result.reasoning_schema,
        active_contract_ids=payload.active_contract_ids,
    )
    if validation_errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Compiled reasoning_schema failed validation",
                "errors": validation_errors,
                "warnings": result.warnings,
            },
        )

    return ok({
        "reasoning_schema": result.reasoning_schema,
        "clinical_intent": result.clinical_intent,
        "logic_notes": result.logic_notes,
        "warnings": result.warnings,
        "unit_count": result.unit_count,
        "checkpoint_count": result.checkpoint_count,
    })
