"""Fail-closed pre-commit assistant finalization for ``default_agent_v1``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import uuid
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.core.config import get_settings
from app.services.agent_runtime_contracts import (
    AgentRuntimeContractError,
    canonical_domain_hash,
    canonical_sha256,
    validate_contract,
)
from app.services.deep_agent_tool_runtime_service import project_default_agent_kb_v2_terminal
from app.services.grounded_extraction.chat_projection import (
    grounded_fact_sets_from_run_result,
    project_grounded_fact_sets_to_chat_answer,
)
from app.services.knowledge_source_projection_service import (
    STATUS_NOT_USED,
    HostReceiptRegistry,
    SCOPE_SYSTEM_KB,
    project_knowledge_grounding,
)
from app.services.tool_runtime.kb_citation_audit import (
    KB_CITATION_UNVERIFIED_WARNING,
    audit_kb_citations,
    project_audited_kb_citations,
)
from app.services.tool_runtime.orchestration_tools import is_capability_selection_control
from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, NO_MATCH_TEXT, discovery_only


KB_EVIDENCE_BINDING_FAILED_CODE = "kb_evidence_binding_failed"
KB_EVIDENCE_BINDING_FAILED_TEXT = (
    "⚠️ 本轮知识库来源无法唯一绑定，当前不能提供可核验的回答。\n"
    "请选择具体文档后重新提问，或直接查看相关原文。"
)
KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE = "kb_current_run_evidence_required"
KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT = (
    "本轮未形成可核验的知识库证据，系统未发布基于历史内容生成的医学结论。"
    "请重新检索或查看原文。"
)
COMPOSABLE_ANSWER_EXECUTION_FAILED = "agent_composable_answer_execution_failed"
_COMPOSABLE_ANSWER_FAILURE_CODES = frozenset({
    KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
    KB_EVIDENCE_BINDING_FAILED_CODE,
    "limited_explanation_review_decisions_invalid",
    "agent_controlled_revision_no_progress",
    "agent_controlled_candidate_ref_no_progress",
    "agent_controlled_protocol_retry_budget_exhausted",
    "agent_controlled_read_ref_not_issued",
    "agent_controlled_reading_no_progress",
    "agent_controlled_reading_no_progress_after_delivery",
    "agent_controlled_repeated_query_no_progress",
    "publication_commit_validation_failed",
    "commit_source_revalidation_failed",
    "retrieval_deadline_exceeded",
    "agent_tool_deadline_expired",
    "agent_tool_deadline_expired_after_dispatch",
    "agent_controlled_terminal_input_budget_exhausted",
    "agent_controlled_completion_chain_budget_exhausted",
    "agent_controlled_parent_completion_reserve_exhausted",
})


@dataclass(frozen=True)
class _GenericFinalizationResult:
    final_text: str
    knowledge_grounding: dict[str, Any] | None
    error_code: str | None = None


class AgentAssistantFinalizationError(ValueError):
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
        "schema_version": "agent-runtime.v1", "receipt_id": str(row["receipt_id"]),
        "request_id": str(row["request_id"]), "request_hash": str(row["request_hash"]),
        "run_id": str(row["run_id"]), "attempt_id": str(row["attempt_id"]),
        "finalization_kind": str(row["finalization_kind"]),
        "final_text": str(row["final_text"]), "final_text_hash": str(row["final_text_hash"]),
        "artifact_projection_json": dict(row.get("artifact_projection_json") or {}),
        "evidence_refs": list(row.get("evidence_refs") or []),
        "tool_receipt_refs": list(row.get("tool_receipt_refs") or []),
        "model_receipt_refs": list(row.get("model_receipt_refs") or []),
        "created_at": _iso(row["created_at"]),
    }
    validate_contract("assistant-finalization-receipt.schema.json", payload)
    return payload


def _block(conn, run_id: str, now: datetime | None) -> None:
    fetch_one(
        conn,
        """UPDATE agent_host_runs SET state='lifecycle_blocked',state_version=state_version+1,
                  updated_at=%s,last_heartbeat_at=%s
             WHERE runtime_run_id=%s AND state <> 'terminal' RETURNING runtime_run_id""",
        (_utc(now), _utc(now), run_id),
    )


def _fatal(conn, run_id: str, code: str, now: datetime | None) -> None:
    _block(conn, run_id, now)
    raise AgentAssistantFinalizationError(code, status_code=409)


def _tool_rows(
    conn,
    run_id: str,
    attempt_id: str,
    *,
    causal_order: bool = False,
) -> list[dict[str, Any]]:
    if causal_order:
        from app.services.agent_tool_causal_order_service import (
            causally_ordered_tool_rows,
        )

        return causally_ordered_tool_rows(
            conn, run_id=run_id, attempt_id=attempt_id
        )
    return fetch_all(
        conn,
        """SELECT invocation.invocation_id,invocation.run_id,invocation.attempt_id,
                  invocation.tool_name,invocation.args_hash,
                  invocation.created_at AS invocation_created_at,job.state AS job_state,
                  receipt.receipt_id,receipt.status,receipt.effect_committed,
                  receipt.termination_eligible,
                  receipt.result_json,receipt.business_refs,receipt.evidence_refs,
                  receipt.artifact_refs
             FROM domain_tool_invocations invocation
        LEFT JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
        LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
            WHERE invocation.run_id=%s AND invocation.attempt_id=%s
            ORDER BY invocation.created_at,invocation.tool_batch_id,invocation.tool_batch_index,
                     invocation.invocation_id""",
        (run_id, attempt_id),
    )


def _requires_causal_tool_order(host: dict[str, Any]) -> bool:
    frozen = host.get("frozen_target_json")
    contract = None
    if isinstance(frozen, dict):
        contract = frozen.get("controlled_publication_contract")
        if not isinstance(contract, dict):
            contract = frozen.get("composable_qfo_contract")
    if not isinstance(contract, dict):
        return False
    from app.services.agent_controlled_excerpt_contract_service import (
        controlled_contract_policy,
    )

    try:
        return bool(
            controlled_contract_policy(contract.get("contract_version")).get(
                "causal_receipt_order"
            )
        )
    except ValueError:
        return False


def _model_refs(conn, run_id: str) -> tuple[list[str], bool]:
    rows = fetch_all(
        conn,
        """SELECT audit_call_id,status_code,error_kind FROM llm_call_audit
            WHERE source_kind='agent_runtime_run' AND source_id=%s AND run_id=%s
              AND task_name='default_agent_turn_v1'
            ORDER BY created_at,audit_call_id""",
        (run_id, run_id),
    )
    latest = rows[-1] if rows else None
    healthy = bool(
        latest
        and latest.get("error_kind") in {None, ""}
        and latest.get("status_code") is not None
        and 200 <= int(latest["status_code"]) < 300
    )
    return [str(row["audit_call_id"]) for row in rows], healthy


def get_default_agent_finalization_context(
    conn,
    *,
    run_id: str,
    attempt_id: str,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    """Return only authoritative IDs needed by the Node host boundary.

    The endpoint deliberately does not expose receipt payloads.  Node uses the
    ordered identifiers to build a request, while the finalizer re-enumerates
    and validates the same durable rows under its own transaction.
    """

    if not allow_default_agent:
        raise AgentAssistantFinalizationError("agent_default_finalizer_disabled", status_code=403)
    host = fetch_one(
        conn,
        """SELECT host.*,run.state AS run_state,session.state AS session_state,
                  session.runtime_profile,session.resource_kind
             FROM agent_host_runs host
             JOIN agent_run_bindings run ON run.run_id=host.runtime_run_id
             JOIN agent_session_bindings session ON session.session_id=run.session_id
            WHERE host.runtime_run_id=%s""",
        (run_id,),
    )
    if host is None or str(host.get("attempt_id") or "") != attempt_id:
        raise AgentAssistantFinalizationError("agent_finalizer_host_binding_invalid", status_code=409)
    if (
        host.get("runtime_profile") != "default_agent_v1"
        or host.get("resource_kind") != "chat_session"
        or host.get("run_state") != "active"
        or host.get("session_state") != "active"
        or host.get("state") not in {"active", "finalizing"}
    ):
        raise AgentAssistantFinalizationError("agent_finalizer_host_state_invalid", status_code=409)
    try:
        rows = _tool_rows(
            conn,
            run_id,
            attempt_id,
            causal_order=_requires_causal_tool_order(host),
        )
    except ValueError as exc:
        raise AgentAssistantFinalizationError(str(exc), status_code=409) from exc
    model_refs, models_healthy = _model_refs(conn, run_id)
    finalizers = fetch_all(
        conn,
        """SELECT * FROM assistant_finalization_receipts
            WHERE run_id=%s AND attempt_id=%s ORDER BY created_at,receipt_id""",
        (run_id, attempt_id),
    )
    if len(finalizers) > 1:
        raise AgentAssistantFinalizationError("agent_finalizer_receipt_not_unique", status_code=409)
    return {
        "schema_version": "agent-runtime.v1",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "host_state": str(host["state"]),
        "current_round": int(host["current_round"]),
        "tool_receipt_refs": [str(row["receipt_id"]) for row in rows if row.get("receipt_id")],
        "tools_terminal": all(row.get("receipt_id") is not None for row in rows),
        "model_receipt_refs": model_refs,
        "models_healthy": models_healthy,
        "finalization_receipt": _payload(finalizers[0]) if finalizers else None,
    }


def _host_registry(rows: list[dict[str, Any]], run_id: str) -> tuple[HostReceiptRegistry, list[dict[str, Any]]]:
    registry = HostReceiptRegistry(request_id=f"finalizer:{run_id}", scope=SCOPE_SYSTEM_KB, run_id=run_id)
    events: list[dict[str, Any]] = []
    for row in rows:
        result = dict(row.get("result_json") or {})
        private = result.get("_host_finalizer")
        if not isinstance(private, dict):
            continue
        for receipt in private.get("source_receipts") or []:
            if not isinstance(receipt, dict):
                raise AgentAssistantFinalizationError("agent_finalizer_source_receipt_invalid", status_code=409)
            registry.restore_public(receipt)
        for event in private.get("kb_search_audit") or []:
            if isinstance(event, dict):
                events.append(dict(event))
    return registry, events


def _has_current_run_usable_kb_evidence(
    rows: list[dict[str, Any]],
    *,
    run_id: str,
    attempt_id: str,
) -> bool:
    """Prove that this attempt served at least one restorable KB source.

    An invocation row alone is not evidence.  The proof stays row-local so a
    failed search cannot borrow audit data or a source receipt from another tool
    invocation (or another run) in the aggregate finalizer registry.
    """

    for row in rows:
        if (
            str(row.get("run_id") or "") != run_id
            or str(row.get("attempt_id") or "") != attempt_id
            or not str(row.get("invocation_id") or "")
            or str(row.get("tool_name") or "") != "search_skill_kb"
            or not str(row.get("receipt_id") or "")
            or str(row.get("job_state") or "") != "terminal"
            or str(row.get("status") or "") != "succeeded"
            or not bool(row.get("effect_committed"))
        ):
            continue

        result = row.get("result_json")
        if not isinstance(result, dict):
            continue
        private = result.get("_host_finalizer")
        if not isinstance(private, dict):
            continue
        events = private.get("kb_search_audit")
        receipt_payloads = private.get("source_receipts")
        if not isinstance(events, list) or not isinstance(receipt_payloads, list):
            continue

        visible_sources: set[tuple[str, int | None]] = set()
        audit_valid = bool(events)
        for event in events:
            if not isinstance(event, dict) or event.get("status") != "success":
                audit_valid = False
                break
            results = event.get("results")
            if not isinstance(results, list) or not results:
                audit_valid = False
                break
            for item in results:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("doc_title") or "").strip()
                if not title:
                    continue
                page_no = item.get("page_no")
                try:
                    normalized_page = None if page_no is None else int(page_no)
                except (TypeError, ValueError):
                    continue
                visible_sources.add((title, normalized_page))
        if not audit_valid or not visible_sources or not receipt_payloads:
            continue

        row_registry = HostReceiptRegistry(
            request_id=f"finalizer-evidence:{row['invocation_id']}",
            scope=SCOPE_SYSTEM_KB,
            run_id=run_id,
        )
        try:
            for payload in receipt_payloads:
                if not isinstance(payload, dict):
                    raise ValueError("source_receipt_not_object")
                row_registry.restore_public(payload)
        except (TypeError, ValueError):
            continue
        if any(
            receipt.origin_run_id == run_id
            and (receipt.document_name.strip(), receipt.page_no) in visible_sources
            for receipt in row_registry.receipts
        ):
            return True
    return False


def has_kb_projection_rejection(grounding: Any) -> bool:
    """Return true only for the host projection's non-empty rejection list."""
    trace = getattr(grounding, "trace", None)
    rejected = trace.get("rejected_citations") if isinstance(trace, dict) else None
    return isinstance(rejected, list) and bool(rejected)


def _finalize_generic_candidate(
    candidate: str,
    *,
    registry: HostReceiptRegistry,
    kb_events: list[dict[str, Any]],
    current_run_kb_evidence_available: bool | None = None,
) -> _GenericFinalizationResult:
    """Apply existing generic policies, then fail closed on receipt rejection."""

    audit = audit_kb_citations(candidate, kb_events, registry=registry)
    from app.services.tool_runtime.kb_evidence_policy import (
        enforce_dosage_evidence_policy,
    )

    final_text = enforce_dosage_evidence_policy(audit.new_text, kb_events)
    grounding = project_audited_kb_citations(audit, registry, kb_events)
    stripped_unverified_citation = (
        KB_CITATION_UNVERIFIED_WARNING in audit.warnings
        or bool(
            (audit.trace_step or {}).get("stripped")
            if isinstance(audit.trace_step, dict)
            else False
        )
    )
    cited_kb_source = bool(
        (audit.trace_step or {}).get("cited")
        if isinstance(audit.trace_step, dict)
        else False
    )
    if (
        current_run_kb_evidence_available is not None
        and not bool(current_run_kb_evidence_available)
        and (stripped_unverified_citation or cited_kb_source)
    ):
        return _GenericFinalizationResult(
            final_text=KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT,
            knowledge_grounding=None,
            error_code=KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
        )
    if grounding is None:
        has_current_access = (
            bool(kb_events)
            if current_run_kb_evidence_available is None
            else bool(current_run_kb_evidence_available)
        )
        if not has_current_access and stripped_unverified_citation:
            return _GenericFinalizationResult(
                final_text=KB_CURRENT_RUN_EVIDENCE_REQUIRED_TEXT,
                knowledge_grounding=None,
                error_code=KB_CURRENT_RUN_EVIDENCE_REQUIRED_CODE,
            )
        return _GenericFinalizationResult(final_text=final_text, knowledge_grounding=None)
    if not has_kb_projection_rejection(grounding):
        return _GenericFinalizationResult(
            final_text=final_text,
            knowledge_grounding=grounding.knowledge_grounding,
        )

    # Generic prose has no claim-to-source mapping. One rejected receipt makes
    # every sentence unsafe to retain, including sentences backed by otherwise
    # accepted receipts. Re-project with zero adoption so no partial source can
    # appear as used. If the frozen helper cannot produce that exact safe state,
    # omit the public projection instead of inventing a new shape.
    public_grounding = project_knowledge_grounding(registry)
    if (
        public_grounding.get("status") != STATUS_NOT_USED
        or public_grounding.get("sources") != []
    ):
        public_grounding = None
    return _GenericFinalizationResult(
        final_text=KB_EVIDENCE_BINDING_FAILED_TEXT,
        knowledge_grounding=public_grounding,
        error_code=KB_EVIDENCE_BINDING_FAILED_CODE,
    )


def render_composable_response_text(
    *,
    ordinary_text: str,
    publications: list[dict[str, Any]],
    failed_local_qfo_count: int = 0,
) -> str:
    """Render the one persisted mixed-response object from audited parts."""

    parts: list[str] = []
    if ordinary_text.strip():
        parts.extend(["## 其他任务结果", ordinary_text.strip()])
    if publications:
        parts.extend([
            "## 资料结果",
            "\n\n".join(str(publication["body_markdown"]) for publication in publications),
        ])
        if failed_local_qfo_count:
            parts.extend([
                "## 未完成的资料任务",
                f"⚠️ 另有 {failed_local_qfo_count} 项资料阅读未形成经核验、可发布的答案。",
            ])
    elif failed_local_qfo_count or not ordinary_text.strip():
        parts.extend([
            "## 资料结果",
            "⚠️ 本轮所查资料未形成足以支持该问题的经核验答案；这不表示资料库证明该结论不存在。",
        ])
    return "\n\n".join(parts)


def _candidate_leaks_publication_material(
    candidate: str,
    publications: list[dict[str, Any]],
) -> bool:
    """Reject copied Host identity/source material from the ordinary channel."""

    for publication in publications:
        for source in publication.get("sources") or []:
            if not isinstance(source, dict):
                continue
            for key in (
                "source_ref", "document_title", "document_name", "locator",
                "content_hash", "projection_id", "parse_run_id",
            ):
                value = str(source.get(key) or "").strip()
                if value and value in candidate:
                    return True
                if key in {"document_title", "document_name"} and "." in value:
                    visible_stem = value.rsplit(".", 1)[0].strip()
                    if len(visible_stem) >= 4 and visible_stem in candidate:
                        return True
        for excerpt in publication.get("excerpts") or []:
            if not isinstance(excerpt, dict):
                continue
            for key in ("source_ref", "unit_ref", "locator", "content_hash"):
                value = str(excerpt.get(key) or "").strip()
                if value and value in candidate:
                    return True
            excerpt_text = str(excerpt.get("text") or "").strip()
            if excerpt_text and excerpt_text in candidate:
                return True
    if "evidence_result_" in candidate:
        return True
    return False


def _compose_composable_final_text(
    *,
    candidate_text: str,
    publications: list[dict[str, Any]],
    registry: HostReceiptRegistry,
    kb_events: list[dict[str, Any]],
    candidate_preflight_approved: bool = False,
    capability_status: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Compose ordinary output beside immutable Host publications.

    The candidate never becomes a source publication and is subjected to the
    ordinary citation audit.  Reviewed medical/source-dependent prose must
    already be represented by a publication; the ordinary-Agent prompt keeps
    the candidate to independent non-source work or a short status.
    """

    # A selection is Host control, not a model-authored factual answer. Never
    # exempt the model candidate: replace it with the verified fixed status.
    selection_required = bool(
        capability_status and capability_status.get("kind") in {"selection_required", "selection_unresolved", "selection_no_match"}
    )
    candidate = "" if selection_required else candidate_text.strip()
    ordinary: dict[str, Any] | None = None
    if (
        candidate
        and candidate_preflight_approved
        and not _candidate_leaks_publication_material(candidate, publications)
    ):
        audited = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=kb_events,
            current_run_kb_evidence_available=False,
        )
        ordinary_text = audited.final_text.strip()
        # A rejected parent candidate is never useful beside an already
        # committed evidence publication: rendering its generic warning would
        # contradict the successful local result.  This is driven by the
        # existing citation audit verdict, not by words in the candidate.
        if ordinary_text and not (publications and audited.error_code is not None):
            ordinary = {
                "kind": "ordinary_candidate",
                "text": ordinary_text,
                "text_sha256": hashlib.sha256(ordinary_text.encode("utf-8")).hexdigest(),
                "citation_audit_error_code": audited.error_code,
            }
    if capability_status:
        status_text = str(capability_status["text"])
        ordinary_text = "\n\n".join(
            text for text in [str((ordinary or {}).get("text") or ""), status_text] if text
        )
        ordinary = {
            "kind": "ordinary_candidate",
            "text": ordinary_text,
            "text_sha256": hashlib.sha256(ordinary_text.encode("utf-8")).hexdigest(),
            "citation_audit_error_code": (ordinary or {}).get("citation_audit_error_code"),
        }
    return render_composable_response_text(
        ordinary_text=str((ordinary or {}).get("text") or ""),
        publications=publications,
    ), ordinary


def _composable_answer_error(
    guarded_results: list[dict[str, Any]],
    *,
    ordinary: dict[str, Any] | None,
    capability_status: dict[str, Any] | None,
    failed_local_count: int,
) -> str | None:
    from app.services.agent_composable_delivery_service import publication_outcome

    audit_error = (ordinary or {}).get("citation_audit_error_code")
    if capability_status or ((ordinary or {}).get("text") and not audit_error):
        return None
    # Use the result after both publication guards, even when they replaced
    # it. Successful delivery or a required clarification takes precedence.
    causes = {COMPOSABLE_ANSWER_EXECUTION_FAILED} if failed_local_count else set()
    if audit_error in _COMPOSABLE_ANSWER_FAILURE_CODES:
        causes.add(audit_error)
    for guarded in guarded_results:
        publication = guarded["publication"]
        status = publication.get("status")
        outcome = publication_outcome(publication)
        if outcome in {"answered", "partial", "excerpt_only", "needs_clarification"} or (
            status == "published" and (publication.get("segments") or publication.get("excerpts"))
        ):
            return None
        reason = (guarded.get("retrieval_meta") or {}).get("failure_kind")
        if reason in _COMPOSABLE_ANSWER_FAILURE_CODES:
            causes.add(reason)
        elif status in {"budget_exhausted", "completion_budget_exhausted"} or outcome == "execution_failed":
            causes.add(COMPOSABLE_ANSWER_EXECUTION_FAILED)
    if len(causes) > 1:
        return COMPOSABLE_ANSWER_EXECUTION_FAILED
    return next(iter(causes), None)


def capability_status_for_finalization(
    conn,
    *,
    rows: list[dict[str, Any]],
    run_id: str,
    attempt_id: str,
    capability_executed: bool,
    native_path_user_selected: bool = False,
) -> dict[str, Any] | None:
    """Derive display-only control/outcome from this attempt's durable effects.

    This grants no trust to tool output prose, candidate prose, or medical
    claims. A failed child is local work status, never a parent failure.
    """
    if any(
        row.get("run_id") != run_id or row.get("attempt_id") != attempt_id
        or not row.get("receipt_id")
        for row in rows
    ):
        return None
    controls = [
        row for row in rows
        if (row.get("result_json") or {}).get("control") == "request_user_selection"
    ]
    if len(controls) == 1 and not capability_executed:
        child = fetch_one(
            conn,
            """SELECT EXISTS(SELECT 1 FROM general_runs
                 WHERE COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_run_id'=%s
               ) AS child_exists""",
            (run_id,),
        )
        row = controls[0]
        if is_capability_selection_control(
            tool_name=str(row.get("tool_name") or ""),
            receipt_status=str(row.get("status") or ""),
            effect_committed=row.get("effect_committed") is True,
            termination_eligible=row.get("termination_eligible") is True,
            result=dict(row.get("result_json") or {}),
            business_refs=row.get("business_refs"),
            artifact_refs=row.get("artifact_refs"),
            capability_executed=capability_executed,
            child_run_exists=bool((child or {}).get("child_exists", True)),
        ):
            if (row['result_json'].get('selection') or {}).get('reason') == 'no_match':
                return {'kind': 'selection_no_match', 'text': NO_MATCH_TEXT}
            return {"kind": "selection_required", "text": "请选择一个能力继续。"}
    # Pi argument rejection happens before Python dispatch and produces no
    # selection receipt. A durable discovery must not become a source-QA task
    # merely because enhanced QA is enabled for this chat.
    discovery = next((row for row in reversed(rows) if row.get("tool_name") == "list_skills"), None)
    if discovery and not capability_executed and not native_path_user_selected and not any(row.get("tool_name") == "run_skill" for row in rows):
        result = discovery.get("result_json") or {}
        candidates = result.get("skills") if isinstance(result.get("skills"), list) else []
        verified_candidates = [
            candidate for candidate in candidates
            if isinstance(candidate, dict) and candidate.get("skill_id") and candidate.get("resolved_version_id")
        ] if discovery.get("status") == "succeeded" and discovery.get("effect_committed") is True and result.get("ok") is True else []
        incomplete = result.get("truncated") is True or result.get("ok") is not True
        if verified_candidates or incomplete:
            text = "本轮能力选用尚未完成，尚未执行能力。"
            if verified_candidates:
                text += "请选择要使用的能力后重新发起请求：\n\n" + "\n".join(
                    f"- {str(candidate.get('skill_name') or candidate.get('name') or candidate['skill_id'])}（{candidate['skill_id']}）"
                    for candidate in verified_candidates
                )
            else:
                text += "能力发现结果不完整，暂无可确认的候选，请重新发起能力发现。"
            return {"kind": "selection_unresolved", "text": text}
    # Group by the actual child target so a successful retry resolves only its
    # own earlier failures, not an unrelated capability's failure.
    targets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("tool_name") != "run_skill":
            continue
        child = fetch_one(
            conn,
            """SELECT run_id,skill_id,skill_version_id,status FROM general_runs
                WHERE COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_run_id'=%s
                  AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_invocation_id'=%s""",
            (run_id, str(row["invocation_id"])),
        )
        if child and (
            (child.get("status") == "failed" and row.get("status") == "failed")
            or (child.get("status") == "success" and row.get("status") == "succeeded")
        ):
            key = (str(child["skill_id"]), str(child["skill_version_id"]))
            targets.setdefault(key, []).append(child)
    failed = [
        child for children in targets.values() if children[-1]["status"] == "failed"
        for child in children if child["status"] == "failed"
    ]
    succeeded = [children[-1] for children in targets.values() if children[-1]["status"] == "success"]
    if not failed and not succeeded:
        return None
    if succeeded:
        return {
            "kind": "capability_partial_success" if failed else "capability_succeeded",
            "text": (
                f"能力执行已完成（{len(succeeded)} 项）。"
                + (f"另有能力执行未完成（失败 {len(failed)} 次）。" if failed else "")
                + "执行状态不代表内容已通过医学证据审核。可以继续在当前对话中处理其他任务。"
            ),
            "successful_child_run_ids": [str(child["run_id"]) for child in succeeded],
            "failed_child_run_ids": [str(child["run_id"]) for child in failed],
        }
    return {
        "kind": "capability_failed",
        "text": f"能力执行未完成（失败 {len(failed)} 次），未获得通过校验的交付结果。可以继续在当前对话中处理其他任务。",
        "failed_child_run_ids": [str(child["run_id"]) for child in failed],
    }


def _collect_token_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "evidence_token_id" and isinstance(item, str) and item:
                found.add(item)
            else:
                found.update(_collect_token_ids(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_collect_token_ids(item))
    return found


def _artifact_projection(
    conn,
    *,
    rows: list[dict[str, Any]],
    chat_session_id: str,
    run_id: str,
    capability_executed: bool,
) -> dict[str, Any]:
    projection: dict[str, Any] = {}
    metas: list[dict[str, Any]] = []
    seen_artifacts: set[str] = set()
    all_fact_sets: list[dict[str, Any]] = []
    seen_fact_sets: set[str] = set()
    for row in rows:
        result = dict(row.get("result_json") or {})
        receipt_artifact_refs = {str(item) for item in row.get("artifact_refs") or []}
        for raw in result.get("artifact_metas") or []:
            if not isinstance(raw, dict):
                continue
            artifact_id = str(raw.get("artifact_id") or "")
            durable = fetch_one(
                conn,
                "SELECT * FROM session_artifacts WHERE artifact_id=%s AND session_id=%s",
                (artifact_id, chat_session_id),
            )
            if not artifact_id or artifact_id not in receipt_artifact_refs or durable is None:
                raise AgentAssistantFinalizationError("agent_finalizer_artifact_ref_invalid", status_code=409)
            if artifact_id in seen_artifacts:
                continue
            seen_artifacts.add(artifact_id)
            metas.append({
                "artifact_id": artifact_id, "title": str(durable.get("title") or ""),
                "content_type": str(durable.get("content_type") or "code"),
                "current_version": int(durable.get("current_version") or 1),
                "editable": bool(durable.get("editable")),
                "source_type": str(durable.get("source_type") or "ai_generated"),
            })
        if str(row.get("tool_name") or "") != "run_skill" or str(row.get("status") or "") != "succeeded":
            continue
        child = fetch_one(
            conn,
            """SELECT EXISTS(
                     SELECT 1 FROM general_runs
                      WHERE COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_run_id'=%s
                        AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_invocation_id'=%s
                   ) AS child_exists""",
            (run_id, str(row["invocation_id"])),
        )
        if is_capability_selection_control(
            tool_name="run_skill",
            receipt_status=str(row.get("status") or ""),
            effect_committed=row.get("effect_committed") is True,
            termination_eligible=row.get("termination_eligible") is True,
            result=result,
            business_refs=row.get("business_refs"),
            artifact_refs=row.get("artifact_refs"),
            capability_executed=capability_executed,
            child_run_exists=bool((child or {}).get("child_exists")),
        ):
            continue
        validate_contract("run-skill-result.schema.json", result)
        facts = result.get("grounded_fact_sets")
        if result.get("grounded_fact_sets_complete") is not True or canonical_sha256(facts) != result.get(
            "grounded_fact_sets_hash"
        ):
            raise AgentAssistantFinalizationError("agent_finalizer_grounded_facts_incomplete", status_code=409)
        child = fetch_one(
            conn,
            """SELECT run_id,status FROM general_runs
                WHERE run_id=%s
                  AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_run_id'=%s
                  AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_invocation_id'=%s""",
            (result.get("child_run_id"), run_id, str(row["invocation_id"])),
        )
        if child is None or str(child.get("status") or "") != "success":
            raise AgentAssistantFinalizationError("agent_finalizer_child_run_invalid", status_code=409)
        for fact_set in grounded_fact_sets_from_run_result({"grounded_fact_sets": facts}):
            identity = canonical_sha256(fact_set)
            if identity not in seen_fact_sets:
                seen_fact_sets.add(identity)
                all_fact_sets.append(fact_set)
    if metas:
        projection["artifact_metas"] = metas
    grounded = project_grounded_fact_sets_to_chat_answer(all_fact_sets)
    if grounded is not None:
        projection["document_grounded_answer"] = grounded
    return projection


def finalize_default_agent_assistant(
    conn,
    *,
    run_id: str,
    body: dict[str, Any],
    now: datetime | None = None,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    if not allow_default_agent:
        raise AgentAssistantFinalizationError("agent_default_finalizer_disabled", status_code=403)
    validate_contract("assistant-finalization-request.schema.json", body)
    if canonical_domain_hash("assistant_finalization_request_hash", body) != body["request_hash"]:
        raise AgentAssistantFinalizationError("agent_finalization_request_hash_mismatch")
    if hashlib.sha256(str(body["candidate_text"]).encode("utf-8")).hexdigest() != body["candidate_text_hash"]:
        raise AgentAssistantFinalizationError("agent_finalization_candidate_hash_mismatch")
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,73026)) AS locked",
        (f"agent-runtime-v1:finalizer:{run_id}:{body['attempt_id']}",),
    )
    existing = fetch_one(
        conn,
        """SELECT * FROM assistant_finalization_receipts
            WHERE run_id=%s AND attempt_id=%s FOR UPDATE""",
        (run_id, body["attempt_id"]),
    )
    if existing is not None:
        if (
            str(existing["request_id"]) != str(body["request_id"])
            or str(existing["request_hash"]) != str(body["request_hash"])
        ):
            raise AgentAssistantFinalizationError("agent_finalization_request_conflict", status_code=409)
        return _payload(existing)
    host = fetch_one(
        conn,
        """SELECT host.*,session.resource_id AS chat_session_id,session.runtime_profile,
                  session.subject_user_id AS bound_subject_user_id,
                  run.state AS run_state,session.state AS session_state
             FROM agent_host_runs host
             JOIN agent_run_bindings run ON run.run_id=host.runtime_run_id
             JOIN agent_session_bindings session ON session.session_id=run.session_id
            WHERE host.runtime_run_id=%s FOR UPDATE OF host""",
        (run_id,),
    )
    if host is None or str(host.get("attempt_id")) != str(body["attempt_id"]):
        raise AgentAssistantFinalizationError("agent_finalizer_host_binding_invalid", status_code=409)
    if (
        host.get("runtime_profile") != "default_agent_v1" or host.get("run_state") != "active"
        or host.get("session_state") != "active" or host.get("state") not in {"active", "finalizing"}
    ):
        raise AgentAssistantFinalizationError("agent_finalizer_host_state_invalid", status_code=409)
    try:
        rows = _tool_rows(
            conn,
            run_id,
            str(body["attempt_id"]),
            causal_order=_requires_causal_tool_order(host),
        )
    except ValueError as exc:
        _fatal(conn, run_id, str(exc), now)
    if any(row.get("receipt_id") is None for row in rows):
        if any(row.get("job_state") == "suspended_manual" for row in rows):
            _fatal(conn, run_id, "agent_finalizer_tool_suspended_manual", now)
        raise AgentAssistantFinalizationError("agent_finalizer_tools_pending", status_code=409)
    authoritative_tool_refs = [str(row["receipt_id"]) for row in rows]
    if list(body["tool_receipt_refs"]) != authoritative_tool_refs:
        _fatal(conn, run_id, "agent_finalizer_tool_receipt_set_mismatch", now)
    # A failed measurement is an execution failure, not evidence that the
    # document lacks an answer. Even an approved completion review cannot turn
    # its fixed retrieval-failed publication into a qualified success.
    for row in rows:
        result = row.get("result_json")
        if row.get("tool_name") != "document_source_quote" or not isinstance(result, dict):
            continue
        error = str(result.get("error") or "")
        if error.startswith("agent_controlled_input_measurement_"):
            _fatal(conn, run_id, error, now)
    authoritative_model_refs, models_healthy = _model_refs(conn, run_id)
    if list(body["model_receipt_refs"]) != authoritative_model_refs or not authoritative_model_refs or not models_healthy:
        _fatal(conn, run_id, "agent_finalizer_model_receipt_set_invalid", now)
    try:
        registry, kb_events = _host_registry(rows, run_id)
    except (TypeError, ValueError):
        _fatal(conn, run_id, "agent_finalizer_source_receipt_invalid", now)
    frozen_target = dict(host.get("frozen_target_json") or {})
    controlled_contract = frozen_target.get("controlled_publication_contract")
    composable_qfo_contract = frozen_target.get("composable_qfo_contract")
    composable_qfo_rows = [
        row for row in rows
        if str(row.get("tool_name") or "") == "document_source_quote"
        and isinstance(row.get("result_json"), dict)
    ]
    # An incomplete check is a technical failure, not a qualified unavailable
    # answer. Never manufacture a successful CompletionReceipt for its copy.
    if any(
        (row["result_json"].get("publication_result") or {}).get("publication", {}).get("status") == "review_incomplete"
        and row["result_json"].get("contract_version") == "default-agent-controlled-excerpt-tool/v23"
        for row in composable_qfo_rows
    ):
        _fatal(conn, run_id, "agent_review_incomplete", now)
    controlled_terminal = [
        row for row in rows
        if str((row.get("result_json") or {}).get("terminal_reason") or "")
        == "default_agent_controlled_excerpt_v1"
    ]
    kb_terminal = [
        row for row in rows
        if str((row.get("result_json") or {}).get("terminal_reason") or "") == "default_agent_kb_v2"
    ]
    if len(kb_terminal) > 1:
        _fatal(conn, run_id, "agent_finalizer_kb_v2_not_unique", now)
    if len(controlled_terminal) > 1:
        _fatal(conn, run_id, "agent_finalizer_controlled_excerpt_not_unique", now)
    try:
        artifact_projection = _artifact_projection(
            conn, rows=rows, chat_session_id=str(host["chat_session_id"]), run_id=run_id,
            capability_executed=bool(
                (host.get("capability_state_json") or {}).get("capability_executed")
            ),
        )
    except AgentAssistantFinalizationError as exc:
        _fatal(conn, run_id, exc.code, now)
    except AgentRuntimeContractError:
        _fatal(conn, run_id, "agent_finalizer_grounded_facts_contract_invalid", now)
    evidence_refs = sorted({str(ref) for row in rows for ref in row.get("evidence_refs") or []})
    from app.services.document_visual_qa_service import revalidate_bound_visual_tool_answer
    try:
        visual_answer = revalidate_bound_visual_tool_answer(
            conn, frozen=frozen_target, session_id=str(host["chat_session_id"]),
            user_id=str(host.get("bound_subject_user_id") or ""), rows=rows,
        )
    except ValueError as exc:
        _fatal(conn, run_id, str(exc), now)
    if discovery_only(frozen_target):
        if any(row.get('tool_name') not in DISCOVERY_TOOLS for row in rows):
            _fatal(conn, run_id, 'material_prepare_tool_forbidden', now)
        status = capability_status_for_finalization(conn, rows=rows, run_id=run_id,
            attempt_id=str(body['attempt_id']), capability_executed=False)
        # Model prose cannot turn a material preparation into native execution,
        # even if the model stops before discovery/selection has completed.
        status = status or {'kind': 'selection_unresolved',
                           'text': '尚未完成技能选择，请从“技能”菜单选择，或联系管理员安装。'}
        artifact_projection['capability_status'] = status
        final_text = status['text']
        finalization_kind = 'generic_citation_audit'
    elif visual_answer is not None:
        # Vision has its own original-image evidence contract. Never present it
        # as a paragraph/QFO quotation, or adopt the parent model's paraphrase.
        from app.services.document_retrieval_gateway import AuthorizationContext
        from app.services.document_source_quote_publication_service import (
            validate_controlled_excerpt_result_for_commit, revalidate_controlled_excerpt_sources_for_commit,
        )
        publications = []
        for row in composable_qfo_rows:
            result = row.get("result_json") or {}
            publication = result.get("publication_result")
            if publication is None:
                continue
            if result.get("local_completion") is not True:
                _fatal(conn, run_id, "agent_finalizer_composable_qfo_result_invalid", now)
            guarded = validate_controlled_excerpt_result_for_commit(
                publication, context=composable_qfo_contract["document_context"],
            )
            guarded = revalidate_controlled_excerpt_sources_for_commit(
                conn, guarded, context=composable_qfo_contract["document_context"],
                authorization_context=AuthorizationContext(
                    kind="agent_run", actor_user_id=str(composable_qfo_contract["actor_user_id"]),
                    persisted_run_id=run_id, session_id=str(host["chat_session_id"]),
                    attempt_id=str(body["attempt_id"]), invocation_id=str(row["invocation_id"]),
                ),
            )
            publications.append(guarded["publication"])
        schema = get_settings().agent_runtime_pg_schema
        import re
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            _fatal(conn, run_id, "agent_runtime_pg_schema_invalid", now)
        task_state = fetch_one(
            conn, f'''SELECT value FROM "{schema}".agent_registers
                      WHERE session_id=%s AND namespace='fact.custom' AND register_key=%s''',
            (host["runtime_session_id"], f"yxdp.tasks/{run_id}"),
        )
        tasks = ((task_state or {}).get("value") or {}).get("tasks") or []
        unfinished = [str(task.get("title") or task.get("description") or "未完成事项")
                      for task in tasks if isinstance(task, dict) and task.get("status") != "completed"]
        unfinished_status = ("本轮尚未逐项确认完成：" + "；".join(unfinished) + "。") if unfinished else ""
        from app.services.document_visual_qa_service import visual_tool_display_answer
        displayed_answer = visual_tool_display_answer(visual_answer, publications, unfinished_status)
        final_text = displayed_answer["answer_markdown"]
        artifact_projection["document_grounded_answer"] = displayed_answer
        visual_row = next(row for row in rows if row.get("tool_name") == "document_read_visual_page")
        artifact_projection["document_visual_read_receipt"] = {
            "receipt_id": str(visual_row["receipt_id"]), "answer_hash": canonical_sha256(visual_answer),
            "unfinished_status": unfinished_status,
        }
        if publications:
            artifact_projection["composable_evidence_publications"] = publications
        evidence_refs = [str(source["source_key"]) for source in visual_answer.get("raw_block_matches") or []]
        finalization_kind = "generic_citation_audit"
    elif controlled_contract is not None:
        from app.services.agent_controlled_excerpt_contract_service import (
            CONTRACT_VERSION,
            PRIOR_MEDICAL_CONTRACT_VERSION,
            load_controlled_publication_contract,
        )
        from app.services.document_retrieval_gateway import AuthorizationContext
        from app.services.document_source_quote_publication_service import (
            STATUS_SELECTION_INVALID,
            fixed_controlled_excerpt_result,
            revalidate_controlled_excerpt_sources_for_commit,
            validate_controlled_excerpt_result_for_commit,
        )

        persisted_contract = load_controlled_publication_contract(
            conn,
            chat_session_id=str(host["chat_session_id"]),
            actor_user_id=str(controlled_contract.get("actor_user_id") or ""),
            lock=True,
        )
        if (
            persisted_contract != controlled_contract
            or canonical_sha256(controlled_contract)
            != str(frozen_target.get("controlled_publication_contract_hash") or "")
        ):
            _fatal(conn, run_id, "agent_finalizer_controlled_contract_drift", now)
        context = controlled_contract.get("document_context")
        if not isinstance(context, dict):
            _fatal(conn, run_id, "agent_finalizer_controlled_contract_invalid", now)
        if controlled_terminal:
            terminal = controlled_terminal[0]
            result_json = dict(terminal.get("result_json") or {})
            if (
                result_json.get("control") != "terminate"
                or result_json.get("terminal") is not True
                or terminal.get("status") != "succeeded"
                or not bool(terminal.get("effect_committed"))
                or not bool(terminal.get("termination_eligible"))
                or not isinstance(result_json.get("publication_result"), dict)
            ):
                _fatal(conn, run_id, "agent_finalizer_controlled_terminal_invalid", now)
            guarded = validate_controlled_excerpt_result_for_commit(
                result_json["publication_result"],
                context=context,
            )
            guarded = revalidate_controlled_excerpt_sources_for_commit(
                conn,
                guarded,
                context=context,
                authorization_context=AuthorizationContext(
                    kind="agent_run",
                    actor_user_id=str(controlled_contract["actor_user_id"]),
                    persisted_run_id=run_id,
                    session_id=str(host["chat_session_id"]),
                    attempt_id=str(body["attempt_id"]),
                    invocation_id=str(terminal["invocation_id"]),
                ),
            )
        else:
            protocol_incomplete = (
                str(controlled_contract.get("contract_version") or "")
                in {PRIOR_MEDICAL_CONTRACT_VERSION, CONTRACT_VERSION}
            )
            guarded = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="validation_failed",
                failure_kind=(
                    "provider_stop_without_terminal_action"
                    if protocol_incomplete
                    else "controlled_terminal_missing"
                ),
            )
        finalization_kind = (
            "default_agent_controlled_protocol_incomplete_v1"
            if not controlled_terminal
            and str(controlled_contract.get("contract_version") or "")
            in {PRIOR_MEDICAL_CONTRACT_VERSION, CONTRACT_VERSION}
            else "default_agent_controlled_excerpt_v1"
        )
        final_text = str(guarded["publication"]["body_markdown"])
        artifact_projection["controlled_excerpt_publication"] = dict(
            guarded["publication"]
        )
        if finalization_kind == "default_agent_controlled_protocol_incomplete_v1":
            artifact_projection["controlled_protocol_completion"] = {
                "completion_state": "incomplete",
                "failure_kind": "provider_stop_without_terminal_action",
            }
        evidence_refs = sorted(
            {
                str(item.get("source_ref") or "")
                for item in guarded["publication"].get("sources") or []
                if str(item.get("source_ref") or "")
            }
        )
    elif composable_qfo_contract is not None:
        from app.services.document_retrieval_gateway import AuthorizationContext
        from app.services.agent_controlled_excerpt_tool_service import (
            COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            COMPOSABLE_COMPLETION_TERMINAL_REASON,
            LEGACY_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            PREVIOUS_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            PRIOR_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
            SANDBOX_FILE_CALCULATION_DELIVERY_BASIS,
            SANDBOX_FILE_CALCULATION_NOTICE,
            sandbox_file_calculation_receipts,
        )
        from app.services.document_source_quote_publication_service import (
            revalidate_controlled_excerpt_sources_for_commit,
            validate_controlled_excerpt_result_for_commit,
        )

        if canonical_sha256(composable_qfo_contract) != str(
            frozen_target.get("composable_qfo_contract_hash") or ""
        ):
            _fatal(conn, run_id, "agent_finalizer_composable_qfo_contract_drift", now)
        context = composable_qfo_contract.get("document_context")
        if not isinstance(context, dict):
            _fatal(conn, run_id, "agent_finalizer_composable_qfo_contract_invalid", now)
        capability_status = capability_status_for_finalization(
            conn, rows=rows, run_id=run_id, attempt_id=str(body["attempt_id"]),
            capability_executed=bool(
                (host.get("capability_state_json") or {}).get("capability_executed")
            ),
            native_path_user_selected=bool(
                (host.get("capability_state_json") or {}).get("native_path_user_selected")
            ),
        )
        if capability_status:
            artifact_projection["capability_status"] = capability_status
        completion_rows = [
            row for row in composable_qfo_rows
            if str((row.get("result_json") or {}).get("terminal_reason") or "")
            == COMPOSABLE_COMPLETION_TERMINAL_REASON
            # Earlier file-calculation approvals grant no ordinary-candidate
            # authority; they use the same persisted-preflight delivery below.
            and ((row["result_json"].get("completion_preflight") or {}).get("delivery_basis")
                 != SANDBOX_FILE_CALCULATION_DELIVERY_BASIS)
        ]
        if len(completion_rows) > 1:
            _fatal(conn, run_id, "agent_finalizer_completion_preflight_not_unique", now)
        from app.services.document_composable_chat_service import BINDING_KEY
        if BINDING_KEY in context and completion_rows:
            _fatal(conn, run_id, "agent_finalizer_fixed_document_candidate_not_reviewed", now)
        candidate_text = str(body["candidate_text"])
        candidate_hash = hashlib.sha256(candidate_text.encode("utf-8")).hexdigest()
        candidate_preflight_approved = False
        approved_publications_hash: str | None = None
        guarded_results: list[dict[str, Any]] = []
        guarded_publications: list[dict[str, Any]] = []
        failed_local_qfo_count = 0
        for qfo_row in composable_qfo_rows:
            result_json = dict(qfo_row.get("result_json") or {})
            if result_json.get("phase") == "completion_review":
                continue
            publication_result = result_json.get("publication_result")
            if publication_result is None:
                if result_json.get("status") == "already_adopted":
                    if result_json.get("reused_publication_hash") not in {
                        item["publication_hash"] for item in guarded_publications
                    }:
                        _fatal(conn, run_id, "agent_finalizer_reused_publication_invalid", now)
                    continue
                if result_json.get("local_completion") is True:
                    failed_local_qfo_count += 1
                continue
            if result_json.get("local_completion") is not True:
                _fatal(conn, run_id, "agent_finalizer_composable_qfo_result_invalid", now)
            guarded = validate_controlled_excerpt_result_for_commit(
                publication_result,
                context=context,
            )
            guarded = revalidate_controlled_excerpt_sources_for_commit(
                conn,
                guarded,
                context=context,
                authorization_context=AuthorizationContext(
                    kind="agent_run",
                    actor_user_id=str(composable_qfo_contract["actor_user_id"]),
                    persisted_run_id=run_id,
                    session_id=str(host["chat_session_id"]),
                    attempt_id=str(body["attempt_id"]),
                    invocation_id=str(qfo_row["invocation_id"]),
                ),
            )
            guarded_results.append(guarded)
            guarded_publications.append(dict(guarded["publication"]))
        current_publications_snapshot = [
            {
                "publication_hash": str(publication.get("publication_hash") or ""),
                "mode": str(publication.get("mode") or ""),
                "body_markdown": str(publication.get("body_markdown") or ""),
            }
            for publication in guarded_publications
        ]
        # No-publication status objects are not qualified source answers. All
        # terminal paths recover the same Host-persisted candidate here; neither
        # terminal output nor a model verdict supplies the file-calculation text.
        execution_receipts = sandbox_file_calculation_receipts(frozen_target, rows)
        preflight_round = None
        preflight = None
        if execution_receipts and not any(p.get("status") == "published" for p in guarded_publications):
            preflight_round = fetch_one(
                conn,
                """SELECT round,response_json FROM agent_host_rounds
                    WHERE runtime_run_id=%s AND attempt_id=%s
                      AND response_json ? 'composable_completion_preflight'
                    ORDER BY round DESC LIMIT 1""",
                (run_id, str(body["attempt_id"])),
            )
            preflight = ((preflight_round or {}).get("response_json") or {}).get("composable_completion_preflight")
        sandbox_delivery = bool(
            isinstance(preflight, dict)
            and isinstance(preflight.get("candidate_text"), str)
            and preflight["candidate_text"].strip()
            and hashlib.sha256(preflight["candidate_text"].encode("utf-8")).hexdigest()
            == preflight.get("candidate_text_hash")
        )
        if completion_rows and not sandbox_delivery:
            completion_row = completion_rows[0]
            completion_result = dict(completion_row.get("result_json") or {})
            completion = completion_result.get("completion_preflight")
            candidate_preflight_approved = bool(
                completion_row.get("status") == "succeeded"
                and completion_row.get("effect_committed") is True
                and completion_row.get("termination_eligible") is True
                and completion_result.get("control") == "terminate"
                and completion_result.get("terminal") is True
                and completion_result.get("output") == candidate_text
                and completion_result.get("output") == str(body["candidate_text"])
                and isinstance(completion, dict)
                and completion.get("schema_version") in {
                    LEGACY_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
                    PRIOR_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
                    PREVIOUS_COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
                    COMPOSABLE_COMPLETION_PREFLIGHT_VERSION,
                }
                and completion.get("evidence_requirement") == "not_required"
                and completion.get("candidate_text_hash") == candidate_hash
            )
            if not candidate_preflight_approved:
                _fatal(conn, run_id, "agent_finalizer_completion_preflight_invalid", now)
            approved_publications_hash = str(completion.get("publications_hash") or "")
        if (
            candidate_preflight_approved
            and approved_publications_hash != canonical_sha256(current_publications_snapshot)
        ):
            _fatal(conn, run_id, "agent_finalizer_completion_publication_set_drift", now)
        unfinished_status = next((str((r.get("result_json") or {}).get("parent_unfinished_status"))
            for r in reversed(composable_qfo_rows) if (r.get("result_json") or {}).get("parent_unfinished_status")), "")
        if sandbox_delivery:
            candidate_text = preflight["candidate_text"]
            candidate_hash = preflight["candidate_text_hash"]
            final_text = candidate_text + SANDBOX_FILE_CALCULATION_NOTICE
            if unfinished_status:
                final_text += "\n\n" + unfinished_status
            terminal_result = next((r["result_json"] for r in reversed(composable_qfo_rows)
                if r["result_json"].get("terminal") is True), {})
            completion = terminal_result.get("completion_preflight") or {}
            artifact_projection["sandbox_file_calculation"] = {
                "delivery_basis": SANDBOX_FILE_CALCULATION_DELIVERY_BASIS,
                "candidate_text_hash": candidate_hash,
                "source_round": preflight_round["round"],
                "terminal_reason": terminal_result.get("terminal_reason"),
                "parent_decision": terminal_result.get("parent_decision"),
                "evidence_requirement": completion.get("evidence_requirement"),
                "execution_receipts": execution_receipts,
                "publications_hash": canonical_sha256(current_publications_snapshot),
            }
            artifact_projection["composable_evidence_completion"] = {
                "completion_state": "no_publication",
            }
            artifact_projection["composable_response_parts"] = {
                "schema_version": "default-agent-composable-response/v1",
                "ordinary": {
                    "kind": SANDBOX_FILE_CALCULATION_DELIVERY_BASIS,
                    "text": final_text,
                    "text_sha256": hashlib.sha256(final_text.encode("utf-8")).hexdigest(),
                },
                "publication_hashes": [],
                "failed_local_qfo_count": failed_local_qfo_count,
            }
            evidence_refs = []
            finalization_kind = "default_agent_composable_ordinary_v2"
        elif guarded_publications:
            final_text, ordinary_response = _compose_composable_final_text(
                candidate_text=str(body["candidate_text"]),
                publications=guarded_publications,
                registry=registry,
                kb_events=kb_events,
                candidate_preflight_approved=candidate_preflight_approved,
                capability_status=capability_status,
            )
            final_text = render_composable_response_text(
                ordinary_text=str((ordinary_response or {}).get("text") or ""),
                publications=guarded_publications,
                failed_local_qfo_count=failed_local_qfo_count,
            )
            deadline_publication_hashes = {
                (r["result_json"].get("publication_result") or {}).get("publication", {}).get("publication_hash")
                for r in composable_qfo_rows if r.get("status") == "failed"
                and r.get("error_code") in {"agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"}
            }
            if unfinished_status and deadline_publication_hashes:
                # Keep the original failure publication for audit, but its generic
                # "retrieval unfinished" copy is inaccurate when Query succeeded
                # and Explain timed out. Render the Host's precise technical notice.
                visible_publications = [p for p in guarded_publications
                                        if p.get("publication_hash") not in deadline_publication_hashes]
                final_text = render_composable_response_text(
                    ordinary_text=str((ordinary_response or {}).get("text") or ""),
                    publications=visible_publications,
                ) if visible_publications or ordinary_response is not None else ""
            if unfinished_status:
                final_text = "\n\n".join(part for part in (final_text, unfinished_status) if part)
            artifact_projection["controlled_excerpt_publication"] = dict(
                guarded_publications[-1]
            )
            artifact_projection["composable_evidence_publications"] = list(
                guarded_publications
            )
            artifact_projection["composable_response_parts"] = {
                "schema_version": "default-agent-composable-response/v1",
                "ordinary": ordinary_response,
                "publication_hashes": [
                    str(publication.get("publication_hash") or "")
                    for publication in guarded_publications
                ],
                "failed_local_qfo_count": failed_local_qfo_count,
            }
            from app.services.agent_composable_delivery_service import combined_outcome, bound_delivery_verdict
            source_outcome = combined_outcome(guarded_publications, failed_local_count=failed_local_qfo_count)
            if ordinary_response is None and source_outcome in {"execution_failed", "insufficient_evidence"}:
                artifact_projection["composable_response_parts"]["answer_outcome"] = source_outcome
            if (context.get("delivery_requirement") or {}).get("schema_version") == "composable-delivery-requirement/v1":
                requirement, coverage = bound_delivery_verdict(composable_qfo_rows,
                    publications_hash=canonical_sha256(current_publications_snapshot), candidate_hash=candidate_hash)
                artifact_projection["composable_response_parts"]["answer_outcome"] = combined_outcome(
                    guarded_publications, requirement, failed_local_qfo_count, coverage)
                if unfinished_status and any(p.get("status") == "published" for p in guarded_publications):
                    artifact_projection["composable_response_parts"]["answer_outcome"] = "partial"
            evidence_refs = sorted({
                str(source.get("source_ref") or "")
                for publication in guarded_publications
                for source in publication.get("sources") or []
                if str(source.get("source_ref") or "")
            })
            finalization_kind = (
                "default_agent_composable_mixed_v2"
                if ordinary_response is not None
                else "default_agent_composable_evidence_v2"
            )
        else:
            final_text, ordinary_response = _compose_composable_final_text(
                candidate_text=candidate_text,
                publications=[],
                registry=registry,
                kb_events=kb_events,
                candidate_preflight_approved=candidate_preflight_approved,
                capability_status=capability_status,
            )
            source_task_results = [
                row
                for row in composable_qfo_rows
                if dict(row.get("result_json") or {}).get("phase") != "completion_review"
            ]
            if source_task_results or ordinary_response is None:
                artifact_projection["composable_evidence_completion"] = {
                    "completion_state": "no_publication",
                    "local_results": len(source_task_results),
                }
            artifact_projection["composable_response_parts"] = {
                "schema_version": "default-agent-composable-response/v1",
                "ordinary": ordinary_response,
                "publication_hashes": [],
                "failed_local_qfo_count": failed_local_qfo_count,
                **({"answer_outcome": "execution_failed" if failed_local_qfo_count else "insufficient_evidence"}
                   if ordinary_response is None else {}),
            }
            evidence_refs = []
            finalization_kind = (
                "default_agent_composable_ordinary_v2"
                if ordinary_response is not None
                else "default_agent_composable_evidence_unavailable_v2"
            )
        parts = artifact_projection["composable_response_parts"]
        answer_error = _composable_answer_error(
            guarded_results, ordinary=parts["ordinary"], capability_status=capability_status,
            failed_local_count=failed_local_qfo_count,
        )
        if answer_error:
            parts.update(answer_outcome="execution_failed", answer_error_code=answer_error)
    elif kb_terminal:
        terminal = kb_terminal[0]
        result = dict(terminal.get("result_json") or {})
        trace_step = result.get("trace_step")
        if (
            result.get("contract_version") != "default_agent_kb_decision_v2"
            and not (
                isinstance(trace_step, dict)
                and trace_step.get("contract_version") == "default_agent_kb_decision_v2"
            )
        ):
            _fatal(conn, run_id, "agent_finalizer_kb_v2_contract_invalid", now)
        if (
            result.get("control") != "terminate"
            or result.get("terminal") is not True
            or terminal.get("status") != "succeeded"
            or not bool(terminal.get("effect_committed"))
            or not bool(terminal.get("termination_eligible"))
        ):
            _fatal(conn, run_id, "agent_finalizer_kb_v2_contract_invalid", now)
        projected = project_default_agent_kb_v2_terminal(result)
        if projected is None or str(projected.get("status") or "") != "success":
            _fatal(conn, run_id, "agent_finalizer_kb_v2_contract_invalid", now)
        token_ids = _collect_token_ids(result)
        durable_tokens = fetch_all(
            conn,
            """SELECT token_id FROM agent_host_evidence_tokens
                WHERE runtime_run_id=%s AND source_invocation_id=%s""",
            (run_id, terminal["invocation_id"]),
        )
        answerability = str(result.get("answerability") or (trace_step or {}).get("answerability") or "")
        if answerability in {"direct", "partial", "conflict"} and not token_ids:
            _fatal(conn, run_id, "agent_finalizer_kb_v2_evidence_required", now)
        if token_ids != {str(row["token_id"]) for row in durable_tokens} or not token_ids.issubset(
            {str(item) for item in terminal.get("evidence_refs") or []}
        ):
            _fatal(conn, run_id, "agent_finalizer_kb_v2_evidence_invalid", now)
        finalization_kind = "default_agent_kb_v2"
        final_text = str(projected["output"])
    else:
        candidate = str(body["candidate_text"])
        if not candidate.strip():
            raise AgentAssistantFinalizationError("agent_finalizer_candidate_text_required")
        generic = _finalize_generic_candidate(
            candidate,
            registry=registry,
            kb_events=kb_events,
            current_run_kb_evidence_available=_has_current_run_usable_kb_evidence(
                rows,
                run_id=run_id,
                attempt_id=str(body["attempt_id"]),
            ),
        )
        final_text = generic.final_text
        if generic.knowledge_grounding is not None:
            artifact_projection["knowledge_grounding"] = generic.knowledge_grounding
        if generic.error_code is not None:
            artifact_projection["kb_finalization"] = {
                "failure_code": generic.error_code,
            }
        finalization_kind = "generic_citation_audit"
    row = fetch_one(
        conn,
        """INSERT INTO assistant_finalization_receipts (
               receipt_id,request_id,request_hash,run_id,attempt_id,finalization_kind,
               final_text,final_text_hash,artifact_projection_json,evidence_refs,
               tool_receipt_refs,model_receipt_refs,created_at
             ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s)
             RETURNING *""",
        (
            f"assistant_finalization_{uuid.uuid4().hex}", body["request_id"], body["request_hash"],
            run_id, body["attempt_id"], finalization_kind, final_text,
            hashlib.sha256(final_text.encode("utf-8")).hexdigest(),
            json.dumps(artifact_projection, ensure_ascii=False, separators=(",", ":")),
            json.dumps(evidence_refs), json.dumps(authoritative_tool_refs),
            json.dumps(authoritative_model_refs), _utc(now),
        ),
    )
    if row is None:
        raise AgentAssistantFinalizationError("agent_finalization_receipt_insert_failed", status_code=503)
    fetch_one(
        conn,
        """UPDATE agent_host_runs SET state='finalizing',state_version=state_version+1,
                  updated_at=%s,last_heartbeat_at=%s WHERE runtime_run_id=%s RETURNING runtime_run_id""",
        (_utc(now), _utc(now), run_id),
    )
    return _payload(row)
