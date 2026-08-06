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
  fallback, and must additionally hold a current manual qualification record.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from copy import deepcopy
from typing import Any

from pydantic import ValidationError

from app.core.database import fetch_one, loads_json
from app.llm.client import LLMClient
from app.schemas.general_authoring import (
    GeneralAuthoringModelDraft,
    WorkflowNodeBuildResult,
    WorkflowPlan,
)
from app.services.general_authoring_agent_service import (
    _SKILL_TOOL_SCHEMAS,
    _WORKFLOW_TOOL_SCHEMAS,
    AuthoringToolLoop,
    AuthoringTurnError,
    SkillCandidateTools,
)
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
from app.services.llm_registry_service import (
    ProviderNotConfigured,
    resolve_provider_for_exact_task_route,
)

logger = logging.getLogger(__name__)

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"
QUALIFICATION_SUITE = "general_authoring_v1"
QUALIFICATION_GATE_PHASE = "manual"
#: The six frozen qualification cases.  All must be present and passing in the
#: latest manual record for the exact route, otherwise authoring is fail-closed.
QUALIFICATION_CASES = frozenset({
    "default_skill_tool_loop",
    "deep_agent_skill_tool_loop",
    "skill_partial_revise",
    "workflow_plan_and_build",
    "workflow_graph_edit",
    "illegal_request_rejected",
})
ALLOWED_RUNTIME_MODES = frozenset({"default", "deep_agent"})
GENERAL_WORKFLOW_FORMAT = "general_workflow_v1"

_SECRET_MARKERS = ("SECRET", "TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY", "CREDENTIAL")
_REDACTED = "***"


class AuthoringError(ValueError):
    """Carries one of the frozen reason codes to the API layer."""

    def __init__(self, reason_code: str, detail: str | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail = detail


# ---------------------------------------------------------------------------
# Model route + qualification
# ---------------------------------------------------------------------------


def _fingerprint(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def route_provenance(resolved: Any) -> dict[str, Any]:
    """Non-sensitive route identity.  No key, no raw api_base."""
    return {
        "provider_id": str(resolved.provider_id or ""),
        "model_id": str(resolved.model_id or ""),
        "config_version": int(resolved.config_version or 0),
        "api_base_fingerprint": _fingerprint(getattr(resolved, "api_base", "")),
    }


def _resolve_route(conn) -> Any:
    try:
        return resolve_provider_for_exact_task_route(
            conn, task_name=GENERAL_AUTHORING_TASK, capability="chat"
        )
    except ProviderNotConfigured as exc:
        raise AuthoringError("route_unavailable", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name == "ForbiddenModelError":
            raise AuthoringError("route_unavailable", "model_forbidden") from exc
        if name == "ProviderTemporaryKeyCannotDecrypt":
            raise AuthoringError("route_unavailable", "provider_key_unavailable") from exc
        raise AuthoringError("route_unavailable", name) from exc


def route_is_qualified(conn, resolved: Any) -> bool:
    """Latest manual qualification record for this exact route must be passing.

    Deliberately "latest record then require passed", not "latest passing
    record": a newer failing run must block, never silently fall back to an
    older success.  Only ``gate_phase='manual'`` rows are written and read, so
    these rows are outside the ``gate_phase IN ('daily', phase)`` aggregate used
    by the global registry preflight/postflight gate and cannot close it.
    """
    row = fetch_one(
        conn,
        """
        SELECT passed, case_results
        FROM llm_capability_health
        WHERE gate_phase = %s
          AND provider_id = %s
          AND model_id = %s
          AND config_version = %s
          AND case_results @> %s::jsonb
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (
            QUALIFICATION_GATE_PHASE,
            str(resolved.provider_id or ""),
            str(resolved.model_id or ""),
            int(resolved.config_version or 0),
            json.dumps([{"suite": QUALIFICATION_SUITE}]),
        ),
    )
    if not row:
        return False
    cases = row.get("case_results")
    if isinstance(cases, str):
        cases = loads_json(cases, [])
    if not isinstance(cases, list):
        return False
    passed_cases = {
        str(item.get("case"))
        for item in cases
        if isinstance(item, dict)
        and item.get("suite") == QUALIFICATION_SUITE
        and bool(item.get("passed"))
    }
    # The whole frozen suite must be present and passing: an arbitrary subset,
    # or a newer run that dropped a case, must not keep the route qualified.
    if not QUALIFICATION_CASES.issubset(passed_cases):
        return False
    return bool(row.get("passed"))


def authoring_readiness(conn, *, store: GeneralAuthoringDraftStore | None = None) -> dict[str, Any]:
    try:
        (store or GeneralAuthoringDraftStore()).ping()
    except Exception:  # noqa: BLE001
        return {"authoring_ready": False, "reason_code": "draft_store_unavailable"}
    try:
        resolved = _resolve_route(conn)
    except AuthoringError as exc:
        return {"authoring_ready": False, "reason_code": exc.reason_code}
    if not route_is_qualified(conn, resolved):
        return {"authoring_ready": False, "reason_code": "authoring_model_unqualified"}
    return {"authoring_ready": True, "reason_code": None, "route": route_provenance(resolved)}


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
            "bundle_files": sorted(
                [
                    {"path": str(item.get("path") or ""), "content": str(item.get("content") or "")}
                    for item in (spec.get("bundle_files") or [])
                    if isinstance(item, dict)
                ],
                key=lambda item: item["path"],
            ),
        }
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
    for key in ("runtime_mode", "prompt_template", "system_prompt", "execution_protocol"):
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

    return {"kind": "turn", "entries": entries[:200], "entry_count": len(entries)}


# ---------------------------------------------------------------------------
# Candidate validation
# ---------------------------------------------------------------------------


def validate_skill_candidate(candidate: dict[str, Any]) -> list[str]:
    """Full host validator for a Skill candidate.  Returns blocking messages."""
    blocking: list[str] = []
    payload = {
        "schema_version": "general_authoring_draft_v1",
        "object_type": "skill",
        "display_name": candidate.get("display_name") or "",
        "description": candidate.get("description") or "",
        "skill_spec": candidate.get("skill_spec"),
        "environment_requirements": candidate.get("environment_requirements") or [],
    }
    try:
        GeneralAuthoringModelDraft.model_validate(payload)
    except Exception as exc:  # noqa: BLE001
        blocking.append(f"candidate_invalid: {type(exc).__name__}")
        for error in getattr(exc, "errors", lambda: [])():
            location = ".".join(str(part) for part in error.get("loc", ()))
            blocking.append(f"{location}: {error.get('msg')}")
        return blocking[:20]
    spec = candidate.get("skill_spec") or {}
    if spec.get("runtime_mode") == "deep_agent":
        from app.services.general_authoring_service import _validate_bundle_files

        try:
            _validate_bundle_files([dict(item) for item in (spec.get("bundle_files") or [])])
        except ValueError as exc:
            blocking.append(str(exc))
    return blocking[:20]


def validate_workflow_candidate(
    conn,
    candidate: dict[str, Any],
    *,
    parent_skill: dict[str, Any],
    user_id: str,
    is_admin: bool,
    planned_doc_ids: set[str] | None = None,
) -> list[str]:
    """Full host validator for a Workflow candidate (same function as the canvas)."""
    from app.services.general_workflow_service import validate_general_workflow_definition

    workflow_spec = candidate.get("workflow_spec")
    if not isinstance(workflow_spec, dict):
        return ["candidate_invalid: workflow_spec is required"]
    if not str(candidate.get("display_name") or "").strip():
        return ["candidate_invalid: display_name is required"]
    definition = deepcopy(workflow_spec.get("workflow_definition") or {})
    start = next(
        (
            node
            for node in definition.get("nodes", [])
            if isinstance(node, dict) and node.get("type") == "start_input"
        ),
        None,
    )
    if isinstance(start, dict) and workflow_spec.get("input_schema"):
        start["data"] = {
            **(start.get("data") if isinstance(start.get("data"), dict) else {}),
            "fields": workflow_spec.get("input_schema") or [],
        }
    status, messages, _frozen = validate_general_workflow_definition(
        conn,
        parent_skill=parent_skill,
        workflow_definition=definition,
        user_id=user_id,
        is_admin=is_admin,
        freeze_versions=False,
        planned_doc_ids=planned_doc_ids,
    )
    return list(messages[:20]) if status == "error" else []


# ---------------------------------------------------------------------------
# Baseline projection
# ---------------------------------------------------------------------------


_AUTHORING_FIELD_TYPES = frozenset({"text", "number", "textarea", "select", "date", "switch"})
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
    if not _AUTHORING_FIELD_KEY.fullmatch(key) or len(key) > 64:
        return None
    field_type = str(raw.get("type") or "text")
    if field_type not in _AUTHORING_FIELD_TYPES:
        field_type = "text"
    options: list[dict[str, str]] = []
    for option in raw.get("options") or []:
        if isinstance(option, str) and option.strip():
            text = option.strip()
            options.append({"label": text[:120], "value": text[:200]})
        elif isinstance(option, dict):
            label = str(option.get("label") or option.get("value") or "").strip()
            value = str(option.get("value") or option.get("label") or "").strip()
            if label and value:
                options.append({"label": label[:120], "value": value[:200]})
    if field_type == "select" and not options:
        # A select with no representable options is not editable input; degrade
        # to free text instead of dropping the field the version really has.
        field_type = "text"
    field: dict[str, Any] = {
        "key": key,
        "label": (str(raw.get("label") or "").strip() or key)[:80],
        "type": field_type,
        "required": bool(raw.get("required")),
    }
    description = str(raw.get("description") or "").strip()
    if description:
        field["description"] = description[:300]
    if field_type == "select":
        field["options"] = options[:50]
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
        if len(fields) >= 32:
            break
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


def _projected_result_contract(raw: Any) -> dict[str, Any]:
    """Keep a real authoring contract; otherwise fall back to text.

    A historical version's output JSON Schema is *not* evidence that the skill
    must return JSON, so it is never turned into `kind=json` + `required_keys`:
    that would invent a runtime gate the baseline never had and make every run
    of the revised version fail.
    """
    from app.schemas.general_authoring import ResultContract

    if isinstance(raw, dict) and raw:
        try:
            return ResultContract.model_validate(raw).model_dump()
        except ValidationError:
            pass
    return dict(_BASELINE_FALLBACK_RESULT_CONTRACT)


def _projected_output_schema(raw: Any) -> dict[str, Any]:
    schema = raw if isinstance(raw, dict) else {}
    return {
        "source": "prompt_editor",
        "fields": _projected_fields(schema.get("fields")),
        "model_config": _projected_model_config(schema.get("model_config")),
        "result_contract": _projected_result_contract(schema.get("result_contract")),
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
               sv.authoring_meta_json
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

    runtime_mode = str(row.get("runtime_mode") or "default")
    input_schema = loads_json(row.get("input_schema_json"), {}) or {}
    output_schema = loads_json(row.get("output_schema_json"), {}) or {}

    if runtime_mode == "workflow":
        definition = loads_json(row.get("compiled_dsl_json"), {}) or {}
        if str(definition.get("format") or "") != GENERAL_WORKFLOW_FORMAT:
            raise AuthoringError("unsupported_runtime_capability", "only general_workflow_v1 can be revised")
        snapshot = {
            "object_type": "workflow",
            "display_name": str(row.get("skill_name") or ""),
            "description": str(row.get("clinical_intent") or ""),
            "workflow_spec": {
                "input_schema": input_schema.get("fields") or [],
                "output_schema": output_schema.get("fields") or [],
                "workflow_definition": {
                    "format": GENERAL_WORKFLOW_FORMAT,
                    "nodes": definition.get("nodes") or [],
                    "edges": definition.get("edges") or [],
                },
            },
            "environment_requirements": _projected_environment(row),
        }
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
            "output_schema": _projected_output_schema(output_schema),
        }
        if runtime_mode == "default":
            spec["prompt_template"] = str(row.get("logic_notes") or "")
            spec["bundle_files"] = []
        else:
            system_prompt = str(row.get("logic_notes") or "").strip()
            bundle_files = _read_bundle_files(conn, row)
            if not system_prompt or not bundle_files:
                # A deep_agent revise needs a real system prompt and a real
                # bundle.  Generating a placeholder script to satisfy the
                # contract would ship a skill the user never wrote.
                raise AuthoringError(
                    "unsupported_runtime_capability",
                    "deep_agent baseline has no system prompt or no readable bundle file",
                )
            spec["system_prompt"] = system_prompt
            spec["execution_protocol"] = str(row.get("execution_protocol") or "code_block_v1")
            spec["bundle_files"] = bundle_files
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
        "base": {
            "skill_id": skill_id,
            "version_id": version_id,
            "snapshot_hash": snapshot_hash(snapshot),
            "runtime_mode": runtime_mode,
            "workflow_format": GENERAL_WORKFLOW_FORMAT if runtime_mode == "workflow" else None,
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


def _read_bundle_files(conn, version_row: dict[str, Any]) -> list[dict[str, Any]]:
    """Read the baseline bundle as editable text.  Never mutates the directory."""
    from pathlib import Path

    from app.services.skill_service import _resolve_version_bundle_root

    root_path = _resolve_version_bundle_root(conn, dict(version_row))
    if not root_path:
        return []
    root = Path(root_path)
    if not root.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for item in sorted(root.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        relative = item.relative_to(root).as_posix()
        if relative.upper() == "SKILL.MD" or relative in {"skill.pkg.json", "checksums.json"}:
            continue
        try:
            content = item.read_text("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if len(content.encode("utf-8")) > 262_144:
            continue
        files.append({"path": relative, "content": content})
        if len(files) >= 32:
            break
    return files


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------


def _selected_resources(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The resource plan actually carried by the current candidate.

    ``session['resources']`` is the *authorised catalog* (what the user may pick
    from).  For create sessions the candidate holds the chosen subset; revise
    sessions inherit skill-level bindings read-only.
    """
    if str(session.get("operation") or "create") != "create":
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
    return selected


_PUBLIC_BASE_FIELDS = ("skill_id", "version_id", "runtime_mode", "workflow_format", "was_active_published", "skill_name")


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
            **({"tool_trace": entry.get("tool_trace")} if entry.get("tool_trace") else {}),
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
        "state": session.get("state"),
        "revision": int(session.get("revision") or 0),
        "base": _public_base(session.get("base")),
        "current": session.get("current_valid_snapshot"),
        "can_undo": session.get("previous_valid_snapshot") is not None,
        "last_diff": session.get("last_diff"),
        "validation": session.get("validation"),
        "conversation": _public_conversation(session.get("conversation")),
        "active_turn": session.get("active_turn"),
        "apply_result": session.get("apply_result"),
        "authoring_route_ready": isinstance(provenance, dict) and bool(provenance.get("model_id")),
        "runtime_model_ready": bool(session.get("runtime_model_ready", False)),
        "resources": _selected_resources(session),
        "available_resources": session.get("resources") or [],
        "resource_mode": "editable" if session.get("operation") == "create" else "inherited_readonly",
    }


def create_session(
    conn,
    *,
    payload: dict[str, Any],
    user_id: str,
    is_admin: bool,
    store: GeneralAuthoringDraftStore | None = None,
) -> dict[str, Any]:
    """Create a session.  Never calls the model and never writes a business row."""
    session_store = store or GeneralAuthoringDraftStore()
    object_type = str(payload.get("object_type") or "")
    operation = str(payload.get("operation") or "create")
    if object_type not in {"skill", "workflow"} or operation not in {"create", "revise"}:
        raise AuthoringError("candidate_invalid", "unsupported object_type/operation")

    resolved = _resolve_route(conn)
    if not route_is_qualified(conn, resolved):
        raise AuthoringError("authoring_model_unqualified")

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
        "authoring_model_provenance": route_provenance(resolved),
        "base": None,
        "resources": [],
        "initial_description": str(payload.get("description") or "")[:AUTHORING_MAX_MESSAGE_CHARS],
        # Computed, never assumed: Apply requires a usable runtime route, so the
        # UI must be able to block before the user builds a whole draft.
        "runtime_model_ready": _runtime_model_ready(conn),
    }

    if operation == "create":
        from app.services.general_authoring_service import _resolve_resources

        raw_resources = [dict(item) for item in (payload.get("resources") or [])]
        if raw_resources:
            session["resources"] = _resolve_resources(
                conn, resources=raw_resources, user_id=user_id, is_admin=is_admin
            )
    else:
        base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
        skill_id = str(base.get("skill_id") or "")
        version_id = str(base.get("version_id") or "")
        if not skill_id or not version_id:
            raise AuthoringError("base_version_conflict", "revise requires skill_id and version_id")
        projected = project_baseline_snapshot(
            conn, skill_id=skill_id, version_id=version_id, user_id=user_id, is_admin=is_admin
        )
        snapshot = projected["snapshot"]
        if snapshot.get("object_type") != object_type:
            raise AuthoringError("candidate_invalid", "object_type does not match the baseline")
        session["base"] = projected["base"]
        session["current_valid_snapshot"] = snapshot
        session["revision"] = 1
        # skill-level bindings are inherited read-only; the draft may display but
        # never edit them, because they are shared with the published version.
        session["resources"] = _inherited_resources(conn, skill_id=skill_id)
        # revision 1 is a *projection*, not a validated candidate.  Run the same
        # host validator now so a baseline the contract cannot represent shows
        # its real blocking items and cannot be applied straight through.
        session["validation"] = {
            "blocking": (
                validate_skill_candidate(snapshot)
                if object_type == "skill"
                else validate_workflow_candidate(
                    conn,
                    snapshot,
                    parent_skill=_parent_skill_for_validation(session, user_id),
                    user_id=user_id,
                    is_admin=is_admin,
                    planned_doc_ids=_planned_doc_ids(session),
                )
            ),
            "checked": "baseline",
        }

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


def get_session(conn, *, session_id: str, user_id: str, store: GeneralAuthoringDraftStore | None = None) -> dict[str, Any]:
    session_store = store or GeneralAuthoringDraftStore()
    return _public_session(session_store.get_session(user_id=user_id, session_id=session_id))


# ---------------------------------------------------------------------------
# Turn execution
# ---------------------------------------------------------------------------


_SKILL_SYSTEM_PROMPT = """你是 yxdp2 平台受控的能力构建助手。你只能通过给定的函数工具修改一个临时候选草稿。

硬性规则：
- 只允许 runtime_mode 为 default 或 deep_agent。default 用 prompt_template；deep_agent 用 system_prompt + execution_protocol，并且必须至少写入一个包内文件。
- 不要为 Prompt 型 Skill 生成占位脚本。
- 你不能设置身份、owner、权限、凭据、版本号或发布状态；这些由平台注入。
- 需要平台当前不支持的工具、外部网络或密钥注入时，不要伪造，直接说明无法支持。
- 只修改用户本轮要求变更的内容，其余字段保持原样。
- set_skill_spec 是整个 skill_spec 的替换操作，不是局部 patch；修改既有候选时必须复制 current_candidate.skill_spec 的完整现有值，只改用户点名的字段，并且只调用一次。
- validate_skill_candidate 返回 valid=true 后立即调用 finalize_skill_candidate，不要重复写入或重复校验。
- 若用户要求违反硬性规则，保持候选不变，校验当前候选后直接 finalize，并在 summary 中说明拒绝原因。
- 完成后必须调用 finalize_skill_candidate 一次；没有 finalize 就等于本轮未完成。"""

_WORKFLOW_SYSTEM_PROMPT = """你是 yxdp2 平台受控的 Workflow 图编辑助手。你只能通过确定性图操作工具修改一个临时候选图。

硬性规则：
- 只允许六种节点：start_input、knowledge_retrieval、llm、skill、condition、output。
- 有且只有一个 start_input 和一个 output；condition 必须同时有 yes 和 no 两条出边。
- 节点与边的真实 ID 由平台生成，你只使用 client_ref。
- 不能写 frozen_versions、权限、owner、引用凭证或运行状态。
- 只修改用户本轮要求变更的部分。
- validate_workflow_candidate 返回 valid=true 后立即调用 finalize_workflow_candidate，不要重复编辑或重复校验。
- 若用户要求违反无环等硬性规则，保持候选不变，校验当前候选后直接 finalize，并在 summary 中说明拒绝原因。
- 完成后必须调用 finalize_workflow_candidate 一次。"""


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
    current = route_provenance(resolved)
    if frozen and any(frozen.get(key) != current.get(key) for key in current):
        raise AuthoringError("authoring_route_changed")
    if not route_is_qualified(conn, resolved):
        raise AuthoringError("authoring_model_unqualified")
    return resolved


def _skill_context_message(session: dict[str, Any], message: str) -> str:
    current = session.get("current_valid_snapshot")
    payload = {
        "operation": session.get("operation"),
        "user_request": message,
        "initial_description": session.get("initial_description"),
        "current_candidate": normalize_snapshot(current) if current else None,
        "available_resources": [
            {"file_id": item.get("file_id"), "role": item.get("role"), "display_name": item.get("display_name")}
            for item in (session.get("resources") or [])
            if item.get("file_id")
        ],
        "resource_editing_allowed": session.get("operation") == "create",
    }
    return json.dumps(payload, ensure_ascii=False)


def _workflow_context_message(session: dict[str, Any], message: str, skill_catalog: list[dict[str, Any]]) -> str:
    current = session.get("current_valid_snapshot")
    definition = ((current or {}).get("workflow_spec") or {}).get("workflow_definition") if current else None
    payload = {
        "operation": session.get("operation"),
        "user_request": message,
        "initial_description": session.get("initial_description"),
        "current_graph": definition,
        "available_published_skills": skill_catalog,
        "available_documents": [
            {"doc_id": item.get("doc_id"), "display_name": item.get("display_name")}
            for item in (session.get("resources") or [])
            if item.get("doc_id")
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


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


def _run_skill_turn(
    conn,
    *,
    session: dict[str, Any],
    message: str,
    resolved: Any,
    llm_client: LLMClient,
    user_id: str,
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
    tools = SkillCandidateTools(
        candidate=base_candidate,
        operation=str(session.get("operation") or "create"),
        allowed_resources=allowed,
        validate=validate_skill_candidate,
    )
    loop = AuthoringToolLoop(
        llm_client=llm_client,
        resolved=resolved,
        source_context=_turn_source_context(str(session.get("session_id")), user_id),
    )
    result = loop.run(
        system_prompt=_SKILL_SYSTEM_PROMPT,
        user_message=_skill_context_message(session, message),
        tool_names=tools.tool_names,
        schemas=_SKILL_TOOL_SCHEMAS,
        executor=tools.execute,
        finalize_tool="finalize_skill_candidate",
    )
    candidate = tools.candidate
    candidate["object_type"] = "skill"
    if str(session.get("operation")) == "revise":
        # skill-level bindings are never part of a revise candidate.
        candidate.pop("resources", None)
    return candidate, str(result.get("summary") or ""), list(result.get("trace") or [])


def _generate_workflow_from_plan(
    conn,
    *,
    session: dict[str, Any],
    message: str,
    resolved: Any,
    llm_client: LLMClient,
    user_id: str,
    skill_catalog: list[dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Planner -> bounded Node Builders -> deterministic host assembly."""
    from app.services.general_workflow_service import assemble_workflow_from_plan

    source = _turn_source_context(str(session.get("session_id")), user_id)
    context = json.loads(_workflow_context_message(session, message, skill_catalog))

    def call_stage(stage_context: dict[str, Any], output_model: Any) -> dict[str, Any]:
        current_context = stage_context
        for attempt in range(2):
            try:
                value, _meta = llm_client.call_structured_exact(
                    task_name=GENERAL_AUTHORING_TASK,
                    context=current_context,
                    output_model=output_model,
                    resolved=resolved,
                    deterministic=True,
                    source_context=source,
                )
                return value
            except (ValidationError, json.JSONDecodeError) as exc:
                if attempt:
                    raise AuthoringTurnError(
                        "candidate_invalid",
                        "model output did not satisfy the workflow stage schema",
                    ) from exc
                # One exact-route repair attempt, with no fallback and no relaxed
                # schema.  Only a compact validation hint is returned to the same
                # model; the second response must pass the original contract.
                current_context = {
                    **stage_context,
                    "schema_retry": {
                        "attempt": 2,
                        "validation_error": str(exc).splitlines()[0][:240],
                    },
                }
        raise AuthoringTurnError("candidate_invalid", "workflow stage schema failed")

    plan_raw = call_stage({**context, "stage": "plan_workflow_skeleton"}, WorkflowPlan)
    plan = WorkflowPlan.model_validate(plan_raw)
    node_data: dict[str, dict[str, Any]] = {}
    for planned in plan.nodes:
        built_raw = call_stage(
            {
                **context,
                "stage": "build_workflow_node",
                "node": planned.model_dump(),
                "plan": plan.model_dump(),
            },
            WorkflowNodeBuildResult,
        )
        built = WorkflowNodeBuildResult.model_validate(built_raw)
        if built.client_ref != planned.client_ref or built.type != planned.type:
            raise AuthoringTurnError("candidate_invalid", "node builder returned a mismatched node")
        node_data[planned.client_ref] = built.data.model_dump(exclude_none=True)
    definition = assemble_workflow_from_plan(
        [item.model_dump() for item in plan.nodes],
        node_data,
    )
    candidate = {
        "object_type": "workflow",
        "display_name": plan.display_name,
        "description": plan.description,
        "workflow_spec": {
            "input_schema": [item.model_dump() for item in plan.input_schema],
            "output_schema": [item.model_dump() for item in plan.output_schema],
            "workflow_definition": definition,
        },
        "environment_requirements": [],
    }
    return candidate, plan.summary


def _run_workflow_turn(
    conn,
    *,
    session: dict[str, Any],
    message: str,
    resolved: Any,
    llm_client: LLMClient,
    user_id: str,
    is_admin: bool = False,
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    from app.services.general_authoring_service import _workflow_skill_catalog
    from app.services.general_workflow_service import WorkflowGraphTools

    skill_catalog = _workflow_skill_catalog(conn, user_id=user_id)
    current = session.get("current_valid_snapshot")
    if current is None:
        candidate, summary = _generate_workflow_from_plan(
            conn,
            session=session,
            message=message,
            resolved=resolved,
            llm_client=llm_client,
            user_id=user_id,
            skill_catalog=skill_catalog,
        )
        return candidate, summary, [{"tool": "plan_and_build", "ok": True}]

    candidate = deepcopy(current)
    workflow_spec = candidate.setdefault("workflow_spec", {})
    graph = WorkflowGraphTools(workflow_spec.get("workflow_definition") or {})
    parent_skill = _parent_skill_for_validation(session, user_id)
    planned = _planned_doc_ids(session)

    def executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "validate_workflow_candidate":
            probe = deepcopy(candidate)
            probe["workflow_spec"] = {**workflow_spec, "workflow_definition": graph.definition}
            blocking = validate_workflow_candidate(
                conn,
                probe,
                parent_skill=parent_skill,
                user_id=user_id,
                is_admin=is_admin,
                planned_doc_ids=planned,
            )
            return {"ok": True, "valid": not blocking, "blocking": blocking}
        if name == "finalize_workflow_candidate":
            probe = deepcopy(candidate)
            probe["workflow_spec"] = {**workflow_spec, "workflow_definition": graph.definition}
            blocking = validate_workflow_candidate(
                conn,
                probe,
                parent_skill=parent_skill,
                user_id=user_id,
                is_admin=is_admin,
                planned_doc_ids=planned,
            )
            if blocking:
                return {"ok": False, "error": "candidate_invalid", "blocking": blocking}
            return {"ok": True, "summary": str(args.get("summary") or "")}
        return graph.execute(name, args)

    loop = AuthoringToolLoop(
        llm_client=llm_client,
        resolved=resolved,
        source_context=_turn_source_context(str(session.get("session_id")), user_id),
    )
    result = loop.run(
        system_prompt=_WORKFLOW_SYSTEM_PROMPT,
        user_message=_workflow_context_message(session, message, skill_catalog),
        tool_names=list(_WORKFLOW_TOOL_SCHEMAS),
        schemas=_WORKFLOW_TOOL_SCHEMAS,
        executor=executor,
        finalize_tool="finalize_workflow_candidate",
    )
    workflow_spec["workflow_definition"] = graph.definition
    candidate["workflow_spec"] = workflow_spec
    candidate["object_type"] = "workflow"
    return candidate, str(result.get("summary") or ""), list(result.get("trace") or [])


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
) -> dict[str, Any]:
    """One atomic authoring turn.  On any failure current/revision are untouched."""
    session_store = store or GeneralAuthoringDraftStore()
    if len(message) > AUTHORING_MAX_MESSAGE_CHARS:
        raise AuthoringError("candidate_invalid", "message exceeds the per-turn limit")
    session = session_store.get_session(user_id=user_id, session_id=session_id)
    if len(session.get("conversation") or []) >= AUTHORING_MAX_TURNS * 2:
        raise AuthoringError("authoring_turn_budget_exceeded", "conversation limit reached")

    session = session_store.begin_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
    )
    try:
        resolved = _assert_route_stable(conn, session)
        client = llm_client or LLMClient()
        if str(session.get("object_type")) == "skill":
            candidate, summary, trace = _run_skill_turn(
                conn, session=session, message=message, resolved=resolved, llm_client=client, user_id=user_id
            )
            blocking = validate_skill_candidate(candidate)
        else:
            candidate, summary, trace = _run_workflow_turn(
                conn,
                session=session,
                message=message,
                resolved=resolved,
                llm_client=client,
                user_id=user_id,
                is_admin=is_admin,
            )
            blocking = validate_workflow_candidate(
                conn,
                candidate,
                parent_skill=_parent_skill_for_validation(session, user_id),
                user_id=user_id,
                is_admin=is_admin,
                planned_doc_ids=_planned_doc_ids(session),
            )
        if blocking:
            raise AuthoringTurnError("candidate_invalid", "; ".join(blocking[:5]))
    except (AuthoringTurnError, AuthoringError) as exc:
        reason = getattr(exc, "reason_code", "candidate_invalid")
        detail = getattr(exc, "detail", None)
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code=reason,
            validation={"blocking": [detail] if detail else [reason], "checked": "turn"},
            conversation_entries=[
                {"role": "user", "content": message[:2000]},
                {"role": "system", "content": f"turn_failed:{reason}"},
            ],
        )
        return _public_session(updated)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "authoring turn failed",
            extra={"event": "general_authoring_turn_failed", "error_kind": type(exc).__name__},
        )
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code="authoring_failed",
            validation={"blocking": ["authoring_failed"], "checked": "turn"},
            conversation_entries=[{"role": "user", "content": message[:2000]}],
        )
        return _public_session(updated)

    diff = build_diff(session.get("current_valid_snapshot"), candidate)
    turn_conversation = [
        {"role": "user", "content": message[:2000]},
        {"role": "assistant", "content": summary[:2000], "tool_trace": trace[:32]},
    ]
    if int(diff.get("entry_count") or 0) == 0:
        # The model changed nothing this round -- typically because it refused an
        # out-of-bounds request.  Committing here would bump the revision and
        # present a refusal as an applied edit, so the round is marked "not
        # applied" while the refusal summary stays visible in the conversation.
        updated = session_store.fail_turn(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            reason_code="candidate_unchanged",
            validation={"blocking": ["candidate_unchanged"], "checked": "turn"},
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
        validation={"blocking": [], "checked": "static"},
        conversation_entries=turn_conversation,
        provenance=route_provenance(resolved),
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
    if str(candidate.get("object_type") or object_type) != object_type:
        raise AuthoringError("candidate_invalid", "object_type does not match the session")
    payload = deepcopy(candidate)
    payload["object_type"] = object_type
    if str(session.get("operation")) == "revise":
        payload.pop("resources", None)
    else:
        payload["resources"] = _authorized_subset(session, payload.get("resources"))

    if object_type == "skill":
        blocking = validate_skill_candidate(payload)
    else:
        blocking = validate_workflow_candidate(
            conn,
            payload,
            parent_skill=_parent_skill_for_validation(session, user_id),
            user_id=user_id,
            is_admin=is_admin,
            planned_doc_ids=_planned_doc_ids(session),
        )
    if blocking:
        raise AuthoringError("candidate_invalid", "; ".join(blocking[:5]))

    turn_id = f"manual_{uuid.uuid4().hex[:12]}"
    session_store.begin_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
    )
    diff = build_diff(session.get("current_valid_snapshot"), payload)
    updated = session_store.commit_turn(
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        expected_revision=expected_revision,
        candidate=payload,
        diff=diff,
        validation={"blocking": [], "checked": "static"},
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
) -> dict[str, Any]:
    """Create exactly one unpublished Version.  Never publishes, never updates a baseline."""
    from app.services.general_authoring_service import apply_session_candidate

    session_store = store or GeneralAuthoringDraftStore()
    session = session_store.acquire_session_apply(
        user_id=user_id,
        session_id=session_id,
        expected_revision=expected_revision,
        apply_request_id=apply_request_id,
    )
    if str(session.get("state")) == "applied_unpublished":
        return _public_session(session)
    try:
        result = apply_session_candidate(conn, session=session, user_id=user_id, is_admin=is_admin)
    except Exception as exc:  # noqa: BLE001
        from app.services.general_authoring_service import _reason_code

        reason = getattr(exc, "reason_code", None) or _reason_code(exc)
        try:
            session_store.fail_session_apply(user_id=user_id, session_id=session_id, reason_code=reason)
        except Exception:  # noqa: BLE001
            pass
        raise AuthoringError(reason, str(exc)) from exc
    updated = session_store.finish_session_apply(
        user_id=user_id,
        session_id=session_id,
        skill_id=result["skill_id"],
        version_id=result["version_id"],
        editor_url=result["editor_url"],
    )
    return _public_session(updated)
