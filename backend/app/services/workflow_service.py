from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
import re
from typing import Any

from app.core.database import fetch_all, fetch_one, utc_now_iso

WORKFLOW_FORMAT = "workflow_v1"
_ALLOWED_NODE_TYPES = frozenset({"start", "end", "condition", "skill"})
_WORKFLOW_OUTPUT_KEY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
_WORKFLOW_TEMPLATE_REFERENCE_PATTERN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def normalize_workflow_definition(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        data = deepcopy(raw)
    else:
        data = {}
    data.setdefault("format", WORKFLOW_FORMAT)
    data.setdefault("nodes", [])
    data.setdefault("edges", [])
    if "frozen_versions" not in data:
        data["frozen_versions"] = None
    return data


def validate_workflow_definition(
    conn: Any,
    *,
    parent_skill: dict,
    workflow_definition: dict[str, Any],
) -> tuple[str, list[str], dict[str, Any]]:
    workflow = normalize_workflow_definition(workflow_definition)
    messages: list[str] = []

    if workflow.get("format") != WORKFLOW_FORMAT:
        messages.append(f"workflow.format must be '{WORKFLOW_FORMAT}'")

    nodes = workflow.get("nodes")
    edges = workflow.get("edges")
    if not isinstance(nodes, list):
        messages.append("workflow.nodes must be a list")
        nodes = []
    if not isinstance(edges, list):
        messages.append("workflow.edges must be a list")
        edges = []

    node_ids: set[str] = set()
    node_map: dict[str, dict[str, Any]] = {}
    incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for node in nodes:
        if not isinstance(node, dict):
            messages.append("workflow.nodes items must be objects")
            continue
        node_id = str(node.get("id") or "").strip()
        node_type = str(node.get("type") or "").strip()
        if not node_id:
            messages.append("node.id is required")
            continue
        if node_id in node_ids:
            messages.append(f"duplicate node id: {node_id}")
            continue
        if node_type not in _ALLOWED_NODE_TYPES:
            messages.append(f"node {node_id} has invalid type: {node_type}")
            continue
        node_ids.add(node_id)
        node_map[node_id] = node

    for edge in edges:
        if not isinstance(edge, dict):
            messages.append("workflow.edges items must be objects")
            continue
        source = str(edge.get("source") or "").strip()
        target = str(edge.get("target") or "").strip()
        if not source or not target:
            messages.append("edge.source and edge.target are required")
            continue
        if source not in node_map or target not in node_map:
            messages.append(f"edge references missing node: {source} -> {target}")
            continue
        outgoing[source].append(edge)
        incoming[target].append(edge)

    if messages:
        return "error", messages, workflow

    start_nodes = [node for node in node_map.values() if node["type"] == "start"]
    end_nodes = [node for node in node_map.values() if node["type"] == "end"]
    if len(start_nodes) != 1:
        messages.append("workflow must contain exactly one start node")
    if not end_nodes:
        messages.append("workflow must contain at least one end node")

    for node_id, node in node_map.items():
        node_type = node["type"]
        indegree = len(incoming.get(node_id, []))
        out_edges = outgoing.get(node_id, [])
        outdegree = len(out_edges)

        if node_type == "start":
            if indegree != 0:
                messages.append(f"start node {node_id} cannot have incoming edges")
            if outdegree != 1:
                messages.append(f"start node {node_id} must have exactly one outgoing edge")
        elif node_type == "end":
            if indegree < 1:
                messages.append(f"end node {node_id} must have at least one incoming edge")
            if outdegree != 0:
                messages.append(f"end node {node_id} cannot have outgoing edges")
        elif node_type == "condition":
            if indegree != 1:
                messages.append(f"condition node {node_id} must have exactly one incoming edge")
            if outdegree != 2:
                messages.append(f"condition node {node_id} must have exactly two outgoing edges")
            handles = {str(edge.get("sourceHandle") or "").strip() for edge in out_edges}
            if handles != {"yes", "no"}:
                messages.append(f"condition node {node_id} must have yes/no outgoing handles")
        elif node_type == "skill":
            if indegree != 1:
                messages.append(f"skill node {node_id} must have exactly one incoming edge")
            if outdegree != 1:
                messages.append(f"skill node {node_id} must have exactly one outgoing edge")

    if start_nodes:
        start_id = start_nodes[0]["id"]
        reachable: set[str] = set()
        stack = [start_id]
        while stack:
            current = stack.pop()
            if current in reachable:
                continue
            reachable.add(current)
            for edge in outgoing.get(current, []):
                stack.append(str(edge.get("target") or ""))
        missing = sorted(node_id for node_id in node_map if node_id not in reachable)
        if missing:
            messages.append(f"unreachable nodes exist: {', '.join(missing)}")

    indegree_map = {node_id: len(incoming.get(node_id, [])) for node_id in node_map}
    queue = deque(node_id for node_id, deg in indegree_map.items() if deg == 0)
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for edge in outgoing.get(current, []):
            target = str(edge.get("target") or "")
            indegree_map[target] -= 1
            if indegree_map[target] == 0:
                queue.append(target)
    if visited != len(node_map):
        messages.append("workflow graph contains a cycle")

    parent_scope = str(parent_skill.get("visibility_scope") or "user")
    output_key_owners: dict[str, str] = {}
    for node_id, node in node_map.items():
        if node["type"] != "skill":
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        child_skill_id = str(data.get("skill_id") or "").strip()
        input_mode = str(data.get("input_mode") or "prev_output").strip()
        output_key = str(data.get("output_key") or "").strip()
        if not child_skill_id:
            messages.append(f"skill node {node_id} is missing data.skill_id")
            continue
        if input_mode not in {"prev_output", "template"}:
            messages.append(f"skill node {node_id} has invalid input_mode: {input_mode}")
        if input_mode == "template" and not str(data.get("input_template") or "").strip():
            messages.append(f"skill node {node_id} enables template input but data.input_template is empty")
        if output_key:
            if not _WORKFLOW_OUTPUT_KEY_PATTERN.fullmatch(output_key):
                messages.append(f"skill node {node_id} has invalid output_key: {output_key}")
            elif output_key in output_key_owners:
                messages.append(f"workflow output_key must be unique: {output_key}")
            else:
                output_key_owners[output_key] = node_id
        child = _get_latest_published_child(conn, child_skill_id)
        if not child:
            messages.append(f"skill node {node_id} references a skill without published version: {child_skill_id}")
            continue
        if str(child.get("status") or "").strip() == "archived":
            messages.append(f"skill node {node_id} references archived skill: {child_skill_id}")
        if str(child.get("runtime_mode") or "default").strip() == "workflow":
            messages.append(f"skill node {node_id} cannot reference workflow skill: {child_skill_id}")
        if parent_scope == "system" and str(child.get("visibility_scope") or "user") != "system":
            messages.append(f"system workflow cannot reference non-system child skill: {child_skill_id}")

    upstream_cache: dict[str, set[str]] = {}
    for node_id, node in node_map.items():
        if node["type"] != "skill":
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        input_mode = str(data.get("input_mode") or "prev_output").strip()
        if input_mode != "template":
            continue
        template = str(data.get("input_template") or "")
        allowed_upstream = _collect_workflow_upstream_node_ids(node_id, incoming, upstream_cache)
        for reference in _extract_workflow_template_references(template):
            if reference["kind"] == "invalid":
                messages.append(
                    f"skill node {node_id} has unsupported template reference {reference['token']}: {reference['reason']}"
                )
                continue
            if reference["kind"] in {"step", "step_json"}:
                if reference["node_id"] not in allowed_upstream:
                    messages.append(
                        f"skill node {node_id} references a non-upstream node in template: {reference['node_id']}"
                    )
                continue
            if reference["kind"] in {"var", "var_json"}:
                owner_node_id = output_key_owners.get(reference["output_key"])
                if not owner_node_id or owner_node_id not in allowed_upstream:
                    messages.append(
                        f"skill node {node_id} references a non-upstream variable in template: {reference['output_key']}"
                    )

    return ("pass" if not messages else "error"), messages, workflow


def _extract_workflow_template_references(template: str) -> list[dict[str, Any]]:
    references: list[dict[str, Any]] = []
    for match in _WORKFLOW_TEMPLATE_REFERENCE_PATTERN.finditer(template or ""):
        token = match.group(0)
        expression = match.group(1).strip()
        if expression == "prev_output":
            references.append({"kind": "prev_output", "token": token})
            continue

        parts = [part for part in expression.split(".") if part]
        if len(parts) >= 3 and parts[0] == "steps":
            node_id = parts[1]
            field = parts[2]
            if field in {"output", "status", "error"} and len(parts) == 3:
                references.append({"kind": "step", "token": token, "node_id": node_id, "field": field})
                continue
            if field == "json" and len(parts) >= 4:
                references.append({"kind": "step_json", "token": token, "node_id": node_id, "path": parts[3:]})
                continue

        if len(parts) >= 2 and parts[0] == "vars":
            output_key = parts[1]
            if len(parts) == 2:
                references.append({"kind": "var", "token": token, "output_key": output_key})
                continue
            if len(parts) >= 4 and parts[2] == "json":
                references.append({"kind": "var_json", "token": token, "output_key": output_key, "path": parts[3:]})
                continue

        references.append({
            "kind": "invalid",
            "token": token,
            "reason": "only prev_output, steps.<node>.output/status/error, steps.<node>.json.<field>, vars.<name>, vars.<name>.json.<field> are supported",
        })
    return references


def _collect_workflow_upstream_node_ids(
    node_id: str,
    incoming: dict[str, list[dict[str, Any]]],
    cache: dict[str, set[str]],
) -> set[str]:
    if node_id in cache:
        return cache[node_id]

    upstream: set[str] = set()
    for edge in incoming.get(node_id, []):
        source = str(edge.get("source") or "").strip()
        if not source:
            continue
        upstream.add(source)
        upstream.update(_collect_workflow_upstream_node_ids(source, incoming, cache))

    cache[node_id] = upstream
    return upstream


def freeze_workflow_definition(conn: Any, workflow_definition: dict[str, Any]) -> dict[str, Any]:
    workflow = normalize_workflow_definition(workflow_definition)
    frozen_versions: dict[str, dict[str, str]] = {}
    frozen_at = utc_now_iso()

    for node in workflow.get("nodes", []):
        if not isinstance(node, dict) or node.get("type") != "skill":
            continue
        node_id = str(node.get("id") or "").strip()
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        child_skill_id = str(data.get("skill_id") or "").strip()
        child = _get_latest_published_child(conn, child_skill_id)
        if not child:
            raise ValueError(f"workflow child skill has no published version: {child_skill_id}")
        frozen_versions[node_id] = {
            "skill_id": child_skill_id,
            "skill_version_id": str(child["skill_version_id"]),
            "version_label": str(child.get("version_label") or ""),
            "frozen_at": frozen_at,
        }

    workflow["frozen_versions"] = frozen_versions
    return workflow


def assert_child_skill_access(
    conn: Any,
    *,
    frozen_version: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    skill_version_id = str(frozen_version.get("skill_version_id") or "").strip()
    skill_id = str(frozen_version.get("skill_id") or "").strip()
    if not skill_version_id or not skill_id:
        raise ValueError("workflow child frozen version is invalid")

    child = fetch_one(
        conn,
        """
        SELECT sv.*, s.skill_name, s.status, s.visibility_scope, s.owner_user_id, s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s AND sv.skill_id = %s
        """,
        (skill_version_id, skill_id),
    )
    if not child:
        raise ValueError(f"工作流中的技能版本不存在：{skill_id}")

    if str(child.get("status") or "").strip() != "published":
        raise ValueError(f"工作流中的 {child.get('skill_name') or skill_id} 技能不可用，请编辑工作流")

    if is_admin:
        return child

    owner_id = str(child.get("owner_user_id") or child.get("updated_by") or "system")
    if owner_id == user_id:
        return child

    if str(child.get("visibility_scope") or "user") == "system":
        return child

    install = fetch_one(
        conn,
        """
        SELECT install_id
        FROM skill_installs
        WHERE installed_skill_id = %s
          AND user_id IN ('system', 'default', %s)
          AND status = 'active'
        ORDER BY (user_id = %s) DESC
        LIMIT 1
        """,
        (skill_id, user_id, user_id),
    )
    if install:
        return child

    skill_name = str(child.get("skill_name") or skill_id)
    raise ValueError(f"{skill_name} 技能已卸载或无权访问，请重新安装或编辑工作流")


def list_available_skills_for_workflow(
    conn: Any,
    *,
    scope: str,
    user_id: str,
) -> list[dict[str, Any]]:
    scope_value = str(scope or "user").strip().lower()
    if scope_value not in {"system", "user"}:
        raise ValueError("scope must be 'system' or 'user'")

    filters = [
        "s.execution_profile = 'general_flexible'",
        "s.status = 'published'",
        "NULLIF(BTRIM(s.archived_at), '') IS NULL",
        "latest.runtime_mode != 'workflow'",
    ]
    params: list[Any] = []

    if scope_value == "system":
        filters.append("s.visibility_scope = 'system'")
    else:
        filters.append(
            "("
            "COALESCE(s.owner_user_id, s.updated_by, '') = %s"
            " OR s.visibility_scope = 'system'"
            " OR EXISTS ("
            "   SELECT 1 FROM skill_installs si"
            "   WHERE si.installed_skill_id = s.skill_id"
            "     AND si.user_id IN ('system', 'default', %s)"
            "     AND si.status = 'active'"
            " )"
            ")"
        )
        params.extend([user_id, user_id])

    rows = fetch_all(
        conn,
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (skill_id)
                   skill_id,
                   skill_version_id,
                   version_label,
                   runtime_mode,
                   clinical_intent
            FROM skill_versions
            WHERE is_published = 1
            ORDER BY skill_id, created_at DESC, skill_version_id DESC
        )
        SELECT s.skill_id,
               s.skill_name,
               s.skill_code,
               s.visibility_scope,
               latest.runtime_mode,
               latest.skill_version_id AS latest_published_version_id,
               latest.version_label AS latest_version_label,
               latest.clinical_intent
        FROM skills s
        JOIN latest ON latest.skill_id = s.skill_id
        WHERE {' AND '.join(filters)}
        ORDER BY s.updated_at DESC, s.skill_name ASC
        """,
        tuple(params),
    )
    return [dict(row) for row in rows]


def _get_latest_published_child(conn: Any, skill_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id,
               s.skill_name,
               s.status,
               s.visibility_scope,
               sv.skill_version_id,
               sv.version_label,
               sv.runtime_mode
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s
          AND sv.is_published = 1
        ORDER BY sv.created_at DESC, sv.skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )
