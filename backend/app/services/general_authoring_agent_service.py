"""Controlled authoring Build Agent.

The model never writes a business object.  Every tool call in this module
mutates an in-memory *candidate* only; the candidate is promoted to a new draft
revision by :mod:`app.services.general_authoring_service` after the host
validator passes.  Identity, owner, ACL, credential state, version IDs, publish
state and knowledge receipts are injected by the host and are not reachable from
any tool schema here.

The loop deliberately uses one exact, pre-resolved Registry route.  There is no
mock mode and no fallback: a build that cannot reach its strong model fails
closed instead of quietly producing a weak draft.
"""

from __future__ import annotations

import copy
import json
import logging
import time
from typing import Any, Callable

from app.llm.client import LLMClient
from app.services.llm_registry_service import ResolvedProvider

logger = logging.getLogger(__name__)

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"

MAX_MODEL_ROUNDS = 8
MAX_TOOL_CALLS = 24
TURN_BUDGET_SECONDS = 60.0

_STRING = {"type": "string"}


class AuthoringTurnError(RuntimeError):
    """Fails the whole turn with a fixed reason code; candidate is discarded."""

    def __init__(self, reason_code: str, detail: str | None = None) -> None:
        super().__init__(reason_code if not detail else f"{reason_code}: {detail}")
        self.reason_code = reason_code
        self.detail = detail


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_FIELD_SCHEMA = _obj(
    {
        "key": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
        "label": _STRING,
        "type": {"type": "string", "enum": ["text", "number", "textarea", "select", "date", "switch"]},
        "required": {"type": "boolean"},
        "description": _STRING,
        "options": {
            "type": "array",
            "items": _obj({"label": _STRING, "value": _STRING}, ["label", "value"]),
        },
    },
    ["key", "label", "type"],
)

_SKILL_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "set_skill_identity": _obj(
        {"display_name": _STRING, "description": _STRING},
        ["display_name", "description"],
    ),
    "set_skill_spec": _obj(
        {
            "runtime_mode": {"type": "string", "enum": ["default", "deep_agent"]},
            "input_schema": _obj(
                {"fields": {"type": "array", "items": _FIELD_SCHEMA}},
                ["fields"],
            ),
            "output_schema": _obj(
                {
                    "fields": {"type": "array", "items": _FIELD_SCHEMA},
                    "result_contract": _obj(
                        {
                            "kind": {"type": "string", "enum": ["text", "json", "file"]},
                            "description": _STRING,
                            "required_keys": {"type": "array", "items": _STRING},
                        },
                        ["kind", "description"],
                    ),
                },
                ["result_contract"],
            ),
            "prompt_template": _STRING,
            "system_prompt": _STRING,
            "execution_protocol": {"type": "string", "enum": ["code_block_v1", "tool_runtime_v1"]},
            "use_bound_references_when_relevant": {"type": "boolean"},
        },
        ["runtime_mode", "input_schema", "output_schema"],
    ),
    "put_bundle_file": _obj({"path": _STRING, "content": _STRING}, ["path", "content"]),
    "delete_bundle_file": _obj({"path": _STRING}, ["path"]),
    "set_resource_plan": _obj(
        {
            "resources": {
                "type": "array",
                "items": _obj(
                    {
                        "file_id": _STRING,
                        "role": {"type": "string", "enum": ["reference", "sample", "data_source"]},
                    },
                    ["file_id", "role"],
                ),
            }
        },
        ["resources"],
    ),
    "set_environment_requirements": _obj(
        {
            "requirements": {
                "type": "array",
                "items": _obj(
                    {
                        "name": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{0,63}$"},
                        "purpose": _STRING,
                        "required": {"type": "boolean"},
                        "default": _STRING,
                    },
                    ["name", "purpose"],
                ),
            }
        },
        ["requirements"],
    ),
    "validate_skill_candidate": _obj({}, []),
    "finalize_skill_candidate": _obj({"summary": _STRING}, ["summary"]),
}

_NODE_TYPES = ["start_input", "knowledge_retrieval", "llm", "skill", "condition", "output"]

_WORKFLOW_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "add_workflow_node": _obj(
        {
            "type": {"type": "string", "enum": _NODE_TYPES},
            "client_ref": _STRING,
            "data": {"type": "object"},
        },
        ["type", "client_ref", "data"],
    ),
    "update_workflow_node": _obj(
        {"node_ref": _STRING, "patch": {"type": "object"}},
        ["node_ref", "patch"],
    ),
    "delete_workflow_node": _obj({"node_ref": _STRING}, ["node_ref"]),
    "connect_workflow_nodes": _obj(
        {
            "source_ref": _STRING,
            "target_ref": _STRING,
            "source_handle": {"type": "string", "enum": ["yes", "no"]},
        },
        ["source_ref", "target_ref"],
    ),
    "disconnect_workflow_nodes": _obj(
        {
            "source_ref": _STRING,
            "target_ref": _STRING,
            "source_handle": {"type": "string", "enum": ["yes", "no"]},
        },
        ["source_ref", "target_ref"],
    ),
    "set_condition_branch": _obj(
        {
            "condition_ref": _STRING,
            "branch": {"type": "string", "enum": ["yes", "no"]},
            "target_ref": _STRING,
        },
        ["condition_ref", "branch", "target_ref"],
    ),
    "validate_workflow_candidate": _obj({}, []),
    "finalize_workflow_candidate": _obj({"summary": _STRING}, ["summary"]),
}

_TOOL_DESCRIPTIONS = {
    "set_skill_identity": "设置 Skill 名称与用途说明。",
    "set_skill_spec": "设置运行方式、输入输出契约和提示词；default 用 prompt_template，deep_agent 用 system_prompt+execution_protocol。",
    "put_bundle_file": "写入或覆盖一个 deep_agent 包内相对路径文件。",
    "delete_bundle_file": "删除一个已写入的包内文件。",
    "set_resource_plan": "设置知识库/文件绑定计划，只能引用已授权的 file_id；修改既有 Skill 时不可用。",
    "set_environment_requirements": "声明非敏感环境变量；禁止任何密钥值。",
    "validate_skill_candidate": "对当前候选草稿运行完整校验，返回阻断项。",
    "finalize_skill_candidate": "候选草稿完成时调用一次，提交本轮结果。",
    "add_workflow_node": "新增一个六类节点之一，client_ref 是本轮临时引用。",
    "update_workflow_node": "对已有节点的 data 做局部更新。",
    "delete_workflow_node": "删除节点及其相关连线。",
    "connect_workflow_nodes": "连接两个节点；source 为 condition 时必须给出 yes/no handle。",
    "disconnect_workflow_nodes": "断开一条连线。",
    "set_condition_branch": "原子替换 condition 指定分支的唯一出边。",
    "validate_workflow_candidate": "对当前候选图运行完整校验，返回阻断项。",
    "finalize_workflow_candidate": "候选图完成时调用一次，提交本轮结果。",
}


def _tool_definitions(names: list[str], schemas: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": _TOOL_DESCRIPTIONS.get(name, name),
                "parameters": schemas[name],
            },
        }
        for name in names
    ]


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if raw is None or str(raw).strip() == "":
        return {}
    try:
        value = json.loads(str(raw))
    except (TypeError, ValueError) as exc:
        raise AuthoringTurnError("candidate_invalid", "tool arguments are not valid JSON") from exc
    if not isinstance(value, dict):
        raise AuthoringTurnError("candidate_invalid", "tool arguments must be a JSON object")
    return value


def _check_arguments(name: str, schema: dict[str, Any], args: dict[str, Any]) -> None:
    """Reject unknown fields and missing required fields before executing."""
    allowed = set(schema.get("properties") or {})
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise ValueError(f"{name} rejected unknown fields: {unknown}")
    missing = [key for key in schema.get("required") or [] if key not in args]
    if missing:
        raise ValueError(f"{name} is missing required fields: {missing}")


class AuthoringToolLoop:
    """Bounded, host-controlled tool loop over one exact model route."""

    def __init__(
        self,
        *,
        llm_client: LLMClient,
        resolved: ResolvedProvider,
        source_context: dict[str, Any],
        max_model_rounds: int = MAX_MODEL_ROUNDS,
        max_tool_calls: int = MAX_TOOL_CALLS,
        budget_seconds: float = TURN_BUDGET_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._llm = llm_client
        self._resolved = resolved
        self._source_context = source_context
        self._max_model_rounds = max_model_rounds
        self._max_tool_calls = max_tool_calls
        self._budget_seconds = budget_seconds
        self._clock = clock

    def run(
        self,
        *,
        system_prompt: str,
        user_message: str,
        tool_names: list[str],
        schemas: dict[str, dict[str, Any]],
        executor: Callable[[str, dict[str, Any]], dict[str, Any]],
        finalize_tool: str,
        should_continue: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        tools = _tool_definitions(tool_names, schemas)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        started = self._clock()
        trace: list[dict[str, Any]] = []
        tool_call_count = 0

        for _round in range(self._max_model_rounds):
            if should_continue is not None:
                should_continue()
            if self._clock() - started > self._budget_seconds:
                raise AuthoringTurnError("authoring_turn_budget_exceeded", "time budget")
            response = self._llm.chat_tools_exact(
                task_name=GENERAL_AUTHORING_TASK,
                resolved=self._resolved,
                messages=messages,
                tools=tools,
                source_context=self._source_context,
            )
            calls = response.get("tool_calls") or []
            if not calls:
                # No tool call and no finalize: the model answered in prose, which
                # is never a commit signal.
                raise AuthoringTurnError("candidate_invalid", "model returned no tool call")
            messages.append({
                "role": "assistant",
                "content": response.get("content") or "",
                "tool_calls": response.get("raw_tool_calls") or [],
            })
            for call in calls:
                tool_call_count += 1
                if tool_call_count > self._max_tool_calls:
                    raise AuthoringTurnError("authoring_turn_budget_exceeded", "tool call budget")
                name = str(call.get("name") or "")
                if name not in schemas or name not in tool_names:
                    result: dict[str, Any] = {"ok": False, "error": f"unknown tool: {name}"}
                else:
                    args = _parse_arguments(call.get("arguments"))
                    try:
                        _check_arguments(name, schemas[name], args)
                        result = executor(name, args)
                    except AuthoringTurnError:
                        raise
                    except (ValueError, TypeError, KeyError) as exc:
                        result = {"ok": False, "error": str(exc)}
                trace.append({"tool": name, "ok": bool(result.get("ok"))})
                messages.append({
                    "role": "tool",
                    "tool_call_id": str(call.get("id") or name),
                    "content": json.dumps(result, ensure_ascii=False)[:4000],
                })
                if name == finalize_tool and result.get("ok"):
                    return {"summary": result.get("summary") or "", "trace": trace}
        raise AuthoringTurnError("authoring_turn_budget_exceeded", "model rounds")


class SkillCandidateTools:
    """Tool executor for Skill drafts.  Mutates the in-memory candidate only."""

    def __init__(
        self,
        *,
        candidate: dict[str, Any],
        operation: str,
        allowed_resources: dict[str, dict[str, Any]],
        validate: Callable[[dict[str, Any]], list[str]],
    ) -> None:
        self.candidate = copy.deepcopy(candidate)
        self._operation = operation
        self._allowed_resources = allowed_resources
        self._validate = validate
        self.summary = ""

    @property
    def tool_names(self) -> list[str]:
        names = list(_SKILL_TOOL_SCHEMAS)
        if self._operation == "revise":
            names.remove("set_resource_plan")
        return names

    def _spec(self) -> dict[str, Any]:
        spec = self.candidate.get("skill_spec")
        if not isinstance(spec, dict):
            spec = {}
            self.candidate["skill_spec"] = spec
        return spec

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"unknown tool: {name}"}
        return handler(args)

    def _tool_set_skill_identity(self, args: dict[str, Any]) -> dict[str, Any]:
        self.candidate["display_name"] = str(args["display_name"]).strip()
        self.candidate["description"] = str(args["description"]).strip()
        return {"ok": True}

    def _tool_set_skill_spec(self, args: dict[str, Any]) -> dict[str, Any]:
        spec = self._spec()
        runtime_mode = str(args["runtime_mode"])
        spec["runtime_mode"] = runtime_mode
        input_schema = dict(args["input_schema"])
        input_schema["source"] = "prompt_editor"
        spec["input_schema"] = input_schema
        output_schema = dict(args["output_schema"])
        output_schema["source"] = "prompt_editor"
        output_schema.setdefault("fields", [])
        spec["output_schema"] = output_schema
        if runtime_mode == "default":
            spec["prompt_template"] = str(args.get("prompt_template") or "").strip()
            spec.pop("system_prompt", None)
            spec.pop("execution_protocol", None)
            spec["bundle_files"] = []
        else:
            spec["system_prompt"] = str(args.get("system_prompt") or "").strip()
            spec["execution_protocol"] = str(args.get("execution_protocol") or "code_block_v1")
            spec.pop("prompt_template", None)
            spec.setdefault("bundle_files", [])
        if args.get("use_bound_references_when_relevant"):
            spec["knowledge_policy"] = {"use_bound_references_when_relevant": True}
        else:
            spec.pop("knowledge_policy", None)
        return {"ok": True}

    def _tool_put_bundle_file(self, args: dict[str, Any]) -> dict[str, Any]:
        spec = self._spec()
        if spec.get("runtime_mode") != "deep_agent":
            raise ValueError("bundle files are only valid for deep_agent skills")
        files = [dict(item) for item in (spec.get("bundle_files") or [])]
        path = str(args["path"]).strip()
        content = str(args["content"])
        for item in files:
            if item.get("path") == path:
                item["content"] = content
                break
        else:
            files.append({"path": path, "content": content})
        spec["bundle_files"] = files
        return {"ok": True, "bundle_file_count": len(files)}

    def _tool_delete_bundle_file(self, args: dict[str, Any]) -> dict[str, Any]:
        spec = self._spec()
        path = str(args["path"]).strip()
        files = [dict(item) for item in (spec.get("bundle_files") or []) if item.get("path") != path]
        if len(files) == len(spec.get("bundle_files") or []):
            raise ValueError(f"bundle file not found: {path}")
        spec["bundle_files"] = files
        return {"ok": True, "bundle_file_count": len(files)}

    def _tool_set_resource_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        if self._operation == "revise":
            # skill_kb_bindings / skill_data_tables are skill-level, so editing them
            # during revise would change the currently published version's behaviour.
            raise ValueError("resource_change_requires_new_object")
        resources: list[dict[str, Any]] = []
        for item in args["resources"]:
            file_id = str(item.get("file_id") or "")
            allowed = self._allowed_resources.get(file_id)
            if allowed is None:
                raise ValueError(f"resource_access_denied: {file_id}")
            role = str(item.get("role") or "")
            if role != allowed.get("role"):
                raise ValueError(f"resource role is host-owned for {file_id}")
            resources.append(dict(allowed))
        self.candidate["resources"] = resources
        return {"ok": True, "resource_count": len(resources)}

    def _tool_set_environment_requirements(self, args: dict[str, Any]) -> dict[str, Any]:
        self.candidate["environment_requirements"] = [dict(item) for item in args["requirements"]]
        return {"ok": True}

    def _tool_validate_skill_candidate(self, _args: dict[str, Any]) -> dict[str, Any]:
        blocking = self._validate(self.candidate)
        return {"ok": True, "valid": not blocking, "blocking": blocking}

    def _tool_finalize_skill_candidate(self, args: dict[str, Any]) -> dict[str, Any]:
        blocking = self._validate(self.candidate)
        if blocking:
            return {"ok": False, "error": "candidate_invalid", "blocking": blocking}
        self.summary = str(args["summary"]).strip()
        return {"ok": True, "summary": self.summary}
