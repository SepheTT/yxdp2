"""Fail-closed pre-commit assistant finalization for ``default_agent_v1``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import uuid
from typing import Any

from app.core.database import fetch_all, fetch_one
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
    CitationValidation,
    STATUS_NOT_USED,
    HostReceiptRegistry,
    SCOPE_SYSTEM_KB,
    project_knowledge_grounding,
)
from app.services.tool_runtime.kb_citation_audit import audit_kb_citations, project_audited_kb_citations
from app.services.tool_runtime.kb_source_bound_answer import (
    SOURCE_BOUND_NO_VERIFIABLE_SOURCE_TEXT,
    SourceBoundCatalogEntry,
    finalize_source_bound_answer,
)


logger = logging.getLogger(__name__)


KB_EVIDENCE_BINDING_FAILED_CODE = "kb_evidence_binding_failed"
KB_EVIDENCE_BINDING_FAILED_TEXT = (
    "⚠️ 本轮知识库来源无法唯一绑定，当前不能提供可核验的回答。\n"
    "请选择具体文档后重新提问，或直接查看相关原文。"
)


@dataclass(frozen=True)
class _GenericFinalizationResult:
    final_text: str
    knowledge_grounding: dict[str, Any] | None
    error_code: str | None = None
    trace: dict[str, Any] | None = None


@dataclass(frozen=True)
class _SourceBoundSearchAggregation:
    registry: HostReceiptRegistry
    catalog: tuple[SourceBoundCatalogEntry, ...]
    valid_success_count: int
    valid_empty_count: int
    failed_count: int

    @property
    def partial_retrieval(self) -> bool:
        return self.valid_success_count > 0 and (
            self.valid_empty_count > 0 or self.failed_count > 0
        )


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


def _tool_rows(conn, run_id: str, attempt_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """SELECT invocation.invocation_id,invocation.tool_name,invocation.args_hash,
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
    rows = _tool_rows(conn, run_id, attempt_id)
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


def _source_bound_searches(
    rows: list[dict[str, Any]], run_id: str,
) -> _SourceBoundSearchAggregation:
    """Classify and aggregate every authoritative ``search_skill_kb`` receipt.

    Each invocation is restored in isolation first. A malformed invocation is a
    failed search, not a reason to discard valid sources from a different search;
    its refs are still absent from the valid catalog, so adopting one fails closed.
    """

    registry = HostReceiptRegistry(
        request_id=f"source-bound-finalizer:{run_id}",
        scope=SCOPE_SYSTEM_KB,
        run_id=run_id,
    )
    catalog: list[SourceBoundCatalogEntry] = []
    valid_success_count = 0
    valid_empty_count = 0
    failed_count = 0
    rank = 0

    for row in rows:
        if str(row.get("tool_name") or "") != "search_skill_kb":
            continue
        result = row.get("result_json")
        if not isinstance(result, dict) or str(row.get("status") or "") != "succeeded":
            failed_count += 1
            registry.record_access(channel="search_skill_kb", status="error")
            continue
        private = result.get("_host_finalizer")
        visible = result.get("results")
        if (
            result.get("ok") is not True
            or not isinstance(private, dict)
            or private.get("knowledge_scope") != SCOPE_SYSTEM_KB
            or not isinstance(private.get("kb_search_audit"), list)
            or not isinstance(private.get("source_receipts"), list)
            or not isinstance(visible, list)
            or len(private["kb_search_audit"]) != 1
            or not isinstance(private["kb_search_audit"][0], dict)
        ):
            failed_count += 1
            registry.record_access(channel="search_skill_kb", status="error")
            continue

        event_status = str(private["kb_search_audit"][0].get("status") or "")
        public_receipts = private["source_receipts"]
        if event_status == "empty" and not visible and not public_receipts:
            valid_empty_count += 1
            registry.record_access(channel="search_skill_kb", status="empty")
            continue
        if event_status != "success" or not visible:
            failed_count += 1
            registry.record_access(channel="search_skill_kb", status="error")
            continue

        isolated = HostReceiptRegistry(
            request_id=f"source-bound-invocation:{row.get('invocation_id')}",
            scope=SCOPE_SYSTEM_KB,
            run_id=run_id,
        )
        try:
            for payload in public_receipts:
                if not isinstance(payload, dict):
                    raise ValueError("source_receipt_invalid")
                restored = isolated.restore_public(payload)
                if restored.origin_run_id != run_id:
                    raise ValueError("source_receipt_origin_run_invalid")

            visible_refs: list[tuple[str, str]] = []
            for item in visible:
                if not isinstance(item, dict):
                    raise ValueError("model_visible_result_invalid")
                source_ref = str(item.get("source_ref") or "").strip()
                if not source_ref:
                    continue
                receipt = isolated.get(source_ref)
                content = item.get("content")
                if (
                    receipt is None
                    or not isinstance(content, str)
                    or receipt.excerpt != content
                    or len(content) > 600
                ):
                    raise ValueError("model_visible_receipt_invalid")
                visible_refs.append((source_ref, content))
            if not visible_refs:
                raise ValueError("model_visible_source_ref_required")
            if {
                str(payload.get("source_ref") or "")
                for payload in public_receipts
                if isinstance(payload, dict)
            } != {source_ref for source_ref, _content in visible_refs}:
                raise ValueError("model_visible_receipt_set_mismatch")

            for payload in public_receipts:
                registry.restore_public(payload)
            for source_ref, _content in visible_refs:
                receipt = registry.get(source_ref)
                if receipt is None:
                    raise ValueError("aggregate_source_receipt_missing")
                catalog.append(
                    SourceBoundCatalogEntry(
                        source_ref=source_ref,
                        receipt=receipt,
                        rank=rank,
                    )
                )
                rank += 1
        except (TypeError, ValueError):
            failed_count += 1
            registry.record_access(channel="search_skill_kb", status="error")
            continue
        valid_success_count += 1
        registry.record_access(channel="search_skill_kb", status="success")

    return _SourceBoundSearchAggregation(
        registry=registry,
        catalog=tuple(catalog),
        valid_success_count=valid_success_count,
        valid_empty_count=valid_empty_count,
        failed_count=failed_count,
    )


def _current_user_question(conn, run_id: str) -> str:
    row = fetch_one(
        conn,
        """SELECT message.content
             FROM chat_agent_turns turn
             JOIN chat_messages message ON message.message_id=turn.user_message_id
            WHERE turn.runtime_run_id=%s""",
        (run_id,),
    )
    return str((row or {}).get("content") or "")


def _not_used_grounding(registry: HostReceiptRegistry) -> dict[str, Any]:
    return {"status": STATUS_NOT_USED, "scope": registry.scope, "sources": []}


def _finalize_source_bound_candidate(
    candidate: str,
    *,
    aggregation: _SourceBoundSearchAggregation,
    user_question: str,
) -> _GenericFinalizationResult:
    trace: dict[str, Any] = {
        "valid_success_count": aggregation.valid_success_count,
        "valid_empty_count": aggregation.valid_empty_count,
        "failed_count": aggregation.failed_count,
        "partial_retrieval": aggregation.partial_retrieval,
    }
    if aggregation.valid_success_count == 0:
        return _GenericFinalizationResult(
            final_text=SOURCE_BOUND_NO_VERIFIABLE_SOURCE_TEXT,
            knowledge_grounding=project_knowledge_grounding(aggregation.registry),
            trace=trace,
        )

    finalized = finalize_source_bound_answer(
        candidate,
        catalog=aggregation.catalog,
        user_question=user_question,
    )
    trace.update({
        "exact_text_source_rebound_count": finalized.exact_text_source_rebound_count,
        "removed_reasons": list(finalized.removed_reasons),
        "format_invalid": finalized.format_invalid,
        "error_reason": finalized.error_reason,
    })
    if finalized.error_reason is not None:
        return _GenericFinalizationResult(
            final_text=KB_EVIDENCE_BINDING_FAILED_TEXT,
            knowledge_grounding=_not_used_grounding(aggregation.registry),
            error_code=KB_EVIDENCE_BINDING_FAILED_CODE,
            trace=trace,
        )
    validation = CitationValidation(accepted=finalized.adopted_receipts)
    return _GenericFinalizationResult(
        final_text=finalized.final_text,
        knowledge_grounding=project_knowledge_grounding(
            aggregation.registry,
            validation,
        ),
        trace=trace,
    )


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
) -> _GenericFinalizationResult:
    """Apply existing generic policies, then fail closed on receipt rejection."""

    audit = audit_kb_citations(candidate, kb_events)
    from app.services.tool_runtime.kb_evidence_policy import (
        enforce_dosage_evidence_policy,
    )

    final_text = enforce_dosage_evidence_policy(audit.new_text, kb_events)
    grounding = project_audited_kb_citations(audit, registry, kb_events)
    if grounding is None:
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
    conn, *, rows: list[dict[str, Any]], chat_session_id: str, run_id: str,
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
    rows = _tool_rows(conn, run_id, str(body["attempt_id"]))
    if any(row.get("receipt_id") is None for row in rows):
        if any(row.get("job_state") == "suspended_manual" for row in rows):
            _fatal(conn, run_id, "agent_finalizer_tool_suspended_manual", now)
        raise AgentAssistantFinalizationError("agent_finalizer_tools_pending", status_code=409)
    authoritative_tool_refs = [str(row["receipt_id"]) for row in rows]
    if list(body["tool_receipt_refs"]) != authoritative_tool_refs:
        _fatal(conn, run_id, "agent_finalizer_tool_receipt_set_mismatch", now)
    authoritative_model_refs, models_healthy = _model_refs(conn, run_id)
    if list(body["model_receipt_refs"]) != authoritative_model_refs or not authoritative_model_refs or not models_healthy:
        _fatal(conn, run_id, "agent_finalizer_model_receipt_set_invalid", now)
    kb_terminal = [
        row for row in rows
        if str((row.get("result_json") or {}).get("terminal_reason") or "") == "default_agent_kb_v2"
    ]
    if len(kb_terminal) > 1:
        _fatal(conn, run_id, "agent_finalizer_kb_v2_not_unique", now)
    try:
        artifact_projection = _artifact_projection(
            conn, rows=rows, chat_session_id=str(host["chat_session_id"]), run_id=run_id,
        )
    except AgentAssistantFinalizationError as exc:
        _fatal(conn, run_id, exc.code, now)
    except AgentRuntimeContractError:
        _fatal(conn, run_id, "agent_finalizer_grounded_facts_contract_invalid", now)
    evidence_refs = sorted({str(ref) for row in rows for ref in row.get("evidence_refs") or []})
    if kb_terminal:
        # Preserve the existing v2 receipt-validation behavior. Source-bound
        # practical finalization is a generic-answer path only.
        try:
            _host_registry(rows, run_id)
        except (TypeError, ValueError):
            _fatal(conn, run_id, "agent_finalizer_source_receipt_invalid", now)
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
        kb_search_attempted = any(
            str(row.get("tool_name") or "") == "search_skill_kb" for row in rows
        )
        if kb_search_attempted:
            aggregation = _source_bound_searches(rows, run_id)
            generic = _finalize_source_bound_candidate(
                candidate,
                aggregation=aggregation,
                user_question=_current_user_question(conn, run_id),
            )
            logger.info(
                "source_bound_practical_finalization",
                extra={
                    "runtime_run_id": run_id,
                    "source_bound_trace": generic.trace,
                },
            )
        else:
            if not candidate.strip():
                raise AgentAssistantFinalizationError("agent_finalizer_candidate_text_required")
            try:
                registry, kb_events = _host_registry(rows, run_id)
            except (TypeError, ValueError):
                _fatal(conn, run_id, "agent_finalizer_source_receipt_invalid", now)
            generic = _finalize_generic_candidate(
                candidate,
                registry=registry,
                kb_events=kb_events,
            )
        final_text = generic.final_text
        if generic.knowledge_grounding is not None:
            artifact_projection["knowledge_grounding"] = generic.knowledge_grounding
        finalization_kind = "generic_citation_audit"
    if not final_text or len(final_text.encode("utf-8")) > 128 * 1024:
        _fatal(conn, run_id, "agent_finalizer_final_text_invalid", now)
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
