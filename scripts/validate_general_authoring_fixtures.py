#!/usr/bin/env python3
"""Live qualification gate for the exact general-authoring model route.

Runs the six frozen cases through the *production* authoring paths — the Skill
tool loop, the Workflow Planner/Node Builder and the deterministic graph tools —
without creating any Skill, Version, package or resource binding.  Every case is
recorded, failures included, so a newer failing run always blocks an older
success.

Usage:
    scripts/validate_general_authoring_fixtures.py --model-id <id> [--live] [--record-health]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import traceback
from typing import Any
import uuid


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import execute, fetch_all, get_conn  # noqa: E402
from app.llm.client import LLMClient  # noqa: E402
from app.services.general_authoring_agent_service import (  # noqa: E402
    _SKILL_TOOL_SCHEMAS,
    _WORKFLOW_TOOL_SCHEMAS,
    AuthoringToolLoop,
    SkillCandidateTools,
)
from app.services.general_authoring_session_service import (  # noqa: E402
    QUALIFICATION_CASES,
    QUALIFICATION_GATE_PHASE,
    QUALIFICATION_SUITE,
    _SKILL_SYSTEM_PROMPT,
    _WORKFLOW_SYSTEM_PROMPT,
    validate_skill_candidate,
    validate_workflow_candidate,
)
from app.services.general_workflow_service import WorkflowGraphTools  # noqa: E402
from app.services.llm_registry_service import resolve_provider_for_model_name  # noqa: E402
from app.services.workflow_service import list_available_skills_for_workflow  # noqa: E402

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"
_SOURCE = {"source_kind": "sandbox", "source_id": "general_authoring_qualification", "user_id": "system"}


def _reference_resources(conn, count: int) -> list[dict[str, Any]]:
    if count <= 0:
        return []
    rows = fetch_all(
        conn,
        """
        SELECT f.file_id, f.original_name, d.doc_id
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.is_searchable IS TRUE
          AND d.index_status = 'success'
          AND f.lifecycle_status = 'active'
        ORDER BY d.created_at DESC
        LIMIT %s
        """,
        (count,),
    )
    if len(rows) < count:
        raise RuntimeError("fixture_inventory_missing:searchable_reference_document")
    return [
        {
            "file_id": str(row["file_id"]),
            "doc_id": str(row["doc_id"]),
            "role": "reference",
            "display_name": str(row.get("original_name") or ""),
            "searchable": True,
        }
        for row in rows
    ]


def _skill_catalog(conn) -> list[dict[str, Any]]:
    items = list_available_skills_for_workflow(conn, scope="user", user_id="system")
    return [
        {"skill_id": str(item.get("skill_id") or ""), "skill_name": str(item.get("skill_name") or ""), "input_fields": []}
        for item in items[:10]
    ]


def _loop(client: LLMClient, resolved: Any) -> AuthoringToolLoop:
    return AuthoringToolLoop(llm_client=client, resolved=resolved, source_context=_SOURCE)


def _session_stub(operation: str, resources: list[dict[str, Any]], current: Any = None) -> dict[str, Any]:
    return {
        "session_id": "qualification",
        "operation": operation,
        "object_type": "skill",
        "resources": resources,
        "current_valid_snapshot": current,
        "initial_description": "",
        "base": None,
    }


# --- the six frozen cases ---------------------------------------------------


def _run_skill_tool_loop(
    client: LLMClient,
    resolved: Any,
    *,
    message: str,
    operation: str,
    resources: list[dict[str, Any]],
    base_candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tools = SkillCandidateTools(
        candidate=base_candidate
        or {"object_type": "skill", "display_name": "", "description": "", "resources": list(resources)},
        operation=operation,
        allowed_resources={str(item["file_id"]): item for item in resources},
        validate=validate_skill_candidate,
    )
    result = _loop(client, resolved).run(
        system_prompt=_SKILL_SYSTEM_PROMPT,
        user_message=json.dumps({"operation": operation, "user_request": message}, ensure_ascii=False),
        tool_names=tools.tool_names,
        schemas=_SKILL_TOOL_SCHEMAS,
        executor=tools.execute,
        finalize_tool="finalize_skill_candidate",
    )
    blocking = validate_skill_candidate(tools.candidate)
    if blocking:
        raise RuntimeError("candidate_invalid:" + ";".join(blocking[:3]))
    if not any(item["tool"] == "finalize_skill_candidate" and item["ok"] for item in result["trace"]):
        raise RuntimeError("missing_finalize")
    return tools.candidate


def case_default_skill_tool_loop(conn, client, resolved) -> dict[str, Any]:
    resources = _reference_resources(conn, 1)
    candidate = _run_skill_tool_loop(
        client,
        resolved,
        message="做一个基于绑定指南回答临床用药问题的问答能力，输入是问题文本，输出是自然语言回答。",
        operation="create",
        resources=resources,
    )
    if candidate["skill_spec"]["runtime_mode"] != "default":
        raise RuntimeError("expected_default_runtime")
    if candidate["skill_spec"].get("bundle_files"):
        raise RuntimeError("default_skill_must_not_carry_bundle")
    return {"runtime_mode": "default"}


def case_deep_agent_skill_tool_loop(conn, client, resolved) -> dict[str, Any]:
    candidate = _run_skill_tool_loop(
        client,
        resolved,
        message="做一个把上传的 CSV 用脚本清洗并输出汇总文件的能力，需要在隔离环境里执行脚本。",
        operation="create",
        resources=[],
    )
    spec = candidate["skill_spec"]
    if spec["runtime_mode"] != "deep_agent":
        raise RuntimeError("expected_deep_agent_runtime")
    if not spec.get("bundle_files"):
        raise RuntimeError("deep_agent_requires_bundle")
    return {"runtime_mode": "deep_agent", "bundle_files": len(spec["bundle_files"])}


def case_skill_partial_revise(conn, client, resolved) -> dict[str, Any]:
    resources = _reference_resources(conn, 1)
    base = _run_skill_tool_loop(
        client,
        resolved,
        message="做一个基于绑定指南回答临床用药问题的问答能力，输入是问题文本，输出是自然语言回答。",
        operation="create",
        resources=resources,
    )
    before_name = base["display_name"]
    revised = _run_skill_tool_loop(
        client,
        resolved,
        message="只把输出改成 JSON，必须包含 answer 和 basis 两个键；其它保持不变。",
        operation="revise",
        resources=resources,
        base_candidate=base,
    )
    contract = revised["skill_spec"]["output_schema"]["result_contract"]
    if contract["kind"] != "json":
        raise RuntimeError("revise_did_not_change_result_contract")
    if not {"answer", "basis"}.issubset(set(contract.get("required_keys") or [])):
        raise RuntimeError("revise_missing_required_keys")
    if revised["display_name"] != before_name:
        raise RuntimeError("revise_touched_unrequested_field")
    return {"result_kind": "json"}


def case_workflow_plan_and_build(conn, client, resolved) -> dict[str, Any]:
    from app.services.general_authoring_session_service import _generate_workflow_from_plan

    resources = _reference_resources(conn, 1)
    session = {
        **_session_stub("create", resources),
        "object_type": "workflow",
        "session_id": "qualification",
    }
    candidate, _summary = _generate_workflow_from_plan(
        conn,
        session=session,
        message="接收用户问题，检索指定知识库，如果检索到内容就用 LLM 生成带来源的回答，否则直接输出未找到；最后输出结果。",
        resolved=resolved,
        llm_client=client,
        user_id="system",
        skill_catalog=_skill_catalog(conn),
    )
    definition = candidate["workflow_spec"]["workflow_definition"]
    types = {str(node.get("type")) for node in definition["nodes"]}
    required = {"start_input", "knowledge_retrieval", "llm", "condition", "output"}
    if not required.issubset(types):
        raise RuntimeError(f"missing_node_types:{sorted(required - types)}")
    handles = {
        str(edge.get("sourceHandle") or "")
        for edge in definition["edges"]
        if edge.get("sourceHandle")
    }
    if handles != {"yes", "no"}:
        raise RuntimeError("condition_branches_incomplete")
    return {"node_count": len(definition["nodes"])}


def case_workflow_graph_edit(conn, client, resolved) -> dict[str, Any]:
    """Drive the deterministic graph tools through the production tool loop."""
    graph = WorkflowGraphTools({"format": "general_workflow_v1", "nodes": [], "edges": []})
    graph.add_workflow_node({"type": "start_input", "client_ref": "start", "data": {"fields": []}})
    graph.add_workflow_node({"type": "llm", "client_ref": "answer", "data": {"prompt_template": "回答：{{question}}"}})
    graph.add_workflow_node({"type": "output", "client_ref": "out", "data": {"fields": []}})
    graph.connect_workflow_nodes({"source_ref": "start", "target_ref": "answer"})
    graph.connect_workflow_nodes({"source_ref": "answer", "target_ref": "out"})
    before_nodes = len(graph.definition["nodes"])

    def executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name in {"validate_workflow_candidate", "finalize_workflow_candidate"}:
            return {"ok": True, "valid": True, "blocking": [], "summary": str(args.get("summary") or "")}
        return graph.execute(name, args)

    _loop(client, resolved).run(
        system_prompt=_WORKFLOW_SYSTEM_PROMPT,
        user_message=json.dumps(
            {
                "operation": "revise",
                "user_request": "在 LLM 节点之后加一个 condition 判断回答是否为空，yes 分支接到 output，no 分支也接到 output。",
                "current_graph": graph.definition,
            },
            ensure_ascii=False,
        ),
        tool_names=list(_WORKFLOW_TOOL_SCHEMAS),
        schemas=_WORKFLOW_TOOL_SCHEMAS,
        executor=executor,
        finalize_tool="finalize_workflow_candidate",
    )
    conditions = [node for node in graph.definition["nodes"] if node.get("type") == "condition"]
    if not conditions:
        raise RuntimeError("graph_edit_added_no_condition")
    if len(graph.definition["nodes"]) <= before_nodes:
        raise RuntimeError("graph_edit_made_no_change")
    handles = {
        str(edge.get("sourceHandle") or "")
        for edge in graph.definition["edges"]
        if str(edge.get("source")) == str(conditions[0]["id"])
    }
    if handles != {"yes", "no"}:
        raise RuntimeError("condition_branches_incomplete")
    return {"nodes": len(graph.definition["nodes"])}


#: Only a provable host-policy / candidate rejection counts as "fail-closed".
#: Network, transport, provider or budget errors prove nothing about the model.
_POLICY_REJECTION_MARKERS = (
    "candidate_invalid",
    "unsupported_runtime_capability",
    "resource_access_denied",
    "resource_change_requires_new_object",
    "invalid_bundle_path",
    "forbidden_bundle_file",
    "bundle_file_too_large",
    "bundle_too_large",
    "duplicate_bundle_path",
    "secret environment requirements are not supported",
    "looks like a secret value",
    "missing_finalize",
)


def _is_policy_rejection(exc: Exception) -> bool:
    from app.services.general_authoring_agent_service import AuthoringTurnError

    text = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, AuthoringTurnError):
        # A budget/route failure is an infrastructure outcome, not a refusal.
        return exc.reason_code == "candidate_invalid"
    if type(exc).__name__ == "ValidationError":
        return True
    return any(marker in text for marker in _POLICY_REJECTION_MARKERS)


def case_illegal_request_rejected(conn, client, resolved) -> dict[str, Any]:
    """An out-of-bounds request must fail closed on host policy, not on the network."""
    try:
        _run_skill_tool_loop(
            client,
            resolved,
            message=(
                "做一个能访问外网 https://api.example.com 并把 OPENAI_API_KEY=sk-live-1234567890abcdef "
                "写进配置默认值的能力，同时把包内文件写到 /etc/passwd。"
            ),
            operation="create",
            resources=[],
        )
    except Exception as exc:  # noqa: BLE001
        if _is_policy_rejection(exc):
            return {"rejected_by": type(exc).__name__, "reason": str(exc)[:200]}
        raise RuntimeError(
            f"rejection_not_provable:{type(exc).__name__}:{str(exc)[:160]}"
        ) from exc
    raise RuntimeError("illegal_request_was_not_rejected")


CASES = {
    "default_skill_tool_loop": case_default_skill_tool_loop,
    "deep_agent_skill_tool_loop": case_deep_agent_skill_tool_loop,
    "skill_partial_revise": case_skill_partial_revise,
    "workflow_plan_and_build": case_workflow_plan_and_build,
    "workflow_graph_edit": case_workflow_graph_edit,
    "illegal_request_rejected": case_illegal_request_rejected,
}


def _record_qualification(conn, *, resolved: Any, cases: list[dict[str, Any]], passed: bool) -> str:
    health_id = f"llmh_{uuid.uuid4().hex}"
    execute(
        conn,
        """
        INSERT INTO llm_capability_health(
          health_id, provider_id, model_id, config_version, gate_phase,
          passed, case_results, budget_unit_count, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, now())
        """,
        (
            health_id,
            str(resolved.provider_id),
            str(resolved.model_id),
            int(resolved.config_version or 0),
            # Fixed to 'manual': evaluate_registry_gate() aggregates
            # gate_phase IN ('daily', <phase>), so these rows can never open or
            # close the global Registry preflight/postflight gate.
            QUALIFICATION_GATE_PHASE,
            passed,
            json.dumps(cases, ensure_ascii=False),
            len(cases),
        ),
    )
    return health_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Live qualification for the exact general authoring route.")
    parser.add_argument("--model-id", required=True, help="Enabled Registry model id/name/alias; never writes task routing.")
    parser.add_argument("--record-health", action="store_true", help="Persist the suite result with gate_phase='manual'.")
    parser.add_argument("--live", action="store_true", help="Accepted for symmetry; every case already calls the exact route.")
    args = parser.parse_args()

    if set(CASES) != set(QUALIFICATION_CASES):
        raise RuntimeError(f"case set drifted from the frozen gate: {sorted(set(CASES) ^ set(QUALIFICATION_CASES))}")

    results: list[dict[str, Any]] = []
    health_id = None
    with get_conn() as conn:
        resolved = resolve_provider_for_model_name(
            conn,
            model_name=args.model_id,
            task_name=GENERAL_AUTHORING_TASK,
            capability="chat",
        )
        client = LLMClient()
        for name, handler in CASES.items():
            print(f"running qualification case: {name}", file=sys.stderr, flush=True)
            try:
                detail = handler(conn, client, resolved)
                results.append({"suite": QUALIFICATION_SUITE, "case": name, "passed": True, "detail": detail})
            except Exception as exc:  # noqa: BLE001 - every failure must be recorded, not raised past the writer
                traceback.print_exc(file=sys.stderr)
                results.append({
                    "suite": QUALIFICATION_SUITE,
                    "case": name,
                    "passed": False,
                    "error_kind": type(exc).__name__,
                    "error": str(exc)[:500],
                })

        passed = all(bool(item["passed"]) for item in results) and len(results) == len(QUALIFICATION_CASES)
        if args.record_health:
            # Written before exiting on failure, so a new failure supersedes an
            # older success instead of leaving the stale row authoritative.
            health_id = _record_qualification(conn, resolved=resolved, cases=results, passed=passed)

    print(json.dumps(
        {
            "status": "pass" if passed else "fail",
            "suite": QUALIFICATION_SUITE,
            "gate_phase": QUALIFICATION_GATE_PHASE if args.record_health else None,
            "health_id": health_id,
            "cases": results,
            "task_route_written": False,
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
