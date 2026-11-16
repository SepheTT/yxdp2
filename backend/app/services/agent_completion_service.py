"""Receipt-based host completion verification for both V1 runtime profiles."""

from __future__ import annotations

import re
from datetime import datetime, timezone
import hashlib
import json
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one
from app.services.agent_authoring_revision_service import (
    AUTHORING_COMPLETION_KIND,
    AUTHORING_REVISE_TOOL,
)
from app.services.agent_runtime_contracts import canonical_domain_hash, validate_contract
from app.services.agent_tool_gateway_service import EFFECT_PROBE_TOOL
from app.services.tool_runtime.orchestration_tools import is_capability_selection_control


class AgentCompletionError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "schema_version": "agent-runtime.v1",
        "completion_receipt_id": str(row["completion_receipt_id"]),
        "verification_id": str(row["verification_id"]),
        "request_hash": str(row["request_hash"]),
        "run_id": str(row["run_id"]),
        "completion_kind": str(row["completion_kind"]),
        "qualified": bool(row["qualified"]),
        "tool_receipt_refs": list(row.get("tool_receipt_refs") or []),
        "model_receipt_refs": list(row.get("model_receipt_refs") or []),
        "business_refs": list(row.get("business_refs") or []),
        "validation_refs": list(row.get("validation_refs") or []),
        "failure_codes": list(row.get("failure_codes") or []),
        "created_at": _iso(row["created_at"]),
    }
    validate_contract("completion-receipt.schema.json", payload)
    return payload


def _require_kind_enabled(
    completion_kind: str,
    *,
    allow_test_only: bool | None,
    allow_authoring: bool | None,
) -> tuple[str, str, str]:
    if completion_kind == "effect_probe_v1":
        enabled = (
            get_settings().agent_runtime_test_only_effect_probe_enabled
            if allow_test_only is None else allow_test_only
        )
        if not enabled:
            raise AgentCompletionError("agent_effect_probe_test_only_forbidden", status_code=403)
        return "effect_probe", "effect_probe_v1", EFFECT_PROBE_TOOL
    if completion_kind == AUTHORING_COMPLETION_KIND:
        enabled = (
            bool(
                get_settings().agent_runtime_enabled
                and get_settings().agent_runtime_experimental_authoring_enabled
            )
            if allow_authoring is None else allow_authoring
        )
        if not enabled:
            raise AgentCompletionError("agent_experimental_authoring_forbidden", status_code=403)
        return "authoring_draft", AUTHORING_COMPLETION_KIND, AUTHORING_REVISE_TOOL
    raise AgentCompletionError("completion_kind_not_implemented", status_code=404)


def _verify_probe_fact(
    conn,
    *,
    run: dict[str, Any],
    receipt: dict[str, Any] | None,
    invocation: dict[str, Any] | None,
    failure_codes: list[str],
    validation_refs: list[str],
) -> None:
    probe = fetch_one(conn, "SELECT * FROM agent_effect_probes WHERE probe_id = %s", (run["resource_id"],))
    if probe is None:
        failure_codes.append("completion_effect_probe_missing")
        return
    validation_refs.append(f"effect_probe:{probe['probe_id']}")
    args = dict((invocation or {}).get("args_json") or {})
    if (
        int(probe.get("effect_count") or 0) != 1
        or receipt is None
        or str(probe.get("source_invocation_id") or "") != str(receipt.get("invocation_id") or "")
        or str(args.get("probe_id") or "") != str(probe.get("probe_id") or "")
        or str(probe.get("owner_user_id") or "") != str(run.get("subject_user_id") or "")
        or (probe.get("owner_department_id") or None) != (run.get("department_id") or None)
    ):
        failure_codes.append("completion_effect_probe_fact_mismatch")


def _verify_authoring_fact(
    conn,
    *,
    run: dict[str, Any],
    receipt: dict[str, Any] | None,
    invocation: dict[str, Any] | None,
    failure_codes: list[str],
    validation_refs: list[str],
) -> None:
    if receipt is None:
        failure_codes.append("completion_authoring_receipt_missing")
        return
    result = dict(receipt.get("result_json") or {})
    try:
        revision_number = int(result["new_revision"])
    except (KeyError, TypeError, ValueError):
        failure_codes.append("completion_authoring_revision_ref_invalid")
        return
    draft = fetch_one(
        conn,
        "SELECT * FROM authoring_drafts WHERE draft_id = %s",
        (run["resource_id"],),
    )
    revision = fetch_one(
        conn,
        "SELECT * FROM authoring_draft_revisions WHERE draft_id = %s AND revision = %s",
        (run["resource_id"], revision_number),
    )
    if draft is None or revision is None:
        failure_codes.append("completion_authoring_revision_missing")
        return
    committed = fetch_one(
        conn,
        """
        SELECT count(*) AS committed_count
        FROM domain_tool_invocations candidate
        JOIN domain_tool_receipts candidate_receipt
          ON candidate_receipt.invocation_id = candidate.invocation_id
        WHERE candidate.run_id = %s
          AND candidate.tool_name = 'authoring.draft.revise'
          AND candidate_receipt.status = 'succeeded'
          AND candidate_receipt.effect_committed = TRUE
        """,
        (run["run_id"],),
    )
    if int((committed or {}).get("committed_count") or 0) != 1:
        failure_codes.append("completion_authoring_single_revision_required")
    revision_ref = f"authoring_draft:{draft['draft_id']}:revision:{revision_number}"
    validation_refs.extend([revision_ref, *list(revision.get("validation_refs") or [])])
    args = dict((invocation or {}).get("args_json") or {})
    if (
        str(draft.get("owner_user_id") or "") != str(run.get("subject_user_id") or "")
        or str(draft.get("owner_department_id") or "") != str(run.get("department_id") or "")
        or draft.get("applied_at") is not None
        or draft.get("published_at") is not None
        or str(revision.get("source_invocation_id") or "") != str(receipt.get("invocation_id") or "")
        or str(revision.get("validation_status") or "") != "qualified"
        or str(args.get("draft_id") or "") != str(draft.get("draft_id") or "")
        or set(revision.get("validation_refs") or []) != set(receipt.get("evidence_refs") or [])
    ):
        failure_codes.append("completion_authoring_fact_mismatch")


def _assistant_text(message: Any) -> str | None:
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return None
    content = message.get("content")
    if not isinstance(content, list):
        return None
    parts = [str(item.get("text") or "") for item in content if isinstance(item, dict) and item.get("type") == "text"]
    return "".join(parts)


def _host_source_closeout_ref(finalizer: dict[str, Any] | None, tools: list[dict[str, Any]]) -> str | None:
    """Exempt work stopped by the Host, never a model's completion claim.

    The persisted finalizer has already validated source publications. Require
    its exact Host-rendered disclosure and the current attempt's authoritative
    terminal tool receipt; an answer_outcome label alone grants no exemption.
    Any Host terminate (deliver, refused continue, unavailable) leaves the model
    no turn to update its task list, so the outcome kind does not matter; the
    partial-support disclosure lives in the rendered publications themselves.
    """
    if finalizer is not None and tools:
        from app.services.agent_runtime_contracts import canonical_sha256
        projection = finalizer.get("artifact_projection_json") or {}
        visual = projection.get("document_grounded_answer")
        binding = projection.get("document_visual_read_receipt") or {}
        terminal = tools[-1]
        result = terminal.get("result_json") or {}
        original = result.get("document_grounded_answer")
        from app.services.document_visual_qa_service import visual_tool_display_answer
        expected = visual_tool_display_answer(original, projection.get("composable_evidence_publications") or [],
            str(binding.get("unfinished_status") or "")) if isinstance(original, dict) and "answer_markdown" in original else None
        if (finalizer.get("finalization_kind") == "generic_citation_audit"
                and expected is not None and finalizer.get("final_text") == expected["answer_markdown"]
                and visual == expected and binding.get("answer_hash") == canonical_sha256(original)
                and binding.get("receipt_id") == terminal.get("receipt_id")
                and terminal.get("tool_name") == "document_read_visual_page"
                and terminal.get("status") == "succeeded" and terminal.get("job_state") == "terminal"
                and terminal.get("effect_committed") is True and terminal.get("termination_eligible") is True
                and result.get("terminal") is True and result.get("control") == "terminate"
                and result.get("terminal_reason") == "document_visual_page_qa_v1"
                ):
            return f"visual_source_closeout:{terminal['receipt_id']}"
    if finalizer is None or finalizer.get("finalization_kind") not in {
        "default_agent_composable_evidence_v2", "default_agent_composable_evidence_unavailable_v2",
        "default_agent_composable_ordinary_v2",
    } or not tools:
        return None
    projection = finalizer.get("artifact_projection_json") or {}
    parts = projection.get("composable_response_parts") or {}
    outcome = parts.get("answer_outcome")
    sandbox = projection.get("sandbox_file_calculation") or {}
    sandbox_delivery = (
        finalizer.get("finalization_kind") == "default_agent_composable_ordinary_v2"
        and sandbox.get("delivery_basis") == "sandbox_file_calculation"
    )
    if finalizer.get("finalization_kind") == "default_agent_composable_ordinary_v2" and not sandbox_delivery:
        return None
    if not sandbox_delivery and (parts.get("ordinary") is not None or outcome not in {
        "success", "partial", "execution_failed", "insufficient_evidence", "needs_clarification",
    }):
        return None
    terminal = tools[-1]
    result = terminal.get("result_json") or {}
    from app.services.agent_controlled_excerpt_tool_service import (
        COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON,
        COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON,
    )
    deadline_codes = {"agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"}
    # A safe read discarded at its deadline is a Host technical closeout (#859):
    # it never committed an effect, so it is accepted only in that exact shape.
    deadline_closeout = (
        terminal.get("status") == "failed" and terminal.get("error_code") in deadline_codes
        and terminal.get("effect_committed") is not True
        and result.get("discarded_after_execution") is True and result.get("local_completion") is True
        and result.get("output") == "" and result.get("terminal_reason") == COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON
    )
    if (
        terminal.get("tool_name") != "document_source_quote"
        or terminal.get("job_state") != "terminal"
        or not (deadline_closeout or (
            terminal.get("status") == "succeeded"
            and terminal.get("effect_committed") is True
            and terminal.get("termination_eligible") is True
        ))
        or not terminal.get("receipt_id")
        or result.get("terminal") is not True or result.get("control") != "terminate"
        or result.get("terminal_reason") not in {
            COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON,
            COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON,
        }
    ):
        return None
    notice = str(result.get("parent_unfinished_status") or "").strip()
    from app.services.agent_default_finalizer_service import render_composable_response_text
    publications = projection.get("composable_evidence_publications") or []
    deadline_hashes = {
        ((row.get("result_json") or {}).get("publication_result") or {}).get("publication", {}).get("publication_hash")
        for row in tools if row.get("status") == "failed" and row.get("error_code") in deadline_codes
    }
    if sandbox_delivery:
        from app.services.agent_controlled_excerpt_tool_service import SANDBOX_FILE_CALCULATION_NOTICE
        ordinary = parts.get("ordinary") or {}
        text = str(ordinary.get("text") or "")
        suffix = SANDBOX_FILE_CALCULATION_NOTICE + ("\n\n" + notice if notice else "")
        execution_refs = sandbox.get("execution_receipts") or []
        if (ordinary.get("kind") != "sandbox_file_calculation" or not text.endswith(suffix)
                or hashlib.sha256(text.encode("utf-8")).hexdigest() != ordinary.get("text_sha256")
                or hashlib.sha256(text[:-len(suffix)].encode("utf-8")).hexdigest() != sandbox.get("candidate_text_hash")
                or parts.get("publication_hashes") != [] or not execution_refs
                or any(not any(row.get("tool_name") == "execute_command"
                    and row.get("status") == "succeeded" and row.get("effect_committed") is True
                    and row.get("receipt_id") == ref.get("receipt_id")
                    and str(row.get("invocation_id")) == ref.get("invocation_id") for row in tools)
                    for ref in execution_refs)):
            return None
        expected = text
    elif notice and deadline_hashes:
        # Mirror the finalizer: the deadline failure publication stays in the
        # audit projection but is replaced in the text by the precise notice.
        visible = [p for p in publications if p.get("publication_hash") not in deadline_hashes]
        rendered = render_composable_response_text(ordinary_text="", publications=visible) if visible else ""
        expected = "\n\n".join(part for part in (rendered, notice) if part)
    else:
        expected = render_composable_response_text(
            ordinary_text="", publications=publications,
            failed_local_qfo_count=int(parts.get("failed_local_qfo_count") or 0),
        )
        if notice and publications:
            expected += "\n\n" + notice
    if expected != finalizer.get("final_text"):
        return None
    return f"host_source_finalization:{finalizer['receipt_id']}:tool_receipt:{terminal['receipt_id']}"


def _verify_default_agent_completion(
    conn,
    *,
    body: dict[str, Any],
    now: datetime | None,
    allow_default_agent: bool | None,
) -> dict[str, Any]:
    enabled = get_settings().agent_runtime_enabled if allow_default_agent is None else allow_default_agent
    if not enabled:
        raise AgentCompletionError("agent_default_completion_forbidden", status_code=403)
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,73025)) AS locked",
        (f"agent-runtime-v1:completion:{body['run_id']}:default_agent_turn_v1",),
    )
    existing = fetch_one(
        conn,
        """SELECT * FROM completion_receipts
            WHERE run_id=%s AND completion_kind='default_agent_turn_v1' AND verification_id=%s
            FOR UPDATE""",
        (body["run_id"], body["verification_id"]),
    )
    if existing is not None:
        if str(existing.get("request_hash") or "") != str(body["request_hash"]):
            raise AgentCompletionError("verification_conflict", status_code=409)
        return _payload(existing)
    qualified_existing = fetch_one(
        conn,
        """SELECT * FROM completion_receipts
            WHERE run_id=%s AND completion_kind='default_agent_turn_v1' AND qualified=TRUE
            FOR UPDATE""",
        (body["run_id"],),
    )
    if qualified_existing is not None:
        if (
            list(qualified_existing.get("tool_receipt_refs") or []) != list(body.get("tool_receipt_refs") or [])
            or list(qualified_existing.get("model_receipt_refs") or []) != list(body.get("model_receipt_refs") or [])
            or list(qualified_existing.get("business_refs") or []) != list(body.get("business_refs") or [])
        ):
            raise AgentCompletionError("verification_conflict", status_code=409)
        return _payload(qualified_existing)

    failures: list[str] = []
    validation_refs: list[str] = []
    host = fetch_one(
        conn,
        """SELECT host.*,run.state AS run_state,session.state AS session_state,
                  session.runtime_profile,session.resource_kind
             FROM agent_host_runs host
             JOIN agent_run_bindings run ON run.run_id=host.runtime_run_id
             JOIN agent_session_bindings session ON session.session_id=run.session_id
            WHERE host.runtime_run_id=%s FOR UPDATE OF host""",
        (body["run_id"],),
    )
    if host is None:
        failures.append("completion_default_host_missing")
    elif (
        host.get("runtime_profile") != "default_agent_v1"
        or host.get("resource_kind") != "chat_session"
        or host.get("run_state") != "active"
        or host.get("session_state") != "active"
        or host.get("state") != "finalizing"
    ):
        failures.append("completion_default_host_not_finalizing")

    finalizers = fetch_all(
        conn,
        """SELECT * FROM assistant_finalization_receipts
            WHERE run_id=%s AND attempt_id=(SELECT attempt_id FROM agent_run_bindings WHERE run_id=%s)
            ORDER BY created_at""",
        (body["run_id"], body["run_id"]),
    )
    finalizer = finalizers[0] if len(finalizers) == 1 else None
    if finalizer is None:
        failures.append("completion_default_finalization_receipt_required")
    else:
        validation_refs.append(f"assistant_finalization:{finalizer['receipt_id']}")
        if hashlib.sha256(str(finalizer.get("final_text") or "").encode("utf-8")).hexdigest() != str(
            finalizer.get("final_text_hash") or ""
        ):
            failures.append("completion_default_finalization_hash_mismatch")
        if list(finalizer.get("tool_receipt_refs") or []) != list(body.get("tool_receipt_refs") or []):
            failures.append("completion_default_tool_receipts_mismatch")
        if list(finalizer.get("model_receipt_refs") or []) != list(body.get("model_receipt_refs") or []):
            failures.append("completion_default_model_receipts_mismatch")
        if str(finalizer.get("finalization_kind") or "") == "default_agent_controlled_protocol_incomplete_v1":
            failures.append("completion_default_controlled_protocol_incomplete")

    authoritative_tools = fetch_all(
        conn,
        """SELECT invocation.invocation_id,invocation.tool_name,
                  job.state AS job_state,receipt.receipt_id,receipt.status,
                  receipt.effect_committed,receipt.termination_eligible,
                  receipt.result_json,receipt.business_refs,receipt.artifact_refs,
                  EXISTS(
                    SELECT 1 FROM general_runs child
                     WHERE COALESCE(child.options_json,'{}')::jsonb
                               ->> 'parent_agent_run_id'=invocation.run_id
                       AND COALESCE(child.options_json,'{}')::jsonb
                               ->> 'parent_agent_invocation_id'=invocation.invocation_id::text
                  ) AS child_run_exists
             FROM domain_tool_invocations invocation
        LEFT JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
        LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
            WHERE invocation.run_id=%s
              AND invocation.attempt_id=(SELECT attempt_id FROM agent_run_bindings WHERE run_id=%s)
            ORDER BY invocation.created_at,invocation.tool_batch_id,invocation.tool_batch_index,
                     invocation.invocation_id""",
        (body["run_id"], body["run_id"]),
    )
    authoritative_tool_refs = [
        str(item["receipt_id"]) for item in authoritative_tools if item.get("receipt_id") is not None
    ]
    if any(item.get("receipt_id") is None or item.get("job_state") != "terminal" for item in authoritative_tools):
        failures.append("completion_default_tools_not_terminal")
    if finalizer is not None and (
        authoritative_tool_refs != list(finalizer.get("tool_receipt_refs") or [])
        or authoritative_tool_refs != list(body.get("tool_receipt_refs") or [])
    ):
        failures.append("completion_default_authoritative_tool_receipts_mismatch")

    capability_state = (
        host.get("capability_state_json")
        if host is not None and isinstance(host.get("capability_state_json"), dict)
        else {}
    )
    selection_controls = [
        item
        for item in authoritative_tools
        if is_capability_selection_control(
            tool_name=str(item.get("tool_name") or ""),
            receipt_status=str(item.get("status") or ""),
            effect_committed=item.get("effect_committed") is True,
            termination_eligible=item.get("termination_eligible") is True,
            result=item.get("result_json") if isinstance(item.get("result_json"), dict) else {},
            business_refs=item.get("business_refs"),
            artifact_refs=item.get("artifact_refs"),
            capability_executed=bool(capability_state.get("capability_executed")),
            child_run_exists=bool(item.get("child_run_exists")),
        )
    ]
    awaiting_capability_selection = (
        len(selection_controls) == 1
        and all(
            not list(item.get("business_refs") or [])
            and not list(item.get("artifact_refs") or [])
            and not bool(item.get("child_run_exists"))
            for item in authoritative_tools
        )
    )

    business_refs = [str(item) for item in body.get("business_refs") or []]
    finalizer_ref = (
        f"assistant_finalization:{finalizer['receipt_id']}" if finalizer is not None else ""
    )
    entry_refs = [ref for ref in business_refs if ref.startswith("entry:")]
    if (
        len(business_refs) != 2
        or len(entry_refs) != 1
        or business_refs != [finalizer_ref, entry_refs[0]]
    ):
        failures.append("completion_default_business_refs_invalid")
    elif host is not None and finalizer is not None:
        schema = get_settings().agent_runtime_pg_schema
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise AgentCompletionError("agent_runtime_pg_schema_invalid", status_code=503)
        entry_id = entry_refs[0][len("entry:"):]
        entry = fetch_one(
            conn,
            f"""SELECT payload->'message' AS message FROM \"{schema}\".agent_entries
                 WHERE session_id=%s AND id=%s AND entry_type='message'""",
            (host["runtime_session_id"], entry_id),
        )
        message = entry.get("message") if entry is not None else None
        if entry is None or _assistant_text(message) != str(finalizer["final_text"]):
            failures.append("completion_default_committed_message_mismatch")
        elif not isinstance(message, dict) or message.get("stopReason") != "stop":
            failures.append("completion_default_committed_message_not_complete")
        else:
            validation_refs.append(entry_refs[0])
        task_state = fetch_one(
            conn,
            f"""SELECT value FROM \"{schema}\".agent_registers
                 WHERE session_id=%s AND namespace='fact.custom' AND register_key=%s""",
            (host["runtime_session_id"], f"yxdp.tasks/{body['run_id']}"),
        )
        tasks = ((task_state or {}).get("value") or {}).get("tasks") if task_state else []
        tasks_open = not isinstance(tasks, list) or any(
            not isinstance(task, dict) or task.get("status") != "completed" for task in tasks
        )
        if tasks_open:
            valid_tasks = isinstance(tasks, list) and all(
                isinstance(task, dict) and task.get("status") in {"pending", "in_progress", "completed"}
                for task in tasks
            )
            visual_read = (finalizer.get("artifact_projection_json") or {}).get("document_visual_read_receipt")
            visual_disclosed = not visual_read or bool(visual_read.get("unfinished_status"))
            closeout_ref = _host_source_closeout_ref(finalizer, authoritative_tools) if valid_tasks and visual_disclosed else None
            if awaiting_capability_selection:
                validation_refs.append(f"capability_selection:{selection_controls[0]['receipt_id']}")
            elif closeout_ref is not None:
                validation_refs.append(closeout_ref)
            else:
                failures.append("completion_default_tasks_open")

    qualified = not failures
    row = fetch_one(
        conn,
        """INSERT INTO completion_receipts (
               completion_receipt_id,verification_id,request_hash,run_id,completion_kind,
               qualified,tool_receipt_refs,model_receipt_refs,business_refs,
               validation_refs,failure_codes,created_at
             ) VALUES (%s,%s,%s,%s,'default_agent_turn_v1',%s,%s::jsonb,%s::jsonb,
                       %s::jsonb,%s::jsonb,%s::jsonb,%s) RETURNING *""",
        (
            f"completion_receipt_{uuid.uuid4().hex}", body["verification_id"], body["request_hash"],
            body["run_id"], qualified, json.dumps(body.get("tool_receipt_refs") or []),
            json.dumps(body.get("model_receipt_refs") or []), json.dumps(business_refs),
            json.dumps(sorted(set(validation_refs))), json.dumps(sorted(set(failures))), _utc(now),
        ),
    )
    if row is None:
        raise AgentCompletionError("completion_receipt_insert_failed", status_code=503)
    if qualified:
        terminal = fetch_one(
            conn,
            """UPDATE agent_host_runs SET state='terminal',state_version=state_version+1,
                      terminal_at=%s,updated_at=%s,last_heartbeat_at=%s
                 WHERE runtime_run_id=%s AND state='finalizing' RETURNING runtime_run_id""",
            (_utc(now), _utc(now), _utc(now), body["run_id"]),
        )
        if terminal is None:
            raise AgentCompletionError("completion_default_host_terminal_transition_failed", status_code=409)
    elif host is not None:
        fetch_one(
            conn,
            """UPDATE agent_host_runs SET state='lifecycle_blocked',state_version=state_version+1,
                      updated_at=%s,last_heartbeat_at=%s
                 WHERE runtime_run_id=%s AND state='finalizing' RETURNING runtime_run_id""",
            (_utc(now), _utc(now), body["run_id"]),
        )
    return _payload(row)


def verify_completion(
    conn,
    *,
    body: dict[str, Any],
    now: datetime | None = None,
    allow_test_only: bool | None = None,
    allow_authoring: bool | None = None,
    allow_default_agent: bool | None = None,
) -> dict[str, Any]:
    validate_contract("completion-request.schema.json", body)
    if canonical_domain_hash("completion_request_hash", body) != str(body["request_hash"]):
        raise AgentCompletionError("completion_request_hash_mismatch")
    completion_kind = str(body["completion_kind"])
    if completion_kind == "default_agent_turn_v1":
        return _verify_default_agent_completion(
            conn, body=body, now=now, allow_default_agent=allow_default_agent,
        )
    expected_resource_kind, expected_profile, expected_tool = _require_kind_enabled(
        completion_kind,
        allow_test_only=allow_test_only,
        allow_authoring=allow_authoring,
    )

    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 73025)) AS locked",
        (f"agent-runtime-v1:completion:{body['run_id']}:{completion_kind}:{body['verification_id']}",),
    )
    existing = fetch_one(
        conn,
        """
        SELECT * FROM completion_receipts
        WHERE run_id = %s AND completion_kind = %s AND verification_id = %s
        FOR UPDATE
        """,
        (body["run_id"], completion_kind, body["verification_id"]),
    )
    if existing is not None:
        if str(existing.get("request_hash") or "") != str(body["request_hash"]):
            raise AgentCompletionError("verification_conflict", status_code=409)
        return _payload(existing)

    failure_codes: list[str] = []
    validation_refs: list[str] = []
    run = fetch_one(
        conn,
        """
        SELECT run.run_id, run.state AS run_state, run.attempt_id,
               session.session_id, session.state AS session_state,
               session.subject_user_id, session.department_id,
               session.resource_kind, session.resource_id, session.runtime_profile
        FROM agent_run_bindings run
        JOIN agent_session_bindings session ON session.session_id = run.session_id
        WHERE run.run_id = %s
        """,
        (body["run_id"],),
    )
    if run is None:
        failure_codes.append("completion_run_binding_missing")
    elif run.get("run_state") != "active" or run.get("session_state") != "active":
        failure_codes.append("completion_binding_inactive")
    elif (
        run.get("resource_kind") != expected_resource_kind
        or run.get("runtime_profile") != expected_profile
    ):
        failure_codes.append("completion_profile_mismatch")

    tool_refs = [str(item) for item in body.get("tool_receipt_refs") or []]
    business_refs = [str(item) for item in body.get("business_refs") or []]
    receipt: dict[str, Any] | None = None
    invocation: dict[str, Any] | None = None
    if len(tool_refs) != 1:
        failure_codes.append(
            "completion_effect_probe_single_receipt_required"
            if completion_kind == "effect_probe_v1"
            else "completion_authoring_single_receipt_required"
        )
    else:
        receipt = fetch_one(
            conn,
            """
            SELECT receipt.*, invocation.run_id AS invocation_run_id,
                   invocation.attempt_id AS invocation_attempt_id,
                   invocation.tool_batch_id, invocation.tool_batch_size,
                   invocation.tool_batch_index, invocation.args_json
            FROM domain_tool_receipts receipt
            JOIN domain_tool_invocations invocation
              ON invocation.invocation_id = receipt.invocation_id
            WHERE receipt.receipt_id = %s
            """,
            (tool_refs[0],),
        )
        if receipt is None:
            failure_codes.append("completion_tool_receipt_missing")
        else:
            invocation = receipt
            validation_refs.extend([f"tool_receipt:{tool_refs[0]}", f"tool_batch:{receipt['tool_batch_id']}"])
            if str(receipt.get("invocation_run_id") or "") != str(body["run_id"]):
                failure_codes.append("completion_tool_receipt_run_mismatch")
            if run is not None and str(receipt.get("invocation_attempt_id") or "") != str(run.get("attempt_id") or ""):
                failure_codes.append("completion_tool_receipt_attempt_mismatch")
            if (
                str(receipt.get("tool_name") or "") != expected_tool
                or str(receipt.get("status") or "") != "succeeded"
                or not bool(receipt.get("effect_committed"))
                or not bool(receipt.get("termination_eligible"))
            ):
                failure_codes.append("completion_tool_receipt_not_eligible")
            batch_size = receipt.get("tool_batch_size")
            batch_index = receipt.get("tool_batch_index")
            if batch_size is None or int(batch_size) != 1 or batch_index is None or int(batch_index) != 0:
                failure_codes.append("completion_tool_batch_not_exclusive")

    if receipt is not None and list(receipt.get("business_refs") or []) != business_refs:
        failure_codes.append("completion_receipt_business_ref_mismatch")
    if len(business_refs) != 1:
        failure_codes.append("completion_business_ref_mismatch")
    elif run is not None:
        if completion_kind == "effect_probe_v1":
            expected_ref = f"effect_probe:{run['resource_id']}"
        else:
            result = dict((receipt or {}).get("result_json") or {})
            expected_ref = f"authoring_draft:{run['resource_id']}:revision:{result.get('new_revision', '')}"
        if business_refs[0] != expected_ref:
            failure_codes.append("completion_business_ref_mismatch")

    if run is not None:
        if completion_kind == "effect_probe_v1":
            _verify_probe_fact(
                conn, run=run, receipt=receipt, invocation=invocation,
                failure_codes=failure_codes, validation_refs=validation_refs,
            )
        else:
            _verify_authoring_fact(
                conn, run=run, receipt=receipt, invocation=invocation,
                failure_codes=failure_codes, validation_refs=validation_refs,
            )

    qualified = not failure_codes
    row = fetch_one(
        conn,
        """
        INSERT INTO completion_receipts (
          completion_receipt_id, verification_id, request_hash, run_id,
          completion_kind, qualified, tool_receipt_refs, model_receipt_refs,
          business_refs, validation_refs, failure_codes, created_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
          %s::jsonb, %s::jsonb, %s::jsonb, %s
        )
        ON CONFLICT DO NOTHING RETURNING *
        """,
        (
            f"completion_receipt_{uuid.uuid4().hex}", body["verification_id"],
            body["request_hash"], body["run_id"], completion_kind, qualified,
            json.dumps(tool_refs), json.dumps(list(body.get("model_receipt_refs") or [])),
            json.dumps(business_refs), json.dumps(sorted(set(validation_refs))),
            json.dumps(sorted(set(failure_codes))), _utc(now),
        ),
    )
    if row is None:
        row = fetch_one(
            conn,
            """
            SELECT * FROM completion_receipts
            WHERE run_id = %s AND completion_kind = %s
              AND (verification_id = %s OR qualified = TRUE)
            ORDER BY qualified DESC, created_at LIMIT 1
            """,
            (body["run_id"], completion_kind, body["verification_id"]),
        )
    if row is None:
        raise AgentCompletionError("completion_receipt_insert_failed", status_code=503)
    if str(row.get("verification_id") or "") == str(body["verification_id"]) and str(
        row.get("request_hash") or ""
    ) != str(body["request_hash"]):
        raise AgentCompletionError("verification_conflict", status_code=409)
    return _payload(row)
