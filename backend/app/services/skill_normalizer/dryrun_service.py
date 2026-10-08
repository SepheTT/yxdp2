from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.schemas.reviews import CreateReviewRequest, PatientContext, RuntimeOptions
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.review_service import (
    _enqueue_review_workflow_job,
    _ensure_review_case,
    _log_review_enqueue_failure,
    _resolve_review_approval_and_dept,
)
from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
from app.services.upload_service import register_copied_file

from .fixtures_registry import load_fixture
from .hybrid_contract import get_hybrid_method_contract, validate_hybrid_method_contract
from .llm_budget import aggregate_llm_budget_for_run, apply_llm_budget_soft_gate, empty_llm_budget_actual
from .metrics import record_dryrun
from .dryrun_metadata_resolver import UNKNOWN_LEGACY_CONTRACT, resolve_method_dryrun_metadata
from .pipeline import (
    _NL_AUTHORING_SOURCE,
    _load_draft_record,
    _materialize_reference_bindings,
    _nl_authoring_supports_review_type,
)
from .registry import knowledge_evidence_required_review_types, method_run_assertion_review_types


@dataclass
class NormalizeDryRunResult:
    run_id: str
    run_purpose: str
    status: str
    findings_count: int
    method_run_assertion: dict[str, Any]


@dataclass
class NormalizeDryRunApproveResult:
    draft_id: str
    run_id: str
    approved_at: str


_ASSERTION_VERSION = 1
# review_runs uses "success"; older run-like surfaces may report "succeeded".
_SUCCESS_RUN_STATUSES = {"success", "succeeded", "completed"}
_IN_PROGRESS_RUN_STATUSES = {"queued", "running", "pending"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section", "table_cell"}
_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_POLICY_KB_DOC_TYPES = {"policy", "payer_policy", "insurance_policy", "medical_insurance_policy"}
_POLICY_KB_TIERS = {"policy"}
_FINAL_ARTIFACT_STATUSES = {"approved", "completed", "ready", "succeeded"}
_KNOWLEDGE_EVIDENCE_REQUIRED_REVIEW_TYPES = set(knowledge_evidence_required_review_types())
_METHOD_RUN_ASSERTION_REVIEW_TYPES = set(method_run_assertion_review_types())


def _empty_status_breakdown() -> dict[str, int]:
    return {
        "pass": 0,
        "warning": 0,
        "failed": 0,
        "insufficient_info": 0,
        "blocked": 0,
    }


def _next_action_for_assertion(assertion_status: str, blocking_reasons: list[str]) -> dict[str, str]:
    if assertion_status == "succeeded":
        return {"code": "approve", "label": "dry-run assertion 已通过，可以进入 approve"}
    if (
        "patient_evidence_missing" in blocking_reasons
        or "knowledge_evidence_missing" in blocking_reasons
        or "policy_evidence_missing" in blocking_reasons
    ):
        return {"code": "bind_evidence", "label": "补齐结果证据后重新试跑"}
    if "artifact_output_missing" in blocking_reasons or "hybrid_contract_mismatch" in blocking_reasons:
        return {"code": "complete_hybrid_gate", "label": "补齐申诉材料输出后重新试跑"}
    if "budget_exceeded" in blocking_reasons:
        return {"code": "reduce_complexity", "label": "降低方法复杂度后重新试跑"}
    if "fallback_only" in blocking_reasons or "final_outcome_insufficient_info" in blocking_reasons:
        return {"code": "revise", "label": "修订 Method 后重新试跑"}
    return {"code": "rerun", "label": "等待 dry-run 完成或重新试跑"}


def _selected_skill_entries(run: dict[str, Any]) -> list[dict[str, Any]]:
    selected = loads_json(run.get("selected_skills_json"), [])
    if not isinstance(selected, list):
        return []
    return [entry for entry in selected if isinstance(entry, dict)]


def _selected_skill_entry(run: dict[str, Any], skill_id: str) -> dict[str, Any]:
    entries = _selected_skill_entries(run)
    for entry in entries:
        if str(entry.get("skill_id") or "") == skill_id:
            return entry
    return entries[0] if entries else {}


def _review_type_from_run(run: dict[str, Any], selected_entry: dict[str, Any]) -> str:
    review_type = str(selected_entry.get("review_type") or "").strip()
    if review_type:
        return review_type
    review_types = loads_json(run.get("review_types_json"), [])
    if isinstance(review_types, list) and review_types:
        return str(review_types[0] or "").strip()
    return ""


def _queued_method_run_assertion(
    *,
    run_id: str,
    skill_id: str,
    skill_version_id: str,
    task_archetype: str,
) -> dict[str, Any]:
    blocking_reasons = ["run_not_completed"]
    return {
        "assertion_version": _ASSERTION_VERSION,
        "run_id": run_id,
        "skill_id": skill_id,
        "skill_version_id": skill_version_id,
        "task_archetype": task_archetype,
        "run_status": "queued",
        "status": "failed",
        "final_outcome": "normal",
        "finding_count": 0,
        "non_insufficient_finding_count": 0,
        "evidence_link_count": 0,
        "findings_without_patient_evidence_count": 0,
        "findings_without_required_knowledge_evidence_count": 0,
        "findings_without_policy_evidence_count": 0,
        "hybrid_gate_assertion": None,
        "fallback_only": False,
        "llm_call_count_estimated": None,
        "llm_call_count_actual": 0,
        "llm_attempt_count_actual": 0,
        "llm_budget_actual": empty_llm_budget_actual(),
        "budget_exceeded": False,
        "derived_status_breakdown": _empty_status_breakdown(),
        "blocking_reasons": blocking_reasons,
        "next_action": _next_action_for_assertion("failed", blocking_reasons),
    }


def _source_scope_sql(source_kinds: set[str], *, include_chart_refs: bool = False, include_kb_refs: bool = False) -> str:
    quoted = ", ".join(f"'{kind}'" for kind in sorted(source_kinds))
    ref_clause = ""
    if include_chart_refs:
        ref_clause = " OR ev.chart_document_id IS NOT NULL OR ev.chart_section_id IS NOT NULL"
    if include_kb_refs:
        ref_clause = " OR ev.kb_chunk_id IS NOT NULL"
    return (
        f"(LOWER(COALESCE(ev.source_scope, '')) IN ({quoted}) "
        f"OR LOWER(COALESCE(ev.source_kind, '')) IN ({quoted})"
        f"{ref_clause})"
    )


def _sql_string_set(values: set[str]) -> str:
    return ", ".join("'" + value.replace("'", "''") + "'" for value in sorted(values))


def _policy_kb_scope_sql() -> str:
    doc_types = _sql_string_set(_POLICY_KB_DOC_TYPES)
    tiers = _sql_string_set(_POLICY_KB_TIERS)
    policy_doc_predicate = (
        f"(LOWER(COALESCE(kd.doc_type, '')) IN ({doc_types}) "
        f"OR LOWER(COALESCE(kd.kb_tier, '')) IN ({tiers}))"
    )
    kb_scope_sql = _source_scope_sql(_KB_SOURCE_KINDS, include_kb_refs=True)
    return (
        f"({kb_scope_sql} AND ("
        f"EXISTS ("
        f"SELECT 1 FROM kb_documents kd "
        f"WHERE kd.doc_id = ev.source_id AND {policy_doc_predicate}"
        f") OR EXISTS ("
        f"SELECT 1 FROM kb_chunks kc "
        f"JOIN kb_documents kd ON kd.doc_id = kc.doc_id "
        f"WHERE (kc.kb_chunk_id = ev.kb_chunk_id "
        f"OR kc.kb_chunk_id = ev.source_chunk_id "
        f"OR (LOWER(COALESCE(ev.source_kind, '')) = 'kb_chunk' AND kc.kb_chunk_id = ev.source_id)) "
        # D14: exact version when the evidence is anchored; legacy rows that
        # carry no parse run keep resolving by chunk id alone.
        f"AND (ev.source_parse_run_id IS NULL OR kc.parse_run_id = ev.source_parse_run_id) "
        f"AND {policy_doc_predicate}"
        f"))) "
    )


def _non_insufficient_sql(alias: str = "f") -> str:
    return (
        f"LOWER(COALESCE({alias}.finding_type, '')) "
        "NOT IN ('insufficient', 'insufficient_info')"
    )


def _fetch_finding_stats(conn, run_id: str) -> dict[str, int]:
    row = fetch_one(
        conn,
        f"""
        SELECT
          COUNT(*) AS finding_count,
          COUNT(*) FILTER (WHERE {_non_insufficient_sql()}) AS non_insufficient_finding_count,
          COUNT(*) FILTER (
            WHERE COALESCE(blocked, 0) <> 0
               OR LOWER(COALESCE(evidence_status, '')) = 'blocked'
          ) AS blocked_count,
          COUNT(*) FILTER (
            WHERE COALESCE(blocked, 0) = 0
              AND LOWER(COALESCE(evidence_status, '')) <> 'blocked'
              AND LOWER(COALESCE(finding_type, '')) IN ('insufficient', 'insufficient_info')
          ) AS insufficient_info_count,
          COUNT(*) FILTER (
            WHERE COALESCE(blocked, 0) = 0
              AND LOWER(COALESCE(evidence_status, '')) <> 'blocked'
              AND LOWER(COALESCE(finding_type, '')) NOT IN ('insufficient', 'insufficient_info', 'pass', 'normal', 'ok')
              AND LOWER(COALESCE(risk_level, '')) IN ('high', 'critical')
          ) AS failed_count,
          COUNT(*) FILTER (
            WHERE COALESCE(blocked, 0) = 0
              AND LOWER(COALESCE(evidence_status, '')) <> 'blocked'
              AND LOWER(COALESCE(finding_type, '')) NOT IN ('insufficient', 'insufficient_info', 'pass', 'normal', 'ok')
              AND LOWER(COALESCE(risk_level, '')) NOT IN ('high', 'critical')
          ) AS warning_count,
          COUNT(*) FILTER (
            WHERE COALESCE(blocked, 0) = 0
              AND LOWER(COALESCE(evidence_status, '')) <> 'blocked'
              AND LOWER(COALESCE(finding_type, '')) IN ('pass', 'normal', 'ok')
          ) AS pass_count
        FROM findings f
        WHERE run_id = %s
        """,
        (run_id,),
    ) or {}
    return {key: int(row.get(key) or 0) for key in row.keys()}


def _fetch_evidence_counts(conn, *, run_id: str, task_archetype: str) -> dict[str, int]:
    patient_scope_sql = _source_scope_sql(_CASE_SOURCE_KINDS, include_chart_refs=True)
    kb_scope_sql = _source_scope_sql(_KB_SOURCE_KINDS, include_kb_refs=True)
    policy_kb_scope_sql = _policy_kb_scope_sql()
    evidence_row = fetch_one(
        conn,
        """
        SELECT COUNT(*) AS evidence_link_count
        FROM evidence_links ev
        JOIN findings f ON f.finding_id = ev.finding_id
        WHERE f.run_id = %s
          AND COALESCE(ev.is_cross_domain, FALSE) = FALSE
        """,
        (run_id,),
    ) or {}
    patient_missing = fetch_one(
        conn,
        f"""
        SELECT COUNT(*) AS missing_count
        FROM findings f
        WHERE f.run_id = %s
          AND {_non_insufficient_sql()}
          AND NOT EXISTS (
            SELECT 1
            FROM evidence_links ev
            WHERE ev.finding_id = f.finding_id
              AND COALESCE(ev.is_cross_domain, FALSE) = FALSE
              AND {patient_scope_sql}
          )
        """,
        (run_id,),
    ) or {}
    knowledge_missing_count = 0
    if task_archetype in _KNOWLEDGE_EVIDENCE_REQUIRED_REVIEW_TYPES:
        knowledge_missing = fetch_one(
            conn,
            f"""
            SELECT COUNT(*) AS missing_count
            FROM findings f
            WHERE f.run_id = %s
              AND {_non_insufficient_sql()}
              AND NOT EXISTS (
                SELECT 1
                FROM evidence_links ev
                WHERE ev.finding_id = f.finding_id
                  AND COALESCE(ev.is_cross_domain, FALSE) = FALSE
                  AND {kb_scope_sql}
              )
            """,
            (run_id,),
        ) or {}
        knowledge_missing_count = int(knowledge_missing.get("missing_count") or 0)
    policy_missing_count = 0
    contract = get_hybrid_method_contract(task_archetype)
    policy_required = bool(
        contract
        and any(
            reference.required and reference.dependency_type == "policy_kb"
            for reference in contract.references
        )
    )
    if policy_required:
        policy_missing = fetch_one(
            conn,
            f"""
            SELECT COUNT(*) AS missing_count
            FROM findings f
            WHERE f.run_id = %s
              AND {_non_insufficient_sql()}
              AND NOT EXISTS (
                SELECT 1
                FROM evidence_links ev
                WHERE ev.finding_id = f.finding_id
                  AND COALESCE(ev.is_cross_domain, FALSE) = FALSE
                  AND {policy_kb_scope_sql}
              )
            """,
            (run_id,),
        ) or {}
        policy_missing_count = int(policy_missing.get("missing_count") or 0)
    return {
        "evidence_link_count": int(evidence_row.get("evidence_link_count") or 0),
        "findings_without_patient_evidence_count": int(patient_missing.get("missing_count") or 0),
        "findings_without_required_knowledge_evidence_count": knowledge_missing_count,
        "findings_without_policy_evidence_count": policy_missing_count,
    }


def _hybrid_issue_matches(issues: list[str], *needles: str) -> bool:
    return any(any(needle in issue for needle in needles) for issue in issues)


def _fetch_hybrid_gate_assertion(
    conn,
    *,
    run_id: str,
    task_archetype: str,
    evidence_counts: dict[str, int],
) -> dict[str, Any] | None:
    contract = get_hybrid_method_contract(task_archetype)
    if contract is None:
        return None

    contract_issues = validate_hybrid_method_contract(contract)
    required_outputs = {output.kind: output.label for output in contract.artifact_schema.outputs}
    rows = fetch_all(
        conn,
        """
        SELECT ra.artifact_kind, ra.status
        FROM review_artifact ra
        JOIN case_skill_run csr ON csr.case_skill_run_id = ra.case_skill_run_id
        WHERE ra.review_run_id = %s
          AND csr.is_active = TRUE
        """,
        (run_id,),
    )
    present = {
        str(row.get("artifact_kind") or "").strip()
        for row in rows
        if str(row.get("artifact_kind") or "").strip() in required_outputs
        and str(row.get("status") or "").strip().lower() in _FINAL_ARTIFACT_STATUSES
    }
    missing = [kind for kind in required_outputs if kind not in present]
    policy_missing_count = int(evidence_counts.get("findings_without_policy_evidence_count") or 0)

    script_failed = _hybrid_issue_matches(
        contract_issues,
        "scripts_missing",
        "script_compatibility_scan_missing",
        "publish_gate_requires_script_scan_missing",
    )
    policy_failed = policy_missing_count > 0 or _hybrid_issue_matches(
        contract_issues,
        "policy_kb_dependency_missing",
        "publish_gate_requires_policy_kb_missing",
    )
    artifact_failed = bool(missing) or _hybrid_issue_matches(
        contract_issues,
        "artifact_output_kind",
        "artifact_required_sections_missing",
    )
    checks = [
        {
            "code": "script_compatibility",
            "label": "脚本兼容性扫描",
            "status": "failed" if script_failed else "succeeded",
            "message": "复合运行包已声明脚本兼容扫描要求。" if not script_failed else "复合运行包缺少脚本兼容扫描约束。",
        },
        {
            "code": "policy_evidence",
            "label": "医保政策依据校验",
            "status": "failed" if policy_failed else "succeeded",
            "message": (
                "所有非缺信息申诉结果均已绑定医保政策依据。"
                if not policy_failed
                else f"{policy_missing_count} 条非缺信息申诉结果缺少医保政策依据。"
            ),
        },
        {
            "code": "artifact_outputs",
            "label": "输出物完整性",
            "status": "failed" if artifact_failed else "succeeded",
            "message": (
                "申诉正文、证据附录和结构化问题点均已生成。"
                if not artifact_failed
                else "申诉材料输出不完整。"
            ),
        },
    ]
    status = "failed" if any(check["status"] == "failed" for check in checks) else "succeeded"
    return {
        "contract_id": contract.contract_id,
        "status": status,
        "checks": checks,
        "present_artifact_kinds": sorted(present),
        "missing_artifact_kinds": missing,
        "missing_artifact_labels": [required_outputs[kind] for kind in missing],
        "issues": contract_issues,
    }


def _fetch_fallback_only(conn, run_id: str) -> bool:
    row = fetch_one(
        conn,
        """
        SELECT
          COUNT(*) AS total_findings,
          COUNT(*) FILTER (
            WHERE trigger_conditions_json::jsonb -> 'rule_id' = '"system_fallback"'
               OR trigger_conditions_json::jsonb -> 'rule_type' = '"system"'
          ) AS fallback_findings
        FROM findings
        WHERE run_id = %s
        """,
        (run_id,),
    ) or {}
    total = int(row.get("total_findings") or 0)
    fallback_count = int(row.get("fallback_findings") or 0)
    return total > 0 and fallback_count == total


def _blocking_reasons(
    *,
    run_status: str,
    final_outcome: str,
    fallback_only: bool,
    evidence_counts: dict[str, int],
    budget_exceeded: bool,
    hybrid_gate_assertion: dict[str, Any] | None = None,
) -> list[str]:
    reasons: list[str] = []
    if run_status not in _SUCCESS_RUN_STATUSES:
        if run_status in _IN_PROGRESS_RUN_STATUSES:
            reasons.append("run_not_completed")
        else:
            reasons.append("run_not_succeeded")
    if final_outcome == "blocked":
        reasons.append("final_outcome_blocked")
    elif final_outcome == "insufficient_info":
        reasons.append("final_outcome_insufficient_info")
    if fallback_only:
        reasons.append("fallback_only")
    if evidence_counts["findings_without_patient_evidence_count"] > 0:
        reasons.append("patient_evidence_missing")
    if evidence_counts["findings_without_required_knowledge_evidence_count"] > 0:
        reasons.append("knowledge_evidence_missing")
    if evidence_counts.get("findings_without_policy_evidence_count", 0) > 0:
        reasons.append("policy_evidence_missing")
    if hybrid_gate_assertion:
        issues = list(hybrid_gate_assertion.get("issues") or [])
        if issues:
            reasons.append("hybrid_contract_mismatch")
        if hybrid_gate_assertion.get("missing_artifact_kinds"):
            reasons.append("artifact_output_missing")
    if budget_exceeded:
        reasons.append("budget_exceeded")
    return reasons


def build_method_run_assertion(conn, *, run_id: str) -> dict[str, Any]:
    """Build the dry-run assertion contract consumed by UI and gates."""
    run = fetch_one(
        conn,
        """
        SELECT run_id, primary_skill_id, status, final_outcome,
               review_types_json, selected_skills_json
        FROM review_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not run:
        raise ValueError("dryrun_run_not_found")

    skill_id = str(run.get("primary_skill_id") or "").strip()
    selected_entry = _selected_skill_entry(run, skill_id)
    skill_version_id = str(selected_entry.get("skill_version_id") or "").strip()
    task_archetype = _review_type_from_run(run, selected_entry)
    run_status = str(run.get("status") or "").strip().lower()
    final_outcome = str(run.get("final_outcome") or "normal").strip().lower()

    finding_stats = _fetch_finding_stats(conn, run_id)
    evidence_counts = _fetch_evidence_counts(conn, run_id=run_id, task_archetype=task_archetype)
    hybrid_gate_assertion = _fetch_hybrid_gate_assertion(
        conn,
        run_id=run_id,
        task_archetype=task_archetype,
        evidence_counts=evidence_counts,
    )
    fallback_only = _fetch_fallback_only(conn, run_id)
    llm_budget_actual = apply_llm_budget_soft_gate(
        aggregate_llm_budget_for_run(conn, run_id=run_id),
        method_type=task_archetype,
    )
    budget_exceeded = bool(llm_budget_actual.get("budget_exceeded"))
    reasons = _blocking_reasons(
        run_status=run_status,
        final_outcome=final_outcome,
        fallback_only=fallback_only,
        evidence_counts=evidence_counts,
        budget_exceeded=budget_exceeded,
        hybrid_gate_assertion=hybrid_gate_assertion,
    )
    assertion_status = "succeeded" if not reasons else "failed"
    derived_status_breakdown = {
        "pass": int(finding_stats.get("pass_count") or 0),
        "warning": int(finding_stats.get("warning_count") or 0),
        "failed": int(finding_stats.get("failed_count") or 0),
        "insufficient_info": int(finding_stats.get("insufficient_info_count") or 0),
        "blocked": int(finding_stats.get("blocked_count") or 0),
    }
    return {
        "assertion_version": _ASSERTION_VERSION,
        "run_id": run_id,
        "skill_id": skill_id or None,
        "skill_version_id": skill_version_id or None,
        "task_archetype": task_archetype or None,
        "run_status": run_status,
        "status": assertion_status,
        "final_outcome": final_outcome,
        "finding_count": int(finding_stats.get("finding_count") or 0),
        "non_insufficient_finding_count": int(finding_stats.get("non_insufficient_finding_count") or 0),
        **evidence_counts,
        "hybrid_gate_assertion": hybrid_gate_assertion,
        "fallback_only": fallback_only,
        "llm_call_count_estimated": None,
        "llm_call_count_actual": int(llm_budget_actual.get("logical_call_count") or 0),
        "llm_attempt_count_actual": int(llm_budget_actual.get("attempt_count") or 0),
        "llm_budget_actual": llm_budget_actual,
        "budget_exceeded": budget_exceeded,
        "derived_status_breakdown": derived_status_breakdown,
        "blocking_reasons": reasons,
        "next_action": _next_action_for_assertion(assertion_status, reasons),
    }


def _load_authoring_run_for_draft(conn, *, draft: dict[str, Any], run_id: str) -> dict[str, Any]:
    run = fetch_one(
        conn,
        """
        SELECT run_id, primary_skill_id, status, run_purpose, final_outcome, review_types_json,
               selected_skills_json
        FROM review_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not run:
        raise ValueError("dryrun_run_not_found")
    if str(run.get("primary_skill_id") or "") != str(draft.get("skill_id") or ""):
        raise ValueError("dryrun_run_mismatch")
    if str(run.get("run_purpose") or "") != "authoring_dryrun":
        raise ValueError("dryrun_run_purpose_invalid")

    selected = loads_json(run.get("selected_skills_json"), [])
    if not isinstance(selected, list) or not any(
        str((entry or {}).get("skill_version_id") or "") == str(draft.get("skill_version_id") or "")
        for entry in selected
    ):
        raise ValueError("dryrun_run_version_mismatch")
    selected_entry = _selected_skill_entry(run, str(draft.get("skill_id") or ""))
    run_review_type = _review_type_from_run(run, selected_entry)
    draft_review_type = str(draft.get("applicable_review_type") or "").strip()
    if draft_review_type and run_review_type and draft_review_type != run_review_type:
        raise ValueError("dryrun_run_review_type_mismatch")
    return run


def get_dryrun_assertion(
    conn,
    *,
    draft_version_id: str,
    run_id: str,
    current_user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    _assert_draft_access(draft, current_user_id=current_user_id, is_admin=is_admin)
    _load_authoring_run_for_draft(conn, draft=draft, run_id=run_id)
    return build_method_run_assertion(conn, run_id=run_id)


def _load_draft_for_dryrun(conn, draft_version_id: str) -> dict:
    try:
        draft = _load_draft_record(conn, draft_version_id)
    except ValueError as exc:
        if str(exc) == "draft_not_found":
            raise ValueError("draft_version_not_found") from exc
        raise
    if bool(draft.get("is_published")):
        raise ValueError("draft_version_already_published")
    # The /skill-normalize/dryrun endpoint sets run_purpose='authoring_dryrun',
    # which forces V2 in the worker. Without this provenance check, any
    # unpublished skill_version (manual import, legacy draft, etc.) could
    # ride the NL authoring V2 override path. Approve_dryrun would then bless
    # the resulting qc_run.succeeded row and the draft could ship.
    authoring_source = str(draft.get("authoring_source") or "").strip()
    if authoring_source != _NL_AUTHORING_SOURCE:
        raise ValueError("draft_not_nl_authored")
    return draft


def _assert_draft_access(draft: dict, *, current_user_id: str, is_admin: bool) -> None:
    owner = draft.get("owner_user_id") or draft.get("updated_by")
    if not is_admin and owner and owner != current_user_id:
        raise ValueError("not_authorized_for_draft")


def _materialize_fixture_text_file(*, fixture_id: str, patient_record_text: str) -> Path:
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        suffix=f"_{fixture_id}.txt",
        delete=False,
        encoding="utf-8",
    )
    try:
        handle.write(patient_record_text)
        handle.flush()
        return Path(handle.name)
    finally:
        handle.close()


def run_dryrun(
    conn,
    *,
    draft_version_id: str,
    fixture_id: str,
    current_user_id: str,
    is_admin: bool,
) -> NormalizeDryRunResult:
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    _assert_draft_access(draft, current_user_id=current_user_id, is_admin=is_admin)

    skill = fetch_one(
        conn,
        """
        SELECT skill_id, applicable_review_type, execution_profile, department_id,
               capability_type
        FROM skills
        WHERE skill_id = %s
        """,
        (draft["skill_id"],),
    )
    if not skill:
        raise ValueError("draft_version_not_found")

    # Defense in depth: NL preview already refuses to persist drafts for
    # unsupported review_types, but legacy rows / direct INSERTs could still
    # arrive here. Without a section_schema preset, build_document_sections
    # silently no-ops and run_reasoning_units sees an empty role_map; the
    # dryrun would come back as success/insufficient_info and approve_dryrun
    # would have nothing real to bless. authoring_dryrun also force-enables
    # V2 in the worker, so we must fail closed for blank review_type too —
    # otherwise we'd dispatch a run with review_types_json=[""].
    review_type = str(skill.get("applicable_review_type") or "").strip()
    if not _nl_authoring_supports_review_type(review_type):
        raise ValueError("applicable_review_type_not_supported_by_nl_authoring")

    fixture = load_fixture(fixture_id)
    source_doc_ids = loads_json(draft.get("source_doc_ids_json"), [])
    if source_doc_ids:
        _materialize_reference_bindings(
            conn,
            skill_id=str(draft["skill_id"]),
            doc_ids=list(source_doc_ids),
        )

    temp_path = _materialize_fixture_text_file(
        fixture_id=fixture.fixture_id,
        patient_record_text=fixture.patient_record_text,
    )
    try:
        file_record = register_copied_file(
            conn,
            source_path=temp_path,
            original_name=f"{fixture.fixture_id}.txt",
            user_id=current_user_id,
            owner_user_id=current_user_id,
            visibility_scope="user",
            source_channel="nl_authoring_dryrun_fixture",
        )
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass

    review_type = str(skill.get("applicable_review_type") or "").strip()
    runtime_options = RuntimeOptions().model_dump()
    runtime_options["selected_skill_ids"] = [str(draft["skill_id"])]
    runtime_options["_user_id"] = current_user_id
    from app.services.review_service import _freeze_review_kb_scope
    _freeze_review_kb_scope(conn, runtime_options, resolve_readable_doc_ids(
        conn,
        user_id=current_user_id,
        is_admin=is_admin,
    ))
    runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
    runtime_options["draft_version_id"] = draft_version_id
    runtime_options["fixture_id"] = fixture.fixture_id

    now = utc_now_iso()
    approval_status, department_id = _resolve_review_approval_and_dept(
        conn,
        [str(draft["skill_id"])],
        current_user_id,
    )
    review_payload = CreateReviewRequest(
        case_name=f"NL Dryrun {fixture.title}",
        patient_id_masked=f"FIXTURE-{fixture.fixture_id}",
        file_ids=[str(file_record["file_id"])],
        source_type="other",
        review_types=[review_type],
        skill_ids=[str(draft["skill_id"])],
        patient_context=PatientContext(
            manual_notes=f"fixture_id={fixture.fixture_id}; scenario={fixture.scenario_kind}"
        ),
        runtime_options=RuntimeOptions(),
    )
    case_id, case_version = _ensure_review_case(
        conn,
        review_payload,
        now=now,
        user_id=current_user_id,
        department_id=department_id,
    )

    run_id = str(uuid.uuid4())
    # selected_skills snapshot pins the DRAFT version_id (not latest published)
    # so the worker's _load_skill_version_for_dispatch loads the draft's
    # skill_config_json — which is what dispatch.py reads pipeline_plan from.
    # Without this list, worker._build_workflow_state returns selected_skills=[]
    # and the case_skill_run / V2-dispatch loop is skipped entirely.
    selected_skill_snapshots = [
        {
            "skill_id": str(draft["skill_id"]),
            "skill_version_id": draft_version_id,
            "version_label": str(draft.get("version_label") or ""),
            "capability_type": str(skill.get("capability_type") or "legacy_case_review"),
            "review_type": review_type,
            "sequence_no": 0,
            "attempt_no": 1,
        }
    ]
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version,
          owner_user_id, visibility_scope, department_id, approval_status, run_purpose, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json([review_type]),
            dumps_json([str(draft["skill_id"])]),
            dumps_json(selected_skill_snapshots),
            "case",
            str(draft["skill_id"]),
            "queued",
            "normal",
            dumps_json(runtime_options),
            str(skill.get("execution_profile") or "medical_strict"),
            case_version,
            current_user_id,
            "user",
            department_id or skill.get("department_id"),
            approval_status,
            "authoring_dryrun",
            now,
        ),
    )
    method_metadata = resolve_method_dryrun_metadata(
        draft=draft,
        skill=skill,
        fixture_id=fixture.fixture_id,
        patient_record_text=fixture.patient_record_text,
    )
    execute(
        conn,
        """
        INSERT INTO method_dryrun_runs(
          run_id, skill_version_id, catalog_id, catalog_version, catalog_hash,
          facts_contract_id, report_template_id, method_compile_hash, fixture_set_hash,
          provider_id, model_id, llm_seed_support, dryrun_status,
          blocking_reasons_json, assertion_payload_json, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
        """,
        (
            run_id,
            draft_version_id,
            method_metadata["catalog_id"],
            method_metadata["catalog_version"],
            method_metadata["catalog_hash"],
            method_metadata["facts_contract_id"],
            method_metadata["report_template_id"],
            method_metadata["method_compile_hash"],
            method_metadata["fixture_set_hash"],
            method_metadata["provider_id"],
            method_metadata["model_id"],
            method_metadata["llm_seed_support"],
            method_metadata["dryrun_status"],
            method_metadata["blocking_reasons_json"],
            method_metadata["assertion_payload_json"],
        ),
    )

    # Commit review_run (status='queued') BEFORE enqueueing the arq job so the
    # worker can find the row when it picks up the job. Enqueue is async, so we
    # bridge from this sync caller via asyncio.run().
    conn.commit()
    settings = get_settings()
    try:
        asyncio.run(_enqueue_review_workflow_job(settings.redis_url, run_id))
    except Exception as exc:
        # Enqueue failed (e.g. Redis down). Mark the queued row as failed so the
        # frontend poller terminates instead of waiting forever, then re-raise so
        # the caller surfaces the error.
        _log_review_enqueue_failure(run_id, exc, only_if_status="queued")
        record_dryrun(
            conn,
            skill_version_id=draft_version_id,
            run_id=run_id,
            fixture_id=fixture.fixture_id,
            status="failed",
            success=False,
            findings_count=0,
        )
        raise

    record_dryrun(
        conn,
        skill_version_id=draft_version_id,
        run_id=run_id,
        fixture_id=fixture.fixture_id,
        status="queued",
        success=False,
        findings_count=0,
    )
    return NormalizeDryRunResult(
        run_id=run_id,
        run_purpose="authoring_dryrun",
        status="queued",
        findings_count=0,
        method_run_assertion=_queued_method_run_assertion(
            run_id=run_id,
            skill_id=str(draft["skill_id"]),
            skill_version_id=draft_version_id,
            task_archetype=review_type,
        ),
    )


def approve_dryrun(
    conn,
    *,
    draft_version_id: str,
    run_id: str,
    current_user_id: str,
    is_admin: bool,
) -> NormalizeDryRunApproveResult:
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    _assert_draft_access(draft, current_user_id=current_user_id, is_admin=is_admin)

    # selected_skills_json pins the exact draft skill_version_id this run
    # exercised. Without it a cross-draft success row could approve our draft.
    # final_outcome guards against approving a system-fallback / blocked /
    # insufficient_info run that still came back as status='success'.
    run = _load_authoring_run_for_draft(conn, draft=draft, run_id=run_id)
    if str(run.get("status") or "") != "success":
        raise ValueError("dryrun_run_not_completed")
    selected_entry = _selected_skill_entry(run, str(draft.get("skill_id") or ""))
    review_type = str(draft.get("applicable_review_type") or "").strip() or _review_type_from_run(run, selected_entry)

    final_outcome = str(run.get("final_outcome") or "").strip().lower()
    if final_outcome in {"blocked", "insufficient_info"}:
        raise ValueError("dryrun_run_outcome_not_approvable")

    # An active V2-declarative qc_run row must exist and have succeeded —
    # otherwise we'd be approving a V1-fallback success or a still-running /
    # failed declarative attempt that just happened to leave review_runs.status
    # at 'success' from a prior path.
    qc_row = fetch_one(
        conn,
        """
        SELECT status, execution_path
        FROM qc_run
        WHERE review_run_id = %s
          AND skill_id = %s
          AND is_active = TRUE
        ORDER BY attempt_no DESC, sequence_no DESC
        LIMIT 1
        """,
        (run_id, str(draft.get("skill_id") or "")),
    )
    if not qc_row:
        raise ValueError("dryrun_run_qc_row_missing")
    if str(qc_row.get("execution_path") or "").strip() != "v2_declarative":
        raise ValueError("dryrun_run_not_v2_declarative")
    if str(qc_row.get("status") or "").strip() != "succeeded":
        raise ValueError("dryrun_run_qc_not_succeeded")

    if review_type in _METHOD_RUN_ASSERTION_REVIEW_TYPES:
        assertion = build_method_run_assertion(conn, run_id=run_id)
        if assertion.get("status") != "succeeded":
            reasons = ",".join(str(item) for item in (assertion.get("blocking_reasons") or []))
            raise ValueError(f"method_run_assertion_failed:{reasons or 'unknown'}")
        assertion_payload = assertion
        blocking_reasons: list[str] = list(assertion.get("blocking_reasons") or [])
    else:
        # Reject runs whose only finding is the system fallback row written by
        # generate_report when no authored findings landed. trigger_conditions_json
        # carries rule_id='system_fallback' for that path.
        fallback_only = fetch_one(
            conn,
            """
            SELECT
              COUNT(*) AS total_findings,
              COUNT(*) FILTER (
                WHERE trigger_conditions_json::jsonb -> 'rule_id' = '"system_fallback"'
                   OR trigger_conditions_json::jsonb -> 'rule_type' = '"system"'
              ) AS fallback_findings
            FROM findings
            WHERE run_id = %s
            """,
            (run_id,),
        ) or {}
        total = int(fallback_only.get("total_findings") or 0)
        fallback_count = int(fallback_only.get("fallback_findings") or 0)
        if total > 0 and fallback_count == total:
            raise ValueError("dryrun_run_fallback_only")
        assertion_payload = {
            "status": "succeeded",
            "review_type": review_type,
            "run_id": run_id,
            "skill_version_id": draft_version_id,
        }
        blocking_reasons = []

    method_row = fetch_one(
        conn,
        """
        SELECT facts_contract_id, dryrun_status
        FROM method_dryrun_runs
        WHERE run_id = %s AND skill_version_id = %s
        """,
        (run_id, draft_version_id),
    )
    if method_row and str(method_row.get("facts_contract_id") or "") == UNKNOWN_LEGACY_CONTRACT:
        raise ValueError("dryrun_facts_contract_unknown")
    if method_row and str(method_row.get("dryrun_status") or "") == "blocked":
        raise ValueError("dryrun_metadata_blocked")

    approved_at = utc_now_iso()
    execute(
        conn,
        """
        UPDATE skill_versions
        SET last_dryrun_run_id = %s,
            dryrun_approved_at = %s
        WHERE skill_version_id = %s
        """,
        (run_id, approved_at, draft_version_id),
    )
    execute(
        conn,
        """
        UPDATE method_dryrun_runs
        SET dryrun_status = %s,
            blocking_reasons_json = %s,
            assertion_payload_json = %s,
            approved_at = %s,
            approved_by = %s,
            updated_at = NOW()
        WHERE run_id = %s AND skill_version_id = %s
        """,
        (
            "approved",
            dumps_json(blocking_reasons),
            dumps_json(assertion_payload),
            approved_at,
            current_user_id,
            run_id,
            draft_version_id,
        ),
    )
    return NormalizeDryRunApproveResult(
        draft_id=draft_version_id,
        run_id=run_id,
        approved_at=approved_at,
    )


__all__ = [
    "NormalizeDryRunApproveResult",
    "NormalizeDryRunResult",
    "approve_dryrun",
    "build_method_run_assertion",
    "get_dryrun_assertion",
    "run_dryrun",
]
