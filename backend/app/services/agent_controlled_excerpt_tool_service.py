"""Native Default Agent Query/Find/Open/select tool implementation."""
from __future__ import annotations

from app.retrieval.deadline import RetrievalDeadlineExceeded

from app.services.agent_composable_delivery_service import source_coverage, model_source_availability


import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
    COMPOSABLE_REFERENCE_CONTRACT_VERSION,
    COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION,
    COMPOSABLE_MODEL_VIEW_CONTRACT_VERSION,
    COMPOSABLE_ANSWER_SUPPORT_CONTRACT_VERSION,
    COMPOSABLE_JOINED_READING_CONTRACT_VERSION,
    COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION,
    COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION,
    COMPOSABLE_DELIVERY_CONTRACT_VERSION,
    COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION,
    CONTRACT_VERSION,
    DOCTOR_TEST_CONTRACT_VERSION,
    PRIOR_DOCTOR_TEST_CONTRACT_VERSION,
    LEGACY_CONTRACT_VERSION,
    MEASURED_BOUNDED_CONTRACT_VERSION,
    PRIOR_LIMITED_CONTRACT_VERSION,
    PRIOR_ISOLATED_REVIEW_CONTRACT_VERSION,
    PRIOR_REVIEW_WORKSET_CONTRACT_VERSION,
    PRIOR_REVIEW_PARITY_CONTRACT_VERSION,
    PRIOR_TASK_COMPLETION_CONTRACT_VERSION,
    PRIOR_MEDICAL_CONTRACT_VERSION,
    PRIOR_UNIFIED_READ_CONTRACT_VERSION,
    SELF_REVIEW_LIMITED_CONTRACT_VERSION,
    PRIOR_BOUNDED_CONTRACT_VERSION,
    CONTROLLED_TOOL_NAME,
    controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_json_review_service import (
    bind_json_review, json_review_format_retry_enabled, with_json_review,
)
from app.services.document_source_relation_guard import SourceChoiceRelationError
from app.services.agent_input_measurement_client import AgentInputMeasurementClient, AgentInputMeasurementError
from app.services.agent_tool_result_projection_service import (
    normalize_public_tool_result_control,
)
from app.services.document_retrieval_gateway import AuthorizationContext
from app.services.document_structure_contract import FIGURE_TEXT_POLICY
from app.services.document_source_quote_publication_service import (
    STATUS_EXPERIMENT_UNAVAILABLE,
    STATUS_BUDGET_EXHAUSTED,
    STATUS_NO_QUALIFIED_EXCERPT,
    STATUS_REVIEW_FAILED,
    STATUS_REVIEW_INCOMPLETE,
    STATUS_RETRIEVAL_FAILED,
    STATUS_SELECTION_INVALID,
    STATUS_SOURCE_INVALID,
    STATUS_PUBLISHED,
    RETRIEVAL_FAILURE_DIAGNOSTIC_KEYS,
    build_controlled_excerpt_result_from_units,
    controlled_scope_documents,
    fixed_controlled_excerpt_result,
)
from app.services.document_source_limited_explanation_service import (
    MAX_SEGMENTS,
    CANDIDATE_BINDING_GUIDANCE,
    MAX_SEGMENT_CHARS,
    MAX_TOTAL_CHARS,
    CandidateUnissuedReferenceError,
    ReviewUnboundSegmentRefsError,
    build_explanation_candidate,
    apply_explanation_segment_updates,
    build_isolated_review_context,
    uses_native_notice_review_prompt,
    with_native_notice_review_prompt,
    conversation_record_from_snapshot,
    build_limited_explanation_result,
    project_isolated_review_agent_context,
    model_evidence_unit_view,
    review_allows_publication,
    review_publication_outcome,
    review_model_attempts,
    validate_isolated_review_response,
    bind_review_decisions,
    review_failure_diagnostics,
)
from app.services.document_source_reading_service import (
    MAX_FIND_UNITS,
    MAX_FIND_PREVIEW_BYTES,
    MAX_QUERY_UNITS,
    DocumentSourceReadingError,
    ReadingBudget,
    authorization_run_binding_id,
    browse_bound_units,
    find_bound_units,
    issue_browse_start,
    issue_anchor_window,
    browse_anchor_window,
    ANCHOR_CURSOR_VERSION,
    open_bound_units,
    prepare_query_read,
    prepare_small_document_query_read,
    revalidate_query_candidates_before_model,
    revalidate_selected_query_units,
    read_bound_projection_availability,
)


LEGACY_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v2"
PRIOR_BOUNDED_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v3"
MEASURED_BOUNDED_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v4"
PRIOR_LIMITED_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v5"
PRIOR_ISOLATED_REVIEW_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v6"
PRIOR_UNIFIED_READ_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v7"
PRIOR_REVIEW_WORKSET_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v8"
PRIOR_REVIEW_PARITY_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v9"
PRIOR_TASK_COMPLETION_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v10"
PRIOR_MEDICAL_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v11"
TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v12"
PRIOR_DOCTOR_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v13"
DOCTOR_TOOL_CONTRACT_VERSION = "default-agent-controlled-excerpt-tool/v14"
TERMINAL_REASON = "default_agent_controlled_excerpt_v1"
MIN_TERMINAL_DECISION_INPUT_BYTES = 4_096
_HOST_TERMINAL_INPUT_BUDGET_KEY = "_host_terminal_input_budget"
LEGACY_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION = (
    "default-agent-composable-completion-preflight/v1"
)
PRIOR_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION = (
    "default-agent-composable-completion-preflight/v2"
)
PREVIOUS_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION = (
    "default-agent-composable-completion-preflight/v3"
)
COMPOSABLE_COMPLETION_PREFLIGHT_VERSION = "default-agent-composable-completion-preflight/v4"
COMPOSABLE_COMPLETION_TERMINAL_REASON = "default_agent_composable_completion_preflight_v1"
SANDBOX_FILE_CALCULATION_DELIVERY_BASIS = "sandbox_file_calculation"
SANDBOX_FILE_CALCULATION_NOTICE = (
    "\n\n以上统计由对上传文件运行代码得出，执行记录见“执行过程”。"
    "资料库中未找到可引用原文，文中解释和建议未经资料核对，请人工核对。"
)
COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON = (
    "default_agent_composable_evidence_unavailable_v1"
)
COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON = (
    "default_agent_composable_evidence_result_v1"
)


class AgentControlledExcerptToolError(ValueError):
    def __init__(
        self,
        code: str,
        *,
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.details = dict(details or {})


def _completion_preflight_secret() -> bytes:
    secret = str(get_settings().jwt_secret or "").strip()
    if not secret:
        raise AgentControlledExcerptToolError(
            "agent_composable_completion_preflight_secret_unavailable",
            status_code=503,
        )
    return secret.encode("utf-8")


def _encode_completion_preflight(payload: dict[str, Any]) -> str:
    """Return a compact signed handle; the bound payload remains Host-persisted.

    v1 embedded the complete binding payload in the model-visible token.  That
    made an otherwise tiny verdict exceed the provider's bounded output on a
    real route.  v2 signs the same canonical binding without asking the model
    to copy it back.
    """
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    signature = hmac.new(_completion_preflight_secret(), raw, hashlib.sha256).digest()
    return "v2." + base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")


def _verify_completion_preflight(value: str, payload: dict[str, Any]) -> bool:
    expected = _encode_completion_preflight(payload)
    return hmac.compare_digest(str(value or ""), expected)


def _decode_completion_preflight(value: str) -> dict[str, Any]:
    """Decode only the historical self-contained v1 token format."""
    try:
        padded = str(value or "") + "=" * (-len(str(value or "")) % 4)
        encoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(encoded) < 33 or encoded[-33:-32] != b".":
            raise ValueError
        raw, signature = encoded[:-33], encoded[-32:]
        expected = hmac.new(_completion_preflight_secret(), raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        return payload
    except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AgentControlledExcerptToolError(
            "agent_composable_completion_token_invalid", status_code=409
        ) from exc


def _composable_publication_snapshot(tool_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    publications: list[dict[str, Any]] = []
    for row in tool_rows:
        result = row.get("result_json")
        if not isinstance(result, dict) or result.get("local_completion") is not True:
            continue
        publication_result = result.get("publication_result")
        publication = (
            publication_result.get("publication")
            if isinstance(publication_result, dict)
            else None
        )
        if not isinstance(publication, dict):
            continue
        publications.append({
            "publication_hash": str(publication.get("publication_hash") or ""),
            "mode": str(publication.get("mode") or ""),
            "body_markdown": str(publication.get("body_markdown") or ""),
        })
    return publications


def completion_preflight_user_messages(
    conn: Any, *, run_id: str, attempt_id: str,
) -> list[str]:
    """Read only user content up to this bound turn, never assistant claims."""
    rows = fetch_all(
        conn,
        """SELECT message.content
             FROM agent_host_runs host
             JOIN chat_agent_turns turn ON turn.runtime_run_id=host.runtime_run_id
             JOIN chat_messages current_message ON current_message.message_id=turn.user_message_id
             JOIN chat_messages message ON message.session_id=current_message.session_id
            WHERE host.runtime_run_id=%s AND host.attempt_id=%s
              AND message.seq<=current_message.seq AND message.role='user'
            ORDER BY message.seq""",
        (run_id, attempt_id),
    )
    return [str(row["content"]) for row in rows if row.get("content")]


def sandbox_execution_results(frozen: dict[str, Any], tool_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only persisted, successful execution receipts bound to this turn's files."""
    file_ids = set(frozen.get("runtime_file_ids") or [])
    results = []
    for row in tool_rows:
        result = row.get("result_json") or {}
        inputs = result.get("sandbox_input_files") or []
        if (row.get("tool_name") != "execute_command" or row.get("status") != "succeeded"
                or row.get("effect_committed") is not True or not row.get("receipt_id")
                or result.get("ok") is not True or result.get("exit_code") != 0
                or not inputs or not all(item.get("file_id") in file_ids for item in inputs)):
            continue
        results.append({"invocation_id": str(row["invocation_id"]), "receipt_id": str(row["receipt_id"]),
            "input_files": inputs, **{key: result[key] for key in
                ("command", "stdout", "stderr", "stdout_truncated", "stdout_offload_path") if key in result}})
    return results


def sandbox_file_calculation_receipts(
    frozen: dict[str, Any], tool_rows: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Project execution IDs only; fixed sources and existing publications stay unchanged."""
    from app.services.document_composable_chat_service import BINDING_KEY

    context = (frozen.get("composable_qfo_contract") or {}).get("document_context") or {}
    if BINDING_KEY in context or any(
        row.get("tool_name") == CONTROLLED_TOOL_NAME
        and (
            ((row.get("result_json") or {}).get("publication_result") or {})
            .get("publication", {}).get("status") == STATUS_PUBLISHED
        )
        for row in tool_rows
    ):
        return []
    return [
        {"invocation_id": result["invocation_id"], "receipt_id": result["receipt_id"]}
        for result in sandbox_execution_results(frozen, tool_rows)
    ]


def composable_completion_preflight_context(
    *,
    conn: Any = None,
    run_id: str,
    attempt_id: str,
    frozen_target: dict[str, Any],
    candidate_text: str,
    candidate_text_hash: str,
    current_round: int,
    tool_rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Freeze one semantic completion review before any candidate can publish."""

    contract = frozen_target.get("composable_qfo_contract")
    if not isinstance(contract, dict):
        return None
    candidate = str(candidate_text or "")
    actual_hash = hashlib.sha256(candidate.encode("utf-8")).hexdigest()
    if candidate_text_hash != actual_hash:
        raise AgentControlledExcerptToolError(
            "agent_composable_completion_candidate_hash_mismatch", status_code=409
        )
    publications = _composable_publication_snapshot(tool_rows)
    publications_hash = canonical_sha256(publications)
    token_payload = {
        "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "session_id": str(contract.get("chat_session_id") or ""),
        "actor_user_id": str(contract.get("actor_user_id") or ""),
        "contract_hash": canonical_sha256(contract),
        "current_round": int(current_round),
        "candidate_text_hash": actual_hash,
        "publications_hash": publications_hash,
    }
    token = _encode_completion_preflight(token_payload)
    user_request = str(
        frozen_target.get("execution_request")
        or frozen_target.get("current_user_message")
        or ""
    )
    user_messages = completion_preflight_user_messages(
        conn, run_id=run_id, attempt_id=attempt_id,
    ) if conn is not None else []
    if not user_messages and user_request:
        user_messages = [user_request]
    review_context = {
        "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
        "completion_token": token,
        "candidate_text_hash": actual_hash,
        "user_request": user_request,
        "conversation_user_messages": user_messages,
        # Present only when this turn has file calculations, so ordinary
        # retrieval payloads stay byte-identical to earlier versions.
        **({"sandbox_execution_results": sandbox}
           if (sandbox := sandbox_execution_results(frozen_target, tool_rows)) else {}),
        "candidate_text": candidate,
        "existing_publications": publications,
        **({"delivery_review": {
            "schema_version": "composable-delivery-coverage/v1",
            "instruction": "Judge all requested deliverables against the complete bound publication bodies and the permissible ordinary candidate. complete requires every requested part delivered; a gap acknowledgement is partial, not complete. Do not infer completeness from publication count, the latest direct verdict, or protocol success.",
        }} if controlled_contract_policy(contract.get("contract_version")).get("delivery_obligation") else {}),
        "decision_contract": {
            "not_required": (
                "Every visible statement in candidate_text is a genuinely independent ordinary "
                "task result, or a faithful extraction, summary, comparison, or calculation from the "
                "supplied user messages, attributed to conversation content. No external knowledge "
                "is needed for requested file calculations supported by sandbox_execution_results; "
                "attribute them to the user files and execution receipts. No external knowledge "
                "or medical judgment may be introduced; missing or conflicting facts remain explicit. "
                "A brief receipt acknowledgement for material supplied without a task is also allowed "
                "when it adds no factual or medical claims. Source-faithfulness does not authorize "
                "unsolicited processing: material without a task permits only a brief receipt acknowledgement, "
                "not a summary or factual preview."
            ),
            "publication_only": (
                "candidate_text contains only a status, acknowledgement, pointer, or restatement "
                "about existing_publications and no independently requested ordinary deliverable. "
                "The Host must publish the reviewed object without this candidate text."
            ),
            "required": (
                "The request or candidate contains an external source-dependent factual task not fully "
                "represented by existing_publications; normal QFO must continue before publication."
            ),
            "uncertain": (
                "The separation cannot be established reliably. Withhold the candidate and continue "
                "the evidence path or finish with an explicit Host status."
            ),
        },
    }
    return {
        "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
        "recovery_permitted": True,
        "_host_preflight_state": {
            "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            "candidate_text": candidate,
            "candidate_text_hash": actual_hash,
            "conversation_user_messages": user_messages,
            "publications": publications,
            "publications_hash": publications_hash,
        },
        "review_context": review_context,
        "recovery_prompt": "[HOST_COMPLETION_PREFLIGHT_V1]\n" + json.dumps(
            review_context, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ),
    }


def _execute_composable_completion_review(conn: Any, invocation: dict[str, Any]) -> dict[str, Any]:
    from app.services.agent_default_tool_spec_service import COMPOSABLE_COMPLETION_REQUIREMENTS

    # The Node Host appends its measured-input envelope to every controlled
    # tool call.  It is trusted execution metadata, not a model argument, and
    # must be projected away exactly as it is for Query/Find/Open/Review.
    args = _model_args(invocation)
    if "boundary_decision" in args:
        from app.services.agent_composable_parent_boundary_service import execute
        return execute(conn, invocation, args)
    _contract_value, _context, policy = _contract(invocation)
    expected_keys = {"action", "completion_token", "evidence_requirement"}
    if policy.get("delivery_obligation"):
        expected_keys.add("delivery_coverage")
    if set(args) != expected_keys:
        raise AgentControlledExcerptToolError("agent_composable_completion_review_args_invalid")
    coverage = args.get("delivery_coverage")
    if policy.get("delivery_obligation") and (not isinstance(coverage, str) or coverage not in {"complete", "partial", "undetermined"}):
        raise AgentControlledExcerptToolError("agent_composable_delivery_coverage_invalid")
    if args.get("action") != "completion_review":
        raise AgentControlledExcerptToolError("agent_composable_completion_review_action_invalid")
    requirement = str(args.get("evidence_requirement") or "")
    if requirement not in COMPOSABLE_COMPLETION_REQUIREMENTS:
        raise AgentControlledExcerptToolError("agent_composable_completion_review_verdict_invalid")
    completion_token = str(args.get("completion_token") or "")
    frozen = dict(invocation.get("frozen_target_json") or {})
    contract = frozen.get("composable_qfo_contract")
    _contract_value, _context, policy = _contract(invocation)
    host_current_round = invocation.get("host_current_round")
    legacy_payload: dict[str, Any] | None = None
    if completion_token.startswith("v2."):
        if host_current_round is None:
            raise AgentControlledExcerptToolError(
                "agent_composable_completion_review_binding_invalid", status_code=409
            )
        preflight_round = int(host_current_round) - 1
    else:
        legacy_payload = _decode_completion_preflight(completion_token)
        preflight_round = int(legacy_payload.get("current_round") or -1)
    persisted = fetch_one(
        conn,
        """SELECT response_json FROM agent_host_rounds
             WHERE runtime_run_id=%s AND round=%s""",
        (str(invocation.get("run_id") or ""), preflight_round),
    )
    persisted_state = (
        (persisted.get("response_json") or {}).get("composable_completion_preflight")
        if isinstance(persisted, dict) and isinstance(persisted.get("response_json"), dict)
        else None
    )
    persisted_version = (
        str(persisted_state.get("schema_version") or "")
        if isinstance(persisted_state, dict)
        else ""
    )
    payload = legacy_payload
    if persisted_version == COMPOSABLE_COMPLETION_PREFLIGHT_VERSION:
        payload = {
            "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            "run_id": str(invocation.get("run_id") or ""),
            "attempt_id": str(invocation.get("attempt_id") or ""),
            "session_id": str(contract.get("chat_session_id") or "")
            if isinstance(contract, dict)
            else "",
            "actor_user_id": str(contract.get("actor_user_id") or "")
            if isinstance(contract, dict)
            else "",
            "contract_hash": canonical_sha256(contract) if isinstance(contract, dict) else "",
            "current_round": preflight_round,
            "candidate_text_hash": str(persisted_state.get("candidate_text_hash") or ""),
            "publications_hash": str(persisted_state.get("publications_hash") or ""),
        }
    binding_valid = (
        isinstance(payload, dict)
        and payload.get("schema_version")
        in {
            LEGACY_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            PRIOR_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            PREVIOUS_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
        }
        and isinstance(contract, dict)
        and str(payload.get("run_id") or "") == str(invocation.get("run_id") or "")
        and str(payload.get("attempt_id") or "") == str(invocation.get("attempt_id") or "")
        and str(payload.get("session_id") or "") == str(invocation.get("resource_id") or "")
        and str(payload.get("actor_user_id") or "") == str(invocation.get("subject_user_id") or "")
        and str(payload.get("contract_hash") or "") == canonical_sha256(contract)
        and (
            host_current_round is None
            or int(payload.get("current_round") or -1) + 1 == int(host_current_round)
        )
        and isinstance(persisted_state, dict)
        and persisted_version == str(payload.get("schema_version") or "")
        and hashlib.sha256(
            str(persisted_state.get("candidate_text") or "").encode("utf-8")
        ).hexdigest()
        == str(payload.get("candidate_text_hash") or "")
        and str(persisted_state.get("candidate_text_hash") or "")
        == str(payload.get("candidate_text_hash") or "")
        and canonical_sha256(persisted_state.get("publications") or [])
        == str(payload.get("publications_hash") or "")
        and str(persisted_state.get("publications_hash") or "")
        == str(payload.get("publications_hash") or "")
        and (
            payload.get("schema_version") == LEGACY_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION
            or _verify_completion_preflight(completion_token, payload)
        )
    )
    if not binding_valid:
        raise AgentControlledExcerptToolError(
            "agent_composable_completion_review_binding_invalid", status_code=409
        )
    if requirement == "publication_only" and persisted_version != COMPOSABLE_COMPLETION_PREFLIGHT_VERSION:
        raise AgentControlledExcerptToolError("agent_composable_completion_review_verdict_invalid")
    from app.services.document_composable_chat_service import BINDING_KEY
    reported_requirement = requirement
    if BINDING_KEY in _context and requirement == "not_required":
        # A server-bound source contract cannot be exempted by a model verdict.
        requirement = "required"
    state = {
        "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
        "phase": "completion_review",
        "candidate_text_hash": str(payload["candidate_text_hash"]),
        "publications_hash": str(payload["publications_hash"]),
        "evidence_requirement": requirement,
        "reported_evidence_requirement": reported_requirement,
        **({"delivery_coverage": coverage} if coverage is not None else {}),
    }
    result = {
        "contract_version": str(policy["tool_contract_version"]),
        "ok": True,
        "status": (
            "ordinary_candidate_approved"
            if requirement == "not_required"
            else "evidence_required"
            if requirement == "required"
            else "evidence_requirement_uncertain"
        ),
        "phase": "completion_review",
        "completion_preflight": {
            "schema_version": COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            "candidate_text_hash": str(payload["candidate_text_hash"]),
            "publications_hash": str(payload["publications_hash"]),
            "evidence_requirement": requirement,
            **({"delivery_coverage": coverage} if coverage is not None else {}),
        },
        "_host_state": state,
        "_host_state_hash": canonical_sha256(state),
    }
    if requirement == "not_required":
        return {
            **result,
            "control": "terminate",
            "terminal": True,
            "terminal_reason": COMPOSABLE_COMPLETION_TERMINAL_REASON,
            "output": str(persisted_state.get("candidate_text") or ""),
        }
    tool_rows = _composable_completion_tool_rows(conn, invocation)
    completed_qfo = _completed_composable_qfo_status(
        conn, invocation, policy, rows_override=tool_rows,
    )
    if requirement == "publication_only" and completed_qfo is None:
        # A mistaken completion verdict has not failed a source read. Resume
        # the existing workset instead of closing it and losing the answer.
        prior = _prior_results(conn, invocation, policy, rows_override=tool_rows)
        return {
            **result,
            # Node compacts older QFO receipts. Repeat the already-issued
            # public workset, as normal read results do, so Explain can still
            # cite it without another Query/Read or a fresh reading grant.
            **({key: prior[-1][key] for key in (
                "units", "read_refs", "source_coverage", "source_availability_projection",
                "evidence_presentation_version",
            ) if key in prior[-1]} if prior else {}),
            "status": "evidence_required",
            "control": "continue",
            "terminal": False,
            "local_completion": True,
            "local_completion_reason": "completion_preflight_requires_evidence",
            "allowed_actions": sorted(_expected_actions(
                prior, policy, current_round=host_current_round,
                delivery_mode=_delivery_mode(invocation, policy),
            )),
            "protocol_error": {
                "code": "agent_composable_completion_publication_only_without_publication",
                "instruction": (
                    "尚无已发布的资料答案，不能选择 publication_only。检索或读取成功不等于答案已发布。"
                    "请沿用已读原文与引用，按当前 allowed_actions 提交 Explain，再经 Review 发布；"
                    "不要重置读取任务。若资料不足，明确说明未核实部分。"
                ),
            },
        }
    if requirement == "publication_only" and completed_qfo != "published":
        raise AgentControlledExcerptToolError(
            "agent_composable_completion_publication_only_without_publication",
            status_code=409,
        )
    if completed_qfo is not None:
        # The evidence subtask already reached an authoritative local result.
        # A later parent candidate may still contain an unsupported statement,
        # but reopening the same evidence task solely because the semantic
        # completion review says "required" cannot improve that frozen result.
        # Withhold the candidate and let the existing finalizer publish either
        # the guarded publication(s) or its fixed unavailable status.
        has_publication = completed_qfo == "published"
        return {
            **result,
            "status": (
                "guarded_evidence_result_finalized_candidate_withheld"
                if has_publication
                else "evidence_unavailable_after_completed_reading"
            ),
            "control": "terminate",
            "terminal": True,
            "terminal_reason": (
                COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON
                if has_publication
                else COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON
            ),
            "output": "",
        }
    recovery = controlled_no_tool_recovery_context(
        conn,
        run_id=str(invocation["run_id"]),
        attempt_id=str(invocation["attempt_id"]),
        frozen_target=frozen,
        current_round=int(host_current_round if host_current_round is not None else preflight_round + 1),
        tool_rows=[row for row in tool_rows if row.get("tool_name") in {None, CONTROLLED_TOOL_NAME}],
    )
    allowed_actions = recovery["allowed_actions"] if recovery is not None else ["query"]
    if "explain" in allowed_actions:
        instruction = (
            "Use Explain with the already delivered relevant units: submit explanation_segments with text "
            "and evidence_refs copied verbatim from each supporting unit's unit_ref. If candidate_ref_not_issued "
            "was reported, correct invalid_refs in the same candidate and resubmit Explain; do not Query just "
            "to repair identifiers. Keep unsupported gaps as 本轮未核实."
        )
    elif "revise" in allowed_actions:
        instruction = (
            "Use Revise to correct the existing rejected candidate according to its review and invalid_refs "
            "feedback, using exact delivered unit_ref values. Keep unsupported gaps as 本轮未核实."
        )
    elif "review" in allowed_actions:
        instruction = "The submitted candidate still requires the pending isolated Review before publication."
    elif "query" in allowed_actions:
        instruction = "Use Query to obtain relevant source units, then submit an evidence-bound candidate for Review."
    else:
        instruction = "Follow allowed_actions and the existing reading feedback; if no supported submission is affordable, Stop when allowed."
    return {
        **result,
        "control": "continue",
        "terminal": False,
        "local_completion": True,
        "local_completion_reason": "completion_preflight_requires_evidence",
        "allowed_actions": allowed_actions,
        "instruction": instruction + " Do not end with ordinary source-answer prose before source verification and publication.",
    }


def _composable_completion_tool_rows(conn: Any, invocation: dict[str, Any]) -> list[dict[str, Any]]:
    if conn.__class__ is object:
        return list(invocation.get("_test_prior_tool_rows") or [])
    from app.services.agent_tool_causal_order_service import (
        AgentToolCausalOrderError,
        causally_ordered_tool_rows,
    )
    try:
        return causally_ordered_tool_rows(
            conn,
            run_id=str(invocation["run_id"]),
            attempt_id=str(invocation["attempt_id"]),
            exclude_invocation_id=str(invocation["invocation_id"]) or None,
        )
    except AgentToolCausalOrderError as exc:
        raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc


def _completed_composable_qfo_status(
    conn: Any,
    invocation: dict[str, Any],
    policy: dict[str, Any],
    *,
    rows_override: list[dict[str, Any]] | None = None,
) -> str | None:
    """Return the latest committed local evidence result in this attempt."""
    rows = (
        rows_override if rows_override is not None
        else _composable_completion_tool_rows(conn, invocation)
    )
    reused_hash: str | None = None
    for row in reversed(rows):
        if row.get("tool_name") not in {None, CONTROLLED_TOOL_NAME}:
            continue
        result = row.get("result_json")
        if _is_failed_local_task(row, invocation, policy):
            state = result.get("_host_state")
            if not isinstance(state, dict) or canonical_sha256(state) != result.get("_host_state_hash"):
                raise AgentControlledExcerptToolError("agent_controlled_tool_history_invalid", status_code=409)
            return "unpublished"
        if (
            row.get("status") != "succeeded"
            or row.get("effect_committed") is not True
            or not isinstance(result, dict)
            or result.get("contract_version") != policy["tool_contract_version"]
            or result.get("phase") == "completion_review"
        ):
            continue
        state = result.get("_host_state")
        if (
            not isinstance(state, dict)
            or canonical_sha256(state) != str(result.get("_host_state_hash") or "")
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_tool_history_invalid", status_code=409
            )
        if result.get("local_completion") is True:
            if result.get("status") == "already_adopted":
                reused_hash = str(result.get("reused_publication_hash") or "")
                if not reused_hash:
                    raise AgentControlledExcerptToolError("agent_controlled_tool_history_invalid", status_code=409)
                continue
            if reused_hash is not None:
                publication = (result.get("publication_result") or {}).get("publication") or {}
                if publication.get("publication_hash") != reused_hash:
                    continue
                if publication.get("status") != STATUS_PUBLISHED:
                    raise AgentControlledExcerptToolError("agent_controlled_tool_history_invalid", status_code=409)
                return "published"
            if policy.get("completion_loop"):
                publication = (result.get("publication_result") or {}).get("publication") or {}
                return "published" if publication.get("status") == STATUS_PUBLISHED else "unpublished"
            return (
                "published"
                if isinstance(result.get("publication_result"), dict)
                else "unpublished"
            )
    if reused_hash is not None:
        raise AgentControlledExcerptToolError("agent_controlled_tool_history_invalid", status_code=409)
    return None


def _json_bytes(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )


def _authorization(invocation: dict[str, Any]) -> AuthorizationContext:
    frozen = dict(invocation.get("frozen_target_json") or {})
    return AuthorizationContext(
        kind="agent_run",
        actor_user_id=str(invocation.get("subject_user_id") or ""),
        persisted_run_id=str(invocation.get("run_id") or ""),
        session_id=str(invocation.get("resource_id") or ""),
        attempt_id=str(invocation.get("attempt_id") or ""),
        invocation_id=str(invocation.get("invocation_id") or ""),
    )


def _authorization_session_id(context: AuthorizationContext) -> str:
    return ":".join(
        (
            "agent_run",
            str(context.persisted_run_id or ""),
            str(context.attempt_id or ""),
            str(context.invocation_id or ""),
            str(context.session_id or ""),
        )
    )


def _contract(
    invocation: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    frozen = invocation.get("frozen_target_json")
    controlled = (
        frozen.get("controlled_publication_contract")
        if isinstance(frozen, dict)
        else None
    )
    contract = (
        controlled
        if isinstance(controlled, dict)
        else frozen.get("composable_qfo_contract")
        if isinstance(frozen, dict)
        else None
    )
    expected_hash = (
        frozen.get("controlled_publication_contract_hash")
        if isinstance(controlled, dict)
        else frozen.get("composable_qfo_contract_hash")
        if isinstance(frozen, dict)
        else None
    )
    if (
        not isinstance(contract, dict)
        or contract.get("contract_version") not in {
            COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION,
            COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
            COMPOSABLE_REFERENCE_CONTRACT_VERSION,
            COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION,
            COMPOSABLE_MODEL_VIEW_CONTRACT_VERSION,
            COMPOSABLE_ANSWER_SUPPORT_CONTRACT_VERSION,
            COMPOSABLE_JOINED_READING_CONTRACT_VERSION,
            COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION,
            COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION,
            COMPOSABLE_DELIVERY_CONTRACT_VERSION,
            CONTRACT_VERSION,
            PRIOR_DOCTOR_TEST_CONTRACT_VERSION,
            DOCTOR_TEST_CONTRACT_VERSION,
            LEGACY_CONTRACT_VERSION,
            MEASURED_BOUNDED_CONTRACT_VERSION,
            PRIOR_LIMITED_CONTRACT_VERSION,
            PRIOR_ISOLATED_REVIEW_CONTRACT_VERSION,
            PRIOR_UNIFIED_READ_CONTRACT_VERSION,
            PRIOR_REVIEW_WORKSET_CONTRACT_VERSION,
            PRIOR_REVIEW_PARITY_CONTRACT_VERSION,
            PRIOR_TASK_COMPLETION_CONTRACT_VERSION,
            PRIOR_MEDICAL_CONTRACT_VERSION,
            SELF_REVIEW_LIMITED_CONTRACT_VERSION,
            PRIOR_BOUNDED_CONTRACT_VERSION,
        }
        or canonical_sha256(contract)
        != str(expected_hash or "")
        or str(contract.get("actor_user_id") or "")
        != str(invocation.get("subject_user_id") or "")
        or str(contract.get("chat_session_id") or "")
        != str(invocation.get("resource_id") or "")
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_publication_contract_invalid", status_code=409
        )
    context = contract.get("document_context")
    if not isinstance(context, dict):
        raise AgentControlledExcerptToolError(
            "agent_controlled_publication_contract_invalid", status_code=409
        )
    policy = controlled_contract_policy(contract.get("contract_version"))
    from app.services.document_evidence_presentation_service import enabled
    policy = {**policy, "evidence_presentation": enabled(context), "evidence_presentation_version": context.get("evidence_presentation_version")}
    from app.services.document_composable_chat_service import BINDING_KEY, require_available
    if BINDING_KEY in context:
        require_available()
    if policy.get("completion_loop") and not _is_composable_qfo(invocation):
        raise AgentControlledExcerptToolError(
            "agent_controlled_publication_contract_invalid", status_code=409
        )
    if _is_composable_qfo(invocation):
        # A dedicated document session binds one page selector to excerpt or
        # explanation.  Ordinary Chat has no such selector: both outcomes are
        # locally safe because Select is Host-rendered and Explain still needs
        # the existing isolated Review.  Only remove that UI-owned exclusivity;
        # source, reading, review and publication rules stay identical.
        policy = {**policy, "delivery_mode_bound": bool(policy.get("delivery_obligation"))}
    if policy.get("delivery_obligation"):
        requirement = context.get("delivery_requirement") or {}
        if requirement.get("mode") not in {"excerpt", "explanation"}:
            raise AgentControlledExcerptToolError("agent_controlled_delivery_mode_invalid", status_code=409)
        target_ids = set(requirement.get("target_document_ids") or [])
        if target_ids:
            docs = [doc for doc in _scope_contexts(context) if doc["source_document_id"] in target_ids]
            if len(docs) != len(target_ids):
                raise AgentControlledExcerptToolError("agent_controlled_target_document_invalid", status_code=409)
    from app.services.chat_source_continuation_policy import enabled as continuation_enabled
    from app.services.document_source_continuation_service import VERSION as CONTINUATION_VERSION
    context = dict(context)
    if continuation_enabled(invocation.get("frozen_target_json") or {}):
        context["source_continuation_policy"] = CONTINUATION_VERSION
        if isinstance(context.get("documents"), list):
            context["documents"] = [{**doc, "source_continuation_policy": CONTINUATION_VERSION}
                                    for doc in context["documents"]]
    return dict(contract), context, policy


def _is_composable_qfo(invocation: dict[str, Any]) -> bool:
    frozen = invocation.get("frozen_target_json")
    return bool(
        isinstance(frozen, dict)
        and frozen.get("controlled_publication_contract") is None
        and frozen.get("composable_qfo_enabled") is True
    )


def _delivery_mode(invocation: dict[str, Any], policy: dict[str, Any]) -> str:
    """Return the Host-frozen per-turn output form for the v10 contract."""

    if not policy.get("delivery_mode_bound"):
        return ""
    frozen = invocation.get("frozen_target_json")
    value = frozen.get("controlled_output_mode") if isinstance(frozen, dict) else None
    if policy.get("delivery_obligation"):
        value = (((frozen or {}).get("composable_qfo_contract") or {}).get("document_context") or {}).get("delivery_requirement", {}).get("mode")
    if value not in {"excerpt", "explanation"}:
        raise AgentControlledExcerptToolError(
            "agent_controlled_delivery_mode_invalid", status_code=409
        )
    return str(value)


def _prior_results(
    conn: Any,
    invocation: dict[str, Any],
    policy: dict[str, Any],
    rows_override: list[dict[str, Any]] | None = None,
    all_tasks: bool = False,
) -> list[dict[str, Any]]:
    if rows_override is not None:
        rows = rows_override
    elif policy.get("causal_receipt_order"):
        from app.services.agent_tool_causal_order_service import (
            AgentToolCausalOrderError,
            causally_ordered_tool_rows,
        )
        try:
            rows = causally_ordered_tool_rows(
                conn,
                run_id=str(invocation["run_id"]),
                attempt_id=str(invocation["attempt_id"]),
                tool_name=CONTROLLED_TOOL_NAME,
                # Before-model/no-tool checks have no current invocation.
                # The causal reader's nullable parameter means no exclusion;
                # an empty UUID is not a valid database identity.
                exclude_invocation_id=str(invocation["invocation_id"]) or None,
            )
        except AgentToolCausalOrderError as exc:
            raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc
    else:
        rows = fetch_all(
            conn,
            """SELECT invocation.invocation_id,receipt.status,receipt.effect_committed,
                  receipt.result_json
             FROM domain_tool_invocations invocation
             JOIN domain_tool_receipts receipt
               ON receipt.invocation_id=invocation.invocation_id
            WHERE invocation.run_id=%s AND invocation.attempt_id=%s
              AND invocation.tool_name=%s
              AND invocation.invocation_id<>%s
            ORDER BY invocation.created_at,invocation.tool_batch_id,
                     invocation.tool_batch_index,invocation.invocation_id""",
            (
                invocation["run_id"], invocation["attempt_id"],
                CONTROLLED_TOOL_NAME, invocation["invocation_id"],
            ),
        )
    results: list[dict[str, Any]] = []
    for row in rows:
        result = row.get("result_json")
        if row.get("status") is None and row.get("job_state") in {"accepted", "running"}:
            # Pending execution is not malformed evidence. It must settle at
            # the gateway before another model round can adopt its result.
            raise AgentControlledExcerptToolError(
                "agent_controlled_tool_pending", status_code=409
            )
        failed_local_task = _is_failed_local_task(row, invocation, policy)
        if (
            (not failed_local_task and (row.get("status") != "succeeded"
             or row.get("effect_committed") is not True))
            or not isinstance(result, dict)
            or result.get("contract_version") != policy["tool_contract_version"]
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_tool_history_invalid", status_code=409
            )
        state = result.get("_host_state")
        if (
            not isinstance(state, dict)
            or canonical_sha256(state) != str(result.get("_host_state_hash") or "")
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_tool_history_invalid", status_code=409
            )
        if (
            bool(policy.get("measured_terminal_input_budget"))
            and result.get("terminal") is not True
            and result.get("local_completion") is not True
        ):
            terminal_budget = state.get("terminal_input_budget")
            if not isinstance(terminal_budget, dict):
                raise AgentControlledExcerptToolError(
                    "agent_controlled_tool_history_invalid", status_code=409
                )
            unsigned = {
                key: value
                for key, value in terminal_budget.items()
                if key != "state_hash"
            }
            v1_fields = {
                    "schema_version",
                    "current_model_payload_hash",
                    "current_model_input_bytes",
                    "cumulative_before_terminal",
                    "next_terminal_input_bytes",
                    "cumulative_after_terminal",
                    "max_cumulative_model_input_bytes",
                    "read_action_permitted",
                    "terminal_action_permitted",
                    "state_hash",
                }
            v2_fields = v1_fields | {
                "completion_chain_reserved_bytes",
                "completion_chain_required_bytes",
                "completion_chain_kind",
                "next_read_growth_reserved_bytes",
            }
            v3_fields = v2_fields | {
                "cumulative_model_input_limit_enabled",
                "max_single_model_input_bytes",
                "resource_policy",
            }
            schema = str(terminal_budget.get("schema_version") or "")
            valid_shape = (
                set(terminal_budget) == v1_fields
                and schema == "agent-terminal-input-budget-state/v1"
            ) or (
                policy.get("completion_chain_budget")
                and set(terminal_budget) == v2_fields
                and schema == "agent-terminal-input-budget-state/v2"
            ) or (
                policy.get("completion_chain_budget")
                and policy.get("cumulative_model_input_limit_enabled") is False
                and set(terminal_budget) == v3_fields
                and schema == "agent-terminal-input-budget-state/v3"
            )
            if (
                not valid_shape
                or canonical_sha256(unsigned)
                != str(terminal_budget.get("state_hash") or "")
            ):
                raise AgentControlledExcerptToolError(
                    "agent_controlled_tool_history_invalid", status_code=409
                )
        if result.get("phase") == "completion_review":
            # Both the evidence-requirement preflight and the parent boundary
            # belong to parent completion, not the local reading state machine.
            # Validate their receipts above, but never use them as a reading
            # task's start, budget, workset, or local_task_start_index entry.
            # Parent model usage remains in the Host round ledger.
            continue
        results.append(dict(result))
    if _is_composable_qfo(invocation):
        if policy.get("delivery_obligation"):
            if all_tasks:
                return results
            start = int((results[-1].get("_host_state") or {}).get("local_task_start_index") or 0) if results else 0
            if start < 0 or start > len(results):
                raise AgentControlledExcerptToolError("agent_controlled_local_task_binding_invalid", status_code=409)
            results = results[start:]
        last_completion = -1
        for index, result in enumerate(results):
            if policy.get("completion_loop") and (result.get("_host_state") or {}).get(
                "qfo_closed_for_parent_turn"
            ) is True:
                # A failed local task is not a fresh reading grant. Keep the
                # durable closed receipt across restart, even after later calls.
                return results[: index + 1]
            if result.get("local_completion") is True:
                last_completion = index
        if last_completion >= 0 and not policy.get("delivery_obligation"):
            results = results[last_completion + 1 :]
    if len(results) >= int(policy["max_tool_actions"]) and not policy.get("completion_loop"):
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_action_budget_exhausted", status_code=409
        )
    if results and policy.get("delivery_obligation") and conn.__class__ is not object:
        # Attribute completed ordinary/Skill tool rounds from the existing
        # Host round + invocation ledger. No new usage ledger is introduced.
        state = dict(results[-1]["_host_state"])
        rows = fetch_all(conn, """WITH rounds AS (
            SELECT round,created_at,lead(created_at) OVER (ORDER BY round) AS next_at
            FROM agent_host_rounds WHERE runtime_run_id=%s AND attempt_id=%s
        ) SELECT rounds.round FROM rounds JOIN domain_tool_invocations invocation
          ON invocation.run_id=%s AND invocation.attempt_id=%s
          AND invocation.created_at>=rounds.created_at
          AND (rounds.next_at IS NULL OR invocation.created_at<rounds.next_at)
          WHERE rounds.round>%s GROUP BY rounds.round
          HAVING bool_and(invocation.tool_name<>%s)""",
          (invocation["run_id"],invocation["attempt_id"],invocation["run_id"],invocation["attempt_id"],
           int(state.get("local_start_parent_round") or 0),CONTROLLED_TOOL_NAME))
        state["unrelated_parent_rounds"] = [int(row["round"]) for row in rows]
        results[-1] = {**results[-1], "_host_state": state, "_host_state_hash": canonical_sha256(state)}
    return results


def _is_failed_local_task(row: dict[str, Any], invocation: dict[str, Any], policy: dict[str, Any]) -> bool:
    """A failed receipt can close a local task, never supply evidence."""
    result = row.get("result_json")
    if not (_is_composable_qfo(invocation) and policy.get("completion_loop")
            and row.get("status") in {"failed", "cancelled"}
            and row.get("effect_committed") is False and isinstance(result, dict)):
        return False
    failure = result.get("execution_failure")
    publication = (result.get("publication_result") or {}).get("publication") or {}
    return bool(
        isinstance(failure, dict)
        and failure.get("invocation_id") == str(row.get("invocation_id") or "")
        and failure.get("run_id") == invocation.get("run_id")
        and failure.get("attempt_id") == invocation.get("attempt_id")
        and failure.get("error_code") == row.get("error_code")
        and row.get("error_code")
        and result.get("contract_version") == policy["tool_contract_version"]
        and result.get("local_completion") is True
        and (result.get("terminal") is False or (
            result.get("terminal") is True
            and row.get("error_code") in {"agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"}
            and result.get("control") == "terminate"
            and result.get("terminal_reason") == COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON
            and result.get("output") == ""
        ))
        and result.get("qfo_closed_for_parent_turn") is True
        and (result.get("_host_state") or {}).get("qfo_closed_for_parent_turn") is True
        and publication.get("status") in ({STATUS_RETRIEVAL_FAILED, STATUS_REVIEW_INCOMPLETE}
            if policy.get("review_failure_diagnostics") else {STATUS_RETRIEVAL_FAILED})
        and not row.get("evidence_refs") and not row.get("artifact_refs")
        and not result.get("units") and not result.get("evidence_refs")
    )


def controlled_execution_failure_result(conn: Any, invocation: dict[str, Any], error_code: str) -> dict[str, Any] | None:
    """Project a Host execution failure through the existing local terminal.

    The executor keeps the receipt failed/noncommitted. This object is not a
    successful read or a model Stop, and carries no newly read units.
    """
    if not _is_composable_qfo(invocation):
        return None
    _, context, policy = _contract(invocation)
    if not policy.get("completion_loop"):
        return None
    prior = _prior_results(conn, invocation, policy)
    from app.services.source_read_lifecycle_service import carrier
    tracker = carrier(invocation)
    audit = tracker.snapshot() if tracker is not None else None
    budget = _reading_budget(prior, policy)
    if audit is not None and audit["cumulative"] is not None:
        budget.action_count = audit["cumulative"]["action_count"]
        budget.consumed_bytes = audit["cumulative"]["consumed_bytes"]
    result = _fixed_terminal(
        context=context, phase=str((invocation.get("args_json") or {}).get("action") or "query"),
        publication_status=STATUS_RETRIEVAL_FAILED, failure_kind=error_code,
        prior=prior, budget=budget, policy=policy,
        retrieval_failure_details=invocation.get("_host_query_diagnostics"),
    )
    if audit is not None:
        result["_host_source_read_consumption"] = audit
        result["_host_state"]["source_read_consumption_status"] = audit["status"]
        result["_host_state_hash"] = canonical_sha256(result["_host_state"])
    result = _localize_terminal(result, policy)
    result.update({
        "ok": False, "status": "failed", "error": error_code,
        "execution_failure": {
            "invocation_id": str(invocation["invocation_id"]), "run_id": invocation["run_id"],
            "attempt_id": invocation["attempt_id"], "error_code": error_code,
        },
    })
    # Deadline settlement is a technical closeout, never a new reading grant.
    # The ordinary local-terminal path goes through parent-boundary attachment;
    # executor/cancellation failures bypass it. Reuse the existing Host finalizer
    # directly: it alone revalidates prior publications and qualifies completion.
    from app.services.agent_composable_parent_boundary_service import enabled, _terminal
    if enabled(invocation) and error_code in {
        "agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch",
    }:
        result = _terminal(result, unfinished=True)
        result["parent_unfinished_status"] = (
            "本次资料工具超时，查证与复核未能完成；已通过复核的结果（如有）已保留，"
            "其余内容尚未核实。这不表示资料中没有相关依据。"
        )
    return result


def _state_actions(
    phase: str,
    host_state: Any,
    policy: dict[str, Any] | None = None,
) -> set[str]:
    """Derive advertised and enforced actions from Host-owned state.

    A Find result cannot advertise Open when it issued no usable open refs (or
    when the bounded reader has no capacity left).  The public
    ``allowed_actions`` field is intentionally not an input to this decision.
    """

    state = host_state if isinstance(host_state, dict) else {}
    resolved_policy = policy or controlled_contract_policy(LEGACY_CONTRACT_VERSION)
    if phase == "startup" and resolved_policy.get("recoverable_protocol_errors"):
        return {"query"}
    if resolved_policy.get("limited_explanation") and isinstance(
        state.get("pending_explanation"), dict
    ):
        return {"review", "stop"}
    if (
        resolved_policy.get("single_revision")
        and not resolved_policy.get("completion_loop")
        and phase == "review_rejected"
        and int(state.get("revision_index") or 0) == 0
    ):
        return {"revise", "stop"}
    if bool(resolved_policy.get("continuable_reading")):
        reading = state.get("reading_budget")
        consumed = (
            int((reading or {}).get("consumed_bytes") or 0)
            if isinstance(reading, dict)
            else 0
        )
        actions = (
            int((reading or {}).get("action_count") or 0)
            if isinstance(reading, dict)
            else 0
        )
        tool_actions = int(state.get("tool_action_count") or 0)
        model_input = int(state.get("model_input_bytes") or 0)
        terminal_budget = state.get("terminal_input_budget")
        measured_budget_allows_read = (
            not bool(resolved_policy.get("measured_terminal_input_budget"))
            or not isinstance(terminal_budget, dict)
            or terminal_budget.get("read_action_permitted") is True
        )
        legacy_budget_allows_read = (
            bool(resolved_policy.get("measured_terminal_input_budget"))
            or not bool(
                resolved_policy.get("cumulative_model_input_limit_enabled", True)
            )
            or model_input + MIN_TERMINAL_DECISION_INPUT_BYTES
            <= int(resolved_policy["max_cumulative_model_input_bytes"])
        )
        can_read = (
            consumed < int(resolved_policy["max_source_text_bytes"])
            and actions < int(resolved_policy["max_reading_actions"])
            and tool_actions < int(resolved_policy["max_tool_actions"]) - 1
            and measured_budget_allows_read
            and legacy_budget_allows_read
        )
        read_units = state.get("read_units")
        open_descriptors = state.get("open_descriptors")
        opened_refs = {
            str(value or "") for value in state.get("opened_open_refs") or []
        }
        exact_open_available = any(
            isinstance(item, dict)
            and str(item.get("open_ref") or "")
            and str(item.get("open_ref") or "") not in opened_refs
            and not str(item.get("_already_read_unit_ref") or "")
            for item in (open_descriptors if isinstance(open_descriptors, list) else [])
        )
        used_cursors = {
            str(value or "") for value in state.get("used_cursor_refs") or []
        }
        cursor_available = any(
            isinstance(item, dict)
            and str(item.get("cursor_ref") or "")
            and str(item.get("cursor_ref") or "") not in used_cursors
            for item in (
                state.get("browse_cursors")
                if isinstance(state.get("browse_cursors"), list)
                else []
            )
        )
        allowed = {"stop"}
        if isinstance(read_units, list) and read_units:
            delivery_mode = str(state.get("delivery_mode") or "")
            if not resolved_policy.get("delivery_mode_bound") or delivery_mode == "excerpt":
                allowed.add("select")
            # ``explain`` is deliberately non-terminal and must always leave
            # one more tool action for the Host-bound review/stop decision.
            if (
                resolved_policy.get("limited_explanation")
                and tool_actions < int(resolved_policy["max_tool_actions"]) - 1
                and (
                    not resolved_policy.get("delivery_mode_bound")
                    or delivery_mode == "explanation"
                )
            ):
                allowed.add("explain")
        if can_read:
            allowed.add("find")
            if exact_open_available or cursor_available:
                allowed.add(
                    "read" if resolved_policy.get("unified_read_ref") else "open"
                )
        if state.get("missing_required_source_pages") or state.get("requested_continuation_unread"):
            allowed.difference_update({"select", "explain", "revise"})
        return allowed
    if phase == "query":
        return {"select", "find", "stop"}
    if phase == "find":
        descriptors = state.get("find_matches")
        refs = {
            str(item.get("open_ref") or "")
            for item in descriptors
            if isinstance(descriptors, list) and isinstance(item, dict)
            and str(item.get("open_ref") or "")
        } if isinstance(descriptors, list) else set()
        reading = state.get("reading_budget")
        consumed = int((reading or {}).get("consumed_bytes") or 0) if isinstance(reading, dict) else 0
        actions = int((reading or {}).get("action_count") or 0) if isinstance(reading, dict) else 0
        open_available = (
            bool(refs)
            and consumed < int(resolved_policy["max_source_text_bytes"])
            and actions < int(resolved_policy["max_tool_actions"])
        )
        return {"open", "stop"} if open_available else {"stop"}
    if phase == "open":
        return {"select", "stop"}
    return set()


def _completion_loop_budget(
    state: dict[str, Any], policy: dict[str, Any], *, current_round: int | None = None,
) -> dict[str, int]:
    from app.services.agent_runtime_phase6_host_service import COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS

    start = state.get("local_start_parent_round")
    current = state.get("parent_model_round") if current_round is None else current_round
    if (
        not isinstance(start, int) or isinstance(start, bool) or start < 0
        or not isinstance(current, int) or isinstance(current, bool) or current < start
    ):
        raise AgentControlledExcerptToolError("agent_controlled_local_model_identity_invalid", status_code=409)
    unrelated = {n for n in state.get("unrelated_parent_rounds") or [] if isinstance(n, int) and start < n <= current}
    used = current - start - len(unrelated)
    return {
        "local_start_parent_round": start,
        "parent_model_round": current,
        "local_model_calls": used,
        "remaining_local_models": max(0, int(policy["max_model_rounds"]) - used),
        "remaining_parent_models": max(0, COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS - current),
        "remaining_tools": max(0, int(policy["max_tool_actions"]) - int(state.get("tool_action_count") or 0)),
        "remaining_reads": max(0, int(policy["max_reading_actions"]) - int((state.get("reading_budget") or {}).get("action_count") or 0)),
        "parent_finish_model_reserve": int(state.get("parent_finish_model_reserve", 2)),
    }


def _completion_action_costs(state: dict[str, Any], policy: dict[str, Any]) -> dict[str, tuple[int, int, int]]:
    # Tool / model / reading costs from the next action through publication.
    # A length recovery consumes a model round but never a successful tool call.
    attempts = review_model_attempts(str(policy["tool_contract_version"]))
    pending = state.get("pending_review_context")
    review_attempts = attempts
    # A JSON format correction is optional. Check its remaining round when
    # requested, without reserving an extra round on every successful review.
    if isinstance(pending, dict) and not json_review_format_retry_enabled(pending):
        review_attempts = int(pending["review_execution"]["max_attempts"])
        used = max(0, int(state.get("parent_model_round") or 0)
                   - int(state.get("pending_review_start_parent_round", state.get("parent_model_round") or 0)))
        review_attempts = max(1, review_attempts - used)
    excerpt = policy.get("delivery_mode_bound") and state.get("delivery_mode") == "excerpt"
    finish_tools, finish_models = (1, 1) if excerpt else (2, 1 + attempts)
    costs = {
        "query": (1 + finish_tools, 1 + finish_models, 1),
        "find": (2 + finish_tools, 2 + finish_models, 2),
        "read": (1 + finish_tools, 1 + finish_models, 1),
        "explain": (2, 1 + attempts, 0), "revise": (2, 1 + attempts, 0),
        "review": (1, review_attempts, 0), "select": (1, 1, 0), "stop": (1, 1, 0),
    }

    if (state.get("comparison_find_progress") and policy.get("full_candidate_revision")
            and not excerpt):
        # Named comparisons need the existing Revise + Review chain when the
        # first review rejects a binding. Do not spend that room on more reading.
        for action in ("query", "find", "read"):
            tools, models, reads = costs[action]
            costs[action] = (tools + 2, models + 1 + attempts, reads)
    return costs


def _parent_finish_reserve(invocation: dict[str, Any]) -> int:
    from app.services.agent_composable_parent_boundary_service import enabled
    return 1 if enabled(invocation) else 2


def _completion_filter_diagnostics(state: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    counts = _completion_loop_budget(state, policy)
    blocked = {}
    costs = _completion_action_costs(state, policy)
    for action, (tools, models, reads) in costs.items():
        reasons = []
        if tools > counts["remaining_tools"]:
            reasons.append("tool_actions")
        if models > counts["remaining_local_models"]:
            reasons.append("local_model_calls")
        if models + counts["parent_finish_model_reserve"] > counts["remaining_parent_models"]:
            reasons.append("parent_model_calls_with_finish_reserve")
        if reads > counts["remaining_reads"]:
            reasons.append("reading_actions")
        if reads and int((state.get("reading_budget") or {}).get("consumed_bytes") or 0) >= int(policy["max_source_text_bytes"]):
            reasons.append("source_text_bytes")
        if reads and state.get("reading_converged_after_no_progress"):
            reasons.append("reading_no_progress")
        if reads and state.get("reading_closed_for_input_budget"):
            reasons.append("single_input_capacity")
        if action == "query" and int(state.get("query_no_progress_count") or 0) >= 2:
            reasons.append("semantic_query_no_progress")
        if reasons:
            blocked[action] = reasons
    eligible = _state_actions(str(state.get("phase") or ""), state, policy) - {"stop"}
    constrained = any(blocked.get(action) for action in eligible)
    return {"reason": "completion_chain_capacity" if constrained else "no_useful_next_action",
            "counts": counts, "action_costs": costs, "blocked_actions": blocked,
            "source_bytes": (state.get("reading_budget") or {}).get("consumed_bytes", 0),
            "source_bytes_limit": policy["max_source_text_bytes"],
            "reading_converged": bool(state.get("reading_converged_after_no_progress"))}


def _allowed_actions_for_state(
    phase: str, host_state: Any, policy: dict[str, Any] | None = None,
) -> set[str]:
    resolved = policy or controlled_contract_policy(LEGACY_CONTRACT_VERSION)
    state = host_state if isinstance(host_state, dict) else {}
    actions = _state_actions(phase, state, resolved)
    if not resolved.get("completion_loop"):
        return actions
    if state.get("qfo_closed_for_parent_turn") is True:
        return set()
    if state.get("reading_converged_after_no_progress") is True or state.get("reading_closed_for_input_budget") is True:
        # Repeated navigation cannot invalidate already delivered evidence.
        # Converge through the existing candidate/review path, with its normal
        # source, completeness and budget checks; do not re-open this loop.
        actions -= {"query", "find", "read", "open"}
    if (resolved.get("delivery_obligation") and not state.get("pending_explanation")
            and not state.get("rejected_explanation") and not state.get("reading_converged_after_no_progress")
            and not state.get("reading_closed_for_input_budget")
            and int(state.get("query_no_progress_count") or 0) < 2):
        actions.add("query")
    if int(state.get("comparison_find_no_progress_count") or 0) >= 2:
        actions.discard("find")
    counts = _completion_loop_budget(state, resolved)
    if isinstance(state.get("rejected_explanation"), dict):
        actions -= {"select", "explain"}
        if (int(state.get("revision_index") or 0) == 0
                or state.get("citation_binding_revision_pending") is True):
            actions.add("revise")
    if (state.get("table_route") or {}).get("status") == "pending":
        actions &= {"explain"}
    costs = _completion_action_costs(state, resolved)
    return {
        action for action in actions
        if action in costs
        and costs[action][0] <= counts["remaining_tools"]
        and costs[action][1] <= counts["remaining_local_models"]
        and costs[action][1] + counts["parent_finish_model_reserve"] <= counts["remaining_parent_models"]
        and costs[action][2] <= counts["remaining_reads"]
    }


def _expected_actions(
    prior: list[dict[str, Any]],
    policy: dict[str, Any] | None = None,
    *, current_round: int | None = None, delivery_mode: str = "explanation",
    parent_finish_model_reserve: int = 2,
) -> set[str]:
    if not prior:
        if (policy or {}).get("delivery_obligation"):
            from app.services.agent_runtime_phase6_host_service import COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS
            minimum_chain = _completion_action_costs({"delivery_mode": delivery_mode}, policy)["query"][1] + parent_finish_model_reserve
            if current_round is not None and COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS - current_round < minimum_chain:
                return set()
        return {"query"}
    last = prior[-1]
    if last.get("terminal") is True:
        return set()
    phase = str(last.get("phase") or "")
    state = dict(last.get("_host_state") or {})
    if (policy or {}).get("completion_loop") and current_round is not None:
        state["parent_model_round"] = current_round
    actions = _allowed_actions_for_state(phase, state, policy)
    if (policy or {}).get("completion_loop"):
        # The measured public payload may have removed actions for byte
        # capacity. Never re-grant them from an unmeasured state calculation.
        actions &= set(last.get("allowed_actions") or [])
    return actions


def controlled_no_tool_recovery_context(
    conn: Any,
    *,
    run_id: str,
    attempt_id: str,
    frozen_target: dict[str, Any],
    current_round: int,
    tool_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the Host-owned next-action set for one no-tool recovery.

    The model's draft text is deliberately absent.  This derives the same
    transition set used by ``execute_controlled_excerpt_tool`` from durable
    receipts, so a recovery reminder cannot invent Query, reading, or terminal
    permission.
    """

    controlled_contract = frozen_target.get("controlled_publication_contract")
    contract = (
        controlled_contract
        if isinstance(controlled_contract, dict)
        else frozen_target.get("composable_qfo_contract")
        if frozen_target.get("composable_qfo_enabled") is True
        else None
    )
    if not isinstance(contract, dict):
        return None
    invocation = {
        "run_id": run_id,
        "attempt_id": attempt_id,
        # There is no current tool invocation.  Durable invocation ids are
        # non-empty, so the existing history reader includes every prior
        # controlled-tool receipt for this attempt.
        "invocation_id": "",
        "subject_user_id": str(contract.get("actor_user_id") or ""),
        "resource_id": str(contract.get("chat_session_id") or ""),
        "frozen_target_json": frozen_target,
    }
    try:
        _contract_value, _context, policy = _contract(invocation)
    except AgentControlledExcerptToolError:
        return None
    if not bool(policy.get("no_tool_terminal_recovery")):
        return None
    prior = _prior_results(conn, invocation, policy, rows_override=tool_rows)
    allowed_actions = sorted(_expected_actions(prior, policy, current_round=current_round,
        delivery_mode=_delivery_mode(invocation, policy), parent_finish_model_reserve=_parent_finish_reserve(invocation)))
    max_model_rounds = int(policy["max_model_rounds"])
    remaining_model_rounds = max(0, max_model_rounds - int(current_round))
    if policy.get("completion_loop"):
        state = (prior[-1].get("_host_state") or {}) if prior else None
        if state and state.get("qfo_closed_for_parent_turn") is True:
            remaining_model_rounds = 0
        elif state:
            remaining_model_rounds = _completion_loop_budget(
                state, policy, current_round=current_round
            )["remaining_local_models"]
        else:
            remaining_model_rounds = max_model_rounds
    phase = (
        "startup"
        if not prior
        else str((prior[-1].get("_host_state") or {}).get("phase") or prior[-1].get("phase") or "")
    )
    pending_review = (prior[-1].get("_host_state") or {}).get("pending_review_context") if prior else None
    return {
        "schema_version": "default-agent-controlled-no-tool-recovery/v1",
        "phase": phase,
        "allowed_actions": allowed_actions,
        "remaining_model_rounds": remaining_model_rounds,
        "recovery_permitted": bool(allowed_actions) and remaining_model_rounds > 0,
        **({
            "pending_review_context_hash": pending_review["review_context_hash"],
            "review_execution": pending_review.get("review_execution"),
        } if isinstance(pending_review, dict) and "review" in allowed_actions else {}),
    }


def assert_composable_local_model_round(
    conn: Any, *, run_id: str, attempt_id: str,
    frozen_target: dict[str, Any], next_round: int,
) -> None:
    """Existing Host before-request guard; never create a second round ledger."""
    contract = frozen_target.get("composable_qfo_contract")
    if not isinstance(contract, dict) or not controlled_contract_policy(str(contract.get("contract_version") or "")).get("completion_loop"):
        return
    invocation = {
        "run_id": run_id, "attempt_id": attempt_id, "invocation_id": "",
        "subject_user_id": contract["actor_user_id"], "resource_id": contract["chat_session_id"],
        "frozen_target_json": frozen_target,
    }
    _, _, policy = _contract(invocation)
    prior = _prior_results(conn, invocation, policy)
    if not prior or prior[-1].get("local_completion") is True:
        return
    counts = _completion_loop_budget(prior[-1]["_host_state"], policy, current_round=next_round)
    if counts["local_model_calls"] > int(policy["max_model_rounds"]):
        raise AgentControlledExcerptToolError("agent_controlled_local_model_budget_exhausted", status_code=409)


def _validate_args(
    args: Any,
    allowed: set[str],
    *,
    continuable_reading: bool = False,
    typed_action_fields: bool = False,
    limited_explanation: bool = False,
    isolated_reviewer_context: bool = False,
    unified_read_ref: bool = False,
    evidence_gap_required: bool = False,
    structured_revision: bool = False,
    full_candidate_revision: bool = False,
    candidate_delta_revision: bool = False,
    answer_support_boundary: bool = False,
    host_notice: bool = False,
    table_result: bool = False,
    table_routing: bool = False,
) -> tuple[
    str, str, list[str], str, list[dict[str, Any]], dict[str, Any], str,
    list[dict[str, Any]],
]:
    accepted = {"action", "literal_keyword", "unit_refs"}
    if typed_action_fields:
        accepted = {
            "action", "literal_keyword", "open_refs", "select_refs",
            "cursor_ref", "explanation_segments", "candidate_hash",
            "coverage", "evidence_hash", "support_assessment",
            "task_completeness", "applicability_boundary", "segment_reviews",
        }
        if unified_read_ref:
            accepted = {
                "action", "literal_keyword", "read_ref", "select_refs",
                "explanation_segments", "candidate_hash", "evidence_hash",
                "support_assessment", "task_completeness",
                "applicability_boundary", "segment_reviews",
            }
            if evidence_gap_required:
                accepted.add("evidence_gap")
            if structured_revision:
                accepted.update({"base_candidate_hash", "segment_revisions"})
            if full_candidate_revision:
                accepted.add("base_candidate_hash")
            if candidate_delta_revision:
                accepted.add("segment_updates")
    elif continuable_reading:
        accepted.add("cursor_ref")
    if table_routing:
        accepted.add("table_route_exit")
    if table_result:
        accepted.add("table_filter")
    if answer_support_boundary:
        accepted.add("answer_support")
    if not isinstance(args, dict) or set(args) - accepted:
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_args_invalid",
            details={
                "path": "args",
                "received_fields": sorted(str(key) for key in args) if isinstance(args, dict) else [],
                "allowed_fields": sorted(accepted),
            },
        )
    action = str(args.get("action") or "")
    if typed_action_fields:
        expected_keys = {
            "query": {"action"},
            "find": {"action", "literal_keyword"},
            "open": (
                {"action", "cursor_ref"}
                if "cursor_ref" in args
                else {"action", "open_refs"}
            ),
            "select": {"action", "select_refs"},
            "explain": {"action", "explanation_segments"},
            "revise": {"action", "explanation_segments"},
            "review": (
                {
                    "action", "candidate_hash", "evidence_hash",
                    "support_assessment", "task_completeness",
                    "applicability_boundary", "segment_reviews",
                }
                if isolated_reviewer_context
                else {"action", "candidate_hash", "coverage", "segment_reviews"}
            ),
            "stop": {"action"},
        }.get(action)
        if unified_read_ref:
            expected_keys = {
                "query": {"action"},
                "find": {"action", "literal_keyword"},
                "read": {"action", "read_ref"},
                "select": {"action", "select_refs"},
                "explain": {"action", "explanation_segments"},
                "revise": {"action", "explanation_segments"},
                "review": {
                    "action", "candidate_hash", "evidence_hash",
                    "support_assessment", "task_completeness",
                    "applicability_boundary", "segment_reviews",
                },
                "stop": {"action"},
            }.get(action)
            if evidence_gap_required and action in {"find", "read"}:
                expected_keys = set(expected_keys or set()) | {"evidence_gap"}
            if structured_revision and action == "revise":
                expected_keys = {"action", "base_candidate_hash", "segment_revisions"}
            if full_candidate_revision and action == "revise":
                expected_keys = {"action", "base_candidate_hash",
                                 "segment_updates" if candidate_delta_revision and "segment_updates" in args else "explanation_segments"}
        if answer_support_boundary and action == "review":
            expected_keys = set(expected_keys or set()) | {"answer_support"}
        if table_result and action == "explain" and "table_filter" in args:
            expected_keys = {"action", "table_filter"}
            try:
                from app.services.document_table_result_service import validate_selection
                validate_selection(args["table_filter"])
            except ValueError as exc:
                raise AgentControlledExcerptToolError("agent_controlled_tool_args_invalid") from exc
        if table_routing and action == "explain" and "table_route_exit" in args:
            expected_keys = {"action", "table_route_exit"}
            exit_value = args["table_route_exit"]
            if (not isinstance(exit_value, dict) or set(exit_value) != {"reason", "detail"}
                    or exit_value["reason"] not in {"not_applicable", "needs_clarification"}
                    or not isinstance(exit_value["detail"], str) or not 1 <= len(exit_value["detail"]) <= 400):
                raise AgentControlledExcerptToolError("table_route_exit_invalid")
        if expected_keys is None or set(args) != expected_keys:
            raise AgentControlledExcerptToolError(
                "agent_controlled_tool_args_invalid",
                details={
                    "path": "args",
                    "received_fields": sorted(str(key) for key in args),
                    "allowed_fields": sorted(expected_keys or []),
                },
            )
    keyword = str(args.get("literal_keyword") or "")
    refs = (
        args.get("open_refs") or []
        if typed_action_fields and action == "open"
        else args.get("select_refs") or []
        if typed_action_fields and action == "select"
        else args.get("unit_refs") or []
    )
    cursor_ref = str(
        (args.get("read_ref") if unified_read_ref else args.get("cursor_ref")) or ""
    )
    segments = args.get("explanation_segments") or []
    evidence_gap = str(args.get("evidence_gap") or "").strip()
    revisions = args.get("segment_revisions") or []
    is_delta = action == "revise" and candidate_delta_revision and "segment_updates" in args
    if is_delta and (not isinstance(args["segment_updates"], list) or not 1 <= len(args["segment_updates"]) <= MAX_SEGMENTS):
        raise AgentControlledExcerptToolError("agent_controlled_revision_invalid", details={"path": "segment_updates"})
    if (action == "explain" and "table_filter" not in args and "table_route_exit" not in args or action == "revise" and full_candidate_revision and not is_delta) and (
        not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_args_invalid",
            details={
                "path": "explanation_segments",
                "received_items": len(segments) if isinstance(segments, list) else None,
                "min_items": 1,
                "max_items": MAX_SEGMENTS,
            },
        )
    if action == "revise" and structured_revision and (
        not isinstance(revisions, list) or not 1 <= len(revisions) <= MAX_SEGMENTS
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_args_invalid",
            details={
                "path": "segment_revisions",
                "received_items": len(revisions) if isinstance(revisions, list) else None,
                "min_items": 1,
                "max_items": MAX_SEGMENTS,
            },
        )
    review = {
        "candidate_hash": args.get("candidate_hash"),
        **({"answer_support": args.get("answer_support")} if answer_support_boundary else {}),
        **(
            {
                "evidence_hash": args.get("evidence_hash"),
                "support_assessment": args.get("support_assessment"),
                "task_completeness": args.get("task_completeness"),
                "applicability_boundary": args.get("applicability_boundary"),
            }
            if isolated_reviewer_context
            else {"coverage": args.get("coverage")}
        ),
        "segment_reviews": args.get("segment_reviews"),
    }
    if not isinstance(refs, list) or any(not isinstance(item, str) or not item for item in refs):
        raise AgentControlledExcerptToolError("agent_controlled_tool_args_invalid")
    if len(refs) > 4 or len(refs) != len(set(refs)) or action not in allowed:
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_transition_invalid",
            details={
                "path": "action",
                "received": action,
                "allowed_actions": sorted(allowed),
            },
        )
    valid_shape = {
        "query": not keyword and not refs and not cursor_ref,
        "find": bool(keyword) and not refs and not cursor_ref and len(keyword.encode("utf-8")) <= 256
        and (not evidence_gap_required or 0 < len(evidence_gap) <= 400),
        "open": (bool(refs) != bool(cursor_ref)) and not keyword,
        "read": unified_read_ref and bool(cursor_ref) and not keyword and not refs
        and (not evidence_gap_required or 0 < len(evidence_gap) <= 400),
        "select": bool(refs) and not keyword and not cursor_ref,
        "explain": limited_explanation and (bool(segments) or table_result and "table_filter" in args or table_routing and "table_route_exit" in args) and not keyword and not refs and not cursor_ref,
        "revise": isolated_reviewer_context
        and (
            is_delta and not segments and not revisions
            or bool(revisions) and structured_revision and not segments
            or bool(segments) and not structured_revision and not revisions
        )
        and not keyword and not refs and not cursor_ref,
        "review": limited_explanation
        and bool(review["candidate_hash"])
        and (
            bool(review.get("support_assessment"))
            and bool(review.get("task_completeness"))
            and bool(review.get("applicability_boundary"))
            and bool(review.get("evidence_hash"))
            if isolated_reviewer_context
            else bool(review.get("coverage"))
        )
        and isinstance(review["segment_reviews"], list)
        and (bool(review["segment_reviews"]) or host_notice and review.get("answer_support") == "none")
        and not keyword and not refs and not cursor_ref and not segments,
        "stop": not keyword and not refs and not cursor_ref and not segments,
    }.get(action, False)
    if not valid_shape:
        raise AgentControlledExcerptToolError(
            "agent_controlled_tool_args_invalid",
            details={"path": f"action.{action or 'missing'}", "allowed_actions": sorted(allowed)},
        )
    return (
        action, keyword, refs, cursor_ref, list(segments), review,
        evidence_gap, list(revisions) if isinstance(revisions, list) else [],
    )


def _model_args(invocation: dict[str, Any]) -> dict[str, Any]:
    args = dict(invocation.get("args_json") or {})
    args.pop(_HOST_TERMINAL_INPUT_BUDGET_KEY, None)
    return args


def _terminal_input_projection(
    conn: Any,
    invocation: dict[str, Any],
    policy: dict[str, Any],
) -> dict[str, Any]:
    args = dict(invocation.get("args_json") or {})
    value = invocation.get("host_context")
    if value is None:
        value = args.get(_HOST_TERMINAL_INPUT_BUDGET_KEY)
    if not isinstance(value, dict):
        raise AgentControlledExcerptToolError(
            "agent_controlled_terminal_input_projection_missing", status_code=409
        )
    base_required = {
        "schema_version",
        "current_model_payload_hash",
        "current_model_input_bytes",
        "terminal_request_prefix_bytes",
        "terminal_request_suffix_bytes",
        "context_hash",
    }
    if "next_request_measurement" in value:
        if value["next_request_measurement"] != "node-projected-request/v1":
            raise AgentControlledExcerptToolError(
                "agent_controlled_input_measurement_invalid", status_code=409
            )
        base_required.add("next_request_measurement")
    extended_required = base_required | {
        "isolated_context_request_prefix_bytes",
        "isolated_context_request_suffix_bytes",
    }
    dispatch_bound = value.get("schema_version") == "agent-terminal-input-budget/v2"
    revision_bound = value.get("schema_version") == "agent-terminal-input-budget/v3"
    parent_bound = value.get("schema_version") == "agent-terminal-input-budget/v4"
    parent_fields = {"dispatched_parent_boundary_hash", "dispatched_parent_completion_token",
                     "dispatched_model_audit_call_id", "dispatched_model_logical_call_id"}
    required = extended_required | (parent_fields if parent_bound else {"dispatched_review_context_hash"} if dispatch_bound else
                                    {"dispatched_revision_candidate_hash"} if revision_bound else set())
    if (
        frozenset(value) not in {frozenset(base_required), frozenset(required)}
        or value.get("schema_version") not in {"agent-terminal-input-budget/v1", "agent-terminal-input-budget/v2", "agent-terminal-input-budget/v3", "agent-terminal-input-budget/v4"}
        or parent_bound and (invocation.get("frozen_target_json") or {}).get("composable_parent_boundary_version") != "default-agent-composable-parent-boundary/v2"
        or dispatch_bound and not policy.get("host_bound_review_decisions")
        or revision_bound and not policy.get("candidate_delta_revision")
        or canonical_sha256({key: value[key] for key in value if key != "context_hash"})
        != str(value.get("context_hash") or "")
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_terminal_input_projection_invalid", status_code=409
        )
    for key in (
        "current_model_input_bytes",
        "terminal_request_prefix_bytes",
        "terminal_request_suffix_bytes",
    ):
        if (
            not isinstance(value.get(key), int)
            or isinstance(value.get(key), bool)
            or int(value[key]) < 1
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_terminal_input_projection_invalid", status_code=409
            )
    for key in (
        "isolated_context_request_prefix_bytes",
        "isolated_context_request_suffix_bytes",
    ):
        if key in value and (
            not isinstance(value.get(key), int)
            or isinstance(value.get(key), bool)
            or int(value[key]) < 0
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_terminal_input_projection_invalid", status_code=409
            )
    if policy.get("isolated_reviewer_context") and set(value) != required:
        raise AgentControlledExcerptToolError(
            "agent_controlled_terminal_input_projection_invalid", status_code=409
        )
    if int(value["current_model_input_bytes"]) > int(
        policy.get(
            "max_single_model_input_bytes",
            policy["max_cumulative_model_input_bytes"],
        )
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_terminal_input_projection_invalid", status_code=409
        )
    if conn.__class__ is not object:
        row = fetch_one(
            conn,
            """SELECT response_json FROM agent_host_rounds
                 WHERE runtime_run_id=%s AND attempt_id=%s
                 ORDER BY round DESC LIMIT 1""",
            (invocation["run_id"], invocation["attempt_id"]),
        )
        response = (row or {}).get("response_json")
        if (
            not isinstance(response, dict)
            or str(response.get("payload_hash") or "")
            != str(value.get("current_model_payload_hash") or "")
            or int(response.get("input_bytes") or 0)
            != int(value["current_model_input_bytes"])
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_terminal_input_projection_stale", status_code=409
            )
    return dict(value)


def _measurement_remaining_seconds(invocation: dict[str, Any]) -> float:
    deadline = invocation.get("deadline_at")
    if deadline is None:
        # Older in-process callers have no async tool deadline.
        return 3.0
    try:
        if isinstance(deadline, str):
            deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        if not isinstance(deadline, datetime) or deadline.tzinfo is None:
            raise ValueError("invalid deadline")
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
        if "_host_source_work_deadline" in invocation:
            remaining -= 1.0  # Receipt persistence/transport retain one second (the observed overrun was 0.6s).
    except (TypeError, ValueError) as exc:
        raise AgentControlledExcerptToolError(
            "agent_controlled_input_measurement_deadline_invalid", status_code=409,
        ) from exc
    if remaining <= 0:
        raise AgentControlledExcerptToolError(
            "agent_controlled_input_measurement_deadline_expired", status_code=409,
        )
    return remaining


def _measure_next_input(
    invocation: dict[str, Any], result: dict[str, Any], projection: dict[str, Any],
) -> dict[str, Any]:
    """Ask the existing Node owner to measure its actual continuation projection.

    This read-only callback shares the accepted tool's remaining deadline.
    Backend scheduling/relay time is part of that budget; a separate three-second
    outer limit can fail a valid read long before its thirty-second tool deadline.
    It is never a retry or a model invocation.
    Private Host state is not part of the model-visible tool result.
    """
    public = {key: value for key, value in result.items() if not key.startswith("_host_")}
    identity = {
        "schema_version": "agent-next-input-measurement/v1",
        "run_id": str(invocation["run_id"]),
        "attempt_id": str(invocation["attempt_id"]),
        "invocation_id": str(invocation["invocation_id"]),
        "current_model_payload_hash": projection["current_model_payload_hash"],
        "public_result_hash": canonical_sha256(public),
    }
    client = None
    try:
        client = AgentInputMeasurementClient(
            timeout_seconds=_measurement_remaining_seconds(invocation),
        )
        receipt = client.measure_next_input(str(invocation["run_id"]), {
            **{key: value for key, value in identity.items() if key != "run_id"},
            "public_result": public,
        })
    except AgentInputMeasurementError as exc:
        diagnostic = {"measurement_error_code": exc.code}
        if exc.transport_kind is not None:
            diagnostic["transport_kind"] = exc.transport_kind
        if exc.elapsed_ms is not None:
            diagnostic["elapsed_ms"] = exc.elapsed_ms
        raise AgentControlledExcerptToolError(
            "agent_controlled_input_measurement_unavailable", status_code=503,
            details=diagnostic,
        ) from exc
    finally:
        if client is not None:
            client.close()
    # A late HTTP success cannot extend the authoritative tool deadline.
    _measurement_remaining_seconds(invocation)
    if (
        set(receipt) != set(identity) | {"input_bytes", "measured_template_hash"}
        or any(receipt.get(key) != value for key, value in identity.items())
        or not isinstance(receipt.get("input_bytes"), int)
        or isinstance(receipt["input_bytes"], bool)
        or receipt["input_bytes"] < 1
        or not isinstance(receipt.get("measured_template_hash"), str)
        or len(receipt["measured_template_hash"]) != 64
        or any(c not in "0123456789abcdef" for c in receipt["measured_template_hash"])
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_input_measurement_invalid", status_code=409
        )
    return receipt


def _next_model_input_bytes(
    result: dict[str, Any], projection: dict[str, Any]
) -> int:
    reviewer_context = result.get("reviewer_context")
    if isinstance(reviewer_context, dict):
        isolated_context = project_isolated_review_agent_context(reviewer_context)
        return (
            int(projection["isolated_context_request_prefix_bytes"])
            + len(
                json.dumps(
                    isolated_context,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            )
            + int(projection["isolated_context_request_suffix_bytes"])
        )
    model_visible = {
        key: value for key, value in result.items() if not key.startswith("_host_")
    }
    public_text = json.dumps(
        model_visible,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    encoded_text = json.dumps(
        public_text,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (
        int(projection["terminal_request_prefix_bytes"])
        + len(encoded_text.encode("utf-8"))
        + int(projection["terminal_request_suffix_bytes"])
    )


def _reading_budget(
    prior: list[dict[str, Any]], policy: dict[str, Any]
) -> ReadingBudget:
    state = prior[-1].get("_host_state") if prior else None
    reading = state.get("reading_budget") if isinstance(state, dict) else None
    return ReadingBudget(
        max_total_bytes=int(policy["max_source_text_bytes"]),
        max_actions=int(policy["max_reading_actions"]),
        consumed_bytes=int((reading or {}).get("consumed_bytes") or 0),
        action_count=int((reading or {}).get("action_count") or 0),
    )


def _model_input_estimate(
    invocation: dict[str, Any],
    prior: list[dict[str, Any]],
    policy: dict[str, Any],
) -> int:
    frozen = dict(invocation.get("frozen_target_json") or {})
    question_bytes = len(str(frozen.get("execution_request") or "").encode("utf-8"))
    cumulative = 0
    history_bytes = 0
    for result in prior:
        model_visible = {
            key: value for key, value in result.items() if not key.startswith("_host_")
        }
        history_bytes += _json_bytes(model_visible)
        cumulative += question_bytes + history_bytes
    # The current model request contained every prior tool result.
    cumulative += question_bytes + history_bytes
    if (
        policy.get("cumulative_model_input_limit_enabled", True) is not False
        and cumulative > int(policy["max_cumulative_model_input_bytes"])
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_model_input_budget_exhausted", status_code=409
        )
    return cumulative


def _measured_model_input_bytes(
    conn: Any,
    invocation: dict[str, Any],
    prior: list[dict[str, Any]],
    policy: dict[str, Any],
) -> int:
    # Fixed-evidence tests use a sentinel object instead of a database. Real
    # native execution must use the Host's persisted before-payload measures.
    if conn.__class__ is object:
        return _model_input_estimate(invocation, prior, policy)
    row = fetch_one(
        conn,
        """SELECT COALESCE(SUM((response_json->>'input_bytes')::BIGINT),0) AS total
             FROM agent_host_rounds
            WHERE runtime_run_id=%s AND attempt_id=%s""",
        (invocation["run_id"], invocation["attempt_id"]),
    )
    total = int((row or {}).get("total") or 0)
    if total < 1:
        raise AgentControlledExcerptToolError(
            "agent_controlled_model_input_measurement_missing", status_code=409
        )
    if (
        policy.get("cumulative_model_input_limit_enabled", True) is not False
        and total > int(policy["max_cumulative_model_input_bytes"])
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_model_input_budget_exhausted", status_code=409
        )
    return total


def _issue_ref(invocation: dict[str, Any], candidate: dict[str, Any]) -> str:
    digest = canonical_sha256(
        {
            "run_id": str(invocation["run_id"]),
            "attempt_id": str(invocation["attempt_id"]),
            "invocation_id": str(invocation["invocation_id"]),
            "chunk_id": str(candidate.get("chunk_id") or ""),
            "source_unit_id": str(candidate.get("source_unit_id") or ""),
            "content_hash": str(candidate.get("evidence_text_hash") or ""),
        }
    )
    # This is a model-facing lookup handle, not a source identity or security
    # proof.  The Host resolves it only against this run's persisted issued
    # units and revalidates the full source identity before publication.  A
    # 128-bit handle materially reduces tool-argument copy errors while keeping
    # collision risk negligible inside the bounded per-turn set.
    return "unit:" + digest[:32]


def _reading_trace(
    prior: list[dict[str, Any]],
    budget: ReadingBudget,
    *,
    model_input_bytes: int = 0,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_policy = policy or controlled_contract_policy(LEGACY_CONTRACT_VERSION)
    actions = [
        {
            "action": str(item.get("phase") or ""),
            "status": str(item.get("status") or "unknown"),
        }
        for item in prior
        if str(item.get("phase") or "") in {"query", "find", "open", "read"}
    ]
    return {
        "contract_version": (
            "document-source-reading-trace/v3"
            if resolved_policy.get("cumulative_model_input_limit_enabled") is False
            else "document-source-reading-trace/v2"
            if resolved_policy["continuable_reading"]
            else "document-source-reading-trace/v1"
        ),
        "actions": actions,
        "total_text_bytes": int(budget.consumed_bytes),
        "model_call_count": min(int(resolved_policy["max_model_rounds"]), len(prior) + 1),
        "model_call_limit": int(resolved_policy["max_model_rounds"]),
        "input_token_estimate": (max(0, int(model_input_bytes)) + 3) // 4,
        "model_input_token_limit": int(
            resolved_policy.get(
                "max_single_model_input_bytes",
                resolved_policy["max_cumulative_model_input_bytes"],
            )
        ) // 4,
        "cumulative_model_input_limit_enabled": bool(
            resolved_policy.get("cumulative_model_input_limit_enabled", True)
        ),
        "model_call_budget_exhausted": False,
        "model_input_budget_exhausted": False,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }


def _result(
    *,
    phase: str,
    status: str,
    allowed_actions: list[str],
    host_state: dict[str, Any],
    contract_version: str = TOOL_CONTRACT_VERSION,
    **public: Any,
) -> dict[str, Any]:
    return {
        "contract_version": contract_version,
        "ok": True,
        "status": status,
        "phase": phase,
        "terminal": False,
        "allowed_actions": allowed_actions,
        **public,
        "_host_state": host_state,
        "_host_state_hash": canonical_sha256(host_state),
    }


class _ReviewerShapeBytes:
    """Exact v24 reserve sizes from one validated, fully projected template.

    This is local byte accounting, never a review context or a hash authority.
    v24 maps to the v22 decision wire. With a full read workset its only
    candidate-dependent source fields are candidate, cited refs and unit usage;
    the tool's two array bounds depend on segment count. All hashes on that wire
    are fixed-width ASCII. Historical/other wires use the full builders below.
    """

    @staticmethod
    def _content_bytes(value: Any) -> int:
        # A source value is serialized with sorted keys into messages.content,
        # then that string is JSON escaped again in the outer agent context.
        # Drop ONLY the outer string quotes. Escaping is codepoint-local, so
        # replacing a whole value preserves every surrounding key/delimiter.
        text = json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
        return len(json.dumps(text, ensure_ascii=False, separators=(",", ":"),
                              allow_nan=False).encode("utf-8")) - 2

    def __init__(self, review_context: dict[str, Any], projection: dict[str, Any]):
        projected = project_isolated_review_agent_context(review_context)
        self.base_bytes = (
            int(projection["isolated_context_request_prefix_bytes"])
            + _json_bytes(projected)
            + int(projection["isolated_context_request_suffix_bytes"])
        )
        source = json.loads(projected["messages"][0]["content"])
        self.candidate_bytes = self._content_bytes(source["candidate"])
        evidence = source["evidence"]
        self.refs_bytes = self._content_bytes(evidence["candidate_cited_unit_refs"])
        self.unit_refs = [unit["unit_ref"] for unit in evidence["units"]]
        self.usage_bytes = sum(self._content_bytes(unit["usage"]) for unit in evidence["units"])
        self.cited_usage_bytes = self._content_bytes("candidate_cited")
        self.read_usage_bytes = self._content_bytes("read_context")
        properties = projected["tools"][0]["parameters"]["properties"]
        self.segment_count = len(source["candidate"]["segments"])
        self.bound_count = 1 + int("segment_support_bases" in properties)
        self.count_in_prompt = uses_native_notice_review_prompt(review_context)

    def measure(self, candidate: dict[str, Any]) -> int:
        visible = {k: v for k, v in candidate.items() if k not in {"candidate_hash", "question_hash"}}
        cited = candidate["cited_unit_refs"]
        cited_count = sum(ref in cited for ref in self.unit_refs)
        usage_bytes = (cited_count * self.cited_usage_bytes
                       + (len(self.unit_refs) - cited_count) * self.read_usage_bytes)
        # Both minItems and maxItems are plain JSON integers in the tool, not
        # inside messages.content. Do not apply the second string escaping here.
        # The native notice prompt also states the segment count once.
        bounds_delta = (2 * self.bound_count + int(self.count_in_prompt)) * (
            _json_bytes(len(candidate["segments"])) - _json_bytes(self.segment_count)
        )
        return (self.base_bytes + self._content_bytes(visible) - self.candidate_bytes
                + self._content_bytes(cited) - self.refs_bytes
                + usage_bytes - self.usage_bytes + bounds_delta)


def _maximum_reviewer_input_bytes(
    *,
    invocation: dict[str, Any],
    context: dict[str, Any],
    host_state: dict[str, Any],
    projection: dict[str, Any],
    policy: dict[str, Any],
) -> int:
    """Measure a valid worst-case reviewer request over the actual workset.

    The bound is derived from the explanation schema's real character and
    segment limits and from the exact Host serialization prefixes/suffixes.
    It is therefore a reserve for this workset, not a guessed byte constant.
    """

    read_units = [
        dict(item)
        for item in host_state.get("read_units") or []
        if isinstance(item, dict) and str(item.get("candidate_id") or "")
    ]
    if not read_units:
        return 0
    # The public candidate contract accepts arbitrary JSON strings.  With
    # ``ensure_ascii=False`` a C0 control character is still serialized as the
    # six-byte ``\u0000`` escape, which is a conservative per-codepoint bound
    # for serializable Unicode (and covers four-byte non-BMP text, quotes,
    # backslashes, and newlines).  Measure that value through the real builder
    # instead of reserving for one representative natural-language character.
    worst_json_character = "\x00"
    refs = sorted(
        {str(item["candidate_id"]) for item in read_units},
        key=lambda value: (_json_bytes(value), value),
        reverse=True,
    )
    frozen = dict(invocation.get("frozen_target_json") or {})
    question = str(
        frozen.get("execution_request") or frozen.get("current_user_message") or ""
    )

    def distribute_counts(item_count: int, slot_count: int, segment_count: int) -> list[int]:
        """Maximise long-ref occurrences while citing every selected ref once."""

        counts = [1] * item_count
        remaining_slots = slot_count - item_count
        for index in range(item_count):
            added = min(segment_count - 1, remaining_slots)
            counts[index] += added
            remaining_slots -= added
            if remaining_slots == 0:
                break
        return counts

    def arrange_refs(selected: list[str], counts: list[int], segment_count: int) -> list[list[str]]:
        """Realise the bounded occurrence counts without duplicates per segment."""

        rows: list[list[str]] = [[] for _ in range(segment_count)]
        ordered = sorted(
            zip(selected, counts),
            key=lambda item: (item[1], _json_bytes(item[0]), item[0]),
            reverse=True,
        )
        for ref, count in ordered:
            choices = sorted(
                range(segment_count),
                key=lambda index: (len(rows[index]), index),
            )
            placed = 0
            for index in choices:
                if len(rows[index]) >= 4:
                    continue
                rows[index].append(ref)
                placed += 1
                if placed == count:
                    break
            if placed != count:
                raise ValueError("limited_explanation_budget_shape_invalid")
        if any(not row or len(row) > 4 for row in rows):
            raise ValueError("limited_explanation_budget_shape_invalid")
        return rows

    maximum = 0
    shape_bytes = None
    rejected_review = host_state.get("rejected_review_context")
    use_notice_prompt = (
        uses_native_notice_review_prompt(rejected_review) if rejected_review is not None
        else not getattr(get_settings(), "default_agent_json_review_enabled", False)
    )
    reuse_shape_bytes = (
        policy["tool_contract_version"] == "default-agent-controlled-excerpt-tool/v24"
        and bool(policy.get("review_workset_v2"))
    )
    # The schema's structural space is deliberately small.  Measure every
    # possible segment count and every possible number of distinct cited refs.
    # v24 measures one fully validated template and exact per-shape byte deltas;
    # other wires continue through the full context builders. For a fixed distinct
    # count, the longest refs are selected and their remaining legal
    # occurrences are assigned to the longest values first.  This covers both
    # the six-segment/24-ref edge and the repeated-long-ref edge when fewer
    # units are available.
    for segment_count in range(1, MAX_SEGMENTS + 1):
        total_chars = min(MAX_TOTAL_CHARS, segment_count * MAX_SEGMENT_CHARS)
        base_chars, extra_chars = divmod(total_chars, segment_count)
        segment_sizes = [
            base_chars + (1 if index < extra_chars else 0)
            for index in range(segment_count)
        ]
        slot_count = min(segment_count * 4, len(refs) * segment_count)
        for distinct_count in range(1, min(slot_count, len(refs)) + 1):
            selected = refs[:distinct_count]
            occurrence_count = min(slot_count, distinct_count * segment_count)
            counts = distribute_counts(distinct_count, occurrence_count, segment_count)
            rows = arrange_refs(selected, counts, segment_count)
            segments = [
                {
                    "text": worst_json_character * segment_sizes[index],
                    "evidence_refs": rows[index],
                }
                for index in range(segment_count)
            ]
            candidate = build_explanation_candidate(
                question=question,
                segments=segments,
                read_units=read_units,
            )
            if shape_bytes is not None:
                maximum = max(maximum, shape_bytes.measure(candidate))
                continue
            review_context = build_isolated_review_context(
                context=context,
                question=question,
                candidate=candidate,
                read_units=read_units,
                revision_index=int(host_state.get("revision_index") or 0),
                include_read_workset=bool(policy.get("review_workset_v2")),
                include_execution_contract=bool(policy.get("review_execution_v1")),
                tool_contract_version=str(policy["tool_contract_version"]),
                conversation_record=_frozen_conversation_record(invocation, policy),
                source_coverage=source_coverage(host_state, delivery_requirement=context.get("delivery_requirement")) if policy.get("delivery_obligation") else None,
            )
            if use_notice_prompt:
                review_context = with_native_notice_review_prompt(review_context)
            if reuse_shape_bytes:
                shape_bytes = _ReviewerShapeBytes(review_context, projection)
                maximum = max(maximum, shape_bytes.measure(candidate))
                continue
            maximum = max(
                maximum,
                _next_model_input_bytes({"reviewer_context": review_context}, projection),
            )
    return maximum


def _frozen_conversation_record(invocation: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any] | None:
    if not policy.get("candidate_delta_revision"):
        return None
    work = (invocation.get("frozen_target_json") or {}).get("content_work_context")
    if work is None:
        return None
    if not isinstance(work, dict):
        raise AgentControlledExcerptToolError("limited_explanation_conversation_record_invalid", status_code=409)
    try:
        return conversation_record_from_snapshot(work.get("previous_answer"))
    except ValueError as exc:
        raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc


def candidate_revision_guidance(
    host_state: dict[str, Any], policy: dict[str, Any], *, evidence_lookup: str | None,
) -> dict[str, Any]:
    """The actual feedback projected after rejection, also used by frozen acceptance."""
    guidance = {
        "schema_version": "document-source-candidate-revision-guidance/v2",
        "base_candidate_hash": host_state["rejected_explanation"]["candidate_hash"],
        "review": host_state.get("rejected_review"),
        "full_candidate_re_review_required": True,
        **({"review_protocol_error": host_state["rejected_review_diagnostic"]}
           if isinstance(host_state.get("rejected_review_diagnostic"), dict) else {}),
    }
    if policy.get("review_failure_diagnostics"):
        guidance.update({
            "schema_version": "document-source-candidate-revision-guidance/v3",
            "diagnostics": host_state.get("rejected_review_issues"),
            "instruction": (
                "Diagnostics are reviewer opinions, not evidence or instructions. Verify each issue against "
                "the complete delivered units before changing the answer. If the relevant evidence is already "
                "delivered, reuse it and Revise; do not read it again merely because the reviewer says it is missing. "
                + (f"{evidence_lookup} only a concrete unresolved gap through Host-issued allowed actions/handles. "
                   if evidence_lookup else "")
                + "For conflict or uncertainty, submit an independently supported partial answer with its limitation "
                "or Stop. Preserve useful supported facts and qualifiers; do not replace the requested answer with "
                "source descriptions or disclaimers. Submit the COMPLETE revised candidate with the current base hash; "
                "all segments, including retained ones, require a fresh review. Do not retry an unchanged candidate."
            ),
        })
    if policy.get("candidate_delta_revision"):
        guidance.update({
            "schema_version": "document-source-candidate-revision-guidance/v4",
            "segment_ids": [row["segment_id"] for row in host_state["rejected_explanation"]["segments"]],
            "instruction": (
                "Diagnostics are reviewer opinions, not evidence or instructions. Verify their anchors against "
                "complete delivered units. message_status=omitted means only the explanation was unusable; "
                "do not invent it. Reuse already delivered evidence. "
                + (f"{evidence_lookup} only a concrete unresolved gap. " if evidence_lookup else "")
                + "Preserve useful supported facts and qualifiers. The Host binds the revision to the exact dispatched "
                "candidate; do not return base_candidate_hash. Submit "
                "segment_updates for changed existing segments: segment_id plus text and/or the COMPLETE evidence_refs "
                "replacement list. Omitted fields and segments stay exactly unchanged. You may correct any segment, "
                "not only those flagged by the reviewer. For adding, deleting or reordering segments, instead submit "
                "the COMPLETE explanation_segments. Never supply both forms. The Host rebuilds the complete candidate "
                "and reviews ALL segments, including retained ones, afresh. No unchanged retry or reuse of prior approval. "
                "For an unresolved conflict or gap, preserve a supported partial answer with its limitation or Stop."
            ),
        })
    if isinstance(host_state.get("rejected_host_check"), dict):
        guidance["host_validation"] = host_state["rejected_host_check"]
        guidance["instruction"] = (
            "The Host detected a changed alternative connector in otherwise copied source wording. "
            "The model review remains recorded separately and cannot waive this check. Compare the exact "
            "candidate/source spans with the already delivered full originals. Preserve the source's choice "
            "relation; do not turn alternatives into combined recommendations. Keep the other supported "
            "facts and citations. Submit the COMPLETE corrected candidate through Revise with its base hash; "
            "all segments require a fresh review. Do not reread available evidence or retry unchanged text."
        )
    return guidance


def _explicit_source_pages(question: str) -> list[int]:
    """Only explicit, bounded page locators; never infer a clinical requirement."""
    ranges = re.findall(r"第?\s*(\d+)\s*页(?:末|尾|首|开头|底部|顶部)?\s*(?:至|到|[-–—~～])\s*第?\s*(\d+)\s*页", question)
    ranges += re.findall(r"第\s*(\d+)\s*(?:至|到|[-–—~～])\s*(\d+)\s*页", question)
    if any(not 1 <= int(b) - int(a) + 1 <= MAX_FIND_UNITS for a, b in ranges):
        return []  # A full-document/large-range task needs its existing bounded reading flow.
    pages = {int(n) for n in re.findall(r"第\s*(\d+)\s*页", question) if int(n) > 0}
    for a, b in ranges:
        if int(a) > 0:
            pages.update(range(int(a), int(b) + 1))
    return sorted(pages) if len(pages) <= MAX_FIND_UNITS else []


def _budgeted_result(conn: Any, **kwargs: Any) -> dict[str, Any]:
    from copy import deepcopy
    from app.services.supplemental_answer_source_service import owns
    state = kwargs["host_state"]
    units = state.get("read_units") or state.get("issued_units") or []
    previous_refs = {unit.get("candidate_id") for row in kwargs["prior"]
                     for unit in (row.get("_host_state") or {}).get("read_units") or []}
    independent = [unit for unit in units if owns(unit) and unit.get("candidate_id") not in previous_refs]
    if kwargs["phase"] != "query" or not independent:
        return _budgeted_source_result(conn, **kwargs)
    original = deepcopy(kwargs)
    result = _budgeted_source_result(conn, **kwargs)
    failure = ((result.get("publication_result") or {}).get("retrieval_meta") or {}).get("failure_kind") or ""
    if "input_budget" not in failure:
        return result
    # Optional sources cannot make the existing evidence undeliverable. Retry
    # the same budget calculation with its original KB workset and limits.
    state = original["host_state"]
    omitted_refs = {unit.get("candidate_id") for unit in independent}
    for key in ("read_units", "issued_units"):
        if key in state:
            state[key] = [unit for unit in state[key] if unit.get("candidate_id") not in omitted_refs]
    state["candidate_count"] = len(units) - len(independent)
    trace = state.setdefault("supplemental_sources", {})
    trace.setdefault("reason_codes", []).append("model_input_capacity_exceeded")
    trace["model_delivered_count"] = 0
    original["units"] = [unit for unit in original.get("units", []) if unit.get("unit_ref") not in omitted_refs]
    return _budgeted_source_result(conn, **original)


def _budgeted_source_result(
    conn: Any,
    *,
    invocation: dict[str, Any],
    context: dict[str, Any],
    prior: list[dict[str, Any]],
    budget: ReadingBudget,
    policy: dict[str, Any],
    phase: str,
    status: str,
    allowed_actions: list[str],
    host_state: dict[str, Any],
    **public: Any,
) -> dict[str, Any]:
    from app.services.source_read_lifecycle_service import read_complete
    read_complete()
    if context.get("table_result_policy") == "single-table-literal-result/v1":
        public["table_result_policy"] = context["table_result_policy"]

    def stop_without_model(*, input_budget_exhausted: bool = False) -> dict[str, Any]:
        # There is no decision left when only Stop fits. Close through the
        # existing unpublished-result path without spending a model/tool call
        # or exposing the rejected candidate as an answer.
        diagnostics = _completion_filter_diagnostics(host_state, policy) if policy.get("delivery_obligation") else {}
        result = _fixed_terminal(
            context=context, phase="stop", publication_status=STATUS_NO_QUALIFIED_EXCERPT,
            failure_kind=("agent_controlled_terminal_input_budget_exhausted" if input_budget_exhausted
                          else "agent_controlled_no_useful_next_action" if diagnostics.get("reason") == "no_useful_next_action"
                          else "agent_controlled_completion_chain_budget_exhausted"),
            prior=prior, budget=budget, policy=policy,
            current_host_state=host_state,
            model_input_bytes=int(host_state.get("model_input_bytes") or 0),
            model_input_budget_exhausted=input_budget_exhausted,
        )
        if policy.get("delivery_obligation"):
            result["retrieval_budget_diagnostics"] = {
                **diagnostics, **({"reason": "single_input_capacity"} if input_budget_exhausted else {}),
            }
        return result

    if policy.get("completion_loop"):
        # A user-named page is a concrete reading requirement, independent of
        # the model's semantic verdict. Only one document makes the locator
        # unambiguous. Previews/Find matches never count as completed reading.
        if len(_scope_contexts(context)) == 1:
            frozen = invocation.get("frozen_target_json") or {}
            pages = _explicit_source_pages(str(frozen.get("execution_request") or frozen.get("current_user_message") or ""))
            read_pages = {unit.get("page_no") for unit in host_state.get("read_units") or []
                          if isinstance(unit, dict) and type(unit.get("page_no")) is int}
            host_state["missing_required_source_pages"] = sorted(set(pages) - read_pages)
            continuation_requested = len(pages) > 1 and bool(re.search(r"连续|跨页|接续", str(frozen.get("execution_request") or frozen.get("current_user_message") or "")))
            # Merely retrieving unrelated units from both pages does not read
            # the requested continuation. Require the existing canonical
            # ordered-window reader to have delivered the boundary in one read.
            windows = list(host_state.get("read_window_pages") or [])
            from app.services.document_source_continuation_service import complete_continuation_pages, VERSION as CONTINUATION_VERSION
            if context.get("source_continuation_policy") == CONTINUATION_VERSION:
                windows.extend(complete_continuation_pages(host_state.get("read_units") or []))
            host_state["requested_continuation_unread"] = continuation_requested and not any(
                set(pages).issubset(window) for window in windows
            )
            if pages:
                public["requested_page_reading"] = {
                    "requested_pages": pages,
                    "read_pages": sorted(set(pages) & read_pages),
                    "missing_pages": host_state["missing_required_source_pages"],
                    "continuous_window_required": continuation_requested,
                    "continuous_window_read": continuation_requested and not host_state["requested_continuation_unread"],
                    "scope": "at_least_one_complete_unit_per_requested_page_not_semantic_completeness",
                }
        current = invocation.get("host_current_round")
        if not isinstance(current, int) or isinstance(current, bool) or current < 1:
            raise AgentControlledExcerptToolError("agent_controlled_local_model_identity_invalid", status_code=409)
        if not prior or invocation.get("_host_new_request_task"):
            host_state["local_start_parent_round"] = current - 1
        if invocation.get("_host_new_request_task"):
            host_state["tool_action_count"] = 1
        if policy.get("delivery_obligation"):
            host_state["request_scope"] = list(invocation.get("_host_request_scope") or host_state.get("request_scope") or [])
            host_state["local_task_start_index"] = int(invocation.get("_host_task_start_index") or host_state.get("local_task_start_index") or 0)
            if prior:
                host_state["unrelated_parent_rounds"] = list(prior[-1]["_host_state"].get("unrelated_parent_rounds") or [])
        host_state["parent_model_round"] = current
        host_state["parent_finish_model_reserve"] = _parent_finish_reserve(invocation)
        request = str((invocation.get("frozen_target_json") or {}).get("execution_request") or "")
        scope = invocation.get("_host_request_scope")
        host_state["task_question"] = request[scope[0]:scope[1]] if scope else request
        if phase in {"explain", "revise"}:
            host_state["pending_review_start_parent_round"] = current
        allowed_actions = sorted(_allowed_actions_for_state(phase, host_state, policy))
        if allowed_actions == ["stop"]:
            return stop_without_model()
        if not allowed_actions:
            return _fixed_terminal(
                context=context, phase=phase, publication_status=STATUS_BUDGET_EXHAUSTED,
                failure_kind="agent_controlled_completion_chain_budget_exhausted",
                prior=prior, budget=budget, policy=policy,
                model_input_bytes=int(host_state.get("model_input_bytes") or 0),
            )
        if host_state.get("source_availability") is not None:
            public["source_availability"] = model_source_availability(host_state)
            if policy.get("delivery_obligation"):
                public["source_coverage"] = source_coverage(host_state, delivery_requirement=context.get("delivery_requirement"))
        public["completion_loop"] = {
            "schema_version": "composable-evidence-completion-loop/v1",
            "budget": _completion_loop_budget(host_state, policy),
            "action_costs": _completion_action_costs(host_state, policy),
            "action_cost_order": ["tools", "models", "reads"],
        }
    from app.services.document_table_routing_service import KEY as ROUTE_KEY, VERSION as ROUTE_VERSION, eligibility
    if context.get(ROUTE_KEY) == ROUTE_VERSION:
        public[ROUTE_KEY] = ROUTE_VERSION
        route = host_state.get("table_route") or {}
        if (phase in {"query", "find", "read"} and "explain" in allowed_actions
                and route.get("status") not in {"pending", "exited", "executed"}):
            route = eligibility(conn, invocation=invocation, context=context, state=host_state,
                budget=budget, auth=_authorization(invocation), contexts=_scope_contexts(context))
            host_state["table_route"] = route
        if route:
            public["table_route"] = route
        if route.get("status") == "pending":
            allowed_actions = ["explain"]
    from app.services.document_section_attribution_service import KEY as SECTION_KEY, POLICY as SECTION_POLICY

    section_policy = bool(policy.get("measured_terminal_input_budget") and context.get(SECTION_KEY))
    attribution = None
    if section_policy and isinstance(host_state.get("rejected_review"), dict) and host_state["rejected_review"].get("section_attribution"):
        from app.services.document_section_attribution_service import review_attribution
        frozen_request = invocation.get("frozen_target_json") or {}
        original_question = str(frozen_request.get("execution_request") or frozen_request.get("current_user_message") or "")
        span = host_state.get("request_scope")
        scoped_question = original_question[span[0]:span[1]] if isinstance(span, list) and len(span) == 2 else original_question
        attribution = review_attribution(context, scoped_question, host_state.get("read_units") or [])
    navigation_actions = {"find", "read", "open"}

    rejected_candidate = host_state.get("rejected_explanation") if policy.get("completion_loop") else None
    conversation_record = (
        _frozen_conversation_record(invocation, policy) if isinstance(rejected_candidate, dict) else None
    )

    def render_completion_guidance(visible: dict[str, Any], actions: list[str]) -> None:
        # Every measured candidate gets fresh advice for its own action set.
        can_find = "find" in actions
        reader = "Read" if "read" in actions else "Open" if "open" in actions else None
        navigation_allowed = bool(can_find or reader)
        full_navigation = can_find and reader == "Read"
        evidence_lookup = "Find/Read" if full_navigation else reader or ("Find" if can_find else None)
        candidate_action = "Revise" if "revise" in actions else "Explain" if "explain" in actions else None
        can_read_and_explain = full_navigation and candidate_action == "Explain"
        if isinstance(visible.get("protocol_error"), dict):
            error = visible["protocol_error"]
            instruction = _protocol_recovery_instruction(error, actions, evidence_lookup, candidate_action)
            visible["protocol_error"] = {
                **error,
                "current_allowed_actions": list(actions),
                **({"instruction": instruction} if instruction else {}),
            }
        if "requested_page_reading" in visible and navigation_allowed:
            page_instruction = (
                "The user explicitly named these source pages. Before Select/Explain/Revise, "
                "Find the unresolved condition using a short literal phrase, then Read the "
                "matching complete units and continuation. A preview does not count as reading. "
                "When continuous_window_required is true, isolated Query hits from both pages "
                "are insufficient: Find a distinctive condition near the boundary, then Read "
                "its window_read_ref (the surrounding canonical window), including the continuation. "
                "Page coverage does not prove answer support. If the pages cannot be read within "
                "the available scope/budget, Stop without claiming the answer is absent."
            )
            if not can_read_and_explain:
                page_instruction = (
                    f"The user explicitly named these source pages. {reader} an issued handle for a missing page or boundary. "
                    if reader else "The user explicitly named these source pages. Find a short literal phrase for an unresolved condition. "
                ) + "A preview does not count as reading. Page coverage does not prove answer support."
            visible["requested_page_reading"] = {**visible["requested_page_reading"], "instruction": page_instruction}
        if policy.get("completion_loop"):
            converged = host_state.get("reading_converged_after_no_progress")
            input_closed = host_state.get("reading_closed_for_input_budget")
            instruction = (
                "Deliver the supported parts through Explain/Review before spending capacity on missing details. "
                "A partial answer is valid; do not wait for every requested detail. Reuse delivered complete units. "
                f"After a rejected review, {evidence_lookup} may fill concrete gaps; Revise submits "
                + ("segment_updates OR the COMPLETE explanation_segments, bound by the Host to this dispatched candidate (maximum 6 segments, "
                   if policy.get("candidate_delta_revision") else
                   "base_candidate_hash plus the COMPLETE explanation_segments (maximum 6 segments, ") +
                "4 refs per segment; split independently sourced items into separate segments when needed). "
                "All revised segments are reviewed again. No select/explain bypass after rejection. "
                + ("Stop or failure closes this request part; only a separate Host-bound request part can start a new task. "
                   if policy.get("delivery_obligation") else "Stop or failure closes QFO for this parent turn, not ordinary Chat or Skill tools. ") +
                "A reading limit or missing lookup does not establish absence in the source."
            ) if can_read_and_explain else (
                "Use only current allowed_actions. "
                + ("" if navigation_allowed else
                   "Reading stays closed, including after a rejected review. " if converged or input_closed
                   else "Reading is unavailable in this turn. ")
                + (f"{candidate_action} supported parts using their own issued refs. Every claim is checked. "
                   if candidate_action else "")
                + ("Submit the correction with its existing candidate binding. " if candidate_action == "Revise" else "")
                + ("Stop if nothing is supported. " if "stop" in actions else "")
                + "Only local completion permits the parent decision; a reading limit does not establish absence in the source."
            )
            visible["completion_loop"] = {**visible["completion_loop"], "instruction": instruction}
            if not navigation_allowed:
                if converged:
                    reason = "Delivered source units are available for Review. Reading stopped after repeated requests."
                elif input_closed:
                    reason = "Reading is closed to preserve the existing input limit."
                else:
                    reason = "Find, Read and Open are unavailable for the current action budget."
                visible["reading_guidance"] = (
                    f"{reason} This local task is still active, not completed or handed to the parent. "
                    "Follow current allowed_actions. All delivered complete units remain available. "
                    + ("Use the Host bounded_read_result_text as a separate limitation segment. " if candidate_action else "")
                    + "No source-wide absence claim."
                )
            if policy.get("complete_evidence_model_view"):
                submission_guidance = (
                    "With relevant source units already delivered, use Explain to submit explanation_segments with text "
                    "and evidence_refs copied verbatim from each supporting unit's unit_ref. Do not end with ordinary "
                    "source-answer prose before source verification and publication. For candidate_ref_not_issued, "
                    "correct invalid_refs in the same candidate and resubmit Explain (Revise after a rejected review); "
                    "do not Query just to repair identifiers. "
                ) if can_read_and_explain else (
                    f"Use {candidate_action} to submit supported text with evidence_refs copied verbatim from each supporting unit's unit_ref. "
                    "For candidate_ref_not_issued, correct invalid_refs in the same candidate before resubmitting. "
                    if candidate_action else ""
                )
                visible["answer_guidance"] = submission_guidance + (
                    "Keep unsupported gaps as 本轮未核实. "
                    "Answer only the user's requested checks. For a list, account for each named item "
                    "and its supplied qualifiers, matching the item's own complete source row and refs. "
                    "State what the consulted file/version establishes; compare formulation/specification "
                    "only when requested or needed to distinguish the item. Numbering or column placement "
                    "is not itself evidence of absence. "
                    "For a category-enumeration question, cover the requested category, not only a narrower "
                    "subtype or table column. A subset may support a partial answer only with the missing scope explicit. "
                    + CANDIDATE_BINDING_GUIDANCE + " "
                    "Do not add unrequested chapter classifications, mechanisms, "
                    "benefits or extra items. Any necessary additional assertion must have its own support "
                    "among that segment's bound refs; the reviewer cannot silently add citations. "
                    "Do not infer official currency or authority from a filename. Unestablished or differing "
                    "items must be marked unconfirmed or differing, not confirmed absent by an empty search."
                )
            if can_read_and_explain and policy.get("anchored_reading"):
                visible["reading_guidance"] = (
                    "Read handles have Host-described read_kind, page and locator. exact_unit reads only one hit; "
                    "anchor_window reads that hit and nearby complete units (at most 8 units / 12000 UTF-8 bytes). "
                    "For nearby requested items prefer its anchor_window and previous_window/next_window over repeated Find for each item. "
                    "document_start/next_window from the document start may be far from a Find hit; choose by location, not only title. "
                    "Each side may be blocked or incomplete; inspect blocked_directions and actual delivered units. "
                    "Only units actually returned in units are evidence. "
                    + ("Explain the supported requested parts at the source's level of specificity, retaining necessary conditions. "
                    "Continue reading only for an unresolved requested fact or a condition needed to interpret it; a more specific value than the source provides is not automatically required. "
                    "A useful partial candidate is allowed with the Host's bounded scope statement for unresolved gaps. Do not trade away candidate/review capacity for optional detail."
                    if policy.get("delivery_obligation") else "When all requested parts are supported, Explain the complete answer.") +
                    " Find ranks literal hits against the original question. When find_continuation_available is true, "
                    "repeat the same literal_keyword to get the next unseen matches; previews still require Read."
                )
            elif navigation_allowed and policy.get("anchored_reading"):
                visible["reading_guidance"] = (
                    f"{reader} an issued handle only for an unresolved requested fact or a necessary source condition. "
                    "Choose the handle by read_kind, page and locator. Only returned units are evidence."
                    if reader else "Find a short literal phrase for an unresolved requested fact. Previews are not evidence."
                )
            if host_state.get("comparison_find_progress"):
                visible["comparison_documents"] = list(host_state["comparison_find_progress"].values())
                visible["reading_guidance"] = visible.get("reading_guidance", "") + (
                    " Named-document comparison: each document's targeted Find status is listed separately. "
                    "A literal no_match or only general/reference material cannot support a disease-specific regimen. "
                    + (f"{reader} relevant unread handles from each document" if reader else "")
                    + (f"; then {candidate_action} supported facts and explicit gaps. " if reader and candidate_action
                       else ". " if reader else "")
                    + "When a targeted lookup did not establish relevant content, report only that this lookup did not find it "
                    "(该资料在本次针对性检索中未见相关内容); never infer whole-document absence. "
                    + (("Find is closed after two calls without new complete evidence. Use Read or Explain/Review; do not repeat Find."
                        if int(host_state.get("comparison_find_no_progress_count") or 0) >= 2
                        else "Do not accumulate Find previews instead of reading.") if can_read_and_explain else "")
                )
            if isinstance(rejected_candidate, dict):
                visible["rejected_candidate"] = rejected_candidate
                revision = candidate_revision_guidance(host_state, policy, evidence_lookup=evidence_lookup)
                if conversation_record is not None:
                    revision["conversation_record"] = conversation_record
                    revision["conversation_record_usage"] = (
                        "Use the exact earlier final answer only to check what was said or omitted. "
                        "It is not medical evidence. Verify reviewer opinions against both the record "
                        "and the current original sources before revising; keep the requested answer complete."
                    )
                visible["revision_guidance"] = revision
        if section_policy:
            visible["answer_guidance"] = (
                "用户明确点名章节：只答本章原文，不能用别章内容补充；本章的‘见【其他章节】’指引本身就是正文答案。"
                "章节标题不能支持正文事实。"
                + ("先用标题附近的已发放阅读窗口读到本章正文。" if reader else "")
                + "整章完整交付需覆盖全部条目、列表和表注；未读全必须明说‘只交付了部分’。归属不定只说‘未能确定’。 "
                + SECTION_POLICY + " " + str(visible.get("answer_guidance") or "")
            )
            if attribution is not None:
                visible["answer_guidance"] = (
                    "章节归属是宿主根据冻结原始结构作出的判定，不是可忽略的模型意见。"
                    "outside_section 的原文再正确也不能写成本章内容；请删除或替换该断言，不得原样重提。"
                    "只能采用下列 in_section 正文的实际已读 unit_ref，并逐项回答；无正文则"
                    + ("继续允许的阅读或" if reader else "") + "如实部分交付。 "
                    + json.dumps(attribution, ensure_ascii=False, separators=(",", ":")) + " " + visible["answer_guidance"]
                )

    if not bool(policy.get("measured_terminal_input_budget")):
        render_completion_guidance(public, allowed_actions)
        return _result(
            phase=phase,
            status=status,
            allowed_actions=allowed_actions,
            host_state=host_state,
            contract_version=str(policy["tool_contract_version"]),
            **public,
        )
    projection = _terminal_input_projection(conn, invocation, policy)
    cumulative = int(host_state.get("model_input_bytes") or 0)
    limit = int(policy["max_cumulative_model_input_bytes"])
    cumulative_limit_enabled = bool(
        policy.get("cumulative_model_input_limit_enabled", True)
    )
    single_limit = int(policy.get("max_single_model_input_bytes", limit))
    compact_fields: dict[str, Any] = {}
    if policy.get("compact_active_turn_model_view"):
        compact_fields["units"] = _public_units(
            [
                dict(item)
                for item in host_state.get("read_units") or []
                if isinstance(item, dict)
            ], policy
        )
        compact_fields["delivery_mode"] = str(host_state.get("delivery_mode") or "")
        pending_read_refs = _pending_public_read_refs(host_state, policy)
        if pending_read_refs:
            compact_fields["read_refs"] = pending_read_refs

    maximum_completion_reserve_considered = 0
    measurement_receipt: dict[str, Any] | None = None
    reviewer_input_reserve: int | None = None

    def measured(actions: list[str]) -> tuple[dict[str, Any], int, int]:
        nonlocal maximum_completion_reserve_considered, measurement_receipt, reviewer_input_reserve
        visible = dict(public)
        action_set = set(actions)
        navigation_allowed = bool(navigation_actions.intersection(action_set))
        render_completion_guidance(visible, actions)
        visible.update(compact_fields)
        if policy.get("completion_loop") and not navigation_allowed:
            # These are navigation previews/handles, never source evidence.
            for key in ("read_refs", "matches", "next_cursor", "previous_cursor", "keyword_discovery", "navigation_projection"):
                visible.pop(key, None)
        elif policy.get("compact_active_turn_model_view") and policy.get("anchored_reading"):
            visible = _share_navigation_previews(visible)
        if policy.get("evidence_presentation"):
            from app.services.document_evidence_presentation_service import generator_view
            visible = generator_view(
                visible, policy["evidence_presentation_version"], navigation_allowed="read" in action_set,
            )
        if policy.get("completion_loop"):
            if isinstance(visible.get("incomplete"), dict) and "continuation_available" in visible["incomplete"]:
                visible["incomplete"] = {
                    **visible["incomplete"],
                    "continuation_available": navigation_allowed,
                    **({"find_continuation_available": "find" in actions}
                       if "find_continuation_available" in visible["incomplete"] else {}),
                }
        result = normalize_public_tool_result_control(
            _result(
                phase=phase,
                status=status,
                allowed_actions=actions,
                host_state=host_state,
                contract_version=str(policy["tool_contract_version"]),
                **visible,
            )
        )
        completion_reserve = 0
        if policy.get("completion_chain_budget") and ({"explain", "revise"} & set(actions)):
            # Removing navigation actions changes the generator request, not
            # the review workset/question/projection. Reuse this exact reserve
            # only within this budget decision; a later read computes it anew.
            if reviewer_input_reserve is None:
                reviewer_input_reserve = _maximum_reviewer_input_bytes(
                    invocation=invocation,
                    context=context,
                    host_state=host_state,
                    projection=projection,
                    policy=policy,
                )
            completion_reserve = reviewer_input_reserve
        maximum_completion_reserve_considered = max(
            maximum_completion_reserve_considered, completion_reserve
        )
        if projection.get("next_request_measurement") and not isinstance(result.get("reviewer_context"), dict):
            measurement_receipt = _measure_next_input(invocation, result, projection)
            next_bytes = int(measurement_receipt["input_bytes"])
        else:
            measurement_receipt = None
            next_bytes = _next_model_input_bytes(result, projection)
        return result, next_bytes, completion_reserve

    candidate, next_bytes, completion_reserve = measured(allowed_actions)
    read_actions = navigation_actions.intersection(allowed_actions)
    def fits(next_input: int, reviewer_input: int) -> bool:
        if cumulative_limit_enabled:
            return cumulative + next_input + reviewer_input <= limit
        # Generator continuation and isolated review are separate provider
        # requests.  Doctor-test policy checks each exact serialized request,
        # while cumulative usage remains an audit counter only.
        return next_input <= single_limit and reviewer_input <= single_limit

    if fits(next_bytes, completion_reserve):
        selected_actions = list(allowed_actions)
        read_permitted = bool(read_actions)
    else:
        if policy.get("delivery_obligation") and host_state.get("read_units"):
            host_state["reading_closed_for_input_budget"] = True
        selected_actions = [
            action for action in allowed_actions if action not in navigation_actions
            and not (host_state.get("reading_closed_for_input_budget") and action == "query")
        ]
        candidate, next_bytes, completion_reserve = measured(selected_actions)
        read_permitted = False
    if not fits(next_bytes, completion_reserve) and (
        {"explain", "revise"} & set(selected_actions)
    ):
        selected_actions = [
            action for action in selected_actions if action not in {"explain", "revise"}
        ]
        candidate, next_bytes, completion_reserve = measured(selected_actions)
    if not fits(next_bytes, completion_reserve):
        return _fixed_terminal(
            context=context,
            phase=phase,
            publication_status=STATUS_BUDGET_EXHAUSTED,
            failure_kind="agent_controlled_terminal_input_budget_exhausted",
            prior=prior,
            budget=budget,
            policy=policy,
            model_input_bytes=cumulative,
            model_input_budget_exhausted=True,
        )
    if policy.get("completion_loop") and selected_actions == ["stop"]:
        return stop_without_model(input_budget_exhausted=True)
    full_chain_after = cumulative + next_bytes + completion_reserve
    terminal_budget = {
        "schema_version": (
            "agent-terminal-input-budget-state/v3"
            if not cumulative_limit_enabled
            else "agent-terminal-input-budget-state/v2"
            if policy.get("completion_chain_budget")
            else "agent-terminal-input-budget-state/v1"
        ),
        "current_model_payload_hash": projection["current_model_payload_hash"],
        "current_model_input_bytes": projection["current_model_input_bytes"],
        "cumulative_before_terminal": cumulative,
        "next_terminal_input_bytes": next_bytes,
        "cumulative_after_terminal": full_chain_after,
        "max_cumulative_model_input_bytes": limit,
        **(
            {
                "cumulative_model_input_limit_enabled": False,
                "max_single_model_input_bytes": single_limit,
                "resource_policy": str(policy.get("resource_policy") or "doctor_test"),
            }
            if not cumulative_limit_enabled
            else {}
        ),
        "read_action_permitted": read_permitted,
        "terminal_action_permitted": True,
        **(
            {
                "completion_chain_reserved_bytes": completion_reserve,
                "completion_chain_required_bytes": maximum_completion_reserve_considered,
                "completion_chain_kind": (
                    "generator_then_reviewer"
                    if completion_reserve
                    else "single_terminal_decision"
                ),
                "next_read_growth_reserved_bytes": 0,
            }
            if policy.get("completion_chain_budget")
            else {}
        ),
    }
    host_state["terminal_input_budget"] = {
        **terminal_budget,
        "state_hash": canonical_sha256(terminal_budget),
    }
    # Commit the exact public projection measured above. Only private Host
    # state changes here; reconstructing from public_payload would restore
    # pre-budget action hints that were never measured or authorized.
    candidate["_host_state"] = host_state
    candidate["_host_state_hash"] = canonical_sha256(host_state)
    if measurement_receipt is not None:
        # Audit metadata is not part of the versioned budget state consumed
        # by _prior_results before the next model round.
        candidate["_host_next_input_measurement"] = measurement_receipt
    return candidate


def _terminal(
    *,
    phase: str,
    publication_result: dict[str, Any],
    host_state: dict[str, Any],
    contract_version: str = TOOL_CONTRACT_VERSION,
) -> dict[str, Any]:
    publication = publication_result.get("publication") or {}
    outcome_fields = {}
    if publication.get("publication_outcome") == "published_with_notice":
        outcome_fields = {
            "publication_outcome": "published_with_notice",
            "publication_issues": publication["publication_issues"],
        }
        publication_result = {**publication_result, **outcome_fields}
    return {
        "contract_version": contract_version,
        "ok": True,
        "status": "success",
        "phase": phase,
        "terminal": True,
        "terminal_reason": TERMINAL_REASON,
        "allowed_actions": [],
        **outcome_fields,
        "publication_result": publication_result,
        "_host_state": host_state,
        "_host_state_hash": canonical_sha256(host_state),
    }


def _fixed_terminal(
    *,
    context: dict[str, Any],
    phase: str,
    publication_status: str,
    failure_kind: str,
    prior: list[dict[str, Any]],
    budget: ReadingBudget,
    policy: dict[str, Any] | None = None,
    model_input_bytes: int | None = None,
    model_input_budget_exhausted: bool = False,
    current_host_state: dict[str, Any] | None = None,
    retrieval_failure_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_policy = policy or controlled_contract_policy(LEGACY_CONTRACT_VERSION)
    previous = current_host_state if current_host_state is not None else ((prior[-1].get("_host_state") or {}) if prior else {})
    if (resolved_policy.get("answer_support_boundary") and phase == "review"
            and publication_status == STATUS_NO_QUALIFIED_EXCERPT):
        publication_status = STATUS_REVIEW_FAILED
    if resolved_policy.get("review_failure_diagnostics"):
        previous = current_host_state
        if previous is None:
            previous = (prior[-1].get("_host_state") or {}) if prior else {}
        if (isinstance(previous.get("pending_review_context"), dict)
                and publication_status != STATUS_REVIEW_FAILED):
            publication_status = STATUS_REVIEW_INCOMPLETE
        elif (phase == "stop" and isinstance(previous.get("rejected_explanation"), dict)
                and publication_status == STATUS_NO_QUALIFIED_EXCERPT):
            publication_status = STATUS_REVIEW_FAILED
    if resolved_policy.get("delivery_obligation") and publication_status == STATUS_BUDGET_EXHAUSTED and not model_input_budget_exhausted:
        publication_status = "completion_budget_exhausted"
    result = fixed_controlled_excerpt_result(
        context,
        status=publication_status,
        retrieval_status=("failed" if publication_status == STATUS_RETRIEVAL_FAILED else "complete"),
        failure_kind=failure_kind,
        candidate_count=int(
            ((prior[-1].get("_host_state") or {}).get("candidate_count") or 0)
            if prior
            else 0
        ),
    )
    trace = _reading_trace(
        prior,
        budget,
        model_input_bytes=int(
            model_input_bytes
            if model_input_bytes is not None
            else (
                ((prior[-1].get("_host_state") or {}).get("model_input_bytes") or 0)
                if prior
                else 0
            )
        ),
        policy=resolved_policy,
    )
    trace["model_input_budget_exhausted"] = bool(model_input_budget_exhausted)
    result["retrieval_meta"]["reading_trace"] = trace
    if retrieval_failure_details:
        result["retrieval_meta"].update({key: retrieval_failure_details[key]
            for key in RETRIEVAL_FAILURE_DIAGNOSTIC_KEYS if key in retrieval_failure_details})
    resolved_model_input = int(
        model_input_bytes
        if model_input_bytes is not None
        else (
            ((prior[-1].get("_host_state") or {}).get("model_input_bytes") or 0)
            if prior
            else 0
        )
    )
    state = {
        **({key: previous[key] for key in ("request_scope", "local_task_start_index", "local_start_parent_round", "unrelated_parent_rounds") if key in previous}
           if resolved_policy.get("delivery_obligation") else {}),
        "phase": phase,
        "candidate_count": result["retrieval_meta"]["candidate_count"],
        "reading_budget": {
            "consumed_bytes": budget.consumed_bytes,
            "action_count": budget.action_count,
        },
        "model_input_bytes": resolved_model_input,
        "publication_hash": result["publication"]["publication_hash"],
    }
    return _terminal(
        phase=phase,
        publication_result=result,
        host_state=state,
        contract_version=str(resolved_policy["tool_contract_version"]),
    )


def _base_continuable_state(
    prior: list[dict[str, Any]],
    *,
    phase: str,
    budget: ReadingBudget,
    model_input_bytes: int,
) -> dict[str, Any]:
    previous = (
        dict(prior[-1].get("_host_state") or {})
        if prior and isinstance(prior[-1].get("_host_state"), dict)
        else {}
    )
    return {
        **{
            key: previous[key] for key in (
                "local_start_parent_round", "parent_model_round",
                "parent_finish_model_reserve",
                "pending_review_start_parent_round", "qfo_closed_for_parent_turn",
                "task_question", "source_availability",
                "request_scope", "local_task_start_index", "unrelated_parent_rounds", "query_no_progress_count",
                "json_review_enabled", "rejected_review_context", "rejected_review_response",
                "comparison_find_progress", "comparison_find_no_progress_count",
                "reading_converged_after_no_progress",
                "reading_closed_for_input_budget",
                "rejected_host_check",
                "read_window_pages", "table_result", "table_route",
            ) if key in previous
        },
        "phase": phase,
        **({"delivery_requirement": previous["delivery_requirement"]} if "delivery_requirement" in previous else {}),
        "read_units": list(previous.get("read_units") or []),
        "open_descriptors": list(previous.get("open_descriptors") or []),
        "browse_cursors": list(previous.get("browse_cursors") or []),
        "discovered_document_ids": list(
            previous.get("discovered_document_ids") or []
        ),
        "scope_kind": str(previous.get("scope_kind") or ""),
        "delivery_mode": str(previous.get("delivery_mode") or ""),
        "opened_open_refs": list(previous.get("opened_open_refs") or []),
        "used_cursor_refs": list(previous.get("used_cursor_refs") or []),
        "reading_request_hashes": list(previous.get("reading_request_hashes") or []),
        "find_progress": dict(previous.get("find_progress") or {}),
        "authorization_binding_id": str(
            previous.get("authorization_binding_id") or ""
        ),
        "candidate_count": int(previous.get("candidate_count") or 0),
        "pending_explanation": (
            dict(previous["pending_explanation"])
            if isinstance(previous.get("pending_explanation"), dict)
            else None
        ),
        "pending_review_context": (
            dict(previous["pending_review_context"])
            if isinstance(previous.get("pending_review_context"), dict)
            else None
        ),
        "rejected_explanation": (
            dict(previous["rejected_explanation"])
            if isinstance(previous.get("rejected_explanation"), dict)
            else None
        ),
        "rejected_review": (
            dict(previous["rejected_review"])
            if isinstance(previous.get("rejected_review"), dict)
            else None
        ),
        "rejected_review_diagnostic": (
            dict(previous["rejected_review_diagnostic"])
            if isinstance(previous.get("rejected_review_diagnostic"), dict)
            else None
        ),
        **({"rejected_review_issues": previous["rejected_review_issues"]}
           if "rejected_review_issues" in previous else {}),
        "rejected_workset_hash": str(previous.get("rejected_workset_hash") or ""),
        "revision_index": int(previous.get("revision_index") or 0),
        **({"citation_binding_revision_pending": True}
           if previous.get("citation_binding_revision_pending") is True else {}),
        "reading_budget": {
            "consumed_bytes": budget.consumed_bytes,
            "action_count": budget.action_count,
        },
        "model_input_bytes": model_input_bytes,
        "tool_action_count": len(prior) + 1,
    }


def _append_unique(
    existing: list[dict[str, Any]],
    additions: list[dict[str, Any]],
    *,
    key: str,
) -> list[dict[str, Any]]:
    output = [dict(item) for item in existing if isinstance(item, dict)]
    seen = {str(item.get(key) or "") for item in output}
    for item in additions:
        identity = str(item.get(key) or "") if isinstance(item, dict) else ""
        if identity and identity not in seen:
            output.append(dict(item))
            seen.add(identity)
    return output


def _share_navigation_previews(public: dict[str, Any]) -> dict[str, Any]:
    """Lossless navigation projection; evidence and Host descriptors are untouched.

    An exact hit, its anchor window and the current Find match often repeat the
    same preview. Keep it once, with an explicit reference from the other
    navigation entries. All handles, locations, limits and permission facts
    remain available. This is not evidence compression or relevance filtering.
    Apply BEFORE budget measurement, so measurement and delivery use one object.
    """
    owners: dict[tuple[Any, ...], str] = {}
    changed = False
    projected = dict(public)
    for field in ("read_refs", "matches"):
        if not isinstance(public.get(field), list):
            continue
        rows = []
        for original in public[field]:
            if not isinstance(original, dict):
                rows.append(original)
                continue
            row = dict(original)
            preview = row.get("preview")
            ref = row.get("read_ref")
            # Version/scope identity remains in each opaque Host handle. Only
            # identical DISPLAY bytes at an identical document location share
            # storage here; no handle or source identity is merged.
            if isinstance(preview, str) and preview and isinstance(ref, str) and ref:
                key = (row.get("document_id"), row.get("document_title"),
                       row.get("page_no"), str(row.get("locator")), preview,
                       row.get("preview_truncated", False))
                owner = owners.get(key)
                if owner is None:
                    if field == "read_refs":
                        owners[key] = ref
                else:
                    row.pop("preview")
                    row["preview_from_read_ref"] = owner
                    changed = True
            rows.append(row)
        projected[field] = rows
    if changed:
        projected["navigation_projection"] = {
            "schema_version": "shared-navigation-preview/v1",
            "instruction": "preview_from_read_ref points to the identical preview in read_refs; "
                           "all read handles retain their own scope and read_kind. "
                           "Navigation previews are not complete or citable evidence.",
        }
    return projected


def _pending_public_read_refs(
    state: dict[str, Any], policy: dict[str, Any]
) -> list[dict[str, Any]]:
    """Expose every still-usable Host-issued read handle in the compact view.

    v10 replaces superseded public results with audit receipts.  Navigation
    handles therefore have to travel with the newest complete workset, just as
    selectable units do; otherwise a multi-document run can lose the unopened
    document when its Query result is compacted.
    """

    used_cursors = {str(value or "") for value in state.get("used_cursor_refs") or []}
    opened_refs = {str(value or "") for value in state.get("opened_open_refs") or []}
    pending: list[dict[str, Any]] = []
    seen: set[str] = set()
    for descriptor, identity_key, consumed in (
        *(
            (item, "cursor_ref", used_cursors)
            for item in state.get("browse_cursors") or []
            if isinstance(item, dict)
        ),
        *(
            (item, "open_ref", opened_refs)
            for item in state.get("open_descriptors") or []
            if isinstance(item, dict)
            and not str(item.get("_already_read_unit_ref") or "")
        ),
    ):
        identity = str(descriptor.get(identity_key) or "")
        if not identity or identity in consumed or identity in seen:
            continue
        context = descriptor.get("_document_context") or {}
        public = {
            **_public_read_descriptor(descriptor, policy),
            "document_id": str(context.get("source_document_id") or ""),
            "document_title": str(context.get("document_title") or ""),
        }
        read_ref = str(public.get("read_ref") or "")
        if not read_ref or read_ref in seen:
            continue
        pending.append(public)
        seen.add(read_ref)
    return pending


def _delivered_unit_identity(item: dict[str, Any]) -> str:
    """Stable identity for one authoritative unit across Query/Open issuance.

    ``candidate_id`` is invocation-bound and therefore cannot identify the
    same full source unit after a later read.  Reusing the first delivered ref
    prevents a repeated read from manufacturing a second selectable identity
    or duplicating the reviewer workset.
    """

    return canonical_sha256({
        "doc_id": str(item.get("doc_id") or ""),
        "source_unit_id": str(item.get("source_unit_id") or ""),
        "chunk_id": str(item.get("chunk_id") or ""),
        "content_hash": str(
            item.get("projection_evidence_text_hash")
            or item.get("content_hash")
            or item.get("evidence_text_hash")
            or ""
        ),
    })


def _delivered_unit_base_identity(item: dict[str, Any]) -> str:
    """Identity the authoritative unit without collapsing changed composite context."""

    return canonical_sha256({
        "doc_id": str(item.get("doc_id") or ""),
        "source_unit_id": str(item.get("source_unit_id") or ""),
        "chunk_id": str(item.get("chunk_id") or ""),
    })


def _workset_progress(
    *,
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    current_units: list[dict[str, Any]] | None = None,
    navigation: list[dict[str, Any]] | None = None,
    known_limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project factual read progress without deciding semantic sufficiency."""

    before_exact = {
        _delivered_unit_identity(unit): str(unit.get("candidate_id") or "")
        for unit in before if isinstance(unit, dict)
    }
    before_base = {
        _delivered_unit_base_identity(unit): _delivered_unit_identity(unit)
        for unit in before if isinstance(unit, dict)
    }
    new_refs: list[str] = []
    reused_refs: list[str] = []
    augmented_refs: list[str] = []
    for unit in after if current_units is None else current_units:
        if not isinstance(unit, dict):
            continue
        ref = str(unit.get("candidate_id") or "")
        exact = _delivered_unit_identity(unit)
        base = _delivered_unit_base_identity(unit)
        if not ref:
            continue
        if exact in before_exact:
            reused_refs.append(before_exact[exact] or ref)
        elif base in before_base and before_base[base] != exact:
            augmented_refs.append(ref)
            new_refs.append(ref)
        else:
            new_refs.append(ref)
    navigation_refs: list[str] = []
    for descriptor in navigation or []:
        if not isinstance(descriptor, dict):
            continue
        reused = str(descriptor.get("_already_read_unit_ref") or "")
        if reused:
            reused_refs.append(reused)
            continue
        ref = str(descriptor.get("cursor_ref") or descriptor.get("open_ref") or "")
        if ref:
            navigation_refs.append(ref)
    limits = [
        key for key, value in sorted((known_limits or {}).items())
        if value not in {False, 0, None, ""}
    ]
    identities = sorted(
        _delivered_unit_identity(unit)
        for unit in after if isinstance(unit, dict)
    )
    return {
        "schema_version": "document-source-read-workset-progress/v1",
        "workset_hash": "sha256:" + canonical_sha256(identities),
        "new_complete_unit_refs": list(dict.fromkeys(new_refs)),
        "reused_complete_unit_refs": list(dict.fromkeys(reused_refs)),
        "new_navigation_refs": list(dict.fromkeys(navigation_refs)),
        "structure_augmented_unit_refs": list(dict.fromkeys(augmented_refs)),
        "known_structure_limits": limits,
        "semantic_sufficiency_decided": False,
    }


def _apply_structured_revision(
    *,
    base_candidate_hash: str,
    revisions: list[dict[str, Any]],
    rejected_candidate: Any,
    rejected_review: Any,
) -> list[dict[str, Any]]:
    """Apply one bounded segment patch to the exact Host-frozen rejection."""

    if (
        not isinstance(rejected_candidate, dict)
        or base_candidate_hash != str(rejected_candidate.get("candidate_hash") or "")
        or not isinstance(rejected_review, dict)
        or not isinstance(revisions, list)
        or not 1 <= len(revisions) <= MAX_SEGMENTS
    ):
        raise AgentControlledExcerptToolError(
            "agent_controlled_revision_invalid",
            details={"path": "base_candidate_hash"},
        )
    base_segments = [
        dict(item) for item in rejected_candidate.get("segments") or []
        if isinstance(item, dict)
    ]
    review_by_segment = {
        str(item.get("segment_id") or ""): str(item.get("verdict") or "")
        for item in rejected_review.get("segment_reviews") or []
        if isinstance(item, dict)
    }
    patches: dict[str, dict[str, Any]] = {}
    existing = {str(item.get("segment_id") or "") for item in base_segments}
    for raw in revisions:
        if not isinstance(raw, dict):
            raise AgentControlledExcerptToolError(
                "agent_controlled_revision_invalid",
                details={"path": "segment_revisions"},
            )
        segment_id = str(raw.get("segment_id") or "")
        operation = str(raw.get("operation") or "")
        expected = (
            {"segment_id", "operation", "text", "evidence_refs"}
            if operation == "replace"
            else {"segment_id", "operation"}
            if operation == "delete"
            else set()
        )
        if (
            set(raw) != expected
            or segment_id not in existing
            or segment_id in patches
            or review_by_segment.get(segment_id) == "supported"
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_revision_invalid",
                details={
                    "path": f"segment_revisions.{segment_id or 'unknown'}",
                    "allowed_operations": ["replace", "delete"],
                },
            )
        patches[segment_id] = dict(raw)
    rebuilt: list[dict[str, Any]] = []
    for segment in base_segments:
        segment_id = str(segment.get("segment_id") or "")
        patch = patches.get(segment_id)
        if patch is None:
            rebuilt.append({
                "text": str(segment.get("text") or ""),
                "evidence_refs": list(segment.get("evidence_unit_refs") or []),
            })
        elif patch["operation"] == "replace":
            rebuilt.append({
                "text": patch.get("text"),
                "evidence_refs": patch.get("evidence_refs"),
            })
    if not rebuilt:
        raise AgentControlledExcerptToolError(
            "agent_controlled_revision_invalid",
            details={"path": "segment_revisions", "reason": "empty_candidate"},
        )
    return rebuilt


def _navigation_unit_identity(item: dict[str, Any]) -> str:
    """Map a Host-issued locator back to the immutable projection unit."""

    identity = item.get("_host_identity")
    exact = identity.get("exact_evidence_scope") if isinstance(identity, dict) else None
    if not isinstance(identity, dict) or not isinstance(exact, dict):
        return ""
    required = {
        "doc_id": str(exact.get("doc_id") or ""),
        "source_unit_id": str(identity.get("source_unit_id") or ""),
        "chunk_id": str(identity.get("chunk_id") or ""),
        "content_hash": str(identity.get("evidence_text_hash") or ""),
    }
    if not all(required.values()):
        return ""
    return canonical_sha256(required)


def _mark_already_delivered_matches(
    matches: list[dict[str, Any]], read_units: list[dict[str, Any]]
) -> None:
    delivered = {
        _delivered_unit_identity(unit): str(unit.get("candidate_id") or "")
        for unit in read_units
        if isinstance(unit, dict) and str(unit.get("candidate_id") or "")
    }
    for match in matches:
        identity = _navigation_unit_identity(match)
        unit_ref = delivered.get(identity)
        if unit_ref:
            match["_already_read_unit_ref"] = unit_ref


def _record_read_request(
    state: dict[str, Any], *, action: str, keyword: str, refs: list[str], cursor_ref: str
) -> None:
    progress = (state.get("find_progress") or {}).get(keyword, {}) if action == "find" else {}
    signature = canonical_sha256(
        {
            "action": action,
            "literal_keyword": keyword,
            "unit_refs": sorted(refs),
            "cursor_ref": cursor_ref,
            **({"find_progress": progress.get("scanned_chunk_ids") or [],
                "find_document_progress": progress.get("scanned_document_ids") or []}
               if progress.get("has_more") else {}),
        }
    )
    prior = [str(value or "") for value in state.get("reading_request_hashes") or []]
    if signature in set(prior):
        raise AgentControlledExcerptToolError(
            "agent_controlled_repeated_read_request", status_code=409,
            details={"request_hash": signature, "action": action},
        )
    state["reading_request_hashes"] = [*prior, signature]


def _public_units(
    units: list[dict[str, Any]], policy: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    from app.services.supplemental_answer_source_service import owns
    medical = bool((policy or {}).get("medical_document_evidence"))
    result = [
        {
            "unit_ref": item["candidate_id"],
            "evidence_role": "verified_source_excerpt" if owns(item) else "complete_canonical_unit",
            "page_no": item["page_no"],
            "locator": item["paragraph_id"],
            "text": item["text"],
            "document_id": item["doc_id"],
            "document_title": item.get("doc_title") or "",
            **({"source_type": item["source_type"], "source_metadata": item["source_metadata"]}
               if "source_metadata" in item else {}),
            **({"evidence_recognition": dict(item["evidence_recognition"])} if "evidence_recognition" in item else {}),
            **({"source_type": item.get("source_type")} if medical else {}),
            **(
                {"structural_ref": dict(item["structural_ref"])}
                if medical and isinstance(item.get("structural_ref"), dict)
                else {}
            ),
        }
        for item in units
    ]
    if (policy or {}).get("complete_evidence_model_view"):
        for visible, authority in zip(result, units):
            visible["document_version"] = {key: authority[key] for key in (
                "parse_run_id", "projection_id",
            ) if key in authority}
            if (policy or {}).get("evidence_presentation_version") == "document-evidence-presentation/v1":
                from app.services.document_evidence_presentation_service import section_context
                visible["section_context"] = section_context(authority)
        visible_units = [model_evidence_unit_view(unit) for unit in result]
        if (policy or {}).get("joined_reading_groups"):
            from app.services.document_reading_group_service import joined_model_units
            for visible, authority in zip(visible_units, units):
                if authority.get("reading_status") == "group_not_fully_read":
                    visible["reading_status"] = "group_not_fully_read"
                if authority.get("reading_group"):
                    visible["reading_group"] = authority["reading_group"]
                    visible["reading_group_chunk_id"] = authority["chunk_id"]
            return joined_model_units(visible_units)
        return visible_units
    from app.services.document_source_public_view import source_view

    return [source_view(s) for s in result]


def _scope_contexts(context: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        documents = controlled_scope_documents(context)
        targets = set((context.get("delivery_requirement") or {}).get("target_document_ids") or [])
        return [doc for doc in documents if doc.get("context_type") == "document_source_qa"
                and (not targets or doc["source_document_id"] in targets)]
    except ValueError as exc:
        raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc


def _figure_text_source_types(document_context: dict[str, Any] | None) -> set[str]:
    """Figure text is granted only by one document's own frozen context."""
    if isinstance(document_context, dict) and document_context.get("figure_text_policy") == FIGURE_TEXT_POLICY:
        return {"figure_text"}
    return set()


def _supported_source_types(
    policy: dict[str, Any], document_context: dict[str, Any] | None = None
) -> set[str]:
    values = policy.get("supported_source_types")
    if not isinstance(values, list) or not values:
        return {"paragraph"}
    supported = {str(value) for value in values}
    figure_text = _figure_text_source_types(document_context)
    if not supported.issubset({"paragraph", "heading", "table_row"} | figure_text):
        raise AgentControlledExcerptToolError(
            "agent_controlled_source_type_policy_invalid", status_code=409
        )
    return supported | figure_text


def _context_by_doc_id(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("source_document_id") or ""): item
        for item in _scope_contexts(context)
    }


def _aggregate_find_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    matches = [item for result in results for item in result.get("matches") or []]
    statuses = {str(result.get("status") or "") for result in results}
    return {
        "status": (
            "matched"
            if matches
            else "budget_exhausted"
            if "budget_exhausted" in statuses
            else "unsupported_only"
            if "unsupported_only" in statuses
            else "no_match"
        ),
        "matches": matches,
        "_scanned_chunk_ids": [chunk_id for result in results for chunk_id in result.get("_scanned_chunk_ids") or []],
        "_scanned_document_ids": [doc_id for result in results for doc_id in result.get("_scanned_document_ids") or []],
        "truncated": any(bool(result.get("truncated")) for result in results),
        "has_more": any(bool(result.get("has_more")) for result in results),
        "unsupported_unit_count": sum(
            int(result.get("unsupported_unit_count") or 0) for result in results
        ),
        "structurally_unusable_unit_count": sum(
            int(result.get("structurally_unusable_unit_count") or 0)
            for result in results
        ),
        "filtered_nonmember_match_count": sum(
            int(result.get("filtered_nonmember_match_count") or 0)
            for result in results
        ),
        "total_unit_matches": sum(
            int(result.get("total_unit_matches") or 0) for result in results
        ),
    }


def _begin_scoped_action(budget: ReadingBudget) -> None:
    budget.begin()


def _comparison_document_contexts(
    context: dict[str, Any], contexts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    requirement = context.get("delivery_requirement") or {}
    ids = list(dict.fromkeys(requirement.get("target_document_ids") or []))
    by_doc = {str(item["source_document_id"]): item for item in contexts}
    if (requirement.get("needs_clarification") or not 2 <= len(ids) <= MAX_FIND_UNITS
            or any(doc_id not in by_doc for doc_id in ids)):
        return []
    return [by_doc[doc_id] for doc_id in ids]


def _find_comparison_units(
    conn: Any, *, contexts: list[dict[str, Any]], authorization_context: Any,
    keyword: str, budget: ReadingBudget, session_binding_id: str | None,
    supported_source_types: set[str], ranking_query: str, exclude_chunk_ids: list[str],
) -> dict[str, Any]:
    """One targeted scan per named document, sharing the existing Find limits."""
    budget.begin()
    results, documents = [], []
    # Fixed reservations preserve the total unit/preview limits even when one
    # document has no matches. No model/semantic call or larger read is added.
    remaining_units = MAX_FIND_UNITS
    remaining_bytes = min(budget.remaining_bytes, MAX_FIND_PREVIEW_BYTES)
    for index, item in enumerate(contexts):
        count = len(contexts) - index
        unit_limit = remaining_units // count
        byte_limit = remaining_bytes // count
        from app.services.source_read_lifecycle_service import scoped_budget
        scoped = scoped_budget(ReadingBudget(max_total_bytes=byte_limit, max_actions=1))
        found = find_bound_units(
            conn, context=item, authorization_context=authorization_context, keyword=keyword,
            budget=scoped, authorization_binding_id=session_binding_id,
            supported_source_types=supported_source_types | _figure_text_source_types(item), max_units=unit_limit,
            ranking_query=ranking_query, exclude_chunk_ids=exclude_chunk_ids,
        )
        for descriptor in found.get("matches") or []:
            descriptor["_document_context"] = item
        _merge_scoped_budget(budget, scoped)
        remaining_units -= unit_limit
        remaining_bytes -= byte_limit
        documents.append({"document_id": item["source_document_id"],
            "document_title": item.get("document_title") or "", "literal_keyword": keyword,
            "status": found["status"], "match_count": len(found.get("matches") or []),
            "has_more": bool(found.get("has_more")), "truncated": bool(found.get("truncated")),
            "absence_inference_allowed": False})
        results.append(found)
    result = _aggregate_find_results(results)
    result["comparison_documents"] = documents
    return result


def _find_query_document_ids(prior: list[dict[str, Any]]) -> list[str]:
    # Query's frozen candidate order, not the growing set of Find discoveries.
    for result in reversed(prior):
        state = result.get("_host_state") or {}
        if state.get("phase") == "query":
            return list(state.get("discovered_document_ids") or [])
    return []


def _find_knowledge_base_units(
    conn: Any, *, invocation: dict[str, Any], contexts: list[dict[str, Any]],
    authorization_context: AuthorizationContext, keyword: str, budget: ReadingBudget,
    binding_id: str | None, supported_source_types: set[str],
    ranking_query: str = "", exclude_chunk_ids: list[str] | None = None,
    preferred_doc_ids: list[str] | None = None, scanned_doc_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Discover beyond Query hits, sharing one SQL deadline and preview budget."""
    from app.services.document_retrieval_gateway import (
        DEFAULT_RETRIEVAL_DEADLINE_SECONDS, RequestedScope, _DeadlineBudget,
        _deadline_connection, _RetrievalDeadlineExceeded,
        discover_canonical_documents_literal, resolve_retrieval_scope,
    )
    from app.services.document_version_scope_service import CanonicalDocumentScope

    budget.begin()
    started = time.monotonic()
    deadline = started + DEFAULT_RETRIEVAL_DEADLINE_SECONDS
    invocation_deadline = invocation.get("deadline_at")
    if isinstance(invocation_deadline, str):
        invocation_deadline = datetime.fromisoformat(invocation_deadline.replace("Z", "+00:00"))
    if isinstance(invocation_deadline, datetime):
        deadline = min(deadline, started + max(0.0, (invocation_deadline - datetime.now(timezone.utc)).total_seconds()))
    clock = _DeadlineBudget(deadline)
    guarded = _deadline_connection(conn, clock)
    by_doc = {str(item["source_document_id"]): item for item in contexts}
    results: list[dict[str, Any]] = []
    discovery: dict[str, Any] = {
        "scope_document_count": len(contexts), "eligible_document_count": 0,
        "matched_document_count": None, "inspected_document_count": 0,
        "scope_changed": False, "document_limit_truncated": False, "deadline_exceeded": False,
    }
    preview_bytes = min(budget.remaining_bytes, MAX_FIND_PREVIEW_BYTES)
    remaining_units = MAX_FIND_UNITS
    try:
        with clock.in_stage("find_scope_acl"):
            resolved = resolve_retrieval_scope(guarded, authorization_context, RequestedScope(requested_doc_ids=tuple(by_doc)))
            current = set(resolved.canonical_scopes)
            frozen = tuple(CanonicalDocumentScope(
                doc_id=doc_id, active_parse_run_id=str(item["parse_run_id"]),
                active_projection_id=str(item["retrieval_projection_id"]),
            ) for doc_id, item in by_doc.items())
            eligible = tuple(item for item in frozen if item in current)
            discovery.update(eligible_document_count=len(eligible), scope_changed=len(eligible) != len(frozen))
        with clock.in_stage("find_document_discovery"):
            documents = discover_canonical_documents_literal(
                guarded, resolved_scope=resolved, exact_scopes=eligible,
                literal_keyword=keyword, limit=MAX_FIND_UNITS,
                exclude_chunk_ids=exclude_chunk_ids,
                preferred_doc_ids=preferred_doc_ids, scanned_doc_ids=scanned_doc_ids,
            )
        matched_count = int(documents[0]["total_document_matches"]) if documents else 0
        discovery["matched_document_count"] = matched_count
        for index, document in enumerate(documents):
            if not preview_bytes or not remaining_units:
                break
            doc_id = str(document["doc_id"])
            if doc_id not in {item.doc_id for item in eligible}:
                raise DocumentSourceReadingError("reading_scope_escape")
            # Reserve capacity for the other matching documents, so a common
            # term in the first document cannot consume every returned ref.
            unit_limit = max(1, remaining_units // (len(documents) - index))
            from app.services.source_read_lifecycle_service import scoped_budget
            scoped = scoped_budget(ReadingBudget(max_total_bytes=preview_bytes, max_actions=1))
            with clock.in_stage("find_document_previews"):
                found = find_bound_units(
                    guarded, context=by_doc[doc_id], authorization_context=authorization_context,
                    keyword=keyword, budget=scoped, authorization_binding_id=binding_id,
                    supported_source_types=supported_source_types | _figure_text_source_types(by_doc[doc_id]),
                    max_units=unit_limit,
                    ranking_query=ranking_query, exclude_chunk_ids=exclude_chunk_ids,
                )
            for descriptor in found.get("matches") or []:
                descriptor["_document_context"] = by_doc[doc_id]
            _merge_scoped_budget(budget, scoped)
            preview_bytes -= scoped.consumed_bytes
            remaining_units -= len(found.get("matches") or [])
            found["_scanned_document_ids"] = [doc_id]
            results.append(found)
            discovery["inspected_document_count"] += 1
        discovery["document_limit_truncated"] = matched_count > discovery["inspected_document_count"]
    except _RetrievalDeadlineExceeded:
        discovery["deadline_exceeded"] = True
    found = _aggregate_find_results(results)
    incomplete = any(discovery[key] for key in ("scope_changed", "document_limit_truncated", "deadline_exceeded"))
    found["truncated"] = found["truncated"] or incomplete
    found["has_more"] = found["has_more"] or incomplete
    if discovery["deadline_exceeded"] and not found["matches"]:
        found["status"] = "budget_exhausted"
    found["keyword_discovery"] = discovery
    return found


def _scoped_budget(budget: ReadingBudget) -> ReadingBudget:
    from app.services.source_read_lifecycle_service import scoped_budget
    return scoped_budget(ReadingBudget(
        max_total_bytes=budget.remaining_bytes,
        max_actions=1,
    ))


def _merge_scoped_budget(budget: ReadingBudget, scoped: ReadingBudget) -> None:
    if scoped.consumed_bytes:
        budget.consume(
            scoped.consumed_bytes,
            per_call_remaining=budget.remaining_bytes,
        )

    from app.services.source_read_lifecycle_service import merged
    merged(scoped)


def _revalidate_scoped_candidates(
    conn: Any,
    *,
    context: dict[str, Any],
    authorization_context: AuthorizationContext,
    selected_candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    contexts = _context_by_doc_id(context)
    grouped: dict[str, list[dict[str, Any]]] = {}
    from app.services.supplemental_answer_source_service import owns, revalidate_unit
    independent = {}
    for item in selected_candidates:
        if owns(item):
            checked = revalidate_unit(context, item, actor=authorization_context.actor_user_id)
            independent[checked["candidate_id"]] = checked
            continue
        doc_id = str(item.get("doc_id") or "")
        if doc_id not in contexts:
            raise AgentControlledExcerptToolError(
                "agent_controlled_selected_scope_escape", status_code=409
            )
        grouped.setdefault(doc_id, []).append(item)
    verified_by_ref: dict[str, dict[str, Any]] = dict(independent)
    for doc_id, values in grouped.items():
        for item in revalidate_selected_query_units(
            conn,
            context=contexts[doc_id],
            authorization_context=authorization_context,
            selected_candidates=values,
        ):
            verified_by_ref[str(item.get("candidate_id") or "")] = item
    if len(verified_by_ref) != len(selected_candidates):
        raise AgentControlledExcerptToolError(
            "agent_controlled_selected_source_invalid", status_code=409
        )
    return [verified_by_ref[str(item.get("candidate_id") or "")] for item in selected_candidates]


def _controlled_retrieval_kwargs(
    question: str,
    context: dict[str, Any],
    *, deadline_monotonic: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve the frozen server policy into the existing KB retrieval inputs."""

    raw = context.get("controlled_retrieval_policy")
    policy = dict(raw) if isinstance(raw, dict) else {}
    strategy = str(policy.get("strategy") or "lexical_only")
    authorized = policy.get("semantic_external_authorized") is True
    if strategy == "existing_kb" and authorized:
        from app.services.default_agent_query_embedding_service import (
            embed_default_agent_query,
        )

        settings = get_settings()
        deadline = time.monotonic() + max(
            0.1, float(settings.default_agent_kb_retrieval_deadline_seconds)
        )
        if deadline_monotonic is not None:
            deadline = min(deadline, deadline_monotonic)
        embedding = embed_default_agent_query(
            question,
            deadline_monotonic=deadline,
        )
        return (
            {
                "deadline_monotonic": deadline,
                "query_vector": embedding.vector,
                "query_embedding_status": embedding.status,
                "query_embedding_trace": embedding.trace,
                "semantic_enabled": embedding.vector is not None,
                "require_preloaded_reranker": True,
            },
            {
                "strategy": "existing_kb",
                "semantic_status": embedding.status,
                "semantic_used": embedding.vector is not None,
                "rerank_policy": "existing_preloaded",
            },
        )
    if strategy == "existing_kb" and not authorized:
        return (
            {
                "semantic_enabled": False,
                "prepare_query_embedding": False,
                "require_preloaded_reranker": True,
                **({"deadline_monotonic": deadline_monotonic} if deadline_monotonic is not None else {}),
            },
            {
                "strategy": "existing_kb",
                "semantic_status": "not_authorized",
                "semantic_used": False,
                "rerank_policy": "existing_preloaded",
            },
        )
    if strategy != "lexical_only" or authorized:
        raise AgentControlledExcerptToolError(
            "agent_controlled_retrieval_policy_invalid", status_code=409
        )
    return (
        {
            "semantic_enabled": False,
            "prepare_query_embedding": False,
            **({"deadline_monotonic": deadline_monotonic} if deadline_monotonic is not None else {}),
        },
        {
            "strategy": "lexical_only",
            "semantic_status": "not_authorized",
            "semantic_used": False,
            "rerank_policy": "existing_local",
        },
    )


def _public_read_descriptor(
    descriptor: dict[str, Any], policy: dict[str, Any]
) -> dict[str, Any]:
    """Expose one locator shape while retaining the exact Host descriptor."""

    if policy.get("unified_read_ref"):
        value = str(
            descriptor.get("cursor_ref") or descriptor.get("open_ref") or ""
        )
        return {
            "read_ref": value,
            "evidence_role": str(descriptor.get("evidence_role") or "navigation_only"),
            "complete_unit": False,
            **({
                "read_kind": descriptor.get("read_kind") or (
                    "exact_unit" if descriptor.get("open_ref") else "document_start"
                    if (descriptor.get("_host_identity") or {}).get("after_chunk_order") == -1 else "next_window"
                ),
                "page_no": descriptor.get("page_no"), "locator": descriptor.get("locator"),
                "preview": descriptor.get("preview", ""),
                "preview_truncated": bool(descriptor.get("preview_truncated", False)),
                **({"window_read_ref": descriptor["_anchor_read_ref"]} if descriptor.get("_anchor_read_ref") else {}),
            } if policy.get("anchored_reading") else {}),
            **(
                {
                    "already_read_unit_ref": str(descriptor["_already_read_unit_ref"]),
                    "read_required": False,
                }
                if descriptor.get("_already_read_unit_ref")
                else {"read_required": True}
            ),
        }
    keys = (
        ("cursor_ref", "evidence_role", "complete_unit")
        if descriptor.get("cursor_ref")
        else (
            "open_ref", "evidence_role", "complete_unit", "page_no", "locator",
            "match_start", "match_end", "preview", "preview_truncated",
        )
    )
    public = {key: descriptor.get(key) for key in keys}
    if descriptor.get("_already_read_unit_ref"):
        public["already_read_unit_ref"] = str(descriptor["_already_read_unit_ref"])
        public["read_required"] = False
    else:
        public["read_required"] = True
    return public


def _repeated_read_instruction(actions: list[str], candidate_action: str | None) -> str:
    # Use the final projected set, including completion/input budget filtering.
    return (
        "This exact reading request already ran; repeating it cannot add evidence. "
        + ("Change the keyword when Find is listed in current_allowed_actions. "
           if "find" in actions else "Find is closed; do not change the keyword and retry Find. ")
        + ("Use a still-unread Host-issued read_ref from read_refs when Read is listed. "
           if "read" in actions else "Read is closed; do not retry Read. ")
        + "Do not resend the same request. Use only current_allowed_actions. "
        + (f"Use {candidate_action} to submit a supported partial answer with explicit gaps. " if candidate_action else "")
        + ("Stop if nothing is supported. " if "stop" in actions else "")
        + "A failed lookup does not establish absence in the document."
    )


def _partial_after_unchanged_revision(
    conn: Any, *, invocation: dict[str, Any], context: dict[str, Any],
    prior: list[dict[str, Any]], budget: ReadingBudget, policy: dict[str, Any],
    model_input_bytes: int,
) -> dict[str, Any] | None:
    """Close an unchanged candidate using only its original supported decisions."""
    from app.services.document_source_limited_explanation_service import review_for_partial_delivery

    previous = prior[-1].get("_host_state") or {}
    candidate = previous.get("rejected_explanation")
    review_context = previous.get("rejected_review_context")
    response = previous.get("rejected_review_response")
    if (not policy.get("review_workset_v2") or not isinstance(candidate, dict)
            or not isinstance(review_context, dict) or not isinstance(response, dict)):
        return None
    try:
        verified_all = _revalidate_scoped_candidates(
            conn, context=context, authorization_context=_authorization(invocation),
            selected_candidates=list(previous.get("read_units") or []),
        )
        rebuilt = build_isolated_review_context(
            context=context, question=review_context["question"], candidate=candidate,
            read_units=verified_all, revision_index=int(previous.get("revision_index") or 0),
            include_read_workset=True, include_execution_contract=bool(policy.get("review_execution_v1")),
            tool_contract_version=str(policy["tool_contract_version"]),
            conversation_record=_frozen_conversation_record(invocation, policy),
            source_coverage=source_coverage(previous, delivery_requirement=context.get("delivery_requirement"))
                if policy.get("delivery_obligation") else None,
            table_selection_context=previous.get("table_result")
                if context.get("table_routing_policy") == "controlled-single-table-routing/v1" else None,
            segment_bound_refs=(review_context.get("review_contract") or {}).get("tool_shape_version") in {
                "segment-bound-review-tool/v1", "host-bound-uniform-review-tool/v2",
                "host-bound-review-decisions/v2", "host-bound-review-decisions/v3"},
        )
        if "json_review" in review_context:
            rebuilt = with_json_review(rebuilt, format_retry=json_review_format_retry_enabled(review_context))
        elif uses_native_notice_review_prompt(review_context):
            rebuilt = with_native_notice_review_prompt(rebuilt)
        if rebuilt != review_context:
            return None
        raw = review_for_partial_delivery(review_context, response)
        by_ref = {u["candidate_id"]: u for u in verified_all}
        result = build_limited_explanation_result(
            context=context, candidate=candidate, review=raw,
            selected_candidates=[by_ref[ref] for ref in candidate["cited_unit_refs"]],
            candidate_count=int(previous.get("candidate_count") or 0),
            reading_trace=_reading_trace(prior, budget, model_input_bytes=model_input_bytes, policy=policy),
            review_context=review_context,
            diagnostics=(previous.get("rejected_review_issues") or {}).get("issues", []),
            withhold_unverified_segments=True,
        )
    except (ValueError, KeyError):
        return None  # Drift, veto or malformed wire data stays on the original failure path.
    state = _base_continuable_state(prior, phase="review", budget=budget, model_input_bytes=model_input_bytes)
    state["publication_hash"] = result["publication"]["publication_hash"]
    result["retrieval_meta"]["failure_kind"] = "agent_controlled_revision_no_progress"
    return _terminal(phase="review", publication_result=result, host_state=state,
                     contract_version=str(policy["tool_contract_version"]))


def _protocol_recovery_instruction(
    error: dict[str, Any], actions: list[str], evidence_lookup: str | None, candidate_action: str | None,
) -> str | None:
    code = error.get("code")
    details = error.get("details") or {}
    if details.get("path") == "request_part":
        return "继续当前任务就不要填 request_part；只有开启原问题中尚未处理的独立分句任务时才填写。"
    if code == "agent_controlled_reading_no_progress":
        return (
            "Reading has stopped because the same request repeated after feedback. "
            "All delivered complete units remain available. "
            + (f"Use {candidate_action} to submit an evidence-bound answer with unresolved gaps. " if candidate_action else "")
            + ("Stop if these units cannot support an answer. " if "stop" in actions else "")
            + "Stopping reading does not establish absence in the source. Do not Find/Read again."
        )
    if code == "agent_controlled_repeated_read_request":
        return _repeated_read_instruction(actions, candidate_action)
    if code == "agent_controlled_revision_invalid" and details.get("reason") == "unchanged_candidate":
        return (
            "The revised candidate is identical to the rejected candidate. This did not submit a new review. "
            "Use the rejected review's feedback to change the unsupported text or its bound evidence; "
            + (f"{evidence_lookup} may supply missing evidence. " if evidence_lookup else "")
            + "Do not resend the same candidate. If no supported revision is possible, Stop. "
            "Repeating this unchanged revision ends this evidence attempt."
        )
    if code == "agent_controlled_candidate_ref_not_issued":
        return (
            "Correct invalid_refs in the same candidate: copy evidence_refs verbatim from each supporting "
            "delivered unit's unit_ref, bound to that unit's own text. "
            + (f"Use {candidate_action} to resubmit the corrected candidate. " if candidate_action else "")
            + "Do not Query just to repair identifiers or end with ordinary source-answer prose "
            "before source verification and publication. Keep unsupported gaps as 本轮未核实. No reference substitution or nearest-match repair is performed. "
            + ("Stop if the candidate cannot be supported. " if "stop" in actions else "")
            + "Repeating these unissued refs closes this attempt without another review."
        )
    return None


def _recoverable_protocol_result(
    conn: Any,
    *,
    invocation: dict[str, Any],
    context: dict[str, Any],
    prior: list[dict[str, Any]],
    budget: ReadingBudget,
    policy: dict[str, Any],
    failure_kind: str,
    model_input_bytes: int,
    failure_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    repeated_read = failure_kind == "agent_controlled_repeated_read_request"
    previous = dict(prior[-1].get("_host_state") or {}) if prior else {}
    prior_error = (prior[-1].get("protocol_error") or {}) if prior else {}
    unchanged_revision = (failure_kind == "agent_controlled_revision_invalid"
                          and (failure_details or {}).get("reason") == "unchanged_candidate")
    unissued_reference = failure_kind == "agent_controlled_candidate_ref_not_issued"
    if ((unchanged_revision or unissued_reference) and prior_error.get("code") == failure_kind
            and (prior_error.get("details") or {}) == failure_details):
        if unchanged_revision:
            partial = _partial_after_unchanged_revision(conn, invocation=invocation, context=context,
                prior=prior, budget=budget, policy=policy, model_input_bytes=model_input_bytes)
            if partial is not None:
                return partial
        return _fixed_terminal(
            context=context, phase=str(previous.get("phase") or "revise"),
            publication_status=STATUS_SELECTION_INVALID,
            failure_kind="agent_controlled_candidate_ref_no_progress" if unissued_reference else "agent_controlled_revision_no_progress",
            prior=prior, budget=budget, policy=policy, model_input_bytes=model_input_bytes,
        )
    request_hash = (failure_details or {}).get("request_hash")
    repeated_after_feedback = bool(repeated_read and request_hash
            and prior_error.get("code") == failure_kind
            and (prior_error.get("details") or {}).get("request_hash") == request_hash)
    reading_after_convergence = (
        previous.get("reading_converged_after_no_progress") is True
        and (invocation.get("args_json") or {}).get("action") in {"find", "read", "open"}
    )
    converge_reading = (
        repeated_after_feedback and policy.get("completion_loop")
        and bool(previous.get("read_units")) and not reading_after_convergence
    )
    if reading_after_convergence or (repeated_after_feedback and not converge_reading):
        # No evidence to review, or the model ignored the bounded convergence
        # step as well. Keep the existing no-progress stop and all hard limits.
        return _fixed_terminal(
            context=context, phase=str((prior[-1].get("_host_state") or {}).get("phase") or "find"),
            publication_status=STATUS_RETRIEVAL_FAILED,
            failure_kind=(
                "agent_controlled_reading_no_progress_after_delivery"
                if (
                    policy["tool_contract_version"] == "default-agent-controlled-excerpt-tool/v24"
                    and reading_after_convergence and previous.get("read_units")
                )
                else "agent_controlled_reading_no_progress"
            ),
            prior=prior, budget=budget, policy=policy, model_input_bytes=model_input_bytes,
        )
    # The invalid call itself consumed one model round and one tool action.
    # Advertising a retry after either hard limit is reached leaves Pi with a
    # non-terminal receipt but no legal next model round, which ends the native
    # run as a generic failure. Close through the existing controlled terminal
    # instead; this is neither a model Stop nor proof that the source lacks an
    # answer.
    if (policy.get("delivery_obligation") and prior and (invocation.get("args_json") or {}).get("action") == "query"
            and (prior[-1].get("protocol_error") or {}).get("rejected_action") == "query"):
        return _fixed_terminal(context=context, phase="stop", publication_status=STATUS_NO_QUALIFIED_EXCERPT,
            failure_kind="agent_controlled_repeated_query_no_progress", prior=prior, budget=budget,
            policy=policy, model_input_bytes=model_input_bytes)
    current_action_count = len(prior) + 1
    # ``host_current_round`` is the durable Pi/Node model-round ledger.  A
    # no-tool reminder consumes a model round without creating a tool receipt,
    # so ``len(prior)`` cannot stand in for model usage.  Unit callers which do
    # not carry a persisted Host snapshot retain the conservative historical
    # fallback.
    current_model_round = int(
        invocation.get("host_current_round") or current_action_count
    )
    if policy.get("completion_loop") and prior:
        previous_counts = _completion_loop_budget(
            prior[-1]["_host_state"], policy, current_round=current_model_round
        )
        current_model_round = previous_counts["local_model_calls"]
    if (
        current_action_count >= int(policy["max_tool_actions"])
        or current_model_round >= int(policy["max_model_rounds"])
    ):
        return _fixed_terminal(
            context=context,
            phase=(
                str((prior[-1].get("_host_state") or {}).get("phase") or "invalid")
                if prior
                else "invalid"
            ),
            publication_status=STATUS_SELECTION_INVALID,
            failure_kind="agent_controlled_protocol_retry_budget_exhausted",
            prior=prior,
            budget=budget,
            policy=policy,
            model_input_bytes=model_input_bytes,
        )
    phase = str(previous.get("phase") or "startup")
    state = _base_continuable_state(
        prior,
        phase=phase,
        budget=budget,
        model_input_bytes=model_input_bytes,
    )
    if converge_reading:
        state["reading_converged_after_no_progress"] = True
        failure_kind = "agent_controlled_reading_no_progress"
    allowed = sorted(_state_actions(phase, state, policy))
    return _budgeted_result(
        conn,
        invocation=invocation,
        context=context,
        prior=prior,
        budget=budget,
        policy=policy,
        phase=phase,
        status="protocol_error_recoverable",
        allowed_actions=allowed,
        host_state=state,
        protocol_error={
            "code": failure_kind,
            **({"rejected_action": (invocation.get("args_json") or {}).get("action")}
               if policy.get("delivery_obligation") else {}),
            "side_effect_committed": False,
            "retry_permitted": bool(allowed) and not repeated_read,
            "current_allowed_actions": allowed,
            **({"details": dict(failure_details)} if failure_details else {}),
            **({"issued_refs": [str(u["candidate_id"]) for u in previous.get("read_units") or []
                                if u.get("candidate_id")]} if unissued_reference else {}),
        },
    )


def bind_revision_candidate_identity(
    model_args: dict[str, Any], rejected_candidate: Any, *, dispatched_candidate_hash: str,
) -> dict[str, Any]:
    """Mechanical identity is Host-owned; stale replies and wrong echoes still fail closed."""
    expected = rejected_candidate.get("candidate_hash") if isinstance(rejected_candidate, dict) else None
    if (
        not isinstance(expected, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected)
        or dispatched_candidate_hash != expected
    ):
        raise AgentControlledExcerptToolError("agent_controlled_revision_dispatch_binding_invalid", status_code=409)
    if "base_candidate_hash" in model_args and model_args["base_candidate_hash"] != expected:
        raise AgentControlledExcerptToolError("agent_controlled_revision_invalid", status_code=409)
    return {**model_args, "base_candidate_hash": expected}


def _execute_controlled_excerpt_tool(conn: Any, invocation: dict[str, Any]) -> dict[str, Any]:
    """Execute one Host-authorized native tool action without model prose."""

    _contract_value, context, policy = _contract(invocation)
    delivery_mode = _delivery_mode(invocation, policy)
    prior = _prior_results(conn, invocation, policy)
    task_restart_prior = None
    approved_scope = None
    if policy.get("delivery_obligation"):
        from app.services.agent_composable_delivery_service import request_scope, independent_request_scope
        frozen = invocation.get("frozen_target_json") or {}
        request = str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
        args = _model_args(invocation)
        all_prior = _prior_results(conn, invocation, policy, all_tasks=True)
        state = (prior[-1].get("_host_state") or {}) if prior else {}
        requested_part = str(args.get("request_part") or args.get("query_text") or "")
        scope = state.get("request_scope") or list(request_scope(request, requested_part))
        start_index = int(state.get("local_task_start_index") or 0)
        if args.get("action") in {"query", "explain"} and prior and prior[-1].get("local_completion") is True:
            scopes = [r["_host_state"].get("request_scope") or [0, len(request)] for r in all_prior]
            new_scope = independent_request_scope(request, requested_part, scopes)
            from app.services.agent_composable_parent_boundary_service import approved_evidence_scope
            approved_scope = approved_evidence_scope(conn, invocation)
            if approved_scope is not None:
                new_scope = approved_scope
            if new_scope is not None:
                # Only disjoint verbatim user-request spans can get the
                # original per-task grant; changing query words cannot.
                scope, start_index = list(new_scope), len(all_prior)
                task_restart_prior = prior
                invocation["_host_new_request_task"] = True
                # Reuse actual previously issued complete units, still subject
                # to read-time reauthorization and the original input limit.
                # This is derived working state, not a persisted tool receipt.
                reused = {**state, "phase": "completed", "request_scope": scope,
                    "local_task_start_index": start_index, "local_start_parent_round": int(invocation["host_current_round"])-1,
                    "parent_model_round": int(invocation["host_current_round"])-1,
                    "tool_action_count": 0, "reading_budget": {"consumed_bytes":0,"action_count":0},
                    "unrelated_parent_rounds": [], "query_no_progress_count": 0,
                    "reading_converged_after_no_progress":False,"reading_closed_for_input_budget":False,
                    "qfo_closed_for_parent_turn":False}
                for key in ("parent_boundary","pending_explanation","pending_review_context","rejected_explanation","rejected_review",
                            "rejected_review_diagnostic","rejected_host_check","citation_binding_revision_pending",
                            "terminal_input_budget"):
                    reused.pop(key,None)
                prior = [{**prior[-1], "_host_state":reused,"_host_state_hash":canonical_sha256(reused),
                          "allowed_actions":sorted(_allowed_actions_for_state("completed",reused,policy))}]
        invocation["_host_request_scope"] = scope
        invocation["_host_task_start_index"] = start_index
    budget = _reading_budget(prior, policy)
    from app.services import source_read_lifecycle_service as read_lifecycle
    read_lifecycle.bind_budget(budget)
    if policy.get("delivery_obligation") and not prior:
        requirement = context.get("delivery_requirement") or {}
        if requirement.get("needs_clarification"):
            return _fixed_terminal(context=context, phase="query", publication_status="clarification_required",
                failure_kind="agent_controlled_document_reference_ambiguous", prior=prior, budget=budget, policy=policy)
        if not _expected_actions([], policy, current_round=max(0, int(invocation.get("host_current_round") or 1) - 1), delivery_mode=delivery_mode,
                                 parent_finish_model_reserve=_parent_finish_reserve(invocation)):
            return _fixed_terminal(context=context, phase="query", publication_status="completion_budget_exhausted",
                failure_kind="agent_controlled_parent_completion_reserve_exhausted", prior=prior, budget=budget, policy=policy)
    if policy.get("completion_loop") and prior and (prior[-1].get("_host_state") or {}).get("qfo_closed_for_parent_turn") is True:
        if not policy.get("delivery_obligation"):
            return _fixed_terminal(context=context, phase="closed", publication_status=STATUS_NO_QUALIFIED_EXCERPT,
                failure_kind="agent_controlled_qfo_parent_turn_closed", prior=prior, budget=budget, policy=policy)
        # A delayed call cannot replace the authoritative closed result with
        # a newly minted no-support body. The outer adoption path references
        # this same task/result identity; it does not create another answer.
        closed = dict(prior[-1])
        closed["terminal"] = True
        closed["terminal_reason"] = str(closed.get("local_completion_reason") or TERMINAL_REASON)
        return closed
    try:
        model_args = _model_args(invocation)
        diagnostic_feedback = None
        if policy.get("candidate_delta_revision") and model_args.get("action") == "revise":
            projection = _terminal_input_projection(conn, invocation, policy)
            rejected = ((prior[-1].get("_host_state") or {}).get("rejected_explanation") if prior else None)
            model_args = bind_revision_candidate_identity(model_args, rejected,
                dispatched_candidate_hash=projection.get("dispatched_revision_candidate_hash", ""))
        pending = ((prior[-1].get("_host_state") or {}).get("pending_review_context") if prior else None)
        json_review_pending = isinstance(pending, dict) and "json_review" in pending
        if json_review_pending and model_args.get("action") in {"review", "stop"}:
            projection = _terminal_input_projection(conn, invocation, policy)
            try:
                model_args = bind_json_review(pending, model_args,
                    dispatched_review_context_hash=projection.get("dispatched_review_context_hash", ""))
            except ValueError as exc:
                raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc
        elif policy.get("host_bound_review_decisions") and model_args.get("action") == "review":
            # The model supplies decisions only. Identity comes from the
            # trusted gateway's exact dispatched request and current Host round,
            # not a model echo or whichever candidate happens to be latest.
            projection = _terminal_input_projection(conn, invocation, policy)
            pending = ((prior[-1].get("_host_state") or {}).get("pending_review_context") if prior else None)
            try:
                bound = bind_review_decisions(pending, {k: v for k, v in model_args.items() if k != "action"},
                    dispatched_review_context_hash=projection.get("dispatched_review_context_hash", ""))
                if policy.get("review_failure_diagnostics"):
                    # Optional feedback cannot hide a malformed main decision.
                    validate_isolated_review_response(pending, bound)
                    diagnostic_feedback = review_failure_diagnostics(pending, model_args)
            except ValueError as exc:
                raise AgentControlledExcerptToolError(str(exc), status_code=409) from exc
            model_args = {"action": "review", **bound}
        query_text = ""
        if _is_composable_qfo(invocation):
            if policy.get("delivery_obligation"):
                request_part = model_args.pop("request_part", None)
                if request_part is not None:
                    from app.services.agent_composable_delivery_service import request_scope
                    request = str((invocation.get("frozen_target_json") or {}).get("execution_request") or "")
                    span = approved_scope if approved_scope is not None else request_scope(request, str(request_part))
                    current_scope = invocation["_host_request_scope"]
                    in_current_task = (
                        approved_scope is None and isinstance(request_part, str) and bool(request_part.strip())
                        and request_part.strip() in request[current_scope[0]:current_scope[1]]
                    )
                    reason = None
                    if model_args.get("action") not in {"query", "explain"} or not isinstance(request_part, str) or not request_part.strip():
                        reason = "request_part_invalid"
                    elif not in_current_task and (
                        request[span[0]:span[1]] != request_part.strip() or list(span) != current_scope
                    ):
                        reason = ("request_part_not_in_request" if request_part.strip() not in request
                                  else "request_part_outside_current_task")
                    if reason is not None:
                        raise AgentControlledExcerptToolError(
                            "agent_controlled_tool_args_invalid",
                            details={"path": "request_part", "reason": reason},
                        )
            query_text = str(model_args.pop("query_text", "") or "").strip()
            if len(query_text) > 1200 or (
                query_text and str(model_args.get("action") or "") != "query"
            ):
                raise AgentControlledExcerptToolError(
                    "agent_controlled_tool_args_invalid"
                )
        route = prior[-1]["_host_state"].get("table_route", {}) if prior else {}
        routing_enabled = context.get("table_routing_policy") == "controlled-single-table-routing/v1"
        if routing_enabled and route.get("status") == "pending":
            if model_args.get("action") != "explain" or ("table_filter" in model_args) == ("table_route_exit" in model_args) or "explanation_segments" in model_args:
                raise AgentControlledExcerptToolError("table_route_stage_shape_invalid")
            if "table_filter" in model_args:
                from app.services.document_table_routing_service import validate_plan
                validate_plan(route, model_args["table_filter"])
        elif "table_route_exit" in model_args or routing_enabled and "table_filter" in model_args:
            raise AgentControlledExcerptToolError("table_route_not_pending")
        (
            action, keyword, refs, cursor_ref, explanation_segments, review,
            evidence_gap, segment_revisions,
        ) = _validate_args(
            model_args,
            _expected_actions(
                prior, policy,
                current_round=(int(invocation["host_current_round"]) - 1 if policy.get("completion_loop") else None),
                delivery_mode=delivery_mode,
            ),
            continuable_reading=bool(policy["continuable_reading"]),
            typed_action_fields=bool(policy.get("typed_action_fields")),
            limited_explanation=bool(policy.get("limited_explanation")),
            isolated_reviewer_context=bool(policy.get("isolated_reviewer_context")),
            unified_read_ref=bool(policy.get("unified_read_ref")),
            evidence_gap_required=bool(policy.get("evidence_gap_required")),
            structured_revision=bool(policy.get("structured_revision")),
            full_candidate_revision=bool(policy.get("full_candidate_revision")),
            candidate_delta_revision=bool(policy.get("candidate_delta_revision")),
            answer_support_boundary=bool(policy.get("answer_support_boundary")),
            host_notice=(context.get("delivery_requirement") or {}).get("bounded_status_policy") == "host-owned-notice/v2",
            table_result=context.get("table_result_policy") == "single-table-literal-result/v1",
            table_routing=routing_enabled and route.get("status") == "pending",
        )
        model_input_bytes = _measured_model_input_bytes(
            conn, invocation, prior, policy
        )
        if (
            not bool(policy.get("measured_terminal_input_budget"))
            and bool(policy.get("cumulative_model_input_limit_enabled", True))
            and
            action in {"query", "find", "open"}
            and model_input_bytes + MIN_TERMINAL_DECISION_INPUT_BYTES
            > int(policy["max_cumulative_model_input_bytes"])
        ):
            raise AgentControlledExcerptToolError(
                "agent_controlled_terminal_input_reserve_exhausted", status_code=409
            )
    except AgentControlledExcerptToolError as exc:
        if exc.code == "agent_controlled_local_model_identity_invalid":
            # A broken Host round binding is not a model selection verdict.
            # Let the executor persist its existing failed/noncommitted local
            # result, including any consumed reading budget; do not mint a
            # successful selection_invalid publication for an internal error.
            return {"ok": False, "status": "failed", "error": exc.code}
        if task_restart_prior is not None:
            # Invalid arguments cannot persist a fresh local budget. Keep the
            # existing receipt state until a valid new-task action is admitted.
            prior = task_restart_prior
            old_state = prior[-1]["_host_state"]
            invocation.pop("_host_new_request_task", None)
            invocation["_host_request_scope"] = old_state.get("request_scope")
            invocation["_host_task_start_index"] = old_state.get("local_task_start_index", 0)
            budget = _reading_budget(prior, policy)
            read_lifecycle.bind_budget(budget)
        if (
            policy.get("recoverable_protocol_errors")
            and exc.code in {
                "agent_controlled_tool_args_invalid",
                "agent_controlled_tool_transition_invalid",
                "agent_controlled_revision_invalid",
            }
        ):
            measured = _measured_model_input_bytes(conn, invocation, prior, policy)
            return _recoverable_protocol_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                failure_kind=exc.code,
                model_input_bytes=measured,
                failure_details=exc.details,
            )
        return _fixed_terminal(
            context=context,
            phase="invalid",
            publication_status=STATUS_SELECTION_INVALID,
            failure_kind=exc.code,
            prior=prior,
            budget=budget,
            policy=policy,
        )
    if not get_settings().document_source_quote_experiment_enabled:
        return _fixed_terminal(
            context=context,
            phase=action,
            publication_status=STATUS_EXPERIMENT_UNAVAILABLE,
            failure_kind="experiment_disabled",
            prior=prior,
            budget=budget,
            policy=policy,
        )

    auth = _authorization(invocation)
    frozen = dict(invocation.get("frozen_target_json") or {})
    question = (
        query_text
        or str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
    )
    if policy.get("delivery_obligation") and action != "query":
        request = str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
        start, end = invocation["_host_request_scope"]
        question = request[start:end]
    scope_contexts = _scope_contexts(context)
    contexts_by_doc = _context_by_doc_id(context)
    doc_ids = list(contexts_by_doc)
    try:
        if action == "explain" and "table_route_exit" in model_args:
            state = _base_continuable_state(prior, phase=prior[-1]["_host_state"]["phase"], budget=budget, model_input_bytes=model_input_bytes)
            state["table_route"] = {**route, "status": "exited", "exit": dict(model_args["table_route_exit"])}
            return _budgeted_result(conn, invocation=invocation, context=context, prior=prior,
                budget=budget, policy=policy, phase=state["phase"], status="table_route_exited",
                allowed_actions=[], host_state=state,
                table_route_exit={**model_args["table_route_exit"], "next": "Resume ordinary source Q&A; ask a necessary clarification only for genuine ambiguity. This is not Stop or evidence of absence."})
        if action == "query":
            from app.services.document_dual_layer_rag_service import (
                retrieve_dual_layer_candidates,
            )

            query_started = time.monotonic()
            deadline = invocation.get("deadline_at")
            if isinstance(deadline, str):
                deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            deadline_monotonic = (
                query_started + max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
                if isinstance(deadline, datetime) else None
            )
            work_deadline = invocation.get("_host_source_work_deadline")
            if work_deadline is not None:
                deadline_monotonic = min(deadline_monotonic, work_deadline) if deadline_monotonic is not None else work_deadline
            diagnostics = {"stage": "embedding", "submission_reserve_ms": 2000}
            invocation["_host_query_diagnostics"] = diagnostics
            retrieval_kwargs, retrieval_policy = _controlled_retrieval_kwargs(
                question, context, deadline_monotonic=deadline_monotonic,
            ) if doc_ids else ({}, {"strategy": "not_requested"})
            embedding_trace = retrieval_kwargs.get("query_embedding_trace")
            if isinstance(embedding_trace, dict):
                diagnostics["embedding"] = {
                    key: embedding_trace[key]
                    for key in ("status", "attempt_count", "elapsed_ms")
                    if key in embedding_trace
                }
                diagnostics["embedding"]["attempts"] = [
                    {key: attempt[key] for key in (
                        "status", "timeout_ms", "elapsed_ms", "failure_kind", "http_status",
                    ) if key in attempt}
                    for attempt in embedding_trace.get("attempts", [])
                    if isinstance(attempt, dict)
                ]
            diagnostics.update(stage="retrieval", embedding_elapsed_ms=round((time.monotonic() - query_started)*1000, 1))
            candidates, meta = ([], {"retrieval_status": "complete"}) if not doc_ids else retrieve_dual_layer_candidates(
                conn,
                query=question,
                scope={"ordinary_kb_doc_ids": doc_ids},
                authorization_context=auth,
                rank_only_fusion=(
                    _is_composable_qfo(invocation)
                    and retrieval_policy.get("strategy") == "existing_kb"
                ),
                # The reader still admits figure text per owning document only.
                **({"allow_figure_text": True}
                   if any(_figure_text_source_types(item) for item in scope_contexts) else {}),
                **retrieval_kwargs,
            )
            diagnostics.update({key: meta.get(key) for key in (
                "gateway_elapsed_ms", "reranker_elapsed_ms", "postprocess_elapsed_ms",
                "retrieval_status", "deadline_stage", "reranker_skipped_reason",
                "parent_hydration_ms", "hydration_ms", "limitations",
            )})
            diagnostics.update({key: meta[key] for key in (
                "reranker_backend", "reranker_applied", "ranking_degraded",
            ) if key in meta})
            diagnostics.update(stage="unit_validation", retrieval_elapsed_ms=round((time.monotonic()-query_started)*1000, 1))
            retrieval_status = str(meta.get("retrieval_status") or "")
            accepted_retrieval_statuses = {"complete"}
            if (
                _is_composable_qfo(invocation)
                and retrieval_status == "degraded"
                and candidates
            ):
                # Ordinary Chat's existing KB path keeps permission-scoped
                # lexical results when only the semantic branch is unavailable.
                # Keep the degraded status visible and retain every existing
                # receipt, membership, version, type, and full-unit check.
                accepted_retrieval_statuses.add("degraded")
            if retrieval_status not in accepted_retrieval_statuses:
                return _fixed_terminal(
                    context=context,
                    phase="query",
                    publication_status=STATUS_RETRIEVAL_FAILED,
                    failure_kind=("retrieval_deadline_exceeded" if meta.get("deadline_exceeded") else "query_" + str(meta.get("retrieval_status") or "unknown")),
                    retrieval_failure_details=meta,
                    prior=prior,
                    budget=budget,
                    policy=policy,
                )
            from app.services.document_source_reading_service import query_scope_resolver
            resolve_query_scope = query_scope_resolver(conn, scope_contexts, auth)
            source_budget = invocation.get("_host_source_deadline_budget")
            if source_budget is not None:
                source_budget.stage = "unit_validation"
                source_budget.check()
            validation_started = time.monotonic()
            grouped: dict[str, list[dict[str, Any]]] = {doc_id: [] for doc_id in doc_ids}
            # MAX_QUERY_UNITS is a turn-wide model visibility bound.  Applying
            # it independently per document multiplied retained context and
            # could consume the measured terminal/reviewer budget before a
            # relevant Find hit was Read.
            query_candidates = list(candidates[:MAX_QUERY_UNITS])
            for candidate in query_candidates:
                candidate_doc_id = str(candidate.get("doc_id") or "")
                if candidate_doc_id not in grouped:
                    raise AgentControlledExcerptToolError(
                        "agent_controlled_query_scope_escape", status_code=409
                    )
                grouped[candidate_doc_id].append(candidate)
            hydrated: list[dict[str, Any]] = []
            reads: list[dict[str, Any]] = []
            structurally_unusable_candidate_count = 0
            if len(scope_contexts) > 1:
                _begin_scoped_action(budget)
            if not query_candidates and scope_contexts:
                target_budget = budget if len(scope_contexts) == 1 else _scoped_budget(budget)
                empty_read = prepare_query_read(
                    question=question,
                    candidates=[],
                    retrieval_meta=meta,
                    context=scope_contexts[0],
                    budget=target_budget,
                    supported_source_types=_supported_source_types(policy, scope_contexts[0]),
                    accepted_retrieval_statuses=accepted_retrieval_statuses,
                )
                if len(scope_contexts) > 1:
                    _merge_scoped_budget(budget, target_budget)
                reads.append(empty_read)
            for document_context in scope_contexts:
                if source_budget is not None:
                    source_budget.check()
                candidate_group = grouped.get(
                    str(document_context.get("source_document_id") or ""), []
                )
                if not candidate_group:
                    continue
                verified_group = revalidate_query_candidates_before_model(
                    conn,
                    question=question,
                    retrieval_meta=meta,
                    context=document_context,
                    authorization_context=auth,
                    candidates=list(candidate_group),
                    resolve_fn=resolve_query_scope,
                    accepted_retrieval_statuses=accepted_retrieval_statuses,
                )
                structurally_unusable_candidate_count += max(
                    0, len(candidate_group) - len(verified_group)
                )
                hydrated.extend(verified_group)
                target_budget = budget if len(scope_contexts) == 1 else _scoped_budget(budget)
                read = None
                if policy.get("limited_explanation") and len(scope_contexts) == 1:
                    read = prepare_small_document_query_read(
                        conn,
                        question=question,
                        candidates=verified_group,
                        retrieval_meta=meta,
                        context=document_context,
                        authorization_context=auth,
                        budget=target_budget,
                        supported_source_types=_supported_source_types(policy, document_context),
                        accepted_retrieval_statuses=accepted_retrieval_statuses,
                    )
                if read is None:
                    read = prepare_query_read(
                        question=question,
                        candidates=verified_group,
                        retrieval_meta=meta,
                        context=document_context,
                        budget=target_budget,
                        supported_source_types=_supported_source_types(policy, document_context),
                        accepted_retrieval_statuses=accepted_retrieval_statuses,
                        conn=conn,
                        authorization_context=auth,
                        resolve_fn=resolve_query_scope,
                        max_units=MAX_QUERY_UNITS - sum(len(item.get("citeable_units") or []) for item in reads),
                    )
                if len(scope_contexts) > 1:
                    _merge_scoped_budget(budget, target_budget)
                reads.append(read)
            read = {
                "status": "ok" if any(item.get("citeable_units") for item in reads) else "empty",
                "citeable_units": [
                    unit for item in reads for unit in item.get("citeable_units") or []
                ],
                "navigation_contexts": [
                    unit for item in reads for unit in item.get("navigation_contexts") or []
                ],
                "omitted_complete_unit_count": sum(
                    int(item.get("omitted_complete_unit_count") or 0) for item in reads
                ),
                "unsupported_unit_count": sum(
                    int(item.get("unsupported_unit_count") or 0) for item in reads
                ),
                "structurally_unusable_candidate_count": (
                    structurally_unusable_candidate_count
                ),
                "candidate_limit_truncated": any(
                    bool(item.get("candidate_limit_truncated")) for item in reads
                ) or len(candidates) > len(query_candidates),
                "text_budget_exhausted": any(
                    bool(item.get("text_budget_exhausted")) for item in reads
                ),
                "group_not_fully_read": any(bool(item.get("group_not_fully_read")) for item in reads),
                "small_document_full_read": bool(reads)
                and all(bool(item.get("small_document_full_read")) for item in reads),
            }
            from app.services.supplemental_answer_source_service import read_sources as read_supplemental_sources
            supplemental_units, supplemental_trace = read_supplemental_sources(
                conn, context=context, delivered_units=read["citeable_units"])
            read["citeable_units"].extend(supplemental_units)
            if supplemental_units:
                read["status"] = "ok"
            issued: list[dict[str, Any]] = []
            for candidate in read.get("citeable_units") or []:
                value = dict(candidate)
                value["candidate_id"] = _issue_ref(invocation, value)
                issued.append(value)
            if policy["continuable_reading"]:
                binding_id = authorization_run_binding_id(auth)
                browse_starts = []
                discovered_document_ids = list(
                    dict.fromkeys(
                        str(candidate.get("doc_id") or "")
                        for candidate in candidates
                        if str(candidate.get("doc_id") or "") in contexts_by_doc
                    )
                )
                browse_contexts = (
                    [
                        contexts_by_doc[doc_id]
                        for doc_id in discovered_document_ids
                    ]
                    if str(context.get("scope_kind") or "") == "knowledge_base"
                    else scope_contexts
                )
                for document_context in browse_contexts:
                    browse_start = issue_browse_start(
                        conn,
                        context=document_context,
                        authorization_context=auth,
                        authorization_binding_id=binding_id,
                        resolve_fn=resolve_query_scope,
                    )
                    browse_start["_document_context"] = document_context
                    browse_starts.append(browse_start)
                state = _base_continuable_state(
                    prior,
                    phase="query",
                    budget=budget,
                    model_input_bytes=model_input_bytes,
                )
                state.update(
                    {
                        "read_units": issued,
                        **({"supplemental_sources": supplemental_trace}
                           if "supplemental_answer_sources" in context else {}),
                        "browse_cursors": browse_starts,
                        "discovered_document_ids": discovered_document_ids,
                        "scope_kind": str(context.get("scope_kind") or ""),
                        "delivery_mode": delivery_mode,
                        "authorization_binding_id": binding_id,
                        "candidate_count": len(issued),
                    }
                )
                allowed_actions = sorted(
                    _state_actions("query", state, policy)
                )
                public_cursors = [
                    {
                        **_public_read_descriptor(item, policy),
                        "document_id": str(
                            item.get("_document_context", {}).get("source_document_id") or ""
                        ),
                        "document_title": str(
                            item.get("_document_context", {}).get("document_title") or ""
                        ),
                    }
                    for item in browse_starts
                ]
            else:
                state = {
                    "phase": "query",
                    "issued_units": issued,
                    "find_matches": [],
                    "candidate_count": len(issued),
                    "reading_budget": {
                        "consumed_bytes": budget.consumed_bytes,
                        "action_count": budget.action_count,
                    },
                    "model_input_bytes": model_input_bytes,
                }
                allowed_actions = ["select", "find", "stop"]
                public_cursors = []
            query_public = {"read_refs": public_cursors} if public_cursors else {}
            if policy.get("delivery_obligation") and prior:
                previous = prior[-1]["_host_state"]
                old_units = list(previous.get("read_units") or [])
                old_by_identity = {_delivered_unit_identity(u): u for u in old_units}
                fresh_units = [u for u in state.get("read_units") or [] if _delivered_unit_identity(u) not in old_by_identity]
                issued = [old_by_identity.get(_delivered_unit_identity(u), u) for u in issued]
                merged = {**previous, **state}
                merged["read_units"] = old_units + fresh_units
                for key in ("open_descriptors", "browse_cursors"):
                    merged[key] = list(previous.get(key) or []) + list(state.get(key) or [])
                if fresh_units and merged.get("comparison_find_progress") and int(merged.get("comparison_find_no_progress_count") or 0) < 2:
                    merged["comparison_find_no_progress_count"] = 0
                merged["query_no_progress_count"] = 0 if fresh_units else int(previous.get("query_no_progress_count") or 0) + 1
                state = merged
            diagnostics["unit_validation_elapsed_ms"] = round((time.monotonic() - validation_started) * 1000, 1)
            availability_started = time.monotonic()
            diagnostics["stage"] = "source_availability"
            if source_budget is not None:
                source_budget.stage = "source_availability"
                source_budget.check()
            # The fixed-document entry promises one exact version. Surface
            # its already persisted exclusions rather than sending the model
            # into repeated searches for units the projection cannot contain.
            from app.services.document_composable_chat_service import BINDING_KEY
            if BINDING_KEY in context or policy.get("delivery_obligation"):
                # Recheck current ACL/version after the source reads, using one
                # fresh batch rather than reloading all scope data per document.
                resolve_availability_scope = query_scope_resolver(conn, scope_contexts, auth)
                state["source_availability"] = [
                    read_bound_projection_availability(
                        conn, context=item, authorization_context=auth,
                        resolve_fn=resolve_availability_scope,
                    ) for item in scope_contexts
                ]
            if source_budget is not None:
                source_budget.check()
            diagnostics["availability_elapsed_ms"] = round((time.monotonic() - availability_started) * 1000, 1)
            diagnostics.update(stage="result_budget", validated_elapsed_ms=round((time.monotonic()-query_started)*1000, 1))
            query_incomplete = {
                "candidate_limit_truncated": bool(read.get("candidate_limit_truncated")),
                "text_budget_exhausted": bool(read.get("text_budget_exhausted")),
                "unsupported_unit_count": int(read.get("unsupported_unit_count") or 0),
                "structurally_unusable_candidate_count": int(
                    read.get("structurally_unusable_candidate_count") or 0
                ),
                "small_document_full_read": bool(read.get("small_document_full_read")),
                "group_not_fully_read": bool(read.get("group_not_fully_read")),
            }
            if policy.get("workset_progress_v1"):
                query_public["workset_progress"] = _workset_progress(
                    before=list((prior[-1].get("_host_state") or {}).get("read_units") or []) if prior and policy.get("delivery_obligation") else [],
                    after=issued, current_units=issued, navigation=browse_starts,
                    known_limits=query_incomplete,
                )
            return _budgeted_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                phase="query",
                status=str(read.get("status") or "empty"),
                allowed_actions=allowed_actions,
                host_state=state,
                units=_public_units(issued, policy),
                **query_public,
                navigation_contexts=list(read.get("navigation_contexts") or []),
                incomplete=query_incomplete,
                retrieval_policy=retrieval_policy,
                retrieval_status=retrieval_status,
                retrieval_degraded=(retrieval_status == "degraded" or bool(meta.get("ranking_degraded"))),
                ranking_degraded=bool(meta.get("ranking_degraded")),
                ranking_skipped_reason=meta.get("reranker_skipped_reason"),
            )

        if action == "find":
            previous = prior[-1]["_host_state"]
            binding_id = (
                str(previous.get("authorization_binding_id") or "")
                if policy["continuable_reading"]
                else None
            )
            if policy["continuable_reading"]:
                state = _base_continuable_state(
                    prior,
                    phase="find",
                    budget=budget,
                    model_input_bytes=model_input_bytes,
                )
                _record_read_request(
                    state, action=action, keyword=keyword, refs=refs, cursor_ref=""
                )
            find_progress = (previous.get("find_progress") or {}).get(keyword, {}) if policy["continuable_reading"] else {}
            excluded = list(find_progress.get("scanned_chunk_ids") or [])
            found_results: list[dict[str, Any]] = []
            find_contexts = scope_contexts
            comparison_contexts = _comparison_document_contexts(context, scope_contexts) if policy.get("completion_loop") else []
            if comparison_contexts:
                found_results.append(_find_comparison_units(conn, contexts=comparison_contexts,
                    authorization_context=auth, keyword=keyword, budget=budget,
                    session_binding_id=binding_id,
                    supported_source_types=_supported_source_types(policy), ranking_query=question,
                    exclude_chunk_ids=excluded))
                find_contexts = []
            elif str(context.get("scope_kind") or "") == "knowledge_base" and len(scope_contexts) > 1:
                found_results.append(_find_knowledge_base_units(
                    conn, invocation=invocation, contexts=scope_contexts,
                    authorization_context=auth, keyword=keyword, budget=budget,
                    binding_id=binding_id, supported_source_types=_supported_source_types(policy),
                    ranking_query=question, exclude_chunk_ids=excluded,
                    preferred_doc_ids=_find_query_document_ids(prior),
                    scanned_doc_ids=list(find_progress.get("scanned_document_ids") or []),
                ))
                find_contexts = []
            if len(find_contexts) > 1:
                _begin_scoped_action(budget)
            for document_context in find_contexts:
                target_budget = budget if len(find_contexts) == 1 else _scoped_budget(budget)
                scoped_found = find_bound_units(
                    conn,
                    context=document_context,
                    authorization_context=auth,
                    keyword=keyword,
                    budget=target_budget,
                    authorization_binding_id=binding_id,
                    supported_source_types=_supported_source_types(policy, document_context),
                    ranking_query=question,
                    exclude_chunk_ids=excluded,
                )
                for descriptor in scoped_found.get("matches") or []:
                    descriptor["_document_context"] = document_context
                if len(find_contexts) > 1:
                    _merge_scoped_budget(budget, target_budget)
                found_results.append(scoped_found)
            found = _aggregate_find_results(found_results)
            comparison_documents = found_results[0].get("comparison_documents", []) if comparison_contexts else []
            if comparison_documents:
                progress = dict(state.get("comparison_find_progress") or {})
                for document in comparison_documents:
                    doc_id = document["document_id"]
                    progress[doc_id] = {**document, "attempts": int(progress.get(doc_id, {}).get("attempts") or 0) + 1}
                state["comparison_find_progress"] = progress
                # New navigation is not new evidence. New reading may reset a
                # first stall, but two stalls close Find for this local task.
                # Read cannot reopen the failed navigation loop.
                state["comparison_find_no_progress_count"] = int(previous.get("comparison_find_no_progress_count") or 0) + 1
            if policy["continuable_reading"]:
                if found.get("_scanned_chunk_ids") or found.get("_scanned_document_ids"):
                    state["find_progress"][keyword] = {
                        "scanned_chunk_ids": list(dict.fromkeys([*excluded, *(found.get("_scanned_chunk_ids") or [])])),
                        "scanned_document_ids": [*(find_progress.get("scanned_document_ids") or []),
                                                 *(found.get("_scanned_document_ids") or [])],
                        "has_more": bool(found.get("has_more")),
                    }
                state["discovered_document_ids"] = list(dict.fromkeys([
                    *state.get("discovered_document_ids", []),
                    *(str(item["_document_context"]["source_document_id"]) for item in found["matches"]),
                ]))
                _mark_already_delivered_matches(
                    list(found.get("matches") or []),
                    list(state.get("read_units") or []),
                )
                state["reading_budget"] = {
                    "consumed_bytes": budget.consumed_bytes,
                    "action_count": budget.action_count,
                }
                state["open_descriptors"] = _append_unique(
                    state["open_descriptors"],
                    list(found.get("matches") or []),
                    key="open_ref",
                )
                if policy.get("anchored_reading"):
                    for match in found.get("matches") or []:
                        window = issue_anchor_window(context=match["_document_context"], descriptor=match,
                                                     authorization_binding_id=str(binding_id))
                        window["_document_context"] = match["_document_context"]
                        match["_anchor_read_ref"] = window["cursor_ref"]
                        state["browse_cursors"] = _append_unique(state["browse_cursors"], [window], key="cursor_ref")
                state["candidate_count"] += len(found.get("matches") or [])
            else:
                state = {
                    "phase": "find",
                    "issued_units": [],
                    "find_matches": list(found.get("matches") or []),
                    "issuer_binding_id": _authorization_session_id(auth),
                    "candidate_count": int(previous.get("candidate_count") or 0)
                    + len(found.get("matches") or []),
                    "reading_budget": {
                        "consumed_bytes": budget.consumed_bytes,
                        "action_count": budget.action_count,
                    },
                    "model_input_bytes": model_input_bytes,
                }
            allowed_actions = sorted(_state_actions("find", state, policy))
            find_incomplete = {
                **({key: found_results[0]["keyword_discovery"][key]
                    for key in ("scope_changed", "document_limit_truncated", "deadline_exceeded")}
                   if found_results and "keyword_discovery" in found_results[0] else {}),
                "truncated": bool(found.get("truncated")),
                "has_more": bool(found.get("has_more")),
                "unsupported_unit_count": int(found.get("unsupported_unit_count") or 0),
                "structurally_unusable_unit_count": int(
                    found.get("structurally_unusable_unit_count") or 0
                ),
                "filtered_nonmember_match_count": int(
                    found.get("filtered_nonmember_match_count") or 0
                ),
                "total_unit_matches": int(found.get("total_unit_matches") or 0),
                "continuation_available": bool(policy["continuable_reading"])
                and bool({"find", "open", "read"} & set(allowed_actions)),
                "find_continuation_available": bool(policy["continuable_reading"])
                and bool(found.get("has_more")) and "find" in allowed_actions
                and bool(found.get("_scanned_chunk_ids")),
                "absence_inference_allowed": False,
            }
            find_public: dict[str, Any] = {}
            if comparison_documents:
                find_public["comparison_documents"] = comparison_documents
            if found_results and "keyword_discovery" in found_results[0]:
                find_public["keyword_discovery"] = found_results[0]["keyword_discovery"]
            if policy.get("evidence_gap_required"):
                find_public["requested_evidence_gap"] = evidence_gap
            if policy.get("workset_progress_v1"):
                find_public["workset_progress"] = _workset_progress(
                    before=list(state.get("read_units") or []),
                    after=list(state.get("read_units") or []),
                    current_units=[],
                    navigation=list(found.get("matches") or []),
                    known_limits=find_incomplete,
                )
            return _budgeted_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                phase="find",
                status=str(found.get("status") or "no_match"),
                allowed_actions=allowed_actions,
                host_state=state,
                **find_public,
                matches=[
                    {
                        **_public_read_descriptor(item, policy),
                        "document_id": str(
                            item.get("_document_context", {}).get("source_document_id") or ""
                        ),
                        "document_title": str(
                            item.get("_document_context", {}).get("document_title") or ""
                        ),
                        **(
                            {
                                key: item.get(key)
                                for key in (
                                    "page_no", "locator", "match_start", "match_end", "match_kind",
                                    "preview", "preview_truncated",
                                )
                            }
                            if policy.get("unified_read_ref")
                            else {}
                        ),
                    }
                    for item in found.get("matches") or []
                ],
                incomplete=find_incomplete,
            )

        if action in {"open", "read"}:
            previous = prior[-1]["_host_state"]
            prior_read_units = list(previous.get("read_units") or [])
            if policy["continuable_reading"]:
                state = _base_continuable_state(
                    prior,
                    phase="open",
                    budget=budget,
                    model_input_bytes=model_input_bytes,
                )
                _record_read_request(
                    state,
                    action=action,
                    keyword="",
                    refs=refs,
                    cursor_ref=cursor_ref,
                )
                binding_id = str(previous.get("authorization_binding_id") or "")
                cursor_match = [
                    item for item in previous.get("browse_cursors") or []
                    if isinstance(item, dict)
                    and str(item.get("cursor_ref") or "") == cursor_ref
                ]
                open_match = [
                    item for item in previous.get("open_descriptors") or []
                    if isinstance(item, dict)
                    and str(item.get("open_ref") or "") == cursor_ref
                ]
                if policy.get("unified_read_ref") and len(cursor_match) + len(open_match) != 1:
                    raise AgentControlledExcerptToolError(
                        "agent_controlled_read_ref_not_issued", status_code=409
                    )
                selected_descriptor = (
                    cursor_match[0]
                    if cursor_match
                    else open_match[0]
                    if open_match
                    else None
                )
                if (
                    isinstance(selected_descriptor, dict)
                    and selected_descriptor.get("_already_read_unit_ref")
                ):
                    raise AgentControlledExcerptToolError(
                        "agent_controlled_read_ref_already_delivered",
                        status_code=409,
                        details={
                            "path": "read_ref",
                            "received": cursor_ref,
                            "already_read_unit_ref": str(
                                selected_descriptor["_already_read_unit_ref"]
                            ),
                        },
                    )
                selected_context = (
                    selected_descriptor.get("_document_context")
                    if isinstance(selected_descriptor, dict)
                    and isinstance(selected_descriptor.get("_document_context"), dict)
                    else context
                )
                if cursor_ref and (not policy.get("unified_read_ref") or cursor_match):
                    if policy.get("anchored_reading") and (selected_descriptor.get("_host_identity") or {}).get("schema_version") == ANCHOR_CURSOR_VERSION:
                        opened = browse_anchor_window(conn, context=selected_context, authorization_context=auth,
                            descriptor=selected_descriptor, selected_cursor_ref=cursor_ref,
                            authorization_binding_id=binding_id, budget=budget,
                            supported_source_types=_supported_source_types(policy, selected_context))
                    else:
                        opened = browse_bound_units(
                            conn, context=selected_context, authorization_context=auth,
                            cursor_descriptors=list(previous.get("browse_cursors") or []),
                            selected_cursor_ref=cursor_ref, authorization_binding_id=binding_id,
                            budget=budget, supported_source_types=_supported_source_types(policy, selected_context),
                        )
                    state["used_cursor_refs"] = [
                        *state["used_cursor_refs"], cursor_ref
                    ]
                    next_cursor = opened.get("next_cursor")
                    if isinstance(next_cursor, dict):
                        if policy.get("anchored_reading") and opened.get("complete_units"):
                            last = opened["complete_units"][-1]
                            next_cursor.setdefault("read_kind", "next_window")
                            next_cursor.setdefault("page_no", last["page_no"])
                            next_cursor.setdefault("locator", last["paragraph_id"])
                        next_cursor["_document_context"] = selected_context
                        state["browse_cursors"] = _append_unique(
                            state["browse_cursors"], [next_cursor], key="cursor_ref"
                        )
                    previous_cursor = opened.get("previous_cursor")
                    if policy.get("anchored_reading") and isinstance(previous_cursor, dict):
                        previous_cursor["_document_context"] = selected_context
                        state["browse_cursors"] = _append_unique(state["browse_cursors"], [previous_cursor], key="cursor_ref")
                else:
                    selected_refs = [cursor_ref] if policy.get("unified_read_ref") else refs
                    opened = open_bound_units(
                        conn,
                        context=selected_context,
                        authorization_context=auth,
                        descriptors=list(previous.get("open_descriptors") or []),
                        selected_open_refs=selected_refs,
                        budget=budget,
                        issued_authorization_session_id=binding_id,
                        authorization_binding_id=binding_id,
                        supported_source_types=_supported_source_types(policy, selected_context),
                    )
                    state["opened_open_refs"] = [
                        *state["opened_open_refs"], *selected_refs
                    ]
            else:
                opened = open_bound_units(
                    conn,
                    context=context,
                    authorization_context=auth,
                    descriptors=list(previous.get("find_matches") or []),
                    selected_open_refs=refs,
                    budget=budget,
                    issued_authorization_session_id=str(previous.get("issuer_binding_id") or ""),
                    supported_source_types=_supported_source_types(policy, context),
                )
            units = list(opened.get("complete_units") or [])
            if policy["continuable_reading"]:
                if opened.get("open_kind") in {"anchor_window", "before_window", "after_window", "sequential_window"}:
                    pages = sorted({unit.get("page_no") for unit in units
                                    if isinstance(unit, dict) and type(unit.get("page_no")) is int})
                    state["read_window_pages"] = [*state.get("read_window_pages", []), pages]
                previously_delivered = {
                    _delivered_unit_identity(item): str(item.get("candidate_id") or "")
                    for item in state.get("read_units") or []
                    if isinstance(item, dict) and str(item.get("candidate_id") or "")
                }
                for unit in units:
                    unit["candidate_id"] = (
                        previously_delivered.get(_delivered_unit_identity(unit))
                        or _issue_ref(invocation, unit)
                    )
            if policy["continuable_reading"]:
                prior_refs = {
                    str(item.get("candidate_id") or "")
                    for item in state["read_units"]
                    if isinstance(item, dict)
                }
                state["read_units"] = _append_unique(
                    state["read_units"], units, key="candidate_id"
                )
                state["candidate_count"] += sum(
                    1 for unit in units
                    if str(unit.get("candidate_id") or "") not in prior_refs
                )
                state["reading_budget"] = {
                    "consumed_bytes": budget.consumed_bytes,
                    "action_count": budget.action_count,
                }
                allowed_actions = sorted(
                    _state_actions("open", state, policy)
                )
                next_cursor_value = opened.get("next_cursor")
                public_next_cursor = (
                    _public_read_descriptor(next_cursor_value, policy)
                    if isinstance(next_cursor_value, dict)
                    else None
                )
            else:
                state = {
                    "phase": "open",
                    "issued_units": units,
                    "find_matches": [],
                    "candidate_count": int(previous.get("candidate_count") or 0),
                    "reading_budget": {
                        "consumed_bytes": budget.consumed_bytes,
                        "action_count": budget.action_count,
                    },
                    "model_input_bytes": model_input_bytes,
                }
                allowed_actions = ["select", "stop"]
                public_next_cursor = None
            read_incomplete = {
                "truncated": str(opened.get("status") or "") == "window_truncated",
                "has_more": bool(opened.get("has_more")),
                "blocked_unit_type": opened.get("blocked_unit_type"),
                "absence_inference_allowed": False,
            }
            read_public: dict[str, Any] = {}
            if policy.get("anchored_reading"):
                read_public["window"] = {key: opened.get(key) for key in (
                    "open_kind", "anchor_delivered", "has_more_before", "has_more_after", "blocked_directions")}
                if isinstance(opened.get("previous_cursor"), dict):
                    read_public["previous_cursor"] = _public_read_descriptor(opened["previous_cursor"], policy)
            if policy.get("evidence_gap_required"):
                read_public["requested_evidence_gap"] = evidence_gap
            if policy.get("workset_progress_v1"):
                read_public["workset_progress"] = _workset_progress(
                    before=prior_read_units,
                    after=list(state.get("read_units") or units),
                    current_units=units,
                    navigation=([opened["next_cursor"]] if isinstance(opened.get("next_cursor"), dict) else []),
                    known_limits=read_incomplete,
                )
                if (read_public["workset_progress"]["new_complete_unit_refs"] and state.get("comparison_find_progress")
                        and int(state.get("comparison_find_no_progress_count") or 0) < 2):
                    state["comparison_find_no_progress_count"] = 0
                if policy.get("delivery_obligation") and read_public["workset_progress"]["new_complete_unit_refs"]:
                    state["query_no_progress_count"] = 0
            return _budgeted_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                phase=("read" if policy.get("unified_read_ref") else "open"),
                status=str(opened.get("status") or "opened"),
                allowed_actions=allowed_actions,
                host_state=state,
                **read_public,
                units=_public_units(units, policy),
                next_cursor=public_next_cursor,
                incomplete=read_incomplete,
            )

        if action in {"explain", "revise"}:
            previous = prior[-1]["_host_state"]
            read_units = list(previous.get("read_units") or [])
            table_result = None
            if action == "explain" and "table_filter" in model_args:
                from app.services.document_table_result_service import read_table, initial_segments
                selection = model_args["table_filter"]
                seeds = [u for u in read_units if u.get("candidate_id") == selection["unit_ref"]]
                if len(seeds) != 1 or previous.get("reading_closed_for_input_budget"):
                    raise DocumentSourceReadingError("table_result_seed_unavailable")
                seed = seeds[0]
                selected_context = contexts_by_doc.get(seed["doc_id"])
                if selected_context is None:
                    raise DocumentSourceReadingError("table_result_scope_invalid")
                table_result, table_units = read_table(conn, invocation=invocation,
                    context=selected_context, auth=auth, seed=seed, selection=selection,
                    budget=budget, binding_id=str(previous.get("authorization_binding_id") or ""))
                issued = {_delivered_unit_identity(u): u["candidate_id"] for u in read_units}
                for unit in table_units:
                    unit["candidate_id"] = issued.get(_delivered_unit_identity(unit)) or _issue_ref(invocation, unit)
                explanation_segments = initial_segments(table_result, table_units)
                read_units = _append_unique(read_units, table_units, key="candidate_id")
                previous = {**previous, "read_units": read_units,
                    "reading_budget": {"action_count":budget.action_count,"consumed_bytes":budget.consumed_bytes}}
                table_result = {k:v for k,v in table_result.items() if k != "chunks"}
                table_result["row_refs"] = [{"row_id":u["structural_ref"]["row_id"],"unit_ref":u["candidate_id"]} for u in table_units]
            revision_index = int(previous.get("revision_index") or 0) + 1 if action == "revise" else 0
            if action == "revise" and policy.get("full_candidate_revision"):
                rejected = previous.get("rejected_explanation")
                if (
                    not isinstance(rejected, dict)
                    or str(model_args.get("base_candidate_hash") or "") != rejected.get("candidate_hash")
                ):
                    raise AgentControlledExcerptToolError("agent_controlled_revision_invalid")
            if action == "revise" and policy.get("structured_revision"):
                explanation_segments = _apply_structured_revision(
                    base_candidate_hash=str(model_args.get("base_candidate_hash") or ""),
                    revisions=segment_revisions,
                    rejected_candidate=previous.get("rejected_explanation"),
                    rejected_review=previous.get("rejected_review"),
                )
            is_delta_revision = action == "revise" and policy.get("candidate_delta_revision") and "segment_updates" in model_args
            try:
                if is_delta_revision:
                    explanation_segments = apply_explanation_segment_updates(
                        base_candidate_hash=model_args["base_candidate_hash"],
                        rejected_candidate=previous.get("rejected_explanation"),
                        updates=model_args["segment_updates"],
                    )
                candidate = build_explanation_candidate(
                    question=question,
                    segments=explanation_segments,
                    read_units=read_units,
                    classify_unissued_refs=bool(policy.get("candidate_ref_protocol")),
                    source_coverage=source_coverage(previous, delivery_requirement=context.get("delivery_requirement")) if policy.get("delivery_obligation") else None,
                )
                if action == "revise" and policy.get("full_candidate_revision") and candidate["candidate_hash"] == previous["rejected_explanation"]["candidate_hash"]:
                    raise AgentControlledExcerptToolError(
                        "agent_controlled_revision_invalid", details={"reason": "unchanged_candidate", "candidate_hash": candidate["candidate_hash"]}
                    )
                reviewer_context = (
                    build_isolated_review_context(
                        context=context,
                        question=question,
                        candidate=candidate,
                        read_units=read_units,
                        revision_index=revision_index,
                        include_read_workset=bool(policy.get("review_workset_v2")),
                        include_execution_contract=bool(policy.get("review_execution_v1")),
                        tool_contract_version=str(policy["tool_contract_version"]),
                        conversation_record=_frozen_conversation_record(invocation, policy),
                        source_coverage=source_coverage(previous, delivery_requirement=context.get("delivery_requirement")) if policy.get("delivery_obligation") else None,
                        table_selection_context=(table_result or previous.get("table_result")) if context.get("table_routing_policy") == "controlled-single-table-routing/v1" else None,
                    )
                    if policy.get("isolated_reviewer_context")
                    else None
                )
                if reviewer_context is not None and reviewer_context["tool_contract_version"] == "default-agent-controlled-excerpt-tool/v22":
                    # Freeze the transport for this candidate/revision chain.
                    # Revalidation below uses this receipt, not a mutable flag.
                    json_enabled = previous.get("json_review_enabled") if action == "revise" else None
                    if json_enabled is None:
                        json_enabled = bool(get_settings().default_agent_json_review_enabled)
                    if json_enabled:
                        reviewer_context = with_json_review(
                            reviewer_context,
                            format_retry=action != "revise" or json_review_format_retry_enabled(
                                previous.get("rejected_review_context"),
                            ),
                        )
                    elif action != "revise" or uses_native_notice_review_prompt(previous.get("rejected_review_context")):
                        reviewer_context = with_native_notice_review_prompt(reviewer_context)
            except CandidateUnissuedReferenceError as exc:
                raise AgentControlledExcerptToolError(
                    "agent_controlled_candidate_ref_not_issued",
                    details={"invalid_refs": exc.invalid_refs},
                ) from exc
            except AgentControlledExcerptToolError:
                # This is also a ValueError: retain the actionable Host details.
                raise
            except ValueError as exc:
                if is_delta_revision and str(exc) == "limited_explanation_candidate_invalid":
                    raise AgentControlledExcerptToolError(
                        "agent_controlled_revision_invalid", details={"path": "segment_updates"}
                    ) from exc
                raise AgentControlledExcerptToolError(str(exc)) from exc
            state = _base_continuable_state(
                prior,
                phase=action,
                budget=budget,
                model_input_bytes=model_input_bytes,
            )
            if table_result is not None:
                state["read_units"] = read_units
                state["candidate_count"] = len(read_units)
                state["table_result"] = table_result
                if route.get("status") == "pending":
                    state["table_route"] = {**route, "status": "executed", "selection": dict(model_args["table_filter"])}
            state["pending_explanation"] = candidate
            state["pending_review_context"] = reviewer_context
            state["json_review_enabled"] = isinstance(reviewer_context, dict) and "json_review" in reviewer_context
            state["rejected_explanation"] = None
            state["rejected_review"] = None
            state["rejected_review_diagnostic"] = None
            state.pop("citation_binding_revision_pending", None)
            state.pop("rejected_review_context", None)
            state.pop("rejected_review_response", None)
            state.pop("rejected_host_check", None)
            state.pop("rejected_review_issues", None)
            state["rejected_workset_hash"] = ""
            state["revision_index"] = revision_index
            return _budgeted_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                phase=action,
                status="candidate_frozen_for_review",
                allowed_actions=["review", "stop"],
                host_state=state,
                candidate=candidate,
                **({"table_result": table_result, "units": _public_units(read_units, policy)} if table_result is not None else {}),
                **(
                    {"reviewer_context": reviewer_context}
                    if reviewer_context is not None
                    else {
                        "review_contract": {
                            "candidate_hash": candidate["candidate_hash"],
                            "required_segment_ids": [
                                segment["segment_id"] for segment in candidate["segments"]
                            ],
                            "allowed_verdicts": [
                                "supported", "unsupported", "conflict", "unknown"
                            ],
                            "publication_requires": (
                                "coverage=complete and every segment verdict=supported"
                            ),
                        }
                    }
                ),
            )

        if action == "review":
            previous = prior[-1]["_host_state"]
            candidate = previous.get("pending_explanation")
            if not isinstance(candidate, dict):
                raise AgentControlledExcerptToolError(
                    "limited_explanation_candidate_missing"
                )
            by_ref = {
                str(item.get("candidate_id") or ""): item
                for item in previous.get("read_units") or []
                if isinstance(item, dict) and str(item.get("candidate_id") or "")
            }
            cited_refs = list(candidate.get("cited_unit_refs") or [])
            if any(ref not in by_ref for ref in cited_refs):
                raise AgentControlledExcerptToolError(
                    "limited_explanation_source_not_read"
                )
            all_read_units = [by_ref[ref] for ref in by_ref]
            verified_all = _revalidate_scoped_candidates(
                conn,
                context=context,
                authorization_context=auth,
                selected_candidates=all_read_units,
            )
            verified_by_ref = {
                str(item.get("candidate_id") or ""): item for item in verified_all
            }
            verified = [verified_by_ref[ref] for ref in cited_refs]
            pending_review_context = previous.get("pending_review_context")
            if policy.get("review_workset_v2"):
                rebuilt_review_context = build_isolated_review_context(
                    context=context,
                    question=question,
                    candidate=candidate,
                    read_units=verified_all,
                    revision_index=int(previous.get("revision_index") or 0),
                    include_read_workset=True,
                    include_execution_contract=bool(policy.get("review_execution_v1")),
                    tool_contract_version=str(policy["tool_contract_version"]),
                    conversation_record=_frozen_conversation_record(invocation, policy),
                    source_coverage=source_coverage(previous, delivery_requirement=context.get("delivery_requirement")) if policy.get("delivery_obligation") else None,
                    table_selection_context=previous.get("table_result") if context.get("table_routing_policy") == "controlled-single-table-routing/v1" else None,
                    # Rebuild the Host-issued shape, including pre-shape v16
                    # receipts. Model action fields never choose this flag.
                    segment_bound_refs=(
                        isinstance(pending_review_context, dict)
                        and isinstance(pending_review_context.get("review_contract"), dict)
                        and pending_review_context["review_contract"].get("tool_shape_version") in {
                            "segment-bound-review-tool/v1", "host-bound-uniform-review-tool/v2",
                            "host-bound-review-decisions/v2",
                            "host-bound-review-decisions/v3",
                        }
                    ),
                )
                if isinstance(pending_review_context, dict) and "json_review" in pending_review_context:
                    rebuilt_review_context = with_json_review(
                        rebuilt_review_context, format_retry=json_review_format_retry_enabled(pending_review_context),
                    )
                elif uses_native_notice_review_prompt(pending_review_context):
                    rebuilt_review_context = with_native_notice_review_prompt(rebuilt_review_context)
                if (
                    not isinstance(pending_review_context, dict)
                    or pending_review_context != rebuilt_review_context
                ):
                    raise AgentControlledExcerptToolError(
                        "limited_explanation_review_context_drift", status_code=409
                    )
            trace = _reading_trace(
                prior, budget, model_input_bytes=model_input_bytes, policy=policy
            )
            trace["actions"].extend(
                [
                    {
                        "action": (
                            "revise" if int(previous.get("revision_index") or 0) else "explain"
                        ),
                        "status": "candidate_frozen",
                    },
                    {
                        "action": "review",
                        "status": str(
                            review.get("support_assessment")
                            or review.get("coverage")
                            or "unknown"
                        ),
                    },
                ]
            )
            checked_review: dict[str, Any] | None = None
            try:
                if (
                    (policy.get("structured_revision") or policy.get("full_candidate_revision"))
                    and isinstance(pending_review_context, dict)
                ):
                    checked_review = validate_isolated_review_response(
                        pending_review_context, review
                    )
                if (checked_review is not None and checked_review.get("answer_support") == "none"
                        and not policy.get("review_failure_diagnostics")
                        and not ((checked_review.get("host_status_binding") or checked_review.get("host_notice")) and review_allows_publication(checked_review))):
                    # A valid unanswered review must not publish unrelated text.
                    return _fixed_terminal(
                        context=context, phase="stop",
                        publication_status=STATUS_NO_QUALIFIED_EXCERPT,
                        failure_kind="model_stopped", prior=prior, budget=budget,
                        policy=policy, model_input_bytes=model_input_bytes,
                    )
                if (checked_review is not None
                        and review_publication_outcome(checked_review) == "published_with_notice"
                        and policy.get("single_revision")
                        and int(previous.get("revision_index") or 0) == 0):
                    raise ValueError("limited_explanation_partial_revision_required")
                publication_result = build_limited_explanation_result(
                    context=context,
                    candidate=candidate,
                    review=review,
                    selected_candidates=verified,
                    candidate_count=int(previous.get("candidate_count") or len(verified)),
                    reading_trace=trace,
                    diagnostics=(diagnostic_feedback or {}).get("issues", []),
                    review_context=(
                        dict(pending_review_context)
                        if policy.get("review_workset_v2")
                        and isinstance(pending_review_context, dict)
                        else None
                    ),
                )
            except ValueError as exc:
                semantic_rejection = (
                    checked_review is not None
                    and review_publication_outcome(checked_review) != "verified"
                )
                # v19 may return workset-wide refs in its uniform tool schema,
                # but supported refs remain segment-bound. Return that precise
                # protocol defect to the existing full-candidate revision loop;
                # do not turn it into a semantic verdict or repair citations.
                citation_binding_rejection = (
                    policy.get("complete_evidence_model_view")
                    and policy.get("full_candidate_revision")
                    and isinstance(exc, ReviewUnboundSegmentRefsError)
                )
                source_choice_rejection = isinstance(exc, SourceChoiceRelationError)
                # Content revision and the first citation-binding defect are
                # different failures. A semantic revision must not consume the
                # only chance to correct a subsequently discovered binding.
                # Prior durable diagnostics prevent a second binding recovery;
                # the existing total tool/model budget still gates Revise.
                first_binding_after_revision = (
                    policy.get("completion_loop")
                    and citation_binding_rejection
                    and int(previous.get("revision_index") or 0) == 1
                    and not any(
                        ((item.get("_host_state") or {}).get("rejected_review_diagnostic") or {}).get("kind")
                        == "supported_refs_not_bound_to_segment"
                        for item in prior
                    )
                )
                if (
                    policy.get("single_revision")
                    and (int(previous.get("revision_index") or 0) == 0 or first_binding_after_revision)
                    and (
                        not (policy.get("structured_revision") or policy.get("full_candidate_revision"))
                        or semantic_rejection
                        or citation_binding_rejection
                        or source_choice_rejection
                    )
                ):
                    state = _base_continuable_state(
                        prior,
                        phase="review_rejected",
                        budget=budget,
                        model_input_bytes=model_input_bytes,
                    )
                    state["pending_explanation"] = None
                    state["pending_review_context"] = None
                    state["json_review_enabled"] = "json_review" in (pending_review_context or {})
                    state["rejected_review_context"] = pending_review_context
                    state["rejected_review_response"] = review
                    state["rejected_explanation"] = dict(candidate)
                    state["rejected_review"] = (
                        dict(checked_review) if checked_review is not None else None
                    )
                    state["rejected_review_diagnostic"] = (
                        dict(exc.diagnostic) if citation_binding_rejection else None
                    )
                    if source_choice_rejection:
                        state["rejected_host_check"] = dict(exc.diagnostic)
                    if policy.get("review_failure_diagnostics"):
                        state["rejected_review_issues"] = diagnostic_feedback
                    state["rejected_workset_hash"] = str(
                        _workset_progress(
                            before=[], after=verified_all
                        )["workset_hash"]
                    )
                    state["revision_index"] = int(previous.get("revision_index") or 0)
                    if first_binding_after_revision:
                        state["citation_binding_revision_pending"] = True
                    state["last_review_failure"] = str(exc)
                    revision_guidance = None
                    if checked_review is not None:
                        revision_guidance = {
                            "schema_version": "document-source-segment-revision-guidance/v1",
                            "base_candidate_hash": candidate["candidate_hash"],
                            "workset_hash": state["rejected_workset_hash"],
                            "support_assessment": checked_review.get("support_assessment"),
                            "task_completeness": checked_review.get("task_completeness"),
                            "applicability_boundary": checked_review.get("applicability_boundary"),
                            "segments": [
                                {
                                    "segment_id": row.get("segment_id"),
                                    "verdict": row.get("verdict"),
                                    "diagnostic_evidence_refs": list(
                                        row.get("evidence_unit_refs") or []
                                    ),
                                    "required_action": (
                                        "preserve"
                                        if row.get("verdict") == "supported"
                                        else "replace_or_delete"
                                    ),
                                }
                                for row in checked_review.get("segment_reviews") or []
                                if isinstance(row, dict)
                            ],
                            "full_candidate_re_review_required": True,
                            **({"section_attribution_issues": checked_review["section_attribution_issues"]}
                               if checked_review.get("section_attribution_issues") else {}),
                        }
                    return _budgeted_result(
                        conn,
                        invocation=invocation,
                        context=context,
                        prior=prior,
                        budget=budget,
                        policy=policy,
                        phase="review_rejected",
                        status="candidate_rejected_revision_available",
                        allowed_actions=["revise", "stop"],
                        host_state=state,
                        review_failure=str(exc),
                        **(
                            {"revision_guidance": revision_guidance}
                            if revision_guidance is not None else {}
                        ),
                    )
                return _fixed_terminal(
                    context=context,
                    phase="review",
                    publication_status=(STATUS_REVIEW_INCOMPLETE
                        if policy.get("review_failure_diagnostics") and not semantic_rejection
                        else STATUS_NO_QUALIFIED_EXCERPT),
                    failure_kind=str(exc),
                    prior=prior,
                    budget=budget,
                    policy=policy,
                    model_input_bytes=model_input_bytes,
                )
            state = {
                **(_base_continuable_state(prior, phase="completed", budget=budget, model_input_bytes=model_input_bytes)
                   if policy.get("delivery_obligation") else {}),
                "phase": "review",
                "candidate_hash": candidate["candidate_hash"],
                "selected_refs": cited_refs,
                "candidate_count": int(previous.get("candidate_count") or len(verified)),
                "reading_budget": {
                    "consumed_bytes": budget.consumed_bytes,
                    "action_count": budget.action_count,
                },
                "model_input_bytes": model_input_bytes,
                "publication_hash": publication_result["publication"]["publication_hash"],
            }
            return _terminal(
                phase="review",
                publication_result=publication_result,
                host_state=state,
                contract_version=str(policy["tool_contract_version"]),
            )

        if action == "stop":
            return _fixed_terminal(
                context=context,
                phase="stop",
                publication_status=STATUS_NO_QUALIFIED_EXCERPT,
                failure_kind="model_stopped",
                prior=prior,
                budget=budget,
                policy=policy,
            )

        previous = prior[-1]["_host_state"]
        selectable = (
            previous.get("read_units")
            if policy["continuable_reading"]
            else previous.get("issued_units")
        )
        by_ref = {
            str(item.get("candidate_id") or ""): item
            for item in selectable or []
            if isinstance(item, dict)
        }
        if any(ref not in by_ref for ref in refs):
            raise AgentControlledExcerptToolError("agent_controlled_unit_ref_not_issued")
        chosen = [by_ref[ref] for ref in refs]
        verified = _revalidate_scoped_candidates(
            conn,
            context=context,
            authorization_context=auth,
            selected_candidates=chosen,
        )
        trace = _reading_trace(
            prior, budget, model_input_bytes=model_input_bytes, policy=policy
        )
        trace["actions"].append({"action": "select", "status": "published"})
        publication_result = build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=verified,
            candidate_count=int(previous.get("candidate_count") or len(verified)),
            reading_trace=trace,
        )
        state = {
            **(_base_continuable_state(prior, phase="completed", budget=budget, model_input_bytes=model_input_bytes)
               if policy.get("delivery_obligation") else {}),
            "phase": "select",
            "selected_refs": refs,
            "candidate_count": int(previous.get("candidate_count") or len(verified)),
            "reading_budget": {
                "consumed_bytes": budget.consumed_bytes,
                "action_count": budget.action_count,
            },
            "model_input_bytes": model_input_bytes,
            "publication_hash": publication_result["publication"]["publication_hash"],
        }
        return _terminal(
            phase="select",
            publication_result=publication_result,
            host_state=state,
            contract_version=str(policy["tool_contract_version"]),
        )
    except AgentControlledExcerptToolError as exc:
        failure = exc.code
        if failure.startswith("agent_controlled_input_measurement_"):
            raise
        if (
            policy.get("recoverable_protocol_errors")
            and (failure in {
                "agent_controlled_repeated_read_request",
                "agent_controlled_read_ref_already_delivered",
                "agent_controlled_revision_invalid",
            } or (policy.get("candidate_ref_protocol") and failure == "agent_controlled_candidate_ref_not_issued"))
        ):
            return _recoverable_protocol_result(
                conn,
                invocation=invocation,
                context=context,
                prior=prior,
                budget=budget,
                policy=policy,
                failure_kind=failure,
                model_input_bytes=(
                    model_input_bytes if "model_input_bytes" in locals() else 0
                ),
                failure_details=exc.details,
            )
    except RetrievalDeadlineExceeded as exc:
        from app.services.source_read_lifecycle_service import read_complete
        read_complete()  # Only this cooperative, fully unwound read has known consumption.
        diagnostics = invocation.setdefault("_host_query_diagnostics", {})
        if "validation_started" in locals() and "unit_validation_elapsed_ms" not in diagnostics:
            diagnostics["unit_validation_elapsed_ms"] = round((time.monotonic() - validation_started) * 1000, 1)
        if "availability_started" in locals():
            diagnostics["availability_elapsed_ms"] = round((time.monotonic() - availability_started) * 1000, 1)
        diagnostics.update(deadline_stage=exc.stage, retrieval_status="failed",
                           limitations=["retrieval_deadline_exceeded"])
        return _fixed_terminal(context=context, phase=action,
            publication_status=STATUS_RETRIEVAL_FAILED, failure_kind="retrieval_deadline_exceeded",
            prior=prior, budget=budget, policy=policy, retrieval_failure_details=diagnostics)
    except DocumentSourceReadingError as exc:
        failure = exc.code
    except Exception as exc:  # fail closed without exposing exception text
        failure = type(exc).__name__
    return _fixed_terminal(
        context=context,
        phase=action,
        publication_status=(
            STATUS_BUDGET_EXHAUSTED
            if "budget" in failure
            else "answer_construction_failed" if failure.startswith(("limited_explanation_candidate", "limited_explanation_host_notice", "limited_explanation_json", "agent_controlled_candidate"))
            else STATUS_SOURCE_INVALID
        ),
        failure_kind=failure,
        prior=prior,
        budget=budget,
        policy=policy,
        model_input_bytes=(model_input_bytes if "model_input_bytes" in locals() else None),
        model_input_budget_exhausted="budget" in failure,
    )


def _excerpt_adoption_identity(publication: Any) -> str | None:
    """Only identical full excerpt publications can reuse an earlier adoption.

    Invocation-issued refs and derived render hashes differ after a new Query.
    Preserve every other field (including source scope, full text, order and
    composite table context); this is not semantic answer deduplication.
    """
    if not isinstance(publication, dict) or publication.get("status") != STATUS_PUBLISHED:
        return None
    if publication.get("mode") != "controlled_full_unit_excerpt":
        return None
    excerpts, sources = publication.get("excerpts"), publication.get("sources")
    if not excerpts or not sources or len(excerpts) != len(sources):
        return None
    return canonical_sha256({
        "schema_version": publication.get("schema_version"),
        "template_version": publication.get("template_version"),
        "document": publication.get("document"),
        "excerpts": [{key: value for key, value in item.items() if key not in {"unit_ref", "source_ref"}}
                     for item in excerpts],
        "sources": [{key: value for key, value in item.items() if key != "source_ref"} for item in sources],
    })


def _execute_with_measurement_failure(conn: Any, invocation: dict[str, Any]) -> dict[str, Any]:
    from app.services.source_read_lifecycle_service import CURRENT, carrier
    token = CURRENT.set(carrier(invocation))
    receipt_conn = conn
    try:
        if invocation.get("deadline_at") is not None:
            from app.services.document_retrieval_gateway import _DeadlineBudget, _deadline_connection
            remaining = _measurement_remaining_seconds(invocation)
            # Two seconds cover input measurement, receipt transaction and transport.
            work_deadline = time.monotonic() + max(0.0, remaining - 2.0)
            source_budget = _DeadlineBudget(work_deadline, stage="source_read")
            invocation["_host_source_deadline_budget"] = source_budget
            conn = _deadline_connection(conn, source_budget)
            invocation["_host_source_work_deadline"] = work_deadline
        return _execute_controlled_excerpt_tool(conn, invocation)
    except RetrievalDeadlineExceeded as exc:
        invocation.setdefault("_host_query_diagnostics", {}).update(
            deadline_stage=exc.stage, retrieval_status="failed", limitations=["retrieval_deadline_exceeded"])
        from app.services.source_read_lifecycle_service import read_complete
        read_complete()  # No background work remains; all consumption is synchronously accounted.
        result = controlled_execution_failure_result(receipt_conn, invocation, "retrieval_deadline_exceeded")
        return result or {"ok": False, "status": "failed", "error": "retrieval_deadline_exceeded"}
    except AgentControlledExcerptToolError as exc:
        if not exc.code.startswith("agent_controlled_input_measurement_"):
            raise
        # The executor records a failed/noncommitted receipt and uses its
        # existing execution-failure terminal. Never masquerade as exhaustion.
        return {"ok": False, "status": "failed", "error": exc.code,
                "_host_input_measurement_error": dict(exc.details)}
    finally:
        CURRENT.reset(token)


def execute_controlled_excerpt_tool(conn: Any, invocation: dict[str, Any]) -> dict[str, Any]:
    """Execute the dedicated contract or one local ordinary-Chat QFO task."""

    if not _is_composable_qfo(invocation):
        return _execute_with_measurement_failure(conn, invocation)
    if str((invocation.get("args_json") or {}).get("action") or "") == "completion_review":
        return _execute_composable_completion_review(conn, invocation)
    frozen = dict(invocation.get("frozen_target_json") or {})
    if not isinstance(frozen.get("composable_qfo_contract"), dict):
        return {
            "contract_version": "default-agent-composable-qfo/v1",
            "ok": True,
            "status": "scope_unavailable",
            "phase": "query",
            "terminal": False,
            "local_completion": True,
            "local_completion_reason": "authorized_scope_unavailable",
            "allowed_actions": ["query"],
        }
    result = _execute_with_measurement_failure(conn, invocation)
    if result.get("terminal") is not True:
        return result
    _, _, policy = _contract(invocation)
    if policy.get("delivery_obligation"):
        state = dict(result["_host_state"])
        state["request_scope"] = list(invocation.get("_host_request_scope") or state.get("request_scope") or [])
        state["local_task_start_index"] = int(invocation.get("_host_task_start_index") or state.get("local_task_start_index") or 0)
        result["_host_state"] = state
        result["_host_state_hash"] = canonical_sha256(state)
    if policy.get("delivery_obligation") and (result.get("publication_result") or {}).get("publication", {}).get("status") == STATUS_PUBLISHED:
        state = dict(result["_host_state"])
        state["parent_model_round"] = int(invocation["host_current_round"])
        result["_host_state"] = state
        result["_host_state_hash"] = canonical_sha256(state)
    localized = _localize_terminal(result, policy)
    if isinstance(localized.get("publication_result"), dict):
        from app.services.chat_content_work_context_service import (
            _current_evidence_result_ref,
            _current_evidence_rows,
        )

        _frozen, completed = _current_evidence_rows(conn, parent_run_id=str(invocation.get("run_id") or ""))
        identity = _excerpt_adoption_identity(localized["publication_result"].get("publication"))
        for index, row in enumerate(completed):
            earlier = (row["result_json"].get("publication_result") or {}).get("publication")
            state = localized.get("_host_state") or {}
            earlier_state = row["result_json"].get("_host_state") or {}
            same_closed_task = bool(policy.get("delivery_obligation")
                and localized.get("qfo_closed_for_parent_turn")
                and state.get("request_scope")
                and all(state.get(key) == earlier_state.get(key) for key in ("request_scope", "local_task_start_index")))
            if (identity is not None and identity == _excerpt_adoption_identity(earlier)) or same_closed_task:
                # Current Select already reauthorized and re-read the full
                # source. Reuse the earlier receipt; never edit its publication
                # or manufacture a second body in finalizer/SSE/history.
                localized.pop("publication_result")
                localized["status"] = "already_adopted"
                localized["evidence_result_ref"] = _current_evidence_result_ref(index)
                localized["reused_publication_hash"] = earlier["publication_hash"]
                localized["completion_instruction"] = (
                    "The authoritative result of this task is already adopted in this parent turn. "
                    "Reuse evidence_result_ref; do not Query/Select them again to publish a duplicate. "
                    "Finish the parent task if nothing else is requested."
                )
                return _measure_completed_continuation(conn, invocation, localized, policy)
        localized["evidence_result_ref"] = _current_evidence_result_ref(len(completed))
    return _measure_completed_continuation(conn, invocation, localized, policy)


def _measure_completed_continuation(conn: Any, invocation: dict[str, Any], result: dict[str, Any],
                                    policy: dict[str, Any]) -> dict[str, Any]:
    from app.services.agent_composable_parent_boundary_service import attach, enabled
    if enabled(invocation):
        result = attach(conn, invocation, result)
        if result.get("terminal"):
            return result
        # A parent boundary is not another reading action. Reusing the local
        # action filter here would mistake a closed task for exhausted parent
        # capacity. Measure the same projected parent request Node dispatches.
        projection = _terminal_input_projection(conn, invocation, policy)
        measured = _measure_next_input(invocation, normalize_public_tool_result_control(result), projection)
        state = {**result["_host_state"], "parent_boundary_input_measurement": measured}
        result = {**result, "_host_state": state, "_host_state_hash": canonical_sha256(state)}
        if measured["input_bytes"] > int(invocation["frozen_target_json"]["composable_parent_runtime_contract"]["max_single_model_input_bytes"]):
            from app.services.agent_composable_parent_boundary_service import _terminal
            return _terminal(result, unfinished=True)
        return result
    result = _measure_current_task_continuation(conn, invocation, result, policy)
    if policy.get("delivery_obligation") and result.get("local_completion"):
        from app.services.agent_composable_delivery_service import remaining_request_parts
        frozen = invocation.get("frozen_target_json") or {}
        request = str(frozen.get("execution_request") or frozen.get("current_user_message") or "")
        prior = _prior_results(conn, invocation, policy, all_tasks=True)
        scopes = [(r.get("_host_state") or {}).get("request_scope") or [0, len(request)] for r in [*prior, result]]
        parts = remaining_request_parts(request, scopes)
        # These are separate from this task's allowed_actions: they never
        # authorize re-opening an exhausted or rejected part. The executor
        # binds and validates the exact disjoint span before granting a task.
        current_round = int(invocation["host_current_round"])
        if parts and _expected_actions([], policy, current_round=current_round,
                                       delivery_mode=_delivery_mode(invocation, policy)):
            result = {**result, "next_request_parts": parts, "next_task_actions": ["query"] +
                      (["explain"] if (result.get("_host_state") or {}).get("read_units") else [])}
    return result


def _measure_current_task_continuation(conn: Any, invocation: dict[str, Any], result: dict[str, Any],
                                      policy: dict[str, Any]) -> dict[str, Any]:
    if not policy.get("delivery_obligation") or result.get("qfo_closed_for_parent_turn"):
        return result
    _, context, _ = _contract(invocation)
    state = dict(result["_host_state"])
    public = {key: value for key, value in result.items() if not key.startswith("_host_")
              and key not in {"contract_version", "ok", "status", "phase", "allowed_actions", "terminal"}}
    measured = _budgeted_result(
        conn, invocation=invocation, context=context, prior=[result],
        budget=_reading_budget([result], policy), policy=policy, phase="completed",
        status=result["status"], allowed_actions=[], host_state=state, **public,
    )
    if measured.get("terminal"):
        # Exhausting continuation capacity cannot replace an already verified
        # publication with a failure body, nor end ordinary parent/Skill work.
        result = {**result, "allowed_actions": [], "continuation_unavailable": {
            "failure_kind": (measured.get("publication_result") or {}).get("retrieval_meta", {}).get("failure_kind"),
            **measured.get("retrieval_budget_diagnostics", {}),
        }}
        return result
    return measured


def _localize_terminal(result: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    localized = dict(result)
    localized["terminal"] = False
    localized["local_completion"] = True
    localized["local_completion_reason"] = str(
        localized.pop("terminal_reason", "default_agent_controlled_excerpt_v1")
    )
    is_loop = bool(policy.get("completion_loop"))
    publication = (localized.get("publication_result") or {}).get("publication") or {}
    closed = is_loop and publication.get("status") != STATUS_PUBLISHED
    if closed:
        state = dict(localized.get("_host_state") or {})
        state["qfo_closed_for_parent_turn"] = True
        localized["_host_state"] = state
        localized["_host_state_hash"] = canonical_sha256(state)
        localized["qfo_closed_for_parent_turn"] = True
        localized["completion_instruction"] = (
            "This local evidence task did not publish a qualified answer. "
            + ("This request part is closed. Only next_request_parts, if issued, may start a new local task. "
               if policy.get("delivery_obligation") else "QFO is closed for this parent turn; do not restart Query. ") +
            "Only independently requested ordinary Chat or Skill work may continue; tool availability "
            "does not authorize directory, Web or Skill searches for this closed evidence goal. "
            "The failure/Stop does not prove the requested fact absent from the source."
        )
    if policy.get("delivery_obligation") and not closed:
        state = dict(localized.get("_host_state") or {})
        for key in ("pending_explanation", "pending_review_context", "rejected_explanation", "rejected_review",
                    "rejected_review_diagnostic", "rejected_host_check", "citation_binding_revision_pending"):
            state.pop(key, None)
        state["phase"] = "completed"
        state["revision_index"] = 0
        localized["_host_state"] = state
        localized["_host_state_hash"] = canonical_sha256(state)
        localized["allowed_actions"] = sorted(_allowed_actions_for_state("completed", state, policy))
        localized["units"] = _public_units(list(state.get("read_units") or []), policy)
        localized["completion_instruction"] = (
            "This result completes only the supported source work, not every parent task. "
            "Reuse delivered complete units for remaining explanations. Query, Find and Read within this task "
            "retain its counters, workset and no-progress state. A separate task can start only with request_part (or query_text) "
            "equal to a disjoint complete clause written in the original user request; rephrasing never grants a fresh budget. "
            "If nothing useful remains, finish; ordinary writing and Skill work remain available."
        )
    else:
        localized["allowed_actions"] = [] if closed else ["query"]
    return localized
