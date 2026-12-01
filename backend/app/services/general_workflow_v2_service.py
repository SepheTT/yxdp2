"""``general_workflow_v2`` normalizer, validator, compiler and hashes.

Scope of this module (milestone M1):

* normalize a raw V2 definition into the canonical shape;
* fail closed on unknown node types, unknown ``node_version`` and unknown
  config fields;
* enforce the frozen graph contract (ports, DAG, reachability, condition
  cases, merge modes, single-level iteration, globally unique node ids,
  20 nodes / 40 edges / 10 body nodes / 500 node executions);
* enforce the per-node schema_version=1 contract, including the restricted
  JSON Schema accepted by ``llm`` object mode;
* compute ``draft_etag_hash`` (includes canvas position) and
  ``execution_definition_hash`` (excludes position and frozen dependencies);
* build a deterministic dependency manifest through a resolver interface;
* provide the Version-row-locked autosave CAS on the existing Skill Version
  owner.

Everything runtime related (coordinator, executors, external operations) is
deliberately absent; the format dispatchers fail closed until it lands.
"""

from __future__ import annotations

from app.services.general_run_persistence import execute_run_write as execute


import hashlib
import json
import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.database import dumps_json, fetch_all, fetch_one, loads_json
from app.services.general_workflow_v2_registry import (
    CASE_PORT_PREFIX,
    CONTROL_PORT,
    ELSE_OUTPUT_PORT,
    ERROR_POLICY_MODES,
    ITERATION_FORBIDDEN_TYPES,
    MAX_ITERATION_BODY_NODES,
    MAX_ITERATION_CONCURRENCY,
    MAX_ITERATION_ITEMS,
    MAX_NODE_EXECUTIONS,
    MAX_TOP_LEVEL_EDGES,
    MAX_TOP_LEVEL_NODES,
    MAX_VALUE_PATH_DEPTH,
    NODE_SPECS,
    SIDE_EFFECT_READ,
    SIDE_EFFECT_WRITE,
    START_FIELD_TYPES,
    TYPE_BOOLEAN,
    TYPE_ENUM,
    TYPE_ENCOUNTER,
    TYPE_FILE,
    TYPE_NUMBER,
    TYPE_OBJECT,
    TYPE_TEXT,
    TYPE_UNKNOWN,
    WORKFLOW_V2_FORMAT,
    WORKFLOW_V2_SCHEMA_VERSION,
    NodeSpec,
    OutputField,
    build_safe_node_catalog,
    element_type_of,
    get_node_spec,
    is_list_type,
    list_of,
    resolve_side_effect,
)

# -- stable reason codes ---------------------------------------------------
# Runtime/user-visible node errors live in the registry (frozen per-node
# contract).  These are the graph/compile-level codes and the format dispatch
# codes required by the feature-flag contract.
WORKFLOW_V2_DISABLED = "workflow_v2_disabled"
WORKFLOW_FORMAT_UNSUPPORTED = "workflow_format_unsupported"
WORKFLOW_V2_RUNTIME_UNAVAILABLE = "workflow_v2_runtime_unavailable"

CODE_DEFINITION_INVALID = "workflow_definition_invalid"
CODE_NODE_INVALID = "workflow_node_invalid"
CODE_NODE_ID_DUPLICATE = "workflow_node_id_duplicate"
CODE_EDGE_INVALID = "workflow_edge_invalid"
CODE_GRAPH_INVALID = "workflow_graph_invalid"
CODE_VALUE_REF_INVALID = "workflow_value_ref_invalid"
CODE_TYPE_MISMATCH = "workflow_type_mismatch"
CODE_DEPENDENCY_UNRESOLVED = "workflow_dependency_unresolved"

_NODE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_EDGE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,127}$")
_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_]{0,63})\s*\}\}")

_NODE_ENVELOPE_KEYS = frozenset({"id", "type", "node_version", "label", "position", "config", "error_policy"})
_EDGE_KEYS = frozenset({"id", "source", "source_port", "target", "target_port"})
_TOP_LEVEL_KEYS = frozenset({"format", "schema_version", "nodes", "edges", "frozen_dependencies"})
_VALUE_REF_NODE_KEYS = frozenset({"scope", "node_id", "output_key", "path"})
_VALUE_REF_ITERATION_KEYS = frozenset({"scope", "output_key", "path"})

_LIST_FILTER_OPERATORS = frozenset({"exists", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte"})
_CONDITION_OPERATORS = frozenset({
    "exists", "is_empty", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte",
})
_CONDITION_UNARY = frozenset({"exists", "is_empty"})
_NUMERIC_OPERATORS = frozenset({"gt", "gte", "lt", "lte"})

# The model route every ``llm`` node declares.  V2 does not introduce a second
# Workflow-specific model configuration; the concrete provider/model is only
# resolved at run time and recorded in the run snapshot.
LLM_TASK_ROUTE = {"task_name": "general_task", "capability": "chat"}


# -- errors ----------------------------------------------------------------
class WorkflowV2Error(ValueError):
    """Base error carrying a stable reason code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class WorkflowV2Disabled(WorkflowV2Error):
    def __init__(self) -> None:
        super().__init__(WORKFLOW_V2_DISABLED, "general_workflow_v2 is disabled")


class WorkflowV2Conflict(WorkflowV2Error):
    """Autosave CAS conflict: the stored draft moved on."""

    def __init__(self, *, current_definition: dict[str, Any], current_draft_etag_hash: str) -> None:
        super().__init__("draft_etag_conflict", "draft etag mismatch")
        self.current_definition = current_definition
        self.current_draft_etag_hash = current_draft_etag_hash


class WorkflowV2ScopeRefused(WorkflowV2Error):
    """A narrowed Studio test could not be honoured exactly as asked.

    Never a degradation: the alternative to refusing is running *more* than the
    user asked for, which for a graph that ends in an external write is the one
    outcome a test must never produce on its own.
    """

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(code, message)
        # Same shape as a terminal run failure: the persisted ``error_text``
        # leads with the stable code so the workbench can name the reason
        # without parsing prose.
        self.args = (f"{code}: {message}" if message and message != code else code,)


class DependencyUnavailable(Exception):
    """A resolver cannot prove a dependency; callers must fail closed."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    node_id: str | None = None
    field: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "node_id": self.node_id,
            "field": self.field,
        }

    def render(self) -> str:
        where = f" [{self.node_id}{'.' + self.field if self.field else ''}]" if self.node_id else ""
        return f"{self.code}: {self.message}{where}"


def issues_as_messages(issues: list[ValidationIssue]) -> list[str]:
    return [item.render() for item in issues]


def issues_as_dicts(issues: list[ValidationIssue]) -> list[dict[str, Any]]:
    return [item.as_dict() for item in issues]


# -- feature flag ----------------------------------------------------------
def workflow_v2_enabled() -> bool:
    from app.core.config import get_settings

    return bool(getattr(get_settings(), "feature_general_workflow_v2", False))


def require_workflow_v2_enabled() -> None:
    if not workflow_v2_enabled():
        raise WorkflowV2Disabled()


def is_workflow_v2_definition(definition: Any) -> bool:
    return isinstance(definition, dict) and definition.get("format") == WORKFLOW_V2_FORMAT


# -- run-form projection ---------------------------------------------------
# The graph is the only editable owner of a V2 Version's inputs and outputs.
# Everything below is a *projection* of the stored definition: the start step's
# own fields are what a run form must collect, and the output step's own fields
# are what a run returns.  Nothing here is a second source anyone can edit — a
# Version row's schema is rewritten from the graph on every Apply/Revise, and
# the run entry re-projects from the stored compiled definition so a Version
# written before this projection existed still shows the right form.

INPUT_SCHEMA_SOURCE = "workflow_v2_start"
OUTPUT_SCHEMA_SOURCE = "workflow_v2_output"


def _single_node_of_type(definition: Any, node_type: str) -> dict[str, Any] | None:
    """The one top-level node of ``node_type``, or None.

    The frozen contract allows exactly one start step and exactly one output
    step, so anything else is a definition this projection refuses to guess at.
    """
    if not isinstance(definition, dict):
        return None
    nodes = [
        node
        for node in (definition.get("nodes") or [])
        if isinstance(node, dict) and node.get("type") == node_type
    ]
    return nodes[0] if len(nodes) == 1 else None


def workflow_v2_start_fields(definition: Any) -> list[dict[str, Any]]:
    """The start step's declared form fields, in author order."""
    node = _single_node_of_type(definition, "start_input")
    config = node.get("config") if isinstance((node or {}).get("config"), dict) else {}
    fields: list[dict[str, Any]] = []
    for item in (config.get("fields") or []):
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        declared = str(item.get("type") or "").strip()
        if not key or declared not in START_FIELD_TYPES:
            continue
        projected: dict[str, Any] = {
            "key": key,
            "label": str(item.get("label") or key),
            # The declared V2 type is kept verbatim: the run form renders it and
            # the Skill-step validator maps it, so a lossy UI-vocabulary
            # translation here would make the two disagree.
            "type": declared,
            "required": bool(item.get("required")),
        }
        description = str(item.get("description") or "").strip()
        if description:
            projected["description"] = description
        if declared == TYPE_ENUM:
            projected["options"] = [str(option) for option in (item.get("options") or [])]
        fields.append(projected)
    return fields


def workflow_v2_output_fields(definition: Any) -> list[dict[str, Any]]:
    """The output step's declared result fields, in author order.

    ``value_ref`` is deliberately dropped: which upstream step produced a field
    is graph-internal wiring, not part of what a run returns.
    """
    node = _single_node_of_type(definition, "output")
    config = node.get("config") if isinstance((node or {}).get("config"), dict) else {}
    fields: list[dict[str, Any]] = []
    for item in (config.get("fields") or []):
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        fields.append({
            "key": key,
            "label": str(item.get("label") or key),
            "primary": bool(item.get("primary")),
            "nullable": bool(item.get("nullable")),
        })
    return fields


def project_workflow_v2_io_schema(definition: Any) -> dict[str, dict[str, Any]]:
    """The Version-row input/output schema this exact graph implies."""
    return {
        "input_schema": {
            "source": INPUT_SCHEMA_SOURCE,
            "fields": workflow_v2_start_fields(definition),
        },
        "output_schema": {
            "source": OUTPUT_SCHEMA_SOURCE,
            "fields": workflow_v2_output_fields(definition),
        },
    }


def coerce_workflow_v2_start_inputs(
    definition: Any,
    inputs: dict[str, Any] | None,
) -> dict[str, Any]:
    """Turn browser form values into the types the start step declared.

    The run API carries form values as strings, while the V2 runtime refuses
    implicit conversion on purpose.  This is the one browser→host boundary that
    is allowed to interpret them, and it interprets strictly: only a value that
    unambiguously *is* the declared type is converted, an unconvertible value is
    passed through untouched so the runtime still fails closed with its own
    message, and a key the start step never declared is left exactly as sent.
    """
    values = dict(inputs or {})
    if not values:
        return values
    for field_spec in workflow_v2_start_fields(definition):
        key = field_spec["key"]
        if key not in values:
            continue
        declared = field_spec["type"]
        raw = values[key]
        if declared == TYPE_NUMBER and isinstance(raw, str):
            text = raw.strip()
            try:
                values[key] = int(text) if re.fullmatch(r"[+-]?\d+", text) else float(text)
            except ValueError:
                continue
        elif declared == TYPE_BOOLEAN and isinstance(raw, str):
            text = raw.strip().lower()
            if text in {"true", "false"}:
                values[key] = text == "true"
        elif declared == "list<file>" and isinstance(raw, str):
            # One id, or the JSON array the form sends for a multi-file field.
            text = raw.strip()
            if text.startswith("["):
                try:
                    decoded = json.loads(text)
                except ValueError:
                    continue
                if isinstance(decoded, list) and all(isinstance(item, str) for item in decoded):
                    values[key] = decoded
            elif text:
                values[key] = [text]
    return values


def valid_source_port(spec: NodeSpec, node: dict[str, Any], port: str) -> bool:
    """Whether ``port`` is a control branch this node instance really has.

    ``condition`` owns dynamic ``case:<id>`` ports declared in its own config;
    every other type has the fixed set the registry declares.  This is the one
    owner of the rule — the graph validator and the authoring editor both call
    it, so a port can never be legal in one and illegal in the other.
    """
    if spec.type == "condition":
        if port == ELSE_OUTPUT_PORT:
            return True
        if not port.startswith(CASE_PORT_PREFIX):
            return False
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        cases = config.get("cases") if isinstance(config.get("cases"), list) else []
        case_ids = {str(item.get("case_id") or "") for item in cases if isinstance(item, dict)}
        return port[len(CASE_PORT_PREFIX):] in case_ids
    return port in spec.output_ports


# -- normalization ---------------------------------------------------------
def normalize_workflow_v2_definition(raw: Any) -> dict[str, Any]:
    """Canonical shape of a V2 definition.

    Only documented defaults are filled in (label, canvas position and the
    default error policy).  Missing ``node_version``/``config`` stay missing so
    the validator can reject them; normalization never invents semantics.
    """
    workflow = deepcopy(raw) if isinstance(raw, dict) else {}
    workflow.setdefault("format", WORKFLOW_V2_FORMAT)
    workflow.setdefault("schema_version", WORKFLOW_V2_SCHEMA_VERSION)
    workflow.setdefault("nodes", [])
    workflow.setdefault("edges", [])
    workflow.setdefault("frozen_dependencies", None)
    nodes = workflow.get("nodes")
    if isinstance(nodes, list):
        workflow["nodes"] = [_normalize_node(node) for node in nodes]
    return workflow


def _normalize_node(node: Any) -> Any:
    if not isinstance(node, dict):
        return node
    normalized = deepcopy(node)
    normalized.setdefault("label", "")
    normalized.setdefault("position", {"x": 0, "y": 0})
    normalized.setdefault("error_policy", {"mode": "stop", "max_attempts": 1})
    config = normalized.get("config")
    if normalized.get("type") == "iteration" and isinstance(config, dict):
        body = config.get("body")
        if isinstance(body, dict) and isinstance(body.get("nodes"), list):
            body["nodes"] = [_normalize_node(child) for child in body["nodes"]]
    return normalized


# -- type helpers ----------------------------------------------------------
def _types_compatible(actual: str, expected: str) -> bool:
    if actual == TYPE_UNKNOWN or expected == TYPE_UNKNOWN:
        return True
    if expected == "list<*>":
        return is_list_type(actual)
    return actual == expected


def _unify_types(left: str, right: str) -> str | None:
    if left == TYPE_UNKNOWN:
        return right
    if right == TYPE_UNKNOWN:
        return left
    return left if left == right else None


@dataclass
class _Scope:
    """One validation scope: the top level or one iteration body."""

    name: str
    node_map: dict[str, dict[str, Any]]
    outputs: dict[str, dict[str, OutputField]]
    upstream: dict[str, set[str]]
    parent: "_Scope | None" = None
    # For iteration bodies: types of the read-only iteration variables.
    iteration_item_type: str | None = None
    # Body nodes with zero control in-degree may read iteration.item/index.
    iteration_roots: set[str] | None = None

    def lookup_output(self, node_id: str, output_key: str) -> OutputField | None:
        fields = self.outputs.get(node_id)
        if fields is None and self.parent is not None:
            return self.parent.lookup_output(node_id, output_key)
        return (fields or {}).get(output_key)

    def is_upstream(self, owner_node_id: str, node_id: str) -> bool:
        if node_id in self.upstream.get(owner_node_id, set()):
            return True
        # An iteration body may read outputs produced strictly upstream of the
        # owning iteration node.  Node ids are globally unique, so this is
        # unambiguous; the closure review flagged the spec silence here and
        # this is the documented reading: still "topologically upstream", never
        # a sibling or downstream node.
        if self.parent is not None and self.name.startswith("iteration:"):
            owner = self.name.split(":", 1)[1]
            return self.parent.is_upstream(owner, node_id)
        return False


class _Validator:
    def __init__(
        self,
        *,
        parent_skill: dict[str, Any] | None,
        user_id: str,
        is_admin: bool,
        resolver: "WorkflowV2DependencyResolver | None",
    ) -> None:
        self.issues: list[ValidationIssue] = []
        self.parent_skill = parent_skill or {}
        self.user_id = user_id
        self.is_admin = is_admin
        self.resolver = resolver
        self.global_node_ids: set[str] = set()
        self.manifest_skills: dict[str, Any] = {}
        self.manifest_knowledge: dict[str, Any] = {}
        self.manifest_models: dict[str, Any] = {}
        self.manifest_external: dict[str, Any] = {}
        self.node_execution_estimate = 0

    # -- issue helpers ----------------------------------------------------
    def fail(self, code: str, message: str, *, node_id: str | None = None, field: str | None = None) -> None:
        self.issues.append(ValidationIssue(code=code, message=message, node_id=node_id, field=field))

    @property
    def ok(self) -> bool:
        return not self.issues

    # -- node envelope ----------------------------------------------------
    def parse_nodes(self, nodes: Any, *, scope_label: str, allow_types: frozenset[str] | None = None) -> dict[str, dict[str, Any]]:
        node_map: dict[str, dict[str, Any]] = {}
        if not isinstance(nodes, list):
            self.fail(CODE_DEFINITION_INVALID, f"{scope_label} nodes must be an array")
            return node_map
        for node in nodes:
            if not isinstance(node, dict):
                self.fail(CODE_NODE_INVALID, f"{scope_label} node must be an object")
                continue
            node_id = str(node.get("id") or "").strip()
            node_type = node.get("type")
            unexpected = sorted(str(key) for key in set(node) - _NODE_ENVELOPE_KEYS)
            if unexpected:
                self.fail(
                    CODE_NODE_INVALID,
                    f"node contains unsupported fields: {', '.join(unexpected)}",
                    node_id=node_id or None,
                )
            if not _NODE_ID_RE.fullmatch(node_id):
                self.fail(CODE_NODE_INVALID, f"invalid node id: {node_id or '<empty>'}")
                continue
            if node_id in self.global_node_ids:
                # Top-level and every iteration body share one id namespace so
                # external-write invocation keys can never collide.
                self.fail(CODE_NODE_ID_DUPLICATE, f"duplicate node id: {node_id}", node_id=node_id)
                continue
            self.global_node_ids.add(node_id)
            spec = get_node_spec(node_type)
            if spec is None:
                self.fail(CODE_NODE_INVALID, f"unsupported node type: {node_type!r}", node_id=node_id)
                continue
            if allow_types is not None and spec.type not in allow_types:
                self.fail(
                    CODE_NODE_INVALID,
                    f"node type {spec.type} is not allowed in {scope_label}",
                    node_id=node_id,
                )
                continue
            if node.get("node_version") != spec.node_version:
                self.fail(
                    CODE_NODE_INVALID,
                    f"unsupported node_version: {node.get('node_version')!r}",
                    node_id=node_id,
                )
                continue
            if not isinstance(node.get("label"), str) or len(str(node.get("label"))) > 120:
                self.fail(CODE_NODE_INVALID, "node label must be a string of at most 120 chars", node_id=node_id)
            self._check_position(node, node_id)
            self._check_error_policy(node, spec, node_id)
            if not isinstance(node.get("config"), dict):
                self.fail(CODE_NODE_INVALID, "node config must be an object", node_id=node_id)
                continue
            config = node["config"]
            unknown_config = sorted(str(key) for key in set(config) - spec.config_keys)
            if unknown_config:
                self.fail(
                    CODE_NODE_INVALID,
                    f"config contains unsupported fields: {', '.join(unknown_config)}",
                    node_id=node_id,
                )
            missing = sorted(spec.required_config_keys - set(config))
            if missing:
                self.fail(
                    CODE_NODE_INVALID,
                    f"config is missing required fields: {', '.join(missing)}",
                    node_id=node_id,
                )
            node_map[node_id] = node
        return node_map

    def _check_position(self, node: dict[str, Any], node_id: str) -> None:
        position = node.get("position")
        if (
            not isinstance(position, dict)
            or set(position) != {"x", "y"}
            or isinstance(position.get("x"), bool)
            or isinstance(position.get("y"), bool)
            or not isinstance(position.get("x"), (int, float))
            or not isinstance(position.get("y"), (int, float))
        ):
            self.fail(CODE_NODE_INVALID, "node has an invalid position", node_id=node_id, field="position")

    def _check_error_policy(self, node: dict[str, Any], spec: NodeSpec, node_id: str) -> None:
        policy = node.get("error_policy")
        if not isinstance(policy, dict) or set(policy) != {"mode", "max_attempts"}:
            self.fail(CODE_NODE_INVALID, "error_policy must declare mode and max_attempts", node_id=node_id, field="error_policy")
            return
        mode = policy.get("mode")
        attempts = policy.get("max_attempts")
        if mode not in ERROR_POLICY_MODES:
            self.fail(CODE_NODE_INVALID, f"unsupported error_policy mode: {mode!r}", node_id=node_id, field="error_policy")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or not 1 <= attempts <= 3:
            self.fail(CODE_NODE_INVALID, "error_policy.max_attempts must be 1-3", node_id=node_id, field="error_policy")
        if mode == "stop" and attempts != 1:
            self.fail(CODE_NODE_INVALID, "error_policy.mode=stop requires max_attempts=1", node_id=node_id, field="error_policy")
        if mode == "retry_then_stop" and not spec.retryable_error_codes:
            self.fail(
                CODE_NODE_INVALID,
                f"{spec.type} declares no retryable errors and cannot use retry_then_stop",
                node_id=node_id,
                field="error_policy",
            )
        if resolve_side_effect(node) == SIDE_EFFECT_WRITE and (mode != "stop" or attempts != 1):
            self.fail(
                CODE_NODE_INVALID,
                "external write nodes are single-shot: error_policy must be stop/1",
                node_id=node_id,
                field="error_policy",
            )

    # -- edges and topology ----------------------------------------------
    def parse_edges(
        self,
        edges: Any,
        node_map: dict[str, dict[str, Any]],
        *,
        scope_label: str,
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        incoming: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
        outgoing: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
        if not isinstance(edges, list):
            self.fail(CODE_DEFINITION_INVALID, f"{scope_label} edges must be an array")
            return incoming, outgoing
        seen: set[str] = set()
        seen_pairs: set[tuple[str, str, str]] = set()
        for edge in edges:
            if not isinstance(edge, dict):
                self.fail(CODE_EDGE_INVALID, f"{scope_label} edge must be an object")
                continue
            if set(edge) != _EDGE_KEYS:
                self.fail(CODE_EDGE_INVALID, f"edge must declare exactly {sorted(_EDGE_KEYS)}")
                continue
            edge_id = str(edge.get("id") or "")
            source = str(edge.get("source") or "")
            target = str(edge.get("target") or "")
            source_port = str(edge.get("source_port") or "")
            if not _EDGE_ID_RE.fullmatch(edge_id) or edge_id in seen:
                self.fail(CODE_EDGE_INVALID, f"invalid or duplicate edge id: {edge_id or '<empty>'}")
                continue
            seen.add(edge_id)
            if edge.get("target_port") != CONTROL_PORT:
                self.fail(CODE_EDGE_INVALID, f"edge {edge_id} must target the control port")
                continue
            if source not in node_map or target not in node_map or source == target:
                self.fail(CODE_EDGE_INVALID, f"edge {edge_id} references invalid nodes: {source} -> {target}")
                continue
            source_spec = get_node_spec(node_map[source].get("type"))
            if source_spec is None:
                continue
            if not self._valid_source_port(source_spec, node_map[source], source_port):
                self.fail(CODE_EDGE_INVALID, f"edge {edge_id} uses an unknown source port: {source_port!r}")
                continue
            target_spec = get_node_spec(node_map[target].get("type"))
            if target_spec is not None and CONTROL_PORT not in target_spec.input_ports:
                self.fail(CODE_EDGE_INVALID, f"edge {edge_id} targets {target_spec.type}, which has no control input")
                continue
            pair = (source, source_port, target)
            if pair in seen_pairs:
                self.fail(CODE_EDGE_INVALID, f"duplicate edge between {source}:{source_port} and {target}")
                continue
            seen_pairs.add(pair)
            outgoing[source].append(edge)
            incoming[target].append(edge)
        return incoming, outgoing

    def _valid_source_port(self, spec: NodeSpec, node: dict[str, Any], port: str) -> bool:
        return valid_source_port(spec, node, port)

    def check_topology(
        self,
        node_map: dict[str, dict[str, Any]],
        incoming: dict[str, list[dict[str, Any]]],
        outgoing: dict[str, list[dict[str, Any]]],
        *,
        scope_label: str,
        require_start_output: bool,
    ) -> list[str]:
        """Degree rules, acyclicity and reachability.  Returns a topo order."""
        for node_id, node in node_map.items():
            spec = get_node_spec(node.get("type"))
            if spec is None:
                continue
            indegree = len(incoming.get(node_id, []))
            outdegree = len(outgoing.get(node_id, []))
            if not spec.input_ports:
                if indegree != 0:
                    self.fail(CODE_GRAPH_INVALID, f"{spec.type} node must have no control input", node_id=node_id)
            elif spec.type == "merge":
                if indegree < 2:
                    self.fail(CODE_GRAPH_INVALID, "merge requires at least two control upstreams", node_id=node_id)
            elif indegree != 1:
                if require_start_output or indegree > 1:
                    self.fail(
                        CODE_GRAPH_INVALID,
                        f"{spec.type} node requires exactly one control upstream",
                        node_id=node_id,
                    )
            if not spec.output_ports and not spec.dynamic_output_ports and outdegree != 0:
                self.fail(CODE_GRAPH_INVALID, f"{spec.type} node must not have outgoing edges", node_id=node_id)
            if spec.type == "condition":
                ports = [str(edge.get("source_port") or "") for edge in outgoing.get(node_id, [])]
                if len(ports) != len(set(ports)):
                    self.fail(CODE_GRAPH_INVALID, "each condition branch allows at most one edge", node_id=node_id)
            if spec.output_ports and spec.type != "output" and outdegree == 0 and require_start_output:
                self.fail(CODE_GRAPH_INVALID, f"{spec.type} node has no downstream step", node_id=node_id)

        indegrees = {node_id: len(incoming.get(node_id, [])) for node_id in node_map}
        queue = sorted(node_id for node_id, degree in indegrees.items() if degree == 0)
        topo: list[str] = []
        while queue:
            current = queue.pop(0)
            topo.append(current)
            for edge in sorted(outgoing.get(current, []), key=lambda item: str(item.get("id"))):
                target = str(edge.get("target") or "")
                indegrees[target] -= 1
                if indegrees[target] == 0:
                    queue.append(target)
            queue.sort()
        if len(topo) != len(node_map):
            self.fail(CODE_GRAPH_INVALID, f"{scope_label} graph contains a cycle")
        return topo

    def upstream_map(
        self,
        topo: list[str],
        incoming: dict[str, list[dict[str, Any]]],
    ) -> dict[str, set[str]]:
        upstream: dict[str, set[str]] = {}
        for node_id in topo:
            collected: set[str] = set()
            for edge in incoming.get(node_id, []):
                source = str(edge.get("source") or "")
                collected.add(source)
                collected.update(upstream.get(source, set()))
            upstream[node_id] = collected
        return upstream

    # -- value refs -------------------------------------------------------
    def value_ref_type(
        self,
        ref: Any,
        *,
        scope: _Scope,
        owner_node_id: str,
        field: str,
    ) -> str:
        if not isinstance(ref, dict):
            self.fail(CODE_VALUE_REF_INVALID, "value reference must be an object", node_id=owner_node_id, field=field)
            return TYPE_UNKNOWN
        ref_scope = ref.get("scope")
        if ref_scope == "iteration":
            return self._iteration_ref_type(ref, scope=scope, owner_node_id=owner_node_id, field=field)
        if ref_scope != "node":
            self.fail(CODE_VALUE_REF_INVALID, f"unsupported value reference scope: {ref_scope!r}", node_id=owner_node_id, field=field)
            return TYPE_UNKNOWN
        if set(ref) != _VALUE_REF_NODE_KEYS:
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"node value reference must declare exactly {sorted(_VALUE_REF_NODE_KEYS)}",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        target_id = str(ref.get("node_id") or "")
        output_key = str(ref.get("output_key") or "")
        if not scope.is_upstream(owner_node_id, target_id):
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"value reference targets non-upstream step: {target_id or '<empty>'}",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        output = scope.lookup_output(target_id, output_key)
        if output is None:
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"step {target_id} has no output named {output_key!r}",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        return self._walk_path(ref.get("path"), output.type, owner_node_id=owner_node_id, field=field)

    def _iteration_ref_type(self, ref: dict[str, Any], *, scope: _Scope, owner_node_id: str, field: str) -> str:
        if scope.iteration_item_type is None:
            self.fail(
                CODE_VALUE_REF_INVALID,
                "iteration variables are only available inside a 逐项处理 body",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        if set(ref) != _VALUE_REF_ITERATION_KEYS:
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"iteration value reference must declare exactly {sorted(_VALUE_REF_ITERATION_KEYS)}",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        if owner_node_id not in (scope.iteration_roots or set()) and not getattr(self, "table_profile", False):
            self.fail(
                CODE_VALUE_REF_INVALID,
                "only body steps without a control upstream may read the current item",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        output_key = ref.get("output_key")
        if output_key == "index":
            base = TYPE_NUMBER
        elif output_key == "item":
            base = scope.iteration_item_type
        else:
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"unsupported iteration variable: {output_key!r}",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        return self._walk_path(ref.get("path"), base, owner_node_id=owner_node_id, field=field)

    def _walk_path(self, path: Any, base_type: str, *, owner_node_id: str, field: str) -> str:
        if not isinstance(path, list):
            self.fail(CODE_VALUE_REF_INVALID, "value reference path must be an array", node_id=owner_node_id, field=field)
            return TYPE_UNKNOWN
        if len(path) > MAX_VALUE_PATH_DEPTH:
            self.fail(
                CODE_VALUE_REF_INVALID,
                f"value reference path exceeds {MAX_VALUE_PATH_DEPTH} levels",
                node_id=owner_node_id,
                field=field,
            )
            return TYPE_UNKNOWN
        current = base_type
        for segment in path:
            if isinstance(segment, bool):
                self.fail(CODE_VALUE_REF_INVALID, "invalid value reference path segment", node_id=owner_node_id, field=field)
                return TYPE_UNKNOWN
            if isinstance(segment, int):
                if segment < 0:
                    self.fail(CODE_VALUE_REF_INVALID, "value reference index must be non-negative", node_id=owner_node_id, field=field)
                    return TYPE_UNKNOWN
                if current == TYPE_UNKNOWN:
                    continue
                if not is_list_type(current):
                    self.fail(CODE_TYPE_MISMATCH, "cannot index into a non-list value", node_id=owner_node_id, field=field)
                    return TYPE_UNKNOWN
                current = element_type_of(current)
                continue
            if not isinstance(segment, str) or not _KEY_RE.fullmatch(segment):
                self.fail(CODE_VALUE_REF_INVALID, "invalid value reference path segment", node_id=owner_node_id, field=field)
                return TYPE_UNKNOWN
            if current == TYPE_UNKNOWN:
                continue
            if current != TYPE_OBJECT:
                self.fail(CODE_TYPE_MISMATCH, "cannot read a field from a non-object value", node_id=owner_node_id, field=field)
                return TYPE_UNKNOWN
            current = TYPE_UNKNOWN
        return current

    def expect_type(self, actual: str, expected: str, *, node_id: str, field: str) -> None:
        if not _types_compatible(actual, expected):
            self.fail(
                CODE_TYPE_MISMATCH,
                f"expected {expected} but the selected value is {actual}",
                node_id=node_id,
                field=field,
            )

    def value_ref_map(
        self,
        raw: Any,
        *,
        scope: _Scope,
        node_id: str,
        field: str,
        min_items: int,
        max_items: int,
        literal_keys: bool = False,
    ) -> dict[str, str]:
        resolved: dict[str, str] = {}
        if not isinstance(raw, dict):
            self.fail(CODE_NODE_INVALID, f"{field} must be an object", node_id=node_id, field=field)
            return resolved
        if not min_items <= len(raw) <= max_items:
            self.fail(CODE_NODE_INVALID, f"{field} requires {min_items}-{max_items} entries", node_id=node_id, field=field)
        for key, ref in raw.items():
            # Skill targets are literal child form keys, including dotted and Chinese bindings.
            valid_key = isinstance(key, str) and bool(key.strip()) if literal_keys else bool(_KEY_RE.fullmatch(str(key)))
            if not valid_key:
                self.fail(CODE_NODE_INVALID, f"invalid variable name: {key!r}", node_id=node_id, field=field)
                continue
            resolved[str(key)] = self.value_ref_type(ref, scope=scope, owner_node_id=node_id, field=f"{field}.{key}")
        return resolved


# -- child Skill external reach -------------------------------------------
def child_external_binding_snapshot(conn: Any, version_row: Any) -> list[dict[str, Any]]:
    """The exact child Version's managed external reach, as a frozen fact.

    Derived from the host's own eligibility resolver and the live operation
    contract — never from what a package, a model or a stored flag claims about
    itself.  The snapshot identifies the connection, the operation, its effect
    and the two revisions that make it immutable-by-contract; it deliberately
    carries no URL, no credential and no business payload, so it is safe both in
    the dependency hash and in an audit trail.
    """

    from app.services.external_operation_skill_tools import resolve_eligible_version_bindings
    from app.services.managed_external_connection_service import (
        ManagedConnectionError,
        operation_contract_hash,
        resolve_binding,
    )

    bindings = resolve_eligible_version_bindings(conn, dict(version_row or {}))
    snapshot: list[dict[str, Any]] = []
    for item in bindings:
        connection_id = str(item.get("connection_id") or "")
        operation_id = str(item.get("operation_id") or "")
        try:
            resolved = resolve_binding(
                conn,
                connection_id=connection_id,
                operation_id=operation_id,
                require_ready=False,
            )
        except ManagedConnectionError:
            # A binding the owner can no longer resolve grants no reach, exactly
            # as ``resolve_bindings_for_version`` decides at tool-assembly time.
            continue
        operation = resolved["operation"]
        snapshot.append({
            "connection_id": connection_id,
            "operation_id": operation_id,
            "effect": str(operation.get("effect") or ""),
            "config_revision": int(resolved["connection"]["config_revision"]),
            "contract_hash": operation_contract_hash(operation),
        })
    return sorted(snapshot, key=lambda entry: (entry["connection_id"], entry["operation_id"]))


def child_version_row(conn: Any, skill_version_id: str) -> dict[str, Any] | None:
    """One exact child Version row, in the shape the binding resolver needs."""

    return fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_id, sv.runtime_mode, sv.execution_protocol,
               sv.runtime_adapter, sv.runtime_status, sv.skill_config_json,
               s.execution_profile
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_version_id = %s
        """,
        (skill_version_id,),
    )


# -- dependency resolution -------------------------------------------------
class WorkflowV2DependencyResolver(Protocol):
    """Host-side resolver for everything a V2 definition depends on.

    Implementations must raise :class:`DependencyUnavailable` instead of
    guessing; a manifest never claims an unproven dependency.
    """

    def resolve_skill(self, *, node_id: str, skill_id: str, skill_version_id: str | None = None) -> dict[str, Any]:
        ...

    def resolve_knowledge_scope(self, *, node_id: str, scope_refs: list[dict[str, Any]]) -> dict[str, Any]:
        ...

    def resolve_model_route(self, *, node_id: str) -> dict[str, Any]:
        ...

    def resolve_external_operation(
        self,
        *,
        node_id: str,
        connection_id: str,
        operation_id: str,
        effect: str,
    ) -> dict[str, Any]:
        ...


class DbDependencyResolver:
    """Resolver backed by the existing Skill and knowledge owners.

    Everything is resolved against live rows: published child Skill exact
    versions, readable and indexed knowledge documents (expanding collections
    into canonical doc ids), the platform model route and the managed external
    operation contract snapshot owned by the connection service.  Nothing is
    ever guessed; an unprovable dependency raises
    :class:`DependencyUnavailable`.
    """

    def __init__(
        self,
        conn: Any,
        *,
        user_id: str,
        is_admin: bool,
        skill_id: str = "",
        ensure_bindings: bool = False,
        workspace_root_id: str | None = None,
    ) -> None:
        self.conn = conn
        self.user_id = user_id
        self.is_admin = is_admin
        # The Workflow's own Skill.  Knowledge documents are reachable at run
        # time through this Skill's existing reference bindings; there is no
        # second Workflow knowledge-binding table.
        self.skill_id = str(skill_id or "")
        self.ensure_bindings = bool(ensure_bindings)
        self.workspace_root_id = workspace_root_id

    def resolve_skill(self, *, node_id: str, skill_id: str, skill_version_id: str | None = None) -> dict[str, Any]:
        """Freeze the exact child Version this step will really be able to run.

        The conditions mirror what ``_accessible_frozen_child`` and
        ``run_skill_sync`` actually enforce at run time, so a clinical Method or
        a not-yet-ready deep-agent Version cannot pass canvas validation and
        then fail only during a full run.  The snapshot also records whether the
        exact child version binds a *write* external operation, which is what
        lets the scheduler treat it as a write instead of a concurrent read.
        """

        pin_clause = "AND sv.skill_version_id = %s" if skill_version_id else ""
        row = fetch_one(
            self.conn,
            f"""
            SELECT s.skill_id, s.skill_name, s.visibility_scope, s.owner_user_id, s.updated_by,
                   s.execution_profile, s.status,
                   sv.*
            FROM skills s
            JOIN skill_versions sv ON sv.skill_id = s.skill_id
            WHERE s.skill_id = %s
              AND s.status = 'published'
              AND sv.is_published = 1
              {pin_clause}
            ORDER BY sv.created_at DESC, sv.skill_version_id DESC
            LIMIT 1
            """,
            (skill_id, skill_version_id) if skill_version_id else (skill_id,),
        )
        linked=False
        if not row and skill_version_id and self.workspace_root_id:
            row = fetch_one(self.conn, '''SELECT v.*,s.skill_name,s.owner_user_id,s.updated_by,s.visibility_scope,
                s.execution_profile,s.status FROM skill_versions v JOIN skills s USING(skill_id)
                WHERE v.skill_id=%s AND v.skill_version_id=%s AND s.archived_at IS NULL''', (skill_id, skill_version_id))
        if not row and skill_version_id and self.skill_id:
            from app.services.document_section_organize import linked_child
            row=linked_child(self.conn,parent_skill_id=self.skill_id,skill_id=skill_id,version_id=skill_version_id,user_id=self.user_id,is_admin=self.is_admin)
            linked=bool(row)
        if not row:
            raise DependencyUnavailable("workflow_skill_unavailable", f"skill {skill_id} has no published version")
        from app.services.managed_workflow import private_step, step_fingerprint

        step = private_step(row)
        if step is not None and (not self.workspace_root_id or step.get('root_id') != self.workspace_root_id
                or step.get('parent_skill_id') != self.skill_id or row['is_published']):
            raise DependencyUnavailable('workflow_skill_unavailable', 'private step belongs to another workflow')
        if self.workspace_root_id and not skill_version_id:
            raise DependencyUnavailable('workflow_skill_pin_required', 'workspace steps require an exact version')
        runtime_mode = str(row.get("runtime_mode") or "default")
        if runtime_mode == "workflow":
            raise DependencyUnavailable("workflow_skill_unavailable", "workflow skills cannot be called as a step")
        if str(row.get("execution_profile") or "") != "general_flexible":
            # ``_accessible_frozen_child`` enforces exactly this at run time.
            raise DependencyUnavailable(
                "workflow_skill_unavailable",
                "only general capabilities can be called as a step",
            )
        if runtime_mode == "deep_agent" and str(row.get("runtime_status") or "") != "ready":
            # ``run_skill_sync`` raises RUNTIME_NOT_READY for this case.
            raise DependencyUnavailable(
                "workflow_skill_unavailable",
                "this capability's runtime is not ready",
            )
        owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
        visible = (
            self.is_admin
            or owner in {self.user_id, "default"}
            or row.get("visibility_scope") in {"shared", "system"}
        )
        if not visible:
            raise DependencyUnavailable("workflow_skill_unavailable", "skill is not accessible")
        from app.services.patient_record_publish_service import has_encounter_input, version_fingerprint
        content = {}
        from app.services.document_section_organize import section_version
        if section_version(row):
            content=dict(content_hash=version_fingerprint(row),document_section_child=True,published_at_freeze=bool(row.get('is_published')))
        if has_encounter_input(row) and step is None:
            from app.services.encounter_skill_run_launch import eligible_child
            try:
                eligible_child(self.conn, skill_id=skill_id, version_id=str(row['skill_version_id']),
                               user_id=self.user_id)
            except Exception as exc:
                raise DependencyUnavailable("workflow_skill_unavailable", "encounter capability is not eligible") from exc
            if not skill_version_id:
                raise DependencyUnavailable("workflow_skill_pin_required", "encounter capability requires an exact version pin")
            content['content_hash'] = version_fingerprint(row)
            content['published_at_freeze'] = True
        bindings = child_external_binding_snapshot(self.conn, dict(row))
        if self.workspace_root_id:
            from app.services import skill_reference_scope_service as reference_scope

            content.update(content_hash=step_fingerprint(row), workspace_step=step is not None,
                           published_at_freeze=bool(row.get('is_published')),
                           reference_scope_hash=reference_scope.scope_hash(reference_scope.current(self.conn, skill_id)))
            if step is None and not row.get('is_published'):
                raise DependencyUnavailable('workflow_skill_unavailable', 'a new workflow must select a published version')
        if content and any(item.get('effect') == SIDE_EFFECT_WRITE for item in bindings):
            raise DependencyUnavailable("workflow_skill_unavailable", "encounter capability cannot write externally")
        return {
            **content,
            "skill_id": str(row.get("skill_id") or ""),
            "skill_version_id": str(row.get("skill_version_id") or ""),
            "version_label": str(row.get("version_label") or ""),
            "runtime_mode": runtime_mode,
            # The exact child Version's external reach, frozen by identity and
            # not by a bare boolean: a contract or revision change on the child
            # side must move the dependency hash.
            "external_bindings": bindings,
            "external_write_capable": any(
                str(item.get("effect") or "") == SIDE_EFFECT_WRITE for item in bindings
            ),
            "input_schema": loads_json(row.get("input_schema_json"), {}) or {},
            "output_schema": loads_json(row.get("output_schema_json"), {}) or {},
        }

    def resolve_knowledge_scope(self, *, node_id: str, scope_refs: list[dict[str, Any]]) -> dict[str, Any]:
        """Expand author intent into exact canonical doc ids for this Version.

        A ``document`` ref resolves to itself; a ``collection`` ref expands to
        the readable, indexed documents that are in that library folder *at
        freeze time*.  Documents added to the collection later never leak into
        an already-frozen Version, because the expansion is what gets frozen.

        Each resolved document also carries its ``version_label`` and active
        parse-run anchor, so a re-parse or a title/version change moves the
        dependency hash and invalidates an older test proof.
        """

        docs: dict[str, dict[str, Any]] = {}
        for ref in scope_refs:
            kind = str(ref.get("kind") or "")
            ref_id = str(ref.get("id") or "")
            if kind == "document":
                rows = [self._readable_document(ref_id)]
            elif kind == "collection":
                rows = self._readable_collection_documents(ref_id)
            else:
                raise DependencyUnavailable(
                    "workflow_knowledge_unreadable",
                    f"unsupported knowledge scope: {kind or '<empty>'}",
                )
            for row in rows:
                doc_id = str(row.get("doc_id") or "")
                docs.setdefault(doc_id, {
                    "doc_id": doc_id,
                    "doc_title": str(row.get("doc_title") or ""),
                    "version_label": row.get("version_label"),
                    "active_parse_run_id": row.get("active_parse_run_id"),
                })
        if self.ensure_bindings:
            self._ensure_reference_bindings(sorted(docs))
        return {
            "scope_refs": [dict(item) for item in scope_refs],
            "resolved_doc_ids": sorted(docs),
            "documents": [docs[doc_id] for doc_id in sorted(docs)],
        }

    def _readable_document(self, doc_id: str) -> dict[str, Any]:
        from app.services.visibility_policy import visibility_where_for_files

        vis_sql, vis_params = visibility_where_for_files(
            user_id=self.user_id,
            is_admin=self.is_admin,
            table_alias="f",
        )
        row = fetch_one(
            self.conn,
            f"""
            SELECT d.doc_id, d.doc_title, d.version_label, d.active_parse_run_id,
                   d.index_status, d.is_searchable
            FROM kb_documents d
            JOIN files f ON f.file_id = d.source_file_id
            WHERE d.doc_id = %s AND f.lifecycle_status = 'active' AND {vis_sql}
            LIMIT 1
            """,
            (doc_id, *vis_params),
        )
        if not row:
            raise DependencyUnavailable("workflow_knowledge_unreadable", f"document {doc_id} is not readable")
        if not (bool(row.get("is_searchable")) and row.get("index_status") == "success"):
            raise DependencyUnavailable("workflow_knowledge_not_indexed", f"document {doc_id} is not indexed")
        return dict(row)

    def _readable_collection_documents(self, collection_id: str) -> list[dict[str, Any]]:
        """Whole readable membership of one collection, all of it index-ready.

        Membership is resolved first and readiness checked second, on purpose:
        silently dropping a member that is still indexing would freeze a partial
        scope the author never chose and never sees.
        """

        from app.services.visibility_policy import visibility_where_for_files

        vis_sql, vis_params = visibility_where_for_files(
            user_id=self.user_id,
            is_admin=self.is_admin,
            table_alias="f",
        )
        rows = fetch_all(
            self.conn,
            f"""
            SELECT d.doc_id, d.doc_title, d.version_label, d.active_parse_run_id,
                   d.index_status, d.is_searchable
            FROM kb_documents d
            JOIN files f ON f.file_id = d.source_file_id
            WHERE f.folder_id = %s
              AND f.lifecycle_status = 'active'
              AND {vis_sql}
            ORDER BY d.doc_id
            """,
            (collection_id, *vis_params),
        )
        if not rows:
            raise DependencyUnavailable(
                "workflow_knowledge_scope_empty",
                f"collection {collection_id} contains no readable document",
            )
        not_ready = [
            str(row.get("doc_id") or "")
            for row in rows
            if not (bool(row.get("is_searchable")) and row.get("index_status") == "success")
        ]
        if not_ready:
            raise DependencyUnavailable(
                "workflow_knowledge_not_indexed",
                f"collection {collection_id} has documents that are not indexed: "
                + ", ".join(sorted(not_ready)[:5]),
            )
        return [dict(row) for row in rows]

    def _ensure_reference_bindings(self, doc_ids: list[str]) -> None:
        """Reuse the existing Skill-level ``binding_role=reference`` owner.

        The Workflow's knowledge reach is the Skill's reach; the exact Version
        scope lives in the frozen manifest, not in a second binding table.

        Only an *enabled* ``reference`` binding is accepted.  A disabled row or
        one bound under another role (``sample`` / ``asset``) is excluded by
        ``_resolve_bound_doc_ids`` at run time, so accepting it here would let
        Preview and Publish freeze a scope the runtime can never retrieve.
        """

        if not self.skill_id or not doc_ids:
            return
        from app.services.kb_service import bind_existing_doc

        rows = fetch_all(
            self.conn,
            "SELECT doc_id, enabled, binding_role FROM skill_kb_bindings "
            "WHERE skill_id = %s AND doc_id = ANY(%s)",
            (self.skill_id, list(doc_ids)),
        )
        usable: set[str] = set()
        unusable: dict[str, str] = {}
        for row in rows:
            doc_id = str(row.get("doc_id") or "")
            role = row.get("binding_role")
            is_reference = role is None or str(role) == "reference"
            if bool(row.get("enabled")) and is_reference:
                usable.add(doc_id)
            else:
                unusable[doc_id] = "disabled" if not bool(row.get("enabled")) else str(role)
        if unusable:
            raise DependencyUnavailable(
                "workflow_knowledge_unreadable",
                "these documents are bound to this workflow in a state the runtime "
                "cannot retrieve (" + ", ".join(f"{k}:{v}" for k, v in sorted(unusable.items())) + ")",
            )
        for doc_id in doc_ids:
            if doc_id in usable:
                continue
            try:
                bind_existing_doc(self.conn, self.skill_id, doc_id, binding_role="reference")
            except ValueError as exc:
                if "already_bound" in str(exc):
                    continue
                raise DependencyUnavailable(
                    "workflow_knowledge_unreadable",
                    f"document {doc_id} could not be bound to this workflow",
                ) from exc

    def resolve_model_route(self, *, node_id: str) -> dict[str, Any]:
        return dict(LLM_TASK_ROUTE)

    def resolve_external_operation(
        self,
        *,
        node_id: str,
        connection_id: str,
        operation_id: str,
        effect: str,
    ) -> dict[str, Any]:
        """Resolve one ``external_action`` reference against the single owner.

        The frozen manifest carries the execution-contract snapshot and the
        connection's ``config_revision``, so a later address/credential change
        or an in-place contract edit cannot go unnoticed at publish time.
        """

        from app.services.managed_external_connection_service import (
            ManagedConnectionError,
            operation_contract_snapshot,
            resolve_binding,
        )

        try:
            resolved = resolve_binding(
                self.conn,
                connection_id=connection_id,
                operation_id=operation_id,
                effect=effect,
                require_ready=True,
            )
        except ManagedConnectionError as exc:
            raise DependencyUnavailable(exc.code, exc.message) from exc
        connection = resolved["connection"]
        operation = resolved["operation"]
        return {
            "connection_id": connection["connection_id"],
            "connection_display_name": connection["display_name"],
            "operation_id": operation["operation_id"],
            "operation_display_name": operation["display_name"],
            "effect": operation["effect"],
            "config_revision": int(connection["config_revision"]),
            "contract_snapshot": operation_contract_snapshot(operation),
        }


# -- restricted JSON Schema ------------------------------------------------
_JSON_SCHEMA_TYPES = frozenset({"string", "number", "boolean", "object", "array"})
_JSON_SCHEMA_KEYS = frozenset({"type", "properties", "required", "enum", "items"})
_JSON_SCHEMA_TYPE_MAP = {
    "string": TYPE_TEXT,
    "number": TYPE_NUMBER,
    "boolean": TYPE_BOOLEAN,
    "object": TYPE_OBJECT,
}
_MAX_JSON_SCHEMA_DEPTH = 4
_MAX_JSON_SCHEMA_FIELDS = 50


def validate_restricted_json_schema(schema: Any) -> list[str]:
    """Validate the only JSON Schema subset ``llm`` object mode accepts."""
    errors: list[str] = []
    counter = {"fields": 0}

    def walk(node: Any, depth: int, path: str) -> None:
        if depth > _MAX_JSON_SCHEMA_DEPTH:
            errors.append(f"{path}: schema is deeper than {_MAX_JSON_SCHEMA_DEPTH} levels")
            return
        if not isinstance(node, dict):
            errors.append(f"{path}: schema node must be an object")
            return
        unknown = sorted(str(key) for key in set(node) - _JSON_SCHEMA_KEYS)
        if unknown:
            errors.append(f"{path}: unsupported schema keywords: {', '.join(unknown)}")
        node_type = node.get("type")
        if node_type not in _JSON_SCHEMA_TYPES:
            errors.append(f"{path}: unsupported schema type: {node_type!r}")
            return
        enum = node.get("enum")
        if enum is not None:
            if not isinstance(enum, list) or not enum or any(isinstance(item, (dict, list)) for item in enum):
                errors.append(f"{path}: enum must be a non-empty list of scalars")
        if node_type == "object":
            properties = node.get("properties")
            if not isinstance(properties, dict) or not properties:
                errors.append(f"{path}: object schema requires properties")
                return
            required = node.get("required", [])
            if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
                errors.append(f"{path}: required must be a list of field names")
                required = []
            unknown_required = sorted(set(required) - set(properties))
            if unknown_required:
                errors.append(f"{path}: required references unknown fields: {', '.join(unknown_required)}")
            for key, child in properties.items():
                counter["fields"] += 1
                if not _KEY_RE.fullmatch(str(key)):
                    errors.append(f"{path}: invalid property name {key!r}")
                walk(child, depth + 1, f"{path}.{key}")
        elif node_type == "array":
            items = node.get("items")
            if items is None:
                errors.append(f"{path}: array schema requires items")
                return
            walk(items, depth + 1, f"{path}[]")
        else:
            for forbidden in ("properties", "items"):
                if forbidden in node:
                    errors.append(f"{path}: {forbidden} is only valid on the matching type")

    walk(schema, 1, "$")
    if counter["fields"] > _MAX_JSON_SCHEMA_FIELDS:
        errors.append(f"$: schema declares more than {_MAX_JSON_SCHEMA_FIELDS} fields")
    if isinstance(schema, dict) and schema.get("type") != "object":
        errors.append("$: the structured output schema root must be an object")
    return errors


# -- output resolution -----------------------------------------------------
def _static_outputs(spec: NodeSpec) -> dict[str, OutputField]:
    return {item.key: item for item in spec.output_schema}


def _start_input_outputs(config: dict[str, Any]) -> dict[str, OutputField]:
    outputs: dict[str, OutputField] = {}
    for item in config.get("fields") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        declared = str(item.get("type") or "")
        if _KEY_RE.fullmatch(key) and declared in START_FIELD_TYPES:
            outputs[key] = OutputField(key, declared, nullable=not bool(item.get("required")))
    return outputs


# -- the validator ---------------------------------------------------------
def validate_general_workflow_v2_definition(
    conn: Any = None,
    *,
    parent_skill: dict[str, Any] | None = None,
    workflow_definition: dict[str, Any],
    user_id: str = "",
    is_admin: bool = False,
    freeze_dependencies: bool = False,
    ensure_bindings: bool | None = None,
    dependency_resolver: "WorkflowV2DependencyResolver | None" = None,
    collect_output_fields: dict[str, dict[str, "OutputField"]] | None = None,
    for_authoring: bool = False,
) -> tuple[str, list[ValidationIssue], dict[str, Any]]:
    """Normalize + fully validate a V2 definition.

    Returns ``(status, issues, normalized_definition)``.  ``status`` is
    ``pass`` or ``error``.  When ``freeze_dependencies`` is set the resolved
    dependency manifest is written into ``frozen_dependencies``; any dependency
    the resolver cannot prove becomes an issue instead of a fabricated entry.

    ``ensure_bindings`` defaults to ``freeze_dependencies`` — freezing is the
    moment the frozen contract puts resolved documents on the Skill's reference
    bindings.  An authoring *preview* validation passes ``False`` so that
    checking a draft mid-conversation resolves the same dependencies without
    writing a Skill-level binding the user has not applied yet.
    """
    workflow = normalize_workflow_v2_definition(workflow_definition)
    resolver = dependency_resolver
    if resolver is None and conn is not None and freeze_dependencies:
        # Dependencies are resolved when the definition is frozen (Apply /
        # Preview / Publish).  Plain draft saves stay structural so an
        # in-progress graph can be stored before its resources exist.
        resolver = DbDependencyResolver(
            conn,
            user_id=user_id,
            is_admin=is_admin,
            skill_id=str((parent_skill or {}).get("skill_id") or ""),
            ensure_bindings=freeze_dependencies if ensure_bindings is None else bool(ensure_bindings),
        )
    validator = _Validator(parent_skill=parent_skill, user_id=user_id, is_admin=is_admin, resolver=resolver)

    if for_authoring:
        from app.services.general_workflow_v2_registry import authoring_node_issues
        for node_id, reason in authoring_node_issues(workflow):
            validator.fail('workflow_legacy_node_read_only', reason, node_id=node_id)

    unexpected = sorted(str(key) for key in set(workflow) - _TOP_LEVEL_KEYS)
    if unexpected:
        validator.fail(CODE_DEFINITION_INVALID, f"workflow contains unsupported fields: {', '.join(unexpected)}")
    if workflow.get("format") != WORKFLOW_V2_FORMAT:
        validator.fail(CODE_DEFINITION_INVALID, f"workflow.format must be '{WORKFLOW_V2_FORMAT}'")
    if workflow.get("schema_version") != WORKFLOW_V2_SCHEMA_VERSION:
        validator.fail(CODE_DEFINITION_INVALID, f"unsupported schema_version: {workflow.get('schema_version')!r}")

    nodes = workflow.get("nodes")
    edges = workflow.get("edges")
    if isinstance(nodes, list) and len(nodes) > MAX_TOP_LEVEL_NODES:
        validator.fail(CODE_GRAPH_INVALID, f"a workflow may contain at most {MAX_TOP_LEVEL_NODES} steps")
    if isinstance(edges, list) and len(edges) > MAX_TOP_LEVEL_EDGES:
        validator.fail(CODE_GRAPH_INVALID, f"a workflow may contain at most {MAX_TOP_LEVEL_EDGES} connections")

    node_map = validator.parse_nodes(nodes, scope_label="workflow")
    incoming, outgoing = validator.parse_edges(edges, node_map, scope_label="workflow")

    starts = [node_id for node_id, node in node_map.items() if node.get("type") == "start_input"]
    outputs = [node_id for node_id, node in node_map.items() if node.get("type") == "output"]
    if len(starts) != 1:
        validator.fail(CODE_GRAPH_INVALID, "a workflow must contain exactly one 开始 step")
    if len(outputs) != 1:
        validator.fail(CODE_GRAPH_INVALID, "a workflow must contain exactly one 输出 step")

    topo = validator.check_topology(
        node_map,
        incoming,
        outgoing,
        scope_label="workflow",
        require_start_output=True,
    )
    upstream = validator.upstream_map(topo, incoming)

    if len(starts) == 1 and len(outputs) == 1 and len(topo) == len(node_map):
        start_id, output_id = starts[0], outputs[0]
        reachable = _reach(start_id, outgoing, "target")
        missing = sorted(set(node_map) - reachable)
        if missing:
            validator.fail(CODE_GRAPH_INVALID, f"steps are not reachable from 开始: {', '.join(missing)}")
        productive = _reach(output_id, incoming, "source")
        dead = sorted(set(node_map) - productive)
        if dead:
            validator.fail(CODE_GRAPH_INVALID, f"steps cannot reach 输出: {', '.join(dead)}")

    from app.services.user_table_review import qualified_definition as user_table_definition
    from app.services.document_section_organize import qualified_definition as document_definition
    if any(n.get('type') in ('document_prepare','document_merge') for n in node_map.values()) and not document_definition(workflow):
        validator.fail(CODE_DEFINITION_INVALID, '文档对象操作仅用于冻结的逐段整理组合')
    validator.document_profile = document_definition(workflow)
    validator.table_profile = user_table_definition(workflow)
    if (any(n.get('type') in ('table_prepare', 'table_review_result') for n in node_map.values())
            or any(c.get('type') in ('table_prepare', 'table_review_result') for n in node_map.values()
                   for c in ((n.get('config') or {}).get('body') or {}).get('nodes', []))) and not validator.table_profile:
        validator.fail(CODE_GRAPH_INVALID, 'table bindings require a generic user table composition')
    scope = _Scope(name="top", node_map=node_map, outputs={}, upstream=upstream)
    validator.node_execution_estimate = len(node_map)
    for node_id in topo:
        node = node_map[node_id]
        spec = get_node_spec(node.get("type"))
        if spec is None:
            continue
        scope.outputs[node_id] = _validate_node(validator, node=node, spec=spec, scope=scope)

    if validator.node_execution_estimate > MAX_NODE_EXECUTIONS:
        validator.fail(
            CODE_GRAPH_INVALID,
            f"the workflow may execute up to {validator.node_execution_estimate} steps, "
            f"which exceeds the {MAX_NODE_EXECUTIONS} limit",
        )

    if collect_output_fields is not None:
        # Read-only side channel: the Studio's 模拟上游输入 must be checked against
        # exactly the output types this validator derived, not a second guess.
        collect_output_fields.update(scope.outputs)

    manifest = _build_manifest(validator)
    if freeze_dependencies:
        workflow["frozen_dependencies"] = manifest if validator.ok else None
    else:
        existing = workflow.get("frozen_dependencies")
        workflow["frozen_dependencies"] = existing if isinstance(existing, dict) else None
    status = "pass" if validator.ok else "error"
    return status, validator.issues, workflow


def _reach(start: str, edges: dict[str, list[dict[str, Any]]], key: str) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for edge in edges.get(current, []):
            stack.append(str(edge.get(key) or ""))
    return seen


def _build_manifest(validator: _Validator) -> dict[str, Any]:
    return {
        "schema_version": WORKFLOW_V2_SCHEMA_VERSION,
        "skills": dict(sorted(validator.manifest_skills.items())),
        "knowledge_scopes": dict(sorted(validator.manifest_knowledge.items())),
        "model_routes": dict(sorted(validator.manifest_models.items())),
        "external_operations": dict(sorted(validator.manifest_external.items())),
    }


# -- per-node validators ---------------------------------------------------
def _validate_node(
    validator: _Validator,
    *,
    node: dict[str, Any],
    spec: NodeSpec,
    scope: _Scope,
) -> dict[str, OutputField]:
    handler = _NODE_VALIDATORS.get(spec.validator)
    if handler is None:  # pragma: no cover - registry and dispatch are paired
        validator.fail(CODE_NODE_INVALID, f"no validator registered for {spec.type}", node_id=str(node.get("id")))
        return {}
    config = node.get("config") if isinstance(node.get("config"), dict) else {}
    return handler(validator, node, spec, config, scope)


def _v_start_input(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    fields = config.get("fields")
    if not isinstance(fields, list) or not 1 <= len(fields) <= 20:
        validator.fail("workflow_input_invalid", "开始 requires 1-20 input fields", node_id=node_id, field="fields")
        return {}
    keys: set[str] = set()
    for item in fields:
        if not isinstance(item, dict):
            validator.fail("workflow_input_invalid", "input field must be an object", node_id=node_id, field="fields")
            continue
        unknown = set(item) - {"key", "label", "type", "required", "description", "options"}
        key = str(item.get("key") or "")
        declared = item.get("type")
        if unknown:
            validator.fail("workflow_input_invalid", f"input field contains unsupported fields: {sorted(unknown)}", node_id=node_id, field="fields")
        if not _KEY_RE.fullmatch(key) or key in keys:
            validator.fail("workflow_input_invalid", f"invalid or duplicate field key: {key or '<empty>'}", node_id=node_id, field="fields")
        keys.add(key)
        if declared not in START_FIELD_TYPES:
            validator.fail("workflow_input_invalid", f"unsupported field type: {declared!r}", node_id=node_id, field="fields")
        if not isinstance(item.get("required"), bool):
            validator.fail("workflow_input_invalid", "field.required must be a boolean", node_id=node_id, field="fields")
        if "description" in item and not isinstance(item.get("description"), str):
            validator.fail("workflow_input_invalid", "field.description must be text", node_id=node_id, field="fields")
        options = item.get("options")
        if declared == TYPE_ENUM:
            if not isinstance(options, list) or not options or any(not isinstance(opt, str) or not opt for opt in options):
                validator.fail("workflow_input_invalid", "enum fields require a non-empty option list", node_id=node_id, field="fields")
            elif len(set(options)) != len(options):
                validator.fail("workflow_input_invalid", "enum options must be unique", node_id=node_id, field="fields")
        elif options not in (None, []) and "options" in item:
            validator.fail("workflow_input_invalid", "only enum fields may declare options", node_id=node_id, field="fields")
    return _start_input_outputs(config)


def _v_document_extract(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    mode = config.get("input_mode")
    if mode not in {"single", "list"}:
        validator.fail(CODE_NODE_INVALID, f"unsupported input_mode: {mode!r}", node_id=node_id, field="input_mode")
        mode = None
    actual = validator.value_ref_type(config.get("file_ref"), scope=scope, owner_node_id=node_id, field="file_ref")
    if mode == "single":
        validator.expect_type(actual, TYPE_FILE, node_id=node_id, field="file_ref")
        return {
            "text": OutputField("text", TYPE_TEXT),
            "metadata": OutputField("metadata", TYPE_OBJECT),
        }
    if mode == "list":
        validator.expect_type(actual, list_of(TYPE_FILE), node_id=node_id, field="file_ref")
        return {"items": OutputField("items", list_of(TYPE_OBJECT))}
    return {}


def _v_grounded_structure_extract(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    actual = validator.value_ref_type(
        config.get("file_ref"),
        scope=scope,
        owner_node_id=node_id,
        field="file_ref",
    )
    validator.expect_type(actual, TYPE_FILE, node_id=node_id, field="file_ref")
    schema_ref = str(config.get("schema_ref") or "").strip()
    if not schema_ref or len(schema_ref) > 200:
        validator.fail(
            "workflow_grounded_extraction_invalid",
            "结构化事实抽取需要一个已保存的 schema_ref",
            node_id=node_id,
            field="schema_ref",
        )
    if config.get("scope") not in {"medication", "lab", "diagnosis", "guideline", "custom"}:
        validator.fail(
            "workflow_grounded_extraction_invalid",
            "结构化事实抽取 scope 不受支持",
            node_id=node_id,
            field="scope",
        )
    if config.get("exact_only") is not True:
        validator.fail(
            "workflow_grounded_extraction_invalid",
            "生产抽取固定要求 exact_only=true",
            node_id=node_id,
            field="exact_only",
        )
    return _static_outputs(spec)


def _v_knowledge_retrieval(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    query_type = validator.value_ref_type(config.get("query_ref"), scope=scope, owner_node_id=node_id, field="query_ref")
    validator.expect_type(query_type, TYPE_TEXT, node_id=node_id, field="query_ref")
    scope_refs = config.get("scope_refs")
    resolved_refs: list[dict[str, Any]] = []
    if not isinstance(scope_refs, list) or not scope_refs:
        validator.fail("workflow_knowledge_scope_empty", "知识检索 requires at least one knowledge source", node_id=node_id, field="scope_refs")
    else:
        seen: set[tuple[str, str]] = set()
        for ref in scope_refs:
            if not isinstance(ref, dict) or set(ref) != {"kind", "id"}:
                validator.fail(CODE_NODE_INVALID, "knowledge scope must declare kind and id", node_id=node_id, field="scope_refs")
                continue
            kind = str(ref.get("kind") or "")
            ref_id = str(ref.get("id") or "")
            if kind not in {"document", "collection"} or not ref_id:
                validator.fail(CODE_NODE_INVALID, f"unsupported knowledge scope: {kind!r}", node_id=node_id, field="scope_refs")
                continue
            if (kind, ref_id) in seen:
                validator.fail(CODE_NODE_INVALID, "knowledge scopes must be unique", node_id=node_id, field="scope_refs")
                continue
            seen.add((kind, ref_id))
            resolved_refs.append({"kind": kind, "id": ref_id})
    if resolved_refs and validator.resolver is not None:
        try:
            validator.manifest_knowledge[node_id] = validator.resolver.resolve_knowledge_scope(
                node_id=node_id,
                scope_refs=resolved_refs,
            )
        except DependencyUnavailable as exc:
            validator.fail(CODE_DEPENDENCY_UNRESOLVED, f"{exc.code}: {exc.message}", node_id=node_id, field="scope_refs")
    return _static_outputs(spec)


def _v_llm(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    template = config.get("prompt_template")
    if not isinstance(template, str) or not 1 <= len(template) <= 8000:
        validator.fail(CODE_NODE_INVALID, "prompt_template must be 1-8000 characters", node_id=node_id, field="prompt_template")
        template = ""
    inputs = validator.value_ref_map(
        config.get("inputs"), scope=scope, node_id=node_id, field="inputs", min_items=1, max_items=30,
    )
    _check_template_variables(validator, template, inputs, node_id=node_id, field="prompt_template", code=CODE_NODE_INVALID)

    output = config.get("output")
    mode = None
    if not isinstance(output, dict) or set(output) - {"mode", "json_schema"} or "mode" not in output:
        validator.fail("workflow_llm_output_invalid", "output must declare a mode", node_id=node_id, field="output")
    else:
        mode = output.get("mode")
        schema = output.get("json_schema")
        if mode not in {"text", "object"}:
            validator.fail("workflow_llm_output_invalid", f"unsupported output mode: {mode!r}", node_id=node_id, field="output")
            mode = None
        elif mode == "text":
            if schema is not None:
                validator.fail("workflow_llm_output_invalid", "text output must not declare a json_schema", node_id=node_id, field="output")
        else:
            for message in validate_restricted_json_schema(schema):
                validator.fail("workflow_llm_output_invalid", message, node_id=node_id, field="output.json_schema")

    generation = config.get("generation")
    if not isinstance(generation, dict) or set(generation) != {"temperature", "max_tokens"}:
        validator.fail(CODE_NODE_INVALID, "generation must declare temperature and max_tokens", node_id=node_id, field="generation")
    else:
        temperature = generation.get("temperature")
        max_tokens = generation.get("max_tokens")
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
            validator.fail(CODE_NODE_INVALID, "temperature must be between 0 and 2", node_id=node_id, field="generation")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not 200 <= max_tokens <= 16384:
            validator.fail(CODE_NODE_INVALID, "max_tokens must be between 200 and 16384", node_id=node_id, field="generation")

    if validator.resolver is not None:
        try:
            validator.manifest_models[node_id] = validator.resolver.resolve_model_route(node_id=node_id)
        except DependencyUnavailable as exc:
            validator.fail(CODE_DEPENDENCY_UNRESOLVED, f"{exc.code}: {exc.message}", node_id=node_id)

    resolved = {"used_source_refs": OutputField("used_source_refs", list_of(TYPE_TEXT))}
    if mode == "text":
        resolved["text"] = OutputField("text", TYPE_TEXT)
    elif mode == "object":
        resolved["object"] = OutputField("object", TYPE_OBJECT)
    return resolved


def _v_template_transform(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    template = config.get("template")
    if not isinstance(template, str) or not 1 <= len(template) <= 16000:
        validator.fail("workflow_template_invalid", "template must be 1-16000 characters", node_id=node_id, field="template")
        template = ""
    inputs = validator.value_ref_map(
        config.get("inputs"), scope=scope, node_id=node_id, field="inputs", min_items=1, max_items=30,
    )
    _check_template_variables(
        validator, template, inputs, node_id=node_id, field="template", code="workflow_template_invalid",
    )
    return _static_outputs(spec)


def _check_template_variables(
    validator: _Validator,
    template: str,
    inputs: dict[str, str],
    *,
    node_id: str,
    field: str,
    code: str,
) -> None:
    used = set(_TEMPLATE_VAR_RE.findall(template or ""))
    declared = set(inputs)
    missing = sorted(used - declared)
    unused = sorted(declared - used)
    if missing:
        validator.fail(code, f"template uses undeclared variables: {', '.join(missing)}", node_id=node_id, field=field)
    if unused:
        validator.fail(code, f"declared variables are not used in the template: {', '.join(unused)}", node_id=node_id, field=field)


def _v_list_operator(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    list_type = validator.value_ref_type(config.get("list_ref"), scope=scope, owner_node_id=node_id, field="list_ref")
    if not _types_compatible(list_type, "list<*>"):
        validator.fail("workflow_list_input_invalid", f"处理列表 requires a list, got {list_type}", node_id=node_id, field="list_ref")
    rules = [key for key in ("filter", "sort", "slice", "unique_by") if key in config]
    if not rules:
        validator.fail("workflow_list_rule_invalid", "配置至少一项筛选、去重、排序或截取", node_id=node_id, field="filter")

    filter_rule = config.get("filter")
    if filter_rule is not None:
        if not isinstance(filter_rule, dict) or set(filter_rule) - {"path", "operator", "value"} or "operator" not in filter_rule:
            validator.fail("workflow_list_rule_invalid", "filter must declare path and operator", node_id=node_id, field="filter")
        else:
            _check_literal_path(validator, filter_rule.get("path"), node_id=node_id, field="filter.path")
            operator = filter_rule.get("operator")
            if operator not in _LIST_FILTER_OPERATORS:
                validator.fail("workflow_list_rule_invalid", f"unsupported filter operator: {operator!r}", node_id=node_id, field="filter")
            elif operator == "exists":
                if "value" in filter_rule:
                    validator.fail("workflow_list_rule_invalid", "the exists filter takes no value", node_id=node_id, field="filter")
            elif "value" not in filter_rule:
                validator.fail("workflow_list_rule_invalid", f"the {operator} filter requires a value", node_id=node_id, field="filter")
            elif not _is_literal(filter_rule.get("value")):
                validator.fail("workflow_list_rule_invalid", "filter value must be a literal", node_id=node_id, field="filter")
            elif operator in _NUMERIC_OPERATORS and not _is_number(filter_rule.get("value")):
                validator.fail("workflow_list_rule_invalid", f"the {operator} filter requires a number", node_id=node_id, field="filter")

    sort_rule = config.get("sort")
    if sort_rule is not None:
        if not isinstance(sort_rule, dict) or set(sort_rule) != {"path", "direction"} or sort_rule.get("direction") not in {"asc", "desc"}:
            validator.fail("workflow_list_rule_invalid", "sort must declare path and asc/desc", node_id=node_id, field="sort")
        else:
            _check_literal_path(validator, sort_rule.get("path"), node_id=node_id, field="sort.path")

    slice_rule = config.get("slice")
    if slice_rule is not None:
        offset = slice_rule.get("offset") if isinstance(slice_rule, dict) else None
        limit = slice_rule.get("limit") if isinstance(slice_rule, dict) else None
        if (
            not isinstance(slice_rule, dict)
            or set(slice_rule) != {"offset", "limit"}
            or isinstance(offset, bool)
            or isinstance(limit, bool)
            or not isinstance(offset, int)
            or not isinstance(limit, int)
            or not 0 <= offset <= 499
            or not 1 <= limit <= 50
        ):
            validator.fail("workflow_list_rule_invalid", "slice requires offset 0-499 and limit 1-50", node_id=node_id, field="slice")

    unique_rule = config.get("unique_by")
    if unique_rule is not None:
        if not isinstance(unique_rule, dict) or set(unique_rule) != {"path"}:
            validator.fail("workflow_list_rule_invalid", "unique_by must declare a path", node_id=node_id, field="unique_by")
        else:
            _check_literal_path(validator, unique_rule.get("path"), node_id=node_id, field="unique_by.path")

    element = element_type_of(list_type) if is_list_type(list_type) else TYPE_UNKNOWN
    return {
        "items": OutputField("items", list_of(element) if element != TYPE_UNKNOWN else TYPE_UNKNOWN),
        "first": OutputField("first", element, nullable=True),
        "last": OutputField("last", element, nullable=True),
        "count": OutputField("count", TYPE_NUMBER),
    }


def _check_literal_path(validator: _Validator, path: Any, *, node_id: str, field: str) -> None:
    if not isinstance(path, list) or not path:
        validator.fail("workflow_list_rule_invalid", f"{field} must be a non-empty path", node_id=node_id, field=field)
        return
    if len(path) > MAX_VALUE_PATH_DEPTH:
        validator.fail("workflow_list_rule_invalid", f"{field} exceeds {MAX_VALUE_PATH_DEPTH} levels", node_id=node_id, field=field)
        return
    for segment in path:
        if isinstance(segment, bool):
            validator.fail("workflow_list_rule_invalid", f"invalid segment in {field}", node_id=node_id, field=field)
            return
        if isinstance(segment, int):
            if segment < 0:
                validator.fail("workflow_list_rule_invalid", f"invalid segment in {field}", node_id=node_id, field=field)
                return
            continue
        if not isinstance(segment, str) or not _KEY_RE.fullmatch(segment):
            validator.fail("workflow_list_rule_invalid", f"invalid segment in {field}", node_id=node_id, field=field)
            return


def _is_literal(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _v_skill(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    skill_id = config.get("skill_id")
    if not isinstance(skill_id, str) or not skill_id.strip():
        validator.fail("workflow_skill_input_invalid", "选择一个已发布的能力", node_id=node_id, field="skill_id")
        skill_id = ""
    mapping = validator.value_ref_map(
        config.get("input_mapping"), scope=scope, node_id=node_id, field="input_mapping", min_items=0, max_items=30,
        literal_keys=True,
    )
    try:
        encodings = skill_input_encodings(config, mapping)
    except ValueError:
        validator.fail("workflow_skill_input_invalid", "invalid input encoding declaration", node_id=node_id, field="input_encoding")
        encodings = {}
    for key in encodings:
        if not json_text_source_type_allowed(mapping[key]):
            validator.fail("workflow_skill_input_invalid", "JSON text requires an object or data list", node_id=node_id, field=f"input_encoding.{key}")
    pin = config.get('skill_version_id')
    if pin is not None and (not isinstance(pin, str) or not pin.strip() or pin != pin.strip()):
        validator.fail('workflow_skill_pin_invalid', 'invalid exact version pin', node_id=node_id, field='skill_version_id')
        return _static_outputs(spec)
    if skill_id and validator.resolver is not None:
        try:
            kwargs = {'node_id': node_id, 'skill_id': skill_id.strip()}
            if pin is not None:
                kwargs['skill_version_id'] = pin
            resolved = validator.resolver.resolve_skill(**kwargs)
            if pin is not None and (resolved.get('skill_version_id') != pin or resolved.get('skill_id') != skill_id):
                raise DependencyUnavailable("workflow_skill_pin_invalid", "resolved version differs from exact pin")
        except DependencyUnavailable as exc:
            validator.fail(CODE_DEPENDENCY_UNRESOLVED, f"{exc.code}: {exc.message}", node_id=node_id, field="skill_id")
        else:
            if resolved.get('document_section_child') and not getattr(validator,'document_profile',False):
                validator.fail('workflow_skill_input_invalid','单段整理能力须由分段整理入口调用',node_id=node_id,field='skill_id')
            declared, required, child_types = _child_schema_fields(resolved.get("input_schema"))
            if getattr(validator, 'table_profile', False) and node_id == 'judge' and resolved.get('external_write_capable'):
                validator.fail('workflow_skill_unavailable', '表格审核者不能写入外部系统', node_id=node_id, field='skill_id')
            unknown = sorted(set(mapping) - declared) if declared else []
            if unknown:
                validator.fail("workflow_skill_input_invalid", f"unknown child inputs: {', '.join(unknown)}", node_id=node_id, field="input_mapping")
            missing = sorted(required - set(mapping))
            if missing:
                validator.fail("workflow_skill_input_invalid", f"missing required child inputs: {', '.join(missing)}", node_id=node_id, field="input_mapping")
            for key, actual in sorted(mapping.items()):
                expected = child_types.get(key)
                if key in encodings:
                    if expected != TYPE_TEXT:
                        validator.fail("workflow_skill_input_invalid", "JSON text requires a declared text input", node_id=node_id, field=f"input_encoding.{key}")
                    continue
                if expected is None or actual == TYPE_UNKNOWN:
                    # The child never declared a usable type for this input, so
                    # there is no contract to check; the runtime still validates.
                    continue
                # Enum values are already text. Boolean form selects also accept
                # JSON booleans, which the executor renders as true/false.
                if expected == TYPE_TEXT and (actual == TYPE_ENUM or (
                    actual == TYPE_BOOLEAN and _child_boolean_select(resolved.get("input_schema"), key)
                )):
                    continue
                if not _types_compatible(actual, expected):
                    validator.fail(
                        "workflow_skill_input_invalid",
                        f"input {key} expects {expected} but the selected value is {actual}",
                        node_id=node_id,
                        field=f"input_mapping.{key}",
                    )
            validator.manifest_skills[node_id] = {
                key: resolved[key]
                for key in (
                    "skill_id", "skill_version_id", "version_label",
                    "runtime_mode", "external_write_capable", "content_hash", "published_at_freeze", "document_section_child",
                )
                if key in resolved
            }
            if 'workspace_step' in resolved:
                validator.manifest_skills[node_id].update(workspace_step=resolved['workspace_step'],
                                                         reference_scope_hash=resolved['reference_scope_hash'],
                                                         external_bindings=resolved['external_bindings'])
    return _static_outputs(spec)


# How an existing Skill's form-level input type maps onto the V2 type system.
# Anything absent from this table is treated as "the child declared no usable
# contract", not as "any type is fine by definition".
_CHILD_INPUT_TYPE_MAP = {
    "text": TYPE_TEXT,
    "textarea": TYPE_TEXT,
    "string": TYPE_TEXT,
    "select": TYPE_TEXT,
    "enum": TYPE_TEXT,
    "number": TYPE_NUMBER,
    "integer": TYPE_NUMBER,
    "boolean": TYPE_BOOLEAN,
    "checkbox": TYPE_BOOLEAN,
    "file": TYPE_FILE,
    "encounter": TYPE_ENCOUNTER,
    "list<encounter>": list_of(TYPE_ENCOUNTER),
}


def skill_input_encodings(config: dict, mapping: dict) -> dict[str, str]:
    """Optional, bounded transport declarations; absence preserves old graphs."""
    if "input_encoding" not in config:
        return {}
    raw = config["input_encoding"]
    if (not isinstance(raw, dict) or len(raw) > 30
            or any(key not in mapping or value != "json_text" for key, value in raw.items())):
        raise ValueError("workflow_skill_input_invalid")
    return raw


def json_text_source_type_allowed(actual: str) -> bool:
    return actual in {TYPE_OBJECT, TYPE_UNKNOWN, *(
        list_of(t) for t in (TYPE_TEXT, TYPE_NUMBER, TYPE_BOOLEAN, TYPE_ENUM, TYPE_OBJECT)
    )}


def workflow_v2_child_input_fields(raw: Any) -> list[dict[str, Any]]:
    """Form metadata with original types; no inferred contract for unknown forms."""
    declared, required, types = _child_schema_fields(raw)
    schema = raw if isinstance(raw, dict) else {}
    fields = schema.get("fields") if isinstance(schema.get("fields"), list) else []
    metadata = {str(f.get("key") or f.get("name") or "").strip(): f
                for f in fields if isinstance(f, dict)}
    return [{"key": key, "label": str(metadata[key].get("label") or key),
             "required": key in required, "type": types.get(key),
             "raw_type": metadata[key].get("type")} for key in sorted(declared)]


def _child_boolean_select(raw: Any, key: str) -> bool:
    fields = raw.get("fields") if isinstance(raw, dict) else None
    for field in fields if isinstance(fields, list) else []:
        if (not isinstance(field, dict) or (field.get("key") or field.get("name")) != key
                or field.get("type") not in ("select", "enum")):
            continue
        options = field.get("options")
        values = [o.get("value") if isinstance(o, dict) else o for o in options] if isinstance(options, list) else []
        return len(values) == 2 and "true" in values and "false" in values
    return False


def _child_schema_fields(raw: Any) -> tuple[set[str], set[str], dict[str, str]]:
    schema = raw if isinstance(raw, dict) else {}
    fields = schema.get("fields") if isinstance(schema.get("fields"), list) else []
    declared: set[str] = set()
    required: set[str] = set()
    types: dict[str, str] = {}
    for item in fields:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or item.get("name") or "").strip()
        if not key:
            continue
        declared.add(key)
        if item.get("required"):
            required.add(key)
        mapped = _CHILD_INPUT_TYPE_MAP.get(str(item.get("type") or "").strip().lower())
        if mapped is not None:
            types[key] = mapped
    return declared, required, types


def _v_condition(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    left_type = validator.value_ref_type(config.get("left_ref"), scope=scope, owner_node_id=node_id, field="left_ref")
    cases = config.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 10:
        validator.fail("workflow_condition_invalid", "条件判断 requires 1-10 ordered cases", node_id=node_id, field="cases")
        cases = []
    seen: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) - {"case_id", "label", "operator", "right"}:
            validator.fail("workflow_condition_invalid", "case contains unsupported fields", node_id=node_id, field="cases")
            continue
        case_id = str(case.get("case_id") or "")
        if not _KEY_RE.fullmatch(case_id) or case_id in seen:
            validator.fail("workflow_condition_invalid", f"invalid or duplicate case id: {case_id or '<empty>'}", node_id=node_id, field="cases")
            continue
        seen.add(case_id)
        if not isinstance(case.get("label"), str) or not case.get("label"):
            validator.fail("workflow_condition_invalid", "每个分支需要一个业务名称", node_id=node_id, field="cases")
        operator = case.get("operator")
        if operator not in _CONDITION_OPERATORS:
            validator.fail("workflow_condition_invalid", f"unsupported operator: {operator!r}", node_id=node_id, field="cases")
            continue
        right = case.get("right")
        if operator in _CONDITION_UNARY:
            if "right" in case:
                validator.fail("workflow_condition_invalid", f"the {operator} case takes no value", node_id=node_id, field="cases")
            continue
        if "right" not in case:
            validator.fail("workflow_condition_invalid", f"the {operator} case requires a value", node_id=node_id, field="cases")
            continue
        if not _is_literal(right):
            validator.fail("workflow_condition_invalid", "case values must be literals", node_id=node_id, field="cases")
            continue
        _check_condition_types(validator, operator, left_type, right, node_id=node_id)
    if not isinstance(config.get("else_label"), str) or not config.get("else_label"):
        validator.fail("workflow_condition_invalid", "其他情况需要一个业务名称", node_id=node_id, field="else_label")
    return _static_outputs(spec)


def _check_condition_types(validator: _Validator, operator: str, left_type: str, right: Any, *, node_id: str) -> None:
    if left_type == TYPE_UNKNOWN:
        return
    if operator in _NUMERIC_OPERATORS:
        if left_type != TYPE_NUMBER or not _is_number(right):
            validator.fail("workflow_condition_type_mismatch", f"{operator} only compares numbers", node_id=node_id, field="cases")
        return
    if operator == "contains":
        if left_type != TYPE_TEXT and not is_list_type(left_type):
            validator.fail("workflow_condition_type_mismatch", "contains only applies to text or lists", node_id=node_id, field="cases")
        return
    literal_type = _literal_type(right)
    if left_type in {TYPE_TEXT, TYPE_ENUM} and literal_type == TYPE_TEXT:
        return
    if left_type != literal_type:
        validator.fail(
            "workflow_condition_type_mismatch",
            f"cannot compare {left_type} with {literal_type}",
            node_id=node_id,
            field="cases",
        )


def _literal_type(value: Any) -> str:
    if isinstance(value, bool):
        return TYPE_BOOLEAN
    if isinstance(value, (int, float)):
        return TYPE_NUMBER
    if isinstance(value, str):
        return TYPE_TEXT
    return TYPE_UNKNOWN


def _v_merge(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    mode = config.get("mode")
    if mode not in {"first_active", "wait_all"}:
        validator.fail("workflow_merge_invalid", f"unsupported merge mode: {mode!r}", node_id=node_id, field="mode")
        mode = None
    inputs = config.get("inputs")
    if not isinstance(inputs, list) or not 2 <= len(inputs) <= 10:
        validator.fail("workflow_merge_invalid", "汇总分支 requires 2-10 inputs", node_id=node_id, field="inputs")
        return {}
    keys: list[str] = []
    types: list[str] = []
    for item in inputs:
        if not isinstance(item, dict) or set(item) != {"key", "value_ref"}:
            validator.fail("workflow_merge_invalid", "merge input must declare key and value_ref", node_id=node_id, field="inputs")
            continue
        key = str(item.get("key") or "")
        if not _KEY_RE.fullmatch(key) or key in keys:
            validator.fail("workflow_merge_invalid", f"invalid or duplicate merge key: {key or '<empty>'}", node_id=node_id, field="inputs")
            continue
        keys.append(key)
        types.append(validator.value_ref_type(item.get("value_ref"), scope=scope, owner_node_id=node_id, field=f"inputs.{key}"))
    if mode == "first_active":
        unified = TYPE_UNKNOWN
        for item_type in types:
            merged = _unify_types(unified, item_type)
            if merged is None:
                validator.fail("workflow_merge_invalid", "所有分支必须返回同一种类型", node_id=node_id, field="inputs")
                unified = TYPE_UNKNOWN
                break
            unified = merged
        return {
            "selected_key": OutputField("selected_key", TYPE_TEXT),
            "value": OutputField("value", unified),
        }
    if mode == "wait_all":
        return {"values": OutputField("values", TYPE_OBJECT)}
    return {}


def _v_iteration(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    if scope.iteration_item_type is not None:
        validator.fail("workflow_iteration_body_invalid", "逐项处理 cannot be nested", node_id=node_id)
        return {}
    items_type = validator.value_ref_type(config.get("items_ref"), scope=scope, owner_node_id=node_id, field="items_ref")
    if not _types_compatible(items_type, "list<*>"):
        validator.fail("workflow_iteration_input_invalid", f"逐项处理 requires a list, got {items_type}", node_id=node_id, field="items_ref")
    concurrency = config.get("max_concurrency")
    limit = MAX_ITERATION_CONCURRENCY
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= limit:
        validator.fail(
            "workflow_iteration_body_invalid",
            f"max_concurrency must be 1-{limit}",
            node_id=node_id,
            field="max_concurrency",
        )

    if items_type == 'list<encounter>' and concurrency != 1:
        validator.fail('workflow_iteration_body_invalid', 'encounter batches must be serial',
                       node_id=node_id, field='max_concurrency')

    body = config.get("body")
    if not isinstance(body, dict) or set(body) != {"nodes", "edges", "output_ref"}:
        validator.fail("workflow_iteration_body_invalid", "body must declare nodes, edges and output_ref", node_id=node_id, field="body")
        return {}
    body_nodes = body.get("nodes")
    if not isinstance(body_nodes, list) or not 1 <= len(body_nodes) <= MAX_ITERATION_BODY_NODES:
        validator.fail(
            "workflow_iteration_body_invalid",
            f"body requires 1-{MAX_ITERATION_BODY_NODES} steps",
            node_id=node_id,
            field="body.nodes",
        )
        return {}

    allowed = frozenset(NODE_SPECS) - ITERATION_FORBIDDEN_TYPES
    body_map = validator.parse_nodes(body_nodes, scope_label=f"body of {node_id}", allow_types=allowed)
    incoming, outgoing = validator.parse_edges(body.get("edges"), body_map, scope_label=f"body of {node_id}")
    topo = validator.check_topology(
        body_map,
        incoming,
        outgoing,
        scope_label=f"body of {node_id}",
        require_start_output=False,
    )
    upstream = validator.upstream_map(topo, incoming)
    roots = {child_id for child_id in body_map if not incoming.get(child_id)}
    element = element_type_of(items_type) if is_list_type(items_type) else TYPE_UNKNOWN
    body_scope = _Scope(
        name=f"iteration:{node_id}",
        node_map=body_map,
        outputs={},
        upstream=upstream,
        parent=scope,
        iteration_item_type=element,
        iteration_roots=roots,
    )
    validator.node_execution_estimate += len(body_map) * (60 if getattr(validator, "table_profile", False) else MAX_ITERATION_ITEMS)
    for child_id in topo:
        child = body_map[child_id]
        child_spec = get_node_spec(child.get("type"))
        if child_spec is None:
            continue
        body_scope.outputs[child_id] = _validate_node(validator, node=child, spec=child_spec, scope=body_scope)

    output_ref = body.get("output_ref")
    result_type = TYPE_UNKNOWN
    owner_id = ""
    if isinstance(output_ref, dict) and output_ref.get("scope") == "node":
        owner_id = str(output_ref.get("node_id") or "")
        if owner_id not in body_map:
            validator.fail("workflow_iteration_body_invalid", "output_ref must point at a body step", node_id=node_id, field="body.output_ref")
        else:
            output = body_scope.outputs.get(owner_id, {}).get(str(output_ref.get("output_key") or ""))
            if output is None:
                validator.fail("workflow_iteration_body_invalid", "output_ref points at an unknown output", node_id=node_id, field="body.output_ref")
            else:
                result_type = validator._walk_path(
                    output_ref.get("path"), output.type, owner_node_id=node_id, field="body.output_ref",
                )
    else:
        validator.fail("workflow_iteration_body_invalid", "body requires a node output_ref", node_id=node_id, field="body.output_ref")

    if owner_id in body_map and len(topo) == len(body_map):
        productive = _reach(owner_id, incoming, "source")
        dead = sorted(set(body_map) - productive)
        if dead:
            validator.fail(
                "workflow_iteration_body_invalid",
                f"body steps do not reach the result step: {', '.join(dead)}",
                node_id=node_id,
                field="body",
            )
    return {
        "items": OutputField("items", list_of(result_type) if result_type != TYPE_UNKNOWN else TYPE_UNKNOWN),
        "item_statuses": OutputField("item_statuses", list_of(TYPE_OBJECT)),
        "count": OutputField("count", TYPE_NUMBER),
    }


def _v_external_action(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    connection_id = config.get("connection_id")
    operation_id = config.get("operation_id")
    effect = config.get("effect")
    if not isinstance(connection_id, str) or not connection_id.strip():
        validator.fail(CODE_NODE_INVALID, "选择一个外部系统", node_id=node_id, field="connection_id")
    if not isinstance(operation_id, str) or not operation_id.strip():
        validator.fail(CODE_NODE_INVALID, "选择一个外部操作", node_id=node_id, field="operation_id")
    if effect not in {SIDE_EFFECT_READ, SIDE_EFFECT_WRITE}:
        validator.fail(CODE_NODE_INVALID, f"unsupported effect: {effect!r}", node_id=node_id, field="effect")
    mapping = validator.value_ref_map(
        config.get("input_mapping"), scope=scope, node_id=node_id, field="input_mapping", min_items=0, max_items=30,
    )
    if isinstance(connection_id, str) and isinstance(operation_id, str) and validator.resolver is not None:
        try:
            resolved = validator.resolver.resolve_external_operation(
                node_id=node_id,
                connection_id=connection_id.strip(),
                operation_id=operation_id.strip(),
                effect=str(effect or ""),
            )
        except DependencyUnavailable as exc:
            validator.fail(CODE_DEPENDENCY_UNRESOLVED, f"{exc.code}: {exc.message}", node_id=node_id, field="operation_id")
        else:
            validator.manifest_external[node_id] = resolved
            _check_operation_request_fields(
                validator,
                mapping,
                snapshot=resolved.get("contract_snapshot"),
                node_id=node_id,
            )
    return _static_outputs(spec)


# The declared request-field types of a managed operation, in V2 terms.
_REQUEST_FIELD_TYPE_MAP = {
    "text": TYPE_TEXT,
    "number": TYPE_NUMBER,
    "boolean": TYPE_BOOLEAN,
    "object": TYPE_OBJECT,
    "list": "list<*>",
}


def _check_operation_request_fields(
    validator: _Validator,
    mapping: dict[str, str],
    *,
    snapshot: Any,
    node_id: str,
) -> None:
    """The graph, not the network call, is where a bad field mapping is caught.

    The frozen node contract requires the mapping to match the operation's
    request fields exactly.  Leaving it to the shared executor would mean an
    author could publish a workflow whose external step can only ever fail.
    """

    request_fields = (snapshot or {}).get("request_fields") if isinstance(snapshot, dict) else None
    if not isinstance(request_fields, list):
        return
    declared: dict[str, dict[str, Any]] = {
        str(item.get("field_key") or ""): item
        for item in request_fields
        if isinstance(item, dict) and item.get("field_key")
    }
    unknown = sorted(set(mapping) - set(declared))
    if unknown:
        validator.fail(
            CODE_NODE_INVALID,
            f"unknown operation fields: {', '.join(unknown)}",
            node_id=node_id,
            field="input_mapping",
        )
    missing = sorted(
        key for key, item in declared.items()
        if item.get("required") and key not in mapping
    )
    if missing:
        validator.fail(
            CODE_NODE_INVALID,
            f"missing required operation fields: {', '.join(missing)}",
            node_id=node_id,
            field="input_mapping",
        )
    for key, actual in sorted(mapping.items()):
        spec_item = declared.get(key)
        if spec_item is None or actual == TYPE_UNKNOWN:
            continue
        expected = _REQUEST_FIELD_TYPE_MAP.get(str(spec_item.get("type") or "").strip().lower())
        if expected is None:
            continue
        if not _types_compatible(actual, expected):
            validator.fail(
                CODE_TYPE_MISMATCH,
                f"operation field {key} expects {expected} but the selected value is {actual}",
                node_id=node_id,
                field=f"input_mapping.{key}",
            )


def _v_output(validator, node, spec, config, scope) -> dict[str, OutputField]:
    node_id = str(node.get("id"))
    fields = config.get("fields")
    if not isinstance(fields, list) or not 1 <= len(fields) <= 20:
        validator.fail("workflow_output_missing", "输出 requires 1-20 fields", node_id=node_id, field="fields")
        return {}
    keys: set[str] = set()
    primary = 0
    for item in fields:
        if not isinstance(item, dict) or set(item) != {"key", "label", "value_ref", "primary", "nullable"}:
            validator.fail("workflow_output_type_invalid", "output field contains unsupported fields", node_id=node_id, field="fields")
            continue
        key = str(item.get("key") or "")
        if not _KEY_RE.fullmatch(key) or key in keys:
            validator.fail("workflow_output_type_invalid", f"invalid or duplicate output key: {key or '<empty>'}", node_id=node_id, field="fields")
            continue
        keys.add(key)
        if not isinstance(item.get("label"), str) or not item.get("label"):
            validator.fail("workflow_output_type_invalid", "每个返回字段需要一个业务名称", node_id=node_id, field="fields")
        if not isinstance(item.get("primary"), bool) or not isinstance(item.get("nullable"), bool):
            validator.fail("workflow_output_type_invalid", "primary and nullable must be booleans", node_id=node_id, field="fields")
        if item.get("primary") is True:
            primary += 1
        validator.value_ref_type(item.get("value_ref"), scope=scope, owner_node_id=node_id, field=f"fields.{key}")
    if primary != 1:
        validator.fail("workflow_output_missing", "恰好一个字段需要设为主要展示结果", node_id=node_id, field="fields")
    return {}


def _v_table_prepare(validator, node, spec, config, scope):
    for key, expected in (("file_ref", TYPE_FILE), ("mapping_ref", TYPE_TEXT)):
        actual = validator.value_ref_type(config.get(key), scope=scope, owner_node_id=node['id'], field=key)
        validator.expect_type(actual, expected, node_id=node['id'], field=key)
    return _static_outputs(spec)


def _v_table_review_result(validator, node, spec, config, scope):
    for key in ("prescription_ref", "result_ref"):
        actual = validator.value_ref_type(config.get(key), scope=scope, owner_node_id=node['id'], field=key)
        expected = TYPE_TEXT if key == 'result_ref' and config.get('review_mode') == 'call_skill' else TYPE_OBJECT
        validator.expect_type(actual, expected, node_id=node['id'], field=key)
    if config.get('review_mode') == 'call_skill':
        from app.services.user_table_review import validate_result_format
        try:
            validate_result_format(config.get('result_format'))
        except ValueError:
            validator.fail(CODE_NODE_INVALID, '请选择结论标题和结论词表', node_id=node['id'], field='result_format')
    return _static_outputs(spec)


def _v_document_prepare(validator, node, spec, config, scope):
    return _static_outputs(spec)


def _v_document_merge(validator, node, spec, config, scope):
    actual=validator.value_ref_type(config.get('items_ref'),scope=scope,owner_node_id=node['id'],field='items_ref')
    validator.expect_type(actual,'list<object>',node_id=node['id'],field='items_ref')
    return _static_outputs(spec)


_NODE_VALIDATORS = {
    'document_prepare': _v_document_prepare, 'document_merge': _v_document_merge,
    "table_prepare": _v_table_prepare, "table_review_result": _v_table_review_result,
    "start_input": _v_start_input,
    "document_extract": _v_document_extract,
    "grounded_structure_extract": _v_grounded_structure_extract,
    "knowledge_retrieval": _v_knowledge_retrieval,
    "llm": _v_llm,
    "template_transform": _v_template_transform,
    "list_operator": _v_list_operator,
    "skill": _v_skill,
    "condition": _v_condition,
    "merge": _v_merge,
    "iteration": _v_iteration,
    "external_action": _v_external_action,
    "output": _v_output,
}
if set(_NODE_VALIDATORS) != set(NODE_SPECS):  # pragma: no cover - import-time guard
    raise RuntimeError("general_workflow_v2 registry and validator dispatch drifted")


# -- hashes ----------------------------------------------------------------
def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sorted_graph(nodes: list[Any], edges: list[Any]) -> tuple[list[Any], list[Any]]:
    safe_nodes = sorted(
        (node for node in nodes if isinstance(node, dict)),
        key=lambda item: str(item.get("id") or ""),
    )
    safe_edges = sorted(
        (edge for edge in edges if isinstance(edge, dict)),
        key=lambda item: str(item.get("id") or ""),
    )
    return safe_nodes, safe_edges


def _execution_node(node: dict[str, Any]) -> dict[str, Any]:
    """Strip display-only state from one node (recursively for bodies).

    schema_version=1 has exactly one display-only node field: ``position``.
    Collapsed/expanded canvas state is not part of the persisted definition, so
    it cannot drift into the execution hash.
    """
    stripped = {key: deepcopy(value) for key, value in node.items() if key != "position"}
    config = stripped.get("config")
    if stripped.get("type") == "iteration" and isinstance(config, dict):
        body = config.get("body")
        if isinstance(body, dict) and isinstance(body.get("nodes"), list):
            body_nodes, body_edges = _sorted_graph(body["nodes"], body.get("edges") or [])
            body["nodes"] = [_execution_node(child) for child in body_nodes]
            body["edges"] = body_edges
    return stripped


def compute_draft_etag_hash(definition: dict[str, Any]) -> str:
    """Hash of the full editable draft, including canvas position."""
    workflow = normalize_workflow_v2_definition(definition)
    nodes, edges = _sorted_graph(workflow.get("nodes") or [], workflow.get("edges") or [])
    return _digest({
        "format": workflow.get("format"),
        "schema_version": workflow.get("schema_version"),
        "nodes": nodes,
        "edges": edges,
        "frozen_dependencies": workflow.get("frozen_dependencies"),
    })


def compute_execution_definition_hash(definition: dict[str, Any]) -> str:
    """Hash of the semantics that can change a run result.

    Excludes canvas position and frozen dependencies; moving a node never
    invalidates an existing test proof, changing a connection or a config does.
    """
    workflow = normalize_workflow_v2_definition(definition)
    nodes, edges = _sorted_graph(workflow.get("nodes") or [], workflow.get("edges") or [])
    return _digest({
        "format": workflow.get("format"),
        "schema_version": workflow.get("schema_version"),
        "nodes": [_execution_node(node) for node in nodes],
        "edges": edges,
    })


def compute_input_schema_hash(definition: dict[str, Any]) -> str:
    workflow = normalize_workflow_v2_definition(definition)
    for node in workflow.get("nodes") or []:
        if isinstance(node, dict) and node.get("type") == "start_input":
            config = node.get("config") if isinstance(node.get("config"), dict) else {}
            fields = [
                {
                    "key": str(item.get("key") or ""),
                    "type": str(item.get("type") or ""),
                    "required": bool(item.get("required")),
                    "options": list(item.get("options") or []) if item.get("type") == TYPE_ENUM else [],
                }
                for item in (config.get("fields") or [])
                if isinstance(item, dict)
            ]
            return _digest(sorted(fields, key=lambda item: item["key"]))
    return _digest([])


def compute_dependency_manifest_hash(manifest: Any) -> str:
    return _digest(manifest if isinstance(manifest, dict) else {})


def workflow_v2_hashes(definition: dict[str, Any]) -> dict[str, str]:
    workflow = normalize_workflow_v2_definition(definition)
    return {
        "draft_etag_hash": compute_draft_etag_hash(workflow),
        "execution_definition_hash": compute_execution_definition_hash(workflow),
        "input_schema_hash": compute_input_schema_hash(workflow),
        "dependency_manifest_hash": compute_dependency_manifest_hash(workflow.get("frozen_dependencies")),
    }


# -- Version autosave CAS --------------------------------------------------
def autosave_workflow_v2_draft(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    workflow_definition: dict[str, Any],
    expected_draft_etag_hash: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """Compare-and-swap autosave on the existing Skill Version row.

    No new table and no second lifecycle API: the unpublished
    ``skill_versions.compiled_dsl_json`` stays the only draft owner.  The row
    is locked, the stored ETag recomputed and only an exact match is written;
    a mismatch raises :class:`WorkflowV2Conflict` with the current definition.
    """
    require_workflow_v2_enabled()
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_id, sv.is_published, sv.compiled_dsl_json, sv.authoring_meta_json, sv.runtime_mode,
               s.owner_user_id, s.updated_by, s.visibility_scope
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        FOR UPDATE
        """,
        (skill_id, version_id),
    )
    if not row:
        raise WorkflowV2Error("version_not_found", "workflow version not found")
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise WorkflowV2Error("resource_access_denied", "only the owner may edit this draft")
    from app.services.managed_workflow import reject_independent_edit
    try:
        reject_independent_edit(row)
    except ValueError as exc:
        raise WorkflowV2Error('workspace_workflow_edit_in_workspace', '请在创建助手中修改此流程') from exc
    if int(row.get("is_published") or 0) == 1:
        raise WorkflowV2Error("version_immutable", "published versions cannot be edited")

    stored = loads_json(row.get("compiled_dsl_json"), {}) or {}
    if not is_workflow_v2_definition(stored):
        raise WorkflowV2Error(WORKFLOW_FORMAT_UNSUPPORTED, "version does not hold a general_workflow_v2 draft")
    current_hash = compute_draft_etag_hash(stored)
    if str(expected_draft_etag_hash or "") != current_hash:
        raise WorkflowV2Conflict(
            current_definition=normalize_workflow_v2_definition(stored),
            current_draft_etag_hash=current_hash,
        )

    status, issues, normalized = validate_general_workflow_v2_definition(
        conn,
        parent_skill={"skill_id": skill_id},
        workflow_definition=workflow_definition,
        user_id=user_id,
        is_admin=is_admin,
        for_authoring=True,
    )
    if any(i.code == 'workflow_legacy_node_read_only' for i in issues):
        raise WorkflowV2Error('workflow_legacy_node_read_only', '旧节点仅供存量流程运行；请组合普通 skill。')
    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = %s,
            validation_result = %s,
            validation_messages_json = %s
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (dumps_json(normalized), status, dumps_json(issues_as_dicts(issues)), skill_id, version_id),
    )
    hashes = workflow_v2_hashes(normalized)
    return {
        "skill_id": skill_id,
        "version_id": version_id,
        "validation_result": status,
        "validation_messages": issues_as_dicts(issues),
        **hashes,
    }


# -- member-safe catalog ---------------------------------------------------
def build_workflow_v2_catalog(conn=None, *, user_id=None, role='member') -> dict[str, Any]:
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    catalog = build_runtime_capability_catalog(conn, user_id=user_id, role=role)
    return {**catalog['workflow_contract'], 'nodes': catalog['nodes'], 'catalog_revision': catalog['catalog_revision']}


# -- helpers used by the format dispatchers --------------------------------
def compile_workflow_v2_for_version(
    conn: Any,
    *,
    parent_skill: dict[str, Any],
    workflow_definition: dict[str, Any],
    user_id: str,
    is_admin: bool,
    freeze_dependencies: bool,
    ensure_bindings: bool | None = None,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Validate + (optionally) freeze, in the shape skill_service persists."""
    require_workflow_v2_enabled()
    status, issues, normalized = validate_general_workflow_v2_definition(
        conn,
        parent_skill=parent_skill,
        workflow_definition=workflow_definition,
        user_id=user_id,
        is_admin=is_admin,
        freeze_dependencies=freeze_dependencies,
        ensure_bindings=ensure_bindings,
        for_authoring=True,
    )
    return status, issues_as_dicts(issues), normalized


# -- authoring-safe projections -------------------------------------------
# Everything below is a *read-only* projection for the natural-language
# authoring host.  None of it changes node or runtime semantics; it exists so
# the authoring layer never keeps a second copy of the node contract, the child
# capability rules or the M3 product boundary.

WORKFLOW_V2_SKILL_NOT_CALLABLE_EXTERNAL_WRITE = "external_write"


def build_workflow_v2_skill_catalog(
    conn: Any, *, user_id: str, is_admin: bool, limit: int | None = None
) -> list[dict[str, Any]]:
    """Capabilities a V2 ``skill`` step may offer, as business facts only.

    Resolved through the very same :class:`DbDependencyResolver` the compiler
    and the runtime use, so a capability that would not freeze never appears as
    callable.  A capability whose exact published Version can write to an
    external system is listed but marked *not callable*: M3 refuses it at run
    time, and the author needs to be told to use an 外部操作 step instead of
    discovering a guaranteed-failing graph later.
    """

    rows = fetch_all(
        conn,
        """
        SELECT DISTINCT s.skill_id, s.skill_name, sv.skill_version_id, sv.input_schema_json
          FROM skills s
          JOIN skill_versions sv ON sv.skill_id = s.skill_id
         WHERE s.status = 'published'
           AND sv.is_published = 1
           AND s.execution_profile = 'general_flexible'
           AND COALESCE(sv.runtime_mode, 'default') <> 'workflow'
         ORDER BY s.skill_name, s.skill_id, sv.skill_version_id
        """,
    )
    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin)
    catalog: list[dict[str, Any]] = []
    for row in rows:
        skill_id = str(row.get("skill_id") or "")
        if not skill_id:
            continue
        try:
            # Encounter child resolution requires the published exact pin even
            # when merely listing inventory. Never fall back to an unpinned call.
            from app.services.patient_record_publish_service import has_encounter_input
            pin = {"skill_version_id": row["skill_version_id"]} if has_encounter_input(row) else {}
            resolved = resolver.resolve_skill(node_id="catalog", skill_id=skill_id, **pin)
        except (DependencyUnavailable, ValueError, OSError):
            # Not accessible / not runnable for this caller: it is simply not
            # part of the catalog, with no reason leaked.
            continue
        entry: dict[str, Any] = {
            "skill_id": skill_id,
            "version_id": resolved.get("skill_version_id"),
            "version_label": resolved.get("version_label"),
            "display_name": str(row.get("skill_name") or ""),
            "callable": True,
            "input_fields": workflow_v2_child_input_fields(resolved.get("input_schema")),
        }
        if resolved.get("external_write_capable"):
            entry["callable"] = False
            entry["not_callable_reason"] = WORKFLOW_V2_SKILL_NOT_CALLABLE_EXTERNAL_WRITE
        catalog.append(entry)
        if limit is not None and len(catalog) >= limit:
            break
    return catalog


def workflow_v2_collection_readiness(
    conn: Any, *, collection_id: str, user_id: str, is_admin: bool
) -> dict[str, Any]:
    """Readiness of one library folder, judged by the resolver that freezes it.

    A knowledge *collection* is an existing 资料库 folder; there is no Workflow
    knowledge store and no second retriever.  This is a read-only probe of the
    very same expansion :meth:`DbDependencyResolver.resolve_knowledge_scope`
    performs at freeze time, so the selector cannot advertise a scope that Apply
    would then refuse.  It never writes a binding and never leaks a doc id.
    """

    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin)
    try:
        documents = resolver._readable_collection_documents(str(collection_id))
    except DependencyUnavailable as exc:
        return {"ready": False, "reason_code": exc.code, "document_count": 0}
    return {"ready": True, "reason_code": None, "document_count": len(documents)}


def workflow_v2_write_capable_skill_ids(conn: Any, *, skill_ids: list[str], user_id: str, is_admin: bool) -> set[str]:
    """Which of these capabilities M3 refuses to run as a Workflow step."""

    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin)
    blocked: set[str] = set()
    for skill_id in skill_ids:
        try:
            resolved = resolver.resolve_skill(node_id="check", skill_id=str(skill_id))
        except DependencyUnavailable:
            continue
        if resolved.get("external_write_capable"):
            blocked.add(str(skill_id))
    return blocked


def workflow_v2_runtime_unavailable() -> WorkflowV2Error:
    """The stable code for a V2 run that cannot be executed in this build."""
    return WorkflowV2Error(
        WORKFLOW_V2_RUNTIME_UNAVAILABLE,
        "general_workflow_v2 runs are not available in this build",
    )


# -- external operation resolution (single owner) --------------------------
def resolve_external_operation(
    conn: Any,
    *,
    node_id: str,
    connection_id: str,
    operation_id: str,
    effect: str,
    user_id: str = "",
    is_admin: bool = False,
) -> dict[str, Any]:
    """The one resolver an ``external_action`` node may use.

    Both the compiler (freezing the contract snapshot) and the runtime (just
    before sending) go through this function, so a Workflow can never reach a
    connection the information centre has not configured, disabled, or whose
    contract has drifted.
    """

    return DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin).resolve_external_operation(
        node_id=node_id,
        connection_id=connection_id,
        operation_id=operation_id,
        effect=effect,
    )


# -- run preparation and proof --------------------------------------------
# The only scope a full-graph run may claim.  Target-scoped node tests are not
# implemented in M3, and when they arrive they must write a different value —
# the publish gate requires this one rather than relying on the accident that
# no node-test caller exists yet.
TEST_SCOPE_FULL_WORKFLOW = "full_workflow"
#: 只测试所选步骤 — the minimal prerequisite closure of one step. Never
#: publishable: the publish gate matches on ``full_workflow`` only.
TEST_SCOPE_SELECTED_STEP = "selected_step"
#: 修复后从这里继续 — a *new* run that reuses a previous run's upstream values.
#: Also never publishable, for the same reason.
TEST_SCOPE_RESUME = "resume_from"

WORKFLOW_V2_TEST_SCOPES = frozenset(
    {TEST_SCOPE_FULL_WORKFLOW, TEST_SCOPE_SELECTED_STEP, TEST_SCOPE_RESUME}
)


@dataclass
class WorkflowV2TestScopePlan:
    """What scope the coordinator will actually execute."""

    test_scope: str = TEST_SCOPE_FULL_WORKFLOW
    target_node_id: str = ""
    #: ``node_id -> {"outputs": {...}, "active_ports": [...], "source": ...}``
    seeded: dict[str, Any] = field(default_factory=dict)
    #: 只测试所选步骤 prunes to the target's closure and ends there. 从这里继续
    #: seeds the reused interval but still has to reach 输出, because it is a
    #: real continuation of the flow, not a single-step probe.
    stop_at_target: bool = False


def _value_matches_type(value: Any, declared: str) -> bool:
    """The same type discipline the graph uses — no implicit conversion."""

    if declared in (TYPE_UNKNOWN, ""):
        return True
    if declared in (TYPE_ENCOUNTER, "list<encounter>"):
        from app.services.workflow_v2_encounter_input import encounter_value, encounter_list
        try:
            (encounter_list if is_list_type(declared) else encounter_value)(value)
            return True
        except ValueError:
            return False
    if is_list_type(declared):
        if not isinstance(value, list):
            return False
        element = declared[len("list<"):-1]
        return all(_value_matches_type(item, element) for item in value)
    if declared == TYPE_NUMBER:
        return not isinstance(value, bool) and isinstance(value, (int, float))
    if declared == TYPE_BOOLEAN:
        return isinstance(value, bool)
    if declared == TYPE_OBJECT:
        return isinstance(value, dict)
    if declared in (TYPE_TEXT, TYPE_ENUM, TYPE_FILE, "artifact"):
        return isinstance(value, str)
    return True


def resolve_workflow_v2_test_scope(
    definition: dict[str, Any],
    *,
    runtime_options: Any,
    run_purpose: Any,
    conn: Any = None,
    skill_id: str = "",
    version_id: str = "",
    user_id: str = "",
    is_admin: bool = False,
) -> WorkflowV2TestScopePlan:
    """Decide the scope of this run from host-owned facts.

    Only a saved-version ``studio_eval`` run may narrow its scope: a production
    run always executes the whole graph, whatever a caller writes into its
    options — and its narrowing options are ignored in silence, because a
    production caller never asked to narrow anything.

    Inside ``studio_eval`` the two narrowing scopes are handled very
    differently, because they make very different claims:

    * 只测试所选步骤 (``selected_step``) may take *simulated* upstream values from
      the caller. They are checked against the very output types the graph
      validator derived, and an unusable one is a refusal rather than a
      silently widened run: a graph whose downstream steps write to an external
      system must never execute more than the user asked for.
    * 修复后从这里继续 (``resume_from``) takes **nothing** executable from the
      caller. It submits only the failed run's id and the step to continue from;
      the reused values are re-derived here from the persisted original Run, the
      exact same Version and the current hashes, under the same owner scope.
      A forged or tampered seed therefore cannot influence a continuation.

    Every refusal is a stable code, never a wider run.
    """

    from app.services.managed_external_operation_executor import STUDIO_EVAL_RUN_PURPOSE

    plan = WorkflowV2TestScopePlan()
    if str(run_purpose or "") != STUDIO_EVAL_RUN_PURPOSE:
        return plan
    payload = runtime_options if isinstance(runtime_options, dict) else {}
    nested = payload.get("skill_run_context")
    if "workflow_v2_test_scope" not in payload and isinstance(nested, dict):
        payload = nested
    requested = str(payload.get("workflow_v2_test_scope") or "").strip()
    if not requested:
        return plan
    if requested == TEST_SCOPE_FULL_WORKFLOW:
        return plan
    if requested not in {TEST_SCOPE_SELECTED_STEP, TEST_SCOPE_RESUME}:
        raise WorkflowV2ScopeRefused(
            "workflow_test_scope_unknown", "无法识别这次测试的范围"
        )

    node_map = {
        str(node.get("id") or ""): node
        for node in (definition.get("nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    target = str(payload.get("workflow_v2_target_node_id") or "").strip()
    if not target:
        raise WorkflowV2ScopeRefused(
            "workflow_test_target_missing", "没有指定要测试的步骤"
        )
    if target not in node_map:
        raise WorkflowV2ScopeRefused(
            "workflow_test_target_unknown", "指定的步骤不在当前流程里"
        )

    if requested == TEST_SCOPE_RESUME:
        # 修复后从这里继续: the host re-reads the original Run. Nothing the
        # browser sent about the reused values is consulted at all.
        seeded = _resume_seeds_from_original_run(
            conn,
            payload=payload,
            skill_id=skill_id,
            version_id=version_id,
            node_id=target,
            user_id=user_id,
            is_admin=is_admin,
        )
        plan.test_scope = requested
        plan.target_node_id = target
        plan.stop_at_target = False
        plan.seeded = seeded
        return plan

    output_fields: dict[str, dict[str, OutputField]] = {}
    validate_general_workflow_v2_definition(
        workflow_definition=definition,
        collect_output_fields=output_fields,
    )

    seeded: dict[str, Any] = {}
    raw_seeds = payload.get("workflow_v2_seeded_outputs")
    if raw_seeds is not None and not isinstance(raw_seeds, dict):
        raise WorkflowV2ScopeRefused(
            "workflow_test_mock_invalid", "模拟的上游内容无法使用"
        )
    for node_id, seed in (raw_seeds or {}).items():
        key = str(node_id)
        if key not in node_map or key == target:
            raise WorkflowV2ScopeRefused(
                "workflow_test_mock_step_unknown", "模拟的步骤不在这次测试的范围里"
            )
        values = (seed or {}).get("outputs") if isinstance(seed, dict) else None
        if not isinstance(values, dict):
            raise WorkflowV2ScopeRefused(
                "workflow_test_mock_invalid", "模拟的上游内容无法使用"
            )
        declared = output_fields.get(key) or {}
        accepted: dict[str, Any] = {}
        for output_key, value in values.items():
            field_spec = declared.get(str(output_key))
            if field_spec is None:
                # An output this step does not declare cannot be simulated.
                raise WorkflowV2ScopeRefused(
                    "workflow_test_mock_output_unknown", "这一步不会产生填写的内容"
                )
            if value is None and not getattr(field_spec, "nullable", False):
                raise WorkflowV2ScopeRefused(
                    "workflow_test_mock_type_mismatch", "模拟的内容和这一步的结果类型不一致"
                )
            if value is not None and not _value_matches_type(value, field_spec.type):
                raise WorkflowV2ScopeRefused(
                    "workflow_test_mock_type_mismatch", "模拟的内容和这一步的结果类型不一致"
                )
            accepted[str(output_key)] = value
        if set(accepted) != set(declared):
            # Partial simulation would leave the step half-real, and half-real
            # is exactly the state a test must not silently run in.
            raise WorkflowV2ScopeRefused(
                "workflow_test_mock_incomplete", "这一步的结果需要全部填写才能模拟"
            )
        ports = seed.get("active_ports") if isinstance(seed, dict) else None
        seeded[key] = {
            "outputs": accepted,
            "active_ports": [str(item) for item in ports] if isinstance(ports, list) else ["default"],
            "source": "mock",
        }
    plan.test_scope = requested
    plan.target_node_id = target
    plan.stop_at_target = True
    plan.seeded = seeded
    return plan


def _resume_seeds_from_original_run(
    conn: Any,
    *,
    payload: dict[str, Any],
    skill_id: str,
    version_id: str,
    node_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """Re-derive 从这里继续 seeds from the persisted original Run.

    The single owner of "may this be continued, and with which values" is the
    same resume resolver the Studio read route uses. Calling it here means a
    continuation is decided by the original Run row, the exact Version and the
    current hashes — never by what came back through the browser.
    """

    from app.services.general_workflow_v2_studio_projection import (
        build_workflow_v2_resume_plan,
    )

    run_id = str(payload.get("workflow_v2_resume_run_id") or "").strip()
    if not run_id:
        raise WorkflowV2ScopeRefused(
            "workflow_resume_run_missing", "没有指定要继续的那次测试"
        )
    if conn is None or not skill_id or not version_id:
        raise WorkflowV2ScopeRefused(
            "workflow_resume_unavailable", "现在无法从上一次测试继续"
        )
    try:
        resume = build_workflow_v2_resume_plan(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            run_id=run_id,
            node_id=node_id,
            user_id=user_id,
            is_admin=is_admin,
            include_seeds=True,
        )
    except LookupError as exc:
        raise WorkflowV2ScopeRefused(
            "workflow_resume_run_not_found", "找不到要继续的那次测试"
        ) from exc
    except PermissionError as exc:
        raise WorkflowV2ScopeRefused(
            "resource_access_denied", "没有权限继续这次测试"
        ) from exc
    if not resume.get("can_resume"):
        raise WorkflowV2ScopeRefused(
            str(resume.get("blocking_code") or "workflow_resume_unavailable"),
            "无法从上一次测试继续",
        )
    seeds = resume.get("seeded_outputs")
    return seeds if isinstance(seeds, dict) else {}


def prepare_workflow_v2_run(
    conn: Any,
    *,
    parent_skill_id: str,
    workflow_definition: dict[str, Any],
    user_id: str,
    is_admin: bool,
    skill_version_id: str = "",
    version_is_published: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """Re-check a definition immediately before running it.

    Whether the stored ``frozen_dependencies`` may be trusted is a *lifecycle*
    fact, not something the definition can assert about itself:

    * an unpublished draft under test is always re-resolved from its current
      node config, so editing a scope/skill/operation and leaving a stale
      manifest behind cannot make Preview keep running the old dependencies;
    * a published Version runs on its own frozen manifest, but only after the
      host proves the manifest still matches the node config and that every
      frozen document is still readable, index-ready and on the same
      version / parse-run anchor it was frozen against.

    The caller passes the exact Version identity; a client cannot hand in a
    "trust this manifest" flag.
    """

    normalized = normalize_workflow_v2_definition(workflow_definition)
    stored_manifest = normalized.get("frozen_dependencies")
    trust_stored = bool(version_is_published) and isinstance(stored_manifest, dict)

    status, issues, resolved = validate_general_workflow_v2_definition(
        conn,
        parent_skill={"skill_id": parent_skill_id},
        workflow_definition=normalized,
        user_id=user_id,
        is_admin=is_admin,
        # A draft under test re-freezes; a published Version keeps its frozen
        # manifest and is verified against live rows below.
        freeze_dependencies=not trust_stored,
    )
    if status != "pass":
        # The persisted ``error_text`` must lead with the stable code, so a run
        # that failed to compile is machine-readable without parsing prose.
        detail = "; ".join(issues_as_messages(issues))[:800]
        raise WorkflowV2Error(
            CODE_DEFINITION_INVALID,
            f"{CODE_DEFINITION_INVALID}: {detail}" if detail else CODE_DEFINITION_INVALID,
        )
    manifest = resolved.get("frozen_dependencies")
    if not isinstance(manifest, dict):
        raise WorkflowV2Error(CODE_DEPENDENCY_UNRESOLVED, "workflow dependencies are not frozen")
    if trust_stored:
        _assert_frozen_manifest_still_runnable(
            conn,
            definition=resolved,
            manifest=manifest,
            user_id=user_id,
            is_admin=is_admin,
        )
    return resolved, manifest, workflow_v2_hashes(resolved)


def _assert_frozen_manifest_still_runnable(
    conn: Any,
    *,
    definition: dict[str, Any],
    manifest: dict[str, Any],
    user_id: str,
    is_admin: bool,
    workspace_steps_verified: bool = False,
) -> None:
    """A published Version's frozen manifest must still describe *this* graph.

    Two independent checks: the manifest covers exactly the nodes the current
    definition declares (identity), and every frozen resource is still usable
    by this caller with the same anchors (readiness).
    """

    nodes = {
        str(node.get("id") or ""): node
        for node in (definition.get("nodes") or [])
        if isinstance(node, dict)
    }
    for node in list(nodes.values()):
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        if node.get("type") == "iteration":
            body = config.get("body") if isinstance(config.get("body"), dict) else {}
            for child in body.get("nodes") or []:
                if isinstance(child, dict):
                    nodes[str(child.get("id") or "")] = child

    def _identity_error(what: str) -> WorkflowV2Error:
        return WorkflowV2Error(
            CODE_DEPENDENCY_UNRESOLVED,
            f"workflow_dependency_drift: {what}",
        )

    expected_knowledge = {
        node_id for node_id, node in nodes.items() if node.get("type") == "knowledge_retrieval"
    }
    expected_skills = {node_id for node_id, node in nodes.items() if node.get("type") == "skill"}
    expected_external = {
        node_id for node_id, node in nodes.items() if node.get("type") == "external_action"
    }
    if set(manifest.get("knowledge_scopes") or {}) != expected_knowledge:
        raise _identity_error("frozen knowledge scopes do not match the current steps")
    if set(manifest.get("skills") or {}) != expected_skills:
        raise _identity_error("frozen capabilities do not match the current steps")
    if set(manifest.get("external_operations") or {}) != expected_external:
        raise _identity_error("frozen external operations do not match the current steps")

    for node_id, entry in (manifest.get("skills") or {}).items():
        config = (nodes.get(node_id) or {}).get("config") or {}
        if str((entry or {}).get("skill_id") or "") != str(config.get("skill_id") or ""):
            raise _identity_error(f"step {node_id} points at a different capability")
        # The exact frozen child Version keeps running even after the child
        # publishes a newer one, so its *external reach* has to be re-derived
        # here rather than inferred from "whatever the child publishes today".
        # A bare boolean would let a contract or revision change go unnoticed
        # and be scheduled as a concurrent read.
        child_version_id = str((entry or {}).get("skill_version_id") or "")
        if config.get('skill_version_id') is not None and config['skill_version_id'] != child_version_id:
            raise _identity_error(f"step {node_id} has a different exact version pin")
        if workspace_steps_verified:
            if config.get('skill_version_id') != child_version_id:
                raise _identity_error(f"step {node_id} is missing its exact version pin")
            continue
        if entry.get('document_section_child'):
            from app.services.patient_record_publish_service import version_fingerprint
            from app.services.document_section_organize import linked_child
            live=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',(entry['skill_id'],child_version_id))
            if not live or not live['is_published'] or version_fingerprint(live)!=entry['content_hash']:
                raise WorkflowV2Error('workflow_skill_version_drift','frozen section skill changed or is unpublished')
        elif entry.get('content_hash'):
            from app.services.encounter_skill_run_launch import eligible_child
            from app.services.patient_record_publish_service import version_fingerprint
            try:
                live = eligible_child(conn, skill_id=entry['skill_id'], version_id=child_version_id, user_id=user_id,
                                      require_published=entry.get('published_at_freeze') is not True)
                if version_fingerprint(live) != entry['content_hash']:
                    raise ValueError('content changed')
            except Exception as exc:
                raise WorkflowV2Error('workflow_skill_version_drift', 'frozen encounter capability changed or is unavailable') from exc
        child_row = child_version_row(conn, child_version_id) if child_version_id else None
        if child_row is None:
            raise WorkflowV2Error(
                "workflow_skill_version_drift",
                f"workflow_skill_version_drift: step {node_id} points at a capability version "
                "that no longer exists",
            )
        live_bindings = child_external_binding_snapshot(conn, child_row)
        frozen_bindings = [dict(item) for item in ((entry or {}).get("external_bindings") or [])]
        if live_bindings != frozen_bindings:
            raise WorkflowV2Error(
                "workflow_skill_external_binding_drift",
                f"workflow_skill_external_binding_drift: step {node_id}'s capability no longer "
                "has the external reach this version was published with",
            )
    for node_id, entry in (manifest.get("external_operations") or {}).items():
        config = (nodes.get(node_id) or {}).get("config") or {}
        if (
            str((entry or {}).get("connection_id") or "") != str(config.get("connection_id") or "")
            or str((entry or {}).get("operation_id") or "") != str(config.get("operation_id") or "")
        ):
            raise _identity_error(f"step {node_id} points at a different external operation")
    for node_id, entry in (manifest.get("knowledge_scopes") or {}).items():
        config = (nodes.get(node_id) or {}).get("config") or {}
        frozen_refs = [dict(item) for item in ((entry or {}).get("scope_refs") or [])]
        current_refs = [dict(item) for item in (config.get("scope_refs") or [])]
        if frozen_refs != current_refs:
            raise _identity_error(f"step {node_id} selects a different knowledge scope")

    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin)
    for node_id, entry in (manifest.get("knowledge_scopes") or {}).items():
        for document in (entry or {}).get("documents") or []:
            doc_id = str((document or {}).get("doc_id") or "")
            try:
                live = resolver._readable_document(doc_id)
            except DependencyUnavailable as exc:
                raise WorkflowV2Error(exc.code, f"{exc.code}: {exc.message}") from exc
            if (
                str(live.get("version_label") or "") != str(document.get("version_label") or "")
                or str(live.get("active_parse_run_id") or "")
                != str(document.get("active_parse_run_id") or "")
            ):
                # A re-parse produced new chunks; retrieving them would silently
                # answer from content this Version was never tested against.
                raise WorkflowV2Error(
                    "workflow_knowledge_version_drift",
                    f"workflow_knowledge_version_drift: document {doc_id} was re-parsed "
                    "since this version was published",
                )
    for node_id, entry in (manifest.get("external_operations") or {}).items():
        try:
            resolver.resolve_external_operation(
                node_id=node_id,
                connection_id=str((entry or {}).get("connection_id") or ""),
                operation_id=str((entry or {}).get("operation_id") or ""),
                effect=str((entry or {}).get("effect") or ""),
            )
        except DependencyUnavailable as exc:
            raise WorkflowV2Error(exc.code, f"{exc.code}: {exc.message}") from exc


def workflow_v2_uses_llm(definition: Any) -> bool:
    """Does this definition contain a native ``llm`` step, at any level?

    Derived from the graph itself rather than from the frozen manifest: a
    manifest is only populated when dependencies were resolved, and "which model
    this run used" must be recorded for every run that really calls one.
    """

    def scan(nodes: Any) -> bool:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "llm":
                return True
            if node.get("type") == "iteration":
                config = node.get("config") if isinstance(node.get("config"), dict) else {}
                body = config.get("body") if isinstance(config.get("body"), dict) else {}
                if scan(body.get("nodes")):
                    return True
        return False

    return scan((definition or {}).get("nodes") if isinstance(definition, dict) else None)


def resolve_workflow_v2_model(
    definition: Any, *, run_id: str
) -> tuple[Any, dict[str, Any]]:
    """Resolve the one chat target this run will use, plus a safe snapshot.

    Every ``llm`` node in a run uses the same target, so a run can never record
    snapshot A and then call B.  The snapshot carries no credential and no full
    api base — only what identifies the routing decision.  A definition without
    an ``llm`` step records ``not used`` and is therefore immune to model
    routing changes.
    """

    if not workflow_v2_uses_llm(definition):
        return None, {"used": False}

    from app.core.config import get_settings
    from app.llm.registry_runtime import resolve_chat_completion_target

    settings = get_settings()
    if not settings.llm_enabled or settings.llm_mock_mode:
        return None, {"used": True, "mode": "mock"}
    if not settings.llm_api_key and getattr(settings, "model_registry_enabled", "false") != "true":
        return None, {"used": True, "mode": "mock"}

    target = resolve_chat_completion_target(
        task_name=str(LLM_TASK_ROUTE["task_name"]),
        source_context={
            "source_kind": "general_run",
            "source_id": run_id,
            "general_run_id": run_id,
        },
    )
    snapshot: dict[str, Any] = {
        "used": True,
        "mode": "live",
        "registry_mode": str(target.registry_mode or ""),
        "task_name": str(target.task_name or ""),
        "model_name": str(target.model_name or ""),
    }
    resolved = getattr(target, "resolved", None)
    if resolved is not None:
        snapshot.update({
            "provider_id": str(getattr(resolved, "provider_id", "") or ""),
            "model_id": str(getattr(resolved, "model_id", "") or ""),
            "api_base_fingerprint": str(getattr(resolved, "api_base_fingerprint", "") or ""),
            "config_version": int(getattr(resolved, "config_version", 0) or 0),
        })
    return target, snapshot


def workflow_v2_chat_target(definition: Any, *, run_id: str) -> Any:
    return resolve_workflow_v2_model(definition, run_id=run_id)[0]


def build_workflow_v2_run_proof(
    *,
    manifest: dict[str, Any],
    hashes: dict[str, str],
    run_purpose: str,
    external_write_test_mode: str,
    model_snapshot: dict[str, Any] | None = None,
    test_scope: str = TEST_SCOPE_FULL_WORKFLOW,
    target_node_id: str = "",
) -> dict[str, Any]:
    """The host-owned facts a publish gate is allowed to trust later.

    Which external writes actually happened is deliberately *not* here: that
    only exists after execution, in the run's host-written events.
    """

    external = manifest.get("external_operations") or {}
    scope = str(test_scope or TEST_SCOPE_FULL_WORKFLOW)
    if scope not in WORKFLOW_V2_TEST_SCOPES:
        scope = TEST_SCOPE_FULL_WORKFLOW
    return {
        # Host-owned. Only the coordinator sets it, from the scope it really
        # executed; the publish gate accepts ``full_workflow`` and nothing else.
        "test_scope": scope,
        "target_node_id": str(target_node_id or "") or None,
        "run_purpose": str(run_purpose or ""),
        "execution_definition_hash": hashes.get("execution_definition_hash"),
        "dependency_manifest_hash": hashes.get("dependency_manifest_hash"),
        "input_schema_hash": hashes.get("input_schema_hash"),
        "model_route_declarations": dict(manifest.get("model_routes") or {}),
        "resolved_model_snapshot": dict(model_snapshot or {"used": False}),
        "external_connection_config_revisions": {
            f"{(entry or {}).get('connection_id')}": (entry or {}).get("config_revision")
            for entry in external.values()
            if isinstance(entry, dict) and entry.get("connection_id")
        },
        "external_operation_contract_snapshots": {
            f"{(entry or {}).get('connection_id')}:{(entry or {}).get('operation_id')}":
                (entry or {}).get("contract_snapshot")
            for entry in external.values()
            if isinstance(entry, dict) and entry.get("operation_id")
        },
        "requested_external_write_test_mode": str(external_write_test_mode or "real"),
    }


def record_workflow_v2_run_proof(
    conn: Any,
    *,
    run_id: str,
    manifest: dict[str, Any],
    hashes: dict[str, str],
    run_purpose: str,
    external_write_test_mode: str,
    model_snapshot: dict[str, Any] | None = None,
    test_scope: str = TEST_SCOPE_FULL_WORKFLOW,
    target_node_id: str = "",
    execution_scope: str | None = None,
    reused: list[str] | None = None,
) -> dict[str, Any]:
    """Merge the run proof into the existing run snapshot column.

    Written by the host into ``general_runs.skill_version_snapshot_json`` — it
    is never copied onto ``skill_versions``, so publishing must query a real
    successful run rather than trust a "tested" flag on the Version.
    """

    proof = build_workflow_v2_run_proof(
        manifest=manifest,
        hashes=hashes,
        run_purpose=run_purpose,
        external_write_test_mode=external_write_test_mode,
        model_snapshot=model_snapshot,
        test_scope=test_scope,
        target_node_id=target_node_id,
    )
    row = fetch_one(
        conn,
        "SELECT skill_version_snapshot_json FROM general_runs WHERE run_id = %s",
        (run_id,),
    )
    if not row:
        return proof
    snapshot = loads_json(row.get("skill_version_snapshot_json"), {}) or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    if execution_scope is not None:
        proof.update(execution_scope=execution_scope, reused=list(reused or []))
    snapshot["workflow_v2_proof"] = proof
    execute(
        conn,
        "UPDATE general_runs SET skill_version_snapshot_json = %s WHERE run_id = %s",
        (dumps_json(snapshot), run_id),
    )
    conn.commit()
    return proof


# -- publish gate ----------------------------------------------------------
WORKFLOW_V2_PROOF_REQUIRED = (
    "cannot publish: workflow_v2_proof_required — run a full saved-version test "
    "of the current definition first"
)


def workflow_v2_write_node_ids(definition: Any) -> set[str]:
    """Every direct ``external_action`` write node id, at any level.

    Write identity in V2 is the *node*, not the operation: two nodes may reuse
    one operation on mutually exclusive branches, and testing one of them says
    nothing about the other.
    """

    write_nodes: set[str] = set()

    def scan(nodes: Any) -> None:
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            config = node.get("config") if isinstance(node.get("config"), dict) else {}
            if node.get("type") == "external_action" and str(config.get("effect") or "") == SIDE_EFFECT_WRITE:
                write_nodes.add(str(node.get("id") or ""))
            elif node.get("type") == "iteration":
                body = config.get("body") if isinstance(config.get("body"), dict) else {}
                scan(body.get("nodes"))

    scan((definition or {}).get("nodes") if isinstance(definition, dict) else None)
    return write_nodes


def workflow_v2_write_capable_skill_node_ids(definition: Any) -> set[str]:
    """Skill steps whose exact frozen child Version can write externally.

    These are write steps too: a capability that creates a ticket is no less a
    side effect because the call happens one level down.  A branch containing
    one may therefore not be published on the strength of a run that took the
    other branch.
    """

    manifest = (definition or {}).get("frozen_dependencies") if isinstance(definition, dict) else None
    if not isinstance(manifest, dict):
        return set()
    return {
        str(node_id)
        for node_id, entry in (manifest.get("skills") or {}).items()
        if isinstance(entry, dict) and entry.get("external_write_capable")
    }


def executed_workflow_skill_nodes(conn: Any, parent_run_id: str) -> dict[str, dict[str, Any]]:
    """Which Skill steps of one run really produced a successful child Run.

    Read from the persisted parent/child ``general_runs`` relation and the
    host-written ``options_json.workflow_node_id`` the Coordinator supplied —
    not from the parent's own trace projection.  For a child that really binds a
    write, the executed write modes come from that child's host-written events.
    """

    from app.services.managed_external_operation_executor import executed_external_write_modes

    rows = fetch_all(
        conn,
        """
        SELECT run_id, status, options_json
          FROM general_runs
         WHERE parent_run_id = %s AND status = 'success'
         ORDER BY created_at ASC
        """,
        (parent_run_id,),
    )
    executed: dict[str, dict[str, Any]] = {}
    for row in rows:
        options = loads_json(row.get("options_json"), {}) or {}
        if not isinstance(options, dict):
            continue
        node_id = str(options.get("workflow_node_id") or "")
        if not node_id or str(options.get("_source") or "") != "workflow_v2":
            continue
        child_run_id = str(row.get("run_id") or "")
        executed[node_id] = {
            "child_run_id": child_run_id,
            "write_modes": executed_external_write_modes(conn, child_run_id),
        }
    return executed


def match_workflow_v2_proof_runs(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    workflow_definition: Any,
    owner_user_id: str,
    workspace_review_run_id: str | None = None,
) -> dict[str, Any]:
    """The successful full-graph ``studio_eval`` runs that prove this definition.

    Extracted verbatim from the publish gate below so the publish *result*
    projection can name the very run the gate accepted instead of re-deriving a
    second, drifting notion of "the test that supported this publish". The gate
    remains the only caller that turns this into a verdict.
    """

    from app.services.managed_external_operation_executor import executed_workflow_write_nodes

    hashes = workflow_v2_hashes(workflow_definition)
    required_write_skills = workflow_v2_write_capable_skill_node_ids(workflow_definition)
    allowed_users = {value for value in (str(owner_user_id or "").strip(),) if value}
    _, current_model_snapshot = resolve_workflow_v2_model(
        workflow_definition, run_id=f"publish:{version_id}"
    )

    exact = workspace_review_run_id is not None
    exact_clause = ("AND run_id = %s AND user_id = %s AND parent_run_id IS NULL AND external_run_id IS NULL AND ended_at IS NOT NULL"
                    if exact else "")
    rows = fetch_all(
        conn,
        f"""
        SELECT run_id, user_id, skill_version_snapshot_json, ended_at, created_at
          FROM general_runs
         WHERE skill_id = %s
           AND skill_version_id = %s
           AND run_purpose = 'studio_eval'
           AND status = 'success'
           {exact_clause}
         ORDER BY created_at DESC
        """,
        (skill_id, version_id, workspace_review_run_id, owner_user_id) if exact else (skill_id, version_id),
    )
    from app.services.batch_check_service import fixed_batch_child
    fixed_child = fixed_batch_child(conn, workflow_definition)
    fixed_batch = fixed_child is not None
    managed_batch = exact and fixed_batch and 'workspace_step' in fixed_child
    from app.services.user_table_review import qualified_definition
    required_blueprint = None
    requires_review = False
    required_execution = required_grouping = None
    table_batch = qualified_definition(workflow_definition)
    if fixed_batch or table_batch:
        from app.schemas.report_blueprint import from_version
        from app.services import workspace_material_binding as binding
        from app.services.fixed_batch_authoring import table_grouping, table_execution_settings

        current_version = fetch_one(conn, 'SELECT output_schema_json,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                                    (version_id,)) or {}
        blueprint = from_version(current_version)
        required_blueprint = blueprint.model_dump(mode='json') if blueprint else None
        required_grouping = table_grouping(current_version)
        required_execution = table_execution_settings(current_version)
        material = binding.declaration(current_version) or {}
        effective_blueprint = blueprint
        if table_batch and effective_blueprint is None:
            from app.services.skill_result_view_service import FROZEN_CHILD
            from app.services.user_table_review import PROFILE

            skills = (workflow_definition.get('frozen_dependencies') or {}).get('skills') or {}
            child = skills.get(FROZEN_CHILD[PROFILE]) or {}
            if child_version_id := child.get('skill_version_id'):
                child_version = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
                                          (child_version_id,)) or {}
                effective_blueprint = from_version(child_version)
        requires_review = (table_batch and material.get('kind') == 'table_batch'
                           or effective_blueprint is not None and not managed_batch)
    matched_runs: list[str] = []
    matched_details: list[dict[str, Any]] = []
    covered_write_nodes: set[str] = set()
    covered_write_skills: set[str] = set()
    for row in rows:
        actor_id = str(row.get("user_id") or "")
        if fixed_batch:
            actor = fetch_one(conn, 'SELECT role,is_active,access_profile FROM users WHERE user_id=%s', (actor_id,))
            if (not actor or actor.get('role') not in ('admin', 'member') or actor.get('is_active') is not True
                    or actor.get('access_profile') == 'chat_first'):
                continue
            if actor.get('role') != 'admin' and not managed_batch:
                if actor_id not in allowed_users:
                    continue
                from app.services.fixed_batch_authoring import assert_record_version_author
                try:
                    assert_record_version_author(conn, skill_id=skill_id, version_id=version_id, user_id=actor_id)
                except ValueError:
                    continue
        elif actor_id not in allowed_users:
            continue
        snapshot = loads_json(row.get("skill_version_snapshot_json"), {}) or {}
        proof = snapshot.get("workflow_v2_proof") if isinstance(snapshot, dict) else None
        if not isinstance(proof, dict):
            continue
        if str(proof.get("test_scope") or "") != TEST_SCOPE_FULL_WORKFLOW:
            # A target-scoped step test can never support publishing.
            continue
        if any(
            proof.get(key) != hashes.get(key)
            for key in (
                "execution_definition_hash",
                "dependency_manifest_hash",
                "input_schema_hash",
            )
        ):
            continue
        if dict(proof.get("resolved_model_snapshot") or {}) != current_model_snapshot:
            continue
        run_id = str(row.get("run_id") or "")
        if exact and (proof.get('execution_scope') != 'full' or proof.get('reused') != []
                      or not _workspace_workflow_has_fresh_lineage(
                          conn, run_id, workflow_definition, actor_id,
                          fixed_child=fixed_child if managed_batch else None)):
            continue
        if fixed_batch or table_batch:
            frozen_schema = snapshot.get('output_schema') or {}
            if (frozen_schema.get('report_blueprint') != required_blueprint
                    or snapshot.get('batch_grouping') != required_grouping):
                continue
            if required_execution is not None and any(
                (snapshot.get('batch_execution_settings') or {}).get(key) != value
                for key, value in required_execution.items()
            ):
                continue
        if requires_review:
            from app.services.batch_report_service import report_matches
            actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (actor_id,)) or {}
            if not report_matches(conn, run_id, user_id=actor_id, role=actor.get('role', 'viewer'), lock=True):
                continue
        matched_runs.append(run_id)
        matched_details.append(
            {
                "run_id": run_id,
                "ended_at": row.get("ended_at") or row.get("created_at"),
                "external_write_test_mode": str(
                    proof.get("requested_external_write_test_mode") or ""
                )
                or None,
            }
        )
        covered_write_nodes.update(executed_workflow_write_nodes(conn, run_id))
        for node_id, evidence in executed_workflow_skill_nodes(conn, run_id).items():
            if node_id not in required_write_skills:
                continue
            # A write-capable capability only counts as covered when its child
            # Run really executed a write, proved by the child's own host events.
            if evidence.get("write_modes"):
                covered_write_skills.add(node_id)
    return {
        "matched_runs": matched_runs,
        "matched_details": matched_details,
        "covered_write_nodes": covered_write_nodes,
        "covered_write_skills": covered_write_skills,
    }


def _workspace_workflow_has_fresh_lineage(conn, run_id, definition, author_id, *, fixed_child=None):
    """Verify executed skill steps against their direct, host-bound child runs."""
    from app.services.workspace_material_binding import STEP_KEY
    from app.services.skill_reference_scope_service import digest

    parent = fetch_one(conn, 'SELECT workflow_trace_json FROM general_runs WHERE run_id=%s', (run_id,))
    trace = (loads_json((parent or {}).get('workflow_trace_json'), {}) or {}).get('nodes') or []
    if not trace or any(node.get('reused') or node.get('reuse_source') for node in trace):
        return False
    nodes = {node['node_id']: node for node in trace if node.get('iteration_index') is None}
    entries = definition['frozen_dependencies'].get('skills') or {}
    if any(node['type'] == 'skill' and node['id'] not in nodes for node in definition['nodes']):
        return False
    children = {row['run_id']: row for row in fetch_all(conn, """
        SELECT run_id,skill_id,skill_version_id,user_id,run_purpose,status,options_json
        FROM general_runs WHERE parent_run_id=%s AND status='success'
        """, (run_id,))}
    seen = set()

    def matches_child(child_id, node_id, *, object_key=None):
        row = children.get(child_id)
        frozen = entries.get(node_id)
        if not row or not frozen or child_id in seen or (
                row['user_id'], row['run_purpose'], row['skill_id'], row['skill_version_id']) != (
                author_id, 'studio_eval', frozen['skill_id'], frozen['skill_version_id']):
            return False
        claim = (loads_json(row['options_json'], {}) or {}).get(STEP_KEY) or {}
        if any(claim.get(key) != expected for key, expected in (
                ('parent_run_id', run_id), ('node_id', node_id), ('run_id', child_id), ('actor_id', author_id),
                ('skill_id', row['skill_id']), ('version_id', row['skill_version_id']), ('purpose', 'studio_eval'))):
            return False
        if not claim.get('object_key') or (object_key is not None and claim['object_key'] != object_key):
            return False
        seen.add(child_id)
        return True

    for node in trace:
        node_id = node.get('node_id')
        if node_id not in entries and node.get('type') != 'skill':
            continue
        if node.get('status') == 'skipped':
            if node.get('child_run_id'):
                return False
            continue
        if node.get('status') != 'success' or not matches_child(node.get('child_run_id'), node_id):
            return False

    from app.services.workflow_v2_iteration_store import items
    rows = items(conn, run_id)
    from app.services.user_table_review import ITERATION_ID, qualified_definition as table_definition
    if table_definition(definition):
        # Every table group was checked by its own fresh child: compare each row explicitly,
        # never through the short-circuit below that skips rows without a column value.
        loop = nodes.get(ITERATION_ID) or {}
        if not rows or loop.get('status') != 'success' or loop.get('item_count') != len(rows):
            return False
        for index, row in enumerate(rows):
            child_id = ((loads_json(row.get('result_json'), {}) or {}).get('child_run') or {}).get('run_id')
            claim = (loads_json((children.get(child_id) or {}).get('options_json'), {}) or {}).get(STEP_KEY) or {}
            if (row['status'] != 'success' or row['iteration_node_id'] != ITERATION_ID or row['item_index'] != index
                    or not child_id or child_id not in seen or claim.get('node_id') != 'judge'
                    or claim.get('object_key') != row['item_key']):
                return False
        return True
    for row in rows:
        if row['status'] != 'success' or any(item.get('reused') or item.get('reuse_source')
                                             for item in loads_json(row['attempts_json'], [])):
            return False
        if row['child_run_id'] and row['child_run_id'] not in seen:
            if not fixed_child or row['iteration_node_id'] != 'check_records' or not matches_child(
                    row['child_run_id'], 'check_record', object_key=digest(
                        {key: row[key] for key in ('encounter_id', 'version_id')})):
                return False
    if fixed_child:
        loop = nodes.get('check_records') or {}
        return bool(rows) and loop.get('status') == 'success' and loop.get('item_count') == len(rows) and all(
            row['iteration_node_id'] == 'check_records' and row['child_run_id'] in seen
            and row['item_index'] == index for index, row in enumerate(rows))
    return True


def _first_table_shell_source(conn: Any, workflow_definition: Any, *, single_version_id: str) -> dict[str, Any] | None:
    from app.services.user_table_review import FOLLOW_INSTRUCTIONS, ITERATION_ID, definition
    try:
        loop = next(n for n in workflow_definition['nodes'] if n['id'] == ITERATION_ID)
        judge = next(n for n in loop['config']['body']['nodes'] if n['id'] == 'judge')
        keys = list((judge['config'].get('input_mapping') or {}).keys())
        skill_id = judge['config']['skill_id']
    except (KeyError, StopIteration, TypeError):
        return None
    if judge.get('type') != 'skill' or len(keys) != 1 or judge['config'].get('skill_version_id') != single_version_id:
        return None
    single = fetch_one(conn, '''SELECT is_published FROM skill_versions
        WHERE skill_id=%s AND skill_version_id=%s''', (skill_id, single_version_id))
    if not single or not single['is_published']:
        return None
    canonical = definition(FOLLOW_INSTRUCTIONS, reviewer=dict(skill_id=skill_id, skill_version_id=single_version_id,
        input_key=keys[0]), max_concurrency=loop['config'].get('max_concurrency'))
    if compute_execution_definition_hash(canonical) != compute_execution_definition_hash(workflow_definition):
        return None
    return dict(single_version_id=single_version_id, replaced_batch_version_id=None)


def table_batch_follow_publish_source(
    conn: Any, *, skill_id: str, version_id: str, workflow_definition: Any,
    single_version_id: str,
) -> dict[str, str] | None:
    """Recheck the exact, previously published table shell; no test flag is trusted."""
    from app.schemas.report_blueprint import default_blueprint, from_version
    from app.services.user_table_review import qualified_definition, ITERATION_ID
    from app.services.fixed_batch_authoring import table_execution_settings, table_section_settings

    if not qualified_definition(workflow_definition):
        return None
    published = fetch_one(conn, '''SELECT skill_version_id, compiled_dsl_json, output_schema_json FROM skill_versions
        WHERE skill_id=%s AND is_published=1''', (skill_id,))
    current_shell = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    shell_settings = table_execution_settings(current_shell or {})
    shell_blueprint = from_version(current_shell or {})
    if not published:
        # The first shell has no published baseline. It may follow only when it is exactly the shell the
        # platform writes around this one published single version; anything else still needs a trial.
        source = _first_table_shell_source(conn, workflow_definition, single_version_id=single_version_id)
        if not source:
            return None
        single = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (single_version_id,))
        if table_execution_settings(single or {}) != shell_settings:
            return None
        single_outline = (from_version(single or {}) or default_blueprint()).batch
        return source if shell_blueprint is None or shell_blueprint.batch == single_outline else None
    if published['skill_version_id'] == version_id:
        return None
    baseline = loads_json(published.get('compiled_dsl_json'), {})
    if not qualified_definition(baseline):
        return None

    def judge(graph):
        loop = next(n for n in graph['nodes'] if n['id'] == ITERATION_ID)
        return next(n for n in loop['config']['body']['nodes'] if n['id'] == 'judge')

    current, previous = judge(workflow_definition), judge(baseline)
    if (current['type'] != 'skill' or previous['type'] != 'skill'
            or current['config'].get('skill_version_id') != single_version_id
            or current['config']['skill_id'] != previous['config']['skill_id']):
        return None
    single = fetch_one(conn, '''SELECT is_published, output_schema_json FROM skill_versions
        WHERE skill_id=%s AND skill_version_id=%s''', (current['config']['skill_id'], single_version_id))
    if not single or not single['is_published']:
        return None
    prior_settings = table_execution_settings(published)
    if prior_settings != shell_settings or table_execution_settings(single) != shell_settings:
        return None
    previous_single = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
                                (previous['config'].get('skill_version_id'),)) or {}
    if shell_settings is not None and (table_execution_settings(previous_single) != prior_settings
            or table_section_settings(previous_single) != table_section_settings(single)):
        return None
    current_outline = (shell_blueprint or from_version(single) or default_blueprint()).batch
    previous_outline = (from_version(published) or from_version(previous_single) or default_blueprint()).batch
    if current_outline != previous_outline:
        return None
    normalized = deepcopy(workflow_definition)
    judge(normalized)['config']['skill_version_id'] = previous['config'].get('skill_version_id')
    if compute_execution_definition_hash(normalized) != compute_execution_definition_hash(baseline):
        return None
    return dict(single_version_id=single_version_id,
                replaced_batch_version_id=published['skill_version_id'])


def record_batch_follow_publish_source(conn, *, skill_id, version_id, workflow_definition, single_version_id):
    from app.services.batch_check_service import fixed_batch_child
    child = fixed_batch_child(conn, workflow_definition)
    if not child or child.get('skill_version_id') != single_version_id:
        return None
    single = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                       (child['skill_id'], single_version_id))
    if not single or not single.get('is_published') or single.get('runtime_mode') != 'deep_agent':
        return None
    entry = (loads_json(single.get('authoring_meta_json'), {}) or {}).get('record_batch_entry') or {}
    if (entry.get('skill_id'), entry.get('version_id'), entry.get('single_version_id')) != (skill_id, version_id, single_version_id):
        return None
    if any(b.get('effect') == 'write' for b in child_external_binding_snapshot(conn, single)):
        return None
    return dict(single_version_id=single_version_id)


def assert_workflow_v2_publish_proof(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    workflow_definition: Any,
    owner_user_id: str,
    table_batch_follow_single_version_id: str | None = None,
    record_batch_follow_single_version_id: str | None = None,
    workspace_review_run_id: str | None = None,
) -> dict[str, str] | None:
    """Publish gate for a ``general_workflow_v2`` Version.

    Nothing the client sends and nothing stored on the Version is trusted:

    1. the current execution / dependency / input hashes are recomputed from
       the definition that is about to be published;
    2. ``general_runs`` is *queried* for successful, terminal,
       ``run_purpose='studio_eval'`` **full-graph** runs of this exact version,
       started by the same owner, whose host-written proof carries the same
       three hashes;
    3. the currently resolved model target must equal the one those runs really
       used, so a routing or provider change invalidates an older proof;
    4. every external *write step* the definition declares must have really
       executed in that set of runs.  That means both a direct
       ``external_action(effect=write)`` node — derived from host-written
       invocation keys — and a ``skill`` node whose exact frozen child Version
       can write, derived from the persisted parent/child run relation plus that
       child's own host-written write events.  Mutually exclusive branches may
       be covered by several runs, but a step that was never executed can never
       be covered by another step reusing the same operation.

    Node tests, failed runs, cancelled runs, production runs and client-supplied
    run ids can never satisfy it, and no "tested" flag is written back. The
    internal table follow request can reuse an already published shell only
    after rechecking its definition and published single dependency below.
    """

    if not is_workflow_v2_definition(workflow_definition):
        return
    manifest = workflow_definition.get("frozen_dependencies")
    if not isinstance(manifest, dict):
        raise ValueError("cannot publish: workflow_v2_dependencies_not_frozen")

    if workspace_review_run_id is not None and (not workspace_review_run_id
            or table_batch_follow_single_version_id or record_batch_follow_single_version_id):
        raise ValueError(WORKFLOW_V2_PROOF_REQUIRED)

    if record_batch_follow_single_version_id:
        source = record_batch_follow_publish_source(conn, skill_id=skill_id, version_id=version_id,
            workflow_definition=workflow_definition, single_version_id=record_batch_follow_single_version_id)
        if not source:
            raise ValueError(WORKFLOW_V2_PROOF_REQUIRED)
        return source

    if table_batch_follow_single_version_id:
        source = table_batch_follow_publish_source(conn, skill_id=skill_id, version_id=version_id,
            workflow_definition=workflow_definition, single_version_id=table_batch_follow_single_version_id)
        if not source:
            raise ValueError(WORKFLOW_V2_PROOF_REQUIRED)
        # The formal publisher records both source IDs in the Version's release
        # note. Keep this host provenance out of transportable authoring content.
        return source

    required_write_nodes = workflow_v2_write_node_ids(workflow_definition)
    required_write_skills = workflow_v2_write_capable_skill_node_ids(workflow_definition)
    if not str(owner_user_id or "").strip():
        raise ValueError(
            "cannot publish: workflow_v2_proof_owner_unknown — this workflow has no "
            "owner to attribute the saved-version test to"
        )

    matched = match_workflow_v2_proof_runs(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        workflow_definition=workflow_definition,
        owner_user_id=owner_user_id,
        **({'workspace_review_run_id': workspace_review_run_id} if workspace_review_run_id is not None else {}),
    )
    if not matched["matched_runs"]:
        raise ValueError(WORKFLOW_V2_PROOF_REQUIRED)
    uncovered = sorted(
        (required_write_nodes - matched["covered_write_nodes"])
        | (required_write_skills - matched["covered_write_skills"])
    )
    if uncovered:
        raise ValueError(
            "cannot publish: workflow_v2_write_step_untested — these external write "
            f"steps were never executed in a matching test run: {', '.join(uncovered)}"
        )


def assert_no_workflow_v2_definition(compiled_dsl_json: Any, *, caller: str) -> None:
    """Import/listing publish routes may not ship a V2 Workflow.

    A V2 definition only becomes publishable through the V2 publish gate above;
    a package or listing route has no test proof to check.
    """

    definition = loads_json(compiled_dsl_json, None) if isinstance(compiled_dsl_json, str) else compiled_dsl_json
    if is_workflow_v2_definition(definition):
        raise ValueError(f"workflow_v2_publish_route_forbidden:{caller}")


def published_workflow_v2_doc_usage(conn: Any, *, skill_id: str, doc_id: str) -> list[dict[str, Any]]:
    """Published V2 Versions of this Skill whose frozen scope holds ``doc_id``.

    Used to block deleting a Skill-level reference binding a published Workflow
    still depends on.
    """

    rows = fetch_all(
        conn,
        """
        SELECT skill_version_id, version_label, compiled_dsl_json
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1 AND runtime_mode = 'workflow'
        """,
        (skill_id,),
    )
    usage: list[dict[str, Any]] = []
    for row in rows:
        definition = loads_json(row.get("compiled_dsl_json"), {}) or {}
        if not is_workflow_v2_definition(definition):
            continue
        manifest = definition.get("frozen_dependencies")
        if not isinstance(manifest, dict):
            continue
        for node_id, entry in (manifest.get("knowledge_scopes") or {}).items():
            if doc_id in set((entry or {}).get("resolved_doc_ids") or []):
                usage.append({
                    "skill_version_id": str(row.get("skill_version_id") or ""),
                    "version_label": row.get("version_label"),
                    "node_id": str(node_id),
                })
    return usage


__all__ = [
    "WORKFLOW_V2_FORMAT",
    "WORKFLOW_V2_SCHEMA_VERSION",
    "WORKFLOW_V2_DISABLED",
    "WORKFLOW_FORMAT_UNSUPPORTED",
    "WORKFLOW_V2_RUNTIME_UNAVAILABLE",
    "DbDependencyResolver",
    "DependencyUnavailable",
    "ValidationIssue",
    "WorkflowV2Conflict",
    "WorkflowV2Disabled",
    "WorkflowV2Error",
    "WorkflowV2ScopeRefused",
    "WorkflowV2DependencyResolver",
    "WORKFLOW_V2_PROOF_REQUIRED",
    "WORKFLOW_V2_SKILL_NOT_CALLABLE_EXTERNAL_WRITE",
    "assert_no_workflow_v2_definition",
    "assert_workflow_v2_publish_proof",
    "autosave_workflow_v2_draft",
    "build_workflow_v2_catalog",
    "build_workflow_v2_run_proof",
    "build_workflow_v2_skill_catalog",
    "child_external_binding_snapshot",
    "child_version_row",
    "compile_workflow_v2_for_version",
    "compute_dependency_manifest_hash",
    "compute_draft_etag_hash",
    "compute_execution_definition_hash",
    "compute_input_schema_hash",
    "executed_workflow_skill_nodes",
    "is_workflow_v2_definition",
    "issues_as_dicts",
    "issues_as_messages",
    "match_workflow_v2_proof_runs",
    "normalize_workflow_v2_definition",
    "resolve_workflow_v2_test_scope",
    "TEST_SCOPE_RESUME",
    "TEST_SCOPE_SELECTED_STEP",
    "WORKFLOW_V2_TEST_SCOPES",
    "WorkflowV2TestScopePlan",
    "prepare_workflow_v2_run",
    "published_workflow_v2_doc_usage",
    "record_workflow_v2_run_proof",
    "require_workflow_v2_enabled",
    "resolve_external_operation",
    "resolve_workflow_v2_model",
    "TEST_SCOPE_FULL_WORKFLOW",
    "validate_general_workflow_v2_definition",
    "validate_restricted_json_schema",
    "workflow_v2_chat_target",
    "workflow_v2_enabled",
    "workflow_v2_hashes",
    "workflow_v2_runtime_unavailable",
    "workflow_v2_uses_llm",
    "workflow_v2_write_capable_skill_ids",
    "workflow_v2_write_capable_skill_node_ids",
    "workflow_v2_write_node_ids",
]
