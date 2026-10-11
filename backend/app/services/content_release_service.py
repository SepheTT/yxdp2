from __future__ import annotations

import copy
import io
import json
import os
import re
import subprocess
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services.content_release_contract import (
    CONTENT_RECEIPT_SCHEMA_VERSION,
    ContentReleaseError,
    build_checksums,
    build_manifest,
    canonical_json_bytes,
    normalize_asset_key,
    sha256_file,
    sha256_uri,
)
from app.services.portable_method_package_export_service import (
    PortablePackageExportError,
    export_portable_method_package,
)
from app.services import general_skill_release_codec as general_codec
from app.services.skill_snapshot_service import get_version_snapshot


_CONTENT_RELEASE_STATUSES = frozenset(
    {"draft", "preflight_failed", "preflight_passed", "exported", "failed"}
)
_SELECTION_TYPES = frozenset(
    {"clinical_method_bundle", "general_workflow_v2", "general_skill", "uploaded_knowledge", "distilled_knowledge"}
)
_CONTENT_RELEASE_CAPABILITY = "content_release_v1"
# Executable families are only proven for these two logical pilot assets. New
# versions keep the same skill_code, so normal incremental replacement remains
# possible without admitting the test-polluted published Skill inventory.
_V1_PILOT_EXECUTABLES = frozenset(
    {
        ("clinical_method_bundle", "chart_qc_0603"),
        ("general_workflow_v2", "ga_1abf081037716457cd092613"),
    }
)
_JSON_FIELDS = frozenset(
    {
        "domain_profile_json",
        "default_launch_contract_json",
        "input_schema_json",
        "output_schema_json",
        "skill_config_json",
        "section_schema_json",
        "facts_contract_json",
        "report_template_json",
        "authoring_meta_json",
        "reasoning_schema_json",
        "rule_templates_json",
        "risk_mapping_rules_json",
        "compiled_dsl_json",
        "agent_policy_json",
        "runtime_bundle_json",
        "authoring_bundle_json",
        "launch_contract_json",
        "output_object_types_json",
        "evidence_convergence_json",
        "tool_runtime_tools_json",
    }
)


@dataclass(frozen=True)
class ContentAssetPayload:
    manifest: dict[str, Any]
    files: dict[str, bytes]


def _require_v1_pilot_executable(family: str, skill_code: Any) -> None:
    identity = (str(family or ""), str(skill_code or "").strip())
    if identity not in _V1_PILOT_EXECUTABLES:
        raise ContentReleaseError(
            "unsupported_asset_family",
            detail=f"V1 尚未验证 executable asset: {identity[1] or 'unknown'}",
        )


def _load_export(conn: Any, release_id: str, *, lock: bool = False) -> dict[str, Any]:
    suffix = " FOR UPDATE" if lock else ""
    row = fetch_one(
        conn,
        "SELECT * FROM skill_asset_exports WHERE export_id=%s" + suffix,
        (release_id,),
    )
    if not row:
        raise ContentReleaseError("content_release_not_found")
    if str(row.get("export_type") or "") != "content_release_v1":
        raise ContentReleaseError("content_release_not_found")
    return dict(row)


def _project_export(row: Mapping[str, Any]) -> dict[str, Any]:
    result = loads_json(row.get("result_json"), {}) or {}
    items = loads_json(row.get("items_json"), []) or []
    return {
        "release_id": row.get("export_id"),
        "source_environment_key": row.get("source_env"),
        "target_environment_key": row.get("target_environment_key") or row.get("target_env"),
        "status": row.get("status"),
        "target_git_commit_sha": row.get("git_commit_sha"),
        "target_schema_capabilities": result.get("target_schema_capabilities") or [],
        "based_on_receipt_id": row.get("based_on_receipt_id"),
        "base_desired_state_hash": row.get("base_desired_state_hash"),
        "desired_state_hash": row.get("desired_state_hash"),
        "manifest_hash": row.get("manifest_hash"),
        "package_hash": row.get("package_hash"),
        "items": items,
        "summary": result.get("summary"),
        "blockers": result.get("blockers") or [],
        "download_ready": str(row.get("status") or "") == "exported",
        "row_version": int(row.get("row_version") or 1),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_content_release_candidates(conn: Any) -> dict[str, Any]:
    """Project only source assets the V1 serializer can attempt to package."""
    skill_rows = fetch_all(
        conn,
        """SELECT s.skill_id,s.skill_name,s.skill_code,s.execution_profile,s.skill_kind,
                  sv.skill_version_id,sv.version_label,sv.runtime_mode,sv.runtime_adapter,
                  sv.compiled_dsl_json,sv.snapshot_digest
           FROM skills s
           JOIN skill_versions sv ON sv.skill_id=s.skill_id AND sv.is_published=1
           WHERE s.status='published' AND s.replaced_by_skill_id IS NULL
           ORDER BY s.skill_name,sv.created_at DESC""",
    )
    skills: list[dict[str, Any]] = []
    workflows: list[dict[str, Any]] = []
    general: list[dict[str, Any]] = []
    seen_skills: set[str] = set()
    for row in skill_rows:
        skill_id = str(row.get("skill_id") or "")
        if not skill_id or skill_id in seen_skills:
            continue
        definition = loads_json(row.get("compiled_dsl_json"), {}) or {}
        if (row.get("execution_profile") == "general_flexible"
                and row.get("runtime_mode") in {"default", "deep_agent"}):
            selection = dict(family="general_skill", skill_id=skill_id,
                             skill_version_id=row["skill_version_id"], required=True)
            candidate = dict(family="general_skill", asset_key=f"skill:{row['skill_code']}",
                             label=row["skill_name"], detail=row["version_label"], selection=selection,
                             snapshot_digest=row.get("snapshot_digest"), dependencies=[])
            try:
                closure, _ = _resolve_general_release_closure(conn, selection, exported_at=utc_now_iso())
                candidate["content_hash"] = next(a.manifest["content_hash"] for a in closure if a.manifest["family"] == "general_skill")
                for asset in closure:
                    manifest = asset.manifest
                    if manifest["family"] == "general_skill":
                        continue
                    payload = json.loads(asset.files[manifest["payload_prefix"] + ("/workflow.json" if manifest["family"] == "general_workflow_v2" else "/asset.json")])
                    candidate["dependencies"].append(dict(asset_key=manifest["asset_key"], family=manifest["family"],
                        label=payload.get("doc_title") or payload.get("skill", {}).get("skill_name") or "自动批量",
                        source_refs=manifest["source_identity"], content_hash=manifest["content_hash"],
                        source_sha256=payload.get("source_sha256")))
            except ContentReleaseError as exc:
                candidate["unavailable_reason"] = "版本或所需资料未满足发布条件，请核对发布快照和绑定资料。"
                candidate["error_code"] = exc.code
            general.append(candidate)
            seen_skills.add(skill_id)
            continue
        is_workflow_v2 = (
            str(row.get("runtime_mode") or "") == "workflow"
            and isinstance(definition, dict)
            and definition.get("format") == "general_workflow_v2"
        )
        if is_workflow_v2:
            if ("general_workflow_v2", str(row.get("skill_code") or "")) not in _V1_PILOT_EXECUTABLES:
                continue
            nodes = definition.get("nodes") if isinstance(definition, dict) else []
            if any(
                isinstance(node, dict) and node.get("type") in {"skill", "external_action"}
                for node in (nodes or [])
            ):
                continue
            target = workflows
            family = "general_workflow_v2"
        elif (
            str(row.get("execution_profile") or "") == "medical_strict"
            and str(row.get("runtime_adapter") or "") == "clinical_case"
        ):
            if ("clinical_method_bundle", str(row.get("skill_code") or "")) not in _V1_PILOT_EXECUTABLES:
                continue
            target = skills
            family = "clinical_method_bundle"
        else:
            continue
        target.append(
            {
                "family": family,
                "asset_key": f"skill:{row.get('skill_code')}",
                "label": row.get("skill_name"),
                "detail": row.get("version_label"),
                "selection": {
                    "family": family,
                    "skill_id": skill_id,
                    "skill_version_id": row.get("skill_version_id"),
                    "required": True,
                },
            }
        )
        seen_skills.add(skill_id)

    uploaded = [
        {
            "family": "uploaded_knowledge",
            "asset_key": f"kb:{row.get('doc_id')}",
            "label": row.get("doc_title"),
            "detail": row.get("version_label") or row.get("doc_type"),
            "selection": {
                "family": "uploaded_knowledge",
                "doc_id": row.get("doc_id"),
                "required": True,
            },
        }
        for row in fetch_all(
            conn,
            """SELECT doc_id,doc_title,doc_type,version_label
               FROM kb_documents
               WHERE source_file_id IS NOT NULL AND index_status='success' AND is_searchable IS TRUE
                 AND availability_state IN ('ready','ready_with_warnings')
               ORDER BY created_at DESC""",
        )
    ]
    distilled = [
        {
            "family": "distilled_knowledge",
            "asset_key": f"distilled:{row.get('document_id')}",
            "label": row.get("title"),
            "detail": f"v{row.get('version_number')}",
            "selection": {
                "family": "distilled_knowledge",
                "document_id": row.get("document_id"),
                "version_id": row.get("version_id"),
                "required": True,
            },
        }
        for row in fetch_all(
            conn,
            """SELECT d.document_id,d.title,v.version_id,v.version_number
               FROM distilled_documents d
               JOIN distilled_document_versions v ON v.document_id=d.document_id
               WHERE d.status='active' AND v.lifecycle_status='current'
               ORDER BY d.updated_at DESC""",
        )
    ]
    from app.services.content_deployment_service import CONTENT_RELEASE_SCHEMA_CAPABILITIES, current_build_git_commit
    commit = current_build_git_commit()
    return {
        "source_environment_key": get_settings().content_environment_key,
        "suggested_target_git_commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None,
        "schema_capabilities": sorted(CONTENT_RELEASE_SCHEMA_CAPABILITIES),
        "groups": [
            {"family": "general_skill", "label": "普通能力（含所需资料和自动批量）", "items": general},
            {"family": "clinical_method_bundle", "label": "临床 Skill", "items": skills},
            {"family": "general_workflow_v2", "label": "Workflow V2", "items": workflows},
            {"family": "uploaded_knowledge", "label": "上传知识库", "items": uploaded},
            {"family": "distilled_knowledge", "label": "蒸馏知识库", "items": distilled},
        ],
    }


def _normalize_selection(raw: Mapping[str, Any]) -> dict[str, Any]:
    family = str(raw.get("family") or raw.get("asset_type") or "").strip()
    if family not in _SELECTION_TYPES:
        raise ContentReleaseError("unsupported_asset_family")
    required = bool(raw.get("required", True))
    if family in {"clinical_method_bundle", "general_workflow_v2", "general_skill"}:
        skill_id = str(raw.get("skill_id") or "").strip()
        version_id = str(raw.get("skill_version_id") or raw.get("version_id") or "").strip()
        if not skill_id or not version_id:
            raise ContentReleaseError("selection_skill_version_required")
        return {
            "family": family,
            "skill_id": skill_id,
            "skill_version_id": version_id,
            "required": required,
        }
    if family == "uploaded_knowledge":
        doc_id = str(raw.get("doc_id") or "").strip()
        if not doc_id:
            raise ContentReleaseError("selection_document_required")
        return {"family": family, "doc_id": doc_id, "required": required}
    document_id = str(raw.get("document_id") or "").strip()
    version_id = str(raw.get("version_id") or "").strip()
    if not document_id or not version_id:
        raise ContentReleaseError("selection_distilled_version_required")
    return {
        "family": family,
        "document_id": document_id,
        "version_id": version_id,
        "required": required,
    }


def create_content_release(
    conn: Any,
    *,
    source_environment_key: str,
    target_environment_key: str,
    target_git_commit_sha: str,
    target_schema_capabilities: Iterable[str],
    selections: Iterable[Mapping[str, Any]],
    created_by: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    source_environment_key = str(source_environment_key or "").strip()
    target_environment_key = str(target_environment_key or "").strip()
    target_git_commit_sha = str(target_git_commit_sha or "").strip()
    if not source_environment_key:
        raise ContentReleaseError("source_environment_key_required")
    if not target_environment_key:
        raise ContentReleaseError("target_environment_key_required")
    if not re.fullmatch(r"[0-9a-f]{40}", target_git_commit_sha):
        raise ContentReleaseError("target_git_commit_invalid")
    capabilities = sorted({str(item).strip() for item in target_schema_capabilities if str(item).strip()})
    if _CONTENT_RELEASE_CAPABILITY not in capabilities:
        raise ContentReleaseError("content_release_capability_required")
    normalized = [_normalize_selection(item) for item in selections]
    if not normalized:
        raise ContentReleaseError("content_release_selections_required")
    if len(normalized) != len({canonical_json_bytes(item) for item in normalized}):
        raise ContentReleaseError("duplicate_content_release_selection")

    idempotency_key = str(idempotency_key or "").strip() or None
    if idempotency_key:
        existing = fetch_one(
            conn,
            """SELECT * FROM skill_asset_exports
               WHERE export_type='content_release_v1'
                 AND target_environment_key=%s AND idempotency_key=%s""",
            (target_environment_key, idempotency_key),
        )
        if existing:
            return _project_export(existing)

    head = fetch_one(
        conn,
        """SELECT accepted_receipt_id,accepted_receipt_json,desired_state_hash
           FROM skill_asset_exports
           WHERE export_type='content_release_v1'
             AND target_environment_key=%s AND is_receipt_head IS TRUE
           LIMIT 1""",
        (target_environment_key,),
    )
    receipt = loads_json((head or {}).get("accepted_receipt_json"), {}) or {}
    based_on_receipt_id = str((head or {}).get("accepted_receipt_id") or "").strip() or None
    base_desired_state_hash = str(receipt.get("desired_state_hash") or (head or {}).get("desired_state_hash") or "").strip() or None

    release_id = str(uuid.uuid4())
    now = utc_now_iso()
    result = {
        "target_schema_capabilities": capabilities,
        "summary": None,
        "blockers": [],
        "collection_frozen_at": now,
    }
    if any(item["family"] == "general_skill" for item in normalized):
        if general_codec.GENERAL_SKILL_CAPABILITY not in capabilities:
            raise ContentReleaseError("general_skill_target_capability_required")
        # Resolve once at creation to pin automatic batch versions. KB bindings
        # are skill-level; preflight explicitly refreshes their current inventory.
        draft = dict(export_id=release_id, source_env=source_environment_key,
                     target_environment_key=target_environment_key, created_at=now,
                     git_commit_sha=target_git_commit_sha, items_json=dumps_json(normalized),
                     result_json=dumps_json(result))
        initial = _serialize_release(conn, draft)
        result["selected_general_batches"] = initial["selected_general_batches"]
        result["sealed_collection"] = initial["sealed_collection"]
    conn.execute(
        """INSERT INTO skill_asset_exports(
             export_id,export_type,source_env,target_env,status,git_commit_sha,strict,
             items_json,result_json,target_environment_key,based_on_receipt_id,
             base_desired_state_hash,idempotency_key,row_version,created_by,created_at,updated_at
           ) VALUES(%s,'content_release_v1',%s,%s,'draft',%s,TRUE,%s,%s,%s,%s,%s,%s,1,%s,%s,%s)""",
        (
            release_id,
            source_environment_key,
            target_environment_key,
            target_git_commit_sha,
            dumps_json(normalized),
            dumps_json(result),
            target_environment_key,
            based_on_receipt_id,
            base_desired_state_hash,
            idempotency_key,
            created_by,
            now,
            now,
        ),
    )
    return get_content_release(conn, release_id)


def get_content_release(conn: Any, release_id: str) -> dict[str, Any]:
    return _project_export(_load_export(conn, release_id))


def _asset_prefix(asset_key: str) -> str:
    digest = sha256_uri(asset_key.encode("utf-8"))[7:23]
    return f"payload/assets/{digest}"


def _portable_clinical_method(
    conn: Any, selection: Mapping[str, Any], *, exported_at: str
) -> ContentAssetPayload:
    skill_id = str(selection["skill_id"])
    version_id = str(selection["skill_version_id"])
    row = fetch_one(
        conn,
        """SELECT s.skill_code,s.skill_name,s.applicable_review_type,
                  sv.is_published,sv.runtime_adapter,sv.snapshot_digest,sv.authoring_source,
                  sv.facts_contract_id,sv.catalog_id,sv.report_template_id,sv.facts_contract_json
           FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
           WHERE s.skill_id=%s AND sv.skill_version_id=%s""",
        (skill_id, version_id),
    )
    if not row:
        raise ContentReleaseError("skill_version_not_found")
    _require_v1_pilot_executable("clinical_method_bundle", row.get("skill_code"))
    if not bool(row.get("is_published")):
        raise ContentReleaseError("skill_version_not_published")
    if str(row.get("runtime_adapter") or "") != "clinical_case":
        raise ContentReleaseError("clinical_method_runtime_unsupported")
    try:
        portable = export_portable_method_package(
            conn, skill_id=skill_id, version_id=version_id, exported_at=exported_at
        )
    except (PortablePackageExportError, ValueError) as exc:
        raise ContentReleaseError("clinical_method_export_failed", detail=str(exc)) from exc
    asset_key = normalize_asset_key(f"skill:{row['skill_code']}")
    prefix = _asset_prefix(asset_key)
    files = {f"{prefix}/method/{path}": data for path, data in portable.files.items()}
    try:
        kb_dependency_manifest = json.loads(
            portable.files["dependencies/kb_dependencies.json"].decode("utf-8")
        )
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContentReleaseError("clinical_method_kb_dependencies_invalid") from exc
    raw_kb_dependencies = kb_dependency_manifest.get("dependencies")
    if not isinstance(raw_kb_dependencies, list):
        raise ContentReleaseError("clinical_method_kb_dependencies_invalid")
    kb_binding_dependencies: list[dict[str, Any]] = []
    for dependency in raw_kb_dependencies:
        if not isinstance(dependency, dict) or not bool(dependency.get("required", True)):
            continue
        doc_id = str(dependency.get("doc_id") or "").strip()
        if not doc_id:
            raise ContentReleaseError("clinical_method_kb_dependencies_invalid")
        kb_binding_dependencies.append(
            {
                "asset_key": normalize_asset_key(f"kb:{doc_id}"),
                "source_doc_id": doc_id,
                "binding_scope": str(dependency.get("binding_scope") or "specific_skill"),
                "enabled": bool(dependency.get("enabled", True)),
                "priority": int(dependency.get("priority") or 0),
                "binding_role": str(dependency.get("binding_role") or "reference"),
            }
        )
    kb_binding_dependencies.sort(key=lambda item: item["asset_key"])
    facts_contract = loads_json(row.get("facts_contract_json"), {}) or {}
    facts_contract_id = str(row.get("facts_contract_id") or facts_contract.get("contract_id") or "").strip() or None
    catalog_id = str(row.get("catalog_id") or "").strip() or None
    report_template_id = str(row.get("report_template_id") or "").strip() or None
    if str(row.get("applicable_review_type") or "") == "chart_qc_case_review":
        from app.services.skill_normalizer.registry import (
            is_chart_qc_compatible,
            list_chart_qc_compatibility_entries,
        )

        matching = [
            entry
            for entry in list_chart_qc_compatibility_entries(include_legacy=True)
            if entry.review_type == row.get("applicable_review_type")
            and entry.facts_contract_id == facts_contract_id
        ]
        if (not catalog_id or not report_template_id) and len(matching) == 1:
            catalog_id = catalog_id or matching[0].catalog_id
            report_template_id = report_template_id or matching[0].report_template_id
        if not facts_contract_id or not report_template_id or not is_chart_qc_compatible(
            review_type=str(row.get("applicable_review_type") or ""),
            catalog_id=catalog_id,
            facts_contract_id=facts_contract_id,
            report_template_id=report_template_id,
            include_legacy=True,
        ):
            raise ContentReleaseError("clinical_method_compatibility_metadata_missing")
    metadata = {
        "schema_version": "yxdp2_clinical_method_asset/v1",
        "asset_key": asset_key,
        "source_skill_id": skill_id,
        "source_skill_version_id": version_id,
        "skill_code": row.get("skill_code"),
        "skill_name": row.get("skill_name"),
        "authoring_source": row.get("authoring_source") or "manual",
        "facts_contract_id": facts_contract_id,
        "catalog_id": catalog_id,
        "report_template_id": report_template_id,
        "package_hash": portable.package_hash,
        "snapshot_digest": row.get("snapshot_digest"),
        "kb_binding_dependencies": kb_binding_dependencies,
    }
    files[f"{prefix}/asset.json"] = canonical_json_bytes(metadata)
    method_content_hash = str(row.get("snapshot_digest") or "").strip()
    if not method_content_hash.startswith("sha256:"):
        method_content_hash = sha256_uri(
            canonical_json_bytes(
                {
                    path: sha256_uri(data)
                    for path, data in sorted(portable.files.items())
                    if path not in {"skill.pkg.json", "checksums.json"}
                }
            )
        )
    stable_content_hash = sha256_uri(
        canonical_json_bytes(
            {
                "method_content_hash": method_content_hash,
                "authoring_source": metadata["authoring_source"],
                "facts_contract_id": facts_contract_id,
                "catalog_id": catalog_id,
                "report_template_id": report_template_id,
                "kb_binding_dependencies": kb_binding_dependencies,
            }
        )
    )
    return ContentAssetPayload(
        manifest={
            "asset_type": "skill",
            "asset_key": asset_key,
            "family": "clinical_method_bundle",
            "content_hash": stable_content_hash,
            "required": bool(selection.get("required", True)),
            "dependencies": [entry["asset_key"] for entry in kb_binding_dependencies],
            "payload_prefix": prefix,
            "source_identity": {"skill_id": skill_id, "skill_version_id": version_id},
        },
        files=files,
    )


def _json_value(row: Mapping[str, Any], field: str, default: Any) -> Any:
    value = row.get(field)
    if field in _JSON_FIELDS:
        return loads_json(value, default)
    return value


def _editable_workflow_definition(value: Any) -> dict[str, Any]:
    definition = copy.deepcopy(value if isinstance(value, dict) else {})
    if definition.get("format") != "general_workflow_v2":
        raise ContentReleaseError("workflow_v2_definition_required")
    definition["frozen_dependencies"] = None
    for node in _workflow_nodes(definition):
        if not isinstance(node, dict):
            raise ContentReleaseError("workflow_v2_definition_invalid")
        if node.get("type") == "external_action":
            raise ContentReleaseError("workflow_v2_external_operation_unsupported")
    return definition


def _workflow_nodes(graph: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            raise ContentReleaseError("workflow_v2_definition_invalid")
        yield node
        body = (node.get("config") or {}).get("body")
        if body is not None:
            if not isinstance(body, dict):
                raise ContentReleaseError("workflow_v2_definition_invalid")
            yield from _workflow_nodes(body)


def _general_rows(conn: Any, selection: Mapping[str, Any]) -> tuple[dict, dict]:
    row = fetch_one(conn, """SELECT row_to_json(s) AS skill, row_to_json(v) AS version
        FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id
        WHERE s.skill_id=%s AND v.skill_version_id=%s""",
        (selection["skill_id"], selection["skill_version_id"]))
    if not row:
        raise ContentReleaseError("skill_version_not_found")
    skill, version = row["skill"], row["version"]
    if not version.get("is_published"):
        raise ContentReleaseError("skill_version_not_published")
    return skill, version


def _normalize_general_version_defaults(skill: Mapping[str, Any], version: dict) -> None:
    """Transport the effective configuration of the existing version owner.

    Markdown/form creation can omit these generated defaults. Explicit content
    is retained; the projection and target drift gate still compare every field.
    """
    from app.services.skill_service import _normalize_output_object_types
    from app.skills_runtime.skillmd_parser import normalize_skill_meta

    if version.get("output_object_types") in (None, []):
        version["output_object_types"] = _normalize_output_object_types(
            version.get("output_object_types"),
            execution_profile=skill.get("execution_profile") or "",
            runtime_mode=version.get("runtime_mode") or "default",
        )
    if version.get("authoring_bundle") is None:
        version["authoring_bundle"] = {
            key: copy.deepcopy(version.get(key))
            for key in ("section_schema", "facts_contract", "report_template", "authoring_meta", "reasoning_schema")
        }
    # The publish hook writes the generated entry only to primary metadata.
    # Complete its creation-time mirror only when the intent is exactly the
    # same declaration. Explicit/mismatched references remain untouched.
    nested = version.get("authoring_bundle")
    mirror = nested.get("authoring_meta") if isinstance(nested, dict) else None
    primary = version.get("authoring_meta")
    if (isinstance(mirror, dict) and isinstance(primary, dict)
            and mirror.get("table_batch_intent")
            and mirror["table_batch_intent"] == primary.get("table_batch_intent")
            and "table_batch_entry" not in mirror and isinstance(primary.get("table_batch_entry"), dict)):
        mirror["table_batch_entry"] = copy.deepcopy(primary["table_batch_entry"])
    output = version.get("output_schema")
    if isinstance(output, dict) and "skill_meta" not in output:
        output["skill_meta"] = normalize_skill_meta(
            declared_raw=None, frontmatter={}, body=version.get("logic_notes") or "", source_type="api",
        )
        # This is a deterministic export, not a new authoring event.
        output["skill_meta"].pop("detected_at", None)


def _general_configuration(skill: Mapping[str, Any], version: Mapping[str, Any]) -> tuple[dict, dict]:
    def decoded(row: Mapping[str, Any]) -> dict:
        result = {}
        for key, value in row.items():
            if key.endswith("_json"):
                try:
                    value = json.loads(value) if isinstance(value, str) else value
                except ValueError as exc:
                    raise ContentReleaseError("general_skill_configuration_json_invalid", detail=key) from exc
                key = key.removesuffix("_json")
            result[key] = copy.deepcopy(value)
        return result
    s, v = decoded(skill), decoded(version)
    _normalize_general_version_defaults(s, v)
    # create_skill_from_markdown writes this exact no-rule host marker for general
    # imports. It is not an executable clinical DSL; all other DSLs stay rejected.
    if s.get('execution_profile') == 'general_flexible' and v.get('compiled_dsl') == {"rules": [], "compile_meta": {"general_skill": True}}:
        v.pop('compiled_dsl')
    tools = v.get("tool_runtime_tools")
    if tools is None:
        v["tool_runtime_tools"] = []  # Official version owner stores empty tools as NULL.
    elif isinstance(tools, dict):
        if set(tools) != {"schema_version", "enabled_tools"} or tools["schema_version"] != "tool_runtime_tools_v1" or not isinstance(tools["enabled_tools"], list):
            raise ContentReleaseError("general_skill_tool_declaration_invalid")
        v["tool_runtime_tools"] = tools["enabled_tools"]
    # Known clinical-only fields are not general content. Populated declarations
    # are rejected rather than silently lost; future DB fields reach the codec.
    for key in ("section_schema", "facts_contract", "report_template", "rule_templates",
                "risk_mapping_rules", "method_source_doc_id", "source_doc_ids", "method_version",
                "method_compile_hash", "facts_contract_id", "catalog_id", "catalog_version",
                "catalog_hash", "report_template_id", "compiled_dsl"):
        if v.get(key) not in (None, "", {}, []):
            raise ContentReleaseError("general_skill_dependency_unsupported", detail=key)
        v.pop(key, None)
    # Transport only business configuration; host inventory is audited separately.
    general_codec._inventory(s, general_codec._SKILL_CONTENT, general_codec._SKILL_HOST, "skill")
    general_codec._inventory(v, general_codec._VERSION_CONTENT, general_codec._VERSION_HOST, "version")
    return ({key: value for key, value in s.items() if key in general_codec._SKILL_CONTENT},
            {key: value for key, value in v.items() if key in general_codec._VERSION_CONTENT})


def _read_general_snapshot(skill: Mapping[str, Any], version: Mapping[str, Any]) -> tuple[dict, dict[str, bytes], dict[str, Any]]:
    skill_id, version_id = skill["skill_id"], version["skill_version_id"]
    if any("/" in general_codec._path(identity) for identity in (skill_id, version_id)):
        raise ContentReleaseError("general_skill_snapshot_path_unsafe")
    root = get_settings().storage_root.resolve() / "skill-snapshots" / skill_id / version_id
    try:
        if any(path.is_symlink() for path in (root.parent.parent, root.parent, root, root / "manifest.json")):
            raise ContentReleaseError("general_skill_snapshot_path_unsafe")
        manifest = get_version_snapshot(skill_id, version_id)
        if not manifest:
            raise ContentReleaseError("general_skill_snapshot_required")
        if (manifest.get("skill_id") != skill_id or manifest.get("version_id") != version_id
                or manifest.get("content_digest") != version.get("snapshot_digest")):
            raise ContentReleaseError("general_skill_snapshot_identity_mismatch")
        contents: dict[str, Any] = {}
        bundle: dict[str, bytes] = {}
        all_hashes = []
        for group, folder, key in (("source_files", "source", "name"),
                                   ("compiled_files", "compiled", "name"),
                                   ("bundle_files", "bundle", "path")):
            entries = manifest.get(group)
            if not isinstance(entries, list):
                raise ContentReleaseError("general_skill_snapshot_inventory_required")
            declared = set()
            for entry in entries:
                rel = general_codec._path(entry.get(key))
                if rel in declared:
                    raise ContentReleaseError("general_skill_snapshot_inventory_mismatch")
                declared.add(rel)
                path = root / folder / rel
                if any(p.is_symlink() for p in (path, *path.parents)):
                    raise ContentReleaseError("general_skill_snapshot_path_unsafe")
                data = path.read_bytes()
                if len(data) != entry.get("size") or sha256_uri(data)[7:] != entry.get("sha256"):
                    raise ContentReleaseError("general_skill_snapshot_hash_mismatch", detail=rel)
                all_hashes.append(entry["sha256"])
                if folder == "bundle":
                    bundle[rel] = data
                else:
                    field = rel.rsplit(".", 1)[0]
                    contents[field] = json.loads(data) if rel.endswith(".json") else data.decode("utf-8")
            directory = root / folder
            actual = set()
            if directory.is_symlink():
                raise ContentReleaseError("general_skill_snapshot_path_unsafe")
            if directory.exists():
                for path in directory.rglob("*"):
                    if path.is_symlink():
                        raise ContentReleaseError("general_skill_snapshot_path_unsafe")
                    if path.is_file():
                        actual.add(path.relative_to(directory).as_posix())
            if actual != declared:
                raise ContentReleaseError("general_skill_snapshot_inventory_mismatch")
        if sha256_uri("|".join(sorted(all_hashes)).encode()) != manifest["content_digest"]:
            raise ContentReleaseError("general_skill_snapshot_digest_mismatch")
        return {key: value for key, value in manifest.items() if key != "bundle_root_path"}, bundle, contents
    except ContentReleaseError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ContentReleaseError("general_skill_snapshot_unavailable") from exc


def _portable_general_skill(conn: Any, selection: Mapping[str, Any], *, knowledge: list[ContentAssetPayload],
                            bindings: list[dict], batch: ContentAssetPayload | None = None,
                            batch_ref: dict | None = None, exported_at: str,
                            judge_only: bool = False) -> ContentAssetPayload:
    skill, version = _general_rows(conn, selection)
    s, v = _general_configuration(skill, version)
    snapshot, bundle, snapshot_content = _read_general_snapshot(skill, version)
    if snapshot_content.get('compiled_dsl') == {"rules": [], "compile_meta": {"general_skill": True}}:
        snapshot_content.pop('compiled_dsl')
    if judge_only:
        for container in (v, snapshot_content):
            nested = container.get("authoring_bundle")
            for meta in (container.get("authoring_meta"),
                         nested.get("authoring_meta") if isinstance(nested, dict) else None):
                if isinstance(meta, dict):
                    for key in ("table_batch_intent", "table_batch_entry"):
                        meta.pop(key, None)
    dependencies = [{"asset_key": item.manifest["asset_key"], "family": item.manifest["family"],
                     "content_hash": item.manifest["content_hash"],
                     "source_refs": {"doc_id": item.manifest["source_identity"]["doc_id"]}}
                    for item in knowledge]
    if batch:
        dependencies.append({"asset_key": batch.manifest["asset_key"], "family": "general_workflow_v2",
                             "content_hash": batch.manifest["content_hash"], "source_refs": batch_ref})
    payload = {"schema_version": general_codec.GENERAL_SKILL_SCHEMA_VERSION,
               "projection_version": general_codec.GENERAL_SKILL_PROJECTION_VERSION,
               "skill": s, "version": v, "dependencies": dependencies, "bindings": bindings,
               "bundle_files": [{"path": path, "size_bytes": len(data), "sha256": sha256_uri(data)}
                                for path, data in sorted(bundle.items())]}
    # Snapshot only stores a subset of version configuration. Compare that subset
    # via the same content projection; supplement the rest from the exact row.
    current = general_codec.project_general_skill_content(payload)
    old = copy.deepcopy(payload)
    old["version"].update(snapshot_content)
    for key in snapshot_content:
        if key not in v and snapshot_content[key] not in (None, {}, [], ""):
            raise ContentReleaseError("general_skill_snapshot_configuration_unsupported", detail=key)
    old["version"] = {key: value for key, value in old["version"].items() if key in v}
    # The publish hook adds this backlink after creating the snapshot.
    for key in ("table_batch_intent", "table_batch_entry"):
        if key in v.get("authoring_meta", {}):
            old["version"].setdefault("authoring_meta", {})[key] = v["authoring_meta"][key]
    _normalize_general_version_defaults(s, old["version"])
    if general_codec.project_general_skill_content(old) != current:
        raise ContentReleaseError("general_skill_snapshot_configuration_drift")
    payload["content_hash"] = general_codec.general_skill_content_hash(payload)
    asset_key = normalize_asset_key("skill:" + s["skill_code"])
    prefix = _asset_prefix(asset_key)
    manifest = dict(asset_type="skill", asset_key=asset_key, family="general_skill",
                    content_hash=payload["content_hash"], required=bool(selection.get("required", True)),
                    dependencies=[item["asset_key"] for item in dependencies], payload_prefix=prefix,
                    source_identity={"skill_id": skill["skill_id"], "skill_version_id": version["skill_version_id"]})
    provenance = {"source_identity": manifest["source_identity"], "snapshot_manifest": snapshot,
                  "configuration_source": "exact_published_version_row",
                  "snapshot_fields": sorted(snapshot_content), "bindings_frozen_at": exported_at,
                  "version_label": version.get("version_label"), "package_id": version.get("package_id")}
    general_codec.validate_source_provenance(provenance)
    general_codec.validate_source_provenance(payload)
    general_codec.validate_general_skill_payload(payload, asset=manifest,
        manifest_assets=[item.manifest for item in knowledge] + ([batch.manifest] if batch else []), bundle_bytes=bundle)
    files = {prefix + "/asset.json": canonical_json_bytes(payload),
             prefix + "/source-provenance.json": canonical_json_bytes(provenance)}
    files.update({prefix + "/bundle/" + path: data for path, data in bundle.items()})
    return ContentAssetPayload(manifest, files)


def _resolve_general_release_closure(conn: Any, selection: Mapping[str, Any], *, exported_at: str,
                                     pinned_batches: dict | None = None) -> tuple[list[ContentAssetPayload], dict]:
    skill, version = _general_rows(conn, selection)
    # Any opaque data-source binding is outside this bounded release.
    if fetch_one(conn, "SELECT table_id FROM skill_data_tables WHERE skill_id=%s LIMIT 1", (skill["skill_id"],)):
        raise ContentReleaseError("general_skill_dependency_unsupported", detail="data_source")
    rows = fetch_all(conn, """SELECT b.*, d.source_file_id FROM skill_kb_bindings b
        LEFT JOIN kb_documents d ON d.doc_id=b.doc_id WHERE b.skill_id=%s ORDER BY b.doc_id""", (skill["skill_id"],))
    knowledge, bindings = [], []
    for row in rows:
        if (row.get("binding_scope") != "specific_skill" or row.get("binding_role") not in (None, "reference")
                or type(row.get("enabled")) is not bool or type(row.get("priority")) is not int):
            raise ContentReleaseError("general_skill_binding_unsupported")
        item = _portable_uploaded_knowledge(conn, {"doc_id": row["doc_id"], "required": True})
        knowledge.append(item)
        bindings.append(dict(asset_key=item.manifest["asset_key"], role="reference", scope="specific_skill",
                             enabled=row["enabled"], priority=row["priority"]))
    meta = loads_json(version.get("authoring_meta_json"), {})
    entry = meta.get("table_batch_entry")
    if bool(meta.get("table_batch_intent")) != bool(entry):
        raise ContentReleaseError("general_skill_batch_dependency_incomplete")
    pin_key = version["skill_version_id"]
    batch_ref = {key: entry.get(key) for key in ("skill_id", "skill_version_id")} if entry else None
    if pinned_batches is not None and pinned_batches.get(pin_key) != batch_ref:
        raise ContentReleaseError("general_skill_selected_batch_changed")
    batch = None
    if entry:
        judge = _portable_general_skill(conn, selection, knowledge=knowledge, bindings=bindings,
                                        exported_at=exported_at, judge_only=True)
        batch = _portable_workflow_v2(conn, batch_ref, general_judge=(skill, version),
                                      judge_content_hash=judge.manifest["content_hash"])
    general = _portable_general_skill(conn, selection, knowledge=knowledge, bindings=bindings,
                                      batch=batch, batch_ref=batch_ref, exported_at=exported_at)
    return [*knowledge, general, *([batch] if batch else [])], {pin_key: batch_ref}


def _portable_workflow_v2(conn: Any, selection: Mapping[str, Any], *,
                          general_judge: tuple[dict, dict] | None = None,
                          judge_content_hash: str | None = None) -> ContentAssetPayload:
    skill_id = str(selection["skill_id"])
    version_id = str(selection["skill_version_id"])
    row = fetch_one(
        conn,
        """SELECT s.skill_id,s.skill_name,s.skill_code,s.skill_category,s.applicable_review_type,
                  s.skill_scope,s.capability_type,s.execution_profile,s.skill_kind,s.domain_engine,
                  s.capability_family,s.domain_profile_json,s.default_launch_contract_json,
                  sv.*
           FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
           WHERE s.skill_id=%s AND sv.skill_version_id=%s""",
        (skill_id, version_id),
    )
    if not row:
        raise ContentReleaseError("skill_version_not_found")
    if general_judge is None:
        _require_v1_pilot_executable("general_workflow_v2", row.get("skill_code"))
    if not bool(row.get("is_published")):
        raise ContentReleaseError("skill_version_not_published")
    if str(row.get("runtime_mode") or "") != "workflow":
        raise ContentReleaseError("workflow_v2_runtime_required")
    definition = _editable_workflow_definition(loads_json(row.get("compiled_dsl_json"), {}))
    children = [node for node in _workflow_nodes(definition) if node.get("type") == "skill"]
    if general_judge is None and children:
        raise ContentReleaseError("workflow_v2_child_closure_not_implemented")
    if general_judge is not None:
        from app.services.user_table_review import qualified_definition
        from app.services.general_workflow_v2_service import compute_execution_definition_hash
        skill, version = general_judge
        frozen = loads_json(row.get("compiled_dsl_json"), {}).get("frozen_dependencies") or {}
        judge = (frozen.get("skills") or {}).get("judge") or {}
        if (not qualified_definition(definition) or len(children) != 1 or children[0].get("id") != "judge"
                or set(frozen.get("skills") or {}) != {"judge"}
                or frozen.get("knowledge_scopes") or frozen.get("model_routes") or frozen.get("external_operations")
                or judge.get("external_write_capable")
                or any(judge.get(key) != version[key] for key in ("skill_id", "skill_version_id"))
                or any(children[0]["config"].get(key) != version[key] for key in ("skill_id", "skill_version_id"))):
            raise ContentReleaseError("general_skill_batch_judge_mismatch")
        batch_skill, batch_version = _general_rows(conn, selection)
        if (batch_skill.get("execution_profile") != "general_flexible"
                or batch_skill.get("skill_kind") != "workflow" or batch_skill.get("domain_engine") != "general"):
            raise ContentReleaseError("general_skill_batch_profile_unsupported")
        if fetch_one(conn, """SELECT skill_id FROM skill_kb_bindings WHERE skill_id=%s
            UNION ALL SELECT skill_id FROM skill_data_tables WHERE skill_id=%s LIMIT 1""", (skill_id, skill_id)):
            raise ContentReleaseError("general_skill_dependency_unsupported", detail="batch_bindings")
        snapshot, batch_bundle, snapshot_content = _read_general_snapshot(batch_skill, batch_version)
        if batch_bundle:
            raise ContentReleaseError("general_skill_batch_bundle_unsupported")
        old_graph = snapshot_content.get("compiled_dsl")
        if not old_graph or compute_execution_definition_hash(old_graph) != compute_execution_definition_hash(definition):
            raise ContentReleaseError("general_skill_snapshot_configuration_drift")
        config_version = {**batch_version, "compiled_dsl_json": None}
        portable_skill, portable_version = _general_configuration(batch_skill, config_version)
        for field, value in snapshot_content.items():
            if field == "compiled_dsl":
                continue
            if field in portable_version and value != portable_version[field]:
                raise ContentReleaseError("general_skill_snapshot_configuration_drift", detail=field)
            if field not in portable_version and value not in (None, {}, [], ""):
                raise ContentReleaseError("general_skill_snapshot_configuration_unsupported", detail=field)
        child_key = normalize_asset_key("skill:" + skill["skill_code"])
        projection = general_codec.project_general_batch_content(dict(projection_version="general_batch_content/v1",
            skill=portable_skill, version=portable_version, editable_definition=definition,
            judge_dependency=dict(asset_key=child_key, content_hash=judge_content_hash)))
        general_codec.validate_source_provenance(projection)
        content_hash = sha256_uri(canonical_json_bytes(projection))
        key = normalize_asset_key("skill:" + batch_skill["skill_code"])
        prefix = _asset_prefix(key)
        # Source frozen authorization is checked above, then discarded. Audit
        # only the exact source judge identities; never export routes or proof.
        payload = dict(**{**projection, "schema_version": "yxdp2_workflow_v2_asset/v1",
                       "content_hash": content_hash, "editable_definition": definition,
                       "skill": portable_skill, "version": portable_version},
                       judge_dependency=dict(asset_key=child_key, content_hash=judge_content_hash),
                       source_identity=dict(skill_id=skill_id, skill_version_id=version_id),
                       source_provenance=dict(snapshot_manifest=snapshot, source_judge={
                           key: judge[key] for key in ("skill_id", "skill_version_id", "runtime_mode") if key in judge}))
        general_codec.validate_source_provenance(payload)
        return ContentAssetPayload(dict(asset_type="workflow", asset_key=key, family="general_workflow_v2",
            content_hash=content_hash, required=True, dependencies=[child_key], payload_prefix=prefix,
            source_identity=payload["source_identity"]), {prefix + "/workflow.json": canonical_json_bytes(payload)})
    asset_key = normalize_asset_key(f"skill:{row['skill_code']}")
    prefix = _asset_prefix(asset_key)
    skill_fields = (
        "skill_name",
        "skill_code",
        "skill_category",
        "applicable_review_type",
        "skill_scope",
        "capability_type",
        "execution_profile",
        "skill_kind",
        "domain_engine",
        "capability_family",
        "domain_profile_json",
        "default_launch_contract_json",
    )
    version_fields = (
        "version_label",
        "clinical_intent",
        "logic_notes",
        "contraindication_notes",
        "input_schema_json",
        "output_schema_json",
        "skill_config_json",
        "section_schema_json",
        "facts_contract_json",
        "report_template_json",
        "authoring_meta_json",
        "reasoning_schema_json",
        "rule_templates_json",
        "risk_mapping_rules_json",
        "runtime_mode",
        "execution_protocol",
        "runtime_adapter",
        "launch_contract_json",
        "entry_shell_policy",
        "output_object_types_json",
        "method_version",
        "method_compile_hash",
        "evidence_convergence_json",
        "tool_runtime_tools_json",
        "authoring_source",
    )
    payload = {
        "schema_version": "yxdp2_workflow_v2_asset/v1",
        "asset_key": asset_key,
        "source_identity": {"skill_id": skill_id, "skill_version_id": version_id},
        "skill": {field.removesuffix("_json"): _json_value(row, field, None) for field in skill_fields},
        "version": {field.removesuffix("_json"): _json_value(row, field, None) for field in version_fields},
        "editable_definition": definition,
        "source_provenance": {
            "snapshot_digest": row.get("snapshot_digest"),
            "validation_result": row.get("validation_result"),
        },
        "target_requirements": {
            "owner_mapping_required": True,
            "full_studio_eval_required": True,
            "normal_publish_gate_required": True,
        },
    }
    data = canonical_json_bytes(payload)
    files = {f"{prefix}/workflow.json": data}
    content_hash = sha256_uri(data)
    return ContentAssetPayload(
        manifest={
            "asset_type": "workflow",
            "asset_key": asset_key,
            "family": "general_workflow_v2",
            "content_hash": content_hash,
            "required": bool(selection.get("required", True)),
            "dependencies": [],
            "payload_prefix": prefix,
            "source_identity": {"skill_id": skill_id, "skill_version_id": version_id},
        },
        files=files,
    )


def _portable_uploaded_knowledge(conn: Any, selection: Mapping[str, Any]) -> ContentAssetPayload:
    doc_id = str(selection["doc_id"])
    row = fetch_one(
        conn,
        """SELECT d.doc_id,d.doc_title,d.doc_type,d.version_label,d.effective_date,
                  d.source_file_id,d.is_searchable,d.index_status,d.availability_state,
                  f.original_name,f.storage_backend,f.storage_key,f.stored_path,
                  f.file_sha256,f.file_size_bytes,f.storage_status
           FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
           WHERE d.doc_id=%s""",
        (doc_id,),
    )
    if not row:
        raise ContentReleaseError("uploaded_knowledge_not_found")
    if not (
        bool(row.get("is_searchable"))
        and str(row.get("index_status") or "") == "success"
        and str(row.get("availability_state") or "") in {"ready", "ready_with_warnings"}
    ):
        raise ContentReleaseError("uploaded_knowledge_not_ready")
    try:
        source_path = require_local_path(row)
        source_path = source_path.resolve(strict=True)
    except Exception as exc:
        raise ContentReleaseError("uploaded_knowledge_source_unavailable") from exc
    storage_root = get_settings().storage_root.resolve(strict=False)
    try:
        source_path.relative_to(storage_root)
    except ValueError as exc:
        raise ContentReleaseError("uploaded_knowledge_source_outside_storage") from exc
    try:
        source_bytes = source_path.read_bytes()
    except OSError as exc:
        raise ContentReleaseError("uploaded_knowledge_source_unavailable") from exc
    expected = str(row.get("file_sha256") or "").removeprefix("sha256:")
    actual = sha256_uri(source_bytes)
    if actual.removeprefix("sha256:") != expected:
        raise ContentReleaseError("uploaded_knowledge_source_hash_mismatch")
    asset_key = normalize_asset_key(f"kb:{doc_id}")
    prefix = _asset_prefix(asset_key)
    suffix = Path(str(row.get("original_name") or source_path.name)).suffix.lower()
    if suffix not in {".pdf", ".doc", ".docx", ".rtf", ".txt", ".md", ".html", ".htm"}:
        raise ContentReleaseError("uploaded_knowledge_source_type_unsupported")
    metadata = {
        "schema_version": "yxdp2_uploaded_knowledge_asset/v1",
        "asset_key": asset_key,
        "source_doc_id": doc_id,
        "doc_title": row.get("doc_title"),
        "doc_type": row.get("doc_type"),
        "version_label": row.get("version_label"),
        "effective_date": row.get("effective_date"),
        "original_name": row.get("original_name"),
        "source_sha256": actual,
        "source_size_bytes": len(source_bytes),
        "target_scope": {"visibility_scope": "system", "kb_tier": "system"},
        "retrieval_probe": {
            "query": str(row.get("doc_title") or "")[:160],
            "expected_asset_key": asset_key,
        },
    }
    files = {
        f"{prefix}/source{suffix}": source_bytes,
        f"{prefix}/asset.json": canonical_json_bytes(metadata),
    }
    content_hash = sha256_uri(canonical_json_bytes(metadata) + b"\n" + source_bytes)
    return ContentAssetPayload(
        manifest={
            "asset_type": "knowledge",
            "asset_key": asset_key,
            "family": "uploaded_knowledge",
            "content_hash": content_hash,
            "required": bool(selection.get("required", True)),
            "dependencies": [],
            "payload_prefix": prefix,
            "source_identity": {"doc_id": doc_id, "file_sha256": actual},
        },
        files=files,
    )


def _portable_knowledge_markdown(title: str, items: list[dict[str, Any]]) -> bytes:
    lines = [f"# {title}", "", "> 由 yxdp2 已审核知识条目确定性投影；目标端必须重新索引和检索验证。", ""]
    for index, item in enumerate(items, start=1):
        lines.extend(
            [
                f"## {index}. {item.get('item_type') or 'knowledge'}",
                "",
                str(item.get("claim_text") or "").strip(),
                "",
                f"- stable_item_key: `{item.get('stable_item_key')}`",
                f"- evidence_grade: `{item.get('evidence_grade') or 'unspecified'}`",
                f"- source_refs_hash: `{item.get('source_refs_hash') or ''}`",
                "",
            ]
        )
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def _portable_distilled_knowledge(conn: Any, selection: Mapping[str, Any]) -> ContentAssetPayload:
    document_id = str(selection["document_id"])
    version_id = str(selection["version_id"])
    version = fetch_one(
        conn,
        """SELECT d.document_id,d.title,d.source_authority,d.logical_source_key,d.status,
                  v.*,c.collection_name,c.domain,c.knowledge_scope,c.status AS collection_status,
                  c.content_hash AS declared_collection_content_hash,c.stale AS collection_stale
           FROM distilled_documents d
           JOIN distilled_document_versions v ON v.document_id=d.document_id
           JOIN knowledge_item_collections c ON c.collection_id=v.collection_id
           WHERE d.document_id=%s AND v.version_id=%s""",
        (document_id, version_id),
    )
    if not version:
        raise ContentReleaseError("distilled_knowledge_version_not_found")
    if not (
        str(version.get("status") or "") == "active"
        and str(version.get("lifecycle_status") or "") == "current"
        and bool(version.get("coverage_complete"))
        and int(version.get("structure_blocker_count") or 0) == 0
        and int(version.get("unsupported_table_count") or 0) == 0
        and not bool(version.get("collection_stale"))
    ):
        raise ContentReleaseError("distilled_knowledge_not_publishable")
    items = fetch_all(
        conn,
        """SELECT item_id,stable_item_key,item_type,subject_json,claim_text,
                  normalized_payload_json,applicability_json,condition_expression_json,
                  required_facts_json,evidence_grade,alert_level,source_refs_json,
                  source_refs_hash,item_hash,max_execution_class,usage_tags_json,
                  runtime_projection_json,capability_match_json,intended_consumers_json,
                  review_status,stale
           FROM knowledge_items
           WHERE collection_id=%s AND review_status='approved' AND stale IS FALSE
           ORDER BY stable_item_key,item_id""",
        (version["collection_id"],),
    )
    if not items:
        raise ContentReleaseError("distilled_knowledge_has_no_approved_items")
    projected_items: list[dict[str, Any]] = []
    for row in items:
        projected = dict(row)
        for field in (
            "subject_json",
            "normalized_payload_json",
            "applicability_json",
            "condition_expression_json",
            "required_facts_json",
            "source_refs_json",
            "usage_tags_json",
            "runtime_projection_json",
            "capability_match_json",
            "intended_consumers_json",
        ):
            projected[field.removesuffix("_json")] = loads_json(projected.pop(field, None), None)
        projected_items.append(projected)
    title = str(version.get("title") or document_id)
    markdown = _portable_knowledge_markdown(title, projected_items)
    items_bytes = canonical_json_bytes(
        {"schema_version": "yxdp2_portable_knowledge_items/v1", "items": projected_items}
    )
    provenance = {
        "schema_version": "yxdp2_distilled_knowledge_asset/v1",
        "asset_key": f"distilled:{document_id}",
        "source_identity": {"document_id": document_id, "version_id": version_id},
        "title": title,
        "source_authority": version.get("source_authority"),
        "logical_source_key": version.get("logical_source_key"),
        "version_number": version.get("version_number"),
        "collection": {
            "collection_name": version.get("collection_name"),
            "domain": version.get("domain"),
            "knowledge_scope": version.get("knowledge_scope"),
            "source_manifest_id": version.get("source_manifest_id"),
            "source_file_sha256": version.get("source_file_sha256"),
            "scope_hash": version.get("scope_hash"),
            "coverage_hash": version.get("coverage_hash"),
            "table_asset_hash": version.get("table_asset_hash"),
            "distillation_config_hash": version.get("distillation_config_hash"),
            "collection_content_hash": version.get("collection_content_hash"),
        },
        "item_count": len(projected_items),
        "portable_markdown_sha256": sha256_uri(markdown),
        "portable_items_sha256": sha256_uri(items_bytes),
        "target_requirements": {"reindex": True, "retrieval_probe": title[:160]},
    }
    provenance_bytes = canonical_json_bytes(provenance)
    asset_key = normalize_asset_key(f"distilled:{document_id}")
    prefix = _asset_prefix(asset_key)
    files = {
        f"{prefix}/portable-knowledge.md": markdown,
        f"{prefix}/knowledge-items.json": items_bytes,
        f"{prefix}/provenance.json": provenance_bytes,
    }
    content_hash = sha256_uri(
        canonical_json_bytes(
            {path: sha256_uri(data) for path, data in sorted(files.items())}
        )
    )
    return ContentAssetPayload(
        manifest={
            "asset_type": "knowledge",
            "asset_key": asset_key,
            "family": "distilled_knowledge",
            "content_hash": content_hash,
            "required": bool(selection.get("required", True)),
            "dependencies": [],
            "payload_prefix": prefix,
            "source_identity": {"document_id": document_id, "version_id": version_id},
        },
        files=files,
    )


def _serialize_release(conn: Any, row: Mapping[str, Any]) -> dict[str, Any]:
    selections = loads_json(row.get("items_json"), []) or []
    result = loads_json(row.get("result_json"), {}) or {}
    assets: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    selected_batches: dict = {}
    payloads: dict[str, ContentAssetPayload] = {}
    for selection in selections:
        if selection.get("family") != "general_skill":
            continue
        closure, pins = _resolve_general_release_closure(conn, selection,
            exported_at=str(result.get("collection_frozen_at") or row["created_at"]),
            pinned_batches=result.get("selected_general_batches"))
        selected_batches.update(pins)
        for item in closure:
            key = item.manifest["asset_key"]
            if key in payloads and payloads[key] != item:
                raise ContentReleaseError("general_skill_closure_identity_conflict")
            payloads[key] = item
    for selection in selections:
        family = str(selection.get("family") or "")
        if family == "general_skill":
            continue
        # Explicitly selecting an automatically included dependency must refer
        # to precisely the same source version, never fall through to latest.
        identity = ({"doc_id": selection["doc_id"]} if family == "uploaded_knowledge" else
                    {"skill_id": selection.get("skill_id"), "skill_version_id": selection.get("skill_version_id")})
        existing = next((item for item in payloads.values() if item.manifest.get("source_identity", {}).items() >= identity.items()), None)
        if existing:
            continue
        if family == "clinical_method_bundle":
            payload = _portable_clinical_method(conn, selection, exported_at=str(row["created_at"]))
        elif family == "general_workflow_v2":
            payload = _portable_workflow_v2(conn, selection)
        elif family == "uploaded_knowledge":
            payload = _portable_uploaded_knowledge(conn, selection)
        elif family == "distilled_knowledge":
            payload = _portable_distilled_knowledge(conn, selection)
        else:
            raise ContentReleaseError("unsupported_asset_family")
        key = payload.manifest["asset_key"]
        if key in payloads and payloads[key] != payload:
            raise ContentReleaseError("general_skill_closure_identity_conflict")
        payloads[key] = payload
    for payload in payloads.values():
        overlap = set(files).intersection(payload.files)
        if overlap:
            raise ContentReleaseError("duplicate_payload_path")
        files.update(payload.files)
        assets.append(payload.manifest)

    assets_by_key = {
        str(asset.get("asset_key") or ""): asset
        for asset in assets
    }
    for asset in assets:
        if str(asset.get("family") or "") != "clinical_method_bundle":
            continue
        for dependency_key in asset.get("dependencies") or []:
            dependency = assets_by_key.get(str(dependency_key))
            if not dependency or str(dependency.get("family") or "") != "uploaded_knowledge":
                raise ContentReleaseError(
                    "clinical_method_kb_dependency_asset_missing",
                    detail=(
                        f"临床 Skill {asset.get('asset_key')} 依赖知识资产 {dependency_key}，"
                        "但本次发布包未包含可绑定的上传知识文档"
                    ),
                )

    total_size = sum(len(value) for value in files.values())
    if len(files) > 2_000 or total_size > 500 * 1024 * 1024:
        raise ContentReleaseError("content_release_payload_limit_exceeded")
    file_entries = [
        {"path": path, "sha256": sha256_uri(data), "size_bytes": len(data)}
        for path, data in sorted(files.items())
    ]
    capabilities = result.get("target_schema_capabilities") or []
    based_on = None
    if row.get("based_on_receipt_id"):
        based_on = {
            "receipt_id": row.get("based_on_receipt_id"),
            "desired_state_hash": row.get("base_desired_state_hash"),
        }
    manifest = build_manifest(
        release_id=str(row["export_id"]),
        source_environment_key=str(row["source_env"]),
        target_environment_key=str(row.get("target_environment_key") or row.get("target_env") or ""),
        created_at=str(row["created_at"]),
        target_git_commit_sha=str(row.get("git_commit_sha") or ""),
        target_schema_capabilities=capabilities,
        assets=assets,
        files=file_entries,
        based_on=based_on,
    )
    return {
        "assets": assets,
        "files": files,
        "file_entries": file_entries,
        "manifest": manifest,
        "selected_general_batches": selected_batches,
        "sealed_collection": [{"asset_key": asset["asset_key"], "source_identity": asset.get("source_identity"),
                               "content_hash": asset["content_hash"], "dependencies": asset["dependencies"]}
                              for asset in sorted(assets, key=lambda item: item["asset_key"])],
        "summary": {
            "asset_count": len(assets),
            "file_count": len(files) + 2,
            "expanded_bytes": total_size + len(canonical_json_bytes(manifest)),
            "required_asset_count": sum(1 for asset in assets if asset.get("required")),
            "families": sorted({str(asset.get("family")) for asset in assets}),
            "dependency_closure": [{"asset_key": asset["asset_key"], "source_identity": asset.get("source_identity"),
                                    "dependencies": asset["dependencies"]} for asset in assets],
        },
    }


def preflight_content_release(conn: Any, release_id: str) -> dict[str, Any]:
    row = _load_export(conn, release_id, lock=True)
    if str(row.get("status") or "") == "exported":
        return get_content_release(conn, release_id)
    if str(row.get("status") or "") not in _CONTENT_RELEASE_STATUSES:
        raise ContentReleaseError("content_release_state_invalid")
    try:
        result = loads_json(row.get("result_json"), {}) or {}
        result["collection_frozen_at"] = utc_now_iso()
        row = {**row, "result_json": dumps_json(result)}
        payload = _serialize_release(conn, row)
    except ContentReleaseError as exc:
        result = loads_json(row.get("result_json"), {}) or {}
        result.update({"summary": None, "blockers": [exc.as_dict()]})
        conn.execute(
            """UPDATE skill_asset_exports
               SET status='preflight_failed',result_json=%s,error_text=%s,
                   row_version=row_version+1,updated_at=%s WHERE export_id=%s""",
            (dumps_json(result), exc.code, utc_now_iso(), release_id),
        )
        return get_content_release(conn, release_id)
    result = loads_json(row.get("result_json"), {}) or {}
    result.update({"summary": payload["summary"], "blockers": [], "manifest_preview": payload["manifest"],
                   "selected_general_batches": payload["selected_general_batches"],
                   "sealed_collection": payload["sealed_collection"]})
    conn.execute(
        """UPDATE skill_asset_exports
           SET status='preflight_passed',desired_state_hash=%s,manifest_hash=%s,
               result_json=%s,error_text=NULL,row_version=row_version+1,updated_at=%s
           WHERE export_id=%s""",
        (
            payload["manifest"]["desired_state_hash"],
            payload["manifest"]["manifest_hash"],
            dumps_json(result),
            utc_now_iso(),
            release_id,
        ),
    )
    return get_content_release(conn, release_id)


def _zip_info(path: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (0o100600 << 16)
    return info


def _write_zip_entries(package: zipfile.ZipFile, entries: Mapping[str, bytes]) -> None:
    for name, data in sorted(entries.items()):
        package.writestr(_zip_info(name), data, compresslevel=9)


def download_general_skill_bundle(conn: Any, skill_id: str, version_id: str) -> tuple[bytes, str]:
    """Read an exact published snapshot, including historical published versions.

    is_published is the *current* release pointer; snapshot_digest identifies a
    publish artifact even after that pointer moves. Never read the live bundle.
    """
    row = fetch_one(conn, """SELECT row_to_json(s) AS skill, row_to_json(v) AS version
        FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id
        WHERE s.skill_id=%s AND v.skill_version_id=%s""", (skill_id, version_id))
    if not row:
        raise ContentReleaseError("skill_version_not_found")
    skill, version = row["skill"], row["version"]
    if (skill.get("execution_profile") != "general_flexible"
            or version.get("runtime_mode") not in (None, "default", "deep_agent")):
        raise ContentReleaseError("general_skill_bundle_unsupported")
    snapshot, bundle, _ = _read_general_snapshot(skill, version)
    if "SKILL.md" not in bundle:
        raise ContentReleaseError("general_skill_bundle_required")
    # Metadata stays outside the original directory, avoiding filename collisions.
    entries = {"bundle/" + path: data for path, data in bundle.items()}
    manifest = {"schema_version": "yxdp2.skill-directory.v1", "skill_id": skill_id,
                "skill_version_id": version_id, "snapshot_digest": snapshot["content_digest"],
                "files": [{"path": path, "size_bytes": len(data), "sha256": sha256_uri(data)}
                          for path, data in sorted(entries.items())]}
    entries["manifest.json"] = canonical_json_bytes(manifest)
    entries["manifest.sha256"] = (sha256_uri(entries["manifest.json"])[7:] + "  manifest.json\n").encode("ascii")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", allowZip64=True) as package:
        _write_zip_entries(package, entries)
    data = output.getvalue()
    return data, sha256_uri(data)


def _write_deterministic_zip(path: Path, entries: Mapping[str, bytes]) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(temp, "w", allowZip64=True) as package:
            _write_zip_entries(package, entries)
        os.replace(temp, path)
        os.chmod(path, 0o600)
    finally:
        if temp.exists():
            temp.unlink()


def export_content_release(conn: Any, release_id: str) -> dict[str, Any]:
    row = _load_export(conn, release_id, lock=True)
    if str(row.get("status") or "") == "exported":
        return get_content_release(conn, release_id)
    if str(row.get("status") or "") != "preflight_passed":
        raise ContentReleaseError(
            "content_release_preflight_required",
            category="remediation_required",
            current_state=str(row.get("status") or ""),
            target_step=2,
        )
    payload = _serialize_release(conn, row)
    if (payload["manifest"]["desired_state_hash"] != row.get("desired_state_hash")
            or payload["manifest"]["manifest_hash"] != row.get("manifest_hash")):
        raise ContentReleaseError("content_release_changed_after_preflight")
    entries = dict(payload["files"])
    entries["manifest.json"] = canonical_json_bytes(payload["manifest"])
    entries["CHECKSUMS.json"] = canonical_json_bytes(build_checksums(payload["file_entries"]))
    root = get_settings().skill_asset_repo_root / "content-releases" / release_id
    archive = root / f"yxdp2-content-release-{release_id}.zip"
    _write_deterministic_zip(archive, entries)
    package_hash = sha256_file(archive)
    sidecar = archive.with_suffix(archive.suffix + ".sha256")
    sidecar.write_text(f"{package_hash.removeprefix('sha256:')}  {archive.name}\n", encoding="ascii")
    os.chmod(sidecar, 0o600)
    result = loads_json(row.get("result_json"), {}) or {}
    result.update(
        {
            "summary": {**payload["summary"], "archive_bytes": archive.stat().st_size},
            "blockers": [],
            "archive_path": str(archive),
            "checksum_path": str(sidecar),
        }
    )
    conn.execute(
        """UPDATE skill_asset_exports
           SET status='exported',manifest_path=%s,manifest_hash=%s,package_hash=%s,
               desired_state_hash=%s,result_json=%s,error_text=NULL,
               row_version=row_version+1,updated_at=%s WHERE export_id=%s""",
        (
            str(root / "manifest.json"),
            payload["manifest"]["manifest_hash"],
            package_hash,
            payload["manifest"]["desired_state_hash"],
            dumps_json(result),
            utc_now_iso(),
            release_id,
        ),
    )
    (root / "manifest.json").write_bytes(canonical_json_bytes(payload["manifest"]) + b"\n")
    os.chmod(root / "manifest.json", 0o600)
    return get_content_release(conn, release_id)


def content_release_download_path(conn: Any, release_id: str) -> Path:
    row = _load_export(conn, release_id)
    if str(row.get("status") or "") != "exported":
        raise ContentReleaseError("content_release_not_exported")
    result = loads_json(row.get("result_json"), {}) or {}
    path = Path(str(result.get("archive_path") or "")).resolve(strict=True)
    root = (get_settings().skill_asset_repo_root / "content-releases" / release_id).resolve(strict=False)
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ContentReleaseError("content_release_archive_path_unsafe") from exc
    if sha256_file(path) != row.get("package_hash"):
        raise ContentReleaseError("content_release_archive_hash_mismatch")
    return path


def content_release_checksum_path(conn: Any, release_id: str) -> Path:
    archive = content_release_download_path(conn, release_id)
    path = archive.with_suffix(archive.suffix + ".sha256")
    if not path.is_file():
        raise ContentReleaseError("content_release_checksum_missing")
    return path


def _receipt_hash(receipt: Mapping[str, Any]) -> str:
    value = dict(receipt)
    value.pop("receipt_hash", None)
    return sha256_uri(canonical_json_bytes(value))


def import_content_target_receipt(
    conn: Any,
    *,
    receipt: Mapping[str, Any],
    imported_by: str,
) -> dict[str, Any]:
    receipt = dict(receipt)
    if receipt.get("schema_version") != CONTENT_RECEIPT_SCHEMA_VERSION:
        raise ContentReleaseError("content_receipt_schema_unsupported")
    kind = str(receipt.get("receipt_kind") or "")
    if kind not in {"activated", "restored"}:
        raise ContentReleaseError("content_receipt_kind_not_target_state")
    receipt_id = str(receipt.get("receipt_id") or "").strip()
    target_environment_key = str(receipt.get("target_environment_key") or "").strip()
    release_id = str(receipt.get("release_id") or "").strip()
    if not receipt_id or not target_environment_key or not release_id:
        raise ContentReleaseError("content_receipt_identity_required")
    if receipt.get("receipt_hash") != _receipt_hash(receipt):
        raise ContentReleaseError("content_receipt_hash_mismatch")
    existing = fetch_one(
        conn,
        """SELECT * FROM skill_asset_exports
           WHERE export_type='content_release_v1' AND accepted_receipt_id=%s""",
        (receipt_id,),
    )
    if existing:
        return {
            "accepted": True,
            "duplicate": True,
            "target_environment_key": target_environment_key,
            "receipt_id": receipt_id,
            "receipt_kind": kind,
            "release": _project_export(existing),
        }
    release = fetch_one(
        conn,
        """SELECT * FROM skill_asset_exports
           WHERE export_type='content_release_v1' AND export_id=%s
             AND target_environment_key=%s FOR UPDATE""",
        (release_id, target_environment_key),
    )
    if not release or str(release.get("status") or "") != "exported":
        raise ContentReleaseError("content_receipt_release_not_exported_here")
    if not all(
        (
            receipt.get("desired_state_hash") == release.get("desired_state_hash"),
            receipt.get("manifest_hash") == release.get("manifest_hash"),
            receipt.get("package_hash") == release.get("package_hash"),
        )
    ):
        raise ContentReleaseError("content_receipt_release_identity_mismatch")
    smoke = receipt.get("smoke") if isinstance(receipt.get("smoke"), dict) else {}
    if smoke.get("status") != "pass":
        raise ContentReleaseError("content_receipt_smoke_not_passed")
    head = fetch_one(
        conn,
        """SELECT * FROM skill_asset_exports
           WHERE export_type='content_release_v1' AND target_environment_key=%s
             AND is_receipt_head IS TRUE FOR UPDATE""",
        (target_environment_key,),
    )
    head_receipt_id = str((head or {}).get("accepted_receipt_id") or "").strip() or None
    if kind == "activated":
        previous_receipt_id = str(receipt.get("previous_receipt_id") or "").strip() or None
        if previous_receipt_id != head_receipt_id:
            raise ContentReleaseError("content_receipt_chain_stale_or_forked")
    else:
        if str(receipt.get("from_receipt_id") or "").strip() != str(head_receipt_id or ""):
            raise ContentReleaseError("content_restored_receipt_from_head_mismatch")
        for field in ("handoff_hash", "backup_receipt_hash", "restore_result_hash"):
            value = str(receipt.get(field) or "")
            if not value.startswith("sha256:") or len(value) != 71:
                raise ContentReleaseError(f"content_restored_receipt_{field}_invalid")
    result = loads_json(release.get("result_json"), {}) or {}
    history = [item for item in (result.get("accepted_receipt_history") or []) if isinstance(item, dict)]
    history.append(
        {
            "receipt_id": receipt_id,
            "receipt_kind": kind,
            "receipt_hash": receipt.get("receipt_hash"),
            "from_receipt_id": receipt.get("from_receipt_id"),
            "imported_by": imported_by,
            "imported_at": utc_now_iso(),
        }
    )
    result["accepted_receipt_history"] = history
    result["accepted_receipt"] = receipt
    conn.execute(
        """UPDATE skill_asset_exports
           SET is_receipt_head=FALSE,row_version=row_version+1,updated_at=%s
           WHERE export_type='content_release_v1' AND target_environment_key=%s
             AND is_receipt_head IS TRUE""",
        (utc_now_iso(), target_environment_key),
    )
    conn.execute(
        """UPDATE skill_asset_exports
           SET accepted_receipt_id=%s,accepted_receipt_kind=%s,accepted_receipt_json=%s,
               is_receipt_head=TRUE,result_json=%s,row_version=row_version+1,updated_at=%s
           WHERE export_id=%s""",
        (
            receipt_id,
            kind,
            dumps_json(receipt),
            dumps_json(result),
            utc_now_iso(),
            release_id,
        ),
    )
    return {
        "accepted": True,
        "duplicate": False,
        "target_environment_key": target_environment_key,
        "receipt_id": receipt_id,
        "receipt_kind": kind,
        "release": get_content_release(conn, release_id),
    }
