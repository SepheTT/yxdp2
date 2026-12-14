"""Session owner for general (`general_flexible`) Skill / Workflow authoring.

This module is the *only* business-write owner for conversational authoring.
Model tools, API adapters, the canvas and the legacy Skill Studio general entry
all funnel through here, so there is exactly one normalize -> validate -> commit
path and one Apply path.

Invariants enforced here:

* A turn is atomic.  Tools mutate a candidate copy; only a candidate that passes
  the full host validator is promoted, and a failed/cancelled/over-budget turn
  leaves ``current`` and ``revision`` untouched.
* Apply never publishes, never updates a baseline row and never writes
  skill-level resource bindings during ``revise`` (those bindings are
  ``skill_id``-scoped, so editing them would change the live published version).
* The authoring model is resolved through one exact Registry route with no
  fallback, and is checked for availability; manual suite results are advisory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from copy import deepcopy
from typing import Any, Callable

from pydantic import ValidationError

from app.core.database import fetch_one, loads_json
from app.llm.client import LLMClient
from app.schemas.general_authoring import (
    GeneralAuthoringModelDraft,
)
from app.services.authoring_bundle_asset_service import restore_bundle, asset_summary
from app.services.authoring_writing import WRITING_FIELDS, writing_entry_block_code
from app.services.general_authoring_agent_service import (
    AUTHORING_REPLY_RULES,
    AuthoringReply,
    _SKILL_TOOL_SCHEMAS,
    AuthoringToolLoop,
    AuthoringTurnError,
    SkillCandidateTools,
)
from app.core.general_authoring_limits import AUTHORING_MESSAGE_TOO_LONG
from app.services.general_authoring_draft_store import (
    AUTHORING_MAX_MESSAGE_CHARS,
    AUTHORING_MAX_TURNS,
    DraftAccessDenied,
    DraftConflict,
    DraftNotFound,
    DraftStoreUnavailable,
    GeneralAuthoringDraftStore,
)
from app.services.general_authoring_service import _runtime_model_ready
from app.services import authoring_model_governance as _authoring_governance
from app.services.authoring_model_governance import legacy_or_current_route_matches, route_provenance
from app.services.llm_registry_service import (
    ProviderNotConfigured,
    resolve_provider_for_exact_task_route,
)

logger = logging.getLogger(__name__)

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"
QUALIFICATION_SUITE = _authoring_governance.QUALIFICATION_SUITE
QUALIFICATION_GATE_PHASE = _authoring_governance.QUALIFICATION_GATE_PHASE
QUALIFICATION_CASES = _authoring_governance.QUALIFICATION_CASES
ALLOWED_RUNTIME_MODES = frozenset({"default", "deep_agent"})
GENERAL_WORKFLOW_FORMAT = "general_workflow_v1"
GENERAL_WORKFLOW_V2_FORMAT = "general_workflow_v2"
LEGACY_WORKFLOW_MESSAGE = "该流程为旧格式，创作助手不再支持修改，请新建"

_SECRET_MARKERS = ("SECRET", "TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY", "CREDENTIAL")
_REDACTED = "***"


class AuthoringError(ValueError):
    """Carries one of the frozen reason codes to the API layer."""

    def __init__(self, reason_code: str, detail: str | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail = detail


# ---------------------------------------------------------------------------


def route_is_available(conn, resolved: Any) -> bool:
    return _authoring_governance.route_is_available(conn, resolved, fetcher=fetch_one)


# Model route + qualification
# ---------------------------------------------------------------------------


def _resolve_route(conn) -> Any:
    try:
        resolved = resolve_provider_for_exact_task_route(
            conn, task_name=GENERAL_AUTHORING_TASK, capability="chat"
        )
        if resolved is None:
            raise ProviderNotConfigured("未配置可用的创建助手模型，请管理员检查模型路由。")
        return resolved
    except ProviderNotConfigured as exc:
        raise AuthoringError("route_unavailable", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name == "ForbiddenModelError":
            raise AuthoringError("route_unavailable", "model_forbidden") from exc
        if name == "ProviderTemporaryKeyCannotDecrypt":
            raise AuthoringError("route_unavailable", "provider_key_unavailable") from exc
        raise AuthoringError("route_unavailable", name) from exc

def authoring_readiness(conn, *, store: GeneralAuthoringDraftStore | None = None) -> dict[str, Any]:
    # Host-owned: whether a *new* 流程 created right now would be the format
    # whose knowledge step accepts a whole 资料库 folder as its scope.  The step-2
    # picker is gated on this instead of on the object type, so a build with the
    # flag off never offers a choice ``create_session`` would then refuse.  It is
    # reported with every outcome, including the unready ones, because it
    # describes the build rather than the route.
    from app.services.general_workflow_v2_service import workflow_v2_enabled

    scope = {"workflow_knowledge_scope_supported": bool(workflow_v2_enabled())}
    try:
        (store or GeneralAuthoringDraftStore()).ping()
    except Exception:  # noqa: BLE001
        return {"authoring_ready": False, "reason_code": "draft_store_unavailable", **scope}
    try:
        resolved = _resolve_route(conn)
    except AuthoringError as exc:
        return {"authoring_ready": False, "reason_code": exc.reason_code, **scope}
    if not route_is_available(conn, resolved):
        return {"authoring_ready": False, "reason_code": "route_unavailable",
                "message": "创建模型不可用，请管理员检查模型和模型服务是否已启用。", **scope}
    return {
        "authoring_ready": True,
        "reason_code": None,
        "route": route_provenance(conn, resolved),
        **scope,
    }


# ---------------------------------------------------------------------------
# Snapshot normalization, hashing and diff
# ---------------------------------------------------------------------------


def normalize_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Canonical form of the editable content only.

    Volatile derived data (timestamps, credential state, index status) is
    excluded so a baseline hash stays stable across unrelated platform changes.
    """
    if not isinstance(snapshot, dict):
        return {}
    normalized: dict[str, Any] = {
        "object_type": str(snapshot.get("object_type") or ""),
        "display_name": str(snapshot.get("display_name") or "").strip(),
        "description": str(snapshot.get("description") or "").strip(),
        "environment_requirements": sorted(
            [
                {
                    "name": str(item.get("name") or ""),
                    "purpose": str(item.get("purpose") or ""),
                    "required": bool(item.get("required")),
                    "default": item.get("default"),
                }
                for item in (snapshot.get("environment_requirements") or [])
                if isinstance(item, dict)
            ],
            key=lambda item: item["name"],
        ),
        "resources": sorted(
            [
                {"file_id": str(item.get("file_id") or ""), "role": str(item.get("role") or "")}
                for item in (snapshot.get("resources") or [])
                if isinstance(item, dict) and item.get("file_id")
            ],
            key=lambda item: item["file_id"],
        ),
    }
    spec = snapshot.get("skill_spec")
    if isinstance(spec, dict):
        normalized["skill_spec"] = {
            "runtime_mode": str(spec.get("runtime_mode") or ""),
            "input_schema": spec.get("input_schema") or {},
            "output_schema": spec.get("output_schema") or {},
            "prompt_template": spec.get("prompt_template"),
            "system_prompt": spec.get("system_prompt"),
            "execution_protocol": spec.get("execution_protocol"),
            "knowledge_policy": spec.get("knowledge_policy"),
            "evidence_required": spec.get("evidence_required", False),
            "tool_runtime_tools": sorted(spec.get("tool_runtime_tools") or []),
            "bundle_files": sorted(
                [
                    {"path": str(item.get("path") or ""), "content": str(item.get("content") or "")}
                    for item in (spec.get("bundle_files") or [])
                    if isinstance(item, dict)
                ],
                key=lambda item: item["path"],
            ),
        }
        # Keep declaration order: it is the host's material retention priority.
        from app.services.per_check_packet_contract import CONTENT_FIELDS
        for key in dict.fromkeys(("template", "material_plan", "evidence_requirements", "conclusion_terms", "conclusion_format", *CONTENT_FIELDS, *WRITING_FIELDS)):
            if spec.get(key) is not None:
                normalized["skill_spec"][key] = deepcopy(spec[key])
    workflow = snapshot.get("workflow_spec")
    if isinstance(workflow, dict):
        definition = workflow.get("workflow_definition") or {}
        normalized["workflow_spec"] = {
            "input_schema": workflow.get("input_schema") or [],
            "output_schema": workflow.get("output_schema") or [],
            "workflow_definition": {
                "format": str(definition.get("format") or GENERAL_WORKFLOW_FORMAT),
                "nodes": sorted(
                    [node for node in (definition.get("nodes") or []) if isinstance(node, dict)],
                    key=lambda node: str(node.get("id") or ""),
                ),
                "edges": sorted(
                    [edge for edge in (definition.get("edges") or []) if isinstance(edge, dict)],
                    key=lambda edge: str(edge.get("id") or ""),
                ),
            },
        }
        for key in ('evidence_requirements', 'conclusion_terms', 'conclusion_format', 'batch_report'):
            if workflow.get(key) is not None:
                normalized['workflow_spec'][key] = deepcopy(workflow[key])
    return normalized


def snapshot_hash(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(normalize_snapshot(snapshot), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _looks_secret(name: str) -> bool:
    upper = str(name or "").upper()
    return any(marker in upper for marker in _SECRET_MARKERS)


def _redact_env(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    redacted = []
    for item in entries:
        value = dict(item)
        if value.get("default") is not None and _looks_secret(str(value.get("name") or "")):
            value["default"] = _REDACTED
        redacted.append(value)
    return redacted


def build_diff(previous: dict[str, Any] | None, current: dict[str, Any] | None) -> dict[str, Any]:
    """Server-side, redacted diff of editable business fields only."""
    before = normalize_snapshot(previous or {})
    after = normalize_snapshot(current or {})
    entries: list[dict[str, Any]] = []

    for key in ("display_name", "description"):
        if before.get(key) != after.get(key):
            entries.append({"kind": "field", "path": key, "before": before.get(key), "after": after.get(key)})

    before_env = {item["name"]: item for item in _redact_env(before.get("environment_requirements") or [])}
    after_env = {item["name"]: item for item in _redact_env(after.get("environment_requirements") or [])}
    for name in sorted(set(before_env) | set(after_env)):
        if before_env.get(name) != after_env.get(name):
            entries.append({
                "kind": "environment",
                "path": name,
                "before": before_env.get(name),
                "after": after_env.get(name),
            })

    before_resources = {item["file_id"]: item["role"] for item in (before.get("resources") or [])}
    after_resources = {item["file_id"]: item["role"] for item in (after.get("resources") or [])}
    for file_id in sorted(set(before_resources) | set(after_resources)):
        if before_resources.get(file_id) == after_resources.get(file_id):
            continue
        change = (
            "added" if file_id not in before_resources
            else "removed" if file_id not in after_resources
            else "modified"
        )
        entries.append({
            "kind": "resource",
            "path": file_id,
            "change": change,
            "before": before_resources.get(file_id),
            "after": after_resources.get(file_id),
        })

    before_spec = before.get("skill_spec") or {}
    after_spec = after.get("skill_spec") or {}
    for key in ("runtime_mode", "prompt_template", "system_prompt", "execution_protocol", "evidence_required", "tool_runtime_tools", "template", "material_plan", "evidence_requirements", "conclusion_terms", "conclusion_format", *WRITING_FIELDS):
        if before_spec.get(key) != after_spec.get(key):
            entries.append({
                "kind": "field",
                "path": f"skill_spec.{key}",
                "before": before_spec.get(key),
                "after": after_spec.get(key),
            })
    for key in ("input_schema", "output_schema"):
        if before_spec.get(key) != after_spec.get(key):
            entries.append({"kind": "schema", "path": f"skill_spec.{key}", "changed": True})

    before_files = {item["path"]: item["content"] for item in (before_spec.get("bundle_files") or [])}
    after_files = {item["path"]: item["content"] for item in (after_spec.get("bundle_files") or [])}
    for path in sorted(set(before_files) | set(after_files)):
        if before_files.get(path) == after_files.get(path):
            continue
        if path not in before_files:
            change = "added"
        elif path not in after_files:
            change = "removed"
        else:
            change = "modified"
        entries.append({
            "kind": "bundle_file",
            "path": path,
            "change": change,
            "before_lines": len((before_files.get(path) or "").splitlines()),
            "after_lines": len((after_files.get(path) or "").splitlines()),
        })

    for key in ('evidence_requirements', 'conclusion_terms', 'conclusion_format', 'batch_report'):
        before_value = (before.get('workflow_spec') or {}).get(key)
        after_value = (after.get('workflow_spec') or {}).get(key)
        if before_value != after_value:
            entries.append({'kind':'config', 'path':f'workflow_spec.{key}', 'changed':True})
    before_wf = (before.get("workflow_spec") or {}).get("workflow_definition") or {}
    after_wf = (after.get("workflow_spec") or {}).get("workflow_definition") or {}
    before_nodes = {str(node.get("id")): node for node in (before_wf.get("nodes") or [])}
    after_nodes = {str(node.get("id")): node for node in (after_wf.get("nodes") or [])}
    for node_id in sorted(set(before_nodes) | set(after_nodes)):
        if before_nodes.get(node_id) == after_nodes.get(node_id):
            continue
        change = "added" if node_id not in before_nodes else "removed" if node_id not in after_nodes else "modified"
        entries.append({
            "kind": "workflow_node",
            "path": node_id,
            "change": change,
            "node_type": str((after_nodes.get(node_id) or before_nodes.get(node_id) or {}).get("type") or ""),
        })
    before_edges = {str(edge.get("id")) for edge in (before_wf.get("edges") or [])}
    after_edges = {str(edge.get("id")) for edge in (after_wf.get("edges") or [])}
    for edge_id in sorted(before_edges ^ after_edges):
        entries.append({
            "kind": "workflow_edge",
            "path": edge_id,
            "change": "added" if edge_id in after_edges else "removed",
        })

    return {"kind": "turn", "entries": entries, "entry_count": len(entries), "total": len(entries), "truncated": False}


# ---------------------------------------------------------------------------
# Candidate validation
# ---------------------------------------------------------------------------


def skill_operation_catalog_index(catalog: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """`(connection_id, operation_id)` → the business projection of that operation.

    One index built from ``build_operation_catalog`` and shared by the tool, the
    per-turn validator and the Apply gate, so "which operations exist" is
    answered the same way in all three.
    """

    index: dict[tuple[str, str], dict[str, Any]] = {}
    for connection in catalog.get("connections") or []:
        connection_id = str(connection.get("connection_id") or "")
        if not connection_id:
            continue
        for operation in connection.get("operations") or []:
            operation_id = str(operation.get("operation_id") or "")
            if not operation_id:
                continue
            index[(connection_id, operation_id)] = {
                "connection_id": connection_id,
                "connection_display_name": str(connection.get("display_name") or ""),
                "operation_id": operation_id,
                "operation_display_name": str(operation.get("display_name") or ""),
                "effect": str(operation.get("effect") or ""),
            }
    return index


def candidate_external_operations(candidate: Any) -> list[dict[str, str]]:
    """The normalized binding a Skill candidate carries, or an empty list.

    Shape only — existence, ACL and readiness are re-resolved against the live
    catalog by :func:`_assert_skill_operations_from_catalog` and, at Apply, by
    the version gate.
    """

    spec = (candidate or {}).get("skill_spec") if isinstance(candidate, dict) else None
    raw = spec.get("external_operations") if isinstance(spec, dict) else None
    bindings: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        connection_id = str(item.get("connection_id") or "").strip()
        operation_id = str(item.get("operation_id") or "").strip()
        if not connection_id or not operation_id:
            continue
        key = (connection_id, operation_id)
        if key in seen:
            continue
        seen.add(key)
        bindings.append({"connection_id": connection_id, "operation_id": operation_id})
    return sorted(bindings, key=lambda item: (item["connection_id"], item["operation_id"]))


def _assert_skill_operations_from_catalog(
    conn,
    candidate: dict[str, Any],
    *,
    session: dict[str, Any],
) -> list[str]:
    """Every bound operation must be in the live member-safe catalog, and usable.

    Run on every turn, on ``PUT /candidate`` and at Apply — because a connection
    can be disabled, an operation deleted or a contract edited between the round
    that chose it and the moment the Version is written. A binding that cannot be
    resolved becomes ``needs_configuration`` and blocks Apply rather than being
    dropped, which would silently ship a Skill that cannot do what it says.
    """

    bindings = candidate_external_operations(candidate)
    if not bindings:
        return []

    from app.services.external_operation_skill_tools import external_operations_runtime_eligible
    from app.services.managed_external_connection_service import build_operation_catalog

    blocking: list[str] = []
    spec = candidate.get("skill_spec") if isinstance(candidate.get("skill_spec"), dict) else {}
    runtime_mode = str(spec.get("runtime_mode") or "default")
    # The same rule the version gate, the runtime assembly and the publish gate
    # apply. `general_flexible` is the only profile this whole surface creates.
    if not external_operations_runtime_eligible(
        execution_profile="general_flexible",
        runtime_mode=runtime_mode,
        execution_protocol=str(spec.get("execution_protocol") or ""),
        skill_id=str((session.get("base") or {}).get("skill_id") or ""),
        runtime_adapter="",
    ):
        blocking.append(
            "candidate_invalid: 当前运行方式不支持调用外部操作（默认模式，或隔离执行且使用工具运行协议才可以）"
        )
        return blocking

    index = skill_operation_catalog_index(build_operation_catalog(conn))
    resolved: list[tuple[str, str, str]] = []
    for binding in bindings:
        key = (binding["connection_id"], binding["operation_id"])
        entry = index.get(key)
        if entry is None:
            blocking.append(
                "needs_configuration: 该外部操作当前不可用，请在信息中心配置并检查连接后再使用"
            )
            continue
        resolved.append((str(entry.get("effect") or ""), binding["operation_id"], binding["connection_id"]))

    # The same ambiguity rule the version gate and the publish gate apply, run
    # here independently of the tool that chose the binding: a baseline, a
    # hand-written `PUT /candidate` payload or a future tool must all hit it.
    #
    # The runtime tool signature is `operation_id + inputs` — it carries no
    # connection — so one id bound in two systems is unrunnable, and picking one
    # of them would choose a target system on the user's behalf. The message is
    # host-authored and carries no id: the candidate's own values are untrusted
    # input and this string is published to the session verbatim.
    from app.services.external_operation_skill_tools import (
        AMBIGUOUS_OPERATION_ID_CODE,
        find_ambiguous_operation_ids,
    )

    if find_ambiguous_operation_ids(resolved):
        blocking.append(AMBIGUOUS_OPERATION_ID_CODE)
    return blocking


def validate_skill_candidate(candidate: dict[str, Any], *, inherited_bundle: bool = False, issue_details: list[dict[str, str]] | None = None,
                             canonicalize: bool = False) -> list[str]:
    """Full host validator for a Skill candidate.  Returns blocking messages."""
    from app.services.patient_record_result_contract import normalize_result_contract

    spec = candidate.get("skill_spec")
    blocked = writing_entry_block_code(spec) if isinstance(spec, dict) else None
    if blocked:
        if issue_details is not None:
            location = {
                'writing_section_requirements_invalid': 'skill_spec.writing_section_requirements',
                'writing_section_source_priorities_invalid': 'skill_spec.writing_section_source_priorities',
                'writing_section_date_slices_invalid': 'skill_spec.writing_section_date_slices',
                'writing_sections_shape_required': 'skill_spec.output_schema.author_shape',
            }.get(blocked, 'skill_spec.creation_intent')
            issue_details.append(dict(code=blocked, location=location, rule_label='成文要求', message=blocked))
        return [blocked]
    if isinstance(spec, dict) and isinstance(spec.get("output_schema"), dict):
        normalize_result_contract(spec.get("input_schema"), spec["output_schema"])
    blocking: list[str] = []
    payload = {
        "schema_version": "general_authoring_draft_v1",
        "object_type": "skill",
        "display_name": candidate.get("display_name") or "",
        "description": candidate.get("description") or "",
        "skill_spec": candidate.get("skill_spec"),
        "environment_requirements": candidate.get("environment_requirements") or [],
        "open_questions": candidate.get("open_questions", []),
    }
    try:
        validated = GeneralAuthoringModelDraft.model_validate(payload, context={"inherited_bundle": inherited_bundle})
    except Exception as exc:  # noqa: BLE001
        blocking.append(f"candidate_invalid: {type(exc).__name__}")
        for error in getattr(exc, "errors", lambda: [])():
            location = ".".join(str(part) for part in error.get("loc", ()))
            blocking.append(f"{location}: {error.get('msg')}")
            if (location.startswith("skill_spec.input_schema.fields.")
                    and location.endswith(".type") and error.get("input") == "file"):
                blocking[-1] += "；上传文件不在输入字段里声明，脚本从上传目录 /input 读取，输出文件用 kind=file 声明。"
            output = spec.get("output_schema") if isinstance(spec, dict) else None
            contract = output.get("result_contract") if isinstance(output, dict) else None
            if (isinstance(contract, dict) and contract.get("kind") == "file" and contract.get("export_formats")
                    and location.startswith("skill_spec.output_schema.result_contract")):
                blocking[-1] += "；kind=file 不带 export_formats；表格导出要用 kind=json 加 columns、rows（required_keys）。"
            if issue_details is not None:
                issue_details.append(dict(code="authoring_candidate_shape_invalid", location=location,
                    rule_label="字段结构约束", message=blocking[-1]))
        # Explain how to undo a check-only declaration without changing the
        # validator's acceptance rules or silently rewriting the candidate.
        output = spec.get("output_schema") if isinstance(spec, dict) else None
        contract = output.get("result_contract") if isinstance(output, dict) else None
        if isinstance(contract, dict) and contract.get("kind") in ("file", "text", "json"):
            fields = [key for key in ("schema_version", "object_collection", "source_rows", "scopes", "result_scope", "display", "checks")
                      if contract.get(key) is not None]
            location = "skill_spec.output_schema.result_contract"
            if fields and any(message.startswith(location + ":") or message.startswith(location + ".") for message in blocking):
                keep = "kind、description"
                if contract["kind"] == "json":
                    keep += "、required_keys（非空）；仅导出表格时可加 export_formats，且 required_keys 必须为 columns、rows"
                blocking.append(f"{location}: 结果类型为 {contract['kind']} 时不需要以下检查类字段：{'、'.join(fields)}；"
                                f"请删除这些字段，只保留该类型需要的字段：{keep}。不要补充检查类字段，也不要改换结果类型。")
                if issue_details is not None:
                    issue_details.append(dict(code="authoring_candidate_shape_invalid", location=location,
                        rule_label="字段结构约束", message=blocking[-1]))
        return blocking
    # Keep authoring defaults visible in the reviewable candidate. Validation
    # alone would discard the schema-normalized plan in conversational creation.
    if validated.skill_spec is not None:
        if canonicalize:
            # The deterministic bridge freezes the owner's normalized DTO once;
            # saved/reopened declarations must not acquire different defaults.
            candidate['skill_spec'] = validated.skill_spec.model_dump(by_alias=True)
        from app.services.per_check_packet_contract import CONTENT_FIELDS
        for key in dict.fromkeys(('template', 'material_plan', 'evidence_requirements', 'conclusion_terms', 'conclusion_format', *CONTENT_FIELDS, *WRITING_FIELDS)):
            value = validated.skill_spec.model_dump().get(key)
            if value is not None and (key in candidate['skill_spec'] or bool(value)):
                candidate['skill_spec'][key] = deepcopy(value)
    spec = candidate.get("skill_spec") or {}
    if spec.get("runtime_mode") == "deep_agent":
        from app.services.general_authoring_service import _validate_bundle_files

        try:
            _validate_bundle_files([dict(item) for item in (spec.get("bundle_files") or [])])
        except ValueError as exc:
            blocking.append(str(exc))
    return blocking


def candidate_validation_warnings(candidate: dict[str, Any], *, session: dict[str, Any]) -> list[dict[str, str]]:
    """Advisory only; the declaration is structured, never inferred from prose."""
    from app.services.patient_record_result_contract import REPORT_FORMAT_NOTICE
    from app.services.patient_record_skill_input import schema_fields

    spec = candidate.get("skill_spec") or {}
    warnings = []
    warnings.extend({"code": "authoring_optional_detail", "message": q}
                    for q in candidate.get("open_questions") or [] if isinstance(q, str) and q.strip())
    if any(f.get('type') == 'encounter' for f in schema_fields(spec)):
        warnings.append(dict(REPORT_FORMAT_NOTICE))
    resources = candidate.get("resources")
    if not isinstance(resources, list):
        resources = session.get("resources") or []
    warnings.extend(dict(code='reference_readiness_warning', message=w)
        for resource in resources if isinstance(resource, dict) for w in resource.get('warnings', []))
    has_source = any(item.get("role") == "reference" and item.get("file_id") for item in resources if isinstance(item, dict))
    if spec.get("evidence_required") is True and not has_source:
        warnings.append({"code": "evidence_source_missing", "message": "草稿要求引用外部依据（指南、规范或说明书），但未绑定知识来源；运行时依据将无法核实"})
    return warnings


def candidate_workflow_format(candidate: Any) -> str:
    """Which Workflow contract a candidate snapshot belongs to.

    Missing format identifies a legacy snapshot so every authoring writer can
    reject it. It never opts a candidate into V1 editing or conversion.
    """
    spec = (candidate or {}).get("workflow_spec") if isinstance(candidate, dict) else None
    if not isinstance(spec, dict):
        return GENERAL_WORKFLOW_FORMAT
    declared = str(spec.get("format") or "")
    if declared:
        return declared
    definition = spec.get("workflow_definition")
    if isinstance(definition, dict) and str(definition.get("format") or "") == GENERAL_WORKFLOW_V2_FORMAT:
        return GENERAL_WORKFLOW_V2_FORMAT
    return GENERAL_WORKFLOW_FORMAT


def _v2_nodes_of_type(definition: Any, node_type: str) -> list[dict[str, Any]]:
    """Every node of one type, iteration bodies included."""
    found: list[dict[str, Any]] = []

    def scan(nodes: Any) -> None:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            config = node.get("config") if isinstance(node.get("config"), dict) else {}
            if str(node.get("type") or "") == node_type:
                found.append(node)
            if str(node.get("type") or "") == "iteration":
                body = config.get("body") if isinstance(config.get("body"), dict) else {}
                scan(body.get("nodes"))

    scan((definition or {}).get("nodes") if isinstance(definition, dict) else None)
    return found


def _assert_v2_refs_from_catalog(
    conn,
    definition: dict[str, Any],
    *,
    session: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> list[str]:
    """Every opaque ref in the graph must come from a host catalog.

    The V2 compiler already re-resolves ACL, index readiness and connection
    readiness.  This adds the *authoring* half of the contract: a knowledge
    document has to be one the session actually authorised (otherwise Apply
    would never bind it and the published Workflow would retrieve nothing), an
    external operation has to be in the member-safe catalog, and a capability
    has to be one M3 will really run.
    """
    from app.services.general_workflow_v2_service import (
        build_workflow_v2_skill_catalog,
        workflow_v2_write_capable_skill_ids,
    )
    from app.services.managed_external_connection_service import build_operation_catalog

    blocking: list[str] = []

    allowed_docs = _planned_doc_ids(session)
    allowed_collections = _planned_collection_ids(session)
    inherited_scope = str(session.get("operation") or "create") != "create"
    for node in _v2_nodes_of_type(definition, "knowledge_retrieval"):
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        for ref in config.get("scope_refs") or []:
            if not isinstance(ref, dict):
                blocking.append("candidate_invalid: 知识范围格式不正确")
                continue
            kind = str(ref.get("kind") or "")
            ref_id = str(ref.get("id") or "")
            if kind == "document":
                if ref_id not in allowed_docs:
                    blocking.append(f"resource_access_denied: {ref_id or '<empty>'}")
                continue
            if kind == "collection":
                # create picks collections explicitly; revise may only keep the
                # scope the baseline already had, so a revise session can neither
                # be blocked for a legal inherited folder nor quietly widen the
                # published Skill's knowledge reach.
                if ref_id not in allowed_collections:
                    blocking.append(
                        "needs_configuration: "
                        + (
                            f"这个流程原本就没有引用该知识集合（{node.get('id')}）"
                            if inherited_scope
                            else f"知识集合需要先在资源里选好再使用（{node.get('id')}）"
                        )
                    )
                continue
            blocking.append(f"candidate_invalid: 不支持的知识范围类型（{kind or '<empty>'}）")

    operation_refs = {
        (
            str((node.get("config") or {}).get("connection_id") or ""),
            str((node.get("config") or {}).get("operation_id") or ""),
        )
        for node in _v2_nodes_of_type(definition, "external_action")
    }
    if operation_refs:
        catalog = build_operation_catalog(conn)
        available = {
            (str(connection.get("connection_id") or ""), str(operation.get("operation_id") or ""))
            for connection in (catalog.get("connections") or [])
            for operation in (connection.get("operations") or [])
        }
        for pair in sorted(operation_refs - available):
            blocking.append(
                "needs_configuration: 该外部操作当前不可用，请在信息中心配置并检查连接后再使用"
                f"（{pair[1] or '<empty>'}）"
            )

    skill_ids = sorted(
        {
            str((node.get("config") or {}).get("skill_id") or "")
            for node in _v2_nodes_of_type(definition, "skill")
        }
        - {""}
    )
    if skill_ids:
        # Membership first: a child capability must be one this round actually
        # offered.  "The resolver can reach it" is not the contract — a model or
        # a hand-written candidate must not be able to guess an id that was
        # never shown and have it accepted because it happens to be read-only.
        catalog = {
            str(item.get("skill_id") or ""): item
            for item in build_workflow_v2_skill_catalog(conn, user_id=user_id, is_admin=is_admin)
        }
        blocked = workflow_v2_write_capable_skill_ids(
            conn, skill_ids=skill_ids, user_id=user_id, is_admin=is_admin
        )
        for skill_id in skill_ids:
            if skill_id in blocked:
                # M3 refuses this combination at run time; telling the author now is
                # the difference between a fixable draft and a guaranteed failure.
                blocking.append(
                    "unsupported_runtime_capability: 该能力会写入外部系统，不能作为流程步骤调用；"
                    f"请改用「获取外部数据或写入外部系统」步骤（{skill_id}）"
                )
                continue
            entry = catalog.get(skill_id)
            if entry is None or not entry.get("callable"):
                blocking.append(
                    "resource_access_denied: 该能力不在本次可选能力目录中，"
                    f"请从目录里选择（{skill_id}）"
                )
    return blocking


def validate_workflow_v2_candidate(
    conn,
    candidate: dict[str, Any],
    *,
    session: dict[str, Any],
    parent_skill: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> list[str]:
    """Host validator for a ``general_workflow_v2`` candidate.

    Exactly the compiler the canvas, Apply and the runtime use — the authoring
    layer owns no second node contract.  Dependencies are resolved so an
    unreachable document, capability or operation blocks the turn, but bindings
    are deliberately not written: a mid-conversation check must not create a
    Skill-level binding the user never applied.
    """
    from app.services.general_workflow_v2_service import (
        WorkflowV2Error,
        compile_workflow_v2_for_version,
    )

    workflow_spec = candidate.get("workflow_spec")
    if not isinstance(workflow_spec, dict):
        return ["candidate_invalid: workflow_spec is required"]
    if not str(candidate.get("display_name") or "").strip():
        return ["candidate_invalid: display_name is required"]
    if not str(candidate.get("description") or "").strip():
        # The manual contract requires it, so the conversational path has to as
        # well — otherwise a chat-built draft could not be saved from the canvas.
        return ["candidate_invalid: description is required"]
    definition = deepcopy(workflow_spec.get("workflow_definition") or {})
    try:
        status, messages, normalized = compile_workflow_v2_for_version(
            conn,
            parent_skill=parent_skill,
            workflow_definition=definition,
            user_id=user_id,
            is_admin=is_admin,
            freeze_dependencies=True,
            ensure_bindings=False,
        )
    except WorkflowV2Error as exc:
        return [f"{exc.code}: {exc.message}"]
    blocking = [
        f"{item.get('code')}: {item.get('message')}" for item in (messages or [])
    ] if status == "error" else []
    blocking.extend(
        _assert_v2_refs_from_catalog(
            conn, normalized, session=session, user_id=user_id, is_admin=is_admin
        )
    )
    return blocking


# ---------------------------------------------------------------------------
# Baseline projection
# ---------------------------------------------------------------------------


_AUTHORING_FIELD_TYPES = frozenset({"text", "number", "textarea", "select", "date", "switch", "encounter"})
_AUTHORING_FIELD_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
#: Used only when a historical version declares no usable input field at all.
#: Conservative and visible: one required free-text input, never an invented
#: structured contract.
_BASELINE_FALLBACK_INPUT_FIELD = {
    "key": "input_text",
    "label": "输入内容",
    "type": "textarea",
    "required": True,
    "description": "历史版本未声明输入字段，平台按最小可运行契约补齐一个必填输入。",
}
_BASELINE_FALLBACK_RESULT_CONTRACT = {
    "kind": "text",
    "description": "历史版本未声明结果契约，按纯文本结果处理。",
    "required_keys": [],
}


def _projected_field(raw: Any) -> dict[str, Any] | None:
    """Project one historical field onto the editable `AuthoringField` contract.

    Unsupported/host-only keys are dropped rather than carried through, and a
    field whose key cannot be represented is dropped rather than renamed.
    """
    if not isinstance(raw, dict):
        return None
    key = str(raw.get("key") or raw.get("name") or "").strip()
    valid_key = bool(key) and len(key) <= 4000 if raw.get('decision_input') else bool(_AUTHORING_FIELD_KEY.fullmatch(key)) and len(key) <= 64
    if not valid_key:
        return None
    field_type = str(raw.get("type") or "text")
    if field_type not in _AUTHORING_FIELD_TYPES:
        field_type = "text"
    options: list[dict[str, str]] = []
    for option in raw.get("options") or []:
        if isinstance(option, str) and option.strip():
            text = option.strip()
            options.append({"label": text, "value": text})
        elif isinstance(option, dict):
            label = str(option.get("label") or option.get("value") or "").strip()
            value = str(option.get("value") or option.get("label") or "").strip()
            if label and value:
                options.append({"label": label, "value": value})
    if field_type == "select" and not options:
        # A select with no representable options is not editable input; degrade
        # to free text instead of dropping the field the version really has.
        field_type = "text"
    field: dict[str, Any] = {
        "key": key,
        "label": (str(raw.get("label") or "").strip() or key),
        "type": field_type,
        "required": bool(raw.get("required")),
    }
    description = str(raw.get("description") or "").strip()
    if description:
        field["description"] = description
    if field_type == "select":
        field["options"] = options
    for name in ('decision_input', 'step', 'format'):
        if raw.get(name) is not None:
            field[name] = raw[name]
    return field


def _projected_fields(raw: Any) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in (raw if isinstance(raw, list) else []):
        field = _projected_field(item)
        if field is None or field["key"] in seen:
            continue
        seen.add(field["key"])
        fields.append(field)
    return fields


def _projected_input_schema(raw: Any) -> dict[str, Any]:
    schema = raw if isinstance(raw, dict) else {}
    fields = _projected_fields(schema.get("fields"))
    if not fields:
        return {"source": "prompt_editor", "fields": [dict(_BASELINE_FALLBACK_INPUT_FIELD)]}
    if not any(field["required"] for field in fields):
        # The editable contract needs one required input; promoting the first
        # field is deterministic and visible in the candidate view and diff.
        fields[0] = {**fields[0], "required": True}
    return {"source": "prompt_editor", "fields": fields}


def _projected_model_config(raw: Any) -> dict[str, Any]:
    """Keep only the two supported knobs, and only inside their allowed range."""
    value = raw if isinstance(raw, dict) else {}
    projected: dict[str, Any] = {}
    temperature = value.get("temperature")
    if isinstance(temperature, (int, float)) and not isinstance(temperature, bool) and 0 <= float(temperature) <= 2:
        projected["temperature"] = temperature
    max_tokens = value.get("max_tokens")
    if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and 200 <= max_tokens <= 4096:
        projected["max_tokens"] = max_tokens
    return projected


def _projected_result_contract(raw: Any, *, check_runner=None) -> dict[str, Any]:
    """Keep a real authoring contract; otherwise fall back to text.

    A historical version's output JSON Schema is *not* evidence that the skill
    must return JSON, so it is never turned into `kind=json` + `required_keys`:
    that would invent a runtime gate the baseline never had and make every run
    of the revised version fail.
    """
    from app.schemas.general_authoring import ResultContract

    if isinstance(raw, dict) and raw:
        try:
            return ResultContract.model_validate(raw, context={'check_runner': check_runner}).model_dump()
        except ValidationError:
            pass
    return dict(_BASELINE_FALLBACK_RESULT_CONTRACT)


def _projected_output_schema(raw: Any, *, check_runner=None) -> dict[str, Any]:
    schema = raw if isinstance(raw, dict) else {}
    return {
        "source": "prompt_editor",
        "fields": _projected_fields(schema.get("fields")),
        "model_config": _projected_model_config(schema.get("model_config")),
        "result_contract": _projected_result_contract(schema.get("result_contract"), check_runner=check_runner),
        **({'author_shape': deepcopy(schema['author_shape'])} if schema.get('author_shape') is not None else {}),
    }


def project_baseline_snapshot(conn, *, skill_id: str, version_id: str, user_id: str, is_admin: bool) -> dict[str, Any]:
    """Project an exact existing Version into an editable candidate snapshot."""
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.execution_profile, s.owner_user_id, s.updated_by,
               s.visibility_scope, s.status,
               sv.skill_version_id, sv.runtime_mode, sv.execution_protocol, sv.is_published,
               sv.clinical_intent, sv.logic_notes, sv.input_schema_json, sv.output_schema_json,
               sv.compiled_dsl_json, sv.bundle_root_path, sv.package_id, sv.agent_policy_json,
               sv.authoring_meta_json, sv.skill_config_json, sv.tool_runtime_tools_json
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise AuthoringError("base_version_conflict", "baseline version not found")
    if str(row.get("execution_profile") or "") != "general_flexible":
        raise AuthoringError("unsupported_runtime_capability", "only general_flexible can be revised")
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise AuthoringError("resource_access_denied", "baseline is not owned by the caller")
    from app.services.managed_workflow import reject_independent_edit
    try:
        reject_independent_edit(row)
    except ValueError as exc:
        raise AuthoringError('workspace_workflow_edit_in_workspace', '请在创建助手中修改此流程') from exc

    runtime_mode = str(row.get("runtime_mode") or "default")
    input_schema = loads_json(row.get("input_schema_json"), {}) or {}
    output_schema = loads_json(row.get("output_schema_json"), {}) or {}

    bundle_state = None
    workflow_format: str | None = None
    if runtime_mode == "workflow":
        definition = loads_json(row.get("compiled_dsl_json"), {}) or {}
        workflow_format = str(definition.get("format") or "")
        if workflow_format == GENERAL_WORKFLOW_V2_FORMAT:
            from app.services.general_workflow_v2_service import (
                normalize_workflow_v2_definition,
                workflow_v2_enabled,
            )

            if not workflow_v2_enabled():
                raise AuthoringError("workflow_v2_disabled", "general_workflow_v2 is disabled")
            normalized = normalize_workflow_v2_definition(definition)
            # The baseline's frozen manifest belongs to the exact published
            # Version; a new candidate re-freezes from its own config, so it is
            # dropped rather than carried into an editable draft.
            normalized["frozen_dependencies"] = None
            snapshot = {
                "object_type": "workflow",
                "display_name": str(row.get("skill_name") or ""),
                "description": str(row.get("clinical_intent") or ""),
                "workflow_spec": {
                    "format": GENERAL_WORKFLOW_V2_FORMAT,
                    "workflow_definition": normalized,
                },
                "environment_requirements": _projected_environment(row),
            }
            from app.services.evidence_floor_service import evidence_config
            for key in ('evidence_requirements', 'conclusion_terms', 'conclusion_format', 'batch_report'):
                config = {**evidence_config(dict(row)), **({'batch_report': output_schema['batch_report']} if output_schema.get('batch_report') else {})}
                if config.get(key) is not None:
                    snapshot['workflow_spec'][key] = deepcopy(config[key])
        elif workflow_format == GENERAL_WORKFLOW_FORMAT:
            raise AuthoringError("workflow_v1_authoring_unsupported", LEGACY_WORKFLOW_MESSAGE)
        else:
            # No V1 → V2 conversion and no unknown format: the exact baseline
            # format decides the whole session, or the session does not start.
            raise AuthoringError(
                "unsupported_runtime_capability",
                f"unsupported workflow format: {workflow_format or '<empty>'}",
            )
    elif runtime_mode in ALLOWED_RUNTIME_MODES:
        spec: dict[str, Any] = {
            "runtime_mode": runtime_mode,
            # Historical versions predate the authoring contract: unsupported and
            # host-only field/model_config keys are filtered out, a missing input
            # contract gets one explicit required input, and a missing result
            # contract becomes text.  Saved versions may also contain host-owned
            # projection metadata such as skill_meta, which is not editable
            # authoring input and must not show up as a false deletion.
            "input_schema": _projected_input_schema(input_schema),
            "output_schema": _projected_output_schema(output_schema, check_runner=(loads_json(row.get("skill_config_json"), {}) or {}).get("check_runner")),
        }
        if runtime_mode == "default":
            spec["prompt_template"] = str(row.get("logic_notes") or "")
            spec["bundle_files"] = []
        else:
            system_prompt = str(row.get("logic_notes") or "").strip()
            if not system_prompt:
                raise AuthoringError("unsupported_runtime_capability", "deep_agent baseline has no system prompt")
            frozen = _freeze_version_bundle(conn, row)
            bundle_state = frozen.state()
            bundle_files = [{"path": p, "content": text} for p, text in frozen.text_projection]
            spec["system_prompt"] = system_prompt
            spec["execution_protocol"] = str(row.get("execution_protocol") or "code_block_v1")
            spec["bundle_files"] = bundle_files
        # The baseline's own managed binding, projected so a revise can see it,
        # keep it or drop it — and so "unchanged" really means unchanged. Only
        # the two ids are projected; everything else about an operation belongs
        # to the information centre's connection.
        authoring_meta = loads_json(row.get("authoring_meta_json"), {}) or {}
        spec["evidence_required"] = authoring_meta.get("evidence_required") is True
        from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
        spec["tool_runtime_tools"] = (load_tool_runtime_tools(row.get("tool_runtime_tools_json")) or {}).get("enabled_tools", [])
        baseline_config = loads_json(row.get("skill_config_json"), {}) or {}
        from app.services.per_check_packet_contract import CONTENT_FIELDS
        for key in dict.fromkeys(("template", "material_plan", "evidence_requirements", "conclusion_terms", "conclusion_format", "check_runner", *CONTENT_FIELDS, *WRITING_FIELDS)):
            if key in baseline_config:
                spec[key] = deepcopy(baseline_config[key])
        spec["external_operations"] = candidate_external_operations(
            {"skill_spec": {"external_operations": (baseline_config or {}).get("external_operations")}}
        )
        snapshot = {
            "object_type": "skill",
            "display_name": str(row.get("skill_name") or ""),
            "description": str(row.get("clinical_intent") or ""),
            "skill_spec": spec,
            "environment_requirements": _projected_environment(row),
        }
    else:
        raise AuthoringError("unsupported_runtime_capability", f"runtime_mode={runtime_mode}")

    return {
        "snapshot": snapshot,
        **({"bundle_asset_state": bundle_state} if bundle_state else {}),
        "base": {
            "skill_id": skill_id,
            "version_id": version_id,
            "snapshot_hash": snapshot_hash(snapshot),
            "runtime_mode": runtime_mode,
            "workflow_format": workflow_format if runtime_mode == "workflow" else None,
            "was_active_published": bool(row.get("is_published")),
            "skill_name": str(row.get("skill_name") or ""),
            "owner_user_id": owner,
            "visibility_scope": str(row.get("visibility_scope") or "user"),
        },
    }


def _projected_environment(version_row: dict[str, Any]) -> list[dict[str, Any]]:
    """Read back the non-sensitive environment declarations stored at Apply time."""
    from app.schemas.general_authoring import EnvironmentRequirement

    meta = loads_json(version_row.get("authoring_meta_json"), {}) or {}
    if not isinstance(meta, dict):
        return []
    projected: list[dict[str, Any]] = []
    for item in meta.get("environment_requirements") or []:
        if not isinstance(item, dict):
            continue
        try:
            projected.append(EnvironmentRequirement.model_validate(item).model_dump())
        except Exception:  # noqa: BLE001
            # A stored declaration that no longer passes the secret rules is
            # dropped rather than surfaced back into an editable candidate.
            continue
    return projected


def version_declarations(version_row):
    """The exact Version's runtime declarations that its package manifest must agree with."""
    config = loads_json(version_row.get("skill_config_json"), {}) or {}
    meta = loads_json(version_row.get("authoring_meta_json"), {}) or {}
    from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
    # skill_meta is host projection metadata the importer adds next to the
    # package's own output_schema; it is never a package declaration.
    output_schema = {k: v for k, v in (loads_json(version_row.get("output_schema_json"), {}) or {}).items() if k != "skill_meta"}
    return {"execution_protocol": version_row.get("execution_protocol") or "code_block_v1",
            "agent_policy": loads_json(version_row.get("agent_policy_json"), {}) or {},
            "input_schema": loads_json(version_row.get("input_schema_json"), {}) or {},
            "output_schema": output_schema,
            "skill_config": config, "template": config.get("template"), "material_plan": config.get("material_plan"),
            "evidence_required": meta.get("evidence_required", False),
            "tool_runtime_tools": (load_tool_runtime_tools(version_row.get("tool_runtime_tools_json")) or {}).get("enabled_tools", [])}


def _freeze_version_bundle(conn, version_row):
    from pathlib import Path
    from app.services.authoring_bundle_asset_service import freeze_bundle, BundleAssetError
    from app.services.skill_service import _resolve_version_bundle_root
    from app.services.skill_snapshot_service import get_version_snapshot, _version_snapshot_dir

    declarations = version_declarations(version_row)
    try:
        skill_id, version_id = version_row['skill_id'], version_row['skill_version_id']
        if version_row.get('is_published'):
            snapshot = get_version_snapshot(skill_id, version_id)
            if snapshot is not None:
                return freeze_bundle(_version_snapshot_dir(skill_id, version_id) / 'bundle', skill_id=skill_id,
                    version_id=version_id, source_kind='exact_snapshot', declarations=declarations,
                    snapshot_files=snapshot['bundle_files'])
            if _version_snapshot_dir(skill_id, version_id).exists():
                raise BundleAssetError('asset_snapshot_manifest_invalid')
        root = _resolve_version_bundle_root(conn, dict(version_row))
        if not root:
            raise AuthoringError('unsupported_runtime_capability', 'deep_agent baseline has no bundle')
        return freeze_bundle(Path(root), skill_id=skill_id, version_id=version_id, declarations=declarations)
    except BundleAssetError as exc:
        raise AuthoringError(exc.code, str(exc)) from exc
    except AuthoringError:
        raise
    except (OSError, ValueError, KeyError) as exc:
        raise AuthoringError("asset_snapshot_manifest_invalid", str(exc)) from exc


def _read_bundle_files(conn, version_row: dict[str, Any]) -> list[dict[str, Any]]:
    return [{'path': p, 'content': t} for p, t in _freeze_version_bundle(conn, version_row).text_projection]


def _bundle_candidate_errors(session, candidate):
    from app.services.authoring_bundle_asset_service import validate_text_candidate, BundleAssetError
    if 'bundle_assets' in candidate or 'bundle_asset_state' in candidate or 'operations' in candidate:
        return ['asset_candidate_host_state_forbidden']
    state = session.get('bundle_asset_state')
    if not state:
        if session.get('operation') == 'revise' and (session.get('base') or {}).get('runtime_mode') == 'deep_agent':
            return ['asset_session_reopen_required: 请重新建立修订会话；旧会话没有完整文件清单。']
        return []
    try:
        validate_text_candidate(asset_summary(state), candidate)
    except BundleAssetError as exc:
        return [str(exc)]
    return []


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------


def _selected_resources(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The resource plan actually carried by the current candidate.

    ``session['resources']`` is the *authorised catalog* (what the user may pick
    from).  For create sessions the candidate holds the chosen subset; revise
    sessions inherit skill-level bindings read-only.
    """
    if session.get('brief') or str(session.get("operation") or "create") != "create":
        return session.get("resources") or []
    current = session.get("current_valid_snapshot")
    if isinstance(current, dict) and isinstance(current.get("resources"), list):
        return current["resources"]
    return session.get("resources") or []


def _authorized_subset(session: dict[str, Any], requested: Any) -> list[dict[str, Any]]:
    """Keep only catalog entries; an unknown file_id is a hard failure."""
    catalog = {
        str(item.get("file_id")): item
        for item in (session.get("resources") or [])
        if isinstance(item, dict) and item.get("file_id")
    }
    if requested is None:
        return list(catalog.values())
    if not isinstance(requested, list):
        raise AuthoringError("candidate_invalid", "resources must be a list")
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in requested:
        if not isinstance(item, dict):
            raise AuthoringError("candidate_invalid", "resource entries must be objects")
        file_id = str(item.get("file_id") or "")
        allowed = catalog.get(file_id)
        if allowed is None:
            raise AuthoringError("resource_access_denied", file_id or "<empty>")
        if str(item.get("role") or allowed.get("role")) != str(allowed.get("role")):
            raise AuthoringError("resource_access_denied", f"role is host-owned for {file_id}")
        if file_id in seen:
            continue
        seen.add(file_id)
        selected.append(dict(allowed))
    if session.get('brief') and set(catalog) != seen:
        raise AuthoringError('candidate_invalid', '不能丢弃需求卡已确认的资料；请返回需求卡调整并重新确认。')
    return selected


_PUBLIC_BASE_FIELDS = ("skill_id", "version_id", "runtime_mode", "workflow_format", "was_active_published", "skill_name")


def _public_diff(diff: Any) -> dict[str, Any] | None:
    if not isinstance(diff, dict):
        return None
    entries = list(diff.get("entries") or [])
    total = len(entries)
    return {**diff, "entries": entries[:200], "total": total,
            "truncated": total > 200,
            **({"entries_all": entries} if total > 200 else {})}


def _public_trace(trace: Any) -> dict[str, Any]:
    entries = list(trace or [])
    total = len(entries)
    return {"tool_trace": entries[:32], "tool_trace_total": total,
            "tool_trace_truncated": total > 32,
            **({"tool_trace_all": entries} if total > 32 else {})}


# 2026-10-05 qwen3.8-27b lookup probe: 56,643 actual input tokens passed,
# 113,242 failed. 40k estimated history/request tokens leaves headroom for
# system prompts, catalogs, current candidates and subsequent tool results.
# This is a history selection budget, not a claim about total model capacity.
AUTHORING_HISTORY_TOKEN_BUDGET = 40000


def _model_conversation(conversation: Any, *, message: str = "") -> list[dict[str, str]]:
    history = [{"role": entry["role"], "content": entry["content"]}
               for entry in _public_conversation(conversation)]
    budget_chars = AUTHORING_HISTORY_TOKEN_BUDGET * 2 - len(message)

    def fits(entries: list[dict[str, str]]) -> bool:
        # Include the JSON envelope in the requested 0.5 * characters estimate.
        return len(json.dumps(entries, ensure_ascii=False)) <= budget_chars

    if fits(history):
        return history
    first_user = next((i for i, entry in enumerate(history) if entry["role"] == "user"), None)
    prefix = history[:first_user + 1] if first_user is not None else []
    start = len(prefix)

    def projected(end: int) -> list[dict[str, str]]:
        if end == start:
            return history
        marker = {"role": "system", "content": f"已省略 {end - start} 条（第 {start + 1}–{end} 条）；完整对话可从会话中查看。"}
        return prefix + [marker] + history[end:]

    # Longest contiguous recent suffix that fits, always preserving the first
    # user requirement. No substring slicing and no nondeterministic summary.
    for end in range(start + 1, len(history) + 1):
        selected = projected(end)
        if fits(selected):
            return selected
    raise AuthoringError("candidate_invalid", "最早需求与本轮输入超过上下文预算；请分段发送或另开会话。")


def _public_base(base: Any) -> dict[str, Any] | None:
    """Drop owner, visibility and snapshot_hash: display fields only."""
    if not isinstance(base, dict):
        return None
    return {key: base.get(key) for key in _PUBLIC_BASE_FIELDS}


def _public_conversation(conversation: Any) -> list[dict[str, Any]]:
    """Internal system events stay server-side; failures surface via active_turn."""
    if not isinstance(conversation, list):
        return []
    return [
        {
            "role": str(entry.get("role") or ""),
            "content": str(entry.get("content") or ""),
            **(_public_trace(entry.get("tool_trace")) if entry.get("tool_trace") else {}),
        }
        for entry in conversation
        if isinstance(entry, dict) and str(entry.get("role") or "") in {"user", "assistant"}
    ]


def _public_session(session: dict[str, Any]) -> dict[str, Any]:
    """Only public derived fields leave the service.

    Registry identifiers (provider/model/config/api-base fingerprint) are
    deliberately reduced to booleans: a member-facing draft response is not an
    admin view of the Model Registry.
    """
    provenance = session.get("authoring_model_provenance")
    return {
        "session_id": session.get("session_id"),
        "request_id": session.get("request_id"),
        "object_type": session.get("object_type"),
        "operation": session.get("operation"),
        "workflow_format": session.get("workflow_format"),
        "state": session.get("state"),
        "revision": int(session.get("revision") or 0),
        "base": _public_base(session.get("base")),
        "current": session.get("current_valid_snapshot"),
        "can_undo": session.get("previous_valid_snapshot") is not None,
        "last_diff": _public_diff(session.get("last_diff")),
        "validation": session.get("validation"),
        "conversation": _public_conversation(session.get("conversation")),
        "active_turn": session.get("active_turn"),
        "apply_result": session.get("apply_result"),
        "authoring_route_ready": isinstance(provenance, dict) and bool(provenance.get("model_id")),
        "runtime_model_ready": bool(session.get("runtime_model_ready", False)),
        "resources": _selected_resources(session),
        "available_resources": session.get("resources") or [],
        "collections": session.get("collections") or [],
        "brief": session.get("brief"),
        "brief_phase": session.get("brief_phase"),
        "coverage": session.get("coverage"),
        **({"bundle_assets": asset_summary(session["bundle_asset_state"])} if session.get("bundle_asset_state") else {}),
        "resource_mode": "editable" if session.get("operation") == "create" else "inherited_readonly",
    }


def create_session(
    conn,
    *,
    payload: dict[str, Any],
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
    form_source: dict | None = None,
    form_session_id: str | None = None,
) -> dict[str, Any]:
    """Create a session.  Never calls the model and never writes a business row."""
    if form_source:
        from app.services import authoring_form_service as forms
        forms.reject_question_source(conn, form_source, user_id, is_admin=is_admin)
    session_store = store or GeneralAuthoringDraftStore()
    object_type = str(payload.get("object_type") or "")
    operation = str(payload.get("operation") or "create")
    if object_type not in {"skill", "workflow"} or operation not in {"create", "revise"}:
        raise AuthoringError("candidate_invalid", "unsupported object_type/operation")

    if len(str(payload.get("description") or "")) > AUTHORING_MAX_MESSAGE_CHARS:
        raise AuthoringError("candidate_invalid", AUTHORING_MESSAGE_TOO_LONG)

    # Reject an unsupported baseline before model readiness can hide the
    # actionable format error. Projection is read-only and still enforces ACL.
    projected = None
    if operation == "revise":
        base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
        skill_id, version_id = str(base.get("skill_id") or ""), str(base.get("version_id") or "")
        if not skill_id or not version_id:
            raise AuthoringError("base_version_conflict", "revise requires skill_id and version_id")
        if payload.get('resources') or payload.get('collections'):
            raise AuthoringError('resource_change_requires_new_object', '绑定资料属于整个 skill，改造版本继承已有绑定；请在编辑器的绑定资料区调整。')
        projected = project_baseline_snapshot(conn, skill_id=skill_id, version_id=version_id, user_id=user_id, is_admin=is_admin)

    deterministic_bridge = bool(form_source and form_source.get('runtime_bridge'))
    resolved = None if deterministic_bridge else _resolve_route(conn)
    if not deterministic_bridge and not route_is_available(conn, resolved):
        raise AuthoringError("route_unavailable")

    session: dict[str, Any] = {
        "session_id": f"gas_{uuid.uuid4().hex}",
        "request_id": str(payload.get("request_id") or ""),
        "object_type": object_type,
        "operation": operation,
        "state": "ready",
        "revision": 0,
        "current_valid_snapshot": None,
        "previous_valid_snapshot": None,
        "last_diff": None,
        "validation": {"blocking": [], "checked": "not_run"},
        "conversation": [],
        "active_turn": None,
        "apply_result": None,
        "authoring_model_provenance": ({"compiler": form_source["runtime_bridge"]["schema_version"]} if deterministic_bridge else route_provenance(conn, resolved)),
        "base": None,
        "resources": [],
        "collections": [],
        "initial_description": str(payload.get("description") or ""),
        # Computed, never assumed: Apply requires a usable runtime route, so the
        # UI must be able to block before the user builds a whole draft.
        "runtime_model_ready": _runtime_model_ready(conn),
    }

    if payload.get("brief_choices"):
        from app.services.skill_brief import make_brief, digest
        catalog = _brief_catalog(conn, user_id=user_id, is_admin=is_admin)
        session["brief"] = make_brief(session["initial_description"], payload["brief_choices"], catalog,
                                     resources=payload.get("resources"), collections=payload.get("collections"))
        if session["brief"]["route"]["object_type"] != object_type:
            raise AuthoringError("candidate_invalid", "需求路径与会话不一致，请重新选择。")
        session["brief_phase"] = "review"
        session["brief_input_hash"] = digest({k: payload.get(k) for k in ("description", "brief_choices", "resources", "collections")})

    if operation == "create":
        from app.services.general_authoring_service import _resolve_collections, _resolve_resources

        if object_type == "workflow":
            from app.services.general_workflow_v2_service import workflow_v2_enabled

            if not workflow_v2_enabled():
                raise AuthoringError("workflow_v2_disabled", "流程创作未启用，请启用 V2 后新建")
            session["workflow_format"] = GENERAL_WORKFLOW_V2_FORMAT
        raw_resources = [dict(item) for item in (payload.get("resources") or [])]
        if raw_resources:
            session["resources"] = _resolve_resources(
                conn, resources=raw_resources, user_id=user_id, is_admin=is_admin
            )
        raw_collections = [dict(item) for item in (payload.get("collections") or [])]
        if raw_collections:
            if session.get("workflow_format") != GENERAL_WORKFLOW_V2_FORMAT:
                # Only the V2 knowledge step takes a collection scope.
                raise AuthoringError("candidate_invalid", "collections require general_workflow_v2")
            session["collections"] = _resolve_collections(
                conn, collections=raw_collections, user_id=user_id, is_admin=is_admin
            )
    else:
        base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
        skill_id = str(base.get("skill_id") or "")
        version_id = str(base.get("version_id") or "")
        if not skill_id or not version_id:
            raise AuthoringError("base_version_conflict", "revise requires skill_id and version_id")
        snapshot = projected["snapshot"]
        if snapshot.get("object_type") != object_type:
            raise AuthoringError("candidate_invalid", "object_type does not match the baseline")
        session["base"] = projected["base"]
        if projected.get("bundle_asset_state"):
            session["bundle_asset_state"] = projected["bundle_asset_state"]
        session["workflow_format"] = projected["base"].get("workflow_format")
        session["current_valid_snapshot"] = snapshot
        session["revision"] = 1
        # skill-level bindings are inherited read-only; the draft may display but
        # never edit them, because they are shared with the published version.
        session["resources"] = _inherited_resources(conn, skill_id=skill_id)
        # Same rule for collections: the baseline's own knowledge scope stays
        # usable, and nothing may be added to it through a revise.
        session["collections"] = _baseline_collection_ids(snapshot)
        # revision 1 is a *projection*, not a validated candidate.  Run the same
        # host validator now so a baseline the contract cannot represent shows
        # its real blocking items and cannot be applied straight through.
        #
        # These messages stay verbatim on purpose: they describe an exact Version
        # the user already owns, they name contract field paths rather than the
        # candidate's own values, and the author needs them to know which part of
        # a legacy Version the editor cannot represent.  The round-level
        # publication boundary (``_public_blocking``) is the one that faces
        # untrusted per-turn input.
        session["validation"] = {
            "blocking": validate_candidate_for_session(
                conn, session=session, candidate=snapshot, user_id=user_id, is_admin=is_admin,
            ),
            "warnings": candidate_validation_warnings(snapshot, session=session),
            "checked": "baseline",
        }

    if form_source is not None:
        session['form_source'] = deepcopy(form_source)
        session['session_id'] = form_session_id
        stored = session_store.restore_form_session(user_id=user_id, session=session)
    else:
        stored = session_store.create_session(user_id=user_id, request_id=session["request_id"], session=session)
    return _public_session(stored)


def _inherited_resources(conn, *, skill_id: str) -> list[dict[str, Any]]:
    from app.core.database import fetch_all

    rows = fetch_all(
        conn,
        """
        SELECT b.doc_id, b.binding_role, d.doc_title, d.index_status, d.is_searchable, f.original_name
        FROM skill_kb_bindings b
        LEFT JOIN kb_documents d ON d.doc_id = b.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE b.skill_id = %s AND COALESCE(b.enabled, TRUE) IS TRUE
        ORDER BY b.doc_id
        """,
        (skill_id,),
    )
    return [
        {
            "doc_id": str(row.get("doc_id") or ""),
            "role": str(row.get("binding_role") or "reference"),
            "display_name": str(row.get("original_name") or row.get("doc_title") or ""),
            "index_status": row.get("index_status"),
            "searchable": bool(row.get("is_searchable")),
            "editable": False,
        }
        for row in rows
    ]


def _binding_readback(conn, public, *, user_id):
    skill_id = (public.get('apply_result') or {}).get('skill_id') or (public.get('base') or {}).get('skill_id')
    if skill_id:
        from app.services.file_binding_service import list_file_bindings
        from app.core.database import fetch_one
        actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (user_id,)) or {}
        bound = list_file_bindings(conn, skill_id=skill_id, user_id=user_id, is_admin=actor.get('role') == 'admin')
        public['bound_resources'] = [dict(doc_id=r['doc_id'], display_name=r.get('file_name') or r.get('doc_title') or r['doc_id'])
            for r in bound if r.get('enabled') and (r.get('binding_role') or 'reference') == 'reference']
    return public


def get_session(conn, *, session_id: str, user_id: str, store: GeneralAuthoringDraftStore | None = None) -> dict[str, Any]:
    session_store = store or GeneralAuthoringDraftStore()
    return _binding_readback(conn, _public_session(session_store.get_session(user_id=user_id, session_id=session_id)), user_id=user_id)


# ---------------------------------------------------------------------------
# Turn execution
# ---------------------------------------------------------------------------


_SKILL_SYSTEM_PROMPT = """你是 yxdp2 平台受控的能力构建助手。你只能通过给定的函数工具修改一个临时候选草稿。

硬性规则：
- 只允许 runtime_mode 为 default 或 deep_agent。default 用 prompt_template；deep_agent 用 system_prompt + execution_protocol。创建 deep_agent 时必须至少写入一个包内文件；改造时宿主继承完整基线目录，辅助文本投影为空也可只改正文，不要生成占位脚本。
- 不要为 Prompt 型 Skill 生成占位脚本。
- 普通上传文件的脚本处理与文件交付已有 deep_agent 路径（可用 code_block_v1 或 tool_runtime_v1，由现行候选 validator 校验）：result_contract.kind=file，system_prompt 写清调用包内脚本与交付文件的方法，并用 upsert_bundle_file 写入 scripts/ 下的真实脚本。宿主按文件结果契约提供隔离环境的 read_file/write_file/list_files/execute_command；这些是基础运行工具，不是 tool_runtime_tools 可选的病历/知识工具，也不要求样板或外部操作。目录没有病历样板或可选工具不能据此拒绝普通文件脚本任务。只能使用 /input、/work、/output，禁止外网、密钥和宿主路径；草稿构建不代表沙箱预检或真实运行已通过。
- 若任务或输出承诺引用外部指南、规范、说明书等依据，set_skill_spec 必须显式设置 evidence_required=true；否则设为 false。未绑定依据资料时不得声称已核实这些依据。
- 你不能设置身份、owner、权限、凭据、Skill 发布版本号或发布状态；这些由平台注入。样板版本只能照目录填写。
- 需要平台当前不支持的工具、外部网络或密钥注入时，不要伪造，直接说明无法支持。
- 需要调用院内系统时，只能用 set_external_operations 从 available_external_operations 里挑 connection_id/operation_id；不得自己写地址、请求头、凭据或任何调用细节。目录里没有的操作一律说明需要信息中心先配置。
- default 与 deep_agent+tool_runtime_v1 才能绑定外部操作；code_block_v1 不行。
- 只修改用户本轮要求变更的内容，其余字段保持原样。
- set_skill_spec 是整个 skill_spec 的替换操作，不是局部 patch；修改既有候选时必须复制 current_candidate.skill_spec 的完整现有值，只改用户点名的字段，并且只调用一次。
- validate_skill_candidate 返回 valid=true 后立即调用 finalize_skill_candidate，不要重复写入或重复校验。
- 若用户要求违反硬性规则，保持候选不变，调用 respond_authoring_turn 说明拒绝原因。不得为了让空候选通过校验而新建替代能力。
- 仅生成草稿时必须调用 finalize_skill_candidate 一次；提问或拒绝时不调用 finalize。

统一目录选择规则：以本轮 v2 entries 的 selectable、精确版本/变体与 binding.selectable_as 为准；可用只是满足前提可接线，不代表真实业务验收通过。unknown、淘汰或不可用绑定不得推荐。当前只有“检查一份病历”有样板；普通用户不能选试用样板或积木。没有样板的其他 Skill 和 Workflow 继续按原方式创建，不要求虚构样板。

病历能力创作通用指南（业务检查范围由用户与其知识资料决定，平台不提供专科规则）：
- 绑定一次就诊的 skill，其最终输出由宿主报告契约规定（encounter_ref/facts/issues/notes/ledger/gaps），skill 不自定义顶层输出字段；真实用药问题写在 issues，范围与无法检查的说明写在 notes，不计问题。已查未见且无原文的说明写 notes，fact_ids 为空，不自建 fact；缺病历材料时写 gaps 的 record_evidence_missing。逐药台账支持 not_applicable，必须给固定 category_code 和短 reason，单列不适用，不计已查或未查。result_contract 使用 kind=patient_record_report，required_keys 留空。
- 仅从 runtime_capability_catalog 的 available=true 项选择 tool_runtime_tools 工具 ID。病历工具需要一个 required=true 的 encounter 输入；encounter 只允许在输入中，运行必须 deep_agent+tool_runtime_v1、evidence_required=true、JSON 结果。
- 用户要检查一份病历时，从本轮 runtime_capability_catalog.templates 的可选样板开始，照它填写专业要点、template 和 material_plan；系统按声明先备材料，你只写判断方法。
- 材料只能从目录的 material_blocks 中选。没有合适材料就说明缺口，不编造积木。先写的材料优先保留；最重要的写前面，指定页原文按需放最后。
- 照样板带入预算，不自己编数字或改样板身份来绕过限制。试用样板仅管理员/开发人员可保存和预览，发布仍需同版本真实试跑和管理员事实核对。
- 分析引用患者事实只写事实 ID（fact_ids 或 {fact:ID}）；原文及字面字段集中放 facts，来源回执来自实际交付的工具，不得从候选清单复制为已核实引用。
- 最终报告只输出宿主报告 JSON 本身，不套 draft/result/data/contract_shape 等外壳，遵守运行时注入的报告结构。
- 所有结论标“待药师审核”；机器引用通过只证明交付与来源身份，不能证明临床正确，不能自报人工批准或发布通过。
"""

_SKILL_SYSTEM_PROMPT = AUTHORING_REPLY_RULES + _SKILL_SYSTEM_PROMPT


def _refuse_unavailable_selection(candidate: dict[str, Any], catalog: dict[str, Any]) -> None:
    """Unavailable catalog bindings are terminal; malformed drafts can be repaired.

    Never echo the validator's candidate-controlled IDs, URLs or error text.
    A missing mandatory declaration is a shape error, not an unsupported goal.
    """
    from app.services.runtime_capability_catalog_service import validate_catalog_selection

    labels = {
        "runtime_adapter_unavailable": "所选运行方式",
        "runtime_tool_unavailable": "所选工具能力",
        "encounter_input_unavailable": "读取所选就诊病历",
        "material_template_unavailable": "所选病历检查样板（当前用户不可选）",
        "material_block_unavailable": "所选材料",
        "workflow_format_unavailable": "所选流程格式",
        "workflow_node_unavailable": "所选流程步骤",
        "workflow_input_unavailable": "所选流程输入",
        "external_operation_unavailable": "所选外部系统操作（需先由信息中心配置）",
        "workflow_skill_unavailable": "所选能力",
        "workflow_resource_unavailable": "所选资料（当前用户不可用）",
    }
    errors = validate_catalog_selection(candidate, catalog)
    missing = list(dict.fromkeys(labels[e.split(":", 1)[0]] for e in errors if e.split(":", 1)[0] in labels))
    if "material_template_invalid:unknown_template_or_version" in errors:
        missing.append("所选样板或版本")
    if missing:
        codes = {e.split(":", 1)[0] for e in errors}
        reason = ("needs_configuration" if "external_operation_unavailable" in codes else
                  "resource_access_denied" if codes & {"workflow_resource_unavailable", "workflow_skill_unavailable"} else
                  "unsupported_runtime_capability")
        # Recommend only the same catalog identity in a supported binding or
        # version. Choosing a merely similar label would silently change intent.
        spec = candidate.get("skill_spec") or candidate
        config = spec.get("skill_config") or spec
        reference = config.get("template")
        identities = {"tool." + t for t in spec.get("tool_runtime_tools", []) if isinstance(t, str)}
        if isinstance(reference, dict) and isinstance(reference.get("id"), str):
            identities.add("template." + reference["id"])
        alternatives = list(dict.fromkeys(
            e["label"] for e in catalog.get("entries", [])
            if e.get("id") in identities and e.get("selectable") and e.get("label")
        ))
        text = "当前平台不支持" + "、".join(missing) + "，本轮未生成草稿。"
        if alternatives:
            text += "最接近的可选方案是“" + "、".join(alternatives) + "”，需要按目录支持的版本和使用条件重新创建；请先确定是否改用。"
        else:
            text += "请调整这项要求后再创建。"
        raise AuthoringReply("refuse", text, reason_code=reason)

def _turn_source_context(session_id: str, user_id: str) -> dict[str, Any]:
    return {
        "source_kind": "sandbox",
        "source_id": f"general_authoring:{session_id}",
        "user_id": user_id,
    }


def _assert_route_stable(conn, session: dict[str, Any]) -> Any:
    """Re-resolve the exact route every turn; drift fails closed."""
    resolved = _resolve_route(conn)
    frozen = session.get("authoring_model_provenance") if isinstance(session.get("authoring_model_provenance"), dict) else {}
    current = route_provenance(conn, resolved)
    if frozen and not legacy_or_current_route_matches(frozen, current):
        raise AuthoringError("authoring_route_changed")
    if not route_is_available(conn, resolved):
        raise AuthoringError("route_unavailable")
    return resolved


def _skill_catalog_model_projection(value: Any) -> Any:
    """Keep selection contracts; acceptance receipts stay on the host."""
    if isinstance(value, dict):
        return {
            key: _skill_catalog_model_projection(item)
            for key, item in value.items()
            if key not in {"acceptance_refs", "consistency_refs", "implementation_hash"}
        }
    if isinstance(value, list):
        return [_skill_catalog_model_projection(item) for item in value]
    return value


def _skill_context_message(
    session: dict[str, Any],
    message: str,
    operation_catalog: dict[str, Any] | None = None,
    runtime_catalog: dict[str, Any] | None = None,
) -> str:
    current = session.get("current_valid_snapshot")
    payload = {
        "operation": session.get("operation"),
        "user_request": message,
        "initial_description": session.get("initial_description"),
        "conversation": _model_conversation(session.get("conversation"), message=message),
        "current_candidate": normalize_snapshot(current) if current else None,
        "available_resources": [
            {"file_id": item.get("file_id"), "role": item.get("role"), "display_name": item.get("display_name")}
            for item in (session.get("resources") or [])
            if item.get("file_id")
        ],
        "resource_editing_allowed": session.get("operation") == "create",
        **({"inherited_bundle_files": [
            {"path": f["path"], "editable": f["editable"]} for f in asset_summary(session["bundle_asset_state"])["files"]
        ], "bundle_inheritance_rule": "省略候选条目会保留基线原文件；删除任何基线文件需要用户直接确认，模型只能撤销自己新增的未落版文本。"}
           if session.get("bundle_asset_state") else {}),
        # The member-safe operation catalog, exactly as the Workflow author sees
        # it: business names, effect and field contracts only. Address, auth
        # method, secret state and host internals are structurally absent from
        # `build_operation_catalog`, so they cannot leak through here.
        "runtime_capability_catalog": _skill_catalog_model_projection(runtime_catalog or {}),
        "available_external_operations": [
            {
                "connection_id": connection.get("connection_id"),
                "connection_display_name": connection.get("display_name"),
                "operations": connection.get("operations") or [],
            }
            for connection in ((operation_catalog or {}).get("connections") or [])
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


def session_workflow_format(session: dict[str, Any]) -> str:
    """The one format this session works in.

    Set by the host at session creation (create) or read off the exact baseline
    (revise). Missing format identifies a legacy session, which is refused
    instead of silently converting its candidate.
    """
    declared = str(session.get("workflow_format") or "")
    return declared or GENERAL_WORKFLOW_FORMAT


def validate_candidate_for_session(
    conn,
    *,
    session: dict[str, Any],
    candidate: dict[str, Any],
    user_id: str,
    is_admin: bool,
    refuse_unavailable: bool = False,
) -> list[str]:
    """One dispatch point for Skill and V2 candidates.

    The format is the session's, never the candidate's claim: a snapshot that
    declares a different (or unknown) format is refused here rather than being
    validated by one contract and stored under another.  Every writer — the
    natural-language turn, ``PUT /candidate`` and Apply — comes through this
    function, so there is one place where the two can disagree.
    """
    source = session.get('form_source')
    if (source or {}).get('runtime_bridge'):
        from app.services.authoring_runtime_bridge import validate_bridge_source
        validate_bridge_source(conn, source, user_id, is_admin=is_admin, candidate=candidate)
    else:
        from app.services.authoring_form_service import reject_question_source
        reject_question_source(conn, source, user_id, is_admin=is_admin)
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog, validate_catalog_selection, catalog_requires_resources
    # Brief freshness must use the confirmation view, not a candidate-dependent
    # inventory hash. Keep discovery narrowed to this session for selection/ACL.
    brief_catalog = _brief_catalog(conn, user_id=user_id, is_admin=is_admin) if session.get("brief") else None
    catalog = brief_catalog if brief_catalog is not None else build_runtime_capability_catalog(
        conn, user_id=user_id, role='admin' if is_admin else 'member',
        include_resources=catalog_requires_resources(candidate))
    from app.services.runtime_capability_catalog_service import catalog_for_authoring_session
    catalog = catalog_for_authoring_session(catalog, session)
    selection_errors = validate_catalog_selection(candidate, catalog)
    from app.services.authoring_form_assembler import validate_form_source
    selection_errors.extend(validate_form_source(session, candidate))
    if (session.get('form_source') or {}).get('mode') == 'workflow':
        # Old flow/batch forms are read-only; their generation path retired (Batch 2).
        selection_errors.append('form_source_changed')
    # A revision never carries bindings: they stay on the skill and submit strips
    # them, so check the chosen basis against the bindings the host keeps.
    bound = candidate if str(session.get('operation') or 'create') != 'revise' else {**candidate, 'resources': session.get('resources') or []}
    # A form edit that keeps the baseline's runtime has no form choices to route.
    if (session.get('form_source') and session['form_source'].get('mode', 'ability') == 'ability'
            and not session['form_source'].get('preserved_runtime') and not session['form_source'].get('runtime_bridge')):
        from app.services.skill_brief import make_brief, route_errors, choice_errors
        source = session['form_source']
        live = _brief_catalog(conn, user_id=user_id, is_admin=is_admin)
        refreshed = make_brief(source['source_text'], source['choices'], live,
                               resources=session.get('resources'), table_checks=source['table_checks'])
        selection_errors.extend(route_errors({'route': source['route']}, refreshed))
        if refreshed['platform_gaps']:
            selection_errors.append('form_contract_unavailable')
        if source['processing'] != 'material':
            selection_errors.extend(choice_errors(refreshed, bound))
    if session.get("brief"):
        from app.services.skill_brief import assert_coverage, make_brief, choice_errors, route_errors
        try:
            assert_coverage(session, candidate)
            selection_errors.extend(choice_errors(session["brief"], bound))
            brief = session["brief"]
            refreshed = make_brief(brief["raw_text"], brief["choices"], brief_catalog, revision=brief["revision"],
                resources=session.get("resources"), collections=session.get("collections"), original_text=brief["original_text"],table_checks=brief.get("table_checks"))
            selection_errors.extend(route_errors(brief, refreshed))
            spec = candidate.get("skill_spec") or {}
            if brief["choices"]["object"] == "single" and (spec.get("template") or {}).get("variant") != brief["choices"].get("template_variant"):
                selection_errors.append("brief_route_changed")
        except ValueError as exc:
            selection_errors.append(str(exc))
    # Preserve precise brief drift failures instead of replacing them with the
    # generic refusal for a now-unselectable candidate entry.
    if refuse_unavailable and not any(e.startswith("brief_") for e in selection_errors):
        _refuse_unavailable_selection(candidate, catalog)

    if str(session.get("object_type") or "") == "skill":
        # Shape first (it is the same pure validator the model's own
        # `validate_skill_candidate` tool calls), then the live facts a pure
        # validator cannot know: whether the bound operations still exist and
        # whether this runtime may hold them at all.
        blocking = selection_errors + _bundle_candidate_errors(session, candidate) + validate_skill_candidate(candidate, inherited_bundle=bool(session.get("bundle_asset_state")))
        blocking.extend(_assert_skill_operations_from_catalog(conn, candidate, session=session))
        return blocking
    session_format = session_workflow_format(session)
    if session_format != GENERAL_WORKFLOW_V2_FORMAT:
        return ["unsupported_runtime_capability: " + LEGACY_WORKFLOW_MESSAGE]
    declared = candidate_workflow_format(candidate)
    if declared != session_format:
        return [
            "candidate_invalid: 这个候选的流程格式与当前会话不一致"
            f"（{declared} != {session_format}）"
        ]
    if session_format == GENERAL_WORKFLOW_V2_FORMAT:
        return (selection_errors + validate_workflow_v2_candidate(
            conn,
            candidate,
            session=session,
            parent_skill=_parent_skill_for_validation(session, user_id),
            user_id=user_id,
            is_admin=is_admin,
        ))



#: Reason codes a *round* may report on top of the generic ``candidate_invalid``.
#: A fixed set, because the UI branches on it: nothing derived from a message or
#: an exception string ever reaches it.
_STABLE_TURN_REASONS = (
    "workflow_v2_disabled",
    "needs_configuration",
    # Distinct from `needs_configuration` on purpose: the operations all exist
    # and are usable, so "go configure them" would send the user nowhere. What
    # has to change is that two systems share one operation name.
    "external_operation_id_ambiguous",
    "resource_access_denied",
    "unsupported_runtime_capability",
    "runtime_route_unavailable",
)


def _stable_turn_reason(blocking: list[str]) -> str:
    """The most specific stable code this round's blocking items justify.

    Without it every later round reports the generic "did not pass validation",
    which is exactly what a user cannot act on: a missing connection, a document
    they may not read and a malformed graph all look identical.
    """
    codes = {str(item).split(":", 1)[0].strip() for item in blocking}
    for reason in _STABLE_TURN_REASONS:
        if reason in codes:
            return reason
    return "candidate_invalid"


#: Member-facing sentence per published reason.  Host-authored, never derived
#: from a validator message: the messages themselves quote the candidate's own
#: refs, ids and config values, which are untrusted input.
_PUBLIC_BLOCKING_MESSAGES: dict[str, str] = {
    "brief_route_changed": "平台目录已更新或草稿路径与已确认需求不一致，本轮未生成草稿；请重新核对路径并确认。",
    "brief_template_unavailable": "所选样板在确认后已下线或对当前账号不可用，请重新选择路径并确认。",
    "brief_template_version_changed": "所选样板的版本在确认后已变化，请重新核对路径并确认。",
    "brief_binding_unavailable": "所选输入或取数操作的绑定在确认后已不可用，请重新选择路径并确认。",
    "needs_configuration": "本轮用到的知识范围或外部操作当前不可用，请先在平台里配置好再重试。",
    "external_operation_id_ambiguous": "有多个系统使用了同一个操作名称，平台无法确定该调用哪一个；请让信息中心区分开后再选择。",
    "resource_access_denied": "本轮引用了当前不可用或未授权的资源，请从目录里重新选择。",
    "workflow_v2_disabled": "当前环境未开启新版流程编排，本轮未修改流程。",
    "unsupported_runtime_capability": "本轮用到的能力不能作为流程步骤运行，请改用「获取外部数据或写入外部系统」步骤。",
    "runtime_route_unavailable": "当前没有可用的运行模型，本轮未修改流程。",
    "authoring_turn_budget_exceeded": "本轮改动过多或耗时过长，已整轮取消；请拆成更小的修改再试。",
    "authoring_route_changed": "编排模型配置在本轮期间发生变化，本轮未修改流程。",
    "route_unavailable": "当前编排模型不满足要求，本轮未修改流程。",
    "candidate_unchanged": "本轮没有产生任何业务改动，流程保持原样。",
    "authoring_failed": "本轮处理失败，流程保持原样。",
    "candidate_invalid": "本轮的流程结构或步骤参数不符合平台规范，流程保持原样。",
    "workflow_llm_output_invalid": "llm.output 不符合受限结构化输出规范；json_schema 仅支持 string/number/boolean/object/array，以及 type/properties/required/enum/items。",
    "workflow_iteration_body_invalid": "iteration.body 无效；必须包含 nodes、edges，以及指向内部结果节点的 scope=node 的 output_ref。",
}
#: Everything that is *only* a graph/config problem collapses onto one sentence;
#: the specific code is still published so the canvas can highlight a category.
_GRAPH_BLOCKING_MESSAGE = "本轮的流程结构或步骤参数不符合平台规范，流程保持原样。"


def _publishable_codes() -> frozenset[str]:
    """Reason codes that may leave the server, derived from host constants.

    Codes are host-owned strings; validator *messages* are not, because they
    quote the candidate.  So the public projection keeps the code and replaces
    the message with a host-authored one.
    """
    from app.services import general_workflow_v2_service as v2
    from app.services.general_workflow_v2_registry import NODE_SPECS

    codes = set(_PUBLIC_BLOCKING_MESSAGES)
    codes.update(_STABLE_TURN_REASONS)
    for spec in NODE_SPECS.values():
        codes.update(spec.error_codes)
        codes.update(spec.retryable_error_codes)
    codes.update({
        v2.CODE_DEFINITION_INVALID,
        v2.CODE_NODE_INVALID,
        v2.CODE_NODE_ID_DUPLICATE,
        v2.CODE_EDGE_INVALID,
        v2.CODE_GRAPH_INVALID,
        v2.CODE_VALUE_REF_INVALID,
        v2.CODE_TYPE_MISMATCH,
        v2.CODE_DEPENDENCY_UNRESOLVED,
        v2.WORKFLOW_V2_DISABLED,
        v2.WORKFLOW_FORMAT_UNSUPPORTED,
        v2.WORKFLOW_V2_RUNTIME_UNAVAILABLE,
    })
    return frozenset(codes)


def _public_blocking(
    reason_code: str, blocking: list[str], *, tool_failure: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """The only shape of round-level blocking that reaches the user.

    Validator and builder text is deliberately dropped rather than scrubbed: it
    embeds the candidate's own step references, resource ids and config values,
    and a hand-written candidate (or a model) can put a URL, an internal path or
    a secret-shaped string in any of them.  Pattern-matching that text would be
    a filter to defeat; publishing only host-owned codes and host-authored
    sentences leaves nothing to defeat.

    The categories the UI branches on survive, because the code does.
    """
    publishable = _publishable_codes()
    seen: list[str] = []
    for item in blocking:
        code = str(item).split(":", 1)[0].strip()
        if code in publishable and code not in seen:
            seen.append(code)
    if not seen:
        seen = [reason_code if reason_code in _PUBLIC_BLOCKING_MESSAGES else "candidate_invalid"]
    findings = [
        {"code": code, "message": _PUBLIC_BLOCKING_MESSAGES.get(code, _GRAPH_BLOCKING_MESSAGE)}
        for code in seen
    ]
    if tool_failure:
        # Produced by the host's tool boundary, never raw exception text or
        # model arguments. Keep the existing blocking-message UI contract.
        findings = [{
            "code": "candidate_invalid",
            "message": f"{tool_failure['tool']}: {tool_failure['message']}",
        }] + [item for item in findings if item["code"] != "candidate_invalid"]
    return findings


def _parent_skill_for_validation(session: dict[str, Any], user_id: str) -> dict[str, Any]:
    base = session.get("base") if isinstance(session.get("base"), dict) else {}
    return {
        "skill_id": base.get("skill_id") or "",
        "visibility_scope": base.get("visibility_scope") or "user",
        "owner_user_id": base.get("owner_user_id") or user_id,
    }


def _planned_doc_ids(session: dict[str, Any]) -> set[str]:
    return {
        str(item.get("doc_id"))
        for item in (session.get("resources") or [])
        if item.get("doc_id")
    }


def _planned_collection_ids(session: dict[str, Any]) -> set[str]:
    """Library folders this session may use as a knowledge scope.

    For a create session this is what the author explicitly picked; for a revise
    session it is the baseline graph's own scope, captured when the session was
    created.
    """
    return {
        str(item.get("collection_id"))
        for item in (session.get("collections") or [])
        if isinstance(item, dict) and item.get("collection_id")
    }


def _baseline_collection_ids(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The collection refs an exact V2 baseline already carries."""
    definition = ((snapshot or {}).get("workflow_spec") or {}).get("workflow_definition")
    found: dict[str, dict[str, Any]] = {}
    for node in _v2_nodes_of_type(definition, "knowledge_retrieval"):
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        for ref in config.get("scope_refs") or []:
            if not isinstance(ref, dict) or str(ref.get("kind") or "") != "collection":
                continue
            collection_id = str(ref.get("id") or "")
            if collection_id:
                found.setdefault(collection_id, {"collection_id": collection_id, "editable": False})
    return list(found.values())


def _run_skill_turn(
    conn,
    *,
    session: dict[str, Any],
    message: str,
    resolved: Any,
    llm_client: LLMClient,
    user_id: str,
    is_admin: bool = False,
    should_continue: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    base_candidate = deepcopy(session.get("current_valid_snapshot")) or {
        "object_type": "skill",
        "display_name": "",
        "description": "",
        "skill_spec": None,
        "environment_requirements": [],
    }
    base_candidate.setdefault("object_type", "skill")
    if str(session.get("operation") or "create") == "create" and "resources" not in base_candidate:
        # Default is "everything the user authorised"; the model may narrow it.
        base_candidate["resources"] = deepcopy(session.get("resources") or [])
    allowed = {
        str(item.get("file_id")): item
        for item in (session.get("resources") or [])
        if item.get("file_id")
    }
    from app.services.managed_external_connection_service import build_operation_catalog

    from app.services.runtime_capability_catalog_service import (
        build_runtime_capability_catalog, catalog_for_authoring_session, validate_catalog_selection,
    )
    runtime_catalog = build_runtime_capability_catalog(conn, user_id=user_id, role="admin" if is_admin else "member")
    runtime_catalog = catalog_for_authoring_session(runtime_catalog, session)
    operation_catalog = runtime_catalog['operations']
    def validate(candidate):
        _refuse_unavailable_selection(candidate, runtime_catalog)
        blocking = _bundle_candidate_errors(session, candidate) + validate_skill_candidate(candidate, inherited_bundle=bool(session.get("bundle_asset_state"))) + validate_catalog_selection(candidate, runtime_catalog)
        # The assistant is told to start new single-record skills from a
        # selectable template. Admin free-form authoring remains available via
        # manual candidates/revise; a dropped template is repairable here.
        spec = candidate.get("skill_spec") or {}
        encounter = any(f.get("type") == "encounter" for f in (spec.get("input_schema") or {}).get("fields", []) if isinstance(f, dict))
        if session.get("operation") == "create" and encounter and not spec.get("template"):
            blocking.append("material_template_required: 请从本轮可选的单份病历样板开始，并保留 template 的精确身份；不能只在文字中声称使用样板。")
        return blocking
    tools = SkillCandidateTools(
        candidate=base_candidate,
        operation=str(session.get("operation") or "create"),
        allowed_resources=allowed,
        validate=validate,
        allowed_operations=skill_operation_catalog_index(operation_catalog),
        bundle_assets=asset_summary(session["bundle_asset_state"]) if session.get("bundle_asset_state") else None,
    )
    loop = AuthoringToolLoop(
        llm_client=llm_client,
        resolved=resolved,
        source_context=_turn_source_context(str(session.get("session_id")), user_id),
    )
    def execute(name, args):
        if name == "set_external_operations":
            probe = deepcopy(tools.candidate)
            probe["skill_spec"] = dict(probe.get("skill_spec") or {})
            probe["skill_spec"]["external_operations"] = args["operations"]
            _refuse_unavailable_selection(probe, runtime_catalog)
        result = tools.execute(name, args)
        if result.get("ok") and name.startswith("set_"):
            _refuse_unavailable_selection(tools.candidate, runtime_catalog)
        return result

    result = loop.run(
        system_prompt=_SKILL_SYSTEM_PROMPT,
        user_message=_skill_context_message(session, message, operation_catalog, runtime_catalog),
        tool_names=tools.tool_names,
        schemas=_SKILL_TOOL_SCHEMAS,
        executor=execute,
        allow_replies=True,
        argument_correction=True,
        should_continue=should_continue,
        finalize_tool="finalize_skill_candidate",
    )
    candidate = tools.candidate
    candidate["object_type"] = "skill"
    if result.get("open_questions"):
        candidate["open_questions"] = result["open_questions"]
    else:
        candidate.pop("open_questions", None)
    if str(session.get("operation")) == "revise":
        # skill-level bindings are never part of a revise candidate.
        candidate.pop("resources", None)
    return candidate, str(result.get("summary") or ""), list(result.get("trace") or [])


_WORKFLOW_V2_SYSTEM_PROMPT = """你是 yxdp2 平台受控的流程编辑助手。你只能通过给定的确定性图操作工具修改一个临时候选流程。

硬性规则：
- 可用步骤类型、每种步骤的配置字段、端口和限制，全部以本轮消息里的 node_catalog 为准；不要发明目录之外的步骤或字段。config 只填写对应 config_schema.fields 中的字段；目录同层的 output_schema/output_resolution 等是平台说明，不是 config 字段。
- 选择满足用户要求的最短流程。列表输入仅需要逐项文本分析并统一输出表格、且没有逐项调用工具/独立重试要求时，可直接用 start_input → llm → output，在提示词中明确逐项处理、每项一行和完整覆盖；不要仅因为输入是列表就增加 iteration。输入是文件时先按 document_extract 的目录契约读取内容，不能把文件引用当成正文。
- 对文件列表的逐项文本分析并汇总表格，最短结构是 start_input（list<file>）→ document_extract（input_mode=list）→ llm（inputs 引用读取步骤的 items，output.mode=text）→ output（引用 llm.text）。LLM 提示词遍历所有已读取正文并每项一行，不要额外创建 iteration，也不要让 LLM 直接读取文件引用。只有用户明确要求逐项工具调用或独立重试时才用 iteration。
- 首轮生成草稿时先调用 set_workflow_identity 给这个流程起一个业务名称和一句说明；提问或拒绝时不修改候选。用户后续要求改名或改说明时，也用这个工具。
- 步骤与连线的真实 ID 由平台生成，你只使用 client_ref。
- 引用上游步骤的输出必须写成对象，形如 {"scope":"node","node_id":"<client_ref 或平台已给出的步骤 ID>","output_key":"<该步骤 output_schema 里的 key>","path":[]}；不深入取值时 path 写 []。不要写成 "{{步骤.输出}}" 这样的字符串。完整规则见本轮消息里的 value_ref_contract。
- iteration body 内部引用当前项时写 {"scope":"iteration","output_key":"item","path":[]}（或 output_key 为 index）。
- iteration 是一个顶层步骤；一次 add_workflow_node 必须完整给出 config.body.nodes、config.body.edges 和 config.body.output_ref。内部节点用 client_ref，内部连线用 source_ref/target_ref，不要再调用 connect_workflow_nodes 连接内部节点。该工具只连接顶层步骤。
- iteration 外部引用逐项结果时使用该 iteration 顶层步骤的 node 引用和目录规定的输出 key；scope=iteration 只在 body 内可用。
- iteration 对外的逐项结果列表 output_key 是 items；body.output_ref 必须是指向 body 内部结果节点的 scope=node 引用。update_workflow_node.config 是整体替换，修复时必须保留完整 body（nodes、edges、output_ref）。
- iteration.body 内禁止 start_input、output、iteration、grounded_structure_extract。内部不需要 output 步骤，只用 body.output_ref 指向内部结果节点。client_ref 在整个流程中唯一；不得将已有顶层步骤用相同 client_ref 再创建到 body 中。
- 动态输出契约：document_extract 在 input_mode=single 时输出 text 和 metadata，在 input_mode=list 时只输出 items（list<object>，每项包含读取结果），不能引用 text。llm 的 output.mode=text 时输出 text，output.mode=object 时输出 object；iteration 输出 items、item_statuses 和 count。目录里的 output_resolution 是这些规则的标识，不是 output_key。
- llm.output.json_schema 使用平台受限子集：type 只允许 string、number、boolean、object、array，计数也用 number；关键字只允许 type、properties、required、enum、items，不允许 integer、description、additionalProperties。说明和整数要求写进 prompt_template。
- condition 的每条出边必须显式传 source_port="case:<case_id>" 或 "else"；它没有 default 端口。exists/is_empty 的 case 不传 right。分支须先进入 merge，再以一条控制边进入 output。first_active merge 的输出 key 是 value，各 inputs 的 value_ref 必须同型；不要把 inputs 的 key 当成 output_key。
- llm/template_transform 的每个 inputs 变量必须在 prompt_template/template 中以双花括号 {{变量名}} 使用；单花括号 {变量名} 不会被识别。
- 工具 arguments 必须是严格 JSON 对象；提示词中的换行与引号必须转义。不要在 JSON 中写注释、尾逗号或省略号。
- 知识文档只能用 available_documents 里的 id，知识集合只能用 available_collections 里的 id；外部操作只能用 available_external_operations 里的 connection_id/operation_id；调用能力只能用 available_skills 里 callable=true 的 skill_id。
- 任何一次工具调用失败都会让整轮作废；先按目录把参数写对，不要在失败后继续往下改图。
- available_skills 里 callable=false 的能力会写外部系统，当前不能作为流程步骤；用户需要写外部系统时请改用 external_action 步骤。
- 目录里找不到用户要的知识、操作或能力时，不要编造 ID，保持候选不变；平台会告诉用户需要先去配置什么，你不需要替平台写这句话。
- finalize 的 summary 只作平台内部记录，不会展示给用户；用户看到的说明由平台根据实际改动生成。不要在 summary 里写地址、密钥、路径或任何需要保密的内容。
- 你不能设置 ID、owner、权限、凭据、冻结依赖、版本号或发布状态；这些由平台注入。
- 只修改用户本轮要求变更的部分。
- validate_workflow_candidate 返回 valid=true 后立即调用 finalize_workflow_candidate，不要重复编辑或重复校验。
- 仅生成草稿时必须调用 finalize_workflow_candidate 一次。

"""

_WORKFLOW_V2_SYSTEM_PROMPT += """
新流程只使用输入、调用 skill、分组/逐项、确定性汇总、输出。不要创建 llm、knowledge_retrieval、grounded_structure_extract、external_action 或固定 PPI 链。
专业判断与检索必须调用已发布的普通 skill。批量自动组合逐项调用同一精确版本 skill、汇总、输出；汇总产生新判断时再调用一个 skill。
表格仅使用通用输入/分组和 call_skill 子结果展示，不在包装内再次判断或匹配引用。
"""
_WORKFLOW_V2_SYSTEM_PROMPT += AUTHORING_REPLY_RULES


def _workflow_v2_context_message(
    session: dict[str, Any],
    message: str,
    *,
    node_catalog: dict[str, Any],
    skill_catalog: list[dict[str, Any]],
    operation_catalog: dict[str, Any],
    runtime_catalog: dict[str, Any] | None = None,
) -> str:
    """The whole model context for a V2 turn.

    Everything here is already a member-safe projection: the node catalog comes
    from the registry, capabilities carry business names and input keys only,
    and the operation catalog carries no address, auth or secret state.
    """
    current = session.get("current_valid_snapshot")
    definition = ((current or {}).get("workflow_spec") or {}).get("workflow_definition") if current else None
    payload = {
        "operation": session.get("operation"),
        "workflow_format": GENERAL_WORKFLOW_V2_FORMAT,
        "user_request": message,
        "conversation": _model_conversation(session.get("conversation"), message=message),
        "initial_description": session.get("initial_description"),
        "current_display_name": (current or {}).get("display_name") if current else None,
        "current_description": (current or {}).get("description") if current else None,
        "current_graph": definition,
        # The workflow views below already carry every selectable node, exact
        # capability pin and operation contract. Full entries duplicate those
        # schemas plus unrelated Skill tools and acceptance audit metadata;
        # large inventories can overwhelm the provider's function-call output.
        # Keep the full catalog on the host for selection validation.
        "runtime_capability_catalog": {
            key: runtime_catalog[key]
            for key in ("schema_version", "catalog_revision", "availability_scope", "selection_policy")
            if key in (runtime_catalog or {})
        },
        "node_catalog": node_catalog,
        "available_skills": skill_catalog,
        "available_documents": [
            {"id": item.get("doc_id"), "display_name": item.get("display_name")}
            for item in (session.get("resources") or [])
            if item.get("doc_id")
        ],
        # Opaque folder ids and business names only: the model never sees which
        # documents a collection expands to, and never resolves one itself.
        "available_collections": [
            {
                "id": item.get("collection_id"),
                "display_name": item.get("display_name"),
                "ready": item.get("ready", True),
            }
            for item in (session.get("collections") or [])
            if isinstance(item, dict) and item.get("collection_id")
        ],
        "available_external_operations": [
            {
                "connection_id": connection.get("connection_id"),
                "connection_display_name": connection.get("display_name"),
                "operations": connection.get("operations") or [],
            }
            for connection in (operation_catalog.get("connections") or [])
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


#: What a successful V2 round may say it did, keyed by the host-owned tool name.
#: Counts and node labels are the only inputs, so the sentence can carry a step
#: reference, a config value or a model-written phrase in no circumstance.
_V2_SUMMARY_ACTIONS = (
    ("set_workflow_identity", "更新了流程名称与说明"),
    ("add_workflow_node", "新增 {count} 个步骤"),
    ("update_workflow_node", "修改 {count} 个步骤"),
    ("delete_workflow_node", "删除 {count} 个步骤"),
    ("connect_workflow_nodes", "新增 {count} 条流转"),
    ("disconnect_workflow_nodes", "断开 {count} 条流转"),
)


def _workflow_v2_turn_summary(*, trace: list[dict[str, Any]], definition: dict[str, Any]) -> str:
    """The visible summary of a successful V2 round, composed by the host.

    The model's ``finalize`` summary is *not* used.  It is untrusted free text
    that would otherwise be persisted in Redis and shown in the conversation,
    and a valid graph is no evidence that the prose beside it is publishable.
    Scrubbing it with patterns would just be a filter to defeat, so the summary
    is rebuilt from facts the host already owns: which of its own tools ran, and
    what the resulting graph looks like under the registry's own labels.
    """
    from app.services.general_workflow_v2_registry import NODE_SPECS

    applied: dict[str, int] = {}
    for entry in trace:
        if entry.get("ok"):
            name = str(entry.get("tool") or "")
            applied[name] = applied.get(name, 0) + 1
    parts = [
        template.format(count=applied[tool])
        for tool, template in _V2_SUMMARY_ACTIONS
        if applied.get(tool)
    ]
    nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    edges = definition.get("edges") if isinstance(definition.get("edges"), list) else []
    labels: list[str] = []
    for node in nodes:
        spec = NODE_SPECS.get(str((node or {}).get("type") or "")) if isinstance(node, dict) else None
        if spec is not None and spec.user_label not in labels:
            labels.append(spec.user_label)
    shape = f"当前共 {len(nodes)} 个步骤、{len(edges)} 条流转"
    if labels:
        shape += "，包含" + "、".join(labels)
    if not parts:
        # A round that changed nothing is usually the model declining something
        # the catalogs cannot express; say so instead of leaving a blank line.
        return (
            "本轮没有改动流程。如果你要用的知识、外部操作或能力不在可选目录里，"
            f"需要先在平台里配置好再试。{shape}。"
        )
    return "已更新流程：" + "、".join(parts) + f"；{shape}。"


def _run_workflow_v2_turn(
    conn,
    *,
    session: dict[str, Any],
    message: str,
    resolved: Any,
    llm_client: LLMClient,
    user_id: str,
    is_admin: bool = False,
    should_continue: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    """One V2 authoring turn.

    First turn and every later turn use the same deterministic graph tools and
    the same host validator, so a freshly generated graph and an edited one are
    held to exactly one contract.
    """
    from app.services.general_authoring_agent_service import (
        WorkflowV2GraphTools,
        _V2_TOOL_DESCRIPTIONS,
        workflow_v2_max_model_rounds,
        workflow_v2_max_tool_calls,
        workflow_v2_tool_schemas,
    )
    from app.services.general_workflow_v2_service import (
        build_workflow_v2_catalog,
        build_workflow_v2_skill_catalog,
        workflow_v2_enabled,
    )
    if not workflow_v2_enabled():
        raise AuthoringTurnError("workflow_v2_disabled")
    from app.services.managed_external_connection_service import build_operation_catalog

    current = session.get("current_valid_snapshot")
    # Only a fallback: the model is told to call ``set_workflow_identity`` first.
    # It still has to be non-empty, because the same name/description contract
    # applies to the canvas save of whatever this round produces.
    opening = str(session.get("initial_description") or "").strip()
    candidate = deepcopy(current) if current else {
        "object_type": "workflow",
        "display_name": opening[:60] or "新流程",  # provisional title only; the full text stays in description
        "description": opening or "由对话创建的流程，尚未填写说明。",
        "workflow_spec": {"format": GENERAL_WORKFLOW_V2_FORMAT, "workflow_definition": {}},
        "environment_requirements": [],
    }
    workflow_spec = candidate.setdefault("workflow_spec", {})
    workflow_spec["format"] = GENERAL_WORKFLOW_V2_FORMAT
    graph = WorkflowV2GraphTools(workflow_spec.get("workflow_definition") or {})

    def probe() -> dict[str, Any]:
        candidate_probe = deepcopy(candidate)
        candidate_probe["workflow_spec"] = {
            **workflow_spec,
            "workflow_definition": graph.definition,
        }
        return candidate_probe

    # The last host-validator finding of this round.  A model that finalizes an
    # invalid graph and then stops talking would otherwise leave only "the model
    # produced no tool call", which tells the user nothing about what is wrong.
    last_blocking: list[str] = []

    def executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "set_workflow_identity":
            # The only business identity the model may write.  skill_id, version,
            # owner, visibility and publish state are not reachable from here.
            display_name = str(args["display_name"]).strip()
            description = str(args["description"]).strip()
            if not display_name:
                raise ValueError("display_name is required")
            candidate["display_name"] = display_name
            candidate["description"] = description
            return {"ok": True}
        if name in {"validate_workflow_candidate", "finalize_workflow_candidate"}:
            _refuse_unavailable_selection(probe(), runtime_catalog)
            blocking = validate_candidate_for_session(
                conn, session=session, candidate=probe(), user_id=user_id, is_admin=is_admin,
            )
            last_blocking[:] = blocking
            if name == "validate_workflow_candidate":
                return {"ok": True, "valid": not blocking, "blocking": blocking}
            if blocking:
                # Reported rather than raised: the model still gets one chance to
                # repair the graph inside this round.
                return {"ok": False, "error": "candidate_invalid", "blocking": blocking}
            return {"ok": True, "summary": str(args.get("summary") or "")}
        result = graph.execute(name, args)
        if result.get("ok"):
            _refuse_unavailable_selection(probe(), runtime_catalog)
        return result

    schemas = workflow_v2_tool_schemas()
    loop = AuthoringToolLoop(
        llm_client=llm_client,
        resolved=resolved,
        source_context=_turn_source_context(str(session.get("session_id")), user_id),
        # Derived from the frozen graph limits so a legal first-turn graph fits
        # in one round; Skill keeps its own smaller budget.
        max_tool_calls=workflow_v2_max_tool_calls(),
        # And enough rounds to actually deliver those calls: the qualified route
        # emits one tool call per response, so a round budget smaller than the
        # tool budget cuts a normal validate → repair → revalidate → finalize
        # sequence off mid-way. Same hard bound, same wall clock, same cancel.
        max_model_rounds=workflow_v2_max_model_rounds(),
    )
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    runtime_catalog = build_runtime_capability_catalog(conn, user_id=user_id, role='admin' if is_admin else 'member')
    from app.services.runtime_capability_catalog_service import catalog_for_authoring_session
    runtime_catalog = catalog_for_authoring_session(runtime_catalog, session)
    try:
        result = loop.run(
            system_prompt=_WORKFLOW_V2_SYSTEM_PROMPT,
            user_message=_workflow_v2_context_message(
                session,
                message,
                node_catalog={**runtime_catalog['workflow_contract'], 'nodes': runtime_catalog['nodes']},
                skill_catalog=runtime_catalog['resources']['capabilities'],
                operation_catalog=runtime_catalog['operations'],
                runtime_catalog=runtime_catalog,
            ),
            tool_names=list(schemas),
            schemas=schemas,
            executor=executor,
            should_continue=should_continue,
            finalize_tool="finalize_workflow_candidate",
            descriptions=_V2_TOOL_DESCRIPTIONS,
            # The V2 editor mutates a graph in place: a failed argument or builder
            # call fails the whole turn, so no half-applied edit can be finalized.
            strict_tool_failures=True,
            # One host-authored reminder if the model first answers in prose;
            # an actual tool call rejected before execution may also get one
            # correction. Both stay inside every existing budget.
            protocol_correction=True,
            argument_correction=True,
            allow_replies=True,
        )
    except AuthoringTurnError as exc:
        if exc.reason_code == "candidate_invalid" and not exc.blocking and not exc.tool_failure and last_blocking:
            # The round ended on the graph the host already judged; report that
            # judgement instead of the generic "the model stopped" symptom.
            raise AuthoringTurnError(
                _stable_turn_reason(last_blocking),
                "; ".join(last_blocking),
                blocking=list(last_blocking),
                tool_failure={
                    "tool": "validate_workflow_candidate",
                    "message": "; ".join(
                        item["message"] for item in _public_blocking(_stable_turn_reason(last_blocking), last_blocking)
                    ),
                },
            ) from exc
        raise
    workflow_spec["workflow_definition"] = graph.definition
    candidate["workflow_spec"] = workflow_spec
    candidate["object_type"] = "workflow"
    if result.get("open_questions"):
        candidate["open_questions"] = result["open_questions"]
    else:
        candidate.pop("open_questions", None)
    trace = list(result.get("trace") or [])
    # ``result["summary"]`` is the model's own prose and is deliberately dropped
    # here: a graph that passes validation says nothing about whether the
    # sentence next to it is safe to persist and show.
    return candidate, _workflow_v2_turn_summary(trace=trace, definition=graph.definition), trace


def _brief_catalog(conn, *, user_id, is_admin):
    """One view for creation, editing, confirmation and route freshness.

    The full actor inventory (including resources) plus batch inventory is the
    confirmation contract. Candidate/session projections have different hashes
    and must never be used to reconstitute that contract.
    """
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    from app.services.skill_brief import add_batch_inventory
    catalog = build_runtime_capability_catalog(conn, user_id=user_id, role="admin" if is_admin else "member")
    catalog = add_batch_inventory(conn, catalog, user_id=user_id)
    for c in catalog.get('resources', {}).get('capabilities', []):
        fields = c.get('input_fields') or []
        required = [f for f in fields if f['required']]
        field = required[0] if len(required) == 1 else fields[0] if not required and fields else None
        if c.get('callable') and (not fields or field and field.get('type') in (None, 'text')):
            catalog['table_children'].append(dict(skill_id=c['skill_id'], skill_version_id=c['version_id'],
                display_name=c['display_name'], input_key=field['key'] if field else 'input'))
    return catalog


def brief_options(conn, *, user_id, is_admin):
    from app.services.skill_brief import options_from_catalog
    return options_from_catalog(_brief_catalog(conn, user_id=user_id, is_admin=is_admin))


def edit_brief(conn, *, session_id, payload, user_id, is_admin, store=None):
    from app.services.skill_brief import make_brief
    session_store = store or GeneralAuthoringDraftStore()
    session = session_store.get_session(user_id=user_id, session_id=session_id)
    if not session.get("brief"):
        raise AuthoringError("candidate_invalid", "旧会话没有需求确认流程，请新建。")
    catalog = _brief_catalog(conn, user_id=user_id, is_admin=is_admin)
    brief = make_brief(payload["raw_text"], payload["choices"], catalog, revision=session["brief"]["revision"]+1,
                       resources=session.get("resources"), collections=session.get("collections"), original_text=session["brief"]["original_text"],
                       table_checks=(payload.get('table_checks') if payload['raw_text'] == session['brief']['raw_text'] else None))
    updated = session_store.update_brief(user_id=user_id, session_id=session_id,
        expected_revision=payload["expected_revision"], expected_brief_revision=payload["expected_brief_revision"], brief=brief)
    return _public_session(updated)


def confirm_brief(conn, *, session_id, payload, user_id, is_admin, store=None, llm_client=None):
    from app.services.skill_brief import make_brief
    session_store = store or GeneralAuthoringDraftStore()
    session = session_store.get_session(user_id=user_id, session_id=session_id)
    brief = session.get("brief")
    if not brief or payload["content_hash"] != brief["content_hash"]:
        raise AuthoringError("candidate_invalid", "需求已经变化，请重新核对确认。")
    catalog = _brief_catalog(conn, user_id=user_id, is_admin=is_admin)
    refreshed = make_brief(brief["raw_text"], brief["choices"], catalog, revision=brief["revision"],
                           resources=session.get("resources"), collections=session.get("collections"), original_text=brief["original_text"],table_checks=brief.get("table_checks"))
    if refreshed["content_hash"] != brief["content_hash"]:
        refreshed["revision"] += 1
        refreshed = make_brief(brief["raw_text"], brief["choices"], catalog, revision=refreshed["revision"],
            resources=session.get("resources"), collections=session.get("collections"), original_text=brief["original_text"],table_checks=brief.get("table_checks"))
        return _public_session(session_store.update_brief(user_id=user_id, session_id=session_id,
            expected_revision=payload["expected_revision"], expected_brief_revision=payload["expected_brief_revision"], brief=refreshed))
    if brief["platform_gaps"]:
        raise AuthoringError("candidate_invalid", "所选路径还有平台缺口，请先修改需求。")
    if brief['choices']['object']=='table' and session['object_type']=='skill' and not brief.get('table_checks'):
        checks = _organize_table_checks(conn,session,user_id=user_id,llm_client=llm_client)
        reviewed = make_brief(brief['raw_text'],brief['choices'],catalog,revision=brief['revision']+1,
            resources=session.get('resources'),collections=session.get('collections'),original_text=brief['original_text'],
            table_checks=checks)
        return _public_session(session_store.update_brief(user_id=user_id,session_id=session_id,
            expected_revision=payload['expected_revision'],expected_brief_revision=payload['expected_brief_revision'],brief=reviewed))
    # Re-resolve current bindings/ACL before giving the build permission.
    from app.services.general_authoring_service import _resolve_resources, _resolve_collections
    if session.get("resources"):
        _resolve_resources(conn, resources=[{k: r[k] for k in ("file_id", "role")} for r in session["resources"]], user_id=user_id, is_admin=is_admin)
    if session.get("collections"):
        _resolve_collections(conn, collections=[{"collection_id": r["collection_id"]} for r in session["collections"]], user_id=user_id, is_admin=is_admin)
    session_store.update_brief(user_id=user_id, session_id=session_id, expected_revision=payload["expected_revision"],
        expected_brief_revision=payload["expected_brief_revision"], brief=deepcopy(brief), confirm=True)
    return run_turn(conn, session_id=session_id, turn_id=payload["turn_id"], expected_revision=payload["expected_revision"],
        message=brief["raw_text"], user_id=user_id, is_admin=is_admin, store=session_store, llm_client=llm_client,
        confirmed_brief_hash=brief["content_hash"])


def run_turn(
    conn,
    *,
    session_id: str,
    turn_id: str,
    expected_revision: int,
    message: str,
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
    llm_client: LLMClient | None = None,
    confirmed_brief_hash: str | None = None,
) -> dict[str, Any]:
    """One atomic authoring turn.  On any failure current/revision are untouched."""
    session_store = store or GeneralAuthoringDraftStore()
    if len(message) > AUTHORING_MAX_MESSAGE_CHARS:
        raise AuthoringError("candidate_invalid", AUTHORING_MESSAGE_TOO_LONG)
    session = session_store.get_session(user_id=user_id, session_id=session_id)
    if session.get('form_source'):
        raise AuthoringError('form_manual_only', '请在填写页修改并重新核对原文。')
    if session.get("brief"):
        from app.services.skill_brief import assert_confirmed
        assert_confirmed(session)
        if confirmed_brief_hash != session["brief"]["content_hash"]:
            raise AuthoringError("candidate_invalid", "请从需求卡编辑并确认要求，普通聊天不能代替确认。")
        message = "专业内容只能忠实转录以下用户要求，不追问、不新增范围/标准/阈值。平台无法交付的内容逐项拒绝，不能生成替代完成草稿。\n平台选择（用户已确认）：" + json.dumps({"choices": session["brief"]["choices"], "route": session["brief"]["route"]}, ensure_ascii=False) + "\n" + message
    if session.get("object_type") == "workflow" and session_workflow_format(session) != GENERAL_WORKFLOW_V2_FORMAT:
        raise AuthoringError("workflow_v1_authoring_unsupported", LEGACY_WORKFLOW_MESSAGE)
    if len(session.get("conversation") or []) >= AUTHORING_MAX_TURNS * 2:
        raise AuthoringError("authoring_turn_budget_exceeded", "conversation limit reached")

    session = session_store.begin_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
    )
    def should_continue() -> None:
        latest = session_store.get_session(user_id=user_id, session_id=session_id)
        active = latest.get("active_turn") or {}
        if active.get("turn_id") != turn_id or active.get("state") != "running":
            raise AuthoringTurnError("request_cancelled")

    try:
        should_continue()
        table_brief = session.get("brief") and session["brief"]["choices"]["object"] == "table"
        paired_table = table_brief and session.get('object_type') == 'skill'
        batch_brief = session.get("brief") and session["brief"]["choices"]["object"] == "batch"
        from app.services.skill_brief import can_build_question_candidate, build_question_candidate
        question_brief = can_build_question_candidate(session)
        from app.services.skill_brief import can_build_document_candidate, build_document_candidate
        document_brief = can_build_document_candidate(session)
        deterministic = batch_brief or table_brief or question_brief or document_brief
        resolved = None if deterministic else _assert_route_stable(conn, session)
        client = None if deterministic else llm_client or LLMClient()
        if paired_table:
            from app.services.skill_brief import build_table_reviewer_candidate
            try:
                candidate = build_table_reviewer_candidate(session)
            except ValueError as exc:
                # A table reviewer is judged item by item; it needs the confirmed checklist.
                raise AuthoringError('candidate_invalid', str(exc)) from exc
            summary, trace = '已准备单对象审核草稿。发布此版本后自动生成关联的表格批量草稿，无需再次填写需求。', []
        elif table_brief:
            from app.services.user_table_review import definition
            from app.services.skill_brief import retained_block
            selected = session['brief']['choices'].get('batch_child') or {}
            catalog = _brief_catalog(conn, user_id=user_id, is_admin=is_admin)
            reviewer = next((c for c in catalog.get('table_children', []) if all(c.get(k) == selected.get(k)
                             for k in ('skill_id', 'skill_version_id'))), None)
            if reviewer is None:
                raise AuthoringError('candidate_invalid', '请先选择已发布的单对象 skill。')
            candidate=dict(object_type='workflow',display_name='表格逐对象审核',description='按用户说明审核运行时上传的表格。',
                workflow_spec=dict(format=GENERAL_WORKFLOW_V2_FORMAT,workflow_definition=definition(retained_block(session['brief']), reviewer=reviewer)),
                resources=deepcopy(session.get('resources') or []),environment_requirements=[],open_questions=[])
            summary,trace='已保留你的原文并生成通用表格审核草稿；核对后试跑、发布。',[]
        elif batch_brief:
            from app.services.skill_brief import build_batch_candidate
            candidate = build_batch_candidate(conn, brief=session["brief"], user_id=user_id)
            summary, trace = "已生成固定批量草稿；需试跑、管理员核对并人工发布。", []
        elif document_brief:
            candidate = build_document_candidate(session)
            summary, trace = '已保留要求并生成读取绑定资料、整理表格和平台Excel导出的草稿；无需上传运行材料。', []
        elif question_brief:
            candidate = build_question_candidate(session)
            summary, trace = "已原样保留你的要求，生成读取运行时文字、使用绑定资料的问答草稿；未绑定或资料不足的判断需人工核对。", []
        elif str(session.get("object_type")) == "skill":
            candidate, summary, trace = _run_skill_turn(
                conn, session=session, message=message, resolved=resolved, llm_client=client, user_id=user_id, is_admin=is_admin, should_continue=should_continue
            )
        elif session_workflow_format(session) == GENERAL_WORKFLOW_V2_FORMAT:
            candidate, summary, trace = _run_workflow_v2_turn(
                conn,
                session=session,
                message=message,
                resolved=resolved,
                llm_client=client,
                user_id=user_id,
                is_admin=is_admin,
                should_continue=should_continue,
            )
        else:
            raise AuthoringError("workflow_v1_authoring_unsupported", LEGACY_WORKFLOW_MESSAGE)
        should_continue()
        if session.get("brief"):
            from app.services.skill_brief import bind_requirements
            candidate = bind_requirements(candidate, session["brief"])
        blocking = validate_candidate_for_session(
            conn, session=session, candidate=candidate, user_id=user_id, is_admin=is_admin, refuse_unavailable=True,
        )
        if blocking:
            raise AuthoringTurnError(
                _stable_turn_reason(blocking), "; ".join(blocking), blocking=blocking
            )
        # Fixed compositions make no authoring model call. Keep the session's
        # creation provenance; never dereference a nonexistent per-turn route.
        diff = build_diff(session.get("current_valid_snapshot"), candidate)
        provenance = None
        if int(diff.get("entry_count") or 0) > 0:
            provenance = deepcopy(session.get("authoring_model_provenance")) if deterministic else route_provenance(conn, resolved)
    except AuthoringReply as reply:
        should_continue()
        if session.get("brief") and reply.turn_type == "ask":
            reply.text = "草稿尚未生成。请在需求卡中自行补充或修改要求；平台不会替你补专业内容。"
            reply.reason_code = "brief_requires_edit"
        updated = session_store.complete_reply_turn(
            user_id=user_id, session_id=session_id, turn_id=turn_id, turn_type=reply.turn_type,
            reason_code=reply.reason_code,
            turn_validation=({"reason_code": reply.reason_code, "blocking": _public_blocking(reply.reason_code, [reply.reason_code]), "checked": "turn"} if reply.reason_code else None),
            conversation_entries=[
                {"role": "user", "content": message},
                {"role": "assistant", "content": reply.text, "tool_trace": reply.trace},
            ],
        )
        return _public_session(updated)
    except (AuthoringTurnError, AuthoringError) as exc:
        reason = getattr(exc, "reason_code", "candidate_invalid")
        detail = getattr(exc, "detail", None)
        round_blocking = list(getattr(exc, "blocking", None) or ([detail] if detail else [reason]))
        logger.info(
            "authoring turn rejected",
            extra={
                "event": "general_authoring_turn_rejected",
                "reason_code": reason,
                # Codes only: the messages quote the candidate's own input.
                "blocking_codes": [
                    str(item).split(":", 1)[0].strip() for item in round_blocking
                ],
            },
        )
        turn_validation = {
            "reason_code": reason,
            "blocking": _public_blocking(
                reason, round_blocking, tool_failure=getattr(exc, "tool_failure", None),
            ),
            "checked": "turn",
        }
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code=reason,
            validation=turn_validation,
            turn_validation=turn_validation,
            conversation_entries=[
                {"role": "user", "content": message},
                {"role": "system", "content": f"turn_failed:{reason}"},
            ] + ([{"role": "assistant", "content": exc.assistant_text}]
                 if isinstance(exc, AuthoringTurnError) and exc.assistant_text else []),
        )
        return _public_session(updated)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "authoring turn failed",
            extra={"event": "general_authoring_turn_failed", "error_kind": type(exc).__name__},
        )
        # Deliberately generic: an unexpected exception's text may carry an
        # internal path, a URL or a driver detail, so only the stable code
        # reaches the session.
        turn_validation = {
            "reason_code": "authoring_failed",
            "blocking": _public_blocking("authoring_failed", []),
            "checked": "turn",
        }
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code="authoring_failed",
            validation=turn_validation,
            turn_validation=turn_validation,
            conversation_entries=[{"role": "user", "content": message}],
        )
        return _public_session(updated)

    turn_conversation = [
        {"role": "user", "content": message},
        {"role": "assistant", "content": summary, "tool_trace": trace},
    ]
    if int(diff.get("entry_count") or 0) == 0 and not session.get("asset_review_required"):
        # The model changed nothing this round -- typically because it refused an
        # out-of-bounds request.  Committing here would bump the revision and
        # present a refusal as an applied edit, so the round is marked "not
        # applied" while the refusal summary stays visible in the conversation.
        unchanged = {
            "reason_code": "candidate_unchanged",
            "blocking": _public_blocking("candidate_unchanged", ["candidate_unchanged"]),
            "checked": "turn",
        }
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code="candidate_unchanged",
            validation=unchanged,
            turn_validation=unchanged,
            conversation_entries=turn_conversation,
        )
        return _public_session(updated)
    updated = session_store.commit_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
        candidate=candidate,
        diff=diff,
        validation={"blocking": [], "warnings": candidate_validation_warnings(candidate, session=session), "checked": "static"},
        conversation_entries=turn_conversation,
        provenance=provenance,
    )
    return _public_session(updated)


def cancel_turn(
    conn,
    *,
    session_id: str,
    turn_id: str,
    user_id: str,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    session_store = store or GeneralAuthoringDraftStore()
    return _public_session(
        session_store.cancel_turn(user_id=user_id, session_id=session_id, turn_id=turn_id)
    )


#: The resource fields a caller may actually author.  Everything else on an
#: :class:`AuthoringResource` is host-derived catalog state (readiness, doc id,
#: display name); a caller may echo back exactly what the host published, but
#: may not invent it.
_V2_WRITABLE_RESOURCE_KEYS = frozenset({"file_id", "role"})


def _strict_v2_resources(session: dict[str, Any], requested: Any) -> list[dict[str, Any]]:
    """Fail closed on a resource plan that claims host-derived catalog state.

    ``_authorized_subset`` already replaces every entry with the catalog row, so
    a forged ``index_status`` could never change behaviour — but it would be
    accepted silently and then reported as "no business change", which tells the
    author nothing.  Rejecting the claim outright is what makes the answer
    honest.
    """
    if requested is None:
        return []
    if not isinstance(requested, list):
        raise AuthoringError("candidate_invalid", "resources must be a list")
    catalog = {
        str(item.get("file_id")): item
        for item in (session.get("resources") or [])
        if isinstance(item, dict) and item.get("file_id")
    }
    checked: list[dict[str, Any]] = []
    for item in requested:
        if not isinstance(item, dict):
            raise AuthoringError("candidate_invalid", "resource entries must be objects")
        allowed = catalog.get(str(item.get("file_id") or ""))
        for key, value in item.items():
            if key in _V2_WRITABLE_RESOURCE_KEYS:
                continue
            if allowed is None or allowed.get(key) != value:
                raise AuthoringError(
                    "candidate_invalid", f"resource field is host-owned: {key}"
                )
        checked.append(item)
    return checked


def _strict_v2_candidate(session: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Reject anything a V2 candidate is not allowed to carry.

    ``PUT /candidate`` shares the *graph* validator with the chat path, but the
    graph validator only ever sees ``workflow_definition``.  Everything around it
    — name, description, environment declarations, resource plan — reaches Redis,
    the public session, the diff and undo, so it is parsed here against the
    contracts the authoring layer already owns:
    :class:`WorkflowV2ManualCandidate` reuses the same length limits as the
    natural-language tools and the same :class:`EnvironmentRequirement` that
    keeps secret-shaped defaults out of the draft store.

    Unknown fields fail the whole submit rather than being dropped silently, so a
    caller is never told "saved" about something the host discarded.
    """
    from app.schemas.general_authoring import WorkflowV2ManualCandidate

    session_format = session_workflow_format(session)
    if session_format != GENERAL_WORKFLOW_V2_FORMAT:
        return ["unsupported_runtime_capability: " + LEGACY_WORKFLOW_MESSAGE]
    declared = str((payload.get("workflow_spec") or {}).get("format") or "") if isinstance(
        payload.get("workflow_spec"), dict
    ) else ""
    if declared and declared != session_format:
        raise AuthoringError(
            "candidate_invalid", f"workflow format does not match the session: {declared}"
        )
    # Checked before parsing so a caller who forges catalog state is told that,
    # rather than being told the resource list has an unexpected shape.
    _strict_v2_resources(session, payload.get("resources"))
    try:
        parsed = WorkflowV2ManualCandidate.model_validate(payload)
    except ValidationError as exc:
        locations = sorted({
            ".".join(str(part) for part in error.get("loc", ()) if not isinstance(part, int))
            for error in exc.errors()
        })
        raise AuthoringError(
            "candidate_invalid", f"unsupported candidate fields: {locations}"
        ) from exc
    if parsed.workflow_spec.workflow_definition.get("frozen_dependencies"):
        # Frozen manifests are minted at Apply from live rows; a submitted one
        # is a forged claim about which exact versions this graph runs against.
        raise AuthoringError("candidate_invalid", "frozen_dependencies is host-owned")
    # Canonical host form: what reaches the draft store is what the contract
    # produced, not the bytes the caller sent.
    normalized = parsed.model_dump(exclude_none=False)
    normalized["workflow_spec"] = {
        # The host writes the format; a candidate never declares its own contract.
        "format": session_format,
        "workflow_definition": parsed.workflow_spec.workflow_definition,
    }
    for key in ('evidence_requirements', 'conclusion_terms', 'conclusion_format', 'batch_report'):
        value = parsed.workflow_spec.model_dump().get(key)
        if key in payload['workflow_spec'] or value:
            normalized['workflow_spec'][key] = value
    return normalized


def submit_candidate(
    conn,
    *,
    session_id: str,
    expected_revision: int,
    candidate: dict[str, Any],
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    """Manual right-column / canvas submit.

    Shares the validator, CAS and revision counter with the chat path so the
    canvas can never hold a second private draft.
    """
    session_store = store or GeneralAuthoringDraftStore()
    session = session_store.get_session(user_id=user_id, session_id=session_id)
    object_type = str(session.get("object_type") or "")
    if object_type == "workflow" and session_workflow_format(session) != GENERAL_WORKFLOW_V2_FORMAT:
        raise AuthoringError("workflow_v1_authoring_unsupported", LEGACY_WORKFLOW_MESSAGE)
    if str(candidate.get("object_type") or object_type) != object_type:
        raise AuthoringError("candidate_invalid", "object_type does not match the session")
    payload = deepcopy(candidate)
    payload["object_type"] = object_type
    if object_type == "workflow" and session_workflow_format(session) == GENERAL_WORKFLOW_V2_FORMAT:
        payload = _strict_v2_candidate(session, payload)
    if str(session.get("operation")) == "revise":
        payload.pop("resources", None)
    else:
        payload["resources"] = _authorized_subset(session, payload.get("resources"))

    blocking = validate_candidate_for_session(
        conn, session=session, candidate=payload, user_id=user_id, is_admin=is_admin,
    )
    if blocking:
        raise AuthoringError("candidate_invalid", "; ".join(blocking))

    diff = build_diff(session.get("current_valid_snapshot"), payload)
    if int(diff.get("entry_count") or 0) == 0 and not session.get("asset_review_required"):
        # Nothing changed in any business field.  Committing would burn a
        # revision (and a whole undo slot) on a no-op, and it is the shape a
        # forged host-owned field would otherwise arrive in.
        raise AuthoringError("candidate_unchanged", "the candidate carries no business change")

    turn_id = f"manual_{uuid.uuid4().hex[:12]}"
    session_store.begin_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
    )
    updated = session_store.commit_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
        candidate=payload,
        diff=diff,
        validation={"blocking": [], "warnings": candidate_validation_warnings(payload, session=session), "checked": "static"},
        conversation_entries=[{"role": "system", "content": "manual_candidate_submitted"}],
    )
    return _public_session(updated)


def undo_session(
    conn,
    *,
    session_id: str,
    expected_revision: int,
    user_id: str,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    session_store = store or GeneralAuthoringDraftStore()
    return _public_session(
        session_store.undo_session(
            user_id=user_id, session_id=session_id, expected_revision=expected_revision
        )
    )


def discard_session(
    conn,
    *,
    session_id: str,
    expected_revision: int,
    user_id: str,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    session_store = store or GeneralAuthoringDraftStore()
    return _public_session(
        session_store.discard_session(
            user_id=user_id, session_id=session_id, expected_revision=expected_revision
        )
    )


def apply_session(
    conn,
    *,
    session_id: str,
    expected_revision: int,
    apply_request_id: str,
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
    brief_review_hash: str | None = None,
) -> dict[str, Any]:
    """Create exactly one unpublished Version.  Never publishes, never updates a baseline."""
    from app.services.general_authoring_service import apply_session_candidate

    session_store = store or GeneralAuthoringDraftStore()
    session = session_store.acquire_session_apply(
        user_id=user_id,
        session_id=session_id,
        expected_revision=expected_revision,
        apply_request_id=apply_request_id,
        brief_review_hash=brief_review_hash,
    )
    if str(session.get("state")) == "applied_unpublished":
        return _binding_readback(conn, _public_session(session), user_id=user_id)
    try:
        result = apply_session_candidate(conn, session=session, user_id=user_id, is_admin=is_admin)
        try:
            conn.commit()
        except Exception:
            # Delete only a proven uncommitted package. An ambiguous commit
            # retains bytes so a durable version can always be recovered.
            try:
                conn.rollback()
                committed = fetch_one(conn, "SELECT skill_version_id FROM skill_versions WHERE skill_version_id=%s", (result["version_id"],))
                if not committed and result.get("_package_id"):
                    from app.services.general_authoring_service import _cleanup_authoring_package
                    _cleanup_authoring_package(result["_package_id"])
            except Exception:
                pass
            raise
        # Read the actual bindings before acknowledging success in Redis.
        from app.core.database import fetch_all
        expected = {r.get('doc_id') for r in _selected_resources(session) if r.get('role') == 'reference' and r.get('doc_id')}
        if expected:
            bound = fetch_all(conn, "SELECT doc_id FROM skill_kb_bindings WHERE skill_id=%s AND enabled IS TRUE AND (binding_role IS NULL OR binding_role='reference')", (result['skill_id'],))
            if not expected <= {r['doc_id'] for r in bound}:
                raise ValueError('binding_persistence_failed')
    except Exception as exc:  # noqa: BLE001
        from app.services.authoring_form_service import AuthoringFormError
        from app.services.general_authoring_service import _reason_code

        workspace_conflict = (isinstance(exc, AuthoringFormError)
                              and (session.get('form_source') or {}).get('workspace_root_id'))
        reason = exc.code if workspace_conflict else getattr(exc, "reason_code", None) or _reason_code(exc)
        try:
            session_store.fail_session_apply(user_id=user_id, session_id=session_id, reason_code=reason)
        except Exception:  # noqa: BLE001
            pass
        if workspace_conflict:
            raise
        raise AuthoringError(reason, str(exc)) from exc
    updated = session_store.finish_session_apply(
        user_id=user_id,
        session_id=session_id,
        skill_id=result["skill_id"],
        version_id=result["version_id"],
        editor_kind=result["editor_kind"],
        editor_url=result["editor_url"],
    )
    return _binding_readback(conn, _public_session(updated), user_id=user_id)


def _organize_table_checks(conn, session, *, user_id, llm_client=None):
    return organize_checks(conn, session, raw=session['brief']['raw_text'], user_id=user_id, llm_client=llm_client)


def _quote_text_with_offsets(text):
    """Normalize typography only, retaining offsets into the untouched source."""
    punctuation = str.maketrans({'“': '"', '”': '"', '「': '"', '」': '"', '『': '"', '』': '"',
        '‘': "'", '’': "'", '。': '.', '、': ',', '【': '[', '】': ']'})
    chars, offsets = [], []
    for index, char in enumerate(text):
        if char.isspace():
            continue
        if 0xFF01 <= ord(char) <= 0xFF5E:
            char = chr(ord(char) - 0xFEE0)
        chars.append(char.translate(punctuation))
        offsets.append(index)
    return ''.join(chars), offsets


def _align_check_quotes(checks, raw, shared_source_quotes=None):
    normalized, offsets = _quote_text_with_offsets(raw)

    def locate(text):
        needle, _ = _quote_text_with_offsets(text)
        start = normalized.find(needle) if needle else -1
        if start < 0:
            return None, 'source_quote_not_found'
        if normalized.find(needle, start + 1) >= 0:
            return None, 'source_quote_ambiguous'
        return raw[offsets[start]:offsets[start + len(needle) - 1] + 1], None

    errors = []
    for number, check in enumerate(checks, 1):
        for field in ('source_quote', 'supplemental_source_quotes'):
            quotes = [check[field]] if field == 'source_quote' else check.get(field, [])
            for index, quote in enumerate(quotes):
                span, reason = locate(quote)
                if reason:
                    error = dict(item=number, reason_code=reason, source_quote=quote)
                    if field != 'source_quote':
                        error.update(field=field, index=index)
                    errors.append(error)
                elif field == 'source_quote':
                    check[field] = span
                else:
                    check[field][index] = span
    for index, quote in enumerate(shared_source_quotes or []):
        span, reason = locate(quote)
        if reason:
            errors.append(dict(item=None, field='shared_source_quotes', index=index,
                               reason_code=reason, source_quote=quote))
        else:
            shared_source_quotes[index] = span
    return errors


_CHECK_NUMBER_PREFIX = re.compile(
    r'(?m)^[ \t]*(?:#{1,6}[ \t]+)?(?:[-+*][ \t]+)?(?:\*\*|__)?'
    r'(?:\d+[.．](?!\d)|\d+[、)）]|[（(]\d+[)）]|'
    r'[一二三四五六七八九十百]+[、.．)）]|[（(][一二三四五六七八九十百]+[)）]|'
    r'[①-⑳㉑-㉟㊱-㊿])[ \t]*')


def _shared_tail_start(line):
    """Recognize generic note labels/field definitions, never a business rule."""
    text = line.strip()
    if re.match(r'^(?:补充(?:说明|原文)?|说明|备注)[：:]', text):
        return True
    quoted_name = r'(?:“[^”\n]+”|‘[^’\n]+’|"[^"\n]+"|\'[^\'\n]+\')'
    return bool(re.match(quoted_name + r'[ \t]*(?:列|字段|参数)[ \t]*(?:就是|是指|定义为|表示)', text))


def _split_numbered_checks(raw):
    """Return contiguous author originals; numbered items never depend on LLMs."""
    markers = list(_CHECK_NUMBER_PREFIX.finditer(raw))
    if not markers:
        return [], []
    # Exclude pure labels from the prefix, retaining each remaining continuous
    # range instead of joining text from opposite sides of a removed label.
    shared, chunk, offset = [], None, 0
    for line in raw[:markers[0].start()].splitlines(keepends=True):
        title = line.strip().strip('*_# \t')
        label = bool(re.fullmatch(r'[^：:。！？；;.!?,，\n]+[：:]', title))
        if label:
            if chunk is not None and raw[chunk:offset].strip():
                shared.append(raw[chunk:offset].strip())
            chunk = None
        elif chunk is None and line.strip():
            chunk = offset
        offset += len(line)
    if chunk is not None and raw[chunk:markers[0].start()].strip():
        shared.append(raw[chunk:markers[0].start()].strip())
    checks = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(raw)
        if index == len(markers) - 1:
            # A structurally marked definition/note takes precedence over an
            # adjacent continuation. Otherwise only a blank line starts shared
            # tail text; an ordinary adjacent line stays with the final item.
            lines = raw[marker.start():end].splitlines(keepends=True)
            cursor = marker.start() + len(lines[0])
            for line in lines[1:]:
                if not line.strip() or _shared_tail_start(line):
                    tail = raw[cursor:end].strip()
                    if tail:
                        shared.append(tail)
                        end = cursor
                    break
                cursor += len(line)
        quote = raw[marker.start():end].strip()
        body = _CHECK_NUMBER_PREFIX.sub('', quote, count=1).strip('*_ \t\r\n')
        checks.append(dict(label=''.join(body.split())[:12] or '检查项', instruction=quote, source_quote=quote))
    return checks, shared


def _name_numbered_checks(conn, session, checks, user_id, client):
    from app.schemas.general_authoring import CheckLabelsOutput
    try:
        labels, _ = client.call_structured_exact(task_name=GENERAL_AUTHORING_TASK,
            resolved=_assert_route_stable(conn, session), output_model=CheckLabelsOutput,
            source_context=_turn_source_context(session['session_id'], user_id), max_attempts=1,
            context=dict(object_type='check_labels', checks=[c['source_quote'] for c in checks],
                instruction='只按顺序给每项起不超过12字的短名字。返回JSON字符串数组；不拆项、不合并、不重写原文。'))
        labels = CheckLabelsOutput.model_validate(labels).root
        if len(labels) != len(checks) or any(not label.strip() for label in labels):
            return
    except Exception:
        # Names are optional presentation. A format/provider/route failure must
        # never prevent the author's numbered originals from being kept.
        return
    for check, label in zip(checks, labels):
        check['label'] = label


def _model_organize_checks(conn, session, *, raw, user_id, client, bound_reference_file_ids):
    """Unnumbered requirements retain the existing one format/quote correction."""
    from app.schemas.general_authoring import TableChecksOrganizeOutput
    from app.services.check_runner.tools import REGISTRY
    resolved = _assert_route_stable(conn, session)
    context = dict(object_type='table_checks',user_requirement=raw,
            bound_reference_file_ids=list(bound_reference_file_ids),
            platform_modules=[dict(name=name, purpose=tool.purpose) for name, tool in REGISTRY.items()],
            instruction='只整理用户明确写出的检查要点，独立判断的不同要点分别保留，仅重复表达同一判断时归并，不机械按换行切分。'
                '必须完整保留全部独立检查要点，不可漏项，不可通过删除检查项避开原话定位错误，也不新增原文未写的判定条件。'
                '不要把输出字段、资料来源、展示要求当作检查项，不新增专业标准或阈值。'
                '返回turn_type=checks及checks列表：每项含简短label、instruction（检查什么、怎么判断，只用用户写的内容）'
                '和从需求原文逐字复制的source_quote。source_quote只能取原文中的一个连续片段，不能把不同编号或不相邻段落拼接。'
                '本项在其他位置的补充原文逐段复制到supplemental_source_quotes数组；每段必须独立连续，不能拼接。'
                '对全部检查项共同适用的原文（例如输出或资料要求）逐段复制到顶层shared_source_quotes数组，宿主会分配给每项。'
                'scope_text保留范围原话及条件，scope_mode填each（逐个）或group（整组）；'
                '未写范围时scope_text填每组、scope_mode填group。检查项需要用到下列平台能力时，在tools填其名字，未用到填空列表。'
                '绑定文件是独立的资料原文来源，通过知识检索和原文读取核验；它不等于结构化说明书包。'
                '用户要求按绑定文件核对时，使用reference_original依据角色，不得因为提到说明书就要求read_drug_label。'
                '只有明确要求结构化参考库查询时才填写no_concern_requires_tools工具名数组，仅可check_drug_interactions/read_drug_label；例如相互作用检查依赖check_drug_interactions。不依赖时省略，不填空数组。'
                'no_concern_basis_roles默认为[object_original]；用户要求该项判未发现问题也必须引用资料原文时，填[object_original,reference_original]，不得省略对象原文。用户没写出任何可检查的要点时返回turn_type=ask并在assistant_text说明需要补写什么。')
    for attempt in range(2):
        try:
            draft, _ = client.call_structured_exact(task_name=GENERAL_AUTHORING_TASK, resolved=resolved,
                output_model=TableChecksOrganizeOutput, source_context=_turn_source_context(session['session_id'],user_id),
                context=deepcopy(context))
        except (ValidationError, json.JSONDecodeError) as exc:
            errors = []
            if isinstance(exc, json.JSONDecodeError):
                errors.append(dict(item=None, field=[], reason_code='invalid_json', line=exc.lineno,
                    column=exc.colno, offset=exc.pos, returned_value=exc.doc[:20000]))
            for error in exc.errors(include_url=False, include_context=False) if isinstance(exc, ValidationError) else []:
                loc = error['loc']
                number = loc[1] + 1 if len(loc) > 1 and loc[0] == 'checks' and type(loc[1]) is int else None
                errors.append(dict(item=number, field=list(loc), reason_code=error['type'],
                                   returned_value=error.get('input')))
            if attempt == 1:
                numbers = list(dict.fromkeys(e['item'] for e in errors if e['item']))
                detail = '、'.join(f'第 {n} 项' for n in numbers) + '的内容不完整。' if numbers else ''
                raise AuthoringError('checks_output_invalid', detail + '检查清单没整理完整，请重新整理；仍失败可把检查要点逐条写明。') from exc
            context.update(output_errors=errors, instruction=context['instruction'] +
                '上次整理的output_errors列出了格式不完整的位置和返回内容。请修正这些位置，返回符合要求的完整清单；原话仍须逐字来自需求原文。')
            continue
        if draft.get('turn_type') == 'ask':
            raise AuthoringError('checks_empty', '未整理出检查项，请写明检查要点后重试。')
        empty = draft.get('turn_type') != 'checks' or not draft.get('checks')
        if empty:
            draft['checks'] = []
        shared = draft.get('shared_source_quotes', [])
        errors = _align_check_quotes(draft['checks'], raw, shared)
        if not empty and not errors:
            break
        if attempt == 1:
            if empty:
                raise AuthoringError('checks_empty', '未整理出检查项，请写明检查要点后重试。')
            if errors:
                detail = '；'.join((f"第 {e['item']} 项的原话" if e['item'] else '全项适用的原话') +
                    ('在原文里找不到' if e['reason_code'] == 'source_quote_not_found' else '在原文里有多处匹配，无法唯一定位') +
                    f"（{e['reason_code']}）：“" + e['source_quote'] + '”' for e in errors)
                raise AuthoringError('checks_source_quote_invalid', detail +
                    '，请检查是否改动过原文，或把对应检查要点逐条写明。')
        context.update(quote_errors=errors, previous_checks=draft['checks'],
            previous_shared_source_quotes=shared, instruction=context['instruction'] +
            '上次quote_errors所列原话未通过定位，请返回完整清单并修正：'
            'source_quote锚定本项，补充原文逐段放supplemental_source_quotes，'
            '全项适用原文放shared_source_quotes。各段逐字复制可唯一定位的连续原文，不能改数字或拼接不同位置。')
    return draft


def organize_checks(conn, session, *, raw, user_id, llm_client=None, bound_reference_file_ids=(), sealed_ledger=False):
    """Host splits numbered originals; the model only names those fixed items."""
    from app.services.skill_brief import scoped_table_checks
    client = llm_client or LLMClient()
    numbered, shared = _split_numbered_checks(raw)
    if numbered:
        _name_numbered_checks(conn, session, numbered, user_id, client)
        draft = dict(checks=numbered, shared_source_quotes=shared)
    else:
        draft = _model_organize_checks(conn, session, raw=raw, user_id=user_id,
            client=client, bound_reference_file_ids=bound_reference_file_ids)
    for check in draft['checks']:
        supplements = list(dict.fromkeys([*check.get('supplemental_source_quotes', []), *draft.get('shared_source_quotes', [])]))
        supplements = [quote for quote in supplements if quote != check['source_quote']]
        if supplements:
            check['supplemental_source_quotes'] = supplements
            # The full original remains available both to the author and to the
            # ordinary runtime, independently of model paraphrasing.
            missing = [quote for quote in supplements if quote not in check['instruction']]
            if missing:
                check['instruction'] += '\n补充要求原文：\n' + '\n'.join(missing)
        else:
            check.pop('supplemental_source_quotes', None)
    checks = [dict(c, check_id=f'check_{i}',
                   no_concern_basis_roles=c.get('no_concern_basis_roles',['object_original']))
              for i, c in enumerate(draft['checks'], 1)]
    if bound_reference_file_ids and not re.search(r'read_drug_label|结构化说明书', raw):
        for check in checks:
            # The model may not invent a second source dependency when the
            # author selected original files. Explicit author overrides are
            # applied later by the form compiler and remain authoritative.
            required = [t for t in check.get('no_concern_requires_tools', []) if t != 'read_drug_label']
            if required:
                check['no_concern_requires_tools'] = required
            else:
                check.pop('no_concern_requires_tools', None)
    from app.services.check_runner.contract import authoring_enabled, legacy_checks
    if sealed_ledger or not authoring_enabled():
        contract = {'checks': legacy_checks(checks)}
        if any(not isinstance(c.get('source_quote'),str) or not c['source_quote'].strip() or c['source_quote'] not in raw
               for c in contract['checks']):
            raise AuthoringError('candidate_invalid','检查项必须对应你写出的检查要点原文，请重新整理。')
        return contract['checks']
    try:
        rows, _ = scoped_table_checks(checks, source_text=raw)
    except ValueError as exc:
        raise AuthoringError('candidate_invalid', '检查项及范围必须对应你写出的检查要点，请重新整理。') from exc
    return rows


def operate_bundle_asset(conn, *, session_id, payload, user_id, is_admin=False, store=None):
    """Only the member API calls this owner, never a model tool/candidate."""
    from copy import deepcopy
    from app.services.authoring_bundle_asset_service import (AssetOperation, authorized_upload,
        empty_bundle, restore_operations, with_operations, BundleAssetError)
    store = store or GeneralAuthoringDraftStore()
    session = store.get_session(user_id=user_id, session_id=session_id)
    operation_id = payload['operation_id']
    receipts = session.get('asset_operation_receipts') or {}
    if operation_id in receipts:
        if receipts[operation_id]['payload'] != payload:
            raise DraftConflict('asset_operation_replay_conflict')
        return deepcopy(receipts[operation_id]['result'])
    candidate = deepcopy(session.get('current_valid_snapshot') or {})
    if (session.get('form_source') or session.get('object_type') != 'skill'
            or (candidate.get('skill_spec') or {}).get('runtime_mode') != 'deep_agent'):
        raise AuthoringError('asset_operation_unavailable', '请在能力文件清单中操作。')
    if session.get('state') != 'ready':
        raise DraftConflict('asset_operation_session_busy')
    if session['revision'] != payload['expected_revision']:
        raise DraftConflict('revision_conflict')
    state = session.get('bundle_asset_state')
    if not state and session.get('operation') == 'revise':
        raise AuthoringError('asset_session_reopen_required', '请重新建立修订会话。')
    baseline = restore_bundle(state) if state else empty_bundle(session_id)
    operations = list(restore_operations(state or {}))
    summary = asset_summary(state) if state else baseline.summary()
    target = next((f for f in summary['files'] if f['asset_ref'] == payload.get('target_ref')), None)
    role = payload.get('role')
    if payload['action'] == 'replace':
        if not target:
            raise AuthoringError('asset_operation_target_hash_invalid', '请重新选择文件。')
        role = next((op.upload.role for op in reversed(operations) if op.upload and op.upload.file_id == target.get('source_file_id')), None)
        if not role:
            path = target['path']
            from app.services.authoring_form_assembler import ROLE_PATHS
            role = 'readme' if path == 'README.md' else next((r for r, prefix in ROLE_PATHS.items() if path.startswith(prefix + '/')), 'reference')
    try:
        upload = authorized_upload(conn, file_id=payload['file_id'], role=role, user_id=user_id, is_admin=is_admin) if payload.get('file_id') else None
        operations.append(AssetOperation(operation_id, payload['action'], user_id, baseline.asset_revision + len(operations) + 1,
            payload.get('target_ref'), payload.get('before_sha256'), upload, payload.get('confirmed', False)))
        if target:
            candidate['skill_spec']['bundle_files'] = [f for f in candidate['skill_spec'].get('bundle_files', []) if f['path'] != target['path']]
        draft = {**candidate, 'bundle_asset_state': with_operations(baseline, operations)}
        from app.services.general_authoring_service import _deep_agent_package_uploads
        _, composed = _deep_agent_package_uploads(draft)
        state = with_operations(baseline, operations, composed)
    except BundleAssetError as exc:
        raise AuthoringError(exc.code, str(exc)) from exc
    updated = store.set_bundle_assets(user_id=user_id, session_id=session_id, expected_revision=payload['expected_revision'],
        state=state, candidate=candidate, operation_id=operation_id, payload=payload)
    return deepcopy(updated['asset_operation_receipts'][operation_id]['result'])
