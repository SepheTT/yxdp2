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
    rule_ids: list[str],
) -> list[dict[str, Any]]:
    if not _can_query_conn(conn):
        return []
    selected_rule_ids = _dedupe_strings(rule_ids)
    selected_ids = _dedupe_strings(collection_ids)
    if selected_rule_ids:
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
              AND ra.rule_id = ANY(%s)
            ORDER BY rc.collection_name ASC, ra.rule_code ASC, ra.rule_name ASC
            """,
            (selected_rule_ids,),
        )
    elif selected_ids:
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


def _build_resolved_rule_scope(
    *,
    capability_type: str | None,
    requested_collection_ids: list[str],
    requested_rule_ids: list[str],
    resolved_rule_assets: list[dict[str, Any]],
) -> dict[str, Any]:
    deduped_requested_collection_ids = _dedupe_strings(requested_collection_ids)
    deduped_requested_rule_ids = _dedupe_strings(requested_rule_ids)
    if deduped_requested_rule_ids:
        source = "selected_rules"
    elif deduped_requested_collection_ids:
        source = "selected_collections"
    else:
        source = "capability_fallback"
    return {
        "requested_collection_ids": deduped_requested_collection_ids,
        "requested_rule_ids": deduped_requested_rule_ids,
        "resolved_collection_ids": _dedupe_strings(
            [(item or {}).get("collection_id") for item in resolved_rule_assets]
        ),
        "resolved_rule_ids": _dedupe_strings(
            [(item or {}).get("rule_id") for item in resolved_rule_assets]
        ),
        "source": source,
        "capability_type": str(capability_type or "").strip() or None,
    }


def _resolve_reference_scope(
    conn: Any,
    *,
    skill_id: str,
    runtime_context: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    if _can_query_conn(conn):
        rows = fetch_all(
            conn,
            """
            SELECT DISTINCT skb.doc_id, f.folder_id
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            LEFT JOIN files f ON f.file_id = d.source_file_id
            WHERE skb.skill_id = %s
              AND skb.enabled IS TRUE
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            ORDER BY skb.doc_id ASC
            """,
            (skill_id,),
        )
    else:
        rows = []

    readable_doc_ids = runtime_context.get("_accessible_kb_doc_ids")
    readable_set = (
        set(_dedupe_strings(readable_doc_ids))
        if isinstance(readable_doc_ids, list) and readable_doc_ids
        else None
    )
    bound_docs = [
        {
            "doc_id": str((row or {}).get("doc_id") or "").strip(),
            "folder_id": str((row or {}).get("folder_id") or "").strip() or None,
        }
        for row in rows
        if str((row or {}).get("doc_id") or "").strip()
    ]
    if readable_set is not None:
        bound_docs = [item for item in bound_docs if item["doc_id"] in readable_set]
    doc_ids = _dedupe_strings([item["doc_id"] for item in bound_docs])
    folder_doc_map: dict[str, list[str]] = {}
    for item in bound_docs:
        folder_id = item.get("folder_id")
        if not folder_id:
            continue
        folder_doc_map.setdefault(folder_id, []).append(item["doc_id"])

    requested_doc_ids = _dedupe_strings(
        ((runtime_context.get("skill_run_context") or {}).get("kb_scope") or {}).get("doc_ids") or []
    )
    requested_collection_ids = _dedupe_strings(
        ((runtime_context.get("skill_run_context") or {}).get("kb_scope") or {}).get("collection_ids") or []
    )
    resolved_collection_ids: list[str] = _dedupe_strings(
        [item.get("folder_id") for item in bound_docs if item.get("folder_id")]
    )
    if requested_doc_ids:
        selected_doc_set = set(requested_doc_ids)
        doc_ids = [doc_id for doc_id in doc_ids if doc_id in selected_doc_set]
        missing_doc_ids = [doc_id for doc_id in requested_doc_ids if doc_id not in set(doc_ids)]
        if missing_doc_ids:
            warnings.append(
                {
                    "node": "resolve_reference_kb_scope",
                    "type": "requested_kb_docs_unavailable",
                    "message": "部分指定的知识库文档当前不可读或未绑定到该 skill，已自动忽略。",
                    "doc_ids": missing_doc_ids,
                }
            )
    elif requested_collection_ids:
        selected_doc_ids: list[str] = []
        resolved_collection_ids = []
        for collection_id in requested_collection_ids:
            matched_doc_ids = folder_doc_map.get(collection_id) or []
            if matched_doc_ids:
                resolved_collection_ids.append(collection_id)
                selected_doc_ids.extend(matched_doc_ids)
        selected_doc_id_set = set(_dedupe_strings(selected_doc_ids))
        doc_ids = [doc_id for doc_id in doc_ids if doc_id in selected_doc_id_set]
        missing_collection_ids = [
            collection_id
            for collection_id in requested_collection_ids
            if collection_id not in set(resolved_collection_ids)
        ]
        if missing_collection_ids:
            warnings.append(
                {
                    "node": "resolve_reference_kb_scope",
                    "type": "requested_kb_collections_unavailable",
                    "message": "部分指定的知识库目录当前没有可读且已绑定到该 skill 的文档，已自动忽略。",
                    "collection_ids": missing_collection_ids,
                }
            )

    return (
        {
            "collection_ids": requested_collection_ids,
            "resolved_collection_ids": resolved_collection_ids,
            "requested_doc_ids": requested_doc_ids,
            "doc_ids": doc_ids,
            "source": (
                "selected_docs"
                if requested_doc_ids
                else ("selected_collections" if requested_collection_ids else "skill_binding")
            ),
            "binding_skill_ids": [skill_id],
        },
        warnings,
    )


def _resolve_data_sources(
    conn: Any,
    *,
    skill_id: str,
    table_ids: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    if not _can_query_conn(conn):
        return [], _dedupe_strings(table_ids)
    selected_ids = set(_dedupe_strings(table_ids))
    tables = list_skill_data_tables(conn, skill_id)
    available_ids = {
        str(item.get("table_id") or "")
        for item in tables
        if str(item.get("table_id") or "").strip()
    }
    missing_ids = [table_id for table_id in _dedupe_strings(table_ids) if table_id not in available_ids]
    if selected_ids:
        tables = [item for item in tables if str(item.get("table_id") or "") in selected_ids]
    return (
        [
            {
                "table_id": str(item.get("table_id") or ""),
                "table_name": str(item.get("pg_table_name") or ""),
                "original_name": str(item.get("original_name") or ""),
                "sheet_name": item.get("sheet_name"),
                "column_names": item.get("column_names") or [],
                "row_count": int(item.get("row_count") or 0),
            }
            for item in tables
        ],
        missing_ids,
    )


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
    requested_rule_collection_ids = rule_scope.get("collection_ids") or []
    requested_rule_ids = rule_scope.get("rule_ids") or []
    if "rule_assets" in required_assets or requested_rule_collection_ids or requested_rule_ids:
        resolved_rule_assets = _resolve_rule_assets(
            conn,
            capability_type=capability_type,
            collection_ids=requested_rule_collection_ids,
            rule_ids=requested_rule_ids,
        )
        if requested_rule_ids:
            resolved_rule_ids = {
                str(item.get("rule_id") or "")
                for item in resolved_rule_assets
                if str(item.get("rule_id") or "").strip()
            }
            missing_rule_ids = [
                rule_id for rule_id in _dedupe_strings(requested_rule_ids) if rule_id not in resolved_rule_ids
            ]
            if missing_rule_ids:
                warnings.append(
                    {
                        "node": "resolve_rule_assets",
                        "type": "requested_rule_ids_unavailable",
                        "message": "部分指定的 rule_id 当前不是可运行的已发布 case 规则，已自动忽略。",
                        "rule_ids": missing_rule_ids,
                    }
                )
        # reasoning_schema replaces rule_assets as execution driver
        _reasoning_schema = loads_json(version_row.get("reasoning_schema_json"), None)
        _has_reasoning_units = (
            isinstance(_reasoning_schema, dict)
            and len((_reasoning_schema.get("reasoning_units") or []))  > 0
        )
        if "rule_assets" in required_assets and not resolved_rule_assets and not _has_reasoning_units:
            errors.append(
                {
                    "node": "resolve_rule_assets",
                    "type": "missing_required_asset",
                    "asset": "rule_assets",
                    "message": "skill 声明需要 rule_assets，但当前未解析到任何已发布规则卡。",
                }
            )
    resolved_rule_scope = _build_resolved_rule_scope(
        capability_type=capability_type,
        requested_collection_ids=requested_rule_collection_ids,
        requested_rule_ids=requested_rule_ids,
        resolved_rule_assets=resolved_rule_assets,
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

    # LaunchContract v2 file-upload fields are intentionally not mapped here:
    # uploaded source files and structured data tables are different resource classes.
    needs_data_source = bool((skill_config.get("run_contract") or {}).get("needs_data_source"))
    resolved_data_sources: list[dict[str, Any]] = []
    if "data_source" in required_assets or needs_data_source or data_source_scope.get("table_ids"):
        resolved_data_sources, missing_table_ids = _resolve_data_sources(
            conn,
            skill_id=str(skill_row.get("skill_id") or ""),
            table_ids=data_source_scope.get("table_ids") or [],
        )
        if missing_table_ids:
            warnings.append(
                {
                    "node": "resolve_optional_data_sources",
                    "type": "requested_data_tables_unavailable",
                    "message": "部分指定的数据表当前不可用，已自动忽略。",
                    "table_ids": missing_table_ids,
                }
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
        "resolved_rule_scope": resolved_rule_scope,
        "reference_scope": reference_scope,
        "resolved_data_sources": resolved_data_sources,
        "derived_views": {},
        "errors": errors,
        "warnings": warnings,
    }
