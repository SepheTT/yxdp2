from __future__ import annotations

from typing import Any

from app.core.database import fetch_all, loads_json
from app.services.data_table_service import list_skill_data_tables
from app.services.kb_service import list_bound_doc_ids_for_skills
from app.services.skill_config_service import infer_skill_scope, normalize_capability_type, normalize_skill_config

ALLOWED_REQUIRED_ASSETS = {"reference_kb", "rule_assets", "data_source"}


def _can_query_conn(conn: Any) -> bool:
    return hasattr(conn, "execute")


def _dedupe_strings(values: list[Any]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in values:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def _available_case_views(
    patient_facts: dict[str, Any] | None,
    clinical_facts: dict[str, Any] | None,
) -> set[str]:
    available: set[str] = set()
    if isinstance(patient_facts, dict) and patient_facts:
        available.add("patient_facts")

    clinical_payload = clinical_facts if isinstance(clinical_facts, dict) else {}
    if "clinical_typing" in clinical_payload and isinstance(clinical_payload.get("clinical_typing"), dict):
        available.add("clinical_typing")
    if "missing_critical_info" in clinical_payload and isinstance(clinical_payload.get("missing_critical_info"), list):
        available.add("missing_critical_info")
    return available


def _compact_rule_asset(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": str(row.get("rule_id") or ""),
        "collection_id": str(row.get("collection_id") or ""),
        "collection_name": str(row.get("collection_name") or ""),
        "rule_code": str(row.get("rule_code") or ""),
        "rule_name": str(row.get("rule_name") or ""),
        "capability_type": str(row.get("capability_type") or "").strip() or None,
        "scope": str(row.get("scope") or "").strip() or "case",
        "rule_card_json": loads_json(row.get("rule_card_json"), {}),
    }


def _resolve_rule_assets(
    conn: Any,
    *,
    capability_type: str | None,
    collection_ids: list[str],
) -> list[dict[str, Any]]:
    if not _can_query_conn(conn):
        return []
    selected_ids = _dedupe_strings(collection_ids)
    if selected_ids:
        rows = fetch_all(
            conn,
            """
            SELECT ra.rule_id, ra.collection_id, ra.rule_code, ra.rule_name, ra.capability_type,
                   ra.scope, ra.rule_card_json, rc.collection_name
            FROM rule_assets ra
            JOIN rule_collections rc ON rc.collection_id = ra.collection_id
            WHERE ra.status = 'published'
              AND rc.status = 'published'
              AND ra.scope = 'case'
              AND ra.collection_id = ANY(%s)
            ORDER BY rc.collection_name ASC, ra.rule_code ASC, ra.rule_name ASC
            """,
            (selected_ids,),
        )
    else:
        rows = fetch_all(
            conn,
            """
            SELECT ra.rule_id, ra.collection_id, ra.rule_code, ra.rule_name, ra.capability_type,
                   ra.scope, ra.rule_card_json, rc.collection_name
            FROM rule_assets ra
            JOIN rule_collections rc ON rc.collection_id = ra.collection_id
            WHERE ra.status = 'published'
              AND rc.status = 'published'
              AND ra.scope = 'case'
              AND (ra.capability_type IS NULL OR ra.capability_type = %s)
            ORDER BY rc.collection_name ASC, ra.rule_code ASC, ra.rule_name ASC
            """,
            (capability_type,),
        )
    return [_compact_rule_asset(row) for row in rows]


def _resolve_reference_scope(
    conn: Any,
    *,
    skill_id: str,
    runtime_context: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    raw_doc_ids = list_bound_doc_ids_for_skills(conn, [skill_id]) if _can_query_conn(conn) else []
    doc_ids = _dedupe_strings(raw_doc_ids)

    readable_doc_ids = runtime_context.get("_accessible_kb_doc_ids")
    if isinstance(readable_doc_ids, list) and readable_doc_ids:
        readable_set = set(_dedupe_strings(readable_doc_ids))
        doc_ids = [doc_id for doc_id in doc_ids if doc_id in readable_set]

    requested_collection_ids = _dedupe_strings(
        ((runtime_context.get("skill_run_context") or {}).get("kb_scope") or {}).get("collection_ids") or []
    )
    if requested_collection_ids:
        warnings.append(
            {
                "node": "resolve_reference_kb_scope",
                "type": "kb_collection_selector_not_enforced",
                "message": "当前后端仍按 skill_kb_bindings 解析 reference_kb，kb_scope.collection_ids 先作为请求快照保留。",
                "collection_ids": requested_collection_ids,
            }
        )

    return (
        {
            "collection_ids": requested_collection_ids,
            "doc_ids": doc_ids,
            "source": "skill_binding",
            "binding_skill_ids": [skill_id],
        },
        warnings,
    )


def _resolve_data_sources(
    conn: Any,
    *,
    skill_id: str,
    table_ids: list[str],
) -> list[dict[str, Any]]:
    if not _can_query_conn(conn):
        return []
    selected_ids = set(_dedupe_strings(table_ids))
    tables = list_skill_data_tables(conn, skill_id)
    if selected_ids:
        tables = [item for item in tables if str(item.get("table_id") or "") in selected_ids]
    return [
        {
            "table_id": str(item.get("table_id") or ""),
            "table_name": str(item.get("pg_table_name") or ""),
            "original_name": str(item.get("original_name") or ""),
            "sheet_name": item.get("sheet_name"),
            "column_names": item.get("column_names") or [],
            "row_count": int(item.get("row_count") or 0),
        }
        for item in tables
    ]


def resolve_case_skill_resources(
    conn: Any,
    *,
    skill_row: dict[str, Any],
    version_row: dict[str, Any],
    patient_facts: dict[str, Any] | None,
    clinical_facts: dict[str, Any] | None,
    runtime_options: dict[str, Any] | None,
    case_id: str,
    case_version: int,
) -> dict[str, Any]:
    runtime_payload = runtime_options if isinstance(runtime_options, dict) else {}
    skill_scope = infer_skill_scope(
        skill_row.get("skill_scope"),
        execution_profile=str(skill_row.get("execution_profile") or ""),
    )
    capability_type = normalize_capability_type(skill_row.get("capability_type"))
    skill_config = normalize_skill_config(
        skill_scope,
        loads_json(version_row.get("skill_config_json"), {}),
    )
    available_views = _available_case_views(patient_facts, clinical_facts)
    missing_views = [
        view_name
        for view_name in skill_config.get("required_case_views", [])
        if view_name not in available_views
    ]

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if missing_views:
        errors.append(
            {
                "node": "load_skill_version",
                "type": "missing_required_case_views",
                "message": f"missing required case views: {', '.join(missing_views)}",
                "missing_views": missing_views,
            }
        )

    required_assets = [
        asset_name
        for asset_name in skill_config.get("required_assets", [])
        if asset_name in ALLOWED_REQUIRED_ASSETS
    ]
    skill_run_context = runtime_payload.get("skill_run_context") or {}
    rule_scope = skill_run_context.get("rule_scope") or {}
    kb_scope = skill_run_context.get("kb_scope") or {}
    data_source_scope = skill_run_context.get("data_source_scope") or {}

    resolved_rule_assets: list[dict[str, Any]] = []
    if "rule_assets" in required_assets or rule_scope.get("collection_ids"):
        resolved_rule_assets = _resolve_rule_assets(
            conn,
            capability_type=capability_type,
            collection_ids=rule_scope.get("collection_ids") or [],
        )
        if "rule_assets" in required_assets and not resolved_rule_assets:
            errors.append(
                {
                    "node": "resolve_rule_assets",
                    "type": "missing_required_asset",
                    "asset": "rule_assets",
                    "message": "skill 声明需要 rule_assets，但当前未解析到任何已发布规则卡。",
                }
            )

    reference_scope, ref_warnings = _resolve_reference_scope(
        conn,
        skill_id=str(skill_row.get("skill_id") or ""),
        runtime_context=runtime_payload,
    )
    warnings.extend(ref_warnings)
    if "reference_kb" in required_assets and not reference_scope.get("doc_ids"):
        errors.append(
            {
                "node": "resolve_reference_kb_scope",
                "type": "missing_required_asset",
                "asset": "reference_kb",
                "message": "skill 声明需要 reference_kb，但当前没有可读的绑定知识库文档。",
                "requested_collection_ids": _dedupe_strings(kb_scope.get("collection_ids") or []),
            }
        )

    needs_data_source = bool((skill_config.get("run_contract") or {}).get("needs_data_source"))
    resolved_data_sources: list[dict[str, Any]] = []
    if "data_source" in required_assets or needs_data_source or data_source_scope.get("table_ids"):
        resolved_data_sources = _resolve_data_sources(
            conn,
            skill_id=str(skill_row.get("skill_id") or ""),
            table_ids=data_source_scope.get("table_ids") or [],
        )
        if ("data_source" in required_assets or needs_data_source) and not resolved_data_sources:
            errors.append(
                {
                    "node": "resolve_optional_data_sources",
                    "type": "missing_required_asset",
                    "asset": "data_source",
                    "message": "skill 声明需要 data_source，但当前没有可用数据表。",
                }
            )

    return {
        "skill_scope": skill_scope,
        "capability_type": capability_type,
        "skill_config": skill_config,
        "case_basic": {
            "case_id": case_id,
            "case_version": int(case_version or 1),
        },
        "resolved_rule_assets": resolved_rule_assets,
        "reference_scope": reference_scope,
        "resolved_data_sources": resolved_data_sources,
        "derived_views": {},
        "errors": errors,
        "warnings": warnings,
    }
