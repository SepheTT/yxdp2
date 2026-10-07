from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
import re
from typing import Any

from app.core.database import fetch_all, fetch_one, utc_now_iso

GENERAL_WORKFLOW_FORMAT = "general_workflow_v1"
GENERAL_WORKFLOW_NODE_TYPES = frozenset({
    "start_input",
    "knowledge_retrieval",
    "llm",
    "skill",
    "condition",
    "output",
})
CONDITION_OPERATORS = frozenset({
    "exists", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte",
})
_NODE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_VALUE_PATH_RE = re.compile(r"^\$(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,8}$")
_FIELD_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_NODE_DATA_KEYS: dict[str, frozenset[str]] = {
    "start_input": frozenset({"label", "fields"}),
    "knowledge_retrieval": frozenset({"label", "query_ref", "doc_ids"}),
    "llm": frozenset({"label", "prompt_template", "input_refs"}),
    "skill": frozenset({"label", "skill_id", "skill_name", "input_mapping"}),
    "condition": frozenset({"label", "left", "operator", "right"}),
    "output": frozenset({"label", "fields"}),
}


def _reject_unknown_keys(value: Any, allowed: frozenset[str], *, context: str, messages: list[str]) -> None:
    if not isinstance(value, dict):
        messages.append(f"{context} must be an object")
        return
    unexpected = sorted(str(key) for key in set(value) - allowed)
    if unexpected:
        messages.append(f"{context} contains unsupported fields: {', '.join(unexpected)}")


def normalize_general_workflow_definition(raw: Any) -> dict[str, Any]:
    workflow = deepcopy(raw) if isinstance(raw, dict) else {}
    workflow.setdefault("format", GENERAL_WORKFLOW_FORMAT)
    workflow.setdefault("nodes", [])
    workflow.setdefault("edges", [])
    workflow.setdefault("frozen_versions", None)
    return workflow


def _value_ref(value: Any, *, owner_node_id: str, upstream: set[str], messages: list[str]) -> dict[str, str] | None:
    if not isinstance(value, dict) or set(value) != {"node_id", "path"}:
        messages.append(f"node {owner_node_id} contains an invalid ValueRef")
        return None
    node_id = str(value.get("node_id") or "").strip()
    path = str(value.get("path") or "").strip()
    if node_id not in upstream:
        messages.append(f"node {owner_node_id} references non-upstream node: {node_id}")
    if not _VALUE_PATH_RE.fullmatch(path):
        messages.append(f"node {owner_node_id} contains unsafe ValueRef path: {path}")
    return {"node_id": node_id, "path": path}


def _latest_accessible_child(
    conn,
    *,
    skill_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.status, s.visibility_scope,
               s.owner_user_id, s.updated_by, sv.*
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s
          AND s.execution_profile = 'general_flexible'
          AND s.status = 'published'
          AND sv.is_published = 1
        ORDER BY sv.created_at DESC, sv.skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not row or str(row.get("runtime_mode") or "default") == "workflow":
        return None
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    visible = is_admin or owner in {user_id, "default"} or row.get("visibility_scope") in {"shared", "system"}
    if not visible:
        return None
    return dict(row)


def _accessible_frozen_child(
    conn,
    *,
    frozen: dict[str, Any],
    user_id: str,
    is_admin: bool,
    draft_parent_id: str | None = None,
) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.status, s.visibility_scope,
               s.owner_user_id, s.updated_by, sv.*
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s
          AND sv.skill_version_id = %s
          AND s.execution_profile = 'general_flexible'
          AND s.status = 'published'
        """,
        (frozen.get("skill_id"), frozen.get("skill_version_id")),
    )
    if not row and draft_parent_id:
        from app.services.document_section_organize import linked_child
        row=linked_child(conn,parent_skill_id=draft_parent_id,skill_id=frozen['skill_id'],version_id=frozen['skill_version_id'],user_id=user_id,is_admin=is_admin)
    if row and frozen.get('document_section_child'):
        from app.services.patient_record_publish_service import version_fingerprint
        if version_fingerprint(row)!=frozen.get('content_hash'): return None
    if not row or str(row.get("runtime_mode") or "default") == "workflow":
        return None
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner in {user_id, "default"} or row.get("visibility_scope") in {"shared", "system"}):
        return None
    return dict(row)


def _schema_fields(raw: Any) -> tuple[set[str], set[str]]:
    if isinstance(raw, str):
        from app.core.database import loads_json

        raw = loads_json(raw, {})
    schema = raw if isinstance(raw, dict) else {}
    fields = schema.get("fields") if isinstance(schema.get("fields"), list) else []
    declared = {str(item.get("key") or item.get("name") or "").strip() for item in fields if isinstance(item, dict)}
    required = {
        str(item.get("key") or item.get("name") or "").strip()
        for item in fields
        if isinstance(item, dict) and item.get("required")
    }
    return ({item for item in declared if item}, {item for item in required if item})


def validate_general_workflow_definition(
    conn,
    *,
    parent_skill: dict[str, Any],
    workflow_definition: dict[str, Any],
    user_id: str,
    is_admin: bool,
    freeze_versions: bool = False,
    planned_doc_ids: set[str] | None = None,
) -> tuple[str, list[str], dict[str, Any]]:
    workflow = normalize_general_workflow_definition(workflow_definition)
    messages: list[str] = []
    _reject_unknown_keys(
        workflow,
        frozenset({"format", "nodes", "edges", "frozen_versions"}),
        context="workflow",
        messages=messages,
    )
    if workflow.get("format") != GENERAL_WORKFLOW_FORMAT:
        messages.append(f"workflow.format must be '{GENERAL_WORKFLOW_FORMAT}'")
    nodes = workflow.get("nodes") if isinstance(workflow.get("nodes"), list) else []
    edges = workflow.get("edges") if isinstance(workflow.get("edges"), list) else []
    if len(nodes) > 20:
        messages.append("workflow may contain at most 20 nodes")
    if len(edges) > 40:
        messages.append("workflow may contain at most 40 edges")

    node_map: dict[str, dict[str, Any]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            messages.append("workflow node must be an object")
            continue
        node_id = str(node.get("id") or "").strip()
        node_type = str(node.get("type") or "").strip()
        _reject_unknown_keys(
            node,
            frozenset({"id", "type", "data", "position"}),
            context=f"node {node_id or '<empty>'}",
            messages=messages,
        )
        if "position" in node:
            position = node.get("position")
            if (
                not isinstance(position, dict)
                or set(position) != {"x", "y"}
                or isinstance(position.get("x"), bool)
                or isinstance(position.get("y"), bool)
                or not isinstance(position.get("x"), (int, float))
                or not isinstance(position.get("y"), (int, float))
            ):
                messages.append(f"node {node_id or '<empty>'} has invalid position")
        if not _NODE_ID_RE.fullmatch(node_id):
            messages.append(f"invalid node id: {node_id or '<empty>'}")
            continue
        if node_id in node_map:
            messages.append(f"duplicate node id: {node_id}")
            continue
        if node_type not in GENERAL_WORKFLOW_NODE_TYPES:
            messages.append(f"node {node_id} has unsupported type: {node_type}")
            continue
        node_map[node_id] = node

    incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    edge_ids: set[str] = set()
    for edge in edges:
        if not isinstance(edge, dict):
            messages.append("workflow edge must be an object")
            continue
        edge_id = str(edge.get("id") or "").strip()
        source = str(edge.get("source") or "").strip()
        target = str(edge.get("target") or "").strip()
        _reject_unknown_keys(
            edge,
            frozenset({"id", "source", "target", "sourceHandle"}),
            context=f"edge {edge_id or '<empty>'}",
            messages=messages,
        )
        if not edge_id or edge_id in edge_ids:
            messages.append(f"invalid or duplicate edge id: {edge_id or '<empty>'}")
            continue
        edge_ids.add(edge_id)
        if source not in node_map or target not in node_map or source == target:
            messages.append(f"edge references invalid nodes: {source} -> {target}")
            continue
        if "sourceHandle" in edge and node_map[source].get("type") != "condition":
            messages.append(f"edge {edge_id} uses a branch handle outside a condition node")
        outgoing[source].append(edge)
        incoming[target].append(edge)

    starts = [item for item in node_map.values() if item.get("type") == "start_input"]
    outputs = [item for item in node_map.values() if item.get("type") == "output"]
    if len(starts) != 1:
        messages.append("workflow must contain exactly one start_input node")
    if len(outputs) != 1:
        messages.append("workflow must contain exactly one output node")

    for node_id, node in node_map.items():
        node_type = str(node.get("type"))
        indegree = len(incoming[node_id])
        outdegree = len(outgoing[node_id])
        if node_type == "start_input":
            if indegree != 0 or outdegree != 1:
                messages.append(f"start_input node {node_id} requires indegree=0 and outdegree=1")
        elif node_type == "condition":
            handles = {str(edge.get("sourceHandle") or "") for edge in outgoing[node_id]}
            if indegree != 1 or outdegree != 2 or handles != {"yes", "no"}:
                messages.append(f"condition node {node_id} requires one input and yes/no outputs")
        elif node_type == "output":
            if indegree < 1 or outdegree != 0:
                messages.append(f"output node {node_id} is the only allowed merge and has no output edge")
        elif indegree != 1 or outdegree != 1:
            messages.append(f"node {node_id} requires indegree=1 and outdegree=1")

    # Topological order and reachability.
    indegrees = {node_id: len(incoming[node_id]) for node_id in node_map}
    queue = deque(node_id for node_id, degree in indegrees.items() if degree == 0)
    topo: list[str] = []
    while queue:
        current = queue.popleft()
        topo.append(current)
        for edge in outgoing[current]:
            target = str(edge.get("target") or "")
            indegrees[target] -= 1
            if indegrees[target] == 0:
                queue.append(target)
    if len(topo) != len(node_map):
        messages.append("workflow graph contains a cycle")

    start_id = str(starts[0].get("id")) if len(starts) == 1 else ""
    output_id = str(outputs[0].get("id")) if len(outputs) == 1 else ""
    reachable: set[str] = set()
    if start_id:
        stack = [start_id]
        while stack:
            current = stack.pop()
            if current in reachable:
                continue
            reachable.add(current)
            stack.extend(str(edge.get("target") or "") for edge in outgoing[current])
        missing = sorted(set(node_map) - reachable)
        if missing:
            messages.append(f"unreachable nodes: {', '.join(missing)}")
    can_reach_output: set[str] = set()
    if output_id:
        stack = [output_id]
        while stack:
            current = stack.pop()
            if current in can_reach_output:
                continue
            can_reach_output.add(current)
            stack.extend(str(edge.get("source") or "") for edge in incoming[current])
        dead = sorted(set(node_map) - can_reach_output)
        if dead:
            messages.append(f"nodes cannot reach output: {', '.join(dead)}")

    upstream_by_node: dict[str, set[str]] = {}
    for node_id in topo:
        upstream: set[str] = set()
        for edge in incoming[node_id]:
            source = str(edge.get("source") or "")
            upstream.add(source)
            upstream.update(upstream_by_node.get(source, set()))
        upstream_by_node[node_id] = upstream

    if planned_doc_ids is None:
        bound_rows = fetch_all(
            conn,
            "SELECT doc_id FROM skill_kb_bindings WHERE skill_id = %s AND enabled IS TRUE",
            (parent_skill.get("skill_id"),),
        ) if parent_skill.get("skill_id") else []
        bound_doc_ids = {str(row.get("doc_id") or "") for row in bound_rows}
    else:
        bound_doc_ids = {str(item) for item in planned_doc_ids if str(item)}
    # An *empty* frozen map is a legal frozen state (a graph with no skill node),
    # and it must stay distinguishable from "never frozen": collapsing the two
    # would make an already-published Workflow unrunnable.
    raw_existing_frozen = workflow.get("frozen_versions")
    has_existing_frozen = isinstance(raw_existing_frozen, dict)
    existing_frozen_versions = raw_existing_frozen if has_existing_frozen else {}
    frozen_versions: dict[str, dict[str, str]] = {}

    for node_id in topo:
        node = node_map[node_id]
        node_type = str(node.get("type"))
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        _reject_unknown_keys(
            node.get("data"),
            _NODE_DATA_KEYS[node_type],
            context=f"node {node_id} data",
            messages=messages,
        )
        upstream = upstream_by_node.get(node_id, set())
        if node_type == "start_input":
            fields = data.get("fields") if isinstance(data.get("fields"), list) else []
            if not fields:
                messages.append(f"start_input node {node_id} requires fields")
            keys: set[str] = set()
            for field in fields:
                key = str(field.get("key") or "") if isinstance(field, dict) else ""
                if (
                    not isinstance(field, dict)
                    or set(field) - {"key", "label", "type", "required", "description"}
                    or not _FIELD_KEY_RE.fullmatch(key)
                    or key in keys
                    or field.get("type") not in {"text", "number", "boolean", "file"}
                    or not isinstance(field.get("required"), bool)
                ):
                    messages.append(f"start_input node {node_id} has invalid input field")
                keys.add(key)
        elif node_type == "knowledge_retrieval":
            _value_ref(data.get("query_ref"), owner_node_id=node_id, upstream=upstream, messages=messages)
            raw_doc_ids = data.get("doc_ids")
            if not isinstance(raw_doc_ids, list):
                messages.append(f"knowledge_retrieval node {node_id} requires doc_ids array")
                raw_doc_ids = []
            doc_ids = [str(item or "").strip() for item in raw_doc_ids if str(item or "").strip()]
            if not doc_ids or len(doc_ids) != len(set(doc_ids)):
                messages.append(f"knowledge_retrieval node {node_id} requires unique doc_ids")
            if any(doc_id not in bound_doc_ids for doc_id in doc_ids):
                messages.append(f"knowledge_retrieval node {node_id} references docs outside parent bindings")
        elif node_type == "llm":
            prompt = str(data.get("prompt_template") or "")
            if not prompt or len(prompt) > 8000:
                messages.append(f"llm node {node_id} requires prompt_template <= 8000 chars")
            input_refs = data.get("input_refs") if isinstance(data.get("input_refs"), dict) else {}
            if not input_refs:
                messages.append(f"llm node {node_id} requires input_refs")
            for key, ref in input_refs.items():
                if not _FIELD_KEY_RE.fullmatch(str(key or "")):
                    messages.append(f"llm node {node_id} has invalid input key")
                _value_ref(ref, owner_node_id=node_id, upstream=upstream, messages=messages)
        elif node_type == "skill":
            child_skill_id = str(data.get("skill_id") or "").strip()
            existing_frozen = existing_frozen_versions.get(node_id)
            if not freeze_versions and has_existing_frozen and not isinstance(existing_frozen, dict):
                # The graph carries a frozen map, so every skill node must already
                # be pinned. Silently re-resolving to the latest published child
                # here would retarget a frozen Workflow at publish time.
                messages.append(f"skill node {node_id} is missing its frozen child version")
                continue
            child = (
                _accessible_frozen_child(
                    conn,
                    frozen=existing_frozen,
                    user_id=user_id,
                    is_admin=is_admin,
                )
                if not freeze_versions and isinstance(existing_frozen, dict)
                else _latest_accessible_child(
                    conn,
                    skill_id=child_skill_id,
                    user_id=user_id,
                    is_admin=is_admin,
                ) if child_skill_id else None
            )
            if child is None:
                messages.append(f"skill node {node_id} references an inaccessible or non-published skill")
                continue
            if str(child.get("skill_id") or "") != child_skill_id:
                messages.append(f"skill node {node_id} frozen skill does not match definition")
                continue
            mapping = data.get("input_mapping") if isinstance(data.get("input_mapping"), dict) else {}
            declared, required = _schema_fields(child.get("input_schema_json"))
            if set(mapping) - declared:
                messages.append(f"skill node {node_id} maps undeclared child inputs")
            if required - set(mapping):
                messages.append(f"skill node {node_id} misses required child inputs")
            for ref in mapping.values():
                _value_ref(ref, owner_node_id=node_id, upstream=upstream, messages=messages)
            if freeze_versions:
                frozen_versions[node_id] = {
                    "skill_id": child_skill_id,
                    "skill_version_id": str(child["skill_version_id"]),
                    "version_label": str(child.get("version_label") or ""),
                    "frozen_at": utc_now_iso(),
                }
        elif node_type == "condition":
            _value_ref(data.get("left"), owner_node_id=node_id, upstream=upstream, messages=messages)
            operator = str(data.get("operator") or "")
            if operator not in CONDITION_OPERATORS:
                messages.append(f"condition node {node_id} has invalid operator: {operator}")
            right = data.get("right")
            if isinstance(right, dict):
                _value_ref(right, owner_node_id=node_id, upstream=upstream, messages=messages)
            elif isinstance(right, (list, tuple, set)):
                messages.append(f"condition node {node_id} requires scalar right")
            elif operator != "exists" and "right" not in data:
                messages.append(f"condition node {node_id} requires right")
        elif node_type == "output":
            fields = data.get("fields") if isinstance(data.get("fields"), list) else []
            primary_count = sum(1 for field in fields if isinstance(field, dict) and field.get("primary") is True)
            if not fields or primary_count != 1:
                messages.append(f"output node {node_id} requires fields and exactly one primary")
            keys: set[str] = set()
            for field in fields:
                if not isinstance(field, dict):
                    messages.append(f"output node {node_id} has invalid field")
                    continue
                if set(field) - {"key", "label", "sources", "required", "primary"}:
                    messages.append(f"output node {node_id} field contains unsupported fields")
                key = str(field.get("key") or "")
                if not _FIELD_KEY_RE.fullmatch(key) or key in keys:
                    messages.append(f"output node {node_id} has invalid or duplicate key: {key}")
                if not isinstance(field.get("required"), bool) or not isinstance(field.get("primary"), bool):
                    messages.append(f"output node {node_id} field flags must be boolean")
                keys.add(key)
                refs = field.get("sources") if isinstance(field.get("sources"), list) else []
                if not refs:
                    messages.append(f"output field {key} requires sources")
                for ref in refs:
                    _value_ref(ref, owner_node_id=node_id, upstream=upstream, messages=messages)

    # Required and primary output fields must have exactly one source on every
    # possible branch path; otherwise runtime selection would be ambiguous.
    all_paths: list[list[str]] = []
    if start_id and output_id and len(topo) == len(node_map):
        def walk(current: str, path: list[str]) -> None:
            if current == output_id:
                all_paths.append([*path, current])
                return
            for edge in outgoing[current]:
                walk(str(edge.get("target") or ""), [*path, current])
        walk(start_id, [])
    if output_id:
        output_data = node_map.get(output_id, {}).get("data") or {}
        for field in output_data.get("fields") or []:
            if not isinstance(field, dict) or not (field.get("required") or field.get("primary")):
                continue
            source_nodes = [str(ref.get("node_id") or "") for ref in (field.get("sources") or []) if isinstance(ref, dict)]
            for path in all_paths:
                count = sum(1 for source_node in source_nodes if source_node in path)
                if count != 1:
                    messages.append(
                        f"output field {field.get('key')} must resolve exactly once on every path"
                    )
                    break

    if freeze_versions:
        workflow["frozen_versions"] = frozen_versions if not messages else None
    else:
        # Keep the frozen map byte-identical, including a legal empty one.
        workflow["frozen_versions"] = existing_frozen_versions if has_existing_frozen else None
    return ("pass" if not messages else "error"), messages, workflow
