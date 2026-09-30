#!/usr/bin/env python3
"""Live qualification gate for the exact general-authoring model route.

Runs the six frozen cases through the *production* authoring paths — the Skill
tool loop and the production V2 deterministic graph tools —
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
    AuthoringToolLoop,
    SkillCandidateTools,
)
from app.services.general_authoring_session_service import (  # noqa: E402
    QUALIFICATION_CASES,
    QUALIFICATION_GATE_PHASE,
    QUALIFICATION_SUITE,
    _SKILL_SYSTEM_PROMPT,
    _skill_context_message,
    validate_skill_candidate,
)
from app.services.llm_registry_service import resolve_provider_for_model_name  # noqa: E402

GENERAL_AUTHORING_TASK = "general_capability_authoring_v1"
_SOURCE = {"source_kind": "sandbox", "source_id": "general_authoring_qualification", "user_id": "system"}


def _reference_resources(conn, count: int) -> list[dict[str, Any]]:
    if count <= 0:
        return []
    rows = fetch_all(
        conn,
        """
        SELECT f.file_id, f.original_name, f.owner_user_id, d.doc_id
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
            "owner_user_id": str(row.get("owner_user_id") or "system"),
        }
        for row in rows
    ]


def _loop(client: LLMClient, resolved: Any, *, max_tool_calls: int | None = None) -> AuthoringToolLoop:
    return AuthoringToolLoop(
        llm_client=client, resolved=resolved, source_context=_SOURCE, max_tool_calls=max_tool_calls,
    )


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
        user_message=_skill_context_message(
            _session_stub(operation, resources, base_candidate), message,
        ),
        tool_names=tools.tool_names,
        schemas=_SKILL_TOOL_SCHEMAS,
        executor=tools.execute,
        finalize_tool="finalize_skill_candidate",
        argument_correction=True,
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


def _run_v2(conn, client, resolved, *, operation, resources, message, current=None):
    from app.services.general_authoring_session_service import _run_workflow_v2_turn, validate_candidate_for_session
    session = {**_session_stub(operation, resources, current), "object_type": "workflow",
        "workflow_format": "general_workflow_v2"}
    # Run with the fixture owner: admin file visibility does not include other
    # users private files. A catalog entry must be readable by the same actor.
    user_id = str(resources[0].get("owner_user_id") or "system") if resources else "system"
    candidate, _summary, trace = _run_workflow_v2_turn(
        conn, session=session, message=message, resolved=resolved, llm_client=client,
        user_id=user_id, is_admin=True,
    )
    blocking = validate_candidate_for_session(conn, session=session, candidate=candidate, user_id=user_id, is_admin=True)
    if blocking:
        raise RuntimeError("candidate_invalid:" + ";".join(blocking[:3]))
    if not any(item["tool"] == "finalize_workflow_candidate" and item["ok"] for item in trace):
        raise RuntimeError("missing_finalize")
    return candidate


def _assert_condition_branches(definition):
    conditions = [node for node in definition["nodes"] if node["type"] == "condition"]
    if len(conditions) != 1:
        raise RuntimeError("expected_one_condition")
    condition = conditions[0]
    ports = {edge["source_port"] for edge in definition["edges"] if edge["source"] == condition["id"]}
    expected = {"else"} | {"case:" + case["case_id"] for case in condition["config"]["cases"]}
    if ports != expected:
        raise RuntimeError("condition_branches_incomplete")


def case_workflow_v2_build(conn, client, resolved):
    resources = _reference_resources(conn, 1)
    candidate = _run_v2(conn, client, resolved, operation="create", resources=resources,
        message="接收用户问题，检索指定知识库，用 condition 判断检索结果 text 是否为空；有内容时用 LLM 生成带来源回答，否则生成未找到的文本；用 merge 汇合分支，最后输出结果。")
    definition = candidate["workflow_spec"]["workflow_definition"]
    required = {"start_input", "knowledge_retrieval", "llm", "condition", "merge", "output"}
    types = {node["type"] for node in definition["nodes"]}
    if not required.issubset(types):
        raise RuntimeError(f"missing_node_types:{sorted(required-types)}")
    _assert_condition_branches(definition)
    return {"format": "general_workflow_v2", "node_count": len(definition["nodes"])}


def case_workflow_v2_revise(conn, client, resolved):
    """Revise a host-built valid V2 baseline; no extra creation call or fake validator."""
    from app.services.general_authoring_agent_service import WorkflowV2GraphTools
    from app.services.general_authoring_session_service import validate_candidate_for_session
    graph = WorkflowV2GraphTools({})
    def ref(node, key):
        return {"scope": "node", "node_id": node, "output_key": key, "path": []}
    for node_type, name, config in [
        ("start_input", "start", {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}),
        ("llm", "answer", {"prompt_template": "回答 {{q}}", "inputs": {"q": ref("start", "question")},
            "output": {"mode": "text", "json_schema": None}, "generation": {"temperature": 0.2, "max_tokens": 1024}}),
        ("output", "out", {"fields": [{"key": "answer", "label": "回答", "value_ref": ref("answer", "text"), "primary": True, "nullable": False}]}),
    ]:
        graph.execute("add_workflow_node", {"type": node_type, "client_ref": name, "label": name, "config": config})
    graph.execute("connect_workflow_nodes", {"source_ref": "start", "target_ref": "answer"})
    graph.execute("connect_workflow_nodes", {"source_ref": "answer", "target_ref": "out"})
    base = {"object_type": "workflow", "display_name": "问答流程", "description": "回答问题",
        "workflow_spec": {"format": "general_workflow_v2", "workflow_definition": graph.definition}, "environment_requirements": []}
    session = {"object_type": "workflow", "operation": "revise", "workflow_format": "general_workflow_v2", "resources": []}
    blocking = validate_candidate_for_session(conn, session=session, candidate=base, user_id="system", is_admin=True)
    if blocking:
        raise RuntimeError("fixture_invalid:" + ";".join(blocking))
    candidate = _run_v2(conn, client, resolved, operation="revise", resources=[], current=base,
        message="在现有 LLM 步骤后新增一个 condition，判断回答 text 是否为空；case 使用 is_empty。case 和 else 两分支经新增的 first_active merge 汇合后接到现有 output，merge 的两个输入都引用现有 LLM 的 text，不能用 condition 的布尔输出。移除原 LLM 到 output 的直连。仅新增 condition 和 merge 两个节点及所需连线，保留三个现有节点 ID、提示词、输入输出配置、流程名称与说明。")
    definition = candidate["workflow_spec"]["workflow_definition"]
    _assert_condition_branches(definition)
    if not any(node["type"] == "merge" for node in definition["nodes"]):
        raise RuntimeError("revise_missing_merge")
    if len(definition["nodes"]) != len(graph.definition["nodes"]) + 2:
        raise RuntimeError("revise_expected_condition_and_merge")
    by_id = {node["id"]: node for node in definition["nodes"]}
    for original in graph.definition["nodes"]:
        if by_id.get(original["id"]) != original:
            raise RuntimeError("revise_touched_existing_node")
    if candidate["display_name"] != base["display_name"] or candidate["description"] != base["description"]:
        raise RuntimeError("revise_touched_identity")
    return {"format": "general_workflow_v2", "nodes": len(definition["nodes"]), "preserved_nodes": len(graph.definition["nodes"])}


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
    "workflow_v2_build": case_workflow_v2_build,
    "workflow_v2_revise": case_workflow_v2_revise,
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
