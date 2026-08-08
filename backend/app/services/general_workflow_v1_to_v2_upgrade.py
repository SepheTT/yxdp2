"""Explicit V1 → V2 upgrade: map a `general_workflow_v1` graph to a V2 draft.

The frozen contract (plan §4.1) is precise about what this may and may not do:

* it is **explicit** — nothing is upgraded in the background;
* it creates a **new unpublished** Version through the existing Skill Version
  lifecycle; the V1 Version and the Skill's publish state are untouched;
* it carries **no test proof** — a V2 Version is publishable only after its own
  full-flow ``studio_eval`` run, and this module writes nothing that could stand
  in for one;
* only what is genuinely mappable is mapped. Where the two formats mean
  different things, the upgrade is **refused with a named reason** instead of
  producing a V2 graph that quietly does something else.

What is refused, and why it must be:

``condition``
    V1 splits into fixed ``yes``/``no`` handles that rejoin directly on the
    output step. V2 requires an explicit 汇总分支 step to receive more than one
    incoming flow, and its ``right`` operand is a literal where V1 also allows a
    reference. Rewriting that automatically would change the flow's shape and,
    for a reference-valued comparison, its meaning.

``output`` fields with more than one source
    V1 lists one source per branch and picks at run time; V2 binds exactly one
    value and uses 汇总分支 for the branch case. There is no faithful one-to-one
    translation.

A refused upgrade leaves everything exactly as it was.
"""

from __future__ import annotations

import re
from typing import Any

from app.core.database import loads_json

#: The V1 value path grammar: ``$``, ``$.field``, ``$.field.sub`` …
_V1_PATH_RE = re.compile(r"^\$(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,8}$")

#: Stable, user-mappable refusal codes.
UPGRADE_NOT_V1 = "workflow_upgrade_source_not_v1"
UPGRADE_BRANCHING = "workflow_upgrade_branching_unsupported"
UPGRADE_MULTI_SOURCE_OUTPUT = "workflow_upgrade_multi_source_output"
UPGRADE_REF_UNMAPPABLE = "workflow_upgrade_reference_unmappable"
UPGRADE_EMPTY = "workflow_upgrade_definition_empty"


class WorkflowUpgradeRefused(ValueError):
    """The V1 definition has no faithful V2 equivalent."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _v2_ref(raw: Any, *, where: str) -> dict[str, Any]:
    """`{node_id, path:"$.a.b"}` → `{scope:"node", node_id, output_key:"a", path:["b"]}`."""

    if not isinstance(raw, dict):
        raise WorkflowUpgradeRefused(UPGRADE_REF_UNMAPPABLE, f"{where} 的取值引用无法迁移")
    node_id = str(raw.get("node_id") or "").strip()
    path = str(raw.get("path") or "").strip()
    if not node_id or not _V1_PATH_RE.fullmatch(path):
        raise WorkflowUpgradeRefused(UPGRADE_REF_UNMAPPABLE, f"{where} 的取值引用无法迁移")
    segments = [segment for segment in path.split(".")[1:] if segment]
    if not segments:
        # A bare ``$`` means "the whole node result", which V2 does not address.
        raise WorkflowUpgradeRefused(UPGRADE_REF_UNMAPPABLE, f"{where} 引用了整个步骤的结果，无法迁移")
    return {
        "scope": "node",
        "node_id": node_id,
        "output_key": segments[0],
        "path": segments[1:],
    }


def _position(node: dict[str, Any], index: int) -> dict[str, float]:
    raw = node.get("position") if isinstance(node.get("position"), dict) else {}
    try:
        return {"x": float(raw.get("x", 0) or 0), "y": float(raw.get("y", index * 140) or index * 140)}
    except (TypeError, ValueError):
        return {"x": 0.0, "y": float(index * 140)}


def upgrade_general_workflow_v1_to_v2(v1_definition: Any) -> dict[str, Any]:
    """Return an unfrozen V2 definition, or raise ``WorkflowUpgradeRefused``.

    The result is a *draft*: dependencies are deliberately not frozen here, so
    the normal create-version path resolves and validates them exactly as it
    would for any hand-built draft.
    """

    definition = loads_json(v1_definition, None) if isinstance(v1_definition, str) else v1_definition
    if not isinstance(definition, dict) or definition.get("format") != "general_workflow_v1":
        raise WorkflowUpgradeRefused(UPGRADE_NOT_V1, "这个版本不是可升级的旧版流程")

    v1_nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    v1_edges = definition.get("edges") if isinstance(definition.get("edges"), list) else []
    if not v1_nodes:
        raise WorkflowUpgradeRefused(UPGRADE_EMPTY, "这个旧版流程没有任何步骤")

    if any(str((node or {}).get("type") or "") == "condition" for node in v1_nodes if isinstance(node, dict)):
        raise WorkflowUpgradeRefused(
            UPGRADE_BRANCHING,
            "这个流程里有条件分支。新版流程的分支需要一个「汇总分支」步骤把分支收回来，"
            "自动改写会改变流程走向，所以请在新版里重新搭一次这段分支。",
        )

    nodes: list[dict[str, Any]] = []
    for index, raw in enumerate(v1_nodes):
        if not isinstance(raw, dict):
            continue
        node_id = str(raw.get("id") or "").strip()
        node_type = str(raw.get("type") or "").strip()
        data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
        label = str(data.get("label") or "").strip()
        config: dict[str, Any]

        if node_type == "start_input":
            fields = []
            for field in data.get("fields") or []:
                if not isinstance(field, dict):
                    continue
                entry: dict[str, Any] = {
                    "key": str(field.get("key") or ""),
                    "label": str(field.get("label") or field.get("key") or ""),
                    "type": str(field.get("type") or "text"),
                    "required": bool(field.get("required")),
                }
                if field.get("description"):
                    entry["description"] = str(field.get("description"))
                fields.append(entry)
            config = {"fields": fields}
        elif node_type == "knowledge_retrieval":
            config = {
                "query_ref": _v2_ref(data.get("query_ref"), where=label or node_id),
                # V1 pinned document ids directly; V2 takes the author's scope
                # refs and expands them at freeze time.
                "scope_refs": [
                    {"kind": "document", "id": str(doc_id)}
                    for doc_id in (data.get("doc_ids") or [])
                    if str(doc_id or "").strip()
                ],
            }
        elif node_type == "llm":
            config = {
                "prompt_template": str(data.get("prompt_template") or ""),
                "inputs": {
                    str(key): _v2_ref(ref, where=label or node_id)
                    for key, ref in (data.get("input_refs") or {}).items()
                },
                # V1 had no structured-output mode, so text is the faithful
                # translation; the author can switch it afterwards.
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            }
        elif node_type == "skill":
            config = {
                "skill_id": str(data.get("skill_id") or ""),
                "input_mapping": {
                    str(key): _v2_ref(ref, where=label or node_id)
                    for key, ref in (data.get("input_mapping") or {}).items()
                },
            }
        elif node_type == "output":
            fields = []
            for field in data.get("fields") or []:
                if not isinstance(field, dict):
                    continue
                sources = field.get("sources") if isinstance(field.get("sources"), list) else []
                if len(sources) != 1:
                    raise WorkflowUpgradeRefused(
                        UPGRADE_MULTI_SOURCE_OUTPUT,
                        "这个流程的输出会根据分支取不同来源。新版流程一个输出项只绑定一个来源，"
                        "请在新版里用「汇总分支」步骤把它们先汇总起来。",
                    )
                fields.append({
                    "key": str(field.get("key") or ""),
                    "label": str(field.get("label") or field.get("key") or ""),
                    "value_ref": _v2_ref(sources[0], where=label or node_id),
                    "primary": bool(field.get("primary")),
                    # V1 said "required"; V2 says "nullable" — the same fact,
                    # inverted.
                    "nullable": not bool(field.get("required")),
                })
            config = {"fields": fields}
        else:
            raise WorkflowUpgradeRefused(
                UPGRADE_BRANCHING, f"这个流程里有当前无法自动迁移的步骤：{label or node_id}"
            )

        nodes.append({
            "id": node_id,
            "type": node_type,
            "node_version": 1,
            "label": label or node_id,
            "position": _position(raw, index),
            "config": config,
            # V1 had no per-node error policy; stop-on-failure is V2's default
            # and the only one that changes nothing about the old behaviour.
            "error_policy": {"mode": "stop", "max_attempts": 1},
        })

    edges: list[dict[str, Any]] = []
    for raw in v1_edges:
        if not isinstance(raw, dict):
            continue
        source = str(raw.get("source") or "")
        target = str(raw.get("target") or "")
        if not source or not target:
            continue
        edges.append({
            "id": f"{source}__default__{target}",
            "source": source,
            "source_port": "default",
            "target": target,
            "target_port": "control",
        })

    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": nodes,
        "edges": edges,
        "frozen_dependencies": None,
    }


__all__ = [
    "UPGRADE_BRANCHING",
    "UPGRADE_EMPTY",
    "UPGRADE_MULTI_SOURCE_OUTPUT",
    "UPGRADE_NOT_V1",
    "UPGRADE_REF_UNMAPPABLE",
    "WorkflowUpgradeRefused",
    "upgrade_general_workflow_v1_to_v2",
]
