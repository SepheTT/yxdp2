from __future__ import annotations

import hashlib
import logging
import re
import shutil
import uuid
from copy import deepcopy
from pathlib import PurePosixPath
from typing import Any

from app.core.config import get_settings
from app.core.private_file_sources import exclude_private_source_channels
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json
from app.llm.client import LLMClient
from app.services.general_authoring_agent_service import AuthoringReply
from app.schemas.general_authoring import (
    GeneralAuthoringModelDraft,
    GenerateAuthoringDraftRequest,
    UpdateAuthoringDraftRequest,
)
from app.services.general_authoring_draft_store import (
    DraftConflict,
    GeneralAuthoringDraftStore,
)
from app.services.llm_registry_service import (
    ProviderNotConfigured,
    resolve_provider_for_exact_task_route,
    resolve_provider_for_task,
)

logger = logging.getLogger(__name__)

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"
GENERAL_AUTHORING_SCHEMA = "general_authoring_apply_v1"
_FORBIDDEN_PACKAGE_PARTS = {
    ".env",
    "credentials",
    "credential",
    "secrets",
    "secret",
    "token",
    "tokens",
    "id_rsa",
    "id_ed25519",
    "skill.pkg.json",
    "checksums.json",
}


def _new_deep_agent_policy(spec: dict[str, Any]) -> dict[str, Any]:
    """New versions inherit host budgets; never rewrite published policies."""
    contract = (spec.get("output_schema") or {}).get("result_contract") or {}
    policy = {
        "sandbox_image": "skill-runtime:latest",
        "allow_code_execution": spec.get("execution_protocol") != "tool_runtime_v1" or contract.get("kind") not in {"text", "json", "table_review_report", "check_runner_report"},
        "allowed_paths": ["/input", "/work", "/output"],
        "network_enabled": False,
    }
    return policy



def route_is_available(conn, resolved: Any) -> bool:
    """Share the session availability check without a module cycle.

    The session service imports ``_runtime_model_ready`` from this module, so
    this compatibility facade must resolve lazily to avoid a module cycle.
    """

    from app.services.general_authoring_session_service import (
        route_is_available as session_route_is_available,
    )

    return session_route_is_available(conn, resolved)


def authoring_readiness(conn, *, store: GeneralAuthoringDraftStore | None = None) -> dict[str, Any]:
    try:
        (store or GeneralAuthoringDraftStore()).ping()
    except Exception:
        return {"authoring_ready": False, "reason_code": "draft_store_unavailable"}
    try:
        resolved = resolve_provider_for_exact_task_route(
            conn,
            task_name=GENERAL_AUTHORING_TASK,
            capability="chat",
        )
    except ProviderNotConfigured:
        return {"authoring_ready": False, "reason_code": "route_unavailable"}
    except Exception as exc:  # banned/decryption failures must remain distinct
        return {"authoring_ready": False, "reason_code": _reason_code(exc)}
    # Availability is shared with the session path; manual checks never block.
    if not route_is_available(conn, resolved):
        return {"authoring_ready": False, "reason_code": "route_unavailable"}
    return {"authoring_ready": True, "reason_code": None}


def _reason_code(exc: Exception) -> str:
    value = str(exc).strip()
    if getattr(exc, "code", "").startswith("asset_"):
        return exc.code
    if value.startswith("asset_"):
        return value.split(":", 1)[0]
    known = {
        "draft_store_unavailable",
        "route_unavailable",
        "model_forbidden",
        "provider_key_unavailable",
        "request_cancelled",
        "invalid_draft",
        "resource_not_accessible",
        "resource_not_ready",
        "runtime_route_unavailable",
        "deep_agent_preflight_failed",
        "candidate_invalid",
        "base_version_conflict",
    }
    if value in known:
        return value
    if value.startswith("deep_agent_preflight_failed:"):
        return "deep_agent_preflight_failed"
    if value.startswith("candidate_invalid:"):
        return "candidate_invalid"
    if value.startswith("general_workflow_invalid:"):
        return "invalid_draft"
    name = type(exc).__name__
    if name == "ForbiddenModelError":
        return "model_forbidden"
    if name == "ProviderTemporaryKeyCannotDecrypt":
        return "provider_key_unavailable"
    if name in {"ValidationError", "JSONDecodeError"}:
        return "invalid_draft"
    return "authoring_failed"


class ResourceBindingError(ValueError):
    reason_code = "resource_binding_invalid"


def bindable_file_where(*, user_id: str, is_admin: bool, table_alias: str = "f") -> tuple[str, list[Any]]:
    """The one file predicate deciding whether a library file may be bound as an
    authoring resource. Pickers filter with it so they never offer what binding rejects."""
    from app.services.visibility_policy import visibility_where_for_files

    vis_sql, vis_params = visibility_where_for_files(
        user_id=user_id,
        is_admin=is_admin,
        table_alias=table_alias,
    )
    return (
        f"{table_alias}.lifecycle_status = 'active'"
        f" AND {exclude_private_source_channels(f'{table_alias}.source_channel')}"
        f" AND {vis_sql}"
    ), vis_params


def _resolve_resources(
    conn,
    *,
    resources: list[dict[str, Any]],
    user_id: str,
    is_admin: bool,
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    bindable_sql, bindable_params = bindable_file_where(user_id=user_id, is_admin=is_admin)
    for resource in resources:
        file_id = str(resource.get("file_id") or "").strip()
        role = str(resource.get("role") or "").strip()
        if not file_id or file_id in seen:
            raise ValueError("resource_not_accessible")
        seen.add(file_id)
        row = fetch_one(
            conn,
            f"""
            SELECT f.file_id, f.original_name, f.stored_path, f.storage_backend,
                   f.storage_key, f.lifecycle_status, f.visibility_scope,
                   f.owner_user_id, d.doc_id, d.doc_title, d.index_status,
                   d.is_searchable, f.source_channel, d.doc_type
            FROM files f
            LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
            WHERE f.file_id = %s
              AND {bindable_sql}
            ORDER BY d.created_at DESC NULLS LAST
            LIMIT 1
            """,
            (file_id, *bindable_params),
        )
        name = str((row or {}).get('original_name') or resource.get('display_name') or file_id)
        if not row:
            raise ResourceBindingError(f'资料“{name}”无法绑定：文件不存在、已归档或当前账号无权访问。')
        if role == 'reference':
            from app.core.knowledge_reference_policy import is_reference_document
            if not is_reference_document(row):
                raise ResourceBindingError(f'资料“{name}”无法绑定：不是已分类的正式知识库文档，请在资料库核对来源和文档类型。')
        suffix_source = str(row.get("original_name") or row.get("storage_key") or "")
        suffix = PurePosixPath(suffix_source).suffix.lower()
        searchable = bool(row.get("is_searchable")) and row.get("index_status") == "success"
        unavailable = None
        resource_warnings = []
        if role == 'reference':
            from app.services.document_identity_extractor import load_document
            from app.services.reference_readiness_service import unavailable as assess, notice
            document = {**load_document(conn, row['doc_id']), **row}
            unavailable = assess(conn, document)
            if unavailable:
                resource_warnings.append(notice([unavailable]) + '；涉及它且缺少其他依据的判断待人工核对。')
            elif document.get('doc_type') == 'drug_label':
                from app.services.document_identity_extractor import live_sections
                sections = live_sections(conn, document)
                if not any(section['state'] == 'ready' for section in sections):
                    from app.services.material_blocks.label_catalog import REASONS
                    reasons = list(dict.fromkeys(REASONS.get(code, '标准章节原文位置未能核对')
                        for section in sections for code in section.get('reason_codes', [])))
                    detail = '：' + '；'.join(reasons) if reasons else ''
                    resource_warnings.append(f'资料“{name}”按标准章节定位不可用{detail}；仍可检索和按片段读取原文，未核对到的判断待人工核对。')
        if role == "data_source" and suffix not in {".csv", ".tsv", ".xlsx"}:
            raise ValueError("resource_not_ready")
        resolved.append({
            "file_id": file_id,
            "role": role,
            "display_name": str(row.get("original_name") or ""),
            "doc_id": row.get("doc_id"),
            "collection_id": None,
            "version_policy": "live_bound_document",
            "readable": unavailable is None,
            "unavailable": unavailable,
            "warnings": resource_warnings,
            "index_status": row.get("index_status"),
            "searchable": searchable,
        })
    return resolved


def _resolve_collections(
    conn,
    *,
    collections: list[dict[str, Any]],
    user_id: str,
    is_admin: bool,
) -> list[dict[str, Any]]:
    """Authorise picked 资料库 folders through the existing folder ACL owner.

    Visibility is decided by ``library_folder_service.list_folders`` — the same
    owner the library UI uses — and readiness by the M3 dependency resolver that
    will freeze the scope.  A folder that is not visible is refused outright; a
    visible folder that is not retrievable yet is kept with its stable reason so
    the author sees why, and the compiler blocks Apply with the same code.
    """
    from app.services.general_workflow_v2_service import workflow_v2_collection_readiness
    from app.services.library_folder_service import list_folders

    if not collections:
        return []
    visible = {
        str(folder.get("folder_id")): folder
        for folder in list_folders(conn, user_id=user_id, is_admin=is_admin)
        if folder.get("folder_id")
    }
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in collections:
        collection_id = str(entry.get("collection_id") or "").strip()
        folder = visible.get(collection_id)
        if not collection_id or folder is None:
            raise ValueError("resource_not_accessible")
        if collection_id in seen:
            continue
        seen.add(collection_id)
        readiness = workflow_v2_collection_readiness(
            conn, collection_id=collection_id, user_id=user_id, is_admin=is_admin
        )
        resolved.append({
            "collection_id": collection_id,
            "display_name": str(folder.get("folder_name") or ""),
            "editable": True,
            **readiness,
        })
    return resolved


def _runtime_model_ready(conn) -> bool:
    try:
        resolve_provider_for_task(conn, task_name="general_task", capability="chat")
        return True
    except Exception:
        return False


def generate_authoring_draft(
    conn,
    *,
    payload: GenerateAuthoringDraftRequest,
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    draft_store = store or GeneralAuthoringDraftStore()
    request = draft_store.create_request(
        user_id=user_id,
        request_id=payload.request_id,
        object_type=payload.object_type,
    )
    if request.get("state") != "generating":
        draft_id = str(request.get("draft_id") or "")
        if draft_id:
            return draft_store.get_draft(user_id=user_id, draft_id=draft_id)
        return request

    try:
        resolved_resources = _resolve_resources(
            conn,
            resources=[item.model_dump() for item in payload.resources],
            user_id=user_id,
            is_admin=is_admin,
        )
        provider = resolve_provider_for_exact_task_route(
            conn,
            task_name=GENERAL_AUTHORING_TASK,
            capability="chat",
        )
        # Share the exact route and current availability checks with sessions;
        # manual detection reports do not grant or deny permission.
        if not route_is_available(conn, provider):
            raise ValueError("route_unavailable")
        if payload.object_type == "workflow":
            from app.services.general_authoring_session_service import _run_workflow_v2_turn
            from app.services.general_workflow_v2_service import require_workflow_v2_enabled

            require_workflow_v2_enabled()
            model_payload, _summary, _trace = _run_workflow_v2_turn(
                conn, session={"session_id": payload.request_id, "object_type": "workflow",
                    "operation": "create", "workflow_format": "general_workflow_v2",
                    "resources": resolved_resources, "initial_description": payload.description},
                message=payload.description, resolved=provider, llm_client=llm_client or LLMClient(),
                user_id=user_id, is_admin=is_admin,
            )
            model_payload["workflow_format"] = "general_workflow_v2"
            llm_meta = {"model_id": provider.model_id, "provider_id": provider.provider_id,
                "model_name": provider.model_name, "config_version": provider.config_version}
        else:
            from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog, validate_catalog_selection
            from app.services.general_authoring_session_service import _refuse_unavailable_selection
            runtime_catalog = build_runtime_capability_catalog(conn, user_id=user_id, role="admin" if is_admin else "member")
            raw, llm_meta = (llm_client or LLMClient()).call_structured_exact(
                task_name=GENERAL_AUTHORING_TASK,
                context={
                    "description": payload.description,
                    "object_type": payload.object_type,
                    "runtime_capability_catalog": runtime_catalog,
                    "resources": [
                        {
                            "file_id": item["file_id"],
                            "doc_id": item.get("doc_id"),
                            "role": item["role"],
                            "display_name": item["display_name"],
                        }
                        for item in resolved_resources
                    ],
                    "runtime_context": {
                        "source_kind": "sandbox",
                        "source_id": f"general_authoring:{payload.request_id}",
                        "user_id": user_id,
                    },
                },
                output_model=GeneralAuthoringModelDraft,
                resolved=provider,
                deterministic=True,
            )
            if isinstance(raw, dict):
                _refuse_unavailable_selection(raw, runtime_catalog)
            model_draft = GeneralAuthoringModelDraft.model_validate(raw)
            if model_draft.object_type != payload.object_type:
                raise ValueError("invalid_draft")
            if model_draft.turn_type != "draft":
                raise AuthoringReply(model_draft.turn_type, model_draft.assistant_text.strip())
            model_payload = model_draft.model_dump(by_alias=True, exclude={"turn_type", "assistant_text", "open_questions"})
            if model_draft.open_questions:
                model_payload["open_questions"] = [q.strip() for q in model_draft.open_questions]
            _refuse_unavailable_selection(model_payload, runtime_catalog)
            if validate_catalog_selection(model_payload, runtime_catalog):
                raise ValueError("invalid_draft")
            if payload.object_type == "skill":
                skill_spec = dict(model_payload.get("skill_spec") or {})
                if (
                    skill_spec.get("runtime_mode") == "default"
                    and any(item.get("role") == "reference" for item in resolved_resources)
                    and not isinstance(skill_spec.get("knowledge_policy"), dict)
                ):
                    raise ValueError("invalid_draft")
        draft_id = f"gad_{uuid.uuid4().hex}"
        draft = {
            **model_payload,
            "draft_id": draft_id,
            "request_id": payload.request_id,
            "resources": resolved_resources,
            "runtime_model_ready": _runtime_model_ready(conn),
            "authoring_model": {
                key: llm_meta.get(key)
                for key in ("model_id", "model_alias", "model_name", "provider_id", "config_version", "prompt_hash")
            },
            "generation_meta": {
                "model_id": llm_meta.get("model_id"),
                "config_version": llm_meta.get("config_version"),
            },
            "environment_defaults": {
                str(item.get("name") or ""): str(item.get("default") or "")
                for item in (model_payload.get("environment_requirements") or [])
                if isinstance(item, dict) and item.get("default") is not None
            },
        }
        from app.services.general_authoring_session_service import candidate_validation_warnings

        draft["validation"] = {
            "status": "pass" if draft["runtime_model_ready"] else "blocked",
            "issues": [] if draft["runtime_model_ready"] else ["runtime_route_unavailable"],
            "warnings": candidate_validation_warnings(draft, session={}),
        }
        return draft_store.complete_request(
            user_id=user_id,
            request_id=payload.request_id,
            draft=draft,
        )
    except AuthoringReply as reply:
        return draft_store.fail_request(
            user_id=user_id, request_id=payload.request_id,
            reason_code="needs_clarification" if reply.turn_type == "ask" else "unsupported_request",
            assistant_text=reply.text, turn_type=reply.turn_type,
        )
    except DraftConflict:
        # A concurrent cancel won the CAS after the remote model returned.  Its
        # result must never be persisted as a usable draft.
        raise ValueError("request_cancelled")
    except Exception as exc:
        reason = _reason_code(exc)
        try:
            draft_store.fail_request(
                user_id=user_id,
                request_id=payload.request_id,
                reason_code=reason,
            )
        except Exception:  # noqa: BLE001 - preserve the original failure
            pass
        raise


def update_authoring_draft(
    conn,
    *,
    draft_id: str,
    payload: UpdateAuthoringDraftRequest,
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    draft_store = store or GeneralAuthoringDraftStore()
    current = draft_store.get_draft(user_id=user_id, draft_id=draft_id)
    if current.get("object_type") == "workflow":
        from app.services.general_authoring_session_service import candidate_workflow_format, LEGACY_WORKFLOW_MESSAGE
        if candidate_workflow_format(current) != "general_workflow_v2":
            raise ValueError("workflow_v1_authoring_unsupported: " + LEGACY_WORKFLOW_MESSAGE)
    patch: dict[str, Any] = {}
    if payload.display_name is not None:
        patch["display_name"] = payload.display_name.strip()
    if payload.description is not None:
        patch["description"] = payload.description.strip()
    if payload.resources is not None:
        patch["resources"] = _resolve_resources(
            conn,
            resources=[item.model_dump() for item in payload.resources],
            user_id=user_id,
            is_admin=is_admin,
        )
    if payload.environment_defaults is not None:
        draft = (store or GeneralAuthoringDraftStore()).get_draft(
            user_id=user_id,
            draft_id=draft_id,
        )
        declared = {
            str(item.get("name") or "")
            for item in (draft.get("environment_requirements") or [])
            if isinstance(item, dict)
        }
        normalized: dict[str, str] = {}
        for key, value in payload.environment_defaults.items():
            name = str(key or "").strip()
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", name):
                raise ValueError("invalid_environment_default_name")
            if name not in declared or any(marker in name for marker in ("SECRET", "TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY")):
                raise ValueError("invalid_environment_default_name")
            text = str(value or "")
            normalized[name] = text
        patch["environment_defaults"] = normalized
    if not patch:
        raise ValueError("empty_draft_update")
    return (store or GeneralAuthoringDraftStore()).update_draft(
        user_id=user_id,
        draft_id=draft_id,
        revision=payload.revision,
        patch=patch,
    )


def _stable_skill_code(draft_id: str) -> str:
    return f"ga_{hashlib.sha256(draft_id.encode('utf-8')).hexdigest()[:24]}"


def _find_existing_apply(conn, *, draft_id: str, user_id: str) -> dict[str, str] | None:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, sv.skill_version_id, sv.authoring_meta_json
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_code = %s
          AND COALESCE(s.owner_user_id, s.updated_by) = %s
        ORDER BY sv.created_at ASC
        LIMIT 1
        """,
        (_stable_skill_code(draft_id), user_id),
    )
    if not row:
        return None
    meta = loads_json(row.get("authoring_meta_json"), {})
    if not isinstance(meta, dict) or meta.get("general_authoring_draft_id") != draft_id:
        raise ValueError("authoring_idempotency_conflict")
    return {"skill_id": str(row["skill_id"]), "version_id": str(row["skill_version_id"])}


def _find_existing_revise_apply(
    conn, *, draft_id: str, skill_id: str, user_id: str, is_admin: bool = False
) -> dict[str, str] | None:
    """The Version an interrupted *revise* Apply already committed, if any.

    A revise never creates a Skill, so the create-side stable ``skill_code`` can
    never find it.  Without this, an Apply that committed the Version and then
    lost the Redis ``finish`` would create a second Version on replay.  The
    Version's own ``authoring_meta`` already records the session that produced
    it, so the exact row is identifiable without a new table or a new column.

    The owner predicate mirrors ``project_baseline_snapshot``: an admin may
    revise a Skill they do not own, so keying the replay lookup on ownership
    alone would make every admin retry create a second Version.  A plain member
    still only ever sees their own Skill, and the exact session id is what
    actually identifies the row either way.
    """
    if not draft_id or not skill_id:
        return None
    owner_clause = "" if is_admin else "\n          AND COALESCE(s.owner_user_id, s.updated_by) = %s"
    params: tuple[Any, ...] = (skill_id,) if is_admin else (skill_id, user_id)
    rows = fetch_all(
        conn,
        f"""
        SELECT sv.skill_id, sv.skill_version_id, sv.authoring_meta_json
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s{owner_clause}
        ORDER BY sv.created_at ASC, sv.skill_version_id ASC
        """,
        params,
    )
    for row in rows or []:
        meta = loads_json(row.get("authoring_meta_json"), {})
        if not isinstance(meta, dict):
            continue
        if meta.get("general_authoring_session_id") != draft_id:
            continue
        return {"skill_id": str(row["skill_id"]), "version_id": str(row["skill_version_id"])}
    return None


def _input_schema(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        result = {
            "source": "prompt_editor",
            "fields": list(value.get("fields") or []),
        }
        if value.get("table_columns"):
            result["table_columns"] = list(value["table_columns"])
        return result
    return {"source": "prompt_editor", "fields": list(value or [])}


def _draft_input_schema(draft):
    from app.services.workspace_material_binding import provider

    schema = _input_schema((draft.get('skill_spec') or {}).get('input_schema') or {})
    declared = (draft.get('form_source') or {}).get('workspace_material')
    if claimed := provider(None, saved_declaration=declared):
        return claimed[0].version_input_schema(schema, declared)
    return schema


def _output_schema(spec: dict[str, Any]) -> dict[str, Any]:
    from app.services.patient_record_result_contract import normalize_result_contract

    raw = spec.get("output_schema") if isinstance(spec.get("output_schema"), dict) else {}
    schema = {
        "source": "prompt_editor",
        "fields": list(raw.get("fields") or []),
        "model_config": dict(raw.get("model_config") or {}),
        "result_contract": dict(raw.get("result_contract") or {}),
    }
    if raw.get("batch_report") is not None:
        from app.schemas.author_shape import BatchReportRequirement
        schema["batch_report"] = BatchReportRequirement.model_validate(raw["batch_report"]).model_dump()
    if raw.get("author_shape") is not None:
        from app.schemas.author_shape import AuthorShape
        schema["author_shape"] = AuthorShape.model_validate(raw["author_shape"]).model_dump()
    from app.services.authoring_workspace_table import POLICY_KEY, InputPolicy
    if raw.get(POLICY_KEY) is not None:
        schema[POLICY_KEY] = InputPolicy.model_validate(raw[POLICY_KEY]).model_dump(mode='json', exclude_none=True)
    if raw.get('decision_rules') is not None:
        from app.services.decision_rules_lifecycle import declaration
        schema['decision_rules'] = declaration({'output_schema': raw})
    normalize_result_contract(spec.get("input_schema"), schema)
    from app.services.result_display import normalize_display
    normalize_display(schema["result_contract"])
    return schema


def _environment_requirements_for_meta(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """Persist only non-sensitive declarations; secret-shaped values fail closed."""
    from app.schemas.general_authoring import EnvironmentRequirement

    persisted: list[dict[str, Any]] = []
    for item in draft.get("environment_requirements") or []:
        if not isinstance(item, dict):
            continue
        # Re-validate at the write boundary: a candidate could have been produced
        # before the current rules, and nothing secret may reach a Version row.
        parsed = EnvironmentRequirement.model_validate(item)
        persisted.append(parsed.model_dump())
    return persisted


def _authoring_meta(draft: dict[str, Any]) -> dict[str, Any]:
    from app.services.skill_brief import document_table_choices
    model = draft.get("authoring_model") if isinstance(draft.get("authoring_model"), dict) else {}
    document_intent = {'draft_id':draft['draft_id']+'_sections'}
    if document_table_choices((draft.get('brief') or {}).get('choices',{})):
        from app.services.document_section_organize import declared_columns
        try:
            document_intent['columns']=declared_columns({'authoring_meta_json':dumps_json({'brief':draft.get('brief')})})
        except ValueError:
            pass  # An unspecified list is a launch-time gap, never guessed columns.
    return {
        **({"bundle_assets": draft["bundle_assets"]} if draft.get("bundle_assets") else {}),
        **({"brief": draft["brief"], "coverage": draft.get("coverage")} if draft.get("brief") else {}),
        **({"table_batch_intent": {"draft_id": draft['draft_id'] + '_table'}}
           if (draft.get('brief') or {}).get('choices', {}).get('object') == 'table'
           and draft.get('object_type') == 'skill' else {}),
        **({'document_batch_intent': document_intent}
           if draft.get('object_type')=='skill' and document_table_choices((draft.get('brief') or {}).get('choices',{})) else {}),
        **({'document_batch_intent': {**document_intent, 'columns': draft['form_source']['declared_columns']}}
           if (draft.get('form_source') or {}).get('processing') == 'document' else {}),
        **({'form_source': draft['form_source']} if draft.get('form_source') else {}),
        **({'workflow_cards': draft['form_source']['workflow_cards']}
           if (draft.get('form_source') or {}).get('mode') == 'workflow' and not draft['form_source'].get('batch_form') else {}),
        **({'table_batch_intent': {'draft_id': draft['draft_id'] + '_table'}}
           if (draft.get('form_source') or {}).get('processing') == 'table' else {}),
        "schema_version": GENERAL_AUTHORING_SCHEMA,
        "general_authoring_draft_id": draft["draft_id"],
        "general_authoring_session_id": draft.get("general_authoring_session_id"),
        "request_id": draft["request_id"],
        "model_id": model.get("model_id"),
        "model_alias": model.get("model_alias"),
        "provider_id": model.get("provider_id"),
        "config_version": model.get("config_version"),
        "prompt_hash": model.get("prompt_hash"),
        "environment_requirements": _environment_requirements_for_meta(draft),
        "evidence_required": (draft.get("skill_spec") or {}).get("evidence_required", False),
    }


def _create_skill_record(conn, *, draft: dict[str, Any], user_id: str, skill_kind: str) -> str:
    from app.services.skill_service import create_skill

    return create_skill(conn, {
        "skill_name": draft["display_name"],
        "skill_code": _stable_skill_code(str(draft["draft_id"])),
        "skill_category": "general",
        "applicable_review_type": "general_task",
        "execution_profile": "general_flexible",
        "skill_scope": "general",
        "capability_type": "general_prompt",
        "skill_kind": skill_kind,
        "domain_engine": "general",
        "capability_family": "general_authoring",
        "updated_by": user_id,
        "owner_user_id": user_id,
        "visibility_scope": "user",
    })


def _bind_resources(conn, *, skill_id: str, draft: dict[str, Any], user_id: str, is_admin: bool) -> None:
    from app.services.file_binding_service import create_file_binding

    for resource in draft.get("resources") or []:
        file_id = str(resource.get("file_id") or "")
        role = str(resource.get("role") or "")
        if role in {"reference", "sample"}:
            try:
                create_file_binding(conn, skill_id=skill_id, file_id=file_id,
                                    user_id=user_id, is_admin=is_admin, binding_role=role,
                                    allow_unready_reference=(role == 'reference'))
            except ValueError as exc:
                if not str(exc).startswith('already_bound:'):
                    raise
                stored = fetch_one(conn, "SELECT * FROM skill_kb_bindings WHERE skill_id=%s AND doc_id=%s",
                                   (skill_id, resource.get('doc_id')))
                if not stored or not stored.get('enabled') or (stored.get('binding_role') or 'reference') != role:
                    raise ResourceBindingError(f'资料“{resource.get("display_name") or file_id}”已有绑定被禁用或角色不同，请核对后重试。') from exc
            continue
        if role != "data_source":
            raise ValueError("invalid_resource_role")
        from app.services.general_task_service import _resolve_runtime_files

        file_row = _resolve_runtime_files(conn, [file_id], user_id, is_admin=is_admin)[0]
        original_name = str(file_row.get("original_name") or file_id)
        suffix = PurePosixPath(original_name).suffix.lower()
        if suffix in {".csv", ".tsv"}:
            from app.services.data_table_service import import_csv_as_table

            imported = import_csv_as_table(
                conn,
                skill_id,
                file_id,
                file_row,
                original_name,
                owner_user_id=user_id,
            )
        elif suffix == ".xlsx":
            from app.services.data_table_service import import_excel_as_table

            imported = import_excel_as_table(
                conn,
                skill_id,
                file_id,
                file_row,
                original_name,
                owner_user_id=user_id,
            )
        else:
            raise ValueError("resource_not_ready")
        if not imported:
            raise ValueError("resource_not_ready")


def _draft_external_operations(draft: dict[str, Any]) -> list[dict[str, str]]:
    """The managed binding this draft carries, normalized to ids only.

    Validity is not decided here: `create_skill_version` (and, for the package
    path, `set_version_external_operations`) re-resolves every id against the
    live connection owner and re-derives runtime eligibility, so a stale or
    forged entry fails there rather than being written.
    """

    from app.services.general_authoring_session_service import candidate_external_operations

    return candidate_external_operations(draft)


def _apply_default_skill(conn, *, draft: dict[str, Any], user_id: str, is_admin: bool) -> dict[str, str]:
    from app.services.authoring_writing import require_writing_declaration
    require_writing_declaration(draft.get('skill_spec') or {})
    from app.services.skill_service import create_skill_version

    spec = dict(draft.get("skill_spec") or {})
    skill_id = _create_skill_record(conn, draft=draft, user_id=user_id, skill_kind="prompt")
    version_id = create_skill_version(
        conn,
        skill_id,
        {
            "version_label": "authoring-draft-v1",
            "clinical_intent": draft.get("description"),
            "logic_notes": spec.get("prompt_template"),
            "input_schema": _input_schema(spec.get("input_schema") or {}),
            "output_schema": _output_schema(spec),
            # The one write path for a managed binding: `create_skill_version`
            # re-resolves every operation and re-derives runtime eligibility
            # before it stores this, so nothing here is taken on trust.
            "skill_config": _draft_skill_config(draft),
            "authoring_meta": _authoring_meta(draft),
            "runtime_mode": "default",
            "runtime_adapter": "prompt",
            "rule_templates": [],
            "risk_mapping_rules": [],
        },
        caller_is_admin=is_admin,
        caller_user_id=user_id,
    )
    _bind_resources(conn, skill_id=skill_id, draft=draft, user_id=user_id, is_admin=is_admin)
    return {"skill_id": skill_id, "version_id": version_id}


def _validate_bundle_files(bundle_files: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    total = 0
    for item in bundle_files:
        raw_path = str(item.get("path") or "").replace("\\", "/").strip()
        path = PurePosixPath(raw_path)
        if not raw_path or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
            raise ValueError("invalid_bundle_path")
        lowered = {part.lower() for part in path.parts}
        if lowered & _FORBIDDEN_PACKAGE_PARTS or any(part.startswith(".env") for part in lowered):
            raise ValueError("forbidden_bundle_file")
        normalized = str(path)
        if normalized in seen or normalized.lower() == "skill.md":
            raise ValueError("duplicate_bundle_path")
        seen.add(normalized)
        size = len(str(item.get("content") or "").encode("utf-8"))
        if size > 262_144:
            raise ValueError("bundle_file_too_large")
        total += size
    if len(bundle_files) > 32 or total > 1_048_576:
        raise ValueError("bundle_too_large")


def _draft_skill_config(draft):
    spec = draft.get("skill_spec") or {}
    from app.services.material_blocks.templates import normalize_material_config
    from app.services.per_check_packet_contract import CONTENT_FIELDS
    from app.services.authoring_writing import WRITING_FIELDS
    config = {k:spec[k] for k in ("template", "material_plan", "evidence_requirements", "conclusion_terms", "conclusion_format") if spec.get(k)}
    config.update({k:spec[k] for k in CONTENT_FIELDS if k in spec})
    config.update({k:spec[k] for k in WRITING_FIELDS if k in spec})
    contract = (spec.get('output_schema') or {}).get('result_contract') or {}
    # The marker follows its contract; a revision that removed the contract leaves no stale marker.
    if contract.get('schema_version') == 'check_runner/v1' or contract.get('kind') == 'check_runner_report':
        from app.services.check_runner.contract import declaration
        config['check_runner'] = spec.get('check_runner')
        declaration(dict(spec, skill_config=config))
    if contract.get('schema_version') == 'check_items/v1':
        from app.services.check_items_contract import validate_declaration, TABLE_MARKER, MARKER, PER_OBJECT_MARKER
        validate_declaration(contract)
        config['table_review_contract' if contract['kind']=='table_review_report' else 'record_reading_contract'] = (
            TABLE_MARKER if contract['kind']=='table_review_report' else PER_OBJECT_MARKER if spec.get('object_scope') else MARKER)
    config["external_operations"] = _draft_external_operations(draft)
    normalized = normalize_material_config(config, _input_schema(spec.get("input_schema")),
        runtime_mode=spec.get("runtime_mode"), execution_protocol=spec.get("execution_protocol") or "")
    from app.services.material_blocks.record_writing import declaration as writing_declaration
    if writing_declaration(dict(spec, skill_config=normalized), complete=True) is not None:
        # Match the existing version writer before freezing the package manifest.
        from app.services.skill_config_service import normalize_skill_config
        normalized = normalize_skill_config('general', normalized, strict=True)
    return normalized


def _normalized_draft_tools(spec):
    from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
    return normalize_runtime_declarations(input_schema=_input_schema(spec.get("input_schema")),
        output_schema=_output_schema(spec), runtime_mode=spec.get("runtime_mode"),
        execution_protocol=spec.get("execution_protocol") or "", tools=spec.get("tool_runtime_tools") or [],
        evidence_required=spec.get("evidence_required", False),
        template=spec.get("template"), material_plan=spec.get("material_plan"),
        skill_config=_draft_skill_config(dict(skill_spec=spec)), external_operations=spec.get('external_operations'),
        logic_notes=spec.get('system_prompt'), bundle_files=spec.get('bundle_files', []))


def _apply_deep_agent_skill(conn, *, draft: dict[str, Any], user_id: str, is_admin: bool) -> dict[str, str]:
    from app.services.authoring_writing import require_writing_declaration
    require_writing_declaration(draft.get('skill_spec') or {})
    if _authoring_meta(draft).get('document_batch_intent'):
        from app.services.document_section_organize import require_legacy_creation_slot
        require_legacy_creation_slot(conn, draft, user_id=user_id)
    if (draft.get('form_source') or {}).get('runtime_bridge'):
        # v2 declarations reference frozen bundle originals. Stage the package
        # before calling the same version writer used by revisions, so its
        # source validator sees the actual directory at the write boundary.
        skill_id = _create_skill_record(conn, draft=draft, user_id=user_id, skill_kind='package')
        result = _revise_deep_agent_skill(conn, draft=draft, base={'skill_id': skill_id}, user_id=user_id, is_admin=is_admin)
        _bind_resources(conn, skill_id=skill_id, draft=draft, user_id=user_id, is_admin=is_admin)
        return result
    from app.services.local_skill_package_service import (
        import_local_skill_package,
        materialize_local_skill_package,
    )
    from app.services.skill_service import _run_deep_agent_preflight

    spec = dict(draft.get("skill_spec") or {})
    uploads, composed = _deep_agent_package_uploads(draft)
    package_id: str | None = None
    try:
        imported = import_local_skill_package(conn, owner_user_id=user_id, files=uploads)
        package_id = str(imported["package_id"])
        if composed:
            _verify_staged_bundle(conn, package_id, composed)
            draft["bundle_assets"] = composed.summary()
        result = materialize_local_skill_package(
            conn,
            package_id=package_id,
            owner_user_id=user_id,
            is_admin=is_admin,
            creation_overrides={
                "skill_code": _stable_skill_code(str(draft["draft_id"])),
                "skill_name": draft["display_name"],
                "clinical_intent": draft.get("description"),
                "runtime_mode": "deep_agent",
                "execution_protocol": spec.get("execution_protocol") or "code_block_v1",
                "agent_policy": _new_deep_agent_policy(spec),
                "input_schema": _draft_input_schema(draft),
                "output_schema": _output_schema(spec),
                "authoring_meta": _authoring_meta(draft),
                "tool_runtime_tools": spec.get("tool_runtime_tools") or [],
                "skill_config": _draft_skill_config(draft),
            },
        )
        skill_id = str(result["skill_id"])
        version_id = str(result["version_id"])
        execute(
            conn,
            """
            UPDATE skill_versions
            SET input_schema_json = %s,
                output_schema_json = %s,
                authoring_meta_json = %s,
                tool_runtime_tools_json = %s,
                clinical_intent = %s,
                agent_policy_json = %s,
                is_published = 0
            WHERE skill_id = %s AND skill_version_id = %s
            """,
            (
                dumps_json(_draft_input_schema(draft)),
                dumps_json(_output_schema(spec)),
                dumps_json(_authoring_meta(draft)),
                dumps_json(_normalized_draft_tools(spec)),
                draft.get("description"),
                dumps_json(_new_deep_agent_policy(spec)),
                skill_id,
                version_id,
            ),
        )
        if draft.get('form_source'):
            execute(conn, 'UPDATE skill_versions SET logic_notes=%s WHERE skill_version_id=%s',
                    (spec['system_prompt'], version_id))
        _bind_resources(conn, skill_id=skill_id, draft=draft, user_id=user_id, is_admin=is_admin)
        # The package importer refuses to carry a binding — a third-party package
        # must never self-authorize — so the author's own choice is written here,
        # through the same gate `create_skill_version` applies.
        bindings = _draft_external_operations(draft)
        if bindings:
            from app.services.skill_service import set_version_external_operations

            set_version_external_operations(
                conn, skill_id=skill_id, version_id=version_id, bindings=bindings
            )
        version = fetch_one(
            conn,
            """
            SELECT *
            FROM skill_versions
            WHERE skill_id = %s AND skill_version_id = %s
            """,
            (skill_id, version_id),
        )
        status, error_text = _run_deep_agent_preflight(conn, version_id, dict(version or {}))
        if status != "ready":
            raise ValueError(f"deep_agent_preflight_failed:{error_text or 'unknown'}")
        if draft.get("bundle_asset_state"):
            from app.services.authoring_bundle_asset_service import _load_baseline, restore_bundle
            _load_baseline(restore_bundle(draft["bundle_asset_state"]))
            from app.services.authoring_bundle_asset_service import verify_upload_sources
            verify_upload_sources(conn, draft["bundle_asset_state"], user_id=user_id, is_admin=is_admin)
        return {"skill_id": skill_id, "version_id": version_id, **({"_package_id": package_id} if draft.get("bundle_asset_state") else {})}
    except Exception:
        if package_id:
            package_root = get_settings().uploads_dir / "skill_packages" / package_id
            try:
                shutil.rmtree(package_root)
            except FileNotFoundError:
                pass
            except Exception as cleanup_exc:  # noqa: BLE001
                logger.warning(
                    "authoring package cleanup failed",
                    extra={"event": "general_authoring_cleanup_failed", "package_id": package_id, "error_kind": type(cleanup_exc).__name__},
                )
        raise


def _session_draft_payload(session: dict[str, Any]) -> dict[str, Any]:
    """Adapt a session snapshot to the shape the existing Apply helpers expect."""
    snapshot = session.get("current_valid_snapshot") or {}
    provenance = session.get("authoring_model_provenance") if isinstance(
        session.get("authoring_model_provenance"), dict
    ) else {}
    return {
        "draft_id": str(session.get("session_id") or ""),
        "request_id": str(session.get("request_id") or ""),
        "display_name": str(snapshot.get("display_name") or ""),
        "description": str(snapshot.get("description") or ""),
        "skill_spec": snapshot.get("skill_spec"),
        "workflow_spec": snapshot.get("workflow_spec"),
        "environment_requirements": snapshot.get("environment_requirements") or [],
        "resources": (
            session.get("resources") or []
            if session.get('brief') and session.get('operation', 'create') == 'create'
            else snapshot.get("resources")
            if isinstance(snapshot.get("resources"), list)
            else session.get("resources") or []
        ),
        "object_type": str(session.get("object_type") or ""),
        "workflow_format": str(session.get("workflow_format") or ""),
        "authoring_model": {
            "model_id": provenance.get("model_id"),
            "provider_id": provenance.get("provider_id"),
            "config_version": provenance.get("config_version"),
            "model_alias": None,
            "prompt_hash": None,
        },
        "general_authoring_session_id": str(session.get("session_id") or ""),
        **({'form_source': session['form_source']} if session.get('form_source') else {}),
        **({"bundle_asset_state": session["bundle_asset_state"]} if session.get("bundle_asset_state") else {}),
        **({"brief": session["brief"], "coverage": session.get("coverage")} if session.get("brief") else {}),
    }


def _editor_contract(
    object_type: str,
    skill_id: str,
    version_id: str = "",
    workflow_format: str = "",
    *,
    is_admin: bool,
) -> dict[str, str]:
    """Return the exact editor and an URL the current role may open."""
    from urllib.parse import quote

    encoded_skill_id = quote(str(skill_id), safe="")
    encoded_version_id = quote(str(version_id), safe="")
    if object_type == "workflow":
        raw_format = str(workflow_format or "general_workflow_v2")
        if raw_format != "general_workflow_v2":
            raise ValueError("workflow_v1_authoring_unsupported: 该流程为旧格式，创作助手不再支持修改，请新建")
        encoded_format = quote(raw_format, safe="")
        suffix = f"&version_id={encoded_version_id}" if encoded_version_id else ""
        return {
            "editor_kind": "workflow_v2",
            "editor_url": (
                f"/skill-studio/flow/{encoded_skill_id}?format={encoded_format}"
                f"&from=general_authoring{suffix}"
            ),
        }

    query = f"skill_id={encoded_skill_id}&version_id={encoded_version_id}"
    return {"editor_kind": "form", "editor_url": f"/skill-studio/create?{query}"}


def _editor_url(object_type: str, skill_id: str, version_id: str = "", workflow_format: str = "") -> str:
    """Deep-link to the *exact* Version this Apply created.

    Both editors default to the published row when no version is requested, so
    revising a published object would otherwise land on - and Preview - the old
    version instead of the new unpublished one.  The format is carried too: a V2
    graph must not open in the V1 canvas.
    """
    return _editor_contract(
        object_type,
        skill_id,
        version_id,
        workflow_format,
        is_admin=True,
    )["editor_url"]


# -- general_workflow_v2 apply owner ---------------------------------------


def _v2_workflow_definition(draft: dict[str, Any]) -> dict[str, Any]:
    spec = draft.get("workflow_spec") if isinstance(draft.get("workflow_spec"), dict) else {}
    definition = deepcopy(spec.get("workflow_definition") or {})
    # A candidate never carries a frozen manifest; freezing happens here, from
    # the graph's own config, against live rows.
    definition["frozen_dependencies"] = None
    return definition


def _v2_version_payload(draft: dict[str, Any], *, label: str, frozen: dict[str, Any], conn=None) -> dict[str, Any]:
    """V2 keeps its whole contract in the graph.

    The start step owns the run form and the output step owns the returned
    fields, so nothing is invented here either: both schemas are *projected*
    from the compiled graph that is about to be stored. Leaving them empty is
    what made a published V2 fall back to the generic run form, because the run
    page could not see the inputs the start step declares.
    """
    from app.services.general_workflow_v2_service import project_workflow_v2_io_schema

    if (draft.get('workflow_spec') or {}).get('batch_report') is not None:
        from app.services.user_table_review import qualified_definition
        from app.services.batch_check_service import fixed_batch_child
        if not qualified_definition(frozen) and (conn is None or not fixed_batch_child(conn, frozen)):
            raise ValueError('batch_flow_fixed_wrapper_required')
    projected = project_workflow_v2_io_schema(frozen)
    return {
        "version_label": label,
        "clinical_intent": draft.get("description"),
        "logic_notes": draft.get("description"),
        "input_schema": projected["input_schema"],
        "output_schema": {**projected["output_schema"], **{key: deepcopy(draft["workflow_spec"][key])
            for key in ("batch_report", "table_input_policy") if (draft.get("workflow_spec") or {}).get(key) is not None}},
        "skill_config": {k: v for k, v in (draft.get("workflow_spec") or {}).items()
                         if k in ("evidence_requirements", "conclusion_terms", "conclusion_format") and v},
        "authoring_meta": _authoring_meta(draft),
        "runtime_mode": "workflow",
        "runtime_adapter": "workflow",
        "workflow_definition": frozen,
        "rule_templates": [],
        "risk_mapping_rules": [],
    }


def _freeze_v2_definition(
    conn,
    *,
    parent_skill: dict[str, Any],
    definition: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version

    status, messages, frozen = compile_workflow_v2_for_version(
        conn,
        parent_skill=parent_skill,
        workflow_definition=definition,
        user_id=user_id,
        is_admin=is_admin,
        freeze_dependencies=True,
    )
    if status == "error":
        raise ValueError(
            "general_workflow_v2_invalid: "
            + "; ".join(str(item.get("code")) for item in (messages or []))
        )
    return frozen


def apply_general_workflow_v2_draft(
    conn,
    *,
    draft: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, str]:
    """Create one new Skill plus one unpublished ``general_workflow_v2`` Version."""
    from app.core.database import dumps_json, execute
    from app.services.skill_service import create_skill_version

    skill_id = _create_skill_record(conn, draft=draft, user_id=user_id, skill_kind="workflow")
    _bind_resources(conn, skill_id=skill_id, draft=draft, user_id=user_id, is_admin=is_admin)
    parent_skill = {"skill_id": skill_id, "visibility_scope": "user", "owner_user_id": user_id}
    frozen = _freeze_v2_definition(
        conn,
        parent_skill=parent_skill,
        definition=_v2_workflow_definition(draft),
        user_id=user_id,
        is_admin=is_admin,
    )
    version_id = create_skill_version(
        conn,
        skill_id,
        _v2_version_payload(draft, label="authoring-draft-v1", frozen=frozen, conn=conn),
        caller_is_admin=is_admin,
        caller_user_id=user_id,
    )
    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = %s,
            validation_result = 'pass',
            validation_messages_json = '[]',
            is_published = 0
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (dumps_json(frozen), skill_id, version_id),
    )
    return {"skill_id": skill_id, "version_id": version_id}


def create_personal_workflow_v2_draft(
    conn,
    *,
    workflow_definition: dict[str, Any],
    display_name: str,
    description: str,
    user_id: str,
    is_admin: bool,
    source_receipt_id: str,
) -> dict[str, str]:
    """One write boundary for an imported, unpublished personal Workflow V2."""
    if not isinstance(workflow_definition, dict) or workflow_definition.get("format") != "general_workflow_v2":
        raise ValueError("unsupported workflow package format")
    receipt = str(source_receipt_id or "").strip()
    if not receipt:
        raise ValueError("workflow import source receipt is required")
    draft = {
        "draft_id": f"workflow-import:{receipt}",
        "request_id": f"workflow-import:{receipt}",
        "display_name": str(display_name or "Imported Workflow").strip() or "Imported Workflow",
        "description": str(description or "").strip(),
        "workflow_spec": {
            "format": "general_workflow_v2",
            "workflow_definition": deepcopy(workflow_definition),
        },
        "resources": [],
        "environment_requirements": [],
        "authoring_model": {},
        "general_authoring_session_id": None,
    }
    return apply_general_workflow_v2_draft(
        conn,
        draft=draft,
        user_id=user_id,
        is_admin=is_admin,
    )


def revise_general_workflow_v2_version(
    conn,
    *,
    draft: dict[str, Any],
    base: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, str]:
    """Create a new unpublished V2 Version of an existing Workflow Skill.

    No second Skill, no resource-binding write and no baseline UPDATE: the
    published Version's row, its publish state and its compiled DSL are left
    exactly as they were.
    """
    from app.core.database import dumps_json, execute, fetch_one
    from app.services.skill_service import create_skill_version

    skill_id = str(base.get("skill_id") or "")
    skill_row = fetch_one(
        conn,
        "SELECT skill_id, visibility_scope, owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not skill_row:
        raise ValueError("base_version_conflict")
    frozen = _freeze_v2_definition(
        conn,
        parent_skill=dict(skill_row),
        definition=_v2_workflow_definition(draft),
        user_id=user_id,
        is_admin=is_admin,
    )
    version_id = create_skill_version(
        conn,
        skill_id,
        _v2_version_payload(draft, label="authoring-revise", frozen=frozen, conn=conn),
        caller_is_admin=is_admin,
        caller_user_id=user_id,
    )
    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = %s,
            validation_result = 'pass',
            validation_messages_json = '[]',
            is_published = 0
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (dumps_json(frozen), skill_id, version_id),
    )
    return {"skill_id": skill_id, "version_id": version_id}


def _stage_deep_agent_package(
    conn,
    *,
    draft: dict[str, Any],
    user_id: str,
    declarations: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Stage a fresh, version-owned package/bundle directory.

    Deliberately does NOT call ``materialize_local_skill_package``: materialize
    always creates a *new* Skill, which would violate the revise contract.  The
    staged directory is new, so the baseline version's bundle is never touched.
    """
    from app.services.local_skill_package_service import import_local_skill_package

    uploads, composed = _deep_agent_package_uploads(draft, declarations=declarations)
    imported = import_local_skill_package(conn, owner_user_id=user_id, files=uploads)
    package_id = str(imported["package_id"])
    try:
        bundle_root = _verify_staged_bundle(conn, package_id, composed)
        if composed:
            draft['_staged_package_id'] = package_id
            draft['bundle_assets'] = composed.summary()
        return package_id, bundle_root
    except Exception:
        _cleanup_authoring_package(package_id)
        raise


def _cleanup_authoring_package(package_id):
    shutil.rmtree(get_settings().uploads_dir / 'skill_packages' / package_id, ignore_errors=True)


def _verify_staged_bundle(conn, package_id, composed):
    from pathlib import Path
    from app.services.authoring_bundle_asset_service import verify_readback
    row = fetch_one(conn, 'SELECT bundle_root_path FROM skill_packages WHERE package_id = %s', (package_id,))
    root = str((row or {}).get('bundle_root_path') or '').strip()
    if not root:
        raise ValueError('invalid_draft')
    if composed:
        verify_readback(Path(root), composed)
    return root


def _deep_agent_package_uploads(draft, *, declarations=None):
    """Unique package entry for create/stage; form serialization stays byte exact.

    A form edit that keeps the baseline runtime passes the baseline's own
    declarations and writes its prompt (original frontmatter + edited body) as is.
    """
    from app.services.local_skill_package_service import LocalPackageUpload
    from app.services.authoring_bundle_asset_service import compose_bundle, restore_bundle, restore_operations, empty_bundle
    from app.services.authoring_writing import has_writing_data
    import yaml
    spec = dict(draft.get('skill_spec') or {})
    text_files = [dict(f) for f in spec.get('bundle_files') or []]
    _validate_bundle_files(text_files)
    header = dict(name=draft['display_name'], execution_profile='general_flexible', runtime_mode='deep_agent',
                  execution_protocol=spec.get('execution_protocol') or 'code_block_v1')
    skill_md = '---\n' + yaml.safe_dump(header, allow_unicode=True, sort_keys=False) + '---\n\n' + str(spec.get('system_prompt') or '').strip() + '\n'
    preserved = (draft.get('form_source') or {}).get('preserved_runtime')
    if preserved:
        from app.services.decision_rules_lifecycle import with_rule_declaration
        declarations = _with_author_shape(with_rule_declaration(declarations or {}, spec.get('output_schema'),
                                                                spec.get('input_schema')), spec.get('output_schema'))
        skill_md = str(spec.get('system_prompt' if spec.get('runtime_mode') == 'deep_agent' else 'prompt_template') or '')
    elif draft.get('form_source'):
        from app.services.authoring_form_assembler import serialize_form_skill_md
        skill_md = serialize_form_skill_md(draft['display_name'], spec['system_prompt'])
    composed = None
    if draft.get('bundle_asset_state') or has_writing_data(spec):
        frozen = (restore_bundle(draft['bundle_asset_state']) if draft.get('bundle_asset_state')
            else empty_bundle(str(draft.get('draft_id') or 'writing')))
        composed = compose_bundle(frozen, skill_md=skill_md.encode('utf-8'),
            text_files={f['path']: f['content'] for f in text_files},
            operations=restore_operations(draft['bundle_asset_state']) if draft.get('bundle_asset_state') else (),
            declarations=declarations if preserved else dict(execution_protocol=header['execution_protocol'], agent_policy=_new_deep_agent_policy(spec),
                input_schema=_draft_input_schema(draft), output_schema=_output_schema(spec),
                tool_runtime_tools=spec.get('tool_runtime_tools') or [], skill_config=_draft_skill_config(draft),
                template=spec.get('template'), material_plan=spec.get('material_plan'), evidence_required=spec.get('evidence_required', False)))
        files = composed.files
    else:
        files = {'SKILL.md': skill_md.encode('utf-8'), **{f['path']: f['content'].encode('utf-8') for f in text_files}}
    if not composed and spec.get('output_schema', {}).get('decision_rules'):
        import json
        files['skill.pkg.json'] = json.dumps(dict(pack_format='deep_agent_bundle', runtime_mode='deep_agent',
            execution_protocol=header['execution_protocol'], output_schema=_output_schema(spec)), ensure_ascii=False, sort_keys=True).encode('utf-8')
    return [LocalPackageUpload(filename=PurePosixPath(p).name, relative_path=p, content=b) for p,b in files.items()], composed


def _revise_default_skill(conn, *, draft: dict[str, Any], base: dict[str, Any], is_admin: bool, user_id: str) -> dict[str, str]:
    from app.services.skill_service import create_skill_version

    spec = dict(draft.get("skill_spec") or {})
    skill_id = str(base["skill_id"])
    version_id = create_skill_version(
        conn,
        skill_id,
        {
            "version_label": "authoring-revise",
            "clinical_intent": draft.get("description"),
            "logic_notes": spec.get("prompt_template"),
            "input_schema": _input_schema(spec.get("input_schema") or {}),
            "output_schema": _output_schema(spec),
            # The one write path for a managed binding: `create_skill_version`
            # re-resolves every operation and re-derives runtime eligibility
            # before it stores this, so nothing here is taken on trust.
            "skill_config": _draft_skill_config(draft),
            "authoring_meta": _authoring_meta(draft),
            "runtime_mode": "default",
            "runtime_adapter": "prompt",
            "rule_templates": [],
            "risk_mapping_rules": [],
        },
        caller_is_admin=is_admin,
        caller_user_id=user_id,
    )
    return {"skill_id": skill_id, "version_id": version_id}


def _revise_deep_agent_skill(
    conn,
    *,
    draft: dict[str, Any],
    base: dict[str, Any],
    user_id: str,
    is_admin: bool,
    _workspace_source: dict | None = None,
) -> dict[str, str]:
    from app.services.authoring_writing import require_writing_declaration
    require_writing_declaration(draft.get('skill_spec') or {})
    from app.services.skill_service import _run_deep_agent_preflight, create_skill_version

    spec = dict(draft.get("skill_spec") or {})
    skill_id = str(base["skill_id"])
    meta = _authoring_meta(draft)
    if meta.get('document_batch_intent') and not _workspace_source:
        from app.services.document_section_organize import require_legacy_creation_slot
        require_legacy_creation_slot(conn, draft, user_id=user_id)
    contract = (spec.get("output_schema") or {}).get("result_contract") or {}
    checker = spec.get("check_runner") == {"version": 1} and contract.get("schema_version") == "check_runner/v1"
    items = contract.get("schema_version") == "check_items/v1" and contract.get("object_collection") == "table_objects"
    if checker or items:
        baseline = fetch_one(conn, """SELECT authoring_meta_json FROM skill_versions
            WHERE skill_id=%s AND skill_version_id=%s""", (skill_id, base["version_id"]))
        baseline_meta = loads_json((baseline or {}).get("authoring_meta_json"), {}) or {}
        if baseline_meta.get("table_batch_intent"):
            # Publication versions the baseline's wrapper with this exact child.
            meta["table_batch_intent"] = {"draft_id": draft["draft_id"] + "_table",
                                          "base_version_id": base["version_id"]}
    package_id: str | None = None
    try:
        package_id, bundle_root = _stage_deep_agent_package(conn, draft=draft, user_id=user_id)
        if draft.get("bundle_assets"):
            meta["bundle_assets"] = draft["bundle_assets"]
        version_id = create_skill_version(
            conn,
            skill_id,
            {
                "version_label": "authoring-revise",
                "clinical_intent": draft.get("description"),
                "logic_notes": spec.get("system_prompt"),
                "input_schema": _draft_input_schema(draft),
                "output_schema": _output_schema(spec),
                "skill_config": _draft_skill_config(draft),
                "authoring_meta": meta,
                "tool_runtime_tools": spec.get("tool_runtime_tools") or [],
                "runtime_mode": "deep_agent",
                "runtime_adapter": "deep_agent",
                "execution_protocol": spec.get("execution_protocol") or "code_block_v1",
                "agent_policy": _new_deep_agent_policy(spec),
                # Version-owned bundle: never write into the baseline directory.
                "package_id": package_id,
                "bundle_root_path": bundle_root,
                "rule_templates": [],
                "risk_mapping_rules": [],
            },
            caller_is_admin=is_admin,
            caller_user_id=user_id,
            **({'_workspace_source': _workspace_source} if _workspace_source else {}),
        )
        version = fetch_one(
            conn,
            """
            SELECT *
            FROM skill_versions
            WHERE skill_id = %s AND skill_version_id = %s
            """,
            (skill_id, version_id),
        )
        status, error_text = _run_deep_agent_preflight(conn, version_id, dict(version or {}))
        if status != "ready":
            raise ValueError(f"deep_agent_preflight_failed:{error_text or 'unknown'}")
        if draft.get("bundle_asset_state"):
            from app.services.authoring_bundle_asset_service import _load_baseline, restore_bundle
            _load_baseline(restore_bundle(draft["bundle_asset_state"]))
            from app.services.authoring_bundle_asset_service import verify_upload_sources
            verify_upload_sources(conn, draft["bundle_asset_state"], user_id=user_id, is_admin=is_admin)
        return {"skill_id": skill_id, "version_id": version_id, **({"_package_id": package_id} if draft.get("bundle_asset_state") else {})}
    except Exception:
        if package_id:
            package_root = get_settings().uploads_dir / "skill_packages" / package_id
            try:
                shutil.rmtree(package_root)
            except FileNotFoundError:
                pass
            except Exception as cleanup_exc:  # noqa: BLE001
                logger.warning(
                    "authoring revise package cleanup failed",
                    extra={
                        "event": "general_authoring_cleanup_failed",
                        "package_id": package_id,
                        "error_kind": type(cleanup_exc).__name__,
                    },
                )
        raise


def _with_author_shape(declarations: dict[str, Any], output_schema: dict[str, Any] | None) -> dict[str, Any]:
    """A kept runtime migrated to a confirmed result shape declares that shape and nothing else new."""
    shape = (output_schema or {}).get('author_shape')
    if shape is None:
        return declarations
    result = deepcopy(declarations)
    result.setdefault('output_schema', {})['author_shape'] = deepcopy(shape)
    return result


def _revise_preserved_skill(
    conn,
    *,
    draft: dict[str, Any],
    base: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, str]:
    """A form edit of a version the form did not build: copy that exact Version row.

    Only the prose (logic_notes and the package SKILL.md, frontmatter untouched),
    the package files and the authoring provenance change. Runtime mode, protocol,
    policy, tools, schemas, config and contracts are the baseline's own bytes.
    Bindings are skill-level and never written by a revise.
    """
    from app.services.authoring_writing import require_writing_declaration
    require_writing_declaration(draft.get('skill_spec') or {})
    from pathlib import Path
    from app.core.database import utc_now_iso
    from app.core.database_pg import skill_versions
    from app.services.general_authoring_session_service import version_declarations
    from app.services.skill_service import _run_deep_agent_preflight

    skill_id = str(base["skill_id"])
    original = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
                         (skill_id, str(base["version_id"])))
    if not original:
        raise ValueError("base_version_conflict")
    from app.services.material_blocks.record_writing import declaration as writing_declaration
    writing_declaration(original, complete=True)
    deep = original.get("runtime_mode") == "deep_agent"
    spec = draft.get("skill_spec") or {}
    prompt = str(spec.get("system_prompt" if deep else "prompt_template") or "")
    package_id: str | None = None
    from app.services.decision_rules_lifecycle import with_rule_declaration, declaration
    declarations = _with_author_shape(with_rule_declaration(version_declarations(original), spec.get('output_schema'),
                                                            spec.get('input_schema')), spec.get('output_schema'))
    rules_changed = declaration(original) is not None or declaration(declarations) is not None
    shape = (spec.get('output_schema') or {}).get('author_shape')
    try:
        package_id, bundle_root = _stage_deep_agent_package(
            conn, draft=draft, user_id=user_id, declarations=declarations if deep else None)
        meta = {k: v for k, v in (loads_json(original.get("authoring_meta_json"), {}) or {}).items()
                if k not in ("bundle_assets", "encounter_trial_approval", "reference_basis", "published_reference_basis")}
        meta.update({k: v for k, v in _authoring_meta(draft).items()
                     if k not in ("evidence_required", "environment_requirements", "bundle_assets")})
        # Carry the baseline identity, never its completed child-version backlink.
        if "table_batch_intent" in meta:
            meta["table_batch_intent"] = {"draft_id": draft["draft_id"] + "_table",
                                          "base_version_id": base["version_id"]}
            meta.pop("table_batch_entry", None)
        if isinstance(meta.get("document_batch_intent"), dict):
            meta["document_batch_intent"] = {**meta["document_batch_intent"], "draft_id": draft["draft_id"] + "_sections"}
        if draft.get("bundle_assets"):
            meta["bundle_assets"] = draft["bundle_assets"]
        version_id = str(uuid.uuid4())
        changed = {
            "skill_version_id": version_id, "version_label": "authoring-revise", "logic_notes": prompt,
            "authoring_meta_json": dumps_json(meta), "is_published": 0, "default_agent_auto_select_enabled": False,
            "release_note": None, "package_id": package_id, "bundle_root_path": bundle_root,
            "skill_md_path": str(Path(bundle_root) / "SKILL.md"), "skill_md_file_id": None,
            "runtime_status": "pending" if deep else None, "runtime_error_text": None,
            "bundle_status": "staging" if original.get("bundle_status") is not None else None,
            "snapshot_digest": None, "snapshot_path": None, "last_dryrun_run_id": None,
            "dryrun_approved_at": None, "created_at": utc_now_iso(),
        }
        if rules_changed:
            changed['input_schema_json'] = dumps_json(declarations['input_schema'])
            changed['output_schema_json'] = dumps_json(declarations['output_schema'])
            changed['skill_config_json'] = dumps_json(declarations['skill_config'])
        elif shape is not None:
            # Only the confirmed result shape joins the baseline's own output schema (host skill_meta kept).
            changed['output_schema_json'] = dumps_json({**(loads_json(original.get('output_schema_json'), {}) or {}),
                                                        'author_shape': deepcopy(shape)})
        bundle = loads_json(original.get("authoring_bundle_json"), None)
        if "table_batch_intent" in meta and isinstance(bundle, dict) and isinstance(bundle.get("authoring_meta"), dict):
            bundle["authoring_meta"]["table_batch_intent"] = deepcopy(meta["table_batch_intent"])
            bundle["authoring_meta"].pop("table_batch_entry", None)
            changed["authoring_bundle_json"] = dumps_json(bundle)
        if isinstance(bundle, dict) and isinstance(bundle.get('authoring_meta'), dict):
            for key in ('reference_basis', 'published_reference_basis'):
                bundle['authoring_meta'].pop(key, None)
            changed['authoring_bundle_json'] = dumps_json(bundle)
        copied = [c.name for c in skill_versions.columns if c.name not in changed]
        execute(
            conn,
            f"INSERT INTO skill_versions ({', '.join([*changed, *copied])}) "
            f"SELECT {', '.join(['%s'] * len(changed) + copied)} FROM skill_versions "
            "WHERE skill_id = %s AND skill_version_id = %s",
            (*changed.values(), skill_id, str(base["version_id"])),
        )
        if deep:
            # Same readiness the trial needs; the publish gate stays the baseline's own.
            version = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (version_id,))
            _run_deep_agent_preflight(conn, version_id, dict(version or {}))
        if draft.get("bundle_asset_state"):
            from app.services.authoring_bundle_asset_service import _load_baseline, restore_bundle, verify_upload_sources
            _load_baseline(restore_bundle(draft["bundle_asset_state"]))
            verify_upload_sources(conn, draft["bundle_asset_state"], user_id=user_id, is_admin=is_admin)
        return {"skill_id": skill_id, "version_id": version_id, **({"_package_id": package_id} if draft.get("bundle_asset_state") else {})}
    except Exception:
        if package_id:
            _cleanup_authoring_package(package_id)
        raise


def apply_session_candidate(conn, *, session, user_id, is_admin):
    from app.services.authoring_form_service import reject_question_source
    reject_question_source(conn, session.get('form_source'), user_id, is_admin=is_admin,
                           candidate=session.get('current_valid_snapshot'))
    draft = _session_draft_payload(session)
    try:
        with conn.transaction():
            result = _apply_session_candidate(conn, session=session, user_id=user_id, is_admin=is_admin, draft=draft)
            source = draft.get('form_source') or {}
            if source.get('form_draft_id') and source.get('mode', 'ability') == 'ability':
                from app.services.skill_reference_scope_service import attach_candidate
                attach_candidate(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                    source=source, user_id=user_id, is_admin=is_admin)
            return result
    except Exception:
        if draft.get('_staged_package_id'):
            try:
                base = session.get('base') or {}
                committed = _find_existing_revise_apply(conn, draft_id=draft['draft_id'], skill_id=base.get('skill_id', ''), user_id=user_id, is_admin=is_admin)
                if not committed:
                    _cleanup_authoring_package(draft['_staged_package_id'])
            except Exception:
                # Unknown commit outcome: retain bytes for durable replay.
                pass
        raise


def _apply_session_candidate(
    conn,
    *,
    session: dict[str, Any],
    user_id: str,
    is_admin: bool,
    draft: dict[str, Any],
) -> dict[str, str]:
    """Single transaction: create or revise, always unpublished, never publish."""
    from app.services.general_authoring_session_service import session_workflow_format

    object_type = str(session.get("object_type") or "")
    operation = str(session.get("operation") or "create")
    workflow_format = session_workflow_format(session) if object_type == "workflow" else ""
    if operation == 'create':
        draft['resources'] = _resolve_resources(conn, resources=[
            {'file_id': r.get('file_id'), 'role': r.get('role'), 'display_name': r.get('display_name')}
            for r in draft.get('resources') or [] if isinstance(r, dict) and r.get('file_id')],
            user_id=user_id, is_admin=is_admin)
    def validate():
        if object_type == "workflow":
            # The write boundary re-runs the same host validator the turns used, so
            # a stale session or a contract change cannot slip a graph past Apply.
            from app.services.general_authoring_session_service import validate_candidate_for_session

            blocking = validate_candidate_for_session(
                conn,
                session=session,
                candidate=session.get("current_valid_snapshot") or {},
                user_id=user_id,
                is_admin=is_admin,
            )
            if blocking:
                raise ValueError("candidate_invalid: " + "; ".join(blocking))
        if object_type == "skill":
            # The write boundary re-runs the host validator instead of trusting the
            # Redis snapshot: a revise session's revision 1 is a projection that no
            # turn has validated, and a stale session could outlive a contract change.
            from app.services.general_authoring_session_service import validate_candidate_for_session

            blocking = validate_candidate_for_session(conn, session=session, candidate=(session.get("current_valid_snapshot") or {}) if draft.get("bundle_asset_state") else draft,
                user_id=user_id, is_admin=is_admin)
            if blocking:
                raise ValueError("candidate_invalid: " + "; ".join(blocking))
    # Preserve existing validation ordering for every other runtime. Only a
    # frozen binary revise may recover its durable result before source checks.
    if not draft.get('bundle_asset_state'):
        validate()
    base_for_replay = session.get("base") if isinstance(session.get("base"), dict) else {}
    with conn.transaction():
        if session.get('form_source') or draft.get("bundle_asset_state"):
            execute(conn, 'SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (draft['draft_id'],))
        if operation == "revise":
            # A revise commits its Version on an existing Skill, so the replay
            # lookup has to be keyed by that Skill plus this session — not by the
            # create-only stable skill_code, which such a Version never carries.
            existing = _find_existing_revise_apply(
                conn,
                draft_id=draft["draft_id"],
                skill_id=str(base_for_replay.get("skill_id") or ""),
                user_id=user_id,
                is_admin=is_admin,
            )
        else:
            existing = _find_existing_apply(conn, draft_id=draft["draft_id"], user_id=user_id)
        if existing:
            from app.services.document_section_organize import materialize_wrapper
            wrapped=materialize_wrapper(conn,child=existing,draft=draft,user_id=user_id,is_admin=is_admin)
            if wrapped is not existing: return wrapped
            # Idempotent replay must resolve to the same exact Version, not just
            # the same Skill.
            return {
                **existing,
                **_editor_contract(
                    object_type,
                    existing["skill_id"],
                    existing["version_id"],
                    workflow_format,
                    is_admin=is_admin,
                ),
            }
        if draft.get('bundle_asset_state'):
            from app.services.authoring_bundle_asset_service import verify_upload_sources
            verify_upload_sources(conn, draft['bundle_asset_state'], user_id=user_id, is_admin=is_admin)
            validate()
        if not _runtime_model_ready(conn):
            raise ValueError("runtime_route_unavailable")
        if operation == "create":
            if object_type == "workflow":
                result = apply_general_workflow_v2_draft(
                    conn, draft=draft, user_id=user_id, is_admin=is_admin
                )
            elif str((draft.get("skill_spec") or {}).get("runtime_mode")) == "deep_agent":
                result = _apply_deep_agent_skill(conn, draft=draft, user_id=user_id, is_admin=is_admin)
                from app.services.document_section_organize import materialize_wrapper
                wrapped=materialize_wrapper(conn,child=result,draft=draft,user_id=user_id,is_admin=is_admin)
                if wrapped is not result: return wrapped
            else:
                result = _apply_default_skill(conn, draft=draft, user_id=user_id, is_admin=is_admin)
        else:
            base = session.get("base") if isinstance(session.get("base"), dict) else {}
            _assert_baseline_unchanged(conn, base=base, user_id=user_id, is_admin=is_admin, bundle_asset_state=session.get("bundle_asset_state"),
                allow_publication_relocation=bool(draft.get('form_source')))
            # revise never writes skill-level bindings: they are shared with the
            # currently published version.
            if object_type == "workflow":
                result = revise_general_workflow_v2_version(
                    conn, draft=draft, base=base, user_id=user_id, is_admin=is_admin
                )
            elif (draft.get("form_source") or {}).get("preserved_runtime"):
                result = _revise_preserved_skill(conn, draft=draft, base=base, user_id=user_id, is_admin=is_admin)
            elif str((draft.get("skill_spec") or {}).get("runtime_mode")) == "deep_agent":
                result = _revise_deep_agent_skill(
                    conn, draft=draft, base=base, user_id=user_id, is_admin=is_admin
                )
            else:
                result = _revise_default_skill(conn, draft=draft, base=base, is_admin=is_admin, user_id=user_id)
            if (draft.get('form_source') or {}).get('processing') == 'document':
                from app.services.document_section_organize import materialize_wrapper
                result = materialize_wrapper(conn, child=result, draft=draft, user_id=user_id, is_admin=is_admin, base=base)
    return {
        **result,
        **_editor_contract(
            object_type,
            result["skill_id"],
            result["version_id"],
            workflow_format,
            is_admin=is_admin,
        ),
    }


def _assert_baseline_unchanged(conn, *, base: dict[str, Any], user_id: str, is_admin: bool, bundle_asset_state=None,
                               allow_publication_relocation=False) -> None:
    """Re-check the baseline right before Apply; never auto-rebase."""
    from app.services.general_authoring_session_service import (
        AuthoringError,
        project_baseline_snapshot,
    )

    try:
        projected = project_baseline_snapshot(
            conn,
            skill_id=str(base.get("skill_id") or ""),
            version_id=str(base.get("version_id") or ""),
            user_id=user_id,
            is_admin=is_admin,
        )
    except AuthoringError as exc:
        if exc.reason_code.startswith("asset_"):
            raise
        raise ValueError("base_version_conflict") from None
    if base.get('runtime_mode') == 'deep_agent':
        if not bundle_asset_state:
            raise ValueError('asset_session_reopen_required')
        from app.services.authoring_bundle_asset_service import restore_bundle
        from dataclasses import replace
        def source_facts(state):
            frozen = restore_bundle(state)
            return replace(frozen, files=tuple(replace(f, source_file_id=None) for f in frozen.files)).state()
        if source_facts(projected['bundle_asset_state']) != source_facts(bundle_asset_state):
            before, after = restore_bundle(bundle_asset_state), restore_bundle(projected['bundle_asset_state'])
            relocated = (allow_publication_relocation and before.source_kind == 'exact_version_bundle'
                         and after.source_kind == 'exact_snapshot')
            if relocated:
                from app.services.authoring_bundle_asset_service import _load_baseline
                _load_baseline(before)
                _load_baseline(after)
                def content(frozen):
                    return (frozen.skill_id, frozen.version_id, frozen.asset_revision, frozen.text_projection,
                        [{k:v for k,v in f.summary().items() if k not in ('source_kind','source_file_id')} for f in frozen.files])
                relocated = content(before) == content(after)
            if not relocated:
                raise ValueError('asset_baseline_drift')
    if projected["base"]["snapshot_hash"] != str(base.get("snapshot_hash") or ""):
        raise ValueError("base_version_conflict")


def apply_authoring_draft(
    conn,
    *,
    draft_id: str,
    revision: int,
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    draft_store = store or GeneralAuthoringDraftStore()
    draft = draft_store.get_draft(user_id=user_id, draft_id=draft_id)
    if draft.get("object_type") == "workflow":
        from app.services.general_authoring_session_service import candidate_workflow_format, LEGACY_WORKFLOW_MESSAGE
        if candidate_workflow_format(draft) != "general_workflow_v2":
            raise ValueError("unsupported_runtime_capability: " + LEGACY_WORKFLOW_MESSAGE)
    if draft.get("state") == "applied_unpublished":
        return draft
    leased = draft_store.acquire_apply(
        user_id=user_id,
        draft_id=draft_id,
        revision=revision,
    )
    try:
        with conn.transaction():
            existing = _find_existing_apply(conn, draft_id=draft_id, user_id=user_id)
            if existing:
                result = existing
            else:
                leased["resources"] = _resolve_resources(
                    conn,
                    resources=[
                        {"file_id": item.get("file_id"), "role": item.get("role")}
                        for item in (leased.get("resources") or [])
                        if isinstance(item, dict)
                    ],
                    user_id=user_id,
                    is_admin=is_admin,
                )
                if not _runtime_model_ready(conn):
                    raise ValueError("runtime_route_unavailable")
            if existing:
                pass
            elif leased.get("object_type") == "skill":
                spec = dict(leased.get("skill_spec") or {})
                if spec.get("runtime_mode") == "deep_agent":
                    result = _apply_deep_agent_skill(
                        conn,
                        draft=leased,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
                else:
                    result = _apply_default_skill(
                        conn,
                        draft=leased,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
            else:
                result = apply_general_workflow_v2_draft(
                    conn, draft=leased, user_id=user_id, is_admin=is_admin,
                )
        editor = _editor_contract(
            str(leased.get("object_type") or ""),
            result["skill_id"],
            result["version_id"],
            str(leased.get("workflow_format") or ""),
            is_admin=is_admin,
        )
        return draft_store.finish_apply(
            user_id=user_id,
            draft_id=draft_id,
            skill_id=result["skill_id"],
            version_id=result["version_id"],
            editor_kind=editor["editor_kind"],
            editor_url=editor["editor_url"],
        )
    except Exception as exc:
        try:
            draft_store.fail_apply(
                user_id=user_id,
                draft_id=draft_id,
                reason_code=_reason_code(exc),
            )
        except Exception:  # noqa: BLE001
            pass
        raise
