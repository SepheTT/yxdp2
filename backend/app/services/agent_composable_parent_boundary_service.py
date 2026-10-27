"""A bounded parent decision on an actual local receipt, in the existing ledger.

Task independence is a model judgment. These checks bind identity, authority,
dependencies and capacity; a verbatim request quote is not a semantic proof.
"""
from __future__ import annotations

from typing import Any

from app.core.database import fetch_all
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_tool_causal_order_service import causally_ordered_tool_rows
from app.services.agent_composable_delivery_service import model_source_availability, source_coverage

VERSION = "default-agent-composable-parent-boundary/v1"
CURRENT_VERSION = "default-agent-composable-parent-boundary/v2"
UNFINISHED = "已保留本次资料结果；其余请求尚未完成，请补充或确认后继续。"


def enabled(invocation: dict) -> bool:
    return (invocation.get("frozen_target_json") or {}).get("composable_parent_boundary_version") in {VERSION, CURRENT_VERSION}


def _error(code: str):
    from app.services.agent_controlled_excerpt_tool_service import AgentControlledExcerptToolError
    raise AgentControlledExcerptToolError("agent_composable_parent_boundary_" + code, status_code=409)


def _rows(conn: Any, invocation: dict) -> list[dict]:
    return causally_ordered_tool_rows(conn, run_id=str(invocation["run_id"]),
        attempt_id=str(invocation["attempt_id"]), exclude_invocation_id=str(invocation["invocation_id"]))


def authority(conn: Any, invocation: dict) -> dict | None:
    if not enabled(invocation):
        return None
    for row in reversed(_rows(conn, invocation)):
        result = row.get("result_json") or {}
        if "parent_boundary" not in result and "parent_decision" not in result:
            continue
        state = result.get("_host_state") or {}
        if row.get("status") != "succeeded" or row.get("effect_committed") is not True or canonical_sha256(state) != result.get("_host_state_hash"):
            _error("receipt_invalid")
        key = "parent_decision" if "parent_decision" in result else "parent_boundary"
        if result[key] != state.get(key):
            _error("state_drift")
        return {"kind": key, "value": result[key], "receipt_invocation_id": str(row["invocation_id"])}
    return None


def _terminal(result: dict, *, unfinished: bool) -> dict:
    from app.services.agent_controlled_excerpt_tool_service import COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON
    unfinished_status = UNFINISHED
    if (result.get("parent_decision") or {}).get("host_limit_reason") == "closed_goal_replay":
        unfinished_status = (
            "本次资料任务已结束，不能在本轮重新补证据；已保留通过复核的部分结果，"
            "未完成部分仍未核实。请在下一轮明确要查证的剩余问题。"
        )
    return {**result, "control": "terminate", "terminal": True,
        "terminal_reason": COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON, "output": "",
        **({"parent_unfinished_status": unfinished_status} if unfinished else {})}


def attach(conn: Any, invocation: dict, result: dict) -> dict:
    if not enabled(invocation):
        return result
    from app.services.agent_controlled_excerpt_tool_service import _encode_completion_preflight, sandbox_execution_results
    frozen = invocation["frozen_target_json"]
    current_round = int(invocation["host_current_round"])
    remaining = max(0, int(frozen["composable_parent_runtime_contract"]["max_model_attempts"]) - current_round)
    if remaining < 1:
        return _terminal(result, unfinished=True)
    # This current result is about to be persisted by the normal tool gateway.
    # Its preceding receipt set comes from the same causal reader as finalizer.
    completed = []
    prior_rows = _rows(conn, invocation)
    for row in [*prior_rows, {"invocation_id": invocation["invocation_id"], "result_json": result}]:
        local = row.get("result_json") or {}
        if not local.get("local_completion") or local.get("phase") == "completion_review":
            continue
        pub = (local.get("publication_result") or {}).get("publication") or {}
        state = local.get("_host_state") or {}
        completed.append({"invocation_id": str(row["invocation_id"]), "status": local.get("status"),
            "publication_status": pub.get("status"), "publication_hash": pub.get("publication_hash"),
            "body_markdown": pub.get("body_markdown"), "evidence_result_ref": local.get("evidence_result_ref"),
            "request_scope": state.get("request_scope"), "source_scope": model_source_availability(state),
            **({"unread_sources_summary": coverage["unread_sources_summary"]}
               if "unread_sources_summary" in (coverage := source_coverage(state)) else {}),
            "local_task_start_index": state.get("local_task_start_index")})
    request = str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
    history = fetch_all(conn, """SELECT role,left(content,2400) AS content FROM chat_messages WHERE session_id=%s
        AND role IN ('user','assistant') AND message_type='text' ORDER BY seq DESC LIMIT 6""",
        (str(invocation["resource_id"]),))
    boundary = {"schema_version": frozen["composable_parent_boundary_version"], "run_id": str(invocation["run_id"]),
        "attempt_id": str(invocation["attempt_id"]), "actor_user_id": str(invocation["subject_user_id"]),
        "session_id": str(invocation["resource_id"]), "round": current_round,
        "result_invocation_id": str(invocation["invocation_id"]), "result_state_hash": result["_host_state_hash"],
        "contract_hash": canonical_sha256(frozen["composable_qfo_contract"]),
        "user_request": request, "history_for_reference_only": list(reversed(history)),
        **({"sandbox_execution_results": sandbox} if (sandbox := sandbox_execution_results(frozen, prior_rows)) else {}),
        "completed_results": completed, "task_and_dependency_state": invocation.get("orchestration_state_json") or {},
        "capability_state": invocation.get("capability_state_json") or {}, "remaining_parent_models": remaining,
        "candidate_text": "", "candidate_text_hash": __import__("hashlib").sha256(b"").hexdigest()}
    boundary["completion_token"] = _encode_completion_preflight(boundary)
    state = {**result["_host_state"], "parent_boundary": boundary}
    return {**result, "parent_boundary": boundary, "allowed_actions": ["completion_review"],
        "next_task_actions": [], "next_request_parts": [], "_host_state": state, "_host_state_hash": canonical_sha256(state)}


def _request_span(boundary: dict, quote: str) -> tuple[int, int]:
    request = boundary["user_request"]
    start = request.find(quote)
    if not quote.strip() or start < 0 or request.find(quote, start + 1) >= 0:
        _error("request_binding_invalid")
    return (start, start + len(quote))


def _closed_evidence_scope(boundary: dict, span: tuple[int, int]) -> bool:
    for item in boundary["completed_results"]:
        scope = item["request_scope"] or [0, len(boundary["user_request"])]
        if span[0] < scope[1] and scope[0] < span[1]:
            return True
    return False


def _evidence_request_span(boundary: dict, quote: str) -> tuple[int, int]:
    span = _request_span(boundary, quote)
    if _closed_evidence_scope(boundary, span):
        _error("closed_goal_replay")
    return span


def approved_evidence_scope(conn: Any, invocation: dict) -> tuple[int, int] | None:
    """Re-read the current persisted decision and its signed original boundary.

    No model argument or transient invocation flag grants a fragment scope.
    Only the first action following this decision may start the approved task.
    """
    auth = authority(conn, invocation)
    if not auth or auth["kind"] != "parent_decision":
        return None
    decision = auth["value"]
    if decision["decision"] != "continue" or decision["continuation"]["kind"] != "evidence":
        return None
    rows = _rows(conn, invocation)
    origin = next((r for r in rows if str(r["invocation_id"]) == decision["result_invocation_id"]), None)
    result = (origin or {}).get("result_json") or {}
    state = result.get("_host_state") or {}
    boundary = result.get("parent_boundary") or {}
    frozen = invocation["frozen_target_json"]
    from app.services.agent_controlled_excerpt_tool_service import _verify_completion_preflight
    if (not origin or origin.get("status") != "succeeded" or origin.get("effect_committed") is not True
            or canonical_sha256(state) != result.get("_host_state_hash")
            or boundary != state.get("parent_boundary")
            or not _verify_completion_preflight(decision["boundary_token"], {k:v for k,v in boundary.items() if k != "completion_token"})
            or decision["boundary_token"] != boundary.get("completion_token")
            or boundary.get("schema_version") != frozen.get("composable_parent_boundary_version")
            or boundary.get("contract_hash") != canonical_sha256(frozen["composable_qfo_contract"])
            or boundary.get("user_request") != str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
            or any(boundary.get(k) != str(invocation[v]) for k,v in (
                ("run_id","run_id"),("attempt_id","attempt_id"),("session_id","resource_id"),("actor_user_id","subject_user_id")))
            or decision["decision_round"] != boundary.get("round", -2) + 1):
        _error("binding_invalid")
    after = False
    for row in rows:
        if str(row["invocation_id"]) == auth["receipt_invocation_id"]:
            after = True
        elif after and row["tool_name"] == "document_source_quote":
            return None
    if not after or int(invocation["host_current_round"]) != decision["decision_round"] + 1:
        _error("binding_invalid")
    args = invocation.get("args_json") or {}
    quote = decision["continuation"]["request_quote"]
    if args.get("action") not in {"query", "explain"} or (args.get("request_part") or args.get("query_text")) != quote:
        _error("evidence_scope_invalid")
    return _evidence_request_span(boundary, quote)


def execute(conn: Any, invocation: dict, args: dict) -> dict:
    from app.services.agent_controlled_excerpt_tool_service import _verify_completion_preflight, _contract
    auth = authority(conn, invocation)
    if not auth or auth["kind"] != "parent_boundary":
        _error("not_pending")
    boundary = auth["value"]
    unsigned = {k: v for k, v in boundary.items() if k != "completion_token"}
    frozen = invocation["frozen_target_json"]
    token = args.get("completion_token")
    expected_keys = {"action", "completion_token", "boundary_decision", "continuation"}
    if frozen.get("composable_parent_boundary_version") == CURRENT_VERSION:
        from app.services.agent_controlled_excerpt_tool_service import _terminal_input_projection
        from app.core.database import fetch_one
        projection = _terminal_input_projection(conn, invocation, _contract(invocation)[2])
        if (projection.get("schema_version") != "agent-terminal-input-budget/v4"
                or projection.get("dispatched_parent_boundary_hash") != canonical_sha256(boundary)):
            _error("dispatch_mismatch")
        token = projection["dispatched_parent_completion_token"]
        # The provider's terminal audit ID is assigned after its logical-call
        # check; it is not a model argument. Verify it against persisted transport
        # evidence, in addition to the Host round's actual payload hash.
        audit = fetch_one(conn, """SELECT logical_call_id,source_kind,source_id,error_kind
            FROM llm_call_audit WHERE audit_call_id=%s""", (projection["dispatched_model_audit_call_id"],))
        if (not audit or audit["logical_call_id"] != projection["dispatched_model_logical_call_id"]
                or audit["source_kind"] != "agent_runtime_run" or audit["source_id"] != invocation["run_id"]
                or audit.get("error_kind")):
            _error("model_receipt_mismatch")
        expected_keys.remove("completion_token")
    if (not _verify_completion_preflight(str(token or ""), unsigned)
        or boundary["schema_version"] != frozen.get("composable_parent_boundary_version")
        or boundary["round"] + 1 != int(invocation["host_current_round"])
        or boundary["contract_hash"] != canonical_sha256(frozen["composable_qfo_contract"])
        or boundary["user_request"] != str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
        or any(boundary[k] != str(invocation[v]) for k, v in (
            ("run_id", "run_id"), ("attempt_id", "attempt_id"), ("session_id", "resource_id"), ("actor_user_id", "subject_user_id")))
        or set(args) != expected_keys
        or args.get("action") != "completion_review"):
        _error("binding_invalid")
    choice = args["boundary_decision"]
    work = args["continuation"]
    if choice not in {"deliver", "continue", "uncertain"} or not isinstance(work, dict):
        _error("decision_invalid")
    if set(work) != {"kind", "request_quote", "required_result_refs"} or work["kind"] not in {"none", "ordinary_text", "evidence", "skill"} or not isinstance(work["request_quote"], str) or not isinstance(work["required_result_refs"], list):
        _error("continuation_invalid")
    if not all(isinstance(ref, str) for ref in work["required_result_refs"]) or len(set(work["required_result_refs"])) != len(work["required_result_refs"]):
        _error("dependencies_invalid")
    allowed = []
    reason = None
    if choice == "continue":
        quote = work["request_quote"]
        if not quote.strip() or quote not in boundary["user_request"] or work["kind"] == "none":
            _error("request_binding_invalid")
        for item in boundary["completed_results"]:
            scope = item["request_scope"] or [0, len(boundary["user_request"])]
            file_calculation = work["kind"] == "ordinary_text" and bool(boundary.get("sandbox_execution_results")) and not work["required_result_refs"]
            if work["kind"] != "evidence" and not file_calculation and quote == boundary["user_request"][scope[0]:scope[1]]:
                _error("closed_goal_replay")
        closed_evidence = work["kind"] == "evidence" and _closed_evidence_scope(
            boundary, _request_span(boundary, quote)
        )
        remaining = boundary["remaining_parent_models"] - 1
        qualified = {r["evidence_result_ref"] for r in boundary["completed_results"] if r["publication_status"] == "published"}
        refs = work["required_result_refs"]
        # A valid, bound model decision can request work the Host disallows.
        # Record the refusal as a terminal partial result, not an execution
        # failure. The persisted next-task scope validator remains strict.
        if closed_evidence:
            choice, reason = "uncertain", "closed_goal_replay"
        elif any(ref not in qualified for ref in refs) or (work["kind"] == "skill" and not refs):
            choice, reason = "uncertain", "dependency_not_delivered"
        elif remaining < (2 if work["kind"] == "ordinary_text" else 3):
            choice, reason = "uncertain", "parent_capacity_reserved"
        elif work["kind"] == "evidence":
            allowed = ["document_source_quote"]
        elif work["kind"] == "skill":
            # Reuse the already selected capability. Discovery is not granted
            # by a completion decision or by a fabricated Skill name.
            target = boundary["capability_state"].get("frozen_target")
            if not isinstance(target, dict) or target.get("source") != "requested":
                choice, reason = "uncertain", "capability_not_selected"
            else:
                allowed = ["run_skill"]
    elif work != {"kind": "none", "request_quote": "", "required_result_refs": []}:
        _error("unexpected_continuation")
    decision = {"schema_version": boundary["schema_version"], "decision": choice, "reported_decision": args["boundary_decision"],
        "decision_source": "parent_model", "host_limit_reason": reason, "continuation": work,
        "allowed_tools": allowed, "boundary_token": boundary["completion_token"],
        "selected_skill": boundary["capability_state"].get("frozen_target") if allowed == ["run_skill"] else None,
        "result_invocation_id": boundary["result_invocation_id"], "decision_round": int(invocation["host_current_round"])}
    state = {"phase": "completion_review", "parent_decision": decision}
    result = {"contract_version": _contract(invocation)[2]["tool_contract_version"], "ok": True,
        "phase": "completion_review", "status": "parent_" + choice, "parent_decision": decision,
        "local_completion": True, "terminal": False, "control": "continue",
        "allowed_actions": ["query", "explain"] if choice == "continue" and work["kind"] == "evidence" else [],
        "_host_state": state, "_host_state_hash": canonical_sha256(state)}
    if choice == "continue" and work["kind"] == "evidence":
        from app.services.agent_controlled_excerpt_tool_service import _public_units
        local = next((row["result_json"] for row in reversed(_rows(conn, invocation))
            if str(row["invocation_id"]) == boundary["result_invocation_id"]), {})
        result["units"] = _public_units(list((local.get("_host_state") or {}).get("read_units") or []), _contract(invocation)[2])
        if not result["units"]:
            result["allowed_actions"] = ["query"]
    return result if choice == "continue" else _terminal(result, unfinished=choice == "uncertain")


def enforce(conn: Any, invocation: dict) -> None:
    auth = authority(conn, invocation)
    if auth is None:
        return
    name = invocation["tool_name"]
    args = invocation.get("args_json") or {}
    if auth["kind"] == "parent_boundary":
        if name != "document_source_quote" or args.get("action") != "completion_review":
            _error("tool_not_offered")
        return
    decision = auth["value"]
    if decision["decision"] != "continue":
        _error("already_terminal")
    if name == "document_source_quote" and args.get("action") == "completion_review":
        return  # Existing signed candidate preflight; it has its own checks.
    if name not in decision["allowed_tools"]:
        _error("tool_not_offered")
    work = decision["continuation"]
    if name == "run_skill" and args.get("content_source") != {"kind": "current_evidence", "result_refs": work["required_result_refs"]}:
        _error("skill_source_invalid")
    if name == "run_skill" and args.get("skill_id") != (decision.get("selected_skill") or {}).get("skill_id"):
        _error("skill_identity_invalid")
    if work["kind"] == "evidence" and approved_evidence_scope(conn, invocation) is not None:
        invocation["_host_boundary_new_request"] = work["request_quote"]
