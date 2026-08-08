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
import re
import time
from typing import Any, Callable

from app.llm.client import LLMClient
from app.services.llm_registry_service import ResolvedProvider

logger = logging.getLogger(__name__)

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"

#: The one thing the host says back when a response arrives with no tool call.
#:
#: Host-authored and fixed: the model's prose is never parsed, never executed and
#: never echoed into it. It exists because the qualified route occasionally
#: *writes* the call — `set_workflow_identity(display_name="…")` as plain text —
#: instead of emitting it on the tool-call channel. One reminder is offered; a
#: second textual reply fails the turn exactly as before.
NO_TOOL_CALL_CORRECTION = (
    "上一条回复没有包含任何函数调用，平台无法执行普通文本。"
    "请立即用真实的函数调用重新发出这一步操作，不要把调用写成文字。"
)

#: Where the host puts a step it creates for a natural-language draft.
#:
#: Deliberately plain arithmetic rather than a layout engine: the only property
#: that matters is that two steps never land on the same point and that a legal
#: graph stays inside a canvas viewport. The author moves things afterwards and
#: those coordinates are saved as ordinary layout.
_LAYOUT_ORIGIN_X = 120
_LAYOUT_ORIGIN_Y = 120
_LAYOUT_COLUMN_GAP = 320
_LAYOUT_ROW_GAP = 200
_LAYOUT_COLUMNS = 4

MAX_MODEL_ROUNDS = 8
MAX_TOOL_CALLS = 24
TURN_BUDGET_SECONDS = 60.0

_STRING = {"type": "string"}


class AuthoringTurnError(RuntimeError):
    """Fails the whole turn with a fixed reason code; candidate is discarded.

    ``blocking`` carries this round's own host-validator findings so the session
    can show *why* the round failed without touching the Apply eligibility of
    the last valid candidate.
    """

    def __init__(
        self,
        reason_code: str,
        detail: str | None = None,
        *,
        blocking: list[str] | None = None,
    ) -> None:
        super().__init__(reason_code if not detail else f"{reason_code}: {detail}")
        self.reason_code = reason_code
        self.detail = detail
        self.blocking = list(blocking or [])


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
    "set_external_operations": _obj(
        {
            "operations": {
                "type": "array",
                "items": _obj(
                    {"connection_id": _STRING, "operation_id": _STRING},
                    ["connection_id", "operation_id"],
                ),
            }
        },
        ["operations"],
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

# -- general_workflow_v2 -----------------------------------------------------
# The twelve node types, the control ports and every config field are projected
# from ``general_workflow_v2_registry`` at import time.  There is deliberately
# no second hard-coded copy of the node contract here: a registry change moves
# the tool schema with it, and the host validator remains the only authority.


def _v2_node_types() -> list[str]:
    from app.services.general_workflow_v2_registry import NODE_SPECS

    return sorted(NODE_SPECS)


def _v2_source_ports() -> list[str]:
    """Control ports a tool argument may name.

    ``condition`` owns dynamic ``case:<id>`` ports, so the enum stays open for
    that shape and the host re-checks it against the node's own cases.
    """
    from app.services.general_workflow_v2_registry import DEFAULT_OUTPUT_PORT, ELSE_OUTPUT_PORT

    return [DEFAULT_OUTPUT_PORT, ELSE_OUTPUT_PORT]


def _v2_config_description() -> str:
    """Per-type config keys, read off the registry at call time.

    The full field contract lives in the node catalog the turn already sends;
    this line exists so the *tool argument* names the same registry keys instead
    of leaving ``config`` an unconstrained object.  ``WorkflowV2GraphTools``
    enforces the same sets, and the host validator remains the final authority.
    """
    from app.services.general_workflow_v2_registry import NODE_SPECS

    parts = [
        f"{node_type}: {'/'.join(sorted(NODE_SPECS[node_type].config_keys)) or '（无）'}"
        for node_type in sorted(NODE_SPECS)
    ]
    return "config 的字段只能是该步骤类型在节点目录里声明的字段：" + "；".join(parts)


def _v2_source_port_description() -> str:
    from app.services.general_workflow_v2_registry import CASE_PORT_PREFIX

    ports = "/".join(_v2_source_ports())
    return (
        f"来源分支端口，只能是 {ports}，或条件判断自己声明的 {CASE_PORT_PREFIX}<case_id>；"
        "留空表示该步骤的默认分支。"
    )


def workflow_v2_tool_schemas() -> dict[str, dict[str, Any]]:
    config_schema = {"type": "object", "description": _v2_config_description()}
    port_schema = {"type": "string", "description": _v2_source_port_description()}
    return {
        "set_workflow_identity": _obj(
            {"display_name": _STRING, "description": _STRING},
            ["display_name", "description"],
        ),
        "add_workflow_node": _obj(
            {
                "type": {"type": "string", "enum": _v2_node_types()},
                "client_ref": _STRING,
                "label": _STRING,
                "config": config_schema,
            },
            ["type", "client_ref", "label", "config"],
        ),
        "update_workflow_node": _obj(
            {"node_ref": _STRING, "label": _STRING, "config": config_schema},
            ["node_ref"],
        ),
        "delete_workflow_node": _obj({"node_ref": _STRING}, ["node_ref"]),
        "connect_workflow_nodes": _obj(
            {"source_ref": _STRING, "target_ref": _STRING, "source_port": port_schema},
            ["source_ref", "target_ref"],
        ),
        "disconnect_workflow_nodes": _obj(
            {"source_ref": _STRING, "target_ref": _STRING, "source_port": port_schema},
            ["source_ref", "target_ref"],
        ),
        "validate_workflow_candidate": _obj({}, []),
        "finalize_workflow_candidate": _obj({"summary": _STRING}, ["summary"]),
    }


def workflow_v2_max_tool_calls() -> int:
    """One turn's tool budget, derived from the frozen graph limits.

    A first turn has to be able to build a whole legal graph in one round: at
    most ``max_nodes`` adds plus ``max_edges`` connects, plus a validate, a
    finalize and one identity call.  Deriving it keeps the budget honest when
    the limits move, and it stays hard-bounded — the model-round and wall-clock
    budgets are unchanged, and Skill/V1 keep their own smaller limit.
    """
    from app.services.general_workflow_v2_registry import MAX_TOP_LEVEL_EDGES, MAX_TOP_LEVEL_NODES

    return MAX_TOP_LEVEL_NODES + MAX_TOP_LEVEL_EDGES + _V2_TURN_OVERHEAD_CALLS


#: identity + validate + finalize, plus one spare repair call.
_V2_TURN_OVERHEAD_CALLS = 4


def workflow_v2_max_model_rounds() -> int:
    """One turn's *model round* budget for ``general_workflow_v2``.

    The tool budget above already says how many tool calls a legal first turn may
    need. The round budget has to be able to deliver them, and the qualified
    authoring route emits **one tool call per response** — so with the global
    eight rounds, a minimal ``start_input -> llm -> output`` graph ran out after
    identity + three adds + two connects + validate + one repair, and never
    reached the revalidate or the finalize. The user saw 「本轮超出构建预算」 on the
    simplest possible flow.

    Rounds are therefore derived from the same limits as the tool budget rather
    than left at a constant that silently contradicts it. This does not loosen
    the real ceiling: total tool calls are still capped by
    :func:`workflow_v2_max_tool_calls`, a response with no tool call still ends
    the turn immediately, and the 60-second wall clock and the cancel check are
    unchanged. Skill and V1 keep :data:`MAX_MODEL_ROUNDS`.
    """

    return workflow_v2_max_tool_calls()


_V2_TOOL_DESCRIPTIONS = {
    "set_workflow_identity": (
        "设置这个流程的业务名称与说明；只影响名称和说明，不涉及任何步骤、权限或版本。"
    ),
    "add_workflow_node": (
        "新增一个步骤。type 必须来自节点目录；config 必须符合该节点目录里的字段说明。"
        "client_ref 是本轮临时代号，平台会生成真实步骤 ID。"
    ),
    "update_workflow_node": "整体替换某个步骤的 config（不是局部合并），或只改 label。",
    "delete_workflow_node": "删除步骤及其相关连线。",
    "connect_workflow_nodes": (
        "连接两个步骤。来源是条件判断时必须给出 source_port：case:<case_id> 或 else。"
    ),
    "disconnect_workflow_nodes": "断开一条连线。",
    "validate_workflow_candidate": "对当前候选流程运行平台完整校验，返回阻断项。",
    "finalize_workflow_candidate": "候选流程完成时调用一次，提交本轮结果。",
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


def _tool_definitions(
    names: list[str],
    schemas: dict[str, dict[str, Any]],
    descriptions: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    # V1 and V2 share several tool *names* but never share a contract, so the
    # description table is passed in per format instead of being merged.
    table = descriptions if descriptions is not None else _TOOL_DESCRIPTIONS
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": table.get(name, name),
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
        descriptions: dict[str, str] | None = None,
        strict_tool_failures: bool = False,
        protocol_correction: bool = False,
    ) -> dict[str, Any]:
        """Drive one turn.

        ``strict_tool_failures`` makes a rejected argument, an unknown tool or a
        failed builder call end the whole turn instead of being reported back as
        ``{"ok": false}``.  Formats whose editor mutates a graph in place need
        this: continuing after a failed edit would let the model finalize a
        half-applied candidate.  Formats whose tools are whole-object setters
        keep the tolerant behaviour, which lets the model repair and retry.

        ``protocol_correction`` allows **one** reminder when a response arrives
        with no tool call. The prose is never parsed and never executed — the
        host simply says "use the real function-call channel" and lets the model
        try once more. A second textual reply fails the turn with the same
        ``candidate_invalid`` as before. The correction costs a model round, so
        it stays inside every existing budget: round count, tool-call count, the
        wall clock and the cancellation check all apply unchanged, and it adds no
        tool-call allowance of its own. Off by default: Skill and Workflow V1
        keep failing on the first response with no tool call.
        """
        tools = _tool_definitions(tool_names, schemas, descriptions)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        started = self._clock()
        trace: list[dict[str, Any]] = []
        tool_call_count = 0
        corrections_used = 0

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
                # is never a commit signal. Prose is never parsed or executed.
                if protocol_correction and corrections_used == 0:
                    corrections_used += 1
                    content = str(response.get("content") or "").strip()
                    if content:
                        # Kept verbatim as the assistant's own turn so the
                        # transcript stays truthful; it is context, not an
                        # instruction, and nothing reads it.
                        messages.append({"role": "assistant", "content": content[:2000]})
                    messages.append({"role": "user", "content": NO_TOOL_CALL_CORRECTION})
                    continue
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
                    if strict_tool_failures:
                        raise AuthoringTurnError("candidate_invalid", f"unknown tool: {name}")
                    result: dict[str, Any] = {"ok": False, "error": f"unknown tool: {name}"}
                else:
                    args = _parse_arguments(call.get("arguments"))
                    try:
                        _check_arguments(name, schemas[name], args)
                        result = executor(name, args)
                    except AuthoringTurnError:
                        raise
                    except (ValueError, TypeError, KeyError) as exc:
                        if strict_tool_failures:
                            raise AuthoringTurnError("candidate_invalid", f"{name}: {exc}") from exc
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


class WorkflowV2GraphTools:
    """Deterministic ``general_workflow_v2`` graph editor.

    The model addresses new steps through per-turn ``client_ref`` handles and
    existing steps through the ids the host already assigned.  Node ids, edge
    ids, ``node_version``, canvas position, the default error policy and
    ``frozen_dependencies`` are host-owned and unreachable from any tool
    argument, so a model can neither pin a database identity nor claim a frozen
    dependency.

    Value references are written by the model in terms of the same handles and
    rewritten here; a reference to something that does not exist fails the call
    instead of silently producing a dangling ref.

    Every call is all-or-nothing: :meth:`execute` restores the whole editor
    state when a handler raises, so a call that fails halfway through cannot
    leave a renamed step, a half-materialised iteration body or a burnt client
    handle behind for the next call to build on.
    """

    _ID_PREFIX = {
        "start_input": "start",
        "document_extract": "doc",
        "knowledge_retrieval": "kb",
        "llm": "gen",
        "template_transform": "tpl",
        "list_operator": "list",
        "skill": "skill",
        "condition": "cond",
        "merge": "merge",
        "iteration": "iter",
        "external_action": "ext",
        "output": "out",
    }

    def __init__(self, definition: dict[str, Any]) -> None:
        from app.services.general_workflow_v2_service import normalize_workflow_v2_definition

        self.definition = normalize_workflow_v2_definition(definition or {})
        self.definition.setdefault("nodes", [])
        self.definition.setdefault("edges", [])
        # Host-owned: a model may not carry a frozen manifest into a candidate.
        self.definition["frozen_dependencies"] = None
        self._refs: dict[str, str] = {}
        self._counter = 0

    # -- helpers -----------------------------------------------------------
    def _nodes(self) -> list[dict[str, Any]]:
        return self.definition["nodes"]

    def _edges(self) -> list[dict[str, Any]]:
        return self.definition["edges"]

    def _all_node_ids(self) -> set[str]:
        ids: set[str] = set()
        for node in self._nodes():
            ids.add(str(node.get("id") or ""))
            ids.update(self._body_node_ids(node))
        return ids

    @staticmethod
    def _body_node_ids(node: dict[str, Any]) -> set[str]:
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        body = config.get("body") if isinstance(config.get("body"), dict) else {}
        return {
            str(child.get("id") or "")
            for child in (body.get("nodes") or [])
            if isinstance(child, dict)
        }

    def _new_node_id(self, node_type: str) -> str:
        prefix = self._ID_PREFIX.get(node_type, "node")
        existing = self._all_node_ids()
        while True:
            self._counter += 1
            candidate = f"{prefix}_{self._counter}"
            if candidate not in existing:
                return candidate

    def _register(self, client_ref: str, node_type: str) -> str:
        key = str(client_ref or "").strip()
        if not key:
            raise ValueError("client_ref is required")
        if key in self._refs or key in self._all_node_ids():
            raise ValueError(f"duplicate client_ref: {key}")
        node_id = self._new_node_id(node_type)
        self._refs[key] = node_id
        return node_id

    def _resolve(self, ref: Any) -> str:
        key = str(ref or "").strip()
        if key in self._refs:
            return self._refs[key]
        if key in self._all_node_ids():
            return key
        raise ValueError(f"unknown step reference: {key or '<empty>'}")

    def _rewrite_refs(self, value: Any) -> Any:
        """Replace every ``{scope: node, node_id: <handle>}`` with the host id."""
        if isinstance(value, list):
            return [self._rewrite_refs(item) for item in value]
        if not isinstance(value, dict):
            return value
        rewritten = {key: self._rewrite_refs(item) for key, item in value.items()}
        if rewritten.get("scope") == "node" and "node_id" in rewritten:
            rewritten["node_id"] = self._resolve(rewritten.get("node_id"))
        return rewritten

    def _normalize_ref_slots(self, node_type: str, config: Any) -> Any:
        """Turn ``{{step.output}}`` into the frozen ValueRef object — nowhere else.

        The authoring model reliably writes references as template strings. The
        graph editor used to store them verbatim (a string is not a dict, so the
        rewriter passed it through), the write returned ``ok`` and only the
        whole-graph validator objected, so the model rewrote the same string
        until the turn ran out of budget.

        This converts, at the authoring boundary only, and only in slots the
        *registry* declares as ``value_ref`` / ``value_ref_map``. Everything
        about the conversion is strict:

        * the string must be exactly ``{{handle.output_key}}`` with an optional
          dotted path — anything else is left untouched and therefore still
          fails the host validator;
        * ``handle`` goes through :meth:`_resolve`, so an unknown step fails
          closed here rather than becoming a dangling reference;
        * the result is the frozen object and nothing else, so the persisted
          representation is unchanged and the host validator still has the last
          word on scope, upstream reachability, type and path depth.

        Only ``scope: "node"`` is produced. The iteration scope keeps its object
        form: inventing a string spelling for it would make ``{{item}}``
        ambiguous with a step whose client_ref is ``item``.
        """

        from app.services.general_workflow_v2_registry import NODE_SPECS

        spec = NODE_SPECS.get(node_type)
        if spec is None:
            return config
        return self._normalize_by_schema(spec.config_schema, config)

    def _normalize_by_schema(self, schema: Any, value: Any) -> Any:
        """Walk a config beside its registry schema, converting only ref slots."""
        if not isinstance(schema, dict):
            return value
        kind = schema.get("kind")
        if kind == "value_ref":
            return self._as_value_ref(value)
        if kind == "value_ref_map":
            if not isinstance(value, dict):
                return value
            return {key: self._as_value_ref(item) for key, item in value.items()}

        fields = schema.get("fields")
        if isinstance(fields, dict) and isinstance(value, dict):
            return {
                key: (self._normalize_by_schema(fields[key], item) if key in fields else item)
                for key, item in value.items()
            }
        item_fields = schema.get("item_fields")
        if isinstance(item_fields, dict):
            if isinstance(value, list):
                return [self._normalize_by_schema(schema, item) for item in value]
            if isinstance(value, dict):
                return {
                    key: (
                        self._normalize_by_schema(item_fields[key], item)
                        if key in item_fields else item
                    )
                    for key, item in value.items()
                }
        return value

    #: ``{{handle.output_key}}`` with an optional dotted path. Deliberately not a
    #: general template grammar: no spaces inside the segments, no expressions,
    #: no filters — anything the model writes that is not exactly a reference
    #: stays a string and is refused by the host validator.
    _REF_TEMPLATE = re.compile(
        r"^\{\{\s*(?P<handle>[A-Za-z_][A-Za-z0-9_\-]*)"
        r"\.(?P<output_key>[A-Za-z_][A-Za-z0-9_]*)"
        r"(?P<path>(?:\.[A-Za-z_][A-Za-z0-9_]*|\.\d+)*)\s*\}\}$"
    )

    def _as_value_ref(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        match = self._REF_TEMPLATE.match(value.strip())
        if match is None:
            # Not a reference spelling: leave it exactly as written so the host
            # validator reports it, rather than guessing what was meant.
            return value
        raw_path = match.group("path") or ""
        path: list[Any] = []
        for segment in [item for item in raw_path.split(".") if item]:
            path.append(int(segment) if segment.isdigit() else segment)
        return {
            "scope": "node",
            # Fails closed on an unknown handle, exactly like an object ref.
            "node_id": self._resolve(match.group("handle")),
            "output_key": match.group("output_key"),
            "path": path,
        }

    def _node(self, node_id: str) -> dict[str, Any]:
        for node in self._nodes():
            if str(node.get("id")) == node_id:
                return node
        raise ValueError(f"unknown step: {node_id}")

    def _envelope(
        self,
        *,
        node_id: str,
        node_type: str,
        label: str,
        config: dict[str, Any],
        index: int | None = None,
    ) -> dict[str, Any]:
        from app.services.general_workflow_v2_registry import WORKFLOW_V2_NODE_VERSION

        return {
            "id": node_id,
            "type": node_type,
            "node_version": WORKFLOW_V2_NODE_VERSION,
            "label": str(label or "")[:120],
            "position": self._next_position(index),
            "config": config,
            "error_policy": {"mode": "stop", "max_attempts": 1},
        }

    def _next_position(self, index: int | None = None) -> dict[str, int]:
        """A definite, bounded, non-overlapping spot for a host-created step.

        Every natural-language step used to be written at ``{x: 0, y: 0}``, so a
        generated flow opened as one node stacked on the others — three steps at
        the same pixel, no readable edges, nothing to drag apart. Position is not
        something the model may choose (it is not business meaning), so the host
        assigns it here, from the step's own ordinal.

        Laid out left to right and wrapped into rows, so a legal graph stays
        inside a viewport the canvas can fit rather than trailing off one axis.
        """

        ordinal = len(self._nodes()) if index is None else index
        column = ordinal % _LAYOUT_COLUMNS
        row = ordinal // _LAYOUT_COLUMNS
        return {
            "x": _LAYOUT_ORIGIN_X + column * _LAYOUT_COLUMN_GAP,
            "y": _LAYOUT_ORIGIN_Y + row * _LAYOUT_ROW_GAP,
        }

    @staticmethod
    def _assert_config_keys(node_type: str, raw: dict[str, Any]) -> None:
        """Config keys come from the registry spec, not from a second table.

        The whole-graph validator is still the authority on field *values*; this
        rejects an unknown or missing key at the call that wrote it, so the turn
        fails on the offending tool call instead of on an assembled graph.
        """
        from app.services.general_workflow_v2_registry import get_node_spec

        spec = get_node_spec(node_type)
        if spec is None:
            raise ValueError(f"unsupported step type: {node_type}")
        unknown = sorted(set(raw) - set(spec.config_keys))
        if unknown:
            raise ValueError(f"{node_type} config rejected unknown fields: {unknown}")
        missing = sorted(set(spec.required_config_keys) - set(raw))
        if missing:
            raise ValueError(f"{node_type} config is missing required fields: {missing}")

    def _materialize_config(self, node_type: str, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError("config must be an object")
        self._assert_config_keys(node_type, raw)
        config = self._normalize_ref_slots(node_type, copy.deepcopy(raw))
        if node_type != "iteration":
            return self._rewrite_refs(config)
        body = config.get("body")
        if not isinstance(body, dict):
            raise ValueError("iteration requires a body")
        raw_children = body.get("nodes")
        if not isinstance(raw_children, list) or not raw_children:
            raise ValueError("iteration body requires at least one step")
        # Register every body handle before rewriting, so a body step may refer
        # to a sibling that was declared later in the same call.
        from app.services.general_workflow_v2_registry import (
            DEFAULT_OUTPUT_PORT,
            ITERATION_FORBIDDEN_TYPES,
            MAX_ITERATION_BODY_NODES,
        )

        if len(raw_children) > MAX_ITERATION_BODY_NODES:
            raise ValueError(
                f"iteration body allows at most {MAX_ITERATION_BODY_NODES} steps"
            )
        materialized: list[dict[str, Any]] = []
        for child in raw_children:
            if not isinstance(child, dict):
                raise ValueError("iteration body steps must be objects")
            child_type = str(child.get("type") or "")
            if child_type in ITERATION_FORBIDDEN_TYPES:
                raise ValueError(f"{child_type} cannot be used inside an iteration body")
            child_id = self._register(str(child.get("client_ref") or ""), child_type)
            materialized.append({
                "id": child_id,
                "type": child_type,
                "label": str(child.get("label") or ""),
                "config": child.get("config"),
            })
        child_nodes = [
            self._envelope(
                node_id=item["id"],
                node_type=item["type"],
                label=item["label"],
                config=self._materialize_config(item["type"], item["config"]),
                # Body steps are laid out among themselves, not among the
                # top-level nodes they happen to be created after.
                index=position,
            )
            for position, item in enumerate(materialized)
        ]
        child_by_id = {item["id"]: item for item in child_nodes}
        child_edges: list[dict[str, Any]] = []
        for entry in body.get("edges") or []:
            if not isinstance(entry, dict):
                raise ValueError("iteration body edges must be objects")
            source = self._resolve(entry.get("source_ref"))
            port = str(entry.get("source_port") or DEFAULT_OUTPUT_PORT)
            self._assert_source_port(child_by_id.get(source) or self._node(source), port)
            child_edges.append(
                self._edge(
                    source,
                    self._resolve(entry.get("target_ref")),
                    port,
                    existing=child_edges,
                )
            )
        config["body"] = {
            "nodes": child_nodes,
            "edges": child_edges,
            "output_ref": self._rewrite_refs(body.get("output_ref")),
        }
        remaining = {key: value for key, value in config.items() if key != "body"}
        config.update(self._rewrite_refs(remaining))
        return config

    def _edge(
        self, source: str, target: str, port: str, *, existing: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        pool = self._edges() if existing is None else existing
        base = f"e_{source}__{port.replace(':', '_')}__{target}"
        taken = {str(item.get("id")) for item in pool}
        edge_id = base
        index = 2
        while edge_id in taken:
            edge_id = f"{base}_{index}"
            index += 1
        return {
            "id": edge_id,
            "source": source,
            "source_port": port,
            "target": target,
            "target_port": "control",
        }

    @staticmethod
    def _assert_source_port(node: dict[str, Any], port: str) -> None:
        """Control ports are the registry's, including ``condition``'s own cases.

        Exactly the check the whole-graph validator makes, reached through the
        one shared helper so a port rule can never drift between the editor and
        the compiler.
        """
        from app.services.general_workflow_v2_registry import get_node_spec
        from app.services.general_workflow_v2_service import valid_source_port

        spec = get_node_spec(node.get("type"))
        if spec is None:
            raise ValueError(f"unsupported step type: {node.get('type')!r}")
        if not valid_source_port(spec, node, port):
            raise ValueError(f"{spec.type} has no branch named {port!r}")

    # -- tools -------------------------------------------------------------
    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run one tool call atomically.

        A failed call leaves nothing behind — not a node, not an edge, not a
        client handle — so the caller can either fail the whole turn or report
        the error without the candidate having silently moved.
        """
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"unknown tool: {name}"}
        checkpoint = (copy.deepcopy(self.definition), dict(self._refs), self._counter)
        try:
            return handler(args)
        except Exception:
            self.definition, self._refs, self._counter = checkpoint
            raise

    def _tool_add_workflow_node(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.general_workflow_v2_registry import NODE_SPECS

        node_type = str(args["type"])
        if node_type not in NODE_SPECS:
            raise ValueError(f"unsupported step type: {node_type}")
        node_id = self._register(str(args["client_ref"]), node_type)
        config = self._materialize_config(node_type, args.get("config"))
        self._nodes().append(
            self._envelope(
                node_id=node_id, node_type=node_type, label=str(args.get("label") or ""), config=config
            )
        )
        return {"ok": True, "node_id": node_id}

    def _tool_update_workflow_node(self, args: dict[str, Any]) -> dict[str, Any]:
        node_id = self._resolve(args["node_ref"])
        node = self._node(node_id)
        if "label" in args:
            node["label"] = str(args.get("label") or "")[:120]
        if "config" in args:
            node["config"] = self._materialize_config(str(node.get("type") or ""), args.get("config"))
        return {"ok": True, "node_id": node_id}

    def _tool_delete_workflow_node(self, args: dict[str, Any]) -> dict[str, Any]:
        node_id = self._resolve(args["node_ref"])
        self._node(node_id)
        self.definition["nodes"] = [item for item in self._nodes() if str(item.get("id")) != node_id]
        self.definition["edges"] = [
            item
            for item in self._edges()
            if str(item.get("source")) != node_id and str(item.get("target")) != node_id
        ]
        self._refs = {key: value for key, value in self._refs.items() if value != node_id}
        return {"ok": True, "node_id": node_id}

    def _tool_connect_workflow_nodes(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.services.general_workflow_v2_registry import DEFAULT_OUTPUT_PORT

        source = self._resolve(args["source_ref"])
        target = self._resolve(args["target_ref"])
        port = str(args.get("source_port") or DEFAULT_OUTPUT_PORT)
        self._assert_source_port(self._node(source), port)
        for item in self._edges():
            if str(item.get("source")) == source and str(item.get("target")) == target and str(item.get("source_port")) == port:
                raise ValueError("these steps are already connected on that branch")
        self._edges().append(self._edge(source, target, port))
        return {"ok": True}

    def _tool_disconnect_workflow_nodes(self, args: dict[str, Any]) -> dict[str, Any]:
        source = self._resolve(args["source_ref"])
        target = self._resolve(args["target_ref"])
        port = args.get("source_port")
        remaining = [
            item
            for item in self._edges()
            if not (
                str(item.get("source")) == source
                and str(item.get("target")) == target
                and (port is None or str(item.get("source_port")) == str(port))
            )
        ]
        if len(remaining) == len(self._edges()):
            raise ValueError("no such connection")
        self.definition["edges"] = remaining
        return {"ok": True}


class SkillCandidateTools:
    """Tool executor for Skill drafts.  Mutates the in-memory candidate only."""

    def __init__(
        self,
        *,
        candidate: dict[str, Any],
        operation: str,
        allowed_resources: dict[str, dict[str, Any]],
        validate: Callable[[dict[str, Any]], list[str]],
        allowed_operations: dict[tuple[str, str], dict[str, Any]] | None = None,
    ) -> None:
        self.candidate = copy.deepcopy(candidate)
        self._operation = operation
        self._allowed_resources = allowed_resources
        # `(connection_id, operation_id) -> business projection`, straight from
        # the host's member-safe catalog. An id outside it is refused here and
        # again at Apply; the model can never describe an operation itself.
        self._allowed_operations = dict(allowed_operations or {})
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

    def _tool_set_external_operations(self, args: dict[str, Any]) -> dict[str, Any]:
        """Replace the whole binding list with normalized, catalog-backed ids.

        Whole-list replacement rather than add/remove: the candidate then always
        says exactly which operations this Skill may call, which is the same
        shape the exact Version stores and the publish gate re-checks.
        """
        spec = self._spec()
        seen: set[tuple[str, str]] = set()
        bindings: list[dict[str, str]] = []
        for item in args["operations"]:
            connection_id = str(item.get("connection_id") or "").strip()
            operation_id = str(item.get("operation_id") or "").strip()
            key = (connection_id, operation_id)
            if not connection_id or not operation_id or key not in self._allowed_operations:
                raise ValueError(
                    "needs_configuration: 该外部操作当前不可用，请在信息中心配置并检查连接后再使用"
                )
            if key in seen:
                continue
            seen.add(key)
            bindings.append({"connection_id": connection_id, "operation_id": operation_id})
        # One operation_id must mean one system. The frozen runtime tool
        # signature is `operation_id + inputs` with no connection, so binding the
        # same id in two systems leaves the runtime unable to say which one was
        # meant — and "take the first" would pick a target system for the user.
        # Refused here at选择 time; the host validator re-checks independently.
        from app.services.external_operation_skill_tools import (
            AMBIGUOUS_OPERATION_ID_CODE,
            find_ambiguous_operation_ids,
        )

        ambiguous = find_ambiguous_operation_ids(
            (
                str(self._allowed_operations[(item["connection_id"], item["operation_id"])].get("effect") or ""),
                item["operation_id"],
                item["connection_id"],
            )
            for item in bindings
        )
        if ambiguous:
            # Raised as a turn error rather than a plain ValueError so the round
            # reports this exact stable code. Wrapped as `candidate_invalid`, the
            # user would be told "the draft is malformed", which is neither true
            # nor actionable — the fix is in the information centre, not here.
            # The message is host-authored and names no id: it is published.
            raise AuthoringTurnError(
                AMBIGUOUS_OPERATION_ID_CODE,
                "多个系统使用了同一个操作名称",
                blocking=[AMBIGUOUS_OPERATION_ID_CODE],
            )
        bindings.sort(key=lambda item: (item["connection_id"], item["operation_id"]))
        spec["external_operations"] = bindings
        return {"ok": True, "operation_count": len(bindings)}

    def _tool_validate_skill_candidate(self, _args: dict[str, Any]) -> dict[str, Any]:
        blocking = self._validate(self.candidate)
        return {"ok": True, "valid": not blocking, "blocking": blocking}

    def _tool_finalize_skill_candidate(self, args: dict[str, Any]) -> dict[str, Any]:
        blocking = self._validate(self.candidate)
        if blocking:
            return {"ok": False, "error": "candidate_invalid", "blocking": blocking}
        self.summary = str(args["summary"]).strip()
        return {"ok": True, "summary": self.summary}
